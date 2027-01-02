"""An order's output rows (order_rows.Service, ticked by order_run.Run): the
frames of the vectors read by the grammar, the order and the position alone
and sent as addOutput with their calldata (agent-objects.json
vectors.outputs, the nine refused and binHolds whole); a frame above 2,048
bytes is one not there; a .bin not there holds its row back and those
behind it; a .bin within fileMaxBytes is pinned whatever the sum of the
answers read, one above it is not and its row goes; the pin of a row's
object waited for at most 30 s; rows strictly
in position order, eight out at once, each landing once; a row whose send
is lost is handed again; a process ended between a row's send and its
receipt sends the row once; a session closed with frames left asks none;
the result waits for the rows its cover counts, those whose frames are not
read yet among them, to the end of the run's wait for transaction.call, and
from then on goes behind the rows that are read, whatever rows wait; a row
the chain holds holds it no more, nor does a frame not read once the order's
rows stop or its session is closed; the rows' files enter the members' running count. On rows_net's stand-ins with the real queue."""
import hashlib
import json
import logging
from pathlib import Path

import pytest
from web3 import Web3

import order_rows
import order_run
import sends
import utils
from constants import RPC_REPLICA_LAG_BLOCKS
from litvm_spec import spec_json
from pox_client import ReadEnd
from rows_net import ACCOUNT, LOG, Net, START_HEAD, TASK_WALLET
from test_order_run_tick import EPOCH, ORDER

NODE = Path(__file__).resolve().parents[1]
PIECE = [b"the answer of step %d" % n for n in range(12)]


def vectors():
    return spec_json("agent-objects.json")["vectors"]["outputs"]


def stored_object():
    return spec_json("output-seal.json")["vectors"]["rows"][0]["storedObject"]


def until(net, done, ticks=60, mine=True):
    for _ in range(ticks):
        if done():
            return True
        net.tick(mine=mine)
    return done()


def rows_sent(net):
    return [net.signed[bytes(list(net.decoded(t).values())[1])] for t in net.sent("addOutput")]


def test_the_frames_of_the_vectors_are_read_and_sent_as_their_calldata():
    v = vectors()
    pox = Web3().eth.contract(abi=json.loads((NODE / "docker" / "pox.abi").read_text()))
    chain = order_run.OrderChain(None, pox, None, None, ORDER)
    assert len(v["frames"]) == 3
    for case in v["frames"]:
        frame, why = order_rows.frame_of(case["object"].encode(), ORDER, case["position"])
        assert len(case["object"].encode()) == case["objectBytes"] and why is None, case["name"]
        expected = case["expected"]
        assert ("0x" + frame.row.hex(), "0x" + frame.signature.hex(), frame.kind, "0x" + frame.digest.hex()) == (
            expected["row"], expected["signature"], expected["kind"], expected["digest"]), case["name"]
        call = chain.output_call(frame.row, frame.signature)
        assert call._encode_transaction_data() == case["calldata"]["data"], case["name"]
    assert len(v["refused"]) == 9
    for case in v["refused"]:
        assert order_rows.frame_of(case["object"].encode(), ORDER, case["position"]) == (
            None, case["expected"]["why"]), case["name"]


def test_the_bound_of_a_frame_and_the_rows_a_tick_are_the_specifications():
    objects = spec_json("agent-objects.json")
    assert objects["output"]["agentBounds"]["proof"] == order_rows.FRAME_BOUND
    assert "at most 256 rows a call" in objects["output"]["reader"] and order_rows.ROWS_A_TICK == 256
    assert "times.pinWaitSeconds" in objects["output"]["checks"]
    figures = {f["name"]: f.get("seconds") for f in spec_json("session-rows.json")["times"]["figures"]}
    assert figures["pinWaitSeconds"] == order_rows.PIN_WAIT_SECONDS


def test_a_bin_that_gives_the_frames_pointer_is_pinned_and_one_that_does_not_is_not_and_both_rows_go(tmp_path):
    holds = vectors()["binHolds"]
    assert [case["name"] for case in holds] == ["bin-of-frame", "bin-changed"]
    text = stored_object()
    assert len(text) == holds[0]["binBytes"] and "0x" + hashlib.sha256(text.encode()).hexdigest() == holds[0][
        "binSha256"]
    changed = [text[:100] + c + text[101:] for c in "0123456789abcdef"
               if c != text[100] and "0x" + hashlib.sha256((text[:100] + c + text[101:]).encode()).hexdigest()
               == holds[1]["binSha256"]]
    assert len(changed) == 1
    for case, data in zip(holds, (text.encode(), changed[0].encode())):
        net = Net(tmp_path / case["name"])
        net.stage(0, data=text.encode())
        net.store.objects["session.output.0.bin"] = data
        assert utils.unixfs_cid(data) == case["cidOfAdd"]
        assert until(net, lambda: len(net.sent("addOutput")) == 1)
        assert ([cid for cid, _ in net.node.pins] == [case["cidOfAdd"]]) is case["expected"]["pinned"], case["name"]
        assert case["expected"]["rowSent"] is True and rows_sent(net) == [0]


