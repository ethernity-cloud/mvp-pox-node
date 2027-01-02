"""What the node's loop waits for asks the slot's heartbeat meanwhile
(etny-node.py resume_processing, __local_duties, __waiting, __tick_meanwhile,
one_test_at_a_time; order_run.Run.beat; utils.waited, taken_within): each
call of Kubo's API and of the object store that answers nothing, in an idle
pass, in the clean-up pass, in an integration test's wait and its clean-up
and in a tick of an order's run; the wait for another network's integration
test; the start of an enclave's runtime. An object a test or a probe wrote is
read, and the integration bucket removed, within TEST_STORE_SECONDS
(SwiftStreamService.within).

The stand-in of a Kubo or a store that answers nothing takes a call and waits
until the heartbeat was asked while it waited, at most PATIENCE seconds, and
fails then as at its own time-out: no test depends on how fast the machine
is."""
import threading
import time
from types import SimpleNamespace

import pytest
import requests

import order_run
import swift_stream_service
import utils
from test_enclave_compose_runs import IMAGE, TREE, agent  # noqa: F401
from test_order_bucket import store_over
from test_replication_roads import layout, node_on
from test_tests_give_way import giving_node, looks  # noqa: F401

PATIENCE = 30
SLEEP = time.sleep
KEPT = utils.unixfs_cid(b"the compose of the latest trustedzone")
STATE = utils.unixfs_cid(b"a current state")
OLD = utils.unixfs_cid(b"an entry older than the retention")
SPOOLED = b"a result whose pin never landed"


class Silence:
    """Calls that answer nothing. `beats` holds the heartbeats asked and
    `calls` each call as (name, whether a heartbeat was asked while it
    waited)."""

    def __init__(self):
        self.beats = []
        self.calls = []

    def beat(self, *_):
        self.beats.append(threading.current_thread())

    def __call__(self, name, error=None, least=0.0):
        """Waits for a heartbeat, and at least `least` seconds, then raises
        `error` where given."""
        before, begun = len(self.beats), time.monotonic()
        while time.monotonic() - begun < (PATIENCE if len(self.beats) == before else least):
            SLEEP(0.002)
        self.calls.append((name, len(self.beats) > before))
        if error is not None:
            raise error


@pytest.fixture
def silence(monkeypatch, agent):
    """A Silence, the paces of the asks and of the heartbeat at 0."""
    monkeypatch.setattr(utils, "ASK_SECONDS", 0.005)
    monkeypatch.setattr(order_run, "BEAT_SECONDS", 0)
    monkeypatch.setattr(agent, "ENCLAVE_CONTAINER_POLL_SECONDS", 0)
    return Silence()


def bound(node, silence):
    """`node` bound to a matching, a standing and an acceptance, whose
    heartbeat is `silence`'s."""
    for name in ("matching", "standing", "acceptance"):
        setattr(node, f"_EtnyPoXNode__{name}", object())
    node._EtnyPoXNode__in_order_tick = silence.beat
    return node


def on_kubo(storage, silence):
    """`storage` on a local Kubo that answers no call; the time-outs its
    calls were made with, by their names."""
    timeouts = []

    def post(url, timeout=None, **kwargs):
        name = url.split("/api/v0/")[1]
        timeouts.append((name, timeout))
        silence(name, requests.exceptions.ReadTimeout("no answer"))
    for name in ("_api_call", "connect"):
        storage.__dict__.pop(name, None)
    storage.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    storage.api_base = "http://127.0.0.1:5001"
    storage.ipfs_timeout = 600
    storage.session = SimpleNamespace(post=post)
    return timeouts


class OnePass(threading.Event):
    def wait(self, timeout=None):
        self.set()
        return True


# --------------------------------------------------------------- an idle pass

@pytest.fixture
def idle(agent, monkeypatch, tmp_path, silence):
    """A node whose idle pass holds no duty but the read of Kubo's
    connection."""
    node, _ = node_on(agent, monkeypatch, tmp_path, layout(tmp_path), None)
    bound(node, silence)
    for name in ("matching_tick", "farm_tick", "verdicts_tick", "maybe_clear_ipfs_cache", "collect_asked_garbage",
                 "maybe_sync_ipfs_peers", "look_at_builds", "retry_holds", "maybe_retry_integration_tests"):
        setattr(node, f"_EtnyPoXNode__{name}", lambda: None)
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__network_config = SimpleNamespace(block_time=5)
    node._EtnyPoXNode__stopped_on_unsafe_only_platform = lambda: False
    node._EtnyPoXNode__start_tests_pending = False
    monkeypatch.setattr(agent, "stop_of", lambda name: OnePass())
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    return node


