"""The pins of an order's files, tried on until the members' window of the
files is over (agent-objects.json output.checks; order_rows.FilePin,
order_rows.Service, etny-node.py __open_file_window, __file_windows_upkeep,
utils.Storage.pin_file_deferred, pinning): the pin of an output row's object
Kubo takes no add of for longer than the attempts of its ask is asked again
once they are over, 300 s after the ask at the soonest, while the run lasts
and, where it is not recorded at the run's end, while the window is open;
none while an ask's attempts wait or run, none once the window is over. The
objects of the rows that landed before the agent's process was started
again are asked so too (order_rows.Service._take_earlier), from the order's
folder or the spool (Storage.spooled_files), and so are the pins of an order
whose run had ended with the window open, named by its run file
(order_run.WINDOW_MEMBER, etny-node.py take_up_file_windows). The object's file stands in the order's folder, one of its row's own, until its
pin is recorded. On rows_net's stand-ins with the agent's spool of pending
pins (test_bucket_object_bounds.spool_storage), the executor's work run by
the test and each pause between two attempts moving the clock."""
import json
import logging
import os
import time
from types import SimpleNamespace

import pytest

import order_rows
import order_run
import utils
from litvm_spec import spec_json
from rows_net import ORDER, POX, Net
from test_bucket_object_bounds import spool_storage
from test_ipfs_bounds import collecting_storage
from test_order_bucket import BUCKET, Client, store_over
from test_order_run import agent
from test_order_run_tick import TIME0
from test_session_whole import record, stage_records

ANSWER = b"the answer of step 0"
CID = utils.unixfs_cid(ANSWER)
# The seconds of the attempts of one ask.
ATTEMPTS_SECONDS = order_rows.PIN_ATTEMPTS * order_rows.PIN_RETRY_SECONDS


class Pinning:
    """A Net whose rows' objects are pinned through a Storage of the agent
    whose Kubo takes no add while `away`: the work of each ask waits in
    `queued` until the test runs it (attempts)."""

    def __init__(self, tmp_path, monkeypatch):
        self.net = net = Net(tmp_path / "orders" / str(ORDER))
        self.queued = []
        self.storage, self.added = spool_storage(tmp_path, self.queued)
        self.spool = tmp_path / "pending_pins"
        self.away = True
        add = self.storage.add_file_raw

        def add_file_raw(path, name="blob"):
            if self.away:
                raise ConnectionError("Kubo's API: Connection refused")
            return add(path, name)
        self.storage.add_file_raw = add_file_raw
        self.storage.connect = lambda *args, **kwargs: not self.away

        class Time:
            """The time module as utils reads it: its sleep, the pause between
            two attempts, moves the net's clock. No other module's sleep
            does."""

            def sleep(self, seconds):
                net.clock.t += seconds

            def __getattr__(self, name):
                return getattr(time, name)
        monkeypatch.setattr(utils, "time", Time())
        net.node.pin = lambda path, name: self.storage.pin_file_deferred(
            path, name=name, attempts=order_rows.PIN_ATTEMPTS, delay=order_rows.PIN_RETRY_SECONDS)
        net.node.pinning = self.storage.pinning
        net.node.pinned = self.storage.cache.contains

    def attempts(self):
        """The attempts of the ask that waits, run to their end."""
        self.queued.pop(0)()

    def until(self, done):
        """Ticks of the net, a block each, until `done()`, within 40."""
        for _ in range(40):
            if done():
                return
            self.net.tick(mine=True)
        raise AssertionError(f"not done at {self.net.clock()} s: {self.net.run.state}, {self.net.run.said}")

    def file(self, position=0):
        return os.path.join(self.net.node.folder, order_rows.ROWS_FOLDER, f"{position}.bin")


def test_the_figures_of_an_ask_and_the_rule_that_tries_a_pin_on():
    assert "a pin not done is tried on until the file's window is over" in spec_json("agent-objects.json")["output"][
        "checks"]
    assert ATTEMPTS_SECONDS == 300


