"""capability.verify_p384 over signatures a P-384 key of the test makes,
ECDSA over SHA-256 in DER; and the replay set of a reserved order
(order_rows.Replays, replay_set, replay_name): agent-objects.json
vectors.replays and vectors.replayStaging whole, session-rows.json
suite2Inputs.reserved.windows.cases' replays, a predecessor's rows named by
their own seq, read again where a replica gives fewer logs than the counts
or where a fold is not the head, a predecessor that answers an input between
two ticks, requests of two templates and a predecessor with no session; the
inputs below result-fields.json v6.membersChecks.rowBound alone, each against
the acks of all the predecessor's output rows. On rows_net's stand-ins."""
import logging

from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import capability
import order_rows
import utils
from litvm_spec import spec_json
from rows_net import NO_WINDOW, ORDER, POX, Net, input_row, output_row

PREDECESSOR = 6
MESSAGES = [b"the predecessor's message %d" % n for n in range(8)]


def pem_of(private):
    return private.public_key().public_bytes(serialization.Encoding.PEM,
                                            serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def test_verify_p384_checks_a_signature_under_its_key_alone():
    key = ec.generate_private_key(ec.SECP384R1(), default_backend())
    pem = pem_of(key)
    text = "the signed text"
    signature = key.sign(text.encode(), ec.ECDSA(hashes.SHA256())).hex()
    assert capability.verify_p384(pem, text, signature)
    assert not capability.verify_p384(pem, text + " ", signature)
    other = pem_of(ec.generate_private_key(ec.SECP384R1(), default_backend()))
    assert not capability.verify_p384(other, text, signature)
    assert capability.verify_p384("not a key", "x", "00") is False
    assert capability.verify_p384(pem, "x", "zz") is False
    assert capability.p384_public_key("") is None
    # A secp256k1 key is not a P-384 key.
    k1 = ec.generate_private_key(ec.SECP256K1(), default_backend())
    assert capability.p384_public_key(pem_of(k1)) is None


# ------------------------------------------------------------ the replay set

def rows_of(texts):
    return [bytes.fromhex(text[2:]) for text in texts]


def test_the_names_of_each_case_of_the_replay_vectors():
    vectors = spec_json("agent-objects.json")["vectors"]["replays"]
    assert len(vectors["cases"]) == 5
    for case in vectors["cases"]:
        inputs = rows_of(case["inputs"])
        outputs = rows_of([output["row"] for output in case["outputs"]])
        named = [order_rows.replay_name(row) for _, row in order_rows.replay_set(inputs, outputs, PREDECESSOR)]
        assert [name for name in named if name is not None] == case["expected"]["names"], case["name"]


def test_the_replays_of_each_decided_case_of_the_windows_are_its_unanswered_inputs():
    cases = [c for c in spec_json("session-rows.json")["suite2Inputs"]["reserved"]["windows"]["cases"]
             if c["expected"].get("decided")]
    assert len(cases) == 9
    for case in cases:
        predecessor = case["answer"]["predecessor"]
        inputs = [input_row(p, MESSAGES[p % 8], order=predecessor) for p in case["read"]["inputs"]]
        outputs = [output_row(int(ack)) for ack in case["read"]["acks"]]
        found = [position for position, _ in order_rows.replay_set(inputs, outputs, predecessor)]
        assert found == case["expected"]["replays"], case["name"]


def successor(tmp_path, head=1000, start_block=800):
    """A Net whose ORDER is reserved and succeeds PREDECESSOR's window, the
    predecessor's session started at `start_block`, the head at `head`."""
    net = Net(tmp_path, windows=True)
    net.chain.head = head
    net.reserve(succeeded=lambda block: dict(NO_WINDOW, predecessor=PREDECESSOR, successorPlaced=True,
                                             successor=ORDER, fromBlock=5000, toBlock=5100))
    net.predecessor(PREDECESSOR, start_block)
    return net


def test_each_case_of_the_staging_vectors_stages_what_the_agents_reads_at_their_blocks_read(tmp_path):
    """The agent's reads at their blocks before the trustedzone's (block 0
    = 1100): the inputs it staged are those it read without an answer at
    one of its reads, whatever the predecessor answered after."""
    vectors = spec_json("agent-objects.json")["vectors"]["replayStaging"]
    assert len(vectors["cases"]) == 3
    for n, case in enumerate(vectors["cases"]):
        net = successor(tmp_path / str(n), head=1040)
        reads = sorted(case["reads"], key=lambda r: r["block"])
        for p in reads[0]["inputs"]:
            net.add_input(input_row(p, MESSAGES[p], order=PREDECESSOR), block=1050, order=PREDECESSOR)
        landed = []
        for read in reads:
            at = 1100 + read["block"]
            for ack in read["acks"]:
                if ack not in landed:
                    net.add_output(output_row(int(ack)), at - 1, order=PREDECESSOR)
                    landed.append(ack)
            if read["by"] == "agent":
                net.chain.head = at
                net.tick()
        session = net.sessions[PREDECESSOR]
        taken = [p for p, _ in order_rows.replay_set([row for _, row in session.inputs],
                                                     [row for _, row in session.outputs], PREDECESSOR)]
        staged = sorted(net.run.rows.replays.named)
        assert (staged, taken, sorted(set(staged) - set(taken))) == (
            case["expected"]["staged"], case["expected"]["set"], case["expected"]["notRead"]), case["name"]


def test_rows_of_two_seqs_are_named_by_their_seqs_not_their_positions(tmp_path):
    net = successor(tmp_path)
    net.add_input(input_row(0, MESSAGES[0], order=PREDECESSOR, seq=5), block=900, order=PREDECESSOR)
    net.add_input(input_row(1, MESSAGES[1], order=PREDECESSOR, seq=9), block=910, order=PREDECESSOR)
    net.tick()
    assert net.run.rows.replays.named == {0: "session.replay.5", 1: "session.replay.9"}


def test_a_count_above_the_logs_a_replica_gives_names_nothing_and_is_read_again(tmp_path):
    net = successor(tmp_path)
    for p in range(3):
        net.add_input(input_row(p, MESSAGES[p], order=PREDECESSOR), block=990 + p, order=PREDECESSOR)
    net.chain.log_lag = 9
    for _ in range(3):
        net.tick()
    assert net.run.rows.replays.named == {}
    net.chain.log_lag = 0
    net.tick()
    assert sorted(net.run.rows.replays.named) == [0, 1, 2]


def test_a_fold_that_is_not_the_head_names_nothing(tmp_path):
    net = successor(tmp_path)
    net.add_input(input_row(0, MESSAGES[0], order=PREDECESSOR), block=950, order=PREDECESSOR)
    # The session holds another row at position 1 than the log of its block.
    net.sessions[PREDECESSOR].inputs.append((960, input_row(1, MESSAGES[1], order=PREDECESSOR)))
    net.chain.emit(POX, "InputRow", 960, orderId=PREDECESSOR, position=1, previousBlock=950,
                   previousHead=order_rows.fold(bytes(32), input_row(0, MESSAGES[0], order=PREDECESSOR)),
                   row=input_row(1, MESSAGES[2], order=PREDECESSOR))
    for _ in range(3):
        net.tick()
    assert net.run.rows.replays.named == {} and net.run.rows.replays.inputs.held == 0


def test_a_predecessor_that_answers_an_input_between_two_ticks_takes_it_out_of_the_set(tmp_path):
    net = successor(tmp_path)
    for p in range(2):
        net.add_input(input_row(p, MESSAGES[p], order=PREDECESSOR), block=950 + p, order=PREDECESSOR)
    net.tick(mine=True)
    replays = net.run.rows.replays
    assert [p for p, _ in replays.set] == [0, 1]
    net.add_output(output_row(0), net.chain.head, order=PREDECESSOR)
    net.tick(mine=True)
    assert [p for p, _ in replays.set] == [1] and sorted(replays.named) == [0, 1]


CLOSE_ROW = b"\x02" + PREDECESSOR.to_bytes(8, "big")


def row_bound():
    """The input rows a member reads, a predecessor's at a hand-off among
    them, a figure the node agent holds for the files it stages."""
    session_rows = spec_json("session-rows.json")
    figure = next(f for f in session_rows["times"]["figures"] if f["name"] == "rowBound")
    assert figure["count"] == "result-fields.json v6.membersChecks.rowBound"
    assert figure["from"].endswith("a predecessor's at a hand-off") and "the node agent" in figure["holders"]
    assert ("its inputs at positions below rowBound (times.figures rowBound) and all its output rows"
            in session_rows["suite2Inputs"]["reserved"]["windows"]["decided"])
    bound = spec_json("result-fields.json")["v6"]["membersChecks"]["rowBound"]
    assert bound == order_rows.SESSION_ROW_BOUND
    return bound


def land(net, event, rows, block):
    """The rows `rows` of PREDECESSOR's session in the direction of the log
    `event`, all landed in `block`, the session's first of that direction."""
    session = net.sessions[PREDECESSOR]
    held, head = ((session.inputs, bytes(32)) if event == "InputRow" else (session.outputs, session.start_head))
    for position, row in enumerate(rows):
        signature = {} if event == "InputRow" else {"signature": b"\x1b" * 65}
        net.chain.emit(POX, event, block, orderId=PREDECESSOR, position=position,
                       previousBlock=block if position else session.start_block, previousHead=head, row=row,
                       **signature)
        head = order_rows.fold(head, row)
        held.append((block, row))


def test_an_input_at_the_last_position_of_the_row_bound_is_a_replay_and_one_at_the_bound_is_none(tmp_path, caplog):
    """The rows before the two are close rows, which move no seq: each of
    the two inputs holds a seq that names an object."""
    caplog.set_level(logging.INFO)
    bound = row_bound()
    net = successor(tmp_path)
    for data in MESSAGES[:2]:
        net.node.file(data)
    land(net, "InputRow", [CLOSE_ROW] * (bound - 1) + [
        input_row(bound - 1, MESSAGES[0], order=PREDECESSOR, seq=5),
        input_row(bound, MESSAGES[1], order=PREDECESSOR, seq=6)], 900)
    for _ in range(3):
        net.tick(mine=True)
    replays = net.run.rows.replays
    assert replays.inputs.held == bound + 1
    assert [p for p, _ in replays.set] == [bound - 1] and replays.named == {bound - 1: "session.replay.5"}
    assert net.store.objects["session.replay.5"] == MESSAGES[0] and "session.replay.6" not in net.store.objects
    assert net.node.fetches == [utils.unixfs_cid(MESSAGES[0])]
    assert utils.unixfs_cid(MESSAGES[1]) not in net.node.stats
    said = [m for m in caplog.messages if f"of order {PREDECESSOR} is read without an answer" in m]
    assert len(said) == 1 and f"the input {bound - 1} of order" in said[0]


def test_an_output_row_at_the_row_bound_takes_away_the_replay_of_the_input_it_answers(tmp_path):
    bound = row_bound()
    net = successor(tmp_path)
    for data in MESSAGES[:2]:
        net.node.file(data)
    land(net, "InputRow", [input_row(p, MESSAGES[p], order=PREDECESSOR) for p in range(2)], 900)
    land(net, "OutputRow", [output_row(order_rows.NO_ACK)] * bound + [output_row(0)], 910)
    for _ in range(3):
        net.tick(mine=True)
    replays = net.run.rows.replays
    assert replays.outputs.held == bound + 1
    assert [p for p, _ in replays.set] == [1] and replays.named == {1: "session.replay.1"}
    assert net.node.fetches == [utils.unixfs_cid(MESSAGES[1])]
    assert "session.replay.0" not in net.store.objects


def test_requests_of_two_templates_stage_nothing_and_say_it_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = successor(tmp_path)
    net.chain.answer(POX, "_getOrder", lambda args, block: {"downer": net.downer, "dproc": net.queue.address,
                                                            "doRequest": 3 if args[0] == ORDER else 5,
                                                            "dpRequest": 0, "status": 1})
    net.chain.answer(POX, "getDORequestImages", lambda args, block: {
        "trustedZoneIndex": 0, "secureLockIndex": 0, "trustedZoneKey": bytes([args[0]]) * 32, "session": True,
        "pinnedNode": "0x" + "00" * 20})
    net.add_input(input_row(0, MESSAGES[0], order=PREDECESSOR), block=950, order=PREDECESSOR)
    for _ in range(4):
        net.tick(mine=True)
    assert net.run.rows.replays.named == {}
    assert len([r for r in caplog.records if "name other templates" in r.getMessage()]) == 1


def test_a_predecessor_with_no_session_has_no_row_read_and_nothing_named(tmp_path):
    net = successor(tmp_path, start_block=None)
    for _ in range(3):
        net.tick(mine=True)
    assert net.run.rows.replays.named == {} and net.run.rows.replays.inputs.held == 0
    asked = [params[0] for method, params in net.chain.requests if method == "eth_getLogs"]
    assert not [q for q in asked if q["topics"][1:2] == ["0x" + PREDECESSOR.to_bytes(32, "big").hex()]]
