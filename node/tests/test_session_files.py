"""The queue of the files an order's input rows name (order_rows.Files, the
service of the order's rows order_rows.Service ticked by order_run.Run): the
files start in the order of the positions, one of kind 2 while fewer than
sixteen run, one of kind 3 once no other of kind 3 runs, none past one of
kind 3 that is not in hand (small, large, small; an unserved file before
others); a row answered while its file runs ends its fetch; a root that
states one byte above messageMaxBytes, a raw block above 262,144 bytes, a
file of more bytes than its root states and bytes of another tree are not
staged and not fetched again, said with the row's position; an
object already in the bucket is not staged again; two rows of one pointer
are one object, removed once output rows ack them both; the acks read as 64
bits (agent-objects.json vectors.replayAcks, whole); a session closed while
files run asks for none; a file not in hand after 60 s is said with its
position; the files summed by position, as the members sum them
(verdict-word.json memberRecords.sessionFiles.places), whatever order their
fetches run in, by a run taken up too; the figures held to the
specification; utils.Storage.own_file
and SwiftStreamService.object_size. On rows_net's stand-ins."""
import hashlib
import json
import logging
import random
from types import SimpleNamespace

import pytest
from minio.error import S3Error

import order_rows
import order_run
import swift_stream_service
import utils
from litvm_spec import spec_json
from rows_net import POX, Net, frame, input_row, pointer_of

SMALL = [b"message %d" % n for n in range(40)]
LARGE = [bytes([65 + n]) * 300_000 for n in range(3)]
# A full raw block, and the size of a file staged at position 0 that leaves
# room for sixteen of them below SESSION_BYTES.
BLOCK = order_rows.RAW_BLOCK_BYTES
BEFORE = order_rows.SESSION_BYTES - 16 * BLOCK


def net_of(tmp_path, *files, hold=False, message_max=20_971_520):
    """A Net whose session holds an input row for each of `files` (bytes,
    each served by Kubo), all landed at block 1001, the head at 1010."""
    net = Net(tmp_path)
    net.node.hold = hold
    net.node.message_max = message_max
    net.chain.head = 1010
    for position, data in enumerate(files):
        net.node.file(data)
        net.add_input(input_row(position, data), block=1001)
    return net


def name_of(data):
    kind, digest = pointer_of(data)
    return f"session.input.{kind}.{digest.hex()}"


def staged(net):
    return [name for name in net.store.objects if name.startswith("session.input.")]


def test_small_large_small_start_in_their_order_and_none_past_the_large_one_until_it_is_in_hand(tmp_path):
    net = net_of(tmp_path, SMALL[0], LARGE[0], SMALL[1], hold=True)
    net.tick()
    assert len(net.node.held) == 2
    net.node.run_held()
    assert net.node.fetches == [utils.unixfs_cid(SMALL[0]), utils.unixfs_cid(LARGE[0])]
    net.tick()
    assert len(net.node.held) == 1
    net.node.run_held()
    net.tick()
    assert net.node.fetches[2] == utils.unixfs_cid(SMALL[1])
    assert sorted(staged(net)) == sorted(name_of(d) for d in (SMALL[0], LARGE[0], SMALL[1]))
    assert net.store.objects[name_of(LARGE[0])] == LARGE[0]
    assert net.run.state["inputs"]["staged"] == "7"


def test_an_unserved_file_of_kind_2_holds_back_none_after_it_and_one_of_kind_3_every_file_after_it(tmp_path):
    net = net_of(tmp_path, SMALL[0], SMALL[1], SMALL[2])
    del net.node.kubo[utils.unixfs_cid(SMALL[0])]
    for _ in range(3):
        net.tick()
    assert sorted(staged(net)) == sorted([name_of(SMALL[1]), name_of(SMALL[2])])
    assert net.node.stats.count(utils.unixfs_cid(SMALL[0])) == 3
    other = net_of(tmp_path / "other", LARGE[0], SMALL[1], LARGE[1])
    del other.node.kubo[utils.unixfs_cid(LARGE[0])]
    for _ in range(3):
        other.tick()
    assert staged(other) == [] and set(other.node.stats) == {utils.unixfs_cid(LARGE[0])}


