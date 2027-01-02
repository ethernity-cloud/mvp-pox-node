"""An integration test and a memory probe give way to an order of the node
(etny-node.py __run_integration_test_if_due with own_slot, __run_probe_if_due,
__take_slot_for_run, __give_way, order_appeared; the idle loop's
__maybe_retry_integration_tests and the start's tests run them so). The
test's compose and image tree are fetched before the task slot is tried;
an order of the node that appears on any network of the process
(each bound handle's look, ordersOfNode at the newest header: a live order)
ends it within one poll: in the fetches (test_tick_meanwhile) and after them,
in the start (before its `up`s)
and in the wait (every ENCLAVE_CONTAINER_POLL_SECONDS). Its environment and
the integration bucket go where it had taken the slot, the slot is given
back for the order, the test counts as no failed run and doubles no backoff,
and it runs again once the order is gone. A test an order's backstop runs
under the order's slot gives way to nothing. No slot is taken where a
network's look raises; one that raises once the slot is taken ends nothing.
None is started while the
successor of a hand-over the node accepted on any network of the process
falls due nearer than the bounds of its run (__acceptance_near). Driven on
test_integration_test_fetches's node and test_probe_run's probe node, the
docker commands, the store and the clocks stand-ins."""
import logging
from types import SimpleNamespace

import pytest

from test_enclave_compose_runs import IMAGE, TREE, TREE_COMPOSE, agent  # noqa: F401
from test_integration_test_fetches import integration_node

# The network whose look answers the order, and the order.
OTHER = "litvm_liteforge_pox20"
ORDER = 7


@pytest.fixture
def looks(agent, monkeypatch):
    """The order looks of the process, one network's, whose order appears
    where `appeared` holds one; the test's state, empty; the slot free."""
    state = SimpleNamespace(appeared=None, asked=0)

    def look():
        state.asked += 1
        return state.appeared
    monkeypatch.setattr(agent, "_order_looks", {OTHER: look})
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent, "integration_test_remeasure", set())
    monkeypatch.setattr(agent, "integration_test_retry", {})
    monkeypatch.setattr(agent, "integration_test_judged", {})
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds=None: "sha256:" + "a" * 64)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__admit_capability_record",
                        lambda self, image, capability_etny, capability_time_etny, deadline=None: None)
    assert agent.get_task_running_on() is None
    yield state
    assert agent.get_task_running_on() is None


def giving_node(agent, monkeypatch, tmp_path, looks, appear_in=None):
    """(node, fetches, prepared, removed, started): integration_node on a
    network with no validator set, with a
    record store and a start that is a stand-in recording its slot holder;
    the order appears in the first fetch of `appear_in` (a CID) where
    given."""
    node, fetches, prepared, removed = integration_node(agent, monkeypatch, tmp_path)
    node._EtnyPoXNode__validator_registry_address = lambda: ""
    node._EtnyPoXNode__record_store = SimpleNamespace(put=lambda image, image_hash, at, record: None)
    download = node.storage.download_many
    pending = [appear_in]

    def download_many(hashes, kind, attempts, delay, **rest):
        done = download(hashes, kind, attempts, delay, **rest)
        if pending[0] is not None and hashes == [pending[0]]:
            looks.appeared = ORDER
            pending[0] = None
        return done
    node.storage = SimpleNamespace(download_many=download_many)
    started = []
    node._EtnyPoXNode__start_enclave_environment = (
        lambda enclave_image_hash, compose, deadline: started.append(agent.get_task_running_on()))
    return node, fetches, prepared, removed, started


def test_an_order_that_appears_in_the_fetch_takes_the_slot_and_the_test_runs_after_it(agent, monkeypatch, tmp_path,
                                                                                       looks, caplog):
    caplog.set_level(logging.INFO)
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks, appear_in=TREE)
    tried = []
    acquire = agent.try_acquire_task_slot
    monkeypatch.setattr(agent, "try_acquire_task_slot", lambda name: tried.append(name) or acquire(name))
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is None
    # Fetched without the slot, which is never tried: nothing prepared,
    # started or removed, no failure counted.
    assert [hashes for hashes, _, _, _ in fetches] == [[TREE_COMPOSE], [TREE]]
    assert tried == [] and prepared == [] and started == [] and removed == []
    assert agent.integration_test_retry == {} and agent.integration_test_passed == {}
    assert (f"Integration test of {IMAGE} gives way: order {ORDER} of the node appeared on {OTHER}; it runs again "
            f"once what held it back has ended, counted as no failure") in caplog.messages
    # The order gone, the test runs again, under the slot it takes.
    looks.appeared = None
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is True
    assert tried == ["bloxberg_testnet"] and started == ["bloxberg_testnet"]
    assert agent.integration_test_passed == {IMAGE: TREE} and agent.integration_test_retry == {}