def test_an_add_that_fails_past_its_attempts_is_asked_again_in_the_run_and_its_pin_recorded(tmp_path, monkeypatch):
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    net.stage(0, data=ANSWER)
    # The first ask's attempts wait on the executor: the row goes after its
    # 30 s and lands, and no second ask is made, however long they wait.
    while net.clock() < 1000 + ATTEMPTS_SECONDS + 60:
        net.tick(mine=True)
        assert len(p.queued) == 1
    assert len(net.session.outputs) == 1 and os.path.exists(p.file())
    p.attempts()
    assert p.queued == [] and not p.storage.cache.contains(CID)
    net.tick(mine=True)
    assert len(p.queued) == 1
    p.away = False
    p.attempts()
    assert p.storage.cache.contains(CID) and p.added == [(f"session.output.0.bin of order {ORDER}", ANSWER)]
    net.tick(mine=True)
    assert net.run.rows.unpinned == [] and p.queued == [] and not os.path.exists(p.file())
    assert os.listdir(p.spool) == []


def test_an_object_is_asked_again_300_s_after_its_last_ask_while_its_pin_is_not_recorded(tmp_path):
    net = Net(tmp_path)
    net.node.record = False
    asks = []
    pin = net.node.pin
    net.node.pin = lambda path, name: asks.append(net.clock()) or pin(path, name)
    net.stage(0, data=ANSWER)
    while net.clock() < 1000 + 2 * ATTEMPTS_SECONDS + 60:
        net.tick(mine=True)
    assert asks == [1000, 1000 + ATTEMPTS_SECONDS, 1000 + 2 * ATTEMPTS_SECONDS]
    net.node.recorded.add(CID)
    while net.clock() < 1000 + 4 * ATTEMPTS_SECONDS:
        net.tick()
    assert len(asks) == 3 and net.run.rows.unpinned == []


def test_a_state_object_two_rows_name_is_a_file_of_each_and_a_row_held_back_removes_its_own_alone(tmp_path):
    """Row 0's state object, not pinned yet, is read again for row 1, whose
    other state object is not in the bucket: row 1's files are removed at
    each tick, and row 0's stands for its next ask."""
    net = Net(tmp_path)
    net.node.record = False
    stage_records(net, 0, order_rows.NO_ACK, [record(0)])
    stage_records(net, 1, order_rows.NO_ACK, [record(0), record(1)])
    del net.store.objects[order_rows.STATE_OBJECT.format(cid=record(1)["cid"])]
    while net.clock() < 1000 + ATTEMPTS_SECONDS + 10:
        net.tick(mine=True)
    assert [cid for cid, _ in net.node.pins] == [record(0)["cid"]] * 2
    assert os.listdir(os.path.join(net.node.folder, order_rows.ROWS_FOLDER)) == [f"0.{record(0)['cid']}.enc"]


def test_a_pin_is_asked_from_a_file_that_stands_alone(tmp_path):
    asks = []
    node = SimpleNamespace(pin=lambda path, name: asks.append(path), pinning=lambda cid: False,
                           pinned=lambda cid: False)
    path = tmp_path / "0.bin"
    pin = order_rows.FilePin(str(path), CID, "the object")
    assert pin.ask(node, 0) is False and asks == []
    path.write_bytes(ANSWER)
    assert pin.ask(node, 5) is False and asks == [str(path)]
    path.unlink()
    assert pin.ask(node, 5 + ATTEMPTS_SECONDS) is False and asks == [str(path)]


# ----------------------------------------------- a process started again

def started_again(p, tmp_path):
    """The agent's process of the Pinning `p` ended and started again: its
    queue and its run taken up from their files, the attempts of the asks it
    made gone."""
    p.queued.clear()
    utils._file_pins.clear()
    p.net.queue._keep_file()
    p.net.restart(str(tmp_path / "sends_31337.json"))