def test_each_call_of_the_connections_read_asks_the_heartbeat_and_its_id_ends_at_the_probes_bound(
        agent, monkeypatch, idle, silence):
    commands = []
    monkeypatch.setattr(utils.subprocess, "run", lambda command, **kwargs: commands.append(command))
    monkeypatch.setattr(utils, "_ipfs_last_restart", [-float("inf")])
    monkeypatch.setattr(utils, "_ipfs_restart_ended", [False])
    timeouts = on_kubo(idle.storage, silence)
    idle.resume_processing()
    # The try, and the three of the reconnect after the restart.
    assert silence.calls == [("id", True)] * 4 and commands == [["systemctl", "restart", "ipfs"]]
    assert timeouts == [("id", utils.Storage.IPFS_PROBE_SECONDS)] * 4 and idle.storage.api_up is False


def test_the_heartbeat_is_asked_after_each_duty_of_a_pass_on_the_chain_and_between_those_on_the_machine(
        agent, idle, silence):
    made = []
    for name in ("matching", "placement", "acceptor_place", "own_handover"):
        setattr(idle, f"_EtnyPoXNode__{name}", object())
    for name in ("matching_tick", "placement_tick", "keeper_tick", "own_handover_tick", "farm_tick", "verdicts_tick",
                 "maybe_clear_ipfs_cache", "collect_asked_garbage", "maybe_sync_ipfs_peers", "look_at_builds",
                 "retry_holds", "maybe_retry_integration_tests"):
        setattr(idle, f"_EtnyPoXNode__{name}", lambda name=name: made.append(name))
    idle._EtnyPoXNode__in_order_tick = lambda: made.append("heartbeat")
    idle.storage = SimpleNamespace(connect=lambda attempts: made.append("connect") or True, api_up=False)
    idle.resume_processing()
    on_chain = ["matching_tick", "placement_tick", "keeper_tick", "own_handover_tick", "farm_tick", "verdicts_tick"]
    assert made[:12] == [step for name in on_chain for step in (name, "heartbeat")]
    duties = [name for name in made[12:] if name != "heartbeat"]
    assert duties == ["maybe_clear_ipfs_cache", "collect_asked_garbage", "maybe_sync_ipfs_peers", "connect",
                      "look_at_builds", "retry_holds", "maybe_retry_integration_tests"]
    for before, after in (("maybe_clear_ipfs_cache", "collect_asked_garbage"), ("connect", "retry_holds"),
                          ("collect_asked_garbage", "maybe_sync_ipfs_peers"),
                          ("retry_holds", "maybe_retry_integration_tests")):
        assert "heartbeat" in made[made.index(before):made.index(after)]


# ---------------------------------------------------------------- the clean-up

@pytest.fixture
def cleaning(agent, monkeypatch, tmp_path, silence):
    """(node, time-outs): a node whose clean-up pass finds a spooled pin, a
    hash to keep, a current state and an entry past the retention, on a Kubo
    that answers nothing."""
    collect = agent.collect_garbage
    base = layout(tmp_path)
    node, _ = node_on(agent, monkeypatch, tmp_path, base, None)
    bound(node, silence)
    monkeypatch.setattr(agent, "collect_garbage", collect)
    monkeypatch.setattr(utils, "_ipfs_last_restart", [time.monotonic()])
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (TREE, KEPT)
    node._EtnyPoXNode__current_state_cids = lambda: {STATE}
    for cid in (KEPT, STATE, OLD):
        node.ipfs_cache.add(cid)
        node.ipfs_cache.mem[cid]["timestamp"] -= 30 * 86400
    (base / "pending_pins" / utils.unixfs_cid(SPOOLED)).write_bytes(SPOOLED)
    return node, on_kubo(node.storage, silence)


def test_each_call_of_the_clean_up_pass_asks_the_heartbeat_while_kubo_answers_nothing(cleaning, silence, monkeypatch):
    node, _ = cleaning
    # A spool's add that fails marks the client not connected, which ends
    # the calls of the pass: the pass runs with the spool and without it.
    node._EtnyPoXNode__clear_ipfs_cache()
    assert silence.calls == [("add", True)] and node.storage.api_up is False
    silence.calls.clear()
    monkeypatch.setattr(node.storage, "drain_pending_pins", lambda: 0)
    node.storage.api_up = True
    monkeypatch.setattr(node.storage, "restart_ipfs_service", lambda: None)
    node._EtnyPoXNode__clear_ipfs_cache()
    assert {name for name, _ in silence.calls} == {"pin/add", "pin/ls", "pin/rm", "files/mkdir", "repo/gc"}
    assert all(asked for _, asked in silence.calls)
    assert all(node.ipfs_cache.contains(cid) for cid in (KEPT, STATE, OLD))


