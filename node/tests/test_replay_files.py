"""The replays' files in the queue of an order's files (order_rows.Files,
Replays and Service of a reserved order that succeeded a window): they
stand before the order's own files, in the order of the predecessor's
positions, under the queue's one rule, and behind them from the first output
row that answers an own input, holding no own file and no state's fetch back
from then on; each is asked for until an output row acks 2^63 + p (an
answer, the notice 54 alike), a read of the predecessor shows its input
answered, it is left or the run ends; fetched and bounded as an own input's
file, its bytes in no sum of the session's messages; an object already in
the bucket is not staged again and none is removed; agent-objects.json
vectors.replayAcks whole through a queue that holds the cases' replays
beside their own inputs; a process started again reads the acks of the rows
that landed before it from their logs, also where its first read of the
session gives no answer (agent-objects.json input.replay.reads, its last
entry). On rows_net's stand-ins."""
import logging

import order_rows
import utils
from chain_stand_in import Revert
from litvm_spec import spec_json
from rows_net import NO_WINDOW, ORDER, POX, Net, frame, input_row, output_row, pointer_of

PREDECESSOR = 6
SMALL = [b"a replayed message %d" % n for n in range(20)]
LARGE = [bytes([97 + n]) * 300_000 for n in range(4)]
OWN = [b"an own message %d" % n for n in range(20)]


def successor(tmp_path, replays=(), own=(), hold=False, answered=()):
    """A Net whose ORDER is reserved and succeeds PREDECESSOR's window, at
    head 1010: the predecessor's input rows naming the files `replays`
    (bytes, each served by Kubo), its output rows answering the positions
    `answered`; ORDER's own input rows naming `own`, landed at 1001; its
    fetches held where `hold`."""
    net = Net(tmp_path, windows=True)
    net.node.hold = hold
    net.chain.head = 1010
    net.reserve(succeeded=lambda block: dict(NO_WINDOW, predecessor=PREDECESSOR, successorPlaced=True,
                                             successor=ORDER, fromBlock=5000, toBlock=5100))
    net.predecessor(PREDECESSOR, 800)
    for position, data in enumerate(replays):
        net.node.file(data)
        net.add_input(input_row(position, data, order=PREDECESSOR), block=900 + position, order=PREDECESSOR)
    for position in answered:
        net.add_output(output_row(position), 950, order=PREDECESSOR)
    for position, data in enumerate(own):
        net.node.file(data)
        net.add_input(input_row(position, data), block=1001)
    return net


def replay(position):
    return f"session.replay.{position}"


def own_name(data):
    kind, digest = pointer_of(data)
    return f"session.input.{kind}.{digest.hex()}"


def cid(data):
    return utils.unixfs_cid(data)


def test_the_replays_files_start_before_the_orders_own_in_the_predecessors_order(tmp_path):
    net = successor(tmp_path, replays=SMALL[:3], own=OWN[:1], hold=True)
    net.tick()
    net.node.run_held()
    assert net.node.fetches == [cid(SMALL[0]), cid(SMALL[1]), cid(SMALL[2]), cid(OWN[0])]
    net.tick()
    assert [net.store.objects.get(replay(p)) for p in range(3)] == SMALL[:3]
    assert net.store.objects[own_name(OWN[0])] == OWN[0]


def test_the_acks_of_the_vectors_through_a_queue_of_replays_beside_own_inputs(tmp_path):
    """The predecessor's inputs 0 to 2, of which it answered all but the
    cases' replays; the order's own inputs of the case; the output rows'
    acks of the case: the fetches that go on, own and replays."""
    vectors = spec_json("agent-objects.json")["vectors"]["replayAcks"]
    assert len(vectors["cases"]) == 3
    for n, case in enumerate(vectors["cases"]):
        answered = [p for p in range(3) if p not in case["replays"]]
        net = successor(tmp_path / str(n), replays=SMALL[:3], own=[OWN[p] for p in case["own"]], hold=True,
                        answered=answered)
        for position, ack in enumerate(case["acks"]):
            net.store.objects[f"session.output.{position}.proof"] = frame(position, ack=int(ack))
        net.tick()
        files = net.run.rows.files
        own = [p for p in case["own"] if files._live(files.files[files.names[p]])]
        replays = [p for p in case["replays"] if files._live(files.files[files.replay_names[p]])]
        assert (own, replays) == (case["expected"]["own"], case["expected"]["replays"]), case["name"]


