"""An order's input rows read from the chain (order_rows.InputRows, the
service of the order's rows order_rows.Service, ticked by order_run.Run):
the object each row names by its offsets alone (agent-objects.json
vectors.inputs, whole; the offsets held to session-rows.json layouts); at
each tick one sessionOf read and the InputRow logs of the order walked back
by each row's previousBlock, one block a query; a replica that answers a
count above the logs it gives, and a fold that is not the head, take
nothing and are read again; a session of 300 inputs read in one run of
ticks, each block asked once. On rows_net's stand-ins."""
import re

import order_rows
from litvm_spec import spec_json
from rows_net import Net, ZERO

ROW_BYTES = 114


def row(position, kind=2, digest=None):
    """An input row of version 2 of the order: its seq, the order, a
    checksum, the pointer `kind` and `digest` (a digest of its own where
    None), a tag."""
    digest = digest or order_rows.keccak(b"the file of input %d" % position)
    return (b"\x03" + position.to_bytes(8, "big") + (7).to_bytes(8, "big") + b"\xcc" * 32 + bytes([kind])
            + digest + b"\xdd" * 32)


def test_each_row_of_the_vectors_names_its_object_by_its_offsets_alone():
    vectors = spec_json("agent-objects.json")["vectors"]["inputs"]
    assert len(vectors) == 7
    for case in vectors:
        data = bytes.fromhex(case["row"][2:])
        assert len(data) == case["rowBytes"], case["name"]
        assert order_rows.input_name(data) == case["expected"]["name"], case["name"]


def test_the_offsets_and_the_pointer_of_no_bytes_are_the_specifications():
    rows = spec_json("session-rows.json")
    fields = {name: (at, size) for name, at, size, _ in rows["layouts"]["input"]["fields"]}
    assert rows["layouts"]["input"]["bytes"] == order_rows.INPUT_ROW_MIN_BYTES
    assert fields["kind"] == (order_rows.POINTER_AT, 1)
    assert fields["digest"] == (order_rows.DIGEST_AT, order_rows.DIGEST_BYTES)
    hold = rows["suite2Inputs"]["pointerHold"]
    assert "0x" + order_rows.NO_BYTES_DIGEST.hex() in hold
    writer = spec_json("agent-objects.json")["input"]["writer"]
    assert f"at least {order_rows.INPUT_ROW_MIN_BYTES} bytes whose byte {order_rows.POINTER_AT} is 2 or 3" in writer
    name = spec_json("agent-objects.json")["input"]["name"]
    assert name.startswith("session.input.<kind>.<digest>")
    assert re.fullmatch(r"session\.input\.\{kind\}\.\{digest\}", order_rows.INPUT_OBJECT)
    assert order_rows.input_name(row(0, 2, order_rows.NO_BYTES_DIGEST)) is None
    assert order_rows.input_name(row(0, 3, order_rows.NO_BYTES_DIGEST)) is not None


def taken(net):
    return net.run.rows.inputs.held


def test_the_rows_of_the_session_are_taken_once_each_is_read_and_their_fold_is_its_head(tmp_path):
    net = Net(tmp_path)
    net.chain.head = 1010
    for position in range(3):
        net.add_input(row(position), block=1001 + 2 * position)
    net.tick()
    assert taken(net) == 3
    assert net.run.rows.inputs.head == net.session.view(None, 1010)["inputHead"]
    assert net.log_reads() == [1005, 1003, 1001]
    net.add_input(row(3), block=1010)
    net.tick()
    assert taken(net) == 4
    assert net.log_reads()[3:] == [1010]


def test_a_replica_that_answers_a_count_above_the_logs_it_gives_takes_nothing_and_is_read_again(tmp_path):
    net = Net(tmp_path)
    net.chain.head = 1010
    for position in range(3):
        net.add_input(row(position), block=1007 + position)
    net.chain.log_lag = 2
    for _ in range(3):
        net.tick()
        assert taken(net) == 0
    net.chain.log_lag = 0
    net.tick()
    assert taken(net) == 3


def test_a_fold_that_is_not_the_head_takes_nothing_and_is_read_again(tmp_path):
    net = Net(tmp_path)
    net.chain.head = 1010
    for position in range(2):
        net.add_input(row(position), block=1004 + position)
    view = net.session.view
    net.chain.answer(net.pox.address, "sessionOf", lambda args, block: dict(view(args, block), inputHead=b"\x01" * 32))
    for _ in range(2):
        net.tick()
        assert taken(net) == 0
    net.chain.answer(net.pox.address, "sessionOf", view)
    net.tick()
    assert taken(net) == 2


def test_a_session_of_300_inputs_is_read_in_one_run_of_ticks_each_block_asked_once(tmp_path):
    net = Net(tmp_path)
    net.chain.head = 1300
    blocks = [1001 + position // 3 * 2 + (position % 3 == 2) for position in range(300)]
    for position, block in enumerate(blocks):
        net.add_input(row(position), block=block)
    ticks = 0
    while taken(net) < 300:
        net.tick()
        ticks += 1
        assert ticks < 10
    reads = net.log_reads()
    assert sorted(reads) == sorted(set(blocks)) and len(reads) == len(set(reads))
    assert net.run.rows.inputs.head == net.session.view(None, 1300)["inputHead"]
    assert ticks == -(-len(set(blocks)) // order_rows.INPUT_BLOCKS_A_TICK)


def test_no_row_is_read_before_the_session_holds_one(tmp_path):
    net = Net(tmp_path)
    net.session.start_block = None
    net.tick()
    assert taken(net) == 0 and net.log_reads() == []
    assert net.run.rows.inputs.head == ZERO
