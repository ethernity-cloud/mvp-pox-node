"""The members' running count of the files of an order's output rows
(order_rows.RowsCount, Service.stop; etny-node.py __rows_counted,
__file_window_end): every row sessionOf counts is in it, in its position's
order, the rows whose sends were mined while no process ran among them, each
from the block of its OutputRow log, its own pointer and the StateCommitted
logs of its transaction, its objects' sizes as the order's folder, the bucket
or Kubo gives them. A run file whose rows hold no `counted` is counted anew.
Where the count is not complete at the run's end the members' window stands
with no end, its pins asked and Kubo's collection held, until a look whose
reads answer; one that counts no file is over then. On rows_net's chain and
test_ended_order_run's processes."""
import json
import time

import pytest

import order_rows
import order_run
import utils
from rows_net import LOG, ORDER, POX, TASK_WALLET, Net, pointer_of
from test_ended_order_run import started
from test_order_bucket import store_at
from test_order_run import agent
from test_registry_answers import Listener, loopback
from test_run_file import start_state
from test_session_whole import record, stage_records

ANSWERS = [b"the answer of step %d" % n * (n + 1) for n in range(3)]
STATE = b"state 0"
RESULT = b"the result of the session" * 20_000
LIMIT = order_run.unset_limit(31337)
VALIDATORS = 3


def counted(net, sizes, validators=VALIDATORS):
    """The count over the rows of the net's session with `validators`, each
    at its block's time, `sizes` the sizes of each one's objects in their
    order."""
    done = None
    for (block, _), of in zip(net.session.outputs, sizes):
        for size in of:
            done = order_rows.file_done(done, net.chain.time_of(block), size, validators)
    return done


def ticks_until(net, done):
    for _ in range(40):
        if done():
            return
        net.tick(mine=True)
    raise AssertionError(f"{net.run.state} {net.run.said}")


def one_row_counted_and_two_out(p):
    """Row 0 landed and counted; row 1, which commits a state, and row 2 out
    at the process's end, and mined while none runs, in one block."""
    net = p.net
    net.stage(0, data=ANSWERS[0])
    ticks_until(net, lambda: net.run.state["rows"][order_rows.COUNTED_MEMBER] == 1)
    stage_records(net, 1, order_rows.NO_ACK, [record(0)], data=ANSWERS[1])
    net.stage(2, data=ANSWERS[2])
    for _ in range(10):
        net.run.tick()
        net.queue.step()
        net.clock.t += order_run.TICK_SECONDS
    assert len(net.chain.pool) == 2 and len(net.session.outputs) == 1
    net.chain.mine()
    assert len(net.session.outputs) == 3 and p.run_file()["rows"][order_rows.COUNTED_MEMBER] == 1


SIZES = [[len(ANSWERS[0])], [len(ANSWERS[1]), len(STATE)], [len(ANSWERS[2])]]


@pytest.mark.parametrize("form", ["with the rows counted", "without them"])
def test_the_rows_mined_while_no_process_ran_are_in_the_count_and_the_window_ends_after_every_row_and_the_result(
        started, form):
    p = started
    one_row_counted_and_two_out(p)
    if form == "without them":
        state = json.loads(p.net.run_file.read_text())
        del state["rows"][order_rows.COUNTED_MEMBER]
        state["rows"]["done"] += 1000
        p.net.run_file.write_text(order_run.run_text(state))
        assert p.run_file()["rows"] == {"next": 3, "done": state["rows"]["done"], "validators": VALIDATORS}
    p.net.finish(3, result=RESULT)
    p.again()
    state = p.run_file()
    assert state["end"][0] == order_run.POSTED
    done = counted(p.net, SIZES)
    assert state["rows"] == {"next": 3, "done": done, "validators": VALIDATORS, "counted": 3}
    assert state["window"]["end"] == order_rows.file_done(done, state["posted_at"], len(RESULT), VALIDATORS) + LIMIT