def test_a_replay_of_kind_3_nobody_serves_holds_the_own_file_behind_it_until_a_row_acks_its_replay(tmp_path):
    net = successor(tmp_path, replays=LARGE[:1], own=OWN[:1])
    del net.node.kubo[cid(LARGE[0])]
    for _ in range(3):
        net.tick()
    assert cid(OWN[0]) not in net.node.stats and net.run.rows.files.asked()
    net.store.objects["session.output.0.proof"] = frame(0, ack=order_rows.REPLAY_ACK_BASE)
    net.tick()
    net.tick()
    assert net.store.objects[own_name(OWN[0])] == OWN[0]
    assert replay(0) not in net.store.objects and 0 in net.run.rows.files.replay_done


def test_the_notice_54_of_a_replay_ends_its_fetch_as_an_answer_does(tmp_path):
    """The notice 54 is an output row with no object whose ack is 2^63 + p:
    the replay's fetch ends at it, and the own file behind starts."""
    net = successor(tmp_path, replays=LARGE[:2], own=OWN[:1])
    for data in LARGE[:2]:
        del net.node.kubo[cid(data)]
    net.tick()
    for position in range(2):
        net.store.objects[f"session.output.{position}.proof"] = frame(
            position, ack=order_rows.REPLAY_ACK_BASE + position, kind=0)
    net.tick()
    net.tick()
    assert net.store.objects[own_name(OWN[0])] == OWN[0]
    assert sorted(net.run.rows.files.replay_done) == [0, 1]