def test_sixteen_files_of_kind_2_run_at_once_and_the_next_starts_once_one_ends(tmp_path):
    net = net_of(tmp_path, *SMALL[:20], hold=True)
    net.tick()
    assert len(net.node.held) == order_rows.KIND2_RUNNING == 16
    first = net.node.held.pop(0)
    first()
    net.tick()
    assert len(net.node.held) == 16
    net.node.run_held()
    net.tick()
    net.node.run_held()
    net.tick()
    assert len(staged(net)) == 20


def test_a_row_answered_while_its_file_runs_ends_its_fetch_and_the_file_is_asked_for_no_more(tmp_path):
    net = net_of(tmp_path, LARGE[0], hold=True)
    net.tick()
    assert len(net.node.held) == 1
    net.store.objects["session.output.0.proof"] = frame(0, ack=0)
    net.tick()
    net.node.run_held()
    for _ in range(3):
        net.tick()
    assert net.node.held == [] and staged(net) == [] and net.node.puts == []
    assert net.run.state["inputs"]["acked"] == "1"


def test_a_root_one_byte_above_message_max_bytes_is_not_fetched_and_said_with_its_position(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = net_of(tmp_path, LARGE[0], LARGE[1], message_max=300_000)
    net.node.stated[utils.unixfs_cid(LARGE[1])] = 300_001
    for _ in range(3):
        net.tick()
    assert staged(net) == [name_of(LARGE[0])]
    assert utils.unixfs_cid(LARGE[1]) not in net.node.fetches
    lines = [r.getMessage() for r in caplog.records if "is not staged" in r.getMessage()]
    assert lines == [f"Order 7: the file of its input row 1 ({utils.unixfs_cid(LARGE[1])}) is not staged: its root "
                     f"states 300001 bytes, more than the 300000 of messageMaxBytes"]


def test_a_file_of_more_bytes_than_its_root_states_is_left_fetched_once_and_the_files_behind_it_start(tmp_path,
                                                                                                      caplog):
    net = net_of(tmp_path, LARGE[0], LARGE[1])
    cid = utils.unixfs_cid(LARGE[0])
    net.node.given[cid] = LARGE[0] + b"!"
    for _ in range(4):
        net.tick()
    assert net.node.fetches == [cid, utils.unixfs_cid(LARGE[1])] and staged(net) == [name_of(LARGE[1])]
    lines = [r.getMessage() for r in caplog.records if "its input row 0" in r.getMessage()]
    assert lines == [f"Order 7: the file of its input row 0 ({cid}) is not staged: it holds more than the 300000 "
                     f"bytes its root states"]


def test_a_raw_block_above_262144_bytes_and_bytes_of_another_tree_are_not_staged(tmp_path, caplog):
    raw = b"r" * 300_000
    pointer = (2, hashlib.sha256(raw).digest())
    net = net_of(tmp_path, SMALL[0])
    net.node.kubo[order_rows.pointer_cid(*pointer)] = raw
    net.add_input(input_row(1, pointer=pointer), block=1002)
    other = LARGE[2]
    net.node.file(other)
    net.node.given[utils.unixfs_cid(other)] = other[:-1] + b"!"
    net.add_input(input_row(2, other), block=1003)
    for _ in range(3):
        net.tick()
    assert staged(net) == [name_of(SMALL[0])]
    lines = [r.getMessage() for r in caplog.records if "is not staged" in r.getMessage()]
    assert any("input row 1" in line and "its raw block states 300000 bytes, more than 262144" in line
               for line in lines)
    assert any("input row 2" in line and "give another CID than the row's pointer" in line for line in lines)
    assert len(lines) == 2


def test_an_object_already_in_the_bucket_is_not_staged_again(tmp_path):
    net = net_of(tmp_path, SMALL[0])
    net.store.objects[name_of(SMALL[0])] = SMALL[0]
    net.tick()
    net.tick()
    assert net.node.fetches == [] and net.node.puts == []
    assert net.run.state["inputs"] == {"acked": "0", "staged": "1", "sizes": [len(SMALL[0])]}


def test_two_rows_of_one_pointer_are_one_object_removed_once_output_rows_ack_them_both(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = net_of(tmp_path, SMALL[0], SMALL[0], SMALL[1])
    net.tick()
    net.tick()
    assert net.node.puts == [name_of(SMALL[0]), name_of(SMALL[1])]
    assert net.run.state["inputs"]["sizes"] == [len(SMALL[0]), len(SMALL[0]), len(SMALL[1])]
    net.store.objects["session.output.0.proof"] = frame(0, ack=0)
    net.tick()
    assert net.node.removes == []
    net.store.objects["session.output.1.proof"] = frame(1, ack=1)
    for _ in range(3):
        net.tick()
    assert net.node.removes == [name_of(SMALL[0])]
    assert name_of(SMALL[1]) in net.store.objects
    assert [r.getMessage() for r in caplog.records if "is removed" in r.getMessage()] == [
        f"Order 7: {name_of(SMALL[0])} is removed from the bucket: output rows answer its input rows 0, 1"]


@pytest.mark.parametrize("removed", [False, True], ids=["the object stays", "the object goes all the same"])
def test_a_file_whose_removal_failed_is_asked_for_again_once_a_new_row_names_it(tmp_path, monkeypatch, removed):
    """Its one row acked, the file is to be removed and the store's answer
    fails; the row read at the next tick names it again: it is staged for
    that row, its object in the bucket taken as it stands or put again where
    the removal was made, and removed once that row is acked."""
    net = net_of(tmp_path, SMALL[0])
    net.tick()
    net.tick()
    name = name_of(SMALL[0])
    assert staged(net) == [name] and net.node.puts == [name]
    remove, answers = net.node.remove, []

    def failing(what):
        answers.append(what)
        if len(answers) > 1:
            return remove(what)
        if removed:
            net.store.objects.pop(what)
        return False, "the store gave no answer"
    monkeypatch.setattr(net.node, "remove", failing)
    net.store.objects["session.output.0.proof"] = frame(0, ack=0)
    net.tick()
    assert answers == [name]
    net.add_input(input_row(1, SMALL[0]), block=1011)
    net.chain.head = 1020
    for _ in range(3):
        net.tick()
    assert staged(net) == [name] and answers == [name] and net.run.state["inputs"]["staged"] == "3"
    assert net.node.puts == [name] * (2 if removed else 1)
    net.store.objects["session.output.1.proof"] = frame(1, ack=1)
    for _ in range(3):
        net.tick()
    assert staged(net) == [] and answers == [name, name]


def test_a_file_whose_fetch_the_last_ack_stopped_is_asked_for_again_where_a_new_row_names_it_before_its_end(tmp_path):
    net = net_of(tmp_path, LARGE[0], hold=True)
    net.tick()
    assert len(net.node.held) == 1
    net.store.objects["session.output.0.proof"] = frame(0, ack=0)
    net.tick()
    net.add_input(input_row(1, LARGE[0]), block=1011)
    net.chain.head = 1020
    net.tick()
    # The stopped fetch runs to its end, and is the only one of the file.
    assert len(net.node.held) == 1 and net.node.puts == []
    net.node.run_held()
    net.tick()
    net.node.run_held()
    net.tick()
    assert staged(net) == [name_of(LARGE[0])] and net.store.objects[name_of(LARGE[0])] == LARGE[0]


def test_the_acks_of_the_vectors_are_read_as_64_bits_and_a_replays_answer_ends_no_own_fetch(tmp_path):
    vectors = spec_json("agent-objects.json")["vectors"]["replayAcks"]
    assert len(vectors["cases"]) == 3
    for n, case in enumerate(vectors["cases"]):
        net = net_of(tmp_path / str(n), *[LARGE[p] for p in case["own"]], hold=True)
        for position, ack in enumerate(case["acks"]):
            net.store.objects[f"session.output.{position}.proof"] = frame(position, ack=int(ack))
        net.tick()
        files = net.run.rows.files
        own = sorted(p for p in case["own"] if files._live(files.files[files.names[p]]))
        answered = [order_rows.ack_of(frame_row(int(ack))) for ack in case["acks"]]
        replays = [p for p in case["replays"] if (order_rows.REPLAY, p) not in answered]
        assert (own, replays) == (case["expected"]["own"], case["expected"]["replays"]), case["name"]
    assert order_rows.REPLAY_ACK_BASE == int(spec_json("output-seal.json")["rows"]["replayAckBase"])
    assert order_rows.ack_of(frame_row(order_rows.NO_ACK)) is None


def frame_row(ack):
    return b"\x02" + ack.to_bytes(8, "big") + b"\x00" * 78 + b"\xee" * 32


def test_a_row_outside_the_output_layout_answers_nothing():
    assert order_rows.ack_of(frame_row(3)) == (order_rows.OWN, 3)
    assert order_rows.ack_of(frame_row(3)[:-1]) is None
    assert order_rows.ack_of(b"\x01" + frame_row(3)[1:]) is None
    layout = spec_json("session-rows.json")["layouts"]["outputV2"]
    assert layout["bytes"] == order_rows.OUTPUT_ROW_BYTES
    assert [f[1:3] for f in layout["fields"] if f[0] == "ack"] == [[1, 8]]
    assert [f[3] for f in spec_json("session-rows.json")["layouts"]["outputV2"]["fields"]][0] == "0x02"


def test_a_session_closed_while_files_run_asks_for_none(tmp_path):
    net = net_of(tmp_path, LARGE[0], SMALL[1], hold=True)
    net.tick()
    assert len(net.node.held) == 1
    net.session.closed_at = 1010
    net.tick()
    net.node.run_held()
    for _ in range(3):
        net.tick()
    assert net.node.held == [] and staged(net) == [] and net.run.rows.files.asked() is False
    assert net.node.fetches == [utils.unixfs_cid(LARGE[0])]


def test_a_file_not_in_hand_60_s_after_its_row_was_read_is_said_once_with_its_position(tmp_path, caplog):
    net = net_of(tmp_path, SMALL[0], SMALL[1])
    del net.node.kubo[utils.unixfs_cid(SMALL[1])]
    for _ in range(20):
        net.tick()
    lines = [r.getMessage() for r in caplog.records if "is not in hand" in r.getMessage()]
    assert lines == [f"Order 7: the file of its input row 1 ({utils.unixfs_cid(SMALL[1])}) is not in hand 60 s "
                     f"after its row was read"]


# ------------------------------------------- the sum of a session's files

def at_the_edge(tmp_path, inputs=None):
    """A Net whose run is taken up with the file of its first input row
    staged, of BEFORE bytes, sixteen full raw blocks below SESSION_BYTES;
    `inputs` what the run's file keeps of it, its size by its position where
    None."""
    state = order_run.run_state(7, "bucket", POX)
    state["inputs"] = inputs or {"acked": "0", "staged": "1", "sizes": [BEFORE]}
    net = Net(tmp_path, state=state)
    net.chain.head = 1010
    net.add_input(input_row(0, pointer=(3, hashlib.sha256(b"a file staged before").digest())), block=1001)
    return net


def name_next(net, data, stated=None):
    """The next input row, landed at block 1001, names the file `data`, which
    Kubo serves, its root stating `stated` bytes where given. Its
    position."""
    cid = net.node.file(data)
    if stated is not None:
        net.node.stated[cid] = stated
    position = len(net.session.inputs)
    net.add_input(input_row(position, data), block=1001)
    return position


def not_staged(caplog):
    return [r.getMessage() for r in caplog.records if "is not staged" in r.getMessage()]


def queue_on(net, kept, files, hold=True):
    """A queue of its own (order_rows.Files) on `net`'s run over an empty
    bucket, taken up from `kept`, and the rows after the last position `kept`
    names staged, each naming one of `files` ([(bytes, the size its root
    states)])."""
    net.store.objects.clear()
    net.node.held, net.node.hold = [], hold
    queue = order_rows.Files(net.run, net.node, kept)
    for position, (data, size) in enumerate(files, queue.staged.bit_length()):
        net.node.stated[net.node.file(data)] = size
        queue.add(position, input_row(position, data), 0)
    return queue


def test_no_file_of_a_later_position_takes_the_room_of_an_earlier_one_whatever_order_their_fetches_run_in(
        tmp_path, caplog):
    """Sixteen raw blocks that fill the sum to its last byte and the tree of
    the position after them run at once, in each of the seventeen orders in
    which the tree's fetch is the `place`-th to read its root: every raw
    block is staged; the tree is where no root before it is read yet, and is
    left where one is."""
    net = at_the_edge(tmp_path)
    for place in range(17):
        caplog.clear()
        queue = queue_on(net, {"acked": "0", "staged": "1", "sizes": [BEFORE]},
                         [(data, BLOCK) for data in SMALL[:16]] + [(LARGE[0], 16 * BLOCK)])
        queue.tick(0)
        fetches, net.node.held = net.node.held, []
        assert len(fetches) == 17
        fetches.insert(place, fetches.pop())
        for fetch in fetches:
            fetch()
        queue.tick(0)
        assert set(staged(net)) == {name_of(d) for d in SMALL[:16]} | ({name_of(LARGE[0])} if not place else set()), place
        assert queue.kept()["sizes"] == [BEFORE] + [BLOCK] * 16 + ([] if place else [16 * BLOCK])
        assert not_staged(caplog) == ([] if not place else [
            f"Order 7: the file of its input row 17 ({utils.unixfs_cid(LARGE[0])}) is not staged: with its 4194304 "
            f"bytes the files of the input rows from position 0 to 17 hold more than 1073741824 bytes together"])
        queue.tick(0)
        assert net.node.held == []


def test_a_file_two_rows_name_is_staged_where_the_sum_to_the_lower_takes_it_and_counts_at_both(tmp_path, caplog):
    net = at_the_edge(tmp_path)
    assert name_next(net, LARGE[0], stated=12 * BLOCK) == 1
    name_next(net, SMALL[0], stated=BLOCK)
    assert name_next(net, LARGE[0]) == 3
    name_next(net, SMALL[1], stated=BLOCK)
    for _ in range(3):
        net.tick()
    assert set(staged(net)) == {name_of(LARGE[0]), name_of(SMALL[0])}
    assert net.run.state["inputs"]["sizes"][1:] == [12 * BLOCK, BLOCK, 12 * BLOCK]
    (line,) = not_staged(caplog)
    assert line.startswith("Order 7: the file of its input row 4 ") and "from position 0 to 4 hold more" in line


def test_a_file_whose_lower_row_is_answered_is_held_to_the_sum_of_its_higher_one(tmp_path, caplog):
    net = at_the_edge(tmp_path)
    name_next(net, LARGE[0], stated=12 * BLOCK)
    name_next(net, LARGE[0])
    net.store.objects["session.output.0.proof"] = frame(0, ack=1)
    for _ in range(3):
        net.tick()
    assert staged(net) == [] and net.node.fetches == []
    (line,) = not_staged(caplog)
    assert line.startswith("Order 7: the file of its input row 1, 2 ") and "from position 0 to 2 hold more" in line


def test_a_file_left_for_the_sum_is_staged_once_a_row_at_a_lower_position_names_it(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = at_the_edge(tmp_path)
    files = order_rows.Files(net.run, net.node, {"acked": "0", "staged": "2", "sizes": [0, BEFORE]})
    cid = net.node.file(LARGE[0])
    net.node.stated[cid] = 17 * BLOCK
    files.add(4, input_row(4, LARGE[0]), 0)
    for _ in range(3):
        files.tick(0)
    assert staged(net) == [] and len(not_staged(caplog)) == 1 and net.node.stats == [cid]
    files.add(0, input_row(0, LARGE[0]), 0)
    for _ in range(2):
        files.tick(0)
    assert staged(net) == [name_of(LARGE[0])]
    assert files.kept()["sizes"] == [17 * BLOCK, BEFORE, 0, 0, 17 * BLOCK]
    assert (f"Order 7: the file of its input row 4, 0 ({cid}) is asked for again: the files of the input rows from "
            f"position 0 to its first not answered hold 1073741824 bytes together at the most") in caplog.messages


def test_a_root_not_read_and_a_row_that_names_no_file_count_0(tmp_path, caplog):
    net = at_the_edge(tmp_path)
    unserved = name_next(net, SMALL[0], stated=BLOCK)
    net.add_input(input_row(2, pointer=(1, b"\x07" * 32)), block=1001)
    del net.node.kubo[utils.unixfs_cid(SMALL[0])]
    for data in SMALL[1:17]:
        name_next(net, data, stated=BLOCK)
    for _ in range(4):
        net.tick()
    assert set(staged(net)) == {name_of(d) for d in SMALL[1:17]}
    # Served at last, its own sum counts nothing of the positions after it.
    net.node.file(SMALL[0])
    for _ in range(2):
        net.tick()
    assert name_of(SMALL[0]) in staged(net) and not_staged(caplog) == []
    assert net.run.state["inputs"]["sizes"][unserved:] == [BLOCK, 0] + [BLOCK] * 16


def test_a_file_the_queue_leaves_counts_0(tmp_path, caplog):
    """A tree whose bytes are not the ones its root names, one above
    messageMaxBytes and a raw block above 262,144 bytes, of each of which
    Kubo states a size: the sixteen raw blocks after them are staged."""
    net = at_the_edge(tmp_path)
    name_next(net, LARGE[0], stated=16 * BLOCK)
    net.node.given[utils.unixfs_cid(LARGE[0])] = LARGE[1]
    name_next(net, LARGE[2], stated=20_971_521)
    name_next(net, SMALL[20], stated=BLOCK + 1)
    for data in SMALL[:16]:
        name_next(net, data, stated=BLOCK)
    for _ in range(6):
        net.tick()
    assert set(staged(net)) == {name_of(d) for d in SMALL[:16]} and len(not_staged(caplog)) == 3
    assert net.run.state["inputs"]["sizes"][1:] == [0, 0, 0] + [BLOCK] * 16


def test_a_run_taken_up_at_the_edge_sums_as_the_process_before_it(tmp_path, caplog):
    net = at_the_edge(tmp_path)
    queue_file = str(tmp_path / "sends_31337.json")
    net.queue.take_up(queue_file)
    name_next(net, LARGE[0], stated=7 * BLOCK)
    name_next(net, LARGE[0])
    name_next(net, SMALL[0], stated=BLOCK)
    for _ in range(3):
        net.tick()
    before = net.run.state["inputs"]
    assert before["sizes"] == [BEFORE, 7 * BLOCK, 7 * BLOCK, BLOCK] and "bytes" not in before
    net.queue._keep_file()
    assert net.restart(queue_file)["inputs"] == before
    name_next(net, LARGE[0])
    name_next(net, SMALL[1], stated=BLOCK)
    name_next(net, SMALL[2], stated=BLOCK)
    for _ in range(3):
        net.tick()
    # Position 4 names the file of 1 and counts its size; 5 passes the sum by
    # the sizes the file of the run before it held.
    assert net.run.state["inputs"]["sizes"] == before["sizes"] + [7 * BLOCK]
    assert [line.split(" (")[0] for line in not_staged(caplog)] == [
        "Order 7: the file of its input row 5", "Order 7: the file of its input row 6"]


def test_a_run_file_without_the_sizes_counts_its_bytes_as_those_of_the_positions_it_names_staged(tmp_path, caplog):
    older = {"acked": "0", "staged": "1", "bytes": BEFORE}
    net = at_the_edge(tmp_path, inputs=older)
    queue_file = str(tmp_path / "sends_31337.json")
    net.queue.take_up(queue_file)
    for data in SMALL[:17]:
        name_next(net, data, stated=BLOCK)
    for _ in range(4):
        net.tick()
    kept = {"acked": "0", "staged": format((1 << 17) - 1, "x"), "sizes": [0] + [BLOCK] * 16, "bytes": BEFORE}
    assert net.run.state["inputs"] == kept
    assert [line.split(" (")[0] for line in not_staged(caplog)] == ["Order 7: the file of its input row 17"]
    # The next process reads the number back beside the sizes.
    net.queue._keep_file()
    caplog.clear()
    assert net.restart(queue_file)["inputs"] == kept
    name_next(net, SMALL[17], stated=BLOCK)
    for _ in range(2):
        net.tick()
    assert [line.split(" (")[0] for line in not_staged(caplog)] == [
        "Order 7: the file of its input row 17", "Order 7: the file of its input row 18"]


def test_the_bytes_of_a_run_file_without_the_sizes_are_in_no_sum_below_the_last_position_it_names_staged(tmp_path,
                                                                                                         caplog):
    net = at_the_edge(tmp_path)
    older = {"acked": "0", "staged": "6", "bytes": order_rows.SESSION_BYTES}
    files = order_rows.Files(net.run, net.node, older)
    for position, data in ((0, LARGE[0]), (3, LARGE[1])):
        net.node.file(data)
        files.add(position, input_row(position, data), 0)
        for _ in range(2):
            files.tick(0)
    assert staged(net) == [name_of(LARGE[0])]
    assert [line.split(" (")[0] for line in not_staged(caplog)] == ["Order 7: the file of its input row 3"]


def test_every_file_the_members_sum_takes_is_staged_in_any_order_of_the_fetches(tmp_path, monkeypatch):
    """Forty sessions of thirty rows of files of 20 to 400 bytes, some named
    by two or three rows, under a sum of 3,000 bytes: the members take a file
    at a position where the sizes from position 0 to it do not pass the sum,
    each position counted; the queue stages each of them, the fetches that
    run ended in an order of their own at each tick."""
    monkeypatch.setattr(order_rows, "SESSION_BYTES", 3000)
    net = Net(tmp_path)
    for seed in range(40):
        rng = random.Random(seed)
        files = [b"%d of %d" % (n, seed) for n in range(24)]
        sizes = {data: rng.randrange(20, 401) for data in files}
        named = files + rng.choices(files, k=6)
        rng.shuffle(named)
        queue = queue_on(net, None, [(data, sizes[data]) for data in named])
        taken, together = set(), 0
        for data in named:
            together += sizes[data]
            if together <= 3000:
                taken.add(name_of(data))
        for _ in range(40):
            queue.tick(0)
            fetches, net.node.held = net.node.held, []
            rng.shuffle(fetches)
            count = rng.randrange(len(fetches) + 1)
            net.node.held = fetches[count:]
            for fetch in fetches[:count]:
                fetch()
        net.node.run_held()
        queue.tick(0)
        assert taken and taken <= set(staged(net)) and len(taken) < len(files), seed


def test_a_run_file_of_the_inputs_reads_back_and_one_of_another_form_is_none():
    state = order_run.run_state(7, "bucket", "0x" + "ab" * 20)
    full = [order_rows.SESSION_BYTES + 1] * order_rows.SESSION_ROW_BOUND
    for good in ({"acked": "5", "staged": "ff", "sizes": [1, 0, 3]}, {"acked": "5", "staged": "ff", "bytes": 12},
                 {"acked": "5", "staged": "ff", "sizes": [], "bytes": 12},
                 {"acked": "f" * 256, "staged": "f" * 256, "sizes": full}):
        state["inputs"] = good
        text = order_run.run_text(state)
        assert order_run.run_of(text.encode(), 7, "0x" + "ab" * 20) == state
        assert len(text) < order_run.RUN_FILE_MAX_BYTES // 4
    for bad in ({"acked": "5", "staged": "ff"}, {"acked": "G", "staged": "ff", "sizes": [1]},
                {"acked": "5", "staged": "f" * 257, "sizes": [1]}, {"acked": "5", "staged": "ff", "bytes": -1},
                {"acked": "5", "staged": "ff", "sizes": [1, -1]}, {"acked": "5", "staged": "ff", "sizes": [1.0]},
                {"acked": "5", "staged": "ff", "sizes": {"0": 1}}, {"acked": "5", "staged": "ff", "sizes": full + [1]},
                {"acked": "5", "staged": "ff", "sizes": [order_rows.SESSION_BYTES + 2]},
                {"acked": "5", "staged": "ff", "sizes": [], "more": 1}, {"staged": "ff", "sizes": [1]}):
        state["inputs"] = bad
        assert order_run.run_of(order_run.run_text(state).encode(), 7, "0x" + "ab" * 20) is None
    before = {name: value for name, value in order_run.run_state(7, "bucket", "0x" + "ab" * 20).items()
              if name not in order_run.ROWS_MEMBERS + (order_run.ENDS_MEMBER,)}
    assert len(before) == 15
    taken = order_run.run_of(json.dumps(before).encode(), 7, "0x" + "ab" * 20)
    assert taken["inputs"] is None and taken[order_run.ENDS_MEMBER] == {}


def test_the_figures_of_the_queue_are_the_specifications():
    objects = spec_json("agent-objects.json")
    writer = objects["input"]["writer"]
    assert "one of kind 2 while fewer than sixteen run" in writer and order_rows.KIND2_RUNNING == 16
    # A row's stored object is read within fileMaxBytes alone, and every
    # answer is pinned whatever the sum; SESSION_BYTES bounds the order's
    # inputs and its states together.
    assert objects["bounds"]["table"][3]["agent"] == "fileMaxBytes of the parameter set in force at the order's approval"
    assert "it pins every answer it adds, whatever the sum of the answers it read" in objects["output"]["reader"]
    assert f"{order_rows.SESSION_BYTES:,} bytes together" in objects["states"]["rule"][2]
    assert f"{order_rows.SESSION_BYTES:,} bytes of the order's inputs together" in spec_json("session-rows.json")[
        "suite2Inputs"]["served"]
    assert order_rows.RAW_BLOCK_BYTES == 262_144
    members = spec_json("result-fields.json")["v6"]["membersChecks"]
    assert members["rowBound"] == order_rows.SESSION_ROW_BOUND
    files = json.dumps(spec_json("verdict-word.json")["memberRecords"]["sessionFiles"])
    import constants
    assert f"({constants.SESSION_MESSAGE_MAX_BYTES:,} where there is none)" in files
    assert spec_json("agent-objects.json")["bounds"]["table"][1]["agent"] == order_rows.FRAME_BOUND
    assert spec_json("agent-objects.json")["bounds"]["table"][-1]["agent"] == order_rows.ROWS_A_TICK


class Answer:
    """Kubo's streamed answer: its pieces, and whether it was closed."""

    def __init__(self, pieces):
        self.pieces = pieces
        self.closed = False

    def iter_content(self, size):
        for piece in self.pieces:
            assert len(piece) <= size
            yield piece

    def close(self):
        self.closed = True


def storage_answering(pieces):
    storage = utils.Storage.__new__(utils.Storage)
    calls = []

    def api_call(command, params=None, stream=False, timeout=None, **kwargs):
        calls.append((command, params, stream))
        storage.answer = Answer(pieces)
        return storage.answer
    storage._api_call = api_call
    return storage, calls


def test_own_file_writes_kubos_bytes_within_its_bound_and_ends_where_it_is_stopped(tmp_path):
    cid = utils.unixfs_cid(b"abcdef")
    storage, calls = storage_answering([b"abc", b"def"])
    path = tmp_path / "file"
    assert storage.own_file(cid, str(path), 6, lambda: False) == 6 and path.read_bytes() == b"abcdef"
    assert calls == [("cat", {"arg": cid, "timeout": f"{utils.Storage.OWN_FILE_SECONDS}s"}, True)]
    assert storage.answer.closed
    with pytest.raises(utils.BoundReached):
        storage.own_file(cid, str(path), 5, lambda: False)
    assert path.read_bytes() == b"abc" and storage.answer.closed
    asked = []
    assert storage.own_file(cid, str(path), 6, lambda: asked.append(1) or len(asked) > 1) is None
    with pytest.raises(ValueError):
        storage.own_file(cid.upper(), str(path), 6, lambda: False)


def test_object_size_answers_the_stores_size_and_none_for_an_object_not_there():
    service = swift_stream_service.SwiftStreamService.__new__(swift_stream_service.SwiftStreamService)

    def stat(bucket, name):
        if name == "there":
            return SimpleNamespace(size=12, etag="etag")
        raise S3Error(code="NoSuchKey", message="the stand-in's error", resource=None, request_id=None,
                      host_id=None, response=None)
    service.client = SimpleNamespace(stat_object=stat)
    assert service.object_size("bucket", "there") == 12
    assert service.object_size("bucket", "not there") is None