def test_a_row_mined_in_the_last_block_before_the_orders_end_is_in_the_count(tmp_path):
    net = Net(tmp_path / "order")
    net.run.window_limit = lambda: LIMIT
    net.stage(0, data=ANSWERS[0])
    for _ in range(3):
        net.run.tick()
        net.queue.step()
        net.clock.t += order_run.TICK_SECONDS
    net.chain.mine()
    net.end()
    net.run.read_at = None
    assert net.run.tick() is not None
    assert net.run.state["rows"]["done"] == counted(net, SIZES[:1]) and net.run.state["rows"]["counted"] == 1
    assert net.run.state["window"]["end"] is None


def test_a_row_seen_to_land_waits_for_the_rows_before_it_whose_logs_give_no_answer(tmp_path):
    """Rows 0 and 1 landed while no process ran; row 2 lands while their logs
    are not read: the count stands until they are, and enters the three in
    their order."""
    net = Net(tmp_path / "order")
    rows = [net.stage(0, data=ANSWERS[0]), stage_records(net, 1, order_rows.NO_ACK, [record(0)], data=ANSWERS[1])]
    net.add_output(rows[0], 990)
    net.add_output(rows[1], 995)
    net.chain.logs[-1]["transactionHash"] = net.chain.logs[-2]["transactionHash"]
    kind, digest = pointer_of(STATE)
    net.chain.emit("0x" + "e5" * 20, "StateCommitted", 995, transaction=net.chain.logs[-1]["transactionHash"],
                   enclave=TASK_WALLET, key=bytes(32), kind=kind, digest=digest, version=1, sequence=0,
                   previousKeyBlock=0, previousCommitBlock=0)
    net.stage(2, data=ANSWERS[2])
    net.chain.log_lag, net.chain.logs_past_head = 100, "error"
    ticks_until(net, lambda: len(net.session.outputs) == 3)
    net.tick(mine=True)
    assert net.run.state["rows"]["counted"] == 0 and net.run.state["rows"]["done"] is None
    net.chain.log_lag = 0
    net.tick(mine=True)
    assert net.run.state["rows"] == {"next": 3, "done": counted(net, SIZES), "validators": VALIDATORS, "counted": 3}


# ------------------------------------- a run that ended before the reads

def ended_unread(p):
    """The process started again on the order, CANCELED since, whose row
    logs the RPC gives no answer for: the placement's look ends the run."""
    p.net.end()
    p.net.chain.log_lag, p.net.chain.logs_past_head = 100, "error"
    p.start()
    p.placement.tick()
    assert p.run_file()["end"][0] == order_run.CLOSED_BY_CHAIN


def test_a_run_that_ends_before_its_rows_are_read_has_its_pins_asked_and_its_windows_end_read_at_the_first_answer(
        started, caplog):
    p = started
    one_row_counted_and_two_out(p)
    ended_unread(p)
    window, = p.windows
    cids = [utils.unixfs_cid(data) for data in (ANSWERS[0], ANSWERS[1], STATE, ANSWERS[2])]
    assert window.end is None and sorted(pin.cid for pin in window.unpinned) == sorted(cids)
    p.upkeep()
    assert window.end is None and utils.collection_held()
    assert sorted(cid for cid, _ in p.net.node.pins) == sorted(cids)
    assert p.run_file()["window"] == {"at": window.at, "size": 0, "limit": LIMIT, "end": None, "bins": "7"}
    p.net.chain.log_lag = 0
    p.upkeep()
    done = counted(p.net, SIZES)
    assert window.end == done + LIMIT and p.windows == [window] and utils.collection_held()
    state = p.run_file()
    assert state["window"]["end"] == window.end
    assert state["rows"] == {"next": 3, "done": done, "validators": VALIDATORS, "counted": 3}
    assert len([r for r in caplog.records if "were not read for the end of the members' window" in r.getMessage()]) == 1


