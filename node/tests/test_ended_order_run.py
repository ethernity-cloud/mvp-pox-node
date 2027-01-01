"""An order the chain holds CLOSED or CANCELED once the placement takes it up,
its run file with no end (placement.Placement._look_order, its `ended`;
etny-node.py __placement_ended, __go_on; order_run.Run._read_own_result):
its run goes on from the file to its end under the task slot, nothing of it
sent: the result the chain holds is the run's own where the PoX's digest of
it is the keccak256 of the run's text, in the PoX's block and at its time,
and the members' window of the order's files is opened with result.txt and
every row's object, their pins asked and Kubo's collection held until it is
over. An order whose run file holds its end is not run again, and one that
waits for the slot is looked at again. On test_run_restart's processes and
rows_net's chain."""
import time
from types import SimpleNamespace

import pytest

import order_rows
import order_run
import placement
import sends
import utils
from rows_net import ACCOUNT, LOG, ORDER, POX, Net
from test_order_run import agent
from test_run_file import start_state
from test_run_restart import NETWORK, STRINGS, Processes

DAY = 86400
ANSWER = b"the answer of step 0"
RESULT = b"the result of the session"
RESULT_KEY = f"result:{ORDER}"
ANSWER_CID, RESULT_CID = utils.unixfs_cid(ANSWER), utils.unixfs_cid(RESULT)


class Started(Processes):
    """Processes whose process started again looks at its order through the
    placement: start() is that start, up to the placement's first tick, the
    clocks its chain's time; `node` its handle, `placement` its placement."""

    def start(self):
        net = self.net
        file = placement.PlacementFile(self.base / "placement.json", POX)
        file.hold(order={"id": ORDER, "request": 3, "created": 1})
        net.queue = sends.Sends(31337, ACCOUNT.address, LOG, net.clock)
        net.queue.take_up(self.queue_file)
        net.queue.attach(net.w3, ACCOUNT, net.network)
        self.agent.take_up_runs([SimpleNamespace(name=NETWORK, contract_address=POX)])
        self.monkeypatch.setattr(self.agent, "time", SimpleNamespace(
            sleep=self.sleep, monotonic=net.clock, time=lambda: net.chain.time_of(net.chain.head),
            strftime=time.strftime, gmtime=time.gmtime))
        self.node = self.handle(10)
        net.client.strings[3] = STRINGS
        net.node.pins.clear()
        self.placement = placement.Placement(
            ACCOUNT.address, net.client, sends.Sender(net.queue, net.network), net.run.chain.pox, file, LOG, DAY, 9000,
            lambda: None, lambda t: None, lambda metadata1: None, None, None, None,
            SimpleNamespace(take=self.take, free=lambda: self.agent.release_task_slot(NETWORK)), None,
            ended=self.node._EtnyPoXNode__placement_ended)

    def take(self):
        hold = self.agent.take_over_task_slot(NETWORK)
        if hold is not None:
            hold.give()
            return True
        return self.agent.try_acquire_task_slot(NETWORK)

    @property
    def windows(self):
        return self.node._EtnyPoXNode__file_windows

    def upkeep(self):
        self.node._EtnyPoXNode__file_windows_upkeep(None)

    def handed(self):
        return {t["hash"] for t in self.net.chain.handed}


@pytest.fixture
def started(agent, monkeypatch, tmp_path, start_state):
    p = Started(agent, monkeypatch, tmp_path)
    p.net.node.record = False
    p.node = None
    yield p
    for window in p.windows if p.node is not None else []:
        window.hold.give()


def row_landed(p):
    """Row 0 of the order on the chain and in the count of its files, the
    pin of its object not recorded."""
    p.net.stage(0, data=ANSWER)
    for _ in range(20):
        p.net.tick(mine=True)
        if p.run_file()["rows"]["done"] is not None:
            return
    raise AssertionError("the row is counted")


def result_out(p):
    """The result's send out, its result.txt in the order's folder."""
    net = p.net
    net.finish(1, result=RESULT)
    for _ in range(40):
        net.run.tick()
        net.queue.step()
        status = net.queue.status(RESULT_KEY)
        if status is not None and status.state == sends.OUT:
            return
        net.chain.mine()
        net.clock.t += order_run.TICK_SECONDS
    raise AssertionError("the result's send is out")


def still_out_in_the_queue(p):
    p.net.chain.mine()


def gone_from_the_queue(p):
    """Mined so long before that the queue settles the send and forgets it
    before the placement's first tick."""
    p.net.chain.mine(20)


def mined_before_the_runs_next_read(p):
    p.net.chain.mine()
    p.net.queue.step()
    assert p.net.queue.status(RESULT_KEY).state == sends.MINED and p.run_file()["posted"] is None


@pytest.mark.parametrize("stop", [still_out_in_the_queue, gone_from_the_queue, mined_before_the_runs_next_read],
                         ids=lambda f: f.__name__.replace("_", " "))