@pytest.mark.parametrize("held", ["the order's folder", "the spool alone"])
def test_the_pin_of_a_row_that_landed_before_a_restart_is_recorded_once_the_ipfs_node_answers(tmp_path, monkeypatch,
                                                                                             held):
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    net.node.spooled = p.storage.spooled_files
    net.queue.take_up(str(tmp_path / "sends_31337.json"))
    net.stage(0, data=ANSWER)
    p.until(lambda: net.session.outputs)
    net.tick(mine=True)
    if held == "the spool alone":
        os.remove(p.file())
    started_again(p, tmp_path)
    net.tick(mine=True)
    pin, = net.run.rows.unpinned
    assert pin.cid == CID and pin.name == f"session.output.0.bin of order {ORDER}" and len(p.queued) == 1
    assert net.run.rows.pending == {}
    p.attempts()
    assert not p.storage.cache.contains(CID)
    p.away = False
    net.tick(mine=True)
    p.attempts()
    net.tick(mine=True)
    assert p.storage.cache.contains(CID) and net.run.rows.unpinned == [] and not os.path.exists(p.file())
    assert os.listdir(p.spool) == [] and len(net.sent("addOutput")) == 1


def test_a_landed_rows_file_that_does_not_give_its_frames_pointer_is_not_pinned_after_a_restart(tmp_path, monkeypatch):
    """The file of row 0 holds other bytes and no spool file stands; the
    state object of row 1 stands whole, and is asked."""
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    net.queue.take_up(str(tmp_path / "sends_31337.json"))
    net.stage(0, data=ANSWER)
    stage_records(net, 1, order_rows.NO_ACK, [record(0)])
    p.until(lambda: len(net.session.outputs) == 2)
    with open(p.file(), "wb") as f:
        f.write(ANSWER[:3])
    started_again(p, tmp_path)
    net.tick(mine=True)
    assert [pin.cid for pin in net.run.rows.unpinned] == [record(0)["cid"]]


def test_the_frame_of_a_landed_row_the_store_gives_no_answer_for_is_read_again_at_the_next_tick(tmp_path, monkeypatch):
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    net.queue.take_up(str(tmp_path / "sends_31337.json"))
    net.stage(0, data=ANSWER)
    p.until(lambda: net.session.outputs)
    started_again(p, tmp_path)
    net.store.down = True
    net.tick()
    assert net.run.rows.unpinned == [] and not net.run.rows.earlier_taken
    net.store.down = False
    net.tick()
    assert [pin.cid for pin in net.run.rows.unpinned] == [CID]


SPOOLED = b"the answer of step 2"


def three_rows_landed(p, tmp_path):
    """The Pinning `p` whose process started again after three rows landed,
    no pin recorded: row 0's stored object held in the order's folder alone,
    row 1's state object, and row 2's stored object in the spool alone."""
    net = p.net
    net.node.spooled = p.storage.spooled_files
    net.queue.take_up(str(tmp_path / "sends_31337.json"))
    net.stage(0, data=ANSWER)
    stage_records(net, 1, order_rows.NO_ACK, [record(0)])
    net.stage(2, data=SPOOLED)
    p.until(lambda: len(net.session.outputs) == 3)
    os.remove(p.file(2))
    os.remove(p.spool / CID)


def unread_line(what):
    return (f"Order {ORDER}: the frames of 1 of its output rows (the first row 0) were not read (connection refused): "
            f"the pins of their stored objects {what}; the pins of 2 other objects of its rows, whose files the node "
            f"holds, are asked")


def no_answer(name, bound, path=None):
    raise ConnectionError("connection refused")