def test_a_store_that_takes_connections_and_answers_nothing_holds_the_count_its_bound_and_is_read_at_the_next_look(
        started, loopback):
    p = started
    one_row_counted_and_two_out(p)
    ended_unread(p)
    window, = p.windows
    p.net.chain.log_lag = 0
    for file in (p.net.run_file.parent / order_rows.ROWS_FOLDER).iterdir():
        file.unlink()
    p.monkeypatch.setattr(p.agent.time, "monotonic", time.monotonic)
    p.monkeypatch.setattr(p.agent, "WINDOW_STORE_SECONDS", 0.3)
    store, silent = p.node.swift_stream_service, Listener(loopback, "hold")
    try:
        p.node.swift_stream_service = store_at(silent.port)
        for looks in (1, 2):
            begun = time.monotonic()
            p.upkeep()
            assert 0.2 < time.monotonic() - begun < 5 and silent.taken >= looks
            assert window.end is None and not window.counted and window.hold.held
    finally:
        silent.close()
    p.node.swift_stream_service = store
    p.upkeep()
    assert window.counted and window.end == counted(p.net, SIZES) + LIMIT


def test_a_window_whose_rows_name_no_file_is_closed_at_the_look_that_reads_it_and_holds_nothing(started):
    p = started
    net = p.net
    net.stage(0)
    for _ in range(3):
        net.run.tick()
        net.queue.step()
        net.clock.t += order_run.TICK_SECONDS
    net.chain.mine()
    ended_unread(p)
    window, = p.windows
    assert window.end is None and utils.collection_held()
    net.chain.log_lag = 0
    p.upkeep()
    assert p.windows == [] and not utils.collection_held() and window.end == window.at
    assert p.run_file()["rows"]["done"] is None and p.run_file()["rows"]["counted"] == 1


def test_a_session_read_running_behind_the_orders_end_completes_no_count(started):
    """A replica behind the block that ended the order answers its session
    running: a row may land above what it holds."""
    p = started
    one_row_counted_and_two_out(p)
    ended_unread(p)
    window, = p.windows
    p.net.chain.log_lag = 0
    closed_at, p.net.session.closed_at = p.net.session.closed_at, None
    p.upkeep()
    assert window.end is None
    p.net.session.closed_at = closed_at
    p.upkeep()
    assert window.end == counted(p.net, SIZES) + LIMIT


# --------------------------------------------- a validator seated meanwhile

def validators_answer(p, count):
    """The registry's validatorCount() as the node's handle reads it."""
    p.monkeypatch.setattr(p.agent.EtnyPoXNode, "_EtnyPoXNode__validator_count", lambda self: count)


def until_the_end_of(p, window):
    while p.agent.time.time() < window.end:
        p.net.chain.mine()


def test_a_validator_seated_after_the_first_file_moves_the_windows_end_as_it_moves_the_members(started):
    """The rows counted with 3 validators, 50 at the window's end: the rows
    counted anew with 50, the window open to that end, its pins asked and
    the collection held; the chain's logs not read at the first look, the
    run file holds the window with no end."""
    p = started
    one_row_counted_and_two_out(p)
    ended_unread(p)
    window, = p.windows
    p.net.chain.log_lag = 0
    p.upkeep()
    first = window.end
    assert first == counted(p.net, SIZES) + LIMIT
    validators_answer(p, 50)
    p.upkeep()
    assert window.end == first
    until_the_end_of(p, window)
    p.net.chain.log_lag = 1000
    p.upkeep()
    assert p.windows == [window] and window.end is None and utils.collection_held()
    assert p.run_file()["window"]["end"] is None
    p.net.chain.log_lag = 0
    p.upkeep()
    done = counted(p.net, SIZES, 50)
    assert window.end == done + LIMIT > p.agent.time.time() and p.windows == [window] and utils.collection_held()
    assert p.run_file()["rows"] == {"next": 3, "done": done, "validators": 50, "counted": 3}
    assert p.run_file()["window"]["end"] == window.end
    until_the_end_of(p, window)
    p.upkeep()
    assert p.windows == [] and not utils.collection_held()