def test_the_clean_up_asks_before_each_read_of_the_image_registry(cleaning, silence, monkeypatch):
    node, _ = cleaning
    read = []

    def latest(image):
        read.append(len(silence.beats))
        raise ConnectionError("no answer")
    node._EtnyPoXNode__latest_trustedzone_image = latest
    monkeypatch.setattr(node.storage, "drain_pending_pins", lambda: 0)
    node._EtnyPoXNode__clear_ipfs_cache()
    assert len(read) == 5 and all(b > a for a, b in zip([0] + read, read))


def test_the_pins_of_the_current_states_are_read_once_a_pass(agent, monkeypatch, tmp_path):
    from test_replication_roads import Kubo
    states = {utils.unixfs_cid(f"state {i}".encode()) for i in range(3)}
    kubo = Kubo(pinned=sorted(states)[:2])
    node, _ = node_on(agent, monkeypatch, tmp_path, layout(tmp_path), None, kubo=kubo)
    for cid in states:
        node.ipfs_cache.add(cid)
        node.ipfs_cache.mem[cid]["timestamp"] = 1.0
    node._EtnyPoXNode__judge_pin_cache(set(), states, 7 * 86400)
    assert kubo.calls == [("pin/ls", None)]
    # An entry whose state Kubo holds is refreshed; one it does not hold is
    # as old as it was.
    assert {cid for cid in states if node.ipfs_cache.get_timestamp(cid) > 1.0} == set(sorted(states)[:2])


# ------------------------------------------------ an integration test's store

@pytest.fixture
def tested(agent, monkeypatch, tmp_path, looks, silence):
    """(node, answers): giving_node with its real wait, reads and clean-up
    on a store whose client answers a call with the first of `answers[its
    name]`, once each, and nothing after them."""
    node, _, _, _, _ = giving_node(agent, monkeypatch, tmp_path, looks)
    monkeypatch.setattr(time, "monotonic", time.perf_counter)
    monkeypatch.setattr(agent, "TEST_STORE_SECONDS", 0.05)
    monkeypatch.setattr(agent, "INTEGRATION_TEST_SECONDS", 0.05)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__enclave_environment_down", lambda self: None)
    del node.wait_for_enclave_v2
    node.__dict__.pop("_EtnyPoXNode__clean_up_integration_test", None)
    node._EtnyPoXNode__enclave_failure = lambda: None
    bound(node, silence)
    answers = {}

    def call(name):
        def made(bucket, *args, **kwargs):
            if answers.get(name):
                return answers[name].pop(0)
            silence(name, TimeoutError("no answer"), least=0.08)
        return made
    node.swift_stream_service = store_over(SimpleNamespace(**{name: call(name) for name in (
        "stat_object", "get_object", "bucket_exists", "list_objects", "remove_object", "remove_bucket")}))
    return node, answers


def failed_once(agent):
    return agent.integration_test_passed == {} and agent.integration_test_retry[IMAGE][0] == 1


def test_a_tests_wait_and_its_clean_up_ask_the_heartbeat_and_end_at_their_bounds_while_the_store_answers_nothing(
        agent, tested, silence, caplog):
    node, _ = tested
    node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True)
    assert silence.calls == [("stat_object", True), ("bucket_exists", True)] and failed_once(agent)
    assert (f"Integration test of {IMAGE} produced no result: the object store gave no answer whether its enclave wrote "
            f"context_test.etny at the end of its wait.") in caplog.messages
    assert [m for m in caplog.messages if m.startswith("Unable to clean container: ")]


def test_a_tests_object_that_is_not_read_within_its_bound_is_no_result(agent, tested, silence, caplog):
    node, answers = tested
    answers.update(stat_object=[SimpleNamespace(size=4, etag="etag")] * 2, bucket_exists=[False])
    node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True)
    assert silence.calls == [("get_object", True)] and failed_once(agent)
    assert [m for m in caplog.messages if m.startswith(
        f"context_test.etny of {agent.INTEGRATION_BUCKET} was not read within 0.05 s (")]
    assert (f"Integration test of {IMAGE} produced no result: the object store gave no answer to the read of "
            f"context_test.etny, which its enclave wrote.") in caplog.messages
    assert not [m for m in caplog.messages if "this platform does not run it" in m]
    assert agent.integration_test_judged == {}


