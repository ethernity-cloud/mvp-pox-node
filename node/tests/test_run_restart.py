"""The agent's process started again on an order whose trustedzone has ended
(etny-node.py take_up_runs, take_up_run, __run_order, __go_on,
__start_stands, __call_in_bucket): the enclave's end stands in the order's
run file (its transaction.call read, its stored result taken) or in its
bucket alone, and the order's run goes on from it with no container asked,
started or removed: one result on the chain, none of the node's own
closing. The order ends POSTED where the process ended with the stored
result taken and its send waiting, with transaction.call read and its
objects not, with transaction.call in the bucket and not read, inside the
start window and past it, and with the result's send out in the queue's
file; also where the start took no run up. An object store that gives no
answer is asked again, and nothing is closed meanwhile. A start read and not
recorded, output rows below the call's cover not sent and a stored result,
all in one run file, go to the chain in that order, each once. On rows_net's
chain, bucket and rows, with a real queue and its file, docker answering no
container (test_run_file's start_state)."""
import time
from types import SimpleNamespace

import pytest

import order_run
import placement
import pox_client
import sends
import utils
from litvm_spec import spec_json
from rows_net import ACCOUNT, LOG, ORDER, POX, REQUESTER, Net
from test_order_run import METADATA, TRUSTEDZONE, RunLogger, agent
from test_order_run_tick import vector
from test_run_file import start_state

NETWORK = "A"
BUCKET = utils.order_bucket_name(TRUSTEDZONE, "v3")
STRINGS = pox_client.RequestStrings(3, *METADATA[1:5])
START_TIMEOUT = 900
ANSWERS = [b"the answer of step %d" % n for n in range(2)]


class Processes:
    """ORDER on rows_net's Net, its run file in the folder of the network's
    orders and its queue on its file: `net.run` and `net.queue` are the
    process that ends, which a test ticks; again() is the process started
    after it, its reads, its queue and its bucket the net's, whose every
    sleep is a pass of the queue, a block of the chain and 5 s of its clock,
    the pins asked before it recorded then."""

    def __init__(self, agent, monkeypatch, tmp_path, started=True):
        self.agent = agent
        self.monkeypatch = monkeypatch
        self.base = tmp_path / NETWORK
        self.net = Net(self.base / "orders" / str(ORDER), state=order_run.run_state(ORDER, BUCKET, POX))
        self.queue_file = str(tmp_path / "sends_31337.json")
        self.net.queue.take_up(self.queue_file)
        if not started:
            self.net.session.start_block = None
        self.net.store.objects[order_run.START_OBJECT] = vector()["object"].encode()
        # The lines at ERROR of the process started again, its sleeps, what
        # runs at each, and what the start answered and took up.
        self.errors = []
        self.sleeps = 0
        self.on_sleep = lambda: None
        self.kept = self.taken = None

    def run_file(self):
        return order_run.read_run(str(self.net.run_file), ORDER, POX)

    def again(self, approved_ago=10, named=True):
        """The process started again, the order approved `approved_ago`
        seconds before the newest block, placement.json naming it where
        `named`: its queue taken up, the run files read (take_up_runs), the
        order run (process_order) to its end, the holds of its files'
        windows given back."""
        net = self.net
        if named:
            placement.PlacementFile(self.base / "placement.json", POX).hold(
                order={"id": ORDER, "request": 3, "created": 1})
        net.queue = sends.Sends(31337, ACCOUNT.address, LOG, net.clock)
        net.queue.take_up(self.queue_file)
        net.queue.attach(net.w3, ACCOUNT, net.network)
        self.kept = self.agent.take_up_runs([SimpleNamespace(name=NETWORK, contract_address=POX)])
        self.taken = dict(self.agent._runs_taken_up)
        self.monkeypatch.setattr(self.agent, "time", SimpleNamespace(
            sleep=self.sleep, monotonic=time.monotonic, time=time.time, strftime=time.strftime, gmtime=time.gmtime))
        node = self.handle(approved_ago)
        try:
            node.process_order(ORDER, STRINGS)
        finally:
            for window in node._EtnyPoXNode__file_windows:
                window.hold.give()

    def sleep(self, seconds):
        net = self.net
        self.sleeps += 1
        assert self.sleeps < 200, "the order's run ends"
        net.node.recorded |= {cid for cid, _ in net.node.pins}
        net.queue.step()
        net.chain.mine()
        net.clock.t += 5
        self.on_sleep()

    def handle(self, approved_ago):
        """The order-processing handle of the process started again."""
        net = self.net
        at = net.chain.time_of(net.chain.head) - approved_ago
        for name, value in (("orderApprovedAt", at), ("orderPlacedAt", at),
                            ("orderDeclared", {"commits": 0, "newKeys": 0, "startTimeoutSeconds": START_TIMEOUT}),
                            ("_getDORequest", {"downer": REQUESTER, "cpuRequest": 1, "memoryRequest": 1,
                                               "storageRequest": 1, "bandwidthRequest": 1, "duration": 24,
                                               "maxPrice": 3, "status": 1})):
            net.chain.answer(POX, name, value)
        net.network.block_time = 5
        node = object.__new__(self.agent.EtnyPoXNode)
        node.logger = RunLogger(self.errors)
        node.cache_config = SimpleNamespace(base_path=self.base)
        chain = net.run.chain
        for name, value in (("network", NETWORK), ("network_config", net.network), ("pox_client", chain.client),
                            ("etny", chain.pox), ("pricing", chain.pricing), ("matching", None),
                            ("sender", sends.Sender(net.queue, net.network)), ("file_windows", []),
                            ("enclave_up", False), ("dial_validators", lambda: None)):
            setattr(node, f"_EtnyPoXNode__{name}", value)
        node.storage = SimpleNamespace(
            stated_size=net.node.stat, own_file=net.node.fetch, cache=SimpleNamespace(contains=net.node.pinned),
            pinning=net.node.pinning, pin_file_deferred=lambda path, name, attempts, delay: net.node.pin(path, name))

        def of(bucket, call, *args):
            assert bucket == BUCKET
            return call(*args)
        node.swift_stream_service = SimpleNamespace(
            read_object=lambda bucket, name, bound, path=None: of(bucket, net.store, name, bound, path),
            object_size=lambda bucket, name: of(bucket, net.node.has, name),
            object_names=lambda bucket, prefix, limit: of(bucket, net.node.names, prefix, limit),
            upload_file=lambda bucket, name, path: of(bucket, net.node.put, name, path),
            delete_file=lambda bucket, name: of(bucket, net.node.remove, name))
        return node