def test_a_bin_whose_bytes_give_another_cid_is_read_again_at_each_tick_while_its_row_waits(tmp_path):
    net = Net(tmp_path)
    net.stage(0, data=PIECE[0])
    net.store.objects["session.output.0.bin"] = PIECE[1]
    net.tick(mine=False)
    reads = net.store.reads.count("session.output.0.bin")
    for _ in range(3):
        net.tick(mine=False)
    assert net.store.reads.count("session.output.0.bin") == reads + 3
    assert net.node.pins == []
    net.store.objects["session.output.0.bin"] = PIECE[0]
    net.tick(mine=False)
    assert [cid for cid, _ in net.node.pins] == [utils.unixfs_cid(PIECE[0])]


def test_a_frame_above_2048_bytes_is_one_not_there(tmp_path):
    net = Net(tmp_path)
    net.stage(0)
    net.store.objects["session.output.0.proof"] += b"0" * (2049 - len(net.store.objects["session.output.0.proof"]))
    for _ in range(3):
        net.tick()
    assert net.run.rows.pending == {} and net.queue.status(f"row:{ORDER}:0") is None


def test_a_bin_not_there_holds_its_row_back_and_the_rows_behind_it(tmp_path):
    net = Net(tmp_path)
    net.stage(0, data=PIECE[0])
    net.stage(1)
    del net.store.objects["session.output.0.bin"]
    for _ in range(4):
        net.tick()
    assert net.sent("addOutput") == [] and net.queue.status(f"row:{ORDER}:1") is None
    net.store.objects["session.output.0.bin"] = PIECE[0]
    assert until(net, lambda: len(net.sent("addOutput")) == 2)
    assert rows_sent(net) == [0, 1]


def test_the_pin_of_a_rows_object_is_waited_for_at_most_30_s(tmp_path):
    net = Net(tmp_path)
    net.node.record = False
    net.stage(0, data=PIECE[0])
    begun = net.clock()
    assert until(net, lambda: net.queue.status(f"row:{ORDER}:0") is not None, mine=False)
    assert net.clock() - begun >= order_rows.PIN_WAIT_SECONDS
    other = Net(tmp_path / "recorded")
    other.stage(0, data=PIECE[0])
    other.tick(mine=False)
    assert other.queue.status(f"row:{ORDER}:0") is not None


def test_rows_go_in_position_order_eight_out_at_once_each_landing_once(tmp_path):
    net = Net(tmp_path)
    for position in range(10):
        net.stage(position, data=PIECE[position])
    for _ in range(3):
        net.tick(mine=False)
    out = [s for s in net.queue.sends.values() if s.state == sends.OUT]
    assert len(out) == sends.MAX_OUT == 8
    assert [int(s.key.rsplit(":", 1)[1]) for s in sorted(out, key=lambda s: s.nonce)] == list(range(8))
    assert until(net, lambda: len(net.session.outputs) == 10)
    assert rows_sent(net) == list(range(10))
    assert [row for _, row in net.session.outputs] == sorted(net.signed, key=net.signed.get)


def test_a_rows_send_lost_from_the_pool_is_handed_again_and_lands(tmp_path):
    net = Net(tmp_path)
    net.stage(0, data=PIECE[0])
    net.tick(mine=False)
    net.tick(mine=False)
    assert net.queue.status(f"row:{ORDER}:0").state == sends.OUT
    net.chain.pool.clear()
    net.chain.mine()
    assert net.sent("addOutput") == []
    assert until(net, lambda: len(net.sent("addOutput")) == 1, ticks=20)
    assert len(net.session.outputs) == 1