def no_answer():
    raise ConnectionError("no answer")


def test_a_test_takes_no_slot_and_removes_nothing_where_a_networks_orders_are_not_read(agent, monkeypatch, tmp_path,
                                                                                      looks, caplog):
    caplog.set_level(logging.INFO)
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks)
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(agent.time, "monotonic", lambda: clock.now)
    monkeypatch.setitem(agent._order_looks, "a third network", no_answer)
    for at in (1000.0, 1001.0, 1059.9):
        clock.now = at
        assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is None
    # Tried once in the minute, its failure count as it stands.
    assert len(fetches) == 2 and prepared == [] and started == [] and removed == []
    assert agent.integration_test_retry == {} and agent.get_task_running_on() is None
    line = (f"Integration test of {IMAGE} gives way: the orders of the node on a third network were not read; it is "
            f"tried again in 60 s, counted as no failure")
    assert [message for message in caplog.messages if "gives way" in message] == [line]
    clock.now = 1060.0
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is None
    assert caplog.messages.count(line) == 2
    monkeypatch.setitem(agent._order_looks, "a third network", lambda: None)
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is None
    clock.now = 1120.0
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is True
    assert started == ["bloxberg_testnet"]


def test_the_starts_tests_stay_left_and_the_idle_pass_waits_a_minute_while_orders_are_not_read(
        agent, monkeypatch, tmp_path, looks):
    """The start's test gives way to orders not read: it is left to the idle
    loop, whose passes within the minute start neither it nor the probe and
    settle nothing."""
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks)
    monkeypatch.setattr(agent, "integration_tests_settled", {})
    monkeypatch.setattr(agent, "_slot_taken_up", {})
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(agent.time, "monotonic", lambda: clock.now)
    probes = []
    for name, value in (("replication_only", False), ("integration_images", [IMAGE]), ("passes_loaded", True),
                        ("last_registry_check_at", 1000.0), ("stopped_on_unsafe_only_platform", lambda: False),
                        ("probe_due", lambda now, monotonic: True), ("run_probe_if_due", lambda: probes.append(1)),
                        ("log_runnable_trustedzones", lambda: None)):
        setattr(node, f"_EtnyPoXNode__{name}", value)
    monkeypatch.setitem(agent._order_looks, OTHER, no_answer)
    assert node._EtnyPoXNode__run_start_integration_tests() is False
    monkeypatch.setitem(agent._order_looks, OTHER, lambda: None)
    clock.now = 1059.0
    assert node._EtnyPoXNode__run_start_integration_tests() is False
    node._EtnyPoXNode__maybe_retry_integration_tests()
    assert len(fetches) == 2 and started == [] and probes == []
    assert not agent.tests_settled("bloxberg_testnet").is_set()
    clock.now = 1060.0
    assert node._EtnyPoXNode__run_start_integration_tests() is True
    assert started == ["bloxberg_testnet"] and agent.tests_settled("bloxberg_testnet").is_set()


def test_a_probe_that_gives_way_to_orders_not_read_is_tried_again_a_minute_later(agent, monkeypatch, tmp_path, looks,
                                                                               caplog):
    import test_probe_run
    caplog.set_level(logging.INFO)
    node = test_probe_run.probe_node(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe", lambda self, size: test_probe_run.probe(size))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__run_probe",
                        lambda self, probe, claim, fetches: self._EtnyPoXNode__take_slot_for_run())
    monkeypatch.setitem(agent._order_looks, OTHER, no_answer)
    assert node._EtnyPoXNode__own_runs_wait() is False
    node._EtnyPoXNode__run_probe_if_due()
    assert node._EtnyPoXNode__probe_retry == (0, 0.0) and node._EtnyPoXNode__own_runs_wait() is True
    assert (f"The memory probe gives way: the orders of the node on {OTHER} were not read; it is tried again in 60 s, "
            f"its backoff as it stands") in caplog.messages
    now = agent.time.monotonic()
    monkeypatch.setattr(agent.time, "monotonic", lambda: now + agent.ORDERS_UNREAD_WAIT_SECONDS)
    assert node._EtnyPoXNode__own_runs_wait() is False