def the_result_taken_and_its_send_waiting(p):
    p.net.finish(0)
    p.net.run.tick()
    state = p.run_file()
    assert state["result"] is not None and state["sends"] == [f"result:{ORDER}"]
    assert p.net.queue.status(f"result:{ORDER}").state == sends.WAITING


def transaction_call_read_and_its_objects_not(p):
    p.net.finish(0)
    text = p.net.store.objects.pop(order_run.TRANSACTION_OBJECT)
    p.net.run.tick()
    p.net.store.objects[order_run.TRANSACTION_OBJECT] = text
    state = p.run_file()
    assert state["call"] is not None and state["result"] is None


def transaction_call_in_the_bucket_and_not_read(p):
    p.net.run.tick()
    p.net.finish(0)
    state = p.run_file()
    assert state["start"] is not None and state["call"] is None


def the_results_send_out(p):
    p.net.finish(0)
    p.net.tick(mine=False)
    p.net.tick(mine=False)
    assert p.net.queue.status(f"result:{ORDER}").state == sends.OUT and p.run_file()["end"] is None


def posted_once(p, start_state, sent, rows=0):
    """The order ended POSTED: the sends `sent` mined with status 1, in that
    order, each handed under one hash, the result the stored one with the
    call's cover of `rows` rows; no closing asked, no line at ERROR, and of
    docker the start's one look at the trustedzone and the listings of the
    enclaves' removal alone."""
    net = p.net
    state = p.run_file()
    assert state["end"][0] == order_run.POSTED and state["closing"] is None
    assert [t["name"] for t in net.chain.mined] == sent
    assert len({t["hash"] for t in net.chain.handed}) == len(sent)
    result = list(net.decoded(net.sent("_addResultToOrderV2")[0]).values())
    plain = spec_json("agent-objects.json")["vectors"]["result"]["plain"]
    cover = result[2]
    assert result[1] == f"v3:{plain['transactionTxt']}"
    assert (tuple(cover.values()) if isinstance(cover, dict) else tuple(cover))[:2] == (rows, 0)
    assert net.queue.status(f"close:{ORDER}") is None and f"close:{ORDER}" not in state["sends"] and p.errors == []
    commands = [c[:3] for c in start_state.commands]
    assert commands[0] == ["docker", "container", "inspect"]
    assert {tuple(c) for c in commands[1:]} <= {("docker", "ps", "-aq"), ("docker", "network", "ls")}