def test_a_process_ended_between_a_rows_send_and_its_receipt_sends_the_row_once(tmp_path):
    net = Net(tmp_path)
    path = str(tmp_path / "sends_31337.json")
    net.queue.take_up(path)
    net.stage(0, data=PIECE[0])
    net.stage(1, data=PIECE[1])
    net.tick(mine=False)
    net.tick(mine=False)
    assert net.queue.status(f"row:{ORDER}:1").state == sends.OUT
    state = order_run.run_of(order_run.run_text(net.run.state).encode(), ORDER, net.network.contract_address)
    assert state["rows"]["next"] == 2 and state["sends"] == []
    queue = sends.Sends(31337, ACCOUNT.address, LOG, net.clock)
    queue.take_up(path)
    queue.attach(net.w3, ACCOUNT, net.network)
    net.queue = queue
    net.run = net.run_of(state)
    assert until(net, lambda: len(net.session.outputs) == 2)
    assert rows_sent(net) == [0, 1]
    assert len(net.node.pins) == 2


def test_a_session_closed_with_frames_left_asks_for_none_of_them(tmp_path):
    net = Net(tmp_path)
    net.stage(0, data=PIECE[0])
    net.session.closed_at = 900
    for _ in range(4):
        net.tick()
    assert net.queue.status(f"row:{ORDER}:0") is None and net.chain.handed == []


def test_a_row_the_estimate_refuses_is_asked_again_while_the_session_runs_and_never_once_it_is_closed(tmp_path):
    other = Net(tmp_path)
    other.stage(0)
    other.signed.clear()
    other.chain.mine(10)
    for _ in range(4):
        other.tick(mine=False)

    def estimates():
        return sum(1 for method, _ in other.chain.requests if method == "eth_estimateGas")
    assert other.queue.status(f"row:{ORDER}:0").state == sends.REFUSED and estimates() >= 3
    other.session.closed_at = other.chain.head
    other.tick(mine=False)
    asked = estimates()
    for _ in range(3):
        other.tick(mine=False)
    assert estimates() == asked and other.chain.handed == [] and other.run.rows.closed


def test_the_result_waits_for_the_rows_its_cover_counts_and_goes_after_them(tmp_path):
    net = Net(tmp_path)
    for position in range(2):
        net.stage(position, data=PIECE[position])
    net.finish(2)
    end = None
    for _ in range(80):
        end = net.tick(mine=True)
        if end is not None:
            break
    assert end is not None and end.kind == order_run.POSTED
    names = [t["name"] for t in net.chain.mined if t["status"] == 1]
    assert names == ["addOutput", "addOutput", "_addResultToOrderV2"]
    assert rows_sent(net) == [0, 1]


def ending_soon(folder, seconds=60):
    """A Net whose run's wait for transaction.call ends `seconds` after its
    first tick."""
    net = Net(folder)
    net.order_end = net.chain.time_of(net.chain.head) + seconds + order_run.WAIT_BEFORE_DEADLINE_SECONDS - EPOCH
    net.run = net.run_of()
    return net


def its_bin_not_in_the_bucket(net):
    del net.store.objects["session.output.0.bin"]


def its_commits_outside_their_form(net):
    net.store.objects["session.output.0.commits"] = b"{}"


def its_frame_not_in_the_bucket(net):
    del net.store.objects["session.output.0.proof"]


def its_frame_outside_its_grammar(net):
    net.store.objects["session.output.0.proof"] = b"v2"


def its_frame_given_no_answer_for(net):
    net.store.unanswered.add("session.output.0.proof")


@pytest.mark.parametrize("unread", [its_bin_not_in_the_bucket, its_commits_outside_their_form,
                                    its_frame_not_in_the_bucket, its_frame_outside_its_grammar,
                                    its_frame_given_no_answer_for], ids=lambda f: f.__name__.replace("_", " "))
def test_a_row_never_read_holds_the_result_to_the_end_of_the_wait_then_the_pox_refuses_it_and_the_node_closes(
        tmp_path, unread):
    """The result asked from the end of the wait on names the row as the
    send it follows, of which the queue holds none: it stands alone, its
    estimate's refusal its end, and nothing of it is handed at the gas
    table's figure. sessionOf holds no output of the two the call counts and
    no send of the order is out: the node's own closing is asked with the
    session's cover."""
    net = ending_soon(tmp_path)
    net.stage(0, data=PIECE[0])
    net.stage(1)
    unread(net)
    net.finish(2)
    net.tick(mine=True)
    while net.clock() < net.run.wait_end:
        assert net.queue.status(f"result:{ORDER}") is None
        net.tick(mine=True)
    assert net.queue.status(f"result:{ORDER}") is None
    net.tick(mine=True)
    result = net.queue.sends[f"result:{ORDER}"]
    assert result.after == f"row:{ORDER}:1" and net.queue.status(result.after) is None
    assert result.state == sends.REFUSED and net.chain.handed == []
    assert until(net, lambda: net.run.end is not None) and net.run.end.kind == order_run.CLOSED_OWN
    closing, = net.chain.mined
    _, text, cover = net.decoded(closing).values()
    assert text == net.run.state["closing"] and tuple(cover.values()) == (0, 0, START_HEAD, bytes(32))
    assert text.startswith(f"v3:Order {ORDER}: Task execution failed, its result was refused (result does not cover "
                           f"the outputs) and the session holds 0 outputs and 0 inputs to the heads ")