def test_an_order_closed_by_its_result_while_no_process_ran_has_its_run_ended_and_its_files_window_opened(started,
                                                                                                          stop):
    p = started
    row_landed(p)
    result_out(p)
    stop(p)
    before = p.run_file()
    assert before["end"] is None and before["posted"] is None
    handed = p.handed()
    p.start()
    if stop is gone_from_the_queue:
        p.net.queue.step()
        p.net.queue.step()
        assert p.net.queue.status(RESULT_KEY) is None
    p.placement.tick()
    chain = p.net.chain
    state = p.run_file()
    assert state["end"][0] == order_run.POSTED
    assert (state["posted"], state["posted_at"]) == (p.net.result_block, chain.time_of(p.net.result_block))
    assert p.handed() == handed and p.errors == []
    assert p.placement.order is None and p.agent.get_task_running_on() is None
    window, = p.windows
    assert (window.cid, window.size, window.at) == (RESULT_CID, len(RESULT), state["posted_at"])
    done = order_rows.file_done(state["rows"]["done"], window.at, len(RESULT), state["rows"]["validators"])
    assert window.end == done + order_run.unset_limit(31337)
    assert [pin.cid for pin in window.unpinned] == [ANSWER_CID]
    p.upkeep()
    assert {cid for cid, _ in p.net.node.pins} == {ANSWER_CID, RESULT_CID} and utils.collection_held()
    chain.mine(int(window.end - chain.time_of(chain.head)) // chain.block_seconds + 1, take=False)
    p.upkeep()
    assert p.windows == [] and not utils.collection_held()


def test_an_order_canceled_while_no_process_ran_has_the_window_of_its_rows_opened(started):
    p = started
    row_landed(p)
    p.net.end()
    p.start()
    p.placement.tick()
    state = p.run_file()
    assert state["end"][0] == order_run.CLOSED_BY_CHAIN and state["posted"] is None
    window, = p.windows
    assert window.cid is None and [pin.cid for pin in window.unpinned] == [ANSWER_CID]
    assert window.end == state["rows"]["done"] + order_run.unset_limit(31337)
    p.upkeep()
    assert [cid for cid, _ in p.net.node.pins] == [ANSWER_CID] and utils.collection_held()
    assert p.placement.file.out[3][1] == f"its order {ORDER} with this node is CANCELED (settlementOutcome 0)"


def test_an_order_whose_run_file_holds_its_end_is_not_run_again(started, monkeypatch):
    p = started
    row_landed(p)
    result_out(p)
    p.net.chain.mine()
    p.start()
    p.placement.tick()
    text = p.net.run_file.read_text()
    assert p.run_file()["end"] is not None
    for window in p.windows:
        window.hold.give()
    monkeypatch.setattr(p.agent, "_file_windows", {})

    def run_again(*args, **kwargs):
        raise AssertionError("the run of an order that ended")
    monkeypatch.setattr(p.agent.EtnyPoXNode, "_EtnyPoXNode__go_on", run_again)
    p.start()
    p.placement.tick()
    for window in p.agent.file_windows_of(NETWORK):
        window.hold.give()
    assert p.net.run_file.read_text() == text and p.errors == [] and p.placement.order is None


def test_an_order_that_ended_waits_for_the_slot_another_network_holds(started, monkeypatch):
    p = started
    row_landed(p)
    p.net.end()
    p.start()
    monkeypatch.setattr(p, "take", lambda: False)
    p.placement.slot.take = p.take
    for _ in range(3):
        p.placement.tick()
        assert p.placement.order["id"] == ORDER and p.run_file()["end"] is None and p.windows == []
    p.placement.slot.take = lambda: Started.take(p)
    p.placement.tick()
    assert p.placement.order is None and p.run_file()["end"] is not None and len(p.windows) == 1


# ------------------------------------------------------ the result on the chain

def net_with_result(tmp_path):
    """A Net whose run holds its stored result, its send asked and not
    signed; the process ended then, with the queue, and the run started
    again from its file."""
    net = Net(tmp_path / "order")
    net.result_path = str(tmp_path / order_run.RESULT_OBJECT)
    net.run = net.run_of()
    net.finish(0, result=RESULT)
    net.run.tick()
    assert net.run.state["result"] is not None
    net.restart(str(tmp_path / "sends_31337.json"))
    return net


def landed(net, text):
    """The order CLOSED by the result `text` in a new block, the queue
    holding no send of it."""
    net.chain.mine()
    net.result_text, net.result_block = text, net.chain.head
    net.session.closed_at = net.chain.head


def test_a_result_on_the_chain_of_another_text_is_not_the_runs(tmp_path):
    net = net_with_result(tmp_path)
    landed(net, "v3:another result")
    assert net.run.tick().kind == order_run.CLOSED_BY_CHAIN and net.run.state["posted"] is None


def test_the_nodes_own_closing_on_the_chain_ends_the_run_as_its_own(tmp_path):
    net = net_with_result(tmp_path)
    net.run.state["closing"] = order_run.close_text("Order 7: Task execution failed")
    landed(net, net.run.state["closing"])
    assert net.run.tick().kind == order_run.CLOSED_OWN and net.run.state["closed"] == net.result_block


def test_a_result_the_chain_gives_no_answer_for_is_read_again_at_the_next_tick(tmp_path):
    net = net_with_result(tmp_path)
    landed(net, net.run.state["result"]["stored"])
    answers = net.chain.contracts[POX.lower()].answers
    digest = answers.pop("orderResultDigest")
    assert net.run.tick() is None and net.run.state["end"] is None
    answers["orderResultDigest"] = digest
    net.clock.t += order_run.TICK_SECONDS
    assert net.run.tick().kind == order_run.POSTED and net.run.state["posted"] == net.result_block
    assert net.run.state["posted_at"] == net.chain.time_of(net.result_block)