def test_a_probe_gives_way_to_a_hand_over_that_waits_for_the_offer_and_is_not_started_before_it_ends(
        agent, monkeypatch, tmp_path, looks, caplog):
    import test_probe_run
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(agent.acceptance, "_offer_awaited", {})
    node = test_probe_run.probe_node(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe", lambda self, size: test_probe_run.probe(size))
    steps = []

    def run_probe(self, probe, claim, fetches):
        self._EtnyPoXNode__take_slot_for_run()
        steps.append(agent.get_task_running_on())
        agent.acceptance.await_offer(OTHER, ORDER, 3600)
        self._EtnyPoXNode__give_way()
        steps.append("went on")
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__run_probe", run_probe)
    assert node._EtnyPoXNode__own_runs_wait() is False
    node._EtnyPoXNode__run_probe_if_due()
    assert steps == [node._EtnyPoXNode__network] and node._EtnyPoXNode__probe_retry == (0, 0.0)
    assert (f"The memory probe gives way: the hand-over of order {ORDER} on {OTHER} waits for the node's offer to "
            f"state the order's GFLOPS; it runs again once what held it back has ended, its backoff as it "
            f"stands") in caplog.messages
    assert node._EtnyPoXNode__own_runs_wait() is True
    agent.acceptance.await_offer(OTHER, None)
    assert node._EtnyPoXNode__own_runs_wait() is False


def test_a_look_that_raises_once_the_slot_is_taken_ends_no_test(agent, monkeypatch, tmp_path, looks):
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks)
    start = node._EtnyPoXNode__start_enclave_environment

    def starting(*args):
        monkeypatch.setitem(agent._order_looks, OTHER, no_answer)
        node._EtnyPoXNode__give_way()
        start(*args)
    node._EtnyPoXNode__start_enclave_environment = starting
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is True
    assert started == ["bloxberg_testnet"] and agent.integration_test_passed == {IMAGE: TREE}


def test_a_slot_another_network_holds_is_tried_after_the_fetches_and_the_test_gives_way(agent, monkeypatch, tmp_path,
                                                                                       looks):
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks)
    assert agent.try_acquire_task_slot(OTHER)
    try:
        assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is None
    finally:
        assert agent.release_task_slot(OTHER)
    assert len(fetches) == 2 and prepared == [] and started == [] and removed == []
    assert agent.integration_test_retry == {}


def test_an_order_that_appears_in_the_start_ends_it_before_its_next_up(agent, monkeypatch, tmp_path, looks, caplog):
    caplog.set_level(logging.INFO)
    node, fetches, prepared, removed = integration_node(agent, monkeypatch, tmp_path)
    recorded = agent.run_subprocess_status
    ups = []

    def status(args, timeout, logger, env=None):
        if args[:1] == ["docker-compose"] and "up" in args:
            ups.append(args[args.index("up"):])
            looks.appeared = ORDER
        return recorded(args, timeout, logger, env=env)
    monkeypatch.setattr(agent, "run_subprocess_status", status)
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is None
    # The trustedzone's up ran; the securelock's did not; the environment
    # and the bucket were removed, the slot given back.
    assert ups == [["up", "-d", "--pull", "never", "--no-build", "las", "etny-trustedzone"]]
    assert removed == [agent.INTEGRATION_BUCKET] and node._EtnyPoXNode__enclave_up is False
    assert agent.integration_test_retry == {} and agent.integration_test_passed == {}
    assert any(message.startswith(f"Integration test of {IMAGE} gives way: order {ORDER}") for message in caplog.messages)


class Clock:
    """time.time and time.sleep of the wait: a second a sleep; the order
    appears `after` seconds into the wait."""

    def __init__(self, looks, after):
        self.t, self.looks, self.after, self.begun = 50_000.0, looks, after, None

    def time(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds
        if self.begun is None:
            self.begun = self.t - seconds
        if self.t - self.begun >= self.after:
            self.looks.appeared = ORDER


def test_an_order_that_appears_in_the_wait_ends_it_within_one_poll(agent, monkeypatch, tmp_path, looks):
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks)
    del node.wait_for_enclave_v2
    clock = Clock(looks, after=25)
    monkeypatch.setattr(agent.time, "time", clock.time)
    monkeypatch.setattr(agent.time, "sleep", clock.sleep)
    node.swift_stream_service.is_object_in_bucket = lambda bucket_name, object_name: (False, "not there")
    node._EtnyPoXNode__enclave_failure = lambda: None
    begun = clock.t
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is None
    assert started == ["bloxberg_testnet"]
    assert 25 <= clock.t - begun <= 25 + agent.ENCLAVE_CONTAINER_POLL_SECONDS
    assert removed == [agent.INTEGRATION_BUCKET]
    assert agent.integration_test_retry == {} and agent.integration_test_passed == {}