def test_a_frame_not_read_after_a_restart_keeps_back_its_rows_stored_object_alone(tmp_path, monkeypatch, caplog):
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    three_rows_landed(p, tmp_path)
    started_again(p, tmp_path)
    store = net.run.store
    net.run.store = no_answer
    for _ in range(2):
        net.tick()
    assert sorted(pin.cid for pin in net.run.rows.unpinned) == sorted([record(0)["cid"], utils.unixfs_cid(SPOOLED)])
    assert [m for m in caplog.messages if "the frames of" in m] == [unread_line("wait for them")]
    net.run.store = store
    net.tick()
    assert sorted(pin.cid for pin in net.run.rows.unpinned) == sorted(
        [CID, record(0)["cid"], utils.unixfs_cid(SPOOLED)]) and net.run.rows.earlier_taken


def test_an_error_of_the_store_that_outlasts_its_restarts_is_no_answer_of_a_landed_rows_frame(tmp_path, monkeypatch,
                                                                                              caplog):
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    three_rows_landed(p, tmp_path)
    started_again(p, tmp_path)
    client = Client({BUCKET: net.store.objects})
    client.failing[("stat_object", order_rows.OUTPUT_FRAME.format(position=0))] = "InternalError"
    store = store_over(client)
    net.run.store = lambda name, bound, path=None: store.read_object(BUCKET, name, bound, path)
    for _ in range(2):
        net.tick()
    others = [record(0)["cid"], utils.unixfs_cid(SPOOLED)]
    assert sorted(pin.cid for pin in net.run.rows.unpinned) == sorted(others) and not net.run.rows.earlier_taken
    said, = [m for m in caplog.messages if "the frames of" in m]
    assert "InternalError" in said and "the pins of their stored objects wait for them" in said
    client.failing.clear()
    net.tick()
    assert sorted(pin.cid for pin in net.run.rows.unpinned) == sorted([CID] + others) and net.run.rows.earlier_taken


def test_a_run_that_ends_while_the_store_gives_no_answer_leaves_its_window_the_state_objects_and_the_spools_files(
        tmp_path, monkeypatch, caplog):
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    three_rows_landed(p, tmp_path)
    net.finish(3)
    p.until(lambda: getattr(net.queue.status(f"result:{ORDER}"), "tx_hash", None) is not None)
    started_again(p, tmp_path)
    net.chain.mine()
    net.queue.step()
    net.run.window_limit = lambda: 600
    net.run.store = no_answer
    end = net.run.tick()
    assert end is not None and end.kind == order_run.POSTED
    assert sorted(pin.cid for pin in net.run.rows.unpinned) == sorted([record(0)["cid"], utils.unixfs_cid(SPOOLED)])
    assert [m for m in caplog.messages if "the frames of" in m] == [unread_line("are not asked")]


def test_a_run_that_ended_before_its_rows_were_read_leaves_their_pins_not_recorded_to_the_window(tmp_path, monkeypatch):
    """The result's send is mined while no process runs: the next one's
    first look at the chain ends the run, whose file names the members'
    window with the row's pin not recorded and the row in the count of the
    order's files."""
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    net.queue.take_up(str(tmp_path / "sends_31337.json"))
    net.stage(0, data=ANSWER)
    net.finish(1)
    p.until(lambda: getattr(net.queue.status(f"result:{ORDER}"), "tx_hash", None) is not None)
    started_again(p, tmp_path)
    net.chain.mine()
    net.queue.step()
    net.run.window_limit = lambda: 600
    end = net.run.tick()
    assert end is not None and end.kind == order_run.POSTED
    assert [pin.cid for pin in net.run.rows.unpinned] == [CID]
    done = order_rows.file_done(None, net.chain.time_of(net.session.outputs[0][0]), len(ANSWER), 3)
    state = order_run.read_run(str(net.run_file), ORDER, POX)
    assert state["rows"] == {"next": 1, "done": done, "validators": 3, "counted": 1}
    window = state[order_run.WINDOW_MEMBER]
    assert window == {"at": window["at"], "size": 0, "limit": 600, "end": None, "bins": "1"}


# ------------------------------------------------------------ after the run

NETWORK = "local"