def waits_with_nothing_asked(net, blocks):
    """`blocks` ticks of the run, a block each: neither its result nor its
    own closing is asked."""
    for _ in range(blocks):
        net.tick(mine=True)
        assert net.queue.status(f"result:{ORDER}") is None and net.run.state["closing"] is None


def posted_after_its_rows(net, rows):
    """The run goes on to its end: POSTED, each of its `rows` rows mined
    once, in their order, and the result after them."""
    assert until(net, lambda: net.run.end is not None, ticks=120) and net.run.end.kind == order_run.POSTED
    assert [t["name"] for t in net.chain.mined] == ["addOutput"] * rows + ["_addResultToOrderV2"]
    assert rows_sent(net) == list(range(rows))


# More blocks than the run waits past the last receipt of the order's sends
# before sessionOf contradicts its call.
PAST_THE_LAG = RPC_REPLICA_LAG_BLOCKS + 4


@pytest.mark.parametrize("taken_up", [False, True], ids=["the process that read the call", "the next process"])
def test_a_call_read_and_no_answer_for_the_frames_of_its_rows_closes_nothing_and_posts_once_the_store_answers(
        tmp_path, caplog, taken_up):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    path = str(tmp_path / "sends_31337.json")
    net.queue.take_up(path)
    for position in range(3):
        net.stage(position, data=PIECE[position])
    frames = {order_rows.OUTPUT_FRAME.format(position=position) for position in range(3)}
    net.store.unanswered |= frames
    net.finish(3)
    net.tick(mine=True)
    assert net.run.state["call"]["cover"][0] == 3 and net.run.state["result"] is not None
    if taken_up:
        net.restart(path)
    waits_with_nothing_asked(net, PAST_THE_LAG)
    assert net.run.rows.pending == {} and net.chain.handed == []
    net.store.unanswered -= frames
    posted_after_its_rows(net, 3)
    assert [r.getMessage() for r in caplog.records if "its result waits" in r.getMessage()] == [
        f"Order {ORDER}: its result waits for its output rows below position 3 to be sent"] * (1 + taken_up)


def test_a_store_silent_after_the_first_rows_a_tick_reads_holds_the_result_for_the_rows_behind_them(
        tmp_path, monkeypatch):
    monkeypatch.setattr(order_rows, "ROWS_A_TICK", 3)
    net = Net(tmp_path)
    for position in range(5):
        net.stage(position, data=PIECE[position])
    net.store.unanswered.add("session.output.3.proof")
    net.finish(5)
    waits_with_nothing_asked(net, PAST_THE_LAG + 6)
    assert len(net.session.outputs) == 3 and net.run.rows.pending == {} and net.run.rows.frame_next == 3
    net.store.unanswered.clear()
    posted_after_its_rows(net, 5)


def test_a_chain_that_gives_the_rows_no_session_holds_the_result_until_it_is_read(tmp_path):
    """The run's file holds the result and its start's block; the first
    reads of the process started again give no answer."""
    net = Net(tmp_path)
    path = str(tmp_path / "sends_31337.json")
    net.queue.take_up(path)
    net.stage(0, data=PIECE[0])
    net.store.unanswered.add("session.output.0.proof")
    net.finish(1)
    net.tick(mine=True)
    net.run.state["start"] = {"wallet": TASK_WALLET, "attestation": "0x01", "block": 900}
    net.run._keep()
    net.restart(path)
    net.store.unanswered.clear()
    view, silent = net.run.chain.view, [True]

    def answering(name, block, *args):
        if silent[0]:
            raise ReadEnd("the RPC gives no answer")
        return view(name, block, *args)
    net.run.chain.view = answering
    waits_with_nothing_asked(net, 3)
    assert net.run.rows.session is None and net.run._start_recorded()
    silent[0] = False
    posted_after_its_rows(net, 1)