def test_a_test_an_orders_backstop_runs_gives_way_to_nothing(agent, monkeypatch, tmp_path, looks):
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks)
    looks.appeared = ORDER
    assert agent.try_acquire_task_slot("bloxberg_testnet")
    try:
        assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, 10**12) is True
    finally:
        assert agent.release_task_slot("bloxberg_testnet")
    assert started == ["bloxberg_testnet"] and agent.integration_test_passed == {IMAGE: TREE}
    assert looks.asked == 0


def test_the_idle_pass_ends_at_a_test_that_gives_way_and_settles_nothing(agent, monkeypatch, tmp_path, looks):
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks, appear_in=TREE)
    monkeypatch.setattr(agent, "integration_tests_settled", {})
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__integration_images = [IMAGE, "another"]
    node._EtnyPoXNode__last_registry_check_at = agent.time.monotonic()
    node._EtnyPoXNode__probe_due = lambda now, monotonic: False
    node._EtnyPoXNode__log_runnable_trustedzones = lambda: None
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    node._EtnyPoXNode__maybe_retry_integration_tests()
    # The first test gave way: the second was not fetched.
    assert [hashes for hashes, _, _, _ in fetches] == [[TREE_COMPOSE], [TREE]]
    assert not agent.tests_settled("bloxberg_testnet").is_set() and agent.integration_test_retry == {}


# --------------------------------- an acceptance whose successor falls due

@pytest.fixture
def accepted(agent, monkeypatch):
    """Sets the due moment of an acceptance of another network of the
    process, `seconds` from the clock (None: none stands)."""
    standing_ones = {}
    monkeypatch.setattr(agent.acceptance, "_accepted", standing_ones)

    def due_in(seconds):
        standing_ones.clear()
        if seconds is not None:
            standing_ones[OTHER] = int(agent.time.time()) + seconds
    return due_in


def test_the_bound_is_the_sum_of_what_a_run_may_take(agent):
    assert agent.OWN_RUN_SECONDS == (agent.REGISTRY_PULL_SECONDS + agent.ORDER_FETCH_SECONDS + agent.ORDER_START_SECONDS
                                     + agent.INTEGRATION_TEST_SECONDS) == 6000


def test_no_test_is_started_while_an_acceptance_falls_due_nearer_than_its_bounds(agent, monkeypatch, tmp_path, looks,
                                                                               accepted, caplog):
    caplog.set_level(logging.INFO)
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks)
    for seconds in (agent.OWN_RUN_SECONDS - 60, 0, -3600):
        accepted(seconds)
        for _ in range(2):
            assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is None
    assert fetches == [] and started == [] and agent.integration_test_retry == {}
    lines = [m for m in caplog.messages if "falls due at" in m]
    assert len(lines) == 3 and lines[0].endswith(
        ": no integration test or memory probe is started until the acceptance has ended")
    # A test an order's backstop runs is the order's.
    assert agent.try_acquire_task_slot("bloxberg_testnet")
    try:
        assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, 10**12) is True
    finally:
        assert agent.release_task_slot("bloxberg_testnet")
    agent.integration_test_passed.clear()
    # Its due moment further than the bounds, or the acceptance ended.
    for seconds in (agent.OWN_RUN_SECONDS + 60, None):
        accepted(seconds)
        assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True) is True
        assert agent.integration_test_passed.pop(IMAGE) == TREE


def test_the_starts_tests_and_the_idle_pass_wait_for_the_acceptances_end(agent, monkeypatch, tmp_path, looks,
                                                                        accepted):
    node, fetches, prepared, removed, started = giving_node(agent, monkeypatch, tmp_path, looks)
    monkeypatch.setattr(agent, "integration_tests_settled", {})
    monkeypatch.setattr(agent, "_slot_taken_up", {})
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    logged = []
    for name, value in (("replication_only", False), ("integration_images", [IMAGE]), ("passes_loaded", True),
                        ("last_registry_check_at", agent.time.monotonic()),
                        ("stopped_on_unsafe_only_platform", lambda: False), ("probe_due", lambda now, monotonic: True),
                        ("run_probe_if_due", lambda: logged.append("probe")),
                        ("log_runnable_trustedzones", lambda: logged.append("runnable"))):
        setattr(node, f"_EtnyPoXNode__{name}", value)
    accepted(600)
    assert node._EtnyPoXNode__run_start_integration_tests() is False
    node._EtnyPoXNode__maybe_retry_integration_tests()
    assert fetches == [] and logged == [] and not agent.tests_settled("bloxberg_testnet").is_set()
    accepted(None)
    assert node._EtnyPoXNode__run_start_integration_tests() is True
    assert started == ["bloxberg_testnet"] and agent.tests_settled("bloxberg_testnet").is_set()
    node._EtnyPoXNode__maybe_retry_integration_tests()
    assert logged == ["runnable", "probe"]