def test_an_own_inputs_ack_with_two_replays_still_asked_for_puts_them_behind_the_own_files(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = successor(tmp_path, replays=LARGE[:2], own=[OWN[0], LARGE[2]])
    for data in LARGE[:2]:
        del net.node.kubo[cid(data)]
    net.store.objects["state.want." + cid(SMALL[9])] = cid(SMALL[9]).encode()
    net.node.file(SMALL[9])
    for _ in range(2):
        net.tick()
    files = net.run.rows.files
    assert cid(LARGE[2]) not in net.node.stats and files.asked() and net.node.listings == []
    net.store.objects["session.output.0.proof"] = frame(0, ack=0)
    for _ in range(3):
        net.tick()
    assert net.store.objects[own_name(LARGE[2])] == LARGE[2]
    assert net.node.listings and net.store.objects["state." + cid(SMALL[9]) + ".enc"] == SMALL[9]
    assert not files.asked() and files.precedence is False
    # The replays are still asked for, behind the own files.
    stats = net.node.stats.count(cid(LARGE[0]))
    net.tick()
    assert net.node.stats.count(cid(LARGE[0])) == stats + 1
    assert [r.getMessage() for r in caplog.records if "stand behind" in r.getMessage()] == [
        f"Order {ORDER}: an output row answers its own input: the files of the replays still asked for stand "
        f"behind its own and hold nothing back"]


def test_sixteen_replays_of_kind_2_run_before_an_own_file_which_starts_once_one_ends(tmp_path):
    net = successor(tmp_path, replays=SMALL[:16], own=OWN[:1], hold=True)
    net.tick()
    assert len(net.node.held) == order_rows.KIND2_RUNNING == 16
    net.node.held.pop(0)()
    net.tick()
    assert len(net.node.held) == 16
    net.node.run_held()
    assert net.node.fetches[-1] == cid(OWN[0])


def test_a_replays_object_already_in_the_bucket_is_not_staged_again_and_none_is_removed(tmp_path):
    net = successor(tmp_path, replays=SMALL[:1])
    net.store.objects[replay(0)] = SMALL[0]
    net.tick()
    net.tick()
    assert net.node.fetches == [] and net.node.puts == []
    net.store.objects["session.output.0.proof"] = frame(0, ack=order_rows.REPLAY_ACK_BASE)
    for _ in range(3):
        net.tick()
    assert net.node.removes == [] and net.store.objects[replay(0)] == SMALL[0]
    assert net.run.state["inputs"] == {"acked": "0", "staged": "0", "sizes": []}


def test_a_root_one_byte_above_message_max_bytes_and_bytes_of_another_tree_are_not_staged(tmp_path, caplog):
    net = successor(tmp_path, replays=[LARGE[0], LARGE[1]])
    net.node.message_max = 300_000
    net.node.stated[cid(LARGE[0])] = 300_001
    net.node.given[cid(LARGE[1])] = LARGE[1][:-1] + b"!"
    for _ in range(3):
        net.tick()
    assert [name for name in net.store.objects if name.startswith("session.replay.")] == []
    lines = [r.getMessage() for r in caplog.records if "is not staged" in r.getMessage()]
    assert lines == [f"Order {ORDER}: the file of the input 0 of order {PREDECESSOR} ({cid(LARGE[0])}) is not staged: "
                     f"its root states 300001 bytes, more than the 300000 of messageMaxBytes",
                     f"Order {ORDER}: the file of the input 1 of order {PREDECESSOR} ({cid(LARGE[1])}) is not staged: "
                     f"its 300000 bytes give another CID than the row's pointer"]


def test_a_replays_file_of_more_bytes_than_its_root_states_is_left_fetched_once_and_the_next_one_starts(tmp_path,
                                                                                                        caplog):
    net = successor(tmp_path, replays=LARGE[:2])
    net.node.given[cid(LARGE[0])] = LARGE[0] + b"!"
    for _ in range(4):
        net.tick()
    assert net.node.fetches == [cid(LARGE[0]), cid(LARGE[1])]
    assert replay(0) not in net.store.objects and net.store.objects[replay(1)] == LARGE[1]
    lines = [r.getMessage() for r in caplog.records if "is not staged" in r.getMessage()]
    assert lines == [f"Order {ORDER}: the file of the input 0 of order {PREDECESSOR} ({cid(LARGE[0])}) is not staged: "
                     f"it holds more than the 300000 bytes its root states"]


def test_a_read_of_the_predecessor_that_shows_the_input_answered_ends_its_running_fetch(tmp_path):
    net = successor(tmp_path, replays=LARGE[:1], hold=True)
    net.tick(mine=True)
    assert len(net.node.held) == 1
    net.add_output(output_row(0), net.chain.head, order=PREDECESSOR)
    net.tick(mine=True)
    net.node.run_held()
    for _ in range(2):
        net.tick(mine=True)
    assert net.node.puts == [] and replay(0) not in net.store.objects
    assert 0 in net.run.rows.files.replay_done


def test_a_second_input_of_one_name_is_staged_where_the_first_was_answered_before_its_file_was_in_hand(tmp_path):
    """Two inputs of the predecessor of one seq name one object. The first is
    answered while its file's fetch runs, and the second, of another file,
    read after that fetch ended: the object holds the second's file."""
    net = successor(tmp_path, replays=LARGE[:1], hold=True)
    net.tick(mine=True)
    assert len(net.node.held) == 1
    net.add_output(output_row(0), net.chain.head, order=PREDECESSOR)
    net.tick(mine=True)
    net.node.run_held()
    net.tick(mine=True)
    assert net.node.puts == []
    net.node.file(SMALL[0])
    net.add_input(input_row(1, SMALL[0], order=PREDECESSOR, seq=0), block=net.chain.head, order=PREDECESSOR)
    for _ in range(3):
        net.tick(mine=True)
        net.node.run_held()
    assert net.store.objects.get(replay(0)) == SMALL[0] and net.node.puts == [replay(0)]


def test_a_want_found_while_a_replays_file_runs_is_fetched_once_it_is_in_hand(tmp_path):
    net = successor(tmp_path, replays=LARGE[:1], hold=True)
    net.store.objects["state.want." + cid(SMALL[9])] = cid(SMALL[9]).encode()
    net.node.file(SMALL[9])
    net.tick()
    assert net.node.listings == []
    net.node.run_held()
    net.tick()
    net.node.run_held()
    net.tick()
    assert net.node.listings and net.store.objects["state." + cid(SMALL[9]) + ".enc"] == SMALL[9]


def test_own_messages_up_to_their_sum_beside_replays_leave_no_own_file_for_a_replays_bytes(tmp_path, monkeypatch,
                                                                                          caplog):
    monkeypatch.setattr(order_rows, "SESSION_BYTES", len(OWN[0]) + len(OWN[1]))
    net = successor(tmp_path, replays=LARGE[:2], own=OWN[:2])
    for _ in range(4):
        net.tick()
    assert [net.store.objects.get(replay(p)) for p in range(2)] == LARGE[:2]
    assert [net.store.objects.get(own_name(d)) for d in OWN[:2]] == OWN[:2]
    assert net.run.rows.files.sizes == {0: len(OWN[0]), 1: len(OWN[1])}
    assert not [r for r in caplog.records if "is not staged" in r.getMessage()]


def test_a_process_started_again_asks_for_no_replay_answered_before_it_and_for_the_other(tmp_path):
    """Neither replay is served before the restart; an output row of the
    order acks the replay of position 0 (a notice 54) and lands; the
    process ends and starts again, and the file of position 1 comes: the
    acks of the landed rows are read from their logs, the replay of
    position 0 is asked for no more and that of position 1 is staged."""
    net = successor(tmp_path, replays=SMALL[:2])
    queue_file = str(tmp_path / "sends_31337.json")
    net.queue.take_up(queue_file)
    for data in SMALL[:2]:
        del net.node.kubo[cid(data)]
    net.tick(mine=True)
    net.stage(0, ack=order_rows.REPLAY_ACK_BASE)
    for _ in range(4):
        net.tick(mine=True)
    assert len(net.session.outputs) == 1
    net.queue._keep_file()
    net.restart(queue_file)
    net.node.file(SMALL[0])
    net.node.file(SMALL[1])
    stats = len(net.node.stats)
    for _ in range(4):
        net.tick(mine=True)
    asked = net.node.stats[stats:]
    assert cid(SMALL[0]) not in asked and cid(SMALL[1]) in asked
    assert replay(0) not in net.store.objects and net.store.objects[replay(1)] == SMALL[1]
    assert net.run.rows.files.replay_done == {0} and net.run.rows.replays.landed is None


def test_a_run_taken_up_whose_first_read_of_its_session_gives_no_answer_reads_the_landed_acks_first(tmp_path):
    """The order's session holds two landed output rows, one acking the
    replay of position 0 (2^63 + 0) and one the order's own input 0; at the
    run's first tick its windows are read and sessionOf gives no answer. At
    the next tick nothing is staged before the acks of the landed rows are
    read: the replay of position 0 is not staged or asked for, own input 0
    is not fetched, and the replay of position 1 stands behind own input
    1."""
    net = successor(tmp_path, replays=SMALL[:2], own=OWN[:2], hold=True)
    net.add_output(output_row(order_rows.REPLAY_ACK_BASE), 1002)
    net.add_output(output_row(0), 1003)
    answered = net.chain.contracts[POX.lower()].answers["sessionOf"]
    silent = [True]
    net.chain.answer(POX, "sessionOf", lambda args, block: Revert("header not found")
                     if silent[0] and args[0] == ORDER else answered(args, block))
    net.tick()
    rows = net.run.rows
    assert rows.replays is not None and rows.first_frame is None and net.node.fetches == []
    silent[0] = False
    net.tick()
    net.node.run_held()
    assert rows.first_frame == 2 and rows.replays.landed is None
    assert 0 not in rows.files.replay_names and 0 in rows.files.replay_done and rows.files.precedence is False
    assert net.node.fetches == [cid(OWN[1]), cid(SMALL[1])]
    assert cid(SMALL[0]) not in net.node.stats


def test_the_replays_reads_are_four_the_last_the_orders_own_output_rows_once():
    reads = spec_json("agent-objects.json")["input"]["replay"]["reads"]
    assert len(reads) == 4 and reads[3].startswith("the order's own OutputRow logs, once")
