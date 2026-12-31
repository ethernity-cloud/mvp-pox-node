"""The pins of an order's files, tried on until the members' window of the
files is over (agent-objects.json output.checks; order_rows.FilePin,
order_rows.Service, etny-node.py __open_file_window, __file_windows_upkeep,
utils.Storage.pin_file_deferred, pinning): the pin of an output row's object
Kubo takes no add of for longer than the attempts of its ask is asked again
once they are over, 300 s after the ask at the soonest, while the run lasts
and, where it is not recorded at the run's end, while the window is open;
none while an ask's attempts wait or run, none once the window is over. The
object's file stands in the order's folder, one of its row's own, until its
pin is recorded. On rows_net's stand-ins with the agent's spool of pending
pins (test_bucket_object_bounds.spool_storage), the executor's work run by
the test and each pause between two attempts moving the clock."""
import logging
import os
import time
from types import SimpleNamespace

import pytest

import order_rows
import order_run
import utils
from litvm_spec import spec_json
from rows_net import ORDER, Net
from test_bucket_object_bounds import spool_storage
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
        self.net = net = Net(tmp_path / "order")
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

        def sleep(seconds):
            net.clock.t += seconds
        monkeypatch.setattr(utils.time, "sleep", sleep)
        net.node.pin = lambda path, name: self.storage.pin_file_deferred(
            path, name=name, attempts=order_rows.PIN_ATTEMPTS, delay=order_rows.PIN_RETRY_SECONDS)
        net.node.pinning = self.storage.pinning
        net.node.pinned = self.storage.cache.contains

    def attempts(self):
        """The attempts of the ask that waits, run to their end."""
        self.queued.pop(0)()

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


# ------------------------------------------------------------ after the run

@pytest.fixture
def ended(agent, monkeypatch, tmp_path):
    """The Pinning of an order whose run ended POSTED, its row landed and the
    pin of the row's object not recorded, its first ask's attempts waiting;
    `node` the handle that opened the members' window of the order's files,
    whose clocks are the net's."""
    p = Pinning(tmp_path, monkeypatch)
    net = p.net
    net.stage(0, data=ANSWER)
    net.finish(1)
    end = None
    while end is None:
        end = net.tick(mine=True)
        assert net.clock() < 1200
    assert end.kind == order_run.POSTED and len(p.queued) == 1
    monkeypatch.setattr(agent, "time", SimpleNamespace(
        time=lambda: TIME0 + net.clock() - 1000, monotonic=net.clock, strftime=time.strftime, gmtime=time.gmtime))
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("order-pins")
    node.storage = p.storage
    node._EtnyPoXNode__matching = None
    node._EtnyPoXNode__network_config = SimpleNamespace(name="local", chain_id=31337)
    node._EtnyPoXNode__file_windows = []
    node._EtnyPoXNode__open_file_window(ORDER, net.run, 0)
    p.node = node
    p.window, = node._EtnyPoXNode__file_windows
    p.upkeep = lambda: node._EtnyPoXNode__file_windows_upkeep(None)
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