def handle_of(agent, p, tmp_path):
    """A handle of the network NETWORK, whose folder is `tmp_path`, on the
    Storage of the Pinning `p`: its open windows those of the process."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("order-pins")
    node.storage = p.storage
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    node._EtnyPoXNode__network = NETWORK
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__matching = None
    node._EtnyPoXNode__pox_client = p.net.client
    node.swift_stream_service = store_over(Client())
    node._EtnyPoXNode__network_config = SimpleNamespace(name=NETWORK, chain_id=31337)
    node._EtnyPoXNode__file_windows = node._EtnyPoXNode__bind_file_windows()
    p.node = node
    p.upkeep = lambda: node._EtnyPoXNode__file_windows_upkeep(None)
    return node


def ended_order(agent, monkeypatch, tmp_path, stage):
    """The Pinning of an order whose run ended POSTED, after `stage(net)`
    staged its rows and its enclave's end, no pin of its files recorded;
    `node` the handle that opened the members' window `window` of the
    order's files, whose clocks are the net's."""
    monkeypatch.setattr(agent, "_file_windows", {})
    monkeypatch.setattr(agent, "CacheConfig", lambda name: SimpleNamespace(
        base_path=tmp_path, placement_filepath=tmp_path / "placement.json",
        acceptance_filepath=tmp_path / "acceptance.json"))
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    folder = tmp_path / "orders" / str(ORDER) / f"etny-order-{ORDER}"
    folder.mkdir(parents=True)
    net.pins, net.result_path = net.node, str(folder / order_run.RESULT_OBJECT)
    net.run = net.run_of()
    monkeypatch.setattr(agent, "time", SimpleNamespace(
        time=lambda: TIME0 + net.clock() - 1000, monotonic=net.clock, strftime=time.strftime, gmtime=time.gmtime))
    node = handle_of(agent, p, tmp_path)
    net.run.window_limit = lambda: node._EtnyPoXNode__file_window_limit(0)
    stage(net)
    end = None
    while end is None:
        end = net.tick(mine=True)
        assert net.clock() < 1300
    assert end.kind == order_run.POSTED
    node._EtnyPoXNode__open_file_window(net.run)
    p.window, = node._EtnyPoXNode__file_windows
    return p


def one_row(net):
    net.stage(0, data=ANSWER)
    net.finish(1)


@pytest.fixture
def ended(agent, monkeypatch, tmp_path):
    """The Pinning of an order whose run ended POSTED, its row landed and the
    pin of the row's object not recorded, its first ask's attempts
    waiting."""
    p = ended_order(agent, monkeypatch, tmp_path, one_row)
    assert len(p.queued) == 1
    yield p
    p.window.hold.give()


def test_a_pin_not_recorded_at_the_runs_end_is_asked_again_inside_the_window_and_recorded(ended):
    p = ended
    assert utils.collection_held() and [pin.cid for pin in p.window.unpinned] == [CID]
    p.upkeep()
    assert len(p.queued) == 1
    p.attempts()
    p.upkeep()
    assert len(p.queued) == 1 and p.net.clock() < 1000 + p.window.end - TIME0
    p.away = False
    p.attempts()
    p.upkeep()
    assert p.storage.cache.contains(CID) and p.window.unpinned == [] and not os.path.exists(p.file())
    assert utils.collection_held() and p.node._EtnyPoXNode__file_windows == [p.window]


def test_no_pin_is_asked_once_the_window_is_over_and_the_objects_bytes_stay_in_the_spool(ended):
    p = ended
    p.attempts()
    p.net.clock.t = 1000 + p.window.end - TIME0
    p.upkeep()
    assert p.queued == [] and p.node._EtnyPoXNode__file_windows == [] and not utils.collection_held()
    p.net.clock.t += ATTEMPTS_SECONDS
    p.upkeep()
    assert p.queued == [] and (p.spool / CID).read_bytes() == ANSWER


# ----------------------------- a process started again inside the window

RESULT = b"the result of the session"
STATE = record(0)["cid"]
CIDS = {CID, STATE, utils.unixfs_cid(RESULT)}


def two_rows_and_a_result(net):
    """Row 0 with its stored object, row 1 with a state object, and
    result.txt."""
    net.stage(0, data=ANSWER)
    stage_records(net, 1, order_rows.NO_ACK, [record(0)])
    net.finish(2, result=RESULT)


def next_process(agent, p, tmp_path):
    """The process of the Pinning `p` ended after its order's run, its holds,
    its windows and the attempts of its asks with it, and started again: the
    start's take-up (take_up_runs), then a handle. Its open windows."""
    for window in agent.file_windows_of(NETWORK):
        window.hold.give()
    agent._file_windows.clear()
    p.queued.clear()
    utils._file_pins.clear()
    assert not utils.collection_held()
    assert agent.take_up_runs([SimpleNamespace(name=NETWORK, contract_address=POX)]) is None
    return handle_of(agent, p, tmp_path)._EtnyPoXNode__file_windows


