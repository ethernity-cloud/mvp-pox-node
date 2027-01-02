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
all in one run file, go to the chain in that order, each once, whether the
pins of the rows' objects are recorded or not and where the rows name no
object. The values the next process starts an order's trustedzone again from are
those its file was written from, where the node holds both composes they
are of. result.txt is on disk before the run file names the stored result,
and one missing or short at the next process's start is read again from the
bucket before its pin is asked; where the bucket holds none the result is
posted without it. An order whose compose gives its enclaves no file of a
store user goes on by the agent's own reads where its run file or its bucket
holds transaction.call (test_run_file holds its end where neither does).
Every user of the store is removed with the enclaves at a run's end. A start
whose send the wallet's queue holds out or mined while sessionOf does not
hold it is waited for within the order's start time-out, no enclave started
meanwhile: landed, the order is posted from its transaction.call or closed;
replaced, reverted or taken off its nonce, its run begins anew, as at once
where the queue holds none or one waiting; the time-out passed, it is closed.
On
rows_net's chain, bucket and rows, with a real queue and its file, docker
answering no container (test_run_file's start_state)."""
import contextlib
import functools
import json
import logging
import os
import time
from types import SimpleNamespace

import pytest

import certified_builds
import order_rows
import order_run
import placement
import pox_client
import sends
import utils
from litvm_spec import spec_json
from rows_net import ACCOUNT, LOG, ORDER, POX, REQUESTER, Net
from store_standin import AdminStore
from test_order_run import (BUILD, CAS_BUILD_TEXT, COMPOSE, COMPOSE_TEXT, METADATA, TREE, TRUSTEDZONE, RunLogger, agent,
                            service_lines)
from test_order_run_tick import vector
from test_run_file import order_compose, start_state

NETWORK = "A"
BUCKET = utils.order_bucket_name(TRUSTEDZONE, "v3")
STRINGS = pox_client.RequestStrings(3, *METADATA[1:5])
START_TIMEOUT = 900
ANSWERS = [b"the answer of step %d" % n for n in range(2)]
RESULT = b"the result of the session"
START = f"start:{ORDER}"
CLOSE_ORDER = order_run.close_order


class Processes:
    """ORDER on rows_net's Net, its run file in the folder of the network's
    orders and its queue on its file: `net.run` and `net.queue` are the
    process that ends, which a test ticks; again() is the process started
    after it, its reads, its queue and its bucket the net's, whose every
    sleep is a pass of the queue, a block of the chain, which takes the
    pool's transactions where `takes`, and 5 s of its clock, the pins asked
    before it recorded then. Both read result.txt into
    `result_path` and ask its pin of the net's node. The order's compose
    gives its enclaves the files of their store users, of which none stands;
    the store's admin calls are `admin`'s."""

    def __init__(self, agent, monkeypatch, tmp_path, started=True):
        self.agent = agent
        self.monkeypatch = monkeypatch
        self.base = tmp_path / NETWORK
        self.net = Net(self.base / "orders" / str(ORDER))
        self.result_path = self.base / "orders" / str(ORDER) / f"etny-order-{ORDER}" / order_run.RESULT_OBJECT
        self.result_path.parent.mkdir(parents=True)
        order_compose(self.result_path.parent.parent)
        self.admin = AdminStore(monkeypatch)
        self.net.pins, self.net.result_path = self.net.node, str(self.result_path)
        self.net.run = self.net.run_of(order_run.run_state(ORDER, BUCKET, POX))
        self.queue_file = str(tmp_path / "sends_31337.json")
        self.net.queue.take_up(self.queue_file)
        if not started:
            self.net.session.start_block = None
        self.net.store.objects[order_run.START_OBJECT] = vector()["object"].encode()
        # The certified builds the node knows, none at first.
        self.builds = certified_builds.CertifiedBuilds(self.base / "certified_builds.json", POX, LOG)
        # The lines at ERROR of the process started again, its sleeps, what
        # runs before its order's run and at each sleep, and what the start
        # answered and took up.
        self.errors = []
        self.sleeps = 0
        self.takes = True
        self.on_start = self.on_sleep = lambda: None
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
        self.monkeypatch.setattr(order_run, "close_order", functools.partial(CLOSE_ORDER, sleep=self.sleep,
                                                                             clock=net.clock))
        node = self.handle(approved_ago)
        self.on_start()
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
        net.chain.mine(take=self.takes)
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
                            ("enclave_up", False), ("dial_validators", lambda: None),
                            ("number_of_cpus", 8), ("certified_builds", self.builds), ("cas_selection", None)):
            setattr(node, f"_EtnyPoXNode__{name}", value)
        node.storage = SimpleNamespace(
            stated_size=net.node.stat, own_file=net.node.fetch, cache=SimpleNamespace(contains=net.node.pinned),
            pinning=net.node.pinning, spooled_files=net.node.spooled,
            pin_file_deferred=lambda path, name, attempts, delay: net.node.pin(path, name))

        def of(bucket, call, *args):
            assert bucket == BUCKET
            return call(*args)
        node.swift_stream_service = SimpleNamespace(
            within=lambda deadline: contextlib.nullcontext(),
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


def posted_once(p, start_state, sent, rows=0, cid=None):
    """The order ended POSTED: the sends `sent` mined with status 1, in that
    order, each handed under one hash, the result the stored one with the
    call's cover of `rows` rows and the CID `cid` of its result.txt (None
    for none); no closing asked, no line at ERROR, and of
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
    assert result[1] == f"v3:{plain['transactionTxt']}" + (f":{cid}" if cid else "")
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


def test_every_user_of_the_store_is_removed_with_the_enclaves_at_the_runs_end(agent, monkeypatch, tmp_path,
                                                                              start_state):
    p = Processes(agent, monkeypatch, tmp_path)
    the_result_taken_and_its_send_waiting(p)
    p.admin.users.update({"ecldtz" + "0" * 14: ["a secret", None], "another": ["a secret", None]})
    p.again()
    posted_once(p, start_state, ["_addResultToOrderV2"])
    assert p.admin.users == {} and "user_add" not in [call for call, _ in p.admin.calls]


@pytest.mark.parametrize("ended", [ended for ended, _ in ENDED], ids=[e.__name__.replace("_", " ") for e, _ in ENDED])
def test_an_order_whose_compose_gives_no_store_user_goes_on_from_its_stored_call_and_ends_posted(
        agent, monkeypatch, tmp_path, start_state, ended):
    p = Processes(agent, monkeypatch, tmp_path)
    ended(p)
    order_compose(p.result_path.parent.parent, {})
    p.again()
    assert p.kept is None and p.taken == {}
    posted_once(p, start_state, ["_addResultToOrderV2"])


@pytest.mark.parametrize("missing", [None, "the request's compose", "the build's compose", "the build"])
def test_the_next_process_starts_the_trustedzone_again_from_its_certified_build_where_the_node_holds_it(
        agent, monkeypatch, tmp_path, start_state, missing):
    """The run the next process goes on with has the values the order's file
    was written from: a trustedzone its CAS refused is started again from
    the compose of its certified build, with the request's securelock; with
    a compose of theirs not held it has none, and is not started again."""
    p = Processes(agent, monkeypatch, tmp_path)
    the_result_taken_and_its_send_waiting(p)
    build = utils.unixfs_cid(CAS_BUILD_TEXT.encode())
    if missing != "the build":
        p.builds.found[TREE] = {TRUSTEDZONE: [BUILD.tree, build, "sha256:" + "ab" * 32]}
    for cid, text in ((COMPOSE, COMPOSE_TEXT), (build, CAS_BUILD_TEXT)):
        if missing != {COMPOSE: "the request's compose", build: "the build's compose"}[cid]:
            (p.base / cid).write_bytes(text.encode())
    handed, commands = [], []
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__run_enclaves",
                        lambda node, *args: handed.append((node, args[5])))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__next_cas_for_task", lambda node, refused: {
        "scone_cas_addr": "cas2.example:19765", "address": "0x" + "01" * 20})
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__enclave_up_run",
                        lambda node, services, *args, **kwargs: commands.append(services))
    monkeypatch.setattr(agent, "held_device_nodes", lambda paths: list(paths)[:1])
    p.again()
    (node, compose), = handed
    if missing is not None:
        assert compose is None
        return
    node._EtnyPoXNode__cas_selection = None
    assert node._EtnyPoXNode__names_cas(compose) is True
    assert node._EtnyPoXNode__restart_trustedzone(ORDER, compose, time.monotonic() + 60) is True
    assert commands == [["etny-trustedzone"]]
    written = (p.base / "orders" / str(ORDER) / "docker-compose.yml").read_text()
    trustedzone = service_lines(written, "etny-trustedzone")
    assert '      - "SCONE_CONFIG_ID=etny-pynithy-trustedzone-v3-0.0.2/application"' in trustedzone
    assert '      - "SCONE_CAS_ADDR=cas2.example:19765"' in trustedzone
    assert "\n  las:\n" in written
    assert not any("SCONE_" in line for line in service_lines(written, "etny-securelock"))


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


@pytest.mark.parametrize("answers, recorded", [(ANSWERS, False), (ANSWERS, True), ([None, None], True)],
                         ids=["the objects' pins not recorded", "the objects' pins recorded", "no object"])
def test_a_start_not_recorded_rows_not_sent_and_a_stored_result_go_to_the_chain_in_their_order_each_once(
        agent, monkeypatch, tmp_path, start_state, answers, recorded):
    """The process ends with nothing of the order handed: its start object
    read and no start recorded, the two output rows below its call's cover
    read and not asked of the queue, since no start is recorded, their
    objects `answers` pinned and `recorded` or not, its stored result
    taken."""
    p = Processes(agent, monkeypatch, tmp_path, started=False)
    p.net.node.record = recorded
    for position, data in enumerate(answers):
        p.net.stage(position, data=data)
    p.net.finish(2)
    for _ in range(8):
        p.net.run.tick()
        p.net.clock.t += order_run.TICK_SECONDS
    state = p.run_file()
    assert "block" not in state["start"] and state["call"]["cover"][0] == 2 and state["result"] is not None
    assert state["rows"]["next"] == 0 and state["sends"] == [f"start:{ORDER}"] and p.net.chain.handed == []
    assert [p.net.queue.status(f"row:{ORDER}:{n}") for n in range(2)] == [None, None]
    p.again()
    assert NETWORK in p.taken
    posted_once(p, start_state, ["start", "addOutput", "addOutput", "_addResultToOrderV2"], rows=2)
    assert [row for _, row in p.net.session.outputs] == sorted(p.net.signed, key=p.net.signed.get)


# ------------------------------------------ a start the queue still holds

STANDS = (f"Order {ORDER}: Task execution failed, its start is recorded and its trustedzone does not run: no enclave "
          f"is started for it again")
PAST = (f"Order {ORDER}: Task execution failed, the enclave environment did not start within the order's start "
        f"time-out of {START_TIMEOUT} s from its approval")
ANEW = "its run begins anew"


def with_its_start(agent, monkeypatch, tmp_path, state=sends.OUT, prepare=lambda net: None):
    """The Processes on the net `prepare` prepared whose first process ended
    with its start object read, its transaction.call not, and its start in
    the queue as `state`: waiting, which the queue's file does not hold, out
    in the chain's pool, or mined."""
    p = Processes(agent, monkeypatch, tmp_path, started=False)
    prepare(p.net)
    for _ in range(10):
        p.net.run.tick()
        status = p.net.queue.status(START)
        if status is not None and status.state == state:
            break
        p.net.queue.step()
        if state == sends.MINED:
            p.net.chain.mine()
    kept = p.run_file()
    assert p.net.queue.status(START).state == state and START in kept["sends"] and kept["call"] is None
    return p


def begins_anew(agent, monkeypatch):
    """A run that begins anew ends at its request's strings, refused with
    ANEW: the line it is closed with."""
    monkeypatch.setattr(agent, "request_cids", lambda metadata: (None, ANEW))
    return f"Refusing order {ORDER}: {ANEW}"


def waits_said(caplog):
    return [m for m in caplog.messages if "is waited for" in m]


def waits(state):
    return [f"Order {ORDER}: the start its run file names is not recorded and its send {START} is {state}: its end is "
            f"waited for within the order's start time-out, and no enclave is started for the order before it"]


def closed_by_the_node(p, start_state, text, mined):
    """The order ended with the node's own closing of `text`, the
    transactions of the wallet `mined` as (name, status) in their order, and
    of docker the start's one look at the trustedzone alone was asked."""
    assert [(t["name"], t["status"]) for t in p.net.chain.mined] == mined
    assert p.net.result_text == order_run.close_text(text) and [said for _, said in p.errors] == [text]
    assert [c[:3] for c in start_state.commands] == [["docker", "container", "inspect"]]


def test_a_start_that_is_out_is_waited_for_and_its_order_closed_once_it_lands(agent, monkeypatch, tmp_path,
                                                                              start_state, caplog):
    caplog.set_level(logging.INFO)
    p, ticked = with_its_start(agent, monkeypatch, tmp_path), []
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__tick_meanwhile", lambda node: ticked.append(p.sleeps))
    p.again()
    closed_by_the_node(p, start_state, STANDS, [("start", 1), ("_addResultToOrderV2", 1)])
    assert waits_said(caplog) == waits("out") and ticked == [0]


def test_a_start_that_is_out_and_lands_is_gone_on_with_from_the_call_in_the_bucket(agent, monkeypatch, tmp_path,
                                                                                   start_state, caplog):
    caplog.set_level(logging.INFO)
    p = with_its_start(agent, monkeypatch, tmp_path)
    p.net.finish(0)
    p.again()
    posted_once(p, start_state, ["start", "_addResultToOrderV2"])
    assert waits_said(caplog) == waits("out")


def test_a_start_mined_in_a_block_the_rpc_does_not_hold_yet_is_waited_for(agent, monkeypatch, tmp_path, start_state,
                                                                         caplog):
    caplog.set_level(logging.INFO)
    p = with_its_start(agent, monkeypatch, tmp_path, sends.MINED)
    p.net.chain.lag = p.net.chain.head - p.net.session.start_block + 2
    p.again()
    closed_by_the_node(p, start_state, STANDS, [("start", 1), ("_addResultToOrderV2", 1)])
    assert waits_said(caplog) == waits("mined")


def replaced(p):
    """Another transaction of the wallet takes the start's nonce."""
    p.net.chain.outside(ACCOUNT.address)
    return (None, 1)


def reverted(p):
    outcome = p.net.chain.outcome
    p.net.chain.outcome = lambda transaction: 0 if transaction["name"] == "start" else outcome(transaction)
    return ("start", 0)


def taken_off_its_nonce(p):
    """The base fee stands above the order's gas price cap until the start's
    send has ended."""
    from test_capped_order_sends import base_fee
    base_fee(p.net, 10)

    def falls():
        if p.net.queue.status(START).state == sends.CANCELLED:
            base_fee(p.net, 1)
            p.on_sleep = lambda: None
    p.on_sleep = falls
    return (None, 1)


@pytest.mark.parametrize("ends", [replaced, reverted, taken_off_its_nonce], ids=lambda f: f.__name__.replace("_", " "))
def test_the_run_of_a_start_that_is_out_and_does_not_land_begins_anew_once_its_send_has_ended(
        agent, monkeypatch, tmp_path, start_state, caplog, ends):
    from test_capped_order_sends import capped
    caplog.set_level(logging.INFO)
    p = with_its_start(agent, monkeypatch, tmp_path, prepare=capped)
    text, took = begins_anew(agent, monkeypatch), []
    p.on_start = lambda: took.append(ends(p))
    p.again()
    closed_by_the_node(p, start_state, text, took + [("_addResultToOrderV2", 1)])
    assert waits_said(caplog) == waits("out") and p.net.queue.status(START).state in sends.ENDS


@pytest.mark.parametrize("held", [True, False], ids=["a start waiting in the queue", "a start the queue does not hold"])
def test_a_run_whose_start_was_never_signed_begins_anew_at_once_and_sends_none(agent, monkeypatch, tmp_path,
                                                                              start_state, caplog, held):
    caplog.set_level(logging.INFO)
    p = with_its_start(agent, monkeypatch, tmp_path, sends.WAITING)
    text, start = begins_anew(agent, monkeypatch), p.run_file()["start"]
    if held:
        p.on_start = lambda: p.net.queue.want(START, p.net.run.chain.start_call(start["wallet"], start["attestation"]),
                                              "start", lambda block: False)
    p.again()
    closed_by_the_node(p, start_state, text, [("_addResultToOrderV2", 1)])
    assert waits_said(caplog) == [] and [t["name"] for t in p.net.chain.handed] == ["_addResultToOrderV2"]


@pytest.mark.parametrize("approved_ago, said", [(START_TIMEOUT - 30, waits("out")), (START_TIMEOUT + 30, [])],
                         ids=["while it is waited for", "before the process's start"])
def test_an_order_whose_start_is_out_when_its_start_time_out_passes_is_closed(agent, monkeypatch, tmp_path,
                                                                             start_state, caplog, approved_ago, said):
    """The start and the closing behind it are mined once the closing is
    asked; the closing's cover is sessionOf's at its ask, which a start
    mined before it changes, and it is asked again with the cover since."""
    caplog.set_level(logging.INFO)
    p = with_its_start(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "time_left", lambda deadline, step: utils.time_left(deadline - 5 * p.sleeps, step))
    p.takes = False

    def closing():
        p.takes = bool(p.errors)
    p.on_sleep = closing
    p.again(approved_ago)
    closed_by_the_node(p, start_state, PAST, [("start", 1), ("_addResultToOrderV2", 0), ("_addResultToOrderV2", 1)])
    assert waits_said(caplog) == said


# ------------------------------------------------------------- result.txt

def result_taken(agent, monkeypatch, tmp_path):
    """The Processes whose first process took the stored result with its
    result.txt of RESULT and asked its pin, not recorded; and its CID."""
    p = Processes(agent, monkeypatch, tmp_path)
    p.net.node.record = False
    p.net.finish(0, result=RESULT)
    p.net.run.tick()
    cid = utils.unixfs_cid(RESULT)
    assert p.run_file()["result"]["cid"] == cid and p.result_path.read_bytes() == RESULT
    assert [asked for asked, _ in p.net.node.pins] == [cid]
    p.net.node.pins.clear()
    return p, cid


def test_result_txt_and_its_folders_entry_are_on_disk_before_the_run_file_names_the_result(agent, monkeypatch,
                                                                                          tmp_path):
    """The syncs in order: result.txt's bytes, its folder (asked on every
    platform and made on POSIX), then the run file that names the result."""
    p = Processes(agent, monkeypatch, tmp_path)
    events, fsync, sync_directory, keep = [], os.fsync, utils._sync_directory, p.net.run.keep

    def recording_sync(path):
        if os.path.samefile(path, p.result_path.parent):
            events.append("the sync of its folder")
        sync_directory(path)
    monkeypatch.setattr(utils, "_sync_directory", recording_sync)

    def recording_fsync(descriptor):
        synced = os.fstat(descriptor)
        for name, path in (("result.txt", p.result_path), ("its folder", p.result_path.parent)):
            if path.exists() and os.path.samestat(synced, os.stat(path)):
                events.append(name)
        return fsync(descriptor)
    monkeypatch.setattr(utils.os, "fsync", recording_fsync)
    p.net.run.keep = lambda text: (keep(text), json.loads(text)["result"] is not None and events.append("the run file"))
    p.net.finish(0, result=RESULT)
    p.net.run.tick()
    first = events[:events.index("the run file") + 1]
    assert first == ["result.txt", "the sync of its folder"] + (["its folder"] if os.name == "posix" else []) + [
        "the run file"]


@pytest.mark.parametrize("left", [None, RESULT[:7]], ids=["missing", "short"])
def test_a_result_txt_missing_or_short_at_the_next_start_is_read_again_from_the_bucket_pinned_and_posted(
        agent, monkeypatch, tmp_path, start_state, left):
    p, cid = result_taken(agent, monkeypatch, tmp_path)
    if left is None:
        p.result_path.unlink()
        p.result_path.parent.rmdir()
    else:
        p.result_path.write_bytes(left)
    p.again()
    posted_once(p, start_state, ["_addResultToOrderV2"], cid=cid)
    assert p.result_path.read_bytes() == RESULT
    assert p.net.node.pins == [(cid, f"the result of order {ORDER}")]


def test_a_result_txt_neither_in_the_folder_nor_in_the_bucket_is_posted_without_it_said_in_one_line(
        agent, monkeypatch, tmp_path, start_state, caplog):
    monkeypatch.setattr(order_rows, "PIN_WAIT_SECONDS", 0)
    p, cid = result_taken(agent, monkeypatch, tmp_path)
    p.result_path.unlink()
    del p.net.store.objects[order_run.RESULT_OBJECT]
    p.again()
    posted_once(p, start_state, ["_addResultToOrderV2"], cid=cid)
    assert p.net.node.pins == [] and not p.result_path.exists()
    assert [r.getMessage() for r in caplog.records if "does not hold" in r.getMessage()] == [
        f"Order {ORDER}: the node does not hold its result.txt ({cid}): its result.txt was not taken (is not in the "
        f"bucket); its result is posted and its file is not served"]


def test_a_bucket_that_gives_no_answer_for_result_txt_is_asked_again_and_its_pin_asked_then(
        agent, monkeypatch, tmp_path, start_state):
    p, cid = result_taken(agent, monkeypatch, tmp_path)
    p.result_path.unlink()
    p.net.store.down = True

    def answering():
        if p.sleeps == 3:
            assert p.net.node.pins == [] and p.net.queue.sends == {}
            p.net.store.down = False
    p.on_sleep = answering
    p.again()
    posted_once(p, start_state, ["_addResultToOrderV2"], cid=cid)
    assert p.net.node.pins == [(cid, f"the result of order {ORDER}")] and p.result_path.read_bytes() == RESULT