def test_the_probe_of_each_size_waits_for_the_acceptances_end_its_backoff_as_it_stands(agent, monkeypatch, tmp_path,
                                                                                    accepted, caplog):
    """The acceptance falls due nearer than a run's bounds once the first
    size has run: the next size is not started."""
    import test_probe_run
    caplog.set_level(logging.INFO)
    node = test_probe_run.probe_node(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe", lambda self, size: test_probe_run.probe(size))
    ran = []
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__run_probe",
                        lambda self, probe, claim, fetches: ran.append(probe.size) or accepted(600))
    accepted(None)
    node._EtnyPoXNode__run_probe_if_due()
    assert ran == [16] and node._EtnyPoXNode__probe_retry == (0, 0.0)
    assert "The memory probe gives way: the successor of a hand-over the node accepted falls due" in caplog.text


def test_the_look_of_a_handle_answers_its_nodes_live_order(agent):
    from pox_client import Header
    node = object.__new__(agent.EtnyPoXNode)
    node._EtnyPoXNode__address = "0x" + "11" * 20
    answers = []

    def view(name, *args, block=None):
        answers.append((name, args, block))
        return SimpleNamespace(liveOrders=live, found=True, lastOrderId=ORDER)
    node._EtnyPoXNode__pox_client = SimpleNamespace(header=lambda: Header(2000, 1_800_000_000), view=view)
    live = 1
    assert node._EtnyPoXNode__live_order() == ORDER
    live = 0
    assert node._EtnyPoXNode__live_order() is None
    assert answers == [("ordersOfNode", ("0x" + "11" * 20,), 2000)] * 2
    # The first look that answers an order is the order, whatever others
    # raise; with none, the network whose look raised is named with no order.
    agent.set_order_look("one", no_answer)
    agent.set_order_look("two", lambda: 9)
    try:
        assert agent.order_appeared(logging.getLogger("test")) == ("two", 9)
        agent.set_order_look("two", lambda: None)
        assert agent.order_appeared(logging.getLogger("test")) == ("one", None)
        agent.set_order_look("one", lambda: None)
        assert agent.order_appeared(logging.getLogger("test")) is None
    finally:
        for name in ("one", "two"):
            agent._order_looks.pop(name)


def test_a_probe_that_gives_way_in_its_wait_keeps_its_backoff_and_runs_again(agent, monkeypatch, tmp_path, caplog):
    import test_probe_run
    caplog.set_level(logging.INFO)
    objects = {"probe.2.etny": b"line\nsig\nplatform\n", "probe.time.2.etny": b"a\nb\n"}
    node, events = test_probe_run.run_node(agent, monkeypatch, tmp_path, objects=objects)
    appeared = []
    monkeypatch.setattr(agent, "_order_looks", {OTHER: lambda: appeared[0] if appeared else None})
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe",
                        lambda self, size: test_probe_run.probe(2) if size == 2 else None)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__admit_bench_record", lambda self, p, objects, advertised: (
        {"size": 2, "encmem": 2, "custorage": 37, "epc": 1024, "t0": 1, "t1": 2}, None))

    def wait(self, bucket, name, timeout):
        events.append(("wait", bucket, name, timeout))
        appeared.append(ORDER)
        self._EtnyPoXNode__give_way()
        return True
    monkeypatch.setattr(agent.EtnyPoXNode, "wait_for_enclave_v2", wait)
    node._EtnyPoXNode__run_probe_if_due()
    assert node._EtnyPoXNode__probe_retry == (0, 0.0) and node._EtnyPoXNode__bench_store.entry is None
    assert [event[0] for event in events][-2:] == ["wait", "removed"]
    assert agent.get_task_running_on() is None
    assert f"The memory probe gives way: order {ORDER} of the node appeared on {OTHER}" in caplog.text
    # The order gone, the probe runs again and stores its record.
    appeared.clear()
    monkeypatch.setattr(agent.EtnyPoXNode, "wait_for_enclave_v2",
                        lambda self, bucket, name, timeout: events.append(("wait",)) or True)
    node._EtnyPoXNode__run_probe_if_due()
    assert node._EtnyPoXNode__bench_store.entry["size"] == 2 and agent.get_task_running_on() is None