def test_rows_the_chain_holds_hold_no_result_though_their_frames_are_not_read(tmp_path):
    """The rows' sends of the process before land while the store gives the
    next one no answer for their frames."""
    net = Net(tmp_path)
    path = str(tmp_path / "sends_31337.json")
    net.queue.take_up(path)
    for position in range(2):
        net.stage(position, data=PIECE[position])
    net.finish(2)
    net.tick()
    net.tick()
    assert [net.queue.status(f"row:{ORDER}:{position}").state for position in range(2)] == [sends.OUT] * 2
    net.restart(path)
    net.store.unanswered |= {"session.output.0.proof", "session.output.1.proof"}
    assert until(net, lambda: net.run.end is not None) and net.run.end.kind == order_run.POSTED
    assert net.run.rows.frame_next == 0
    assert [t["name"] for t in net.chain.mined] == ["addOutput", "addOutput", "_addResultToOrderV2"]


@pytest.mark.parametrize("ended", ["the order's rows stopped", "the session closed"])
def test_a_row_whose_frame_is_not_read_holds_no_result_once_no_row_can_be_sent(tmp_path, ended):
    net = Net(tmp_path)
    net.stage(0)
    net.stage(1)
    net.store.unanswered.add("session.output.1.proof")
    net.finish(2)
    waits_with_nothing_asked(net, 2)
    if ended == "the session closed":
        net.session.closed_at = net.chain.head
    else:
        net.run.state[order_run.ENDS_MEMBER] = {f"row:{ORDER}:0": sends.SENDS_OF_ONE_MAX}
    net.tick()
    assert net.queue.status(f"result:{ORDER}") is not None


def test_the_node_closes_no_order_while_the_send_of_a_row_below_the_cover_is_out(tmp_path):
    net = ending_soon(tmp_path)
    for position in range(2):
        net.stage(position, data=PIECE[position])
    del net.store.objects["session.output.1.bin"]
    net.finish(2)
    net.tick()
    while net.clock() < net.run.wait_end + 20:
        net.chain.mine(take=False)
        net.tick()
    assert net.queue.status(f"row:{ORDER}:0").state == sends.OUT
    assert net.queue.status(f"result:{ORDER}").state == sends.REFUSED and net.run.state["closing"] is None
    assert until(net, lambda: net.run.end is not None) and net.run.end.kind == order_run.CLOSED_OWN
    assert [t["name"] for t in net.chain.mined] == ["addOutput", "_addResultToOrderV2"]
    assert net.decoded(net.chain.mined[1])["cover"]["outputs"] == 1


def test_the_node_closes_no_order_while_the_send_of_a_row_below_the_cover_waits_and_asks_the_result_again(tmp_path):
    """The result is refused while its row's object is not in the bucket; at
    the next tick the object is there, and the row is asked of the queue in
    the tick that looks at the refused result."""
    net = ending_soon(tmp_path)
    net.stage(0, data=PIECE[0])
    del net.store.objects["session.output.0.bin"]
    net.finish(1)
    net.tick(mine=True)
    while net.clock() < net.run.wait_end:
        net.tick(mine=True)
    net.tick(mine=True)
    assert net.queue.status(f"result:{ORDER}").state == sends.REFUSED
    net.store.objects["session.output.0.bin"] = PIECE[0]
    net.run.tick()
    assert net.queue.status(f"row:{ORDER}:0").state == sends.WAITING and net.run.state["closing"] is None
    assert net.queue.status(f"result:{ORDER}").state == sends.WAITING
    assert until(net, lambda: net.run.end is not None) and net.run.end.kind == order_run.POSTED
    assert [t["name"] for t in net.chain.mined if t["status"] == 1] == ["addOutput", "_addResultToOrderV2"]


def test_a_row_read_just_before_the_end_of_the_wait_goes_then_with_no_wait_for_its_pin_and_the_result_after_it(
        tmp_path):
    net = ending_soon(tmp_path)
    net.node.record = False
    net.tick(mine=True)
    while net.clock() < net.run.wait_end - 10:
        net.tick(mine=True)
    net.stage(0, data=PIECE[0])
    net.finish(1)
    while net.clock() < net.run.wait_end:
        net.tick(mine=True)
        assert net.queue.sends == {}
    net.tick(mine=True)
    assert list(net.queue.sends) == [f"row:{ORDER}:0", f"result:{ORDER}"]
    assert until(net, lambda: net.run.end is not None) and net.run.end.kind == order_run.POSTED
    assert [t["name"] for t in net.chain.mined if t["status"] == 1] == ["addOutput", "_addResultToOrderV2"]