def test_a_tests_object_whose_read_an_orders_deadline_ends_raises_it(agent, tested, silence, monkeypatch):
    node, _ = tested
    node.integration_bucket_name = agent.INTEGRATION_BUCKET
    monkeypatch.setattr(agent, "TEST_STORE_SECONDS", 600)
    with pytest.raises(utils.DeadlinePassed):
        with node._EtnyPoXNode__waiting(node._EtnyPoXNode__tick_meanwhile):
            node._EtnyPoXNode__test_object("context_test.etny", 1024, time.monotonic() + 0.05)
    assert silence.calls == [("stat_object", True)]


# ------------------------------------------- the test of another network's loop

@pytest.fixture
def other_test(agent):
    """integration_test_lock held by another thread, as by the test of
    another network's loop, until `end` is set."""
    end, held = threading.Event(), threading.Event()

    def test():
        with agent.integration_test_lock:
            held.set()
            end.wait(PATIENCE)
    thread = threading.Thread(target=test, daemon=True)
    thread.start()
    assert held.wait(PATIENCE)
    yield end
    end.set()
    thread.join(PATIENCE)


def test_the_wait_for_the_test_of_another_network_asks_the_heartbeat(agent, monkeypatch, tmp_path, looks, silence,
                                                                     other_test):
    node, fetches, _, _, _ = giving_node(agent, monkeypatch, tmp_path, looks)
    bound(node, silence)
    at = []

    def beat():
        silence.beat()
        at.append(len(fetches))
        if len(silence.beats) == 3:
            other_test.set()
    node._EtnyPoXNode__in_order_tick = beat
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is True
    assert len(silence.beats) >= 3 and at[:3] == [0, 0, 0]


def test_what_the_tests_record_is_read_and_written_while_the_test_of_another_network_runs(
        agent, monkeypatch, tmp_path, looks, other_test):
    node, _, _, _, _ = giving_node(agent, monkeypatch, tmp_path, looks)
    monkeypatch.setattr(agent, "integration_test_passed", {IMAGE: TREE})
    monkeypatch.setattr(agent, "integration_test_retry", {IMAGE: (3, 10.0 ** 12)})
    dropped = []
    node._EtnyPoXNode__record_store = SimpleNamespace(drop=dropped.append, remeasure_due=lambda now: set(),
                                                      expired=lambda now: set())
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: ("another tree", KEPT)
    ended = []

    def marked():
        ended.append(node._EtnyPoXNode__mark_stale_integration_tests([IMAGE]))
    thread = threading.Thread(target=marked, daemon=True)
    thread.start()
    thread.join(PATIENCE)
    assert ended and dropped == [IMAGE] and agent.integration_test_passed == {}


# ------------------------------------------------------- an order's run

def test_a_tick_of_an_orders_run_that_waits_for_the_store_asks_the_runs_heartbeat(agent, monkeypatch, tmp_path,
                                                                                silence):
    """__run_enclaves on a run whose tick reads an object of a store that
    answers nothing."""
    node, _ = node_on(agent, monkeypatch, tmp_path, layout(tmp_path), None)
    store = store_over(SimpleNamespace(
        stat_object=lambda *args: silence("stat_object", swift_stream_service.S3Error(
            None, "NoSuchKey", "", "", "", ""))))
    runs = []

    class Run:
        def __init__(self, order_id, *args, **kwargs):
            self.ticks = 0
            runs.append(self)

        def tick(self):
            self.ticks += 1
            store.is_object_in_bucket("order-7", "transaction.call")
            return SimpleNamespace(kind=order_run.POSTED) if self.ticks == 2 else None

        def beat(self):
            silence.beat()
    monkeypatch.setattr(agent.order_run, "Run", Run)
    monkeypatch.setattr(agent.time, "sleep", lambda seconds: None)
    node.order_folder = str(tmp_path)
    node.swift_stream_service = store
    for name in ("sender", "pricing", "etny", "pox_client", "cas_selection"):
        setattr(node, f"_EtnyPoXNode__{name}", None)
    for name in ("params_in_force", "file_max_bytes", "pins", "order_rows", "run_ended", "open_file_window",
                 "enclave_environment_down"):
        setattr(node, f"_EtnyPoXNode__{name}", lambda *args: None)
    node._EtnyPoXNode__run_enclaves(7, "order-7", 0, 0, 3, None, 0, None, lambda text: None)
    assert silence.calls == [("stat_object", True)] * 2 and runs[0].ticks == 2
    # Asked on the thread of the run, as the heartbeat of its ticks is.
    assert set(silence.beats) == {threading.current_thread()}