# Where the process ended, and whether the next one's start takes the run up.
ENDED = [(the_result_taken_and_its_send_waiting, True), (transaction_call_read_and_its_objects_not, True),
         (transaction_call_in_the_bucket_and_not_read, False), (the_results_send_out, True)]


@pytest.mark.parametrize("ended, taken_up", ENDED, ids=[ended.__name__.replace("_", " ") for ended, _ in ENDED])
@pytest.mark.parametrize("approved_ago", [10, 20 * START_TIMEOUT], ids=["inside the start window", "past it"])
def test_the_enclaves_end_is_posted_by_the_next_process_with_no_container(agent, monkeypatch, tmp_path, start_state,
                                                                          ended, taken_up, approved_ago):
    p = Processes(agent, monkeypatch, tmp_path)
    ended(p)
    p.again(approved_ago)
    assert p.kept is None and (NETWORK in p.taken) is taken_up
    posted_once(p, start_state, ["_addResultToOrderV2"])


def test_a_run_file_that_holds_its_call_goes_on_where_the_start_took_no_run_up(agent, monkeypatch, tmp_path,
                                                                               start_state):
    p = Processes(agent, monkeypatch, tmp_path)
    the_result_taken_and_its_send_waiting(p)
    p.again(named=False)
    assert p.taken == {}
    posted_once(p, start_state, ["_addResultToOrderV2"])


def test_an_object_store_that_gives_no_answer_is_asked_again_and_nothing_is_closed_meanwhile(
        agent, monkeypatch, tmp_path, start_state, caplog):
    p = Processes(agent, monkeypatch, tmp_path)
    transaction_call_in_the_bucket_and_not_read(p)
    p.net.node.unanswered.add(order_run.CALL_OBJECT)

    def answering():
        assert p.net.queue.sends == {}
        if p.sleeps == 4:
            p.net.node.unanswered.clear()
            p.on_sleep = lambda: None
    p.on_sleep = answering
    p.again()
    posted_once(p, start_state, ["_addResultToOrderV2"])
    assert [r.getMessage() for r in caplog.records if "its bucket gave no answer" in r.getMessage()] == [
        f"Order {ORDER}: its bucket gave no answer (the object store gave no answer for transaction.call); it is "
        f"read again"]


def test_a_start_not_recorded_rows_not_sent_and_a_stored_result_go_to_the_chain_in_their_order_each_once(
        agent, monkeypatch, tmp_path, start_state):
    """The process ends with nothing of the order handed: its start object
    read and no start recorded, the two output rows below its call's cover
    counted and not sent, the pins of their objects not recorded, its stored
    result taken."""
    p = Processes(agent, monkeypatch, tmp_path, started=False)
    p.net.node.record = False
    for position, data in enumerate(ANSWERS):
        p.net.stage(position, data=data)
    p.net.finish(2)
    for _ in range(8):
        p.net.run.tick()
        p.net.clock.t += order_run.TICK_SECONDS
    state = p.run_file()
    assert "block" not in state["start"] and state["call"]["cover"][0] == 2 and state["result"] is not None
    assert state["rows"]["next"] == 2 and state["sends"] == [f"start:{ORDER}"] and p.net.chain.handed == []
    p.again()
    assert NETWORK in p.taken
    posted_once(p, start_state, ["start", "addOutput", "addOutput", "_addResultToOrderV2"], rows=2)
    assert [row for _, row in p.net.session.outputs] == sorted(p.net.signed, key=p.net.signed.get)