def test_the_rows_files_enter_the_running_count_and_the_window_ends_after_the_result():
    t = 1_800_000_000
    done = order_rows.file_done(None, t, 262_145, 3)
    assert done == t + 0.5 * 2 * 4
    assert order_rows.file_done(done, t + 100, 1, 3) == t + 100 + 0.5 * 4
    assert order_run.files_window([], 3, 600, done=done) == done + 600
    assert order_run.files_window([(t + 1, 1)], 3, 600, done=done) == done + 0.5 * 4 + 600


def test_the_landed_rows_files_are_counted_from_their_blocks(tmp_path):
    net = Net(tmp_path)
    net.stage(0, data=PIECE[0])
    net.stage(1)
    net.stage(2, data=PIECE[2] * 20_000)
    assert until(net, lambda: len(net.session.outputs) == 3)
    net.tick()
    blocks = [block for block, _ in net.session.outputs]
    done = order_rows.file_done(None, net.chain.time_of(blocks[0]), len(PIECE[0]), 3)
    done = order_rows.file_done(done, net.chain.time_of(blocks[2]), len(PIECE[2]) * 20_000, 3)
    rows = net.run.state["rows"]
    assert rows == {"next": 3, "done": done, "validators": 3, "counted": 3}


def test_every_answer_within_file_max_bytes_is_pinned_whatever_the_sum_of_the_answers_read(tmp_path, monkeypatch):
    """SESSION_BYTES below the sum of two rows' stored objects, each within
    fileMaxBytes: both are read, pinned and announced, and both rows
    sent."""
    monkeypatch.setattr(order_rows, "SESSION_BYTES", len(PIECE[0]) + len(PIECE[1]) - 1)
    net = Net(tmp_path)
    net.stage(0, data=PIECE[0])
    net.stage(1, data=PIECE[1])
    assert until(net, lambda: len(net.sent("addOutput")) == 2)
    assert [cid for cid, _ in net.node.pins] == [utils.unixfs_cid(PIECE[0]), utils.unixfs_cid(PIECE[1])]
    assert rows_sent(net) == [0, 1]


def test_an_answer_above_file_max_bytes_is_not_pinned_and_its_row_is_sent(tmp_path, caplog):
    net = Net(tmp_path)
    net.node.file_max = len(PIECE[0]) - 1
    net.stage(0, data=PIECE[0])
    assert until(net, lambda: len(net.sent("addOutput")) == 1)
    assert net.node.pins == [] and rows_sent(net) == [0]
    assert any(f"holds {len(PIECE[0])} bytes, above the bound it is read within; it is not pinned, and its row is "
               f"sent" in r.getMessage() for r in caplog.records)


def test_a_run_file_of_the_rows_reads_back_and_one_of_another_form_is_none():
    """A file's `rows` of the next position, the running count and the
    validators' count reads back; one that holds besides them the count of
    bytes a file of an earlier form wrote reads, without that count; any
    other form is none."""
    pox = "0x" + "ab" * 20
    state = order_run.run_state(7, "bucket", pox)
    state["rows"] = {"next": 4, "done": 1_800_000_010.5, "validators": 3}
    assert order_run.run_of(order_run.run_text(state).encode(), 7, pox) == state
    earlier = dict(state, rows={"next": 4, "bytes": 12, "done": 1_800_000_010.5, "validators": 3})
    assert order_run.run_of(order_run.run_text(earlier).encode(), 7, pox) == state
    for bad in ({"next": 4, "done": None}, {"next": -1, "done": None, "validators": 3},
                {"next": 4, "done": "x", "validators": None}, {"next": 4, "done": None, "validators": 1.5},
                {"next": 4, "bytes": -1, "done": None, "validators": 3},
                {"next": 4, "bytes": 12, "done": None}, {"next": 4, "done": None, "validators": 3, "other": 1}):
        state["rows"] = bad
        assert order_run.run_of(order_run.run_text(state).encode(), 7, pox) is None


def test_the_start_head_of_the_stand_in_folds_the_rows_the_session_holds(tmp_path):
    net = Net(tmp_path)
    row = net.stage(0)
    assert until(net, lambda: len(net.session.outputs) == 1)
    assert net.session.view(None, net.chain.head)["outputHead"] == order_rows.fold(START_HEAD, row)