# --------------------------------------------------------- the waits themselves

def test_a_call_waited_for_gives_what_it_gives_and_an_ask_that_raises_is_raised_by_the_next(monkeypatch):
    monkeypatch.setattr(utils, "ASK_SECONDS", 0.005)
    here, threads, asks = threading.current_thread(), [], []
    assert utils.waited(lambda: threads.append(threading.current_thread()) or 5) == 5 and threads == [here]

    def meanwhile():
        asks.append(threading.current_thread())
        # What is asked asks nothing itself.
        assert not utils.waits_ask()
        if len(asks) == 2:
            raise utils.WaitGaveWay("an order of the node appeared")

    def call():
        threads.append(threading.current_thread())
        until = time.monotonic() + PATIENCE
        while len(asks) < 2 and time.monotonic() < until:
            SLEEP(0.002)
        SLEEP(0.05)
        return 6
    with pytest.raises(utils.WaitGaveWay):
        with utils.asking(meanwhile):
            # The call's answer is the caller's although an ask ended.
            assert utils.waited(call) == 6
            assert threads[1] is not here and asks == [here] * 2
            utils.ask_meanwhile()
    assert not utils.waits_ask()
    with utils.asking(lambda: None):
        with pytest.raises(ZeroDivisionError):
            utils.waited(lambda: 1 / 0)


def test_a_lock_is_waited_for_within_its_bound_and_asks_meanwhile(monkeypatch):
    monkeypatch.setattr(utils, "ASK_SECONDS", 0.005)
    lock, asks = threading.Lock(), []
    lock.acquire()

    def meanwhile():
        asks.append(1)
        if len(asks) == 3:
            lock.release()
    assert utils.taken_within(lock, 0.01) is False
    with utils.asking(lambda: asks.append(0)):
        assert utils.taken_within(lock, 0.05) is False and asks
    asks.clear()
    with utils.asking(meanwhile):
        assert utils.taken_within(lock, float("inf")) is True and len(asks) == 3
    lock.release()


def test_the_stores_calls_hold_the_deadline_of_the_thread_that_waits_for_them(monkeypatch):
    monkeypatch.setattr(utils, "ASK_SECONDS", 0.005)
    seen, here = [], threading.current_thread()
    store = store_over(SimpleNamespace(
        stat_object=lambda *args: seen.append((store.deadline, threading.current_thread() is here))
        or SimpleNamespace(size=0, etag="etag")))
    later = time.monotonic() + 1000
    store.is_object_in_bucket("bucket", "object")
    with utils.asking(lambda: None), store.within(later):
        with store.within(later + 5):
            store.is_object_in_bucket("bucket", "object")
        with store.within(later - 5):
            store.is_object_in_bucket("bucket", "object")
        store.is_object_in_bucket("bucket", "object")
        with store.within(None):
            store.is_object_in_bucket("bucket", "object")
    store.is_object_in_bucket("bucket", "object")
    assert seen == [(None, True), (later, False), (later - 5, False), (later, False), (later, False), (None, True)]


def test_each_reading_of_an_enclaves_start_asks(monkeypatch):
    """Three waits of 30 s between four readings, one ask in each."""
    asks, slept = [], []
    with utils.asking(lambda: asks.append(len(slept))):
        up, _ = utils.await_enclave_runtime(
            "etny-trustedzone", 90, states=lambda names: {names[0]: {"Status": "running"}},
            log_tail=lambda name, lines: "", sleep=slept.append, now=lambda: float(len(slept) * 30))
    assert up is False and asks == [0, 1, 2] and len(slept) == 3


def test_the_state_of_the_registry_image_is_read_by_what_its_own_docker_commands_ask(agent, monkeypatch, tmp_path):
    """The tick beside a command of held_registry_image reads `held` under
    the lock the command runs in."""
    monkeypatch.setattr(agent, "registry_image", {"id": "sha256:" + "a" * 64, "held": True, "pull_after": 0.0,
                                                  "said": ""})
    read = []

    def inspect(args, timeout):
        utils.ask_meanwhile()
        return 0, ""
    monkeypatch.setattr(agent, "run_subprocess_bounded", inspect)

    def meanwhile():
        taken = agent.registry_image_lock.acquire(timeout=5)
        read.append(taken and agent.registry_image["held"])
        if taken:
            agent.registry_image_lock.release()
    with utils.asking(meanwhile):
        assert agent.held_registry_image() == "sha256:" + "a" * 64
    assert read == [True]