@pytest.mark.parametrize("count", [0, 2, 3])
def test_a_window_whose_network_counts_no_more_validators_at_its_end_is_over_then(started, count):
    p = started
    one_row_counted_and_two_out(p)
    ended_unread(p)
    window, = p.windows
    p.net.chain.log_lag = 0
    p.upkeep()
    until_the_end_of(p, window)
    validators_answer(p, None)
    p.upkeep()
    assert p.windows == [window] and utils.collection_held()
    validators_answer(p, count)
    p.upkeep()
    assert p.windows == [] and not utils.collection_held() and window.end == counted(p.net, SIZES) + LIMIT


# --------------------------------------------------------- the objects' sizes

def one_row_on_the_chain(tmp_path):
    net = Net(tmp_path / "order")
    net.add_output(net.stage(0, data=ANSWERS[0]), 990)
    return net


def take(net, kept):
    head = net.client.header()
    return order_rows.RowsCount(ORDER, kept).take(net.client.view("sessionOf", ORDER, block=head.number), head,
                                                  net.client, net.node, net.store)


@pytest.mark.parametrize("held, size", [
    ("the order's folder", len(ANSWERS[0])), ("the bucket", len(ANSWERS[0])), ("Kubo", 500_000),
    ("another order's bucket", utils.BLOCK_SIZE * 400), ("nowhere", utils.BLOCK_SIZE * 400)])
def test_a_rows_object_counts_with_the_size_the_node_reads_of_it_and_with_the_most_bytes_where_it_reads_none(
        tmp_path, held, size):
    net = one_row_on_the_chain(tmp_path)
    name = order_rows.OUTPUT_BIN.format(position=0)
    if held == "the order's folder":
        path = tmp_path / "order" / order_rows.ROWS_FOLDER / "0.bin"
        path.parent.mkdir(parents=True)
        path.write_bytes(ANSWERS[0])
    if held != "the bucket":
        del net.store.objects[name]
    if held == "Kubo":
        net.node.stated[net.node.file(ANSWERS[0])] = 500_000
    if held == "another order's bucket":
        frame = order_rows.OUTPUT_FRAME.format(position=0)
        net.store.objects[frame] = net.store.objects[frame].replace(b"v2:7:", b"v2:8:")
        net.store.objects[name] = b"another order's answer"
    kept = {"next": 1, "done": None, "validators": None}
    assert take(net, kept)
    assert kept == {"next": 1, "done": counted(net, [[size]]), "validators": VALIDATORS, "counted": 1}


def test_a_file_of_the_folder_that_does_not_give_the_rows_pointer_is_not_the_rows_object(tmp_path):
    net = one_row_on_the_chain(tmp_path)
    path = tmp_path / "order" / order_rows.ROWS_FOLDER / "0.bin"
    path.parent.mkdir(parents=True)
    path.write_bytes(ANSWERS[0][:3])
    kept = {"next": 1, "done": None, "validators": None}
    assert take(net, kept) and kept["done"] == counted(net, SIZES[:1])


def test_a_store_that_gives_no_answer_leaves_the_row_out_of_the_count_until_one_does(tmp_path):
    net = one_row_on_the_chain(tmp_path)
    net.store.down = True
    kept = {"next": 1, "done": None, "validators": None}
    assert not take(net, kept) and kept["counted"] == 0
    net.store.down = False
    assert take(net, kept) and kept["done"] == counted(net, SIZES[:1])


def test_a_call_reads_the_logs_of_64_blocks_at_most_and_the_next_goes_on(tmp_path):
    net = Net(tmp_path / "order")
    for position in range(70):
        net.add_output(net.stage(position), 910 + position)
    kept = {"next": 70, "done": None, "validators": None}
    count = order_rows.RowsCount(ORDER, kept)
    head = net.client.header()
    session = net.client.view("sessionOf", ORDER, block=head.number)
    calls = 0
    while not count.take(session, head, net.client, net.node, net.store):
        calls += 1
        assert calls < 5 and len(net.log_reads()) <= 64 * calls + 64 * (calls - 1)
    assert kept["counted"] == 70 and kept["done"] is None and calls >= 1