@pytest.fixture
def stopped(agent, monkeypatch, tmp_path):
    p = ended_order(agent, monkeypatch, tmp_path, two_rows_and_a_result)
    assert {pin.cid for pin in p.window.unpinned} | {p.window.pin.cid} == CIDS
    yield p
    for window in agent.file_windows_of(NETWORK):
        window.hold.give()


def test_a_process_started_again_inside_the_window_asks_each_pin_not_recorded_and_holds_the_collection_to_its_end(
        agent, tmp_path, stopped, caplog):
    p = stopped
    end = p.window.end
    with caplog.at_level(logging.INFO):
        window, = next_process(agent, p, tmp_path)
    assert (window.order, window.end, window.half, window.cid, window.size) == (
        ORDER, end, p.window.half, utils.unixfs_cid(RESULT), len(RESULT))
    until = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(end))
    assert [r.getMessage() for r in caplog.records if "stands open" in r.getMessage()] == [
        f"[{NETWORK}] Order {ORDER}: the members' window of its files stands open: Kubo's collection is held and the "
        f"pins not recorded are asked until it is over (it is over at {until})"]
    other, asked, _ = collecting_storage()
    assert other.collect_garbage() is False and asked == []
    p.away = False
    p.upkeep()
    assert len(p.queued) == 3 and not [cid for cid in CIDS if p.storage.cache.contains(cid)]
    for _ in range(3):
        p.attempts()
    assert p.net.clock() < 1000 + end - TIME0
    p.upkeep()
    assert all(p.storage.cache.contains(cid) for cid in CIDS) and window.unpinned == [] and p.queued == []
    assert os.listdir(os.path.join(p.net.node.folder, order_rows.ROWS_FOLDER)) == []
    assert os.path.isfile(p.net.result_path) and other.collect_garbage() is False
    p.net.clock.t = 1000 + end - TIME0
    p.upkeep()
    assert p.node._EtnyPoXNode__file_windows == [] and other.collect_garbage() is True
    assert asked[-1][0] == "repo/gc"


def test_a_process_started_again_after_the_windows_end_asks_no_pin_and_holds_nothing(agent, tmp_path, stopped):
    p = stopped
    p.net.clock.t = 1000 + p.window.end - TIME0
    assert next_process(agent, p, tmp_path) == [] and not utils.collection_held()
    p.upkeep()
    assert p.queued == [] and os.path.isfile(p.file())


def test_a_run_file_without_its_window_is_one_with_none_open(agent, tmp_path, stopped):
    p = stopped
    state = order_run.read_run(str(p.net.run_file), ORDER, POX)
    del state[order_run.WINDOW_MEMBER]
    p.net.run_file.write_text(order_run.run_text(state))
    assert order_run.read_run(str(p.net.run_file), ORDER, POX) == state
    assert next_process(agent, p, tmp_path) == [] and not utils.collection_held()


def test_a_window_whose_end_was_not_read_is_taken_up_and_its_end_read_then(agent, monkeypatch, tmp_path):
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__validator_count", lambda self: None)
    p = ended_order(agent, monkeypatch, tmp_path, lambda net: net.finish(0, result=RESULT))
    assert p.window.end is None
    window, = next_process(agent, p, tmp_path)
    try:
        p.upkeep()
        assert window.end is None and utils.collection_held()
        monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__validator_count", lambda self: 3)
        p.upkeep()
        assert window.end == window.at + 0.5 * 4 + window.limit
        kept = order_run.read_run(str(p.net.run_file), ORDER, POX)[order_run.WINDOW_MEMBER]
        assert kept == {"at": window.at, "size": len(RESULT), "limit": window.limit, "end": window.end, "bins": "0"}
    finally:
        window.hold.give()


def test_a_validator_seated_before_the_windows_end_moves_the_end_of_a_results_file_alone(agent, monkeypatch, tmp_path):
    """The result's window counted with 3 validators and read with 9 at its
    end, by the next process too."""
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__validator_count", lambda self: 3)
    p = ended_order(agent, monkeypatch, tmp_path, lambda net: net.finish(0, result=RESULT))
    assert p.window.end == p.window.at + 0.5 * 4 + p.window.limit
    window, = next_process(agent, p, tmp_path)
    try:
        monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__validator_count", lambda self: 9)
        p.net.clock.t = 1000 + window.end - TIME0
        p.upkeep()
        assert p.node._EtnyPoXNode__file_windows == [window] and utils.collection_held()
        assert window.end == window.at + 0.5 * 10 + window.limit
        kept = order_run.read_run(str(p.net.run_file), ORDER, POX)[order_run.WINDOW_MEMBER]
        assert kept["end"] == window.end
        p.net.clock.t = 1000 + window.end - TIME0
        p.upkeep()
        assert p.node._EtnyPoXNode__file_windows == [] and not utils.collection_held()
    finally:
        window.hold.give()


def test_the_write_of_the_runs_end_carries_its_window(agent, monkeypatch, tmp_path):
    written = []

    def stage(net):
        keep = net.run.keep
        net.run.keep = lambda text: (written.append(json.loads(text)), keep(text))
        two_rows_and_a_result(net)
    p = ended_order(agent, monkeypatch, tmp_path, stage)
    p.window.hold.give()
    first = next(state for state in written if state["end"] is not None)
    assert first[order_run.WINDOW_MEMBER]["end"] is None and first[order_run.WINDOW_MEMBER]["bins"] == "1"
    assert all(order_run.WINDOW_MEMBER not in state for state in written if state["end"] is None)


def test_of_the_orders_folder_the_named_rows_and_the_whole_state_objects_are_taken(tmp_path):
    rows = tmp_path / order_rows.ROWS_FOLDER
    rows.mkdir()
    for name, data in (("0.bin", ANSWER), ("5.bin", b"a part"), (f"1.{STATE}.enc", b"state 0"),
                       (f"2.{record(1)['cid']}.enc", b"sta"), ("another", b"x")):
        (rows / name).write_bytes(data)
    pins = [order_rows.FilePin(str(rows / name), "c", "n") for name in ("0.bin", "70.bin", f"1.{STATE}.enc")]
    assert order_rows.bins_of(pins) == f"{1 | 1 << 70:x}" and order_rows.bins_of([]) == "0"
    held = [("c1", "p1", f"session.output.9.bin of order {ORDER}"), (CID, "p2", f"session.output.0.bin of order {ORDER}"),
            ("c3", "p3", "session.output.9.bin of order 8")]
    assert [(pin.cid, pin.name, pin.spooled) for pin in order_rows.kept_pins(str(tmp_path), ORDER,
                                                                             order_rows.bins_of(pins), held)] == [
        (CID, f"session.output.0.bin of order {ORDER}", False),
        (STATE, f"state.{STATE}.enc of order {ORDER}", False),
        ("c1", f"session.output.9.bin of order {ORDER}", True)]