def looks_at_sizes(net, monkeypatch, kept, seconds):
    """The calls of one RowsCount over `kept` until each row is in the count,
    each read of a size at Kubo taking `seconds` of the clock: the seconds
    each call took."""
    clock, stat = [5000.0], net.node.stat

    def waiting(cid):
        clock[0] += seconds
        return stat(cid)
    monkeypatch.setattr(net.node, "stat", waiting)
    monkeypatch.setattr(order_rows.time, "monotonic", lambda: clock[0])
    count, head = order_rows.RowsCount(ORDER, kept), net.client.header()
    session, looks = net.client.view("sessionOf", ORDER, block=head.number), []
    for _ in range(200):
        begun = clock[0]
        taken = count.take(session, head, net.client, net.node, net.store)
        looks.append(clock[0] - begun)
        if taken:
            return looks
    raise AssertionError(f"{kept} after {len(looks)} calls")


@pytest.mark.parametrize("seconds, looks", [(90, [90] * 64), (12, [36] * 21 + [12])])
def test_the_sizes_of_64_rows_kubo_gives_no_answer_for_are_read_within_30_s_and_one_read_a_look(tmp_path, monkeypatch,
                                                                                                 seconds, looks):
    """Rows whose files are gone from the order's folder and its bucket: a
    look ends with the read its 30 s pass in, so that the tick beside it is
    asked, and the next goes on; each size is asked once."""
    net = Net(tmp_path / "order")
    for position in range(64):
        net.add_output(net.stage(position, data=b"the answer of step %d" % position), 910 + position)
    net.store.objects.clear()
    kept = {"next": 64, "done": None, "validators": None}
    assert looks_at_sizes(net, monkeypatch, kept, seconds) == looks
    assert len(net.node.stats) == len(set(net.node.stats)) == 64
    assert kept == {"next": 64, "done": counted(net, [[utils.BLOCK_SIZE * 400]] * 64), "validators": VALIDATORS,
                    "counted": 64}


def test_a_look_goes_on_from_the_first_object_of_a_row_whose_size_is_not_read(tmp_path, monkeypatch):
    """A row of a stored object and three states, two of them of one CID,
    each size 60 s of Kubo's."""
    net = Net(tmp_path / "order")
    records = [record(0), record(1), {**record(2), "cid": record(1)["cid"]}]
    stage_records(net, 0, order_rows.NO_ACK, records, data=ANSWERS[0])
    ticks_until(net, lambda: net.session.outputs)
    for file in (tmp_path / "order" / order_rows.ROWS_FOLDER).iterdir():
        file.unlink()
    net.store.objects.clear()
    stated = {utils.unixfs_cid(ANSWERS[0]): 700_000, record(0)["cid"]: 800_000, record(1)["cid"]: 900_000}
    net.node.kubo.update(dict.fromkeys(stated, b""))
    net.node.stated.update(stated)
    net.node.stats.clear()
    kept = {"next": 1, "done": None, "validators": None}
    assert looks_at_sizes(net, monkeypatch, kept, 60) == [60, 60, 60]
    assert net.node.stats == list(stated)
    assert kept["done"] == counted(net, [[700_000, 800_000, 900_000, 900_000]])


def test_the_states_of_a_row_are_those_its_transactions_receipt_names(tmp_path):
    net = Net(tmp_path / "order")
    stage_records(net, 0, order_rows.NO_ACK, [record(0), record(1)])
    ticks_until(net, lambda: net.session.outputs)
    block = net.session.outputs[0][0]
    assert net.client.row_states(ORDER, 0, block, net.chain.head) == [pointer_of(b"state 0"), pointer_of(b"state 1")]


@pytest.mark.parametrize("value", [-1, "1", None, 1.5])
def test_a_run_file_whose_rows_counted_is_no_count_does_not_read(tmp_path, value):
    state = order_run.run_state(ORDER, "bucket", POX)
    state["rows"] = {"next": 1, "done": None, "validators": None, "counted": 1}
    assert order_run.run_of(order_run.run_text(state), ORDER, POX) == state
    state["rows"]["counted"] = value
    assert order_run.run_of(order_run.run_text(state), ORDER, POX) is None
