"""No thread of a network waits for the task slot or for another network's
order (etny-node.py stop_of, initiate_restart, TaskManager,
try_acquire_task_slot, __run_start_integration_tests, resume_processing):

- the daily restart stops and starts each network's thread by itself: a
  network whose order runs past the restart goes on with it and is started
  again after it, while the other network is started again at once and
  ticks throughout;
- the slot is tried, never waited for: two networks never both hold it, and
  a release by a network that does not hold it leaves it;
- a handle's start tests load the passed tests once and run each test,
  which takes the slot itself; where one gives way (the slot held, an
  order of the node) the tests after it do not run, and the idle loop runs
  them once the slot is free.

The networks' threads run on TaskManager's pool with process_network
replaced: network A runs an order that reads no stop, as an order's run
does, then idles; network B ticks every 50 ms until its stop. The agent's
sleeps last at most 50 ms."""
import importlib.util
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

NODE = Path(__file__).resolve().parents[1]
TICK = 0.05


def loaded():
    """etny-node.py as a module of its own: its task slot, its stops and its
    unsafe-only state are this module's alone."""
    spec = importlib.util.spec_from_file_location("etny_node_restart", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def imported():
    """The modules etny-node.py imports, imported before the tests' own
    fixtures run (conftest's guards of programs and connections)."""
    loaded()


@pytest.fixture
def agent(imported, monkeypatch):
    module = loaded()
    monkeypatch.setattr(module, "time", SimpleNamespace(sleep=lambda seconds: time.sleep(min(seconds, TICK)),
                                                        time=time.time, monotonic=time.monotonic))
    monkeypatch.setattr(module, "start_esr_replication_for_network", lambda network: None)
    return module


def wait_until(condition, seconds=10):
    ends = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < ends, "the condition did not come within the wait"
        time.sleep(TICK)


def test_the_daily_restart_starts_each_network_again_by_itself(agent, monkeypatch):
    order_running, order_done = threading.Event(), threading.Event()
    calls, ticks = [], []

    def process_network(network):
        calls.append((network.name, time.monotonic()))
        stop = agent.stop_of(network.name)
        if network.name == "A" and len([c for c in calls if c[0] == "A"]) == 1:
            # A's order: it holds the slot and reads no stop.
            assert agent.try_acquire_task_slot("A")
            order_running.set()
            order_done.wait(30)
            agent.release_task_slot("A")
            return
        while not stop.is_set():
            if network.name == "B":
                ticks.append(time.monotonic())
            time.sleep(TICK)

    monkeypatch.setattr(agent, "process_network", process_network)
    networks = [SimpleNamespace(name="A"), SimpleNamespace(name="B")]
    manager = agent.TaskManager()
    manager.start_threads(networks)
    try:
        order_running.wait(5)
        restart = threading.Thread(target=agent.initiate_restart, args=(networks, manager), daemon=True)
        begun = time.monotonic()
        restart.start()
        # B is started again at once, while A's order runs on.
        wait_until(lambda: len([c for c in calls if c[0] == "B"]) == 2)
        b_again = [t for name, t in calls if name == "B"][1]
        wait_until(lambda: any(t > b_again + 0.5 for t in ticks))
        assert restart.is_alive() and not manager.futures[0].done()
        assert agent.get_task_running_on() == "A"
        assert [name for name, _ in calls] == ["A", "B", "B"]
        # B ticked through the restart: no gap of a second in its ticks.
        during = [t for t in ticks if t > begun]
        assert during and max(b - a for a, b in zip([begun] + during, during)) < 1.0
        # A's order ends: A is started again and the restart returns.
        order_done.set()
        restart.join(10)
        assert not restart.is_alive()
        assert [name for name, _ in calls] == ["A", "B", "B", "A"]
        assert agent.get_task_running_on() is None
        assert not agent.stop_of("A").is_set() and not agent.stop_of("B").is_set()
    finally:
        order_done.set()
        for network in networks:
            agent.stop_of(network.name).set()
        manager.executor.shutdown(wait=True)


def test_a_restart_with_no_order_running_starts_every_network_again(agent, monkeypatch):
    calls = []

    def process_network(network):
        calls.append(network.name)
        agent.stop_of(network.name).wait(30)

    monkeypatch.setattr(agent, "process_network", process_network)
    networks = [SimpleNamespace(name="A"), SimpleNamespace(name="B")]
    manager = agent.TaskManager()
    manager.start_threads(networks)
    try:
        wait_until(lambda: sorted(calls) == ["A", "B"])
        agent.initiate_restart(networks, manager)
        wait_until(lambda: sorted(calls) == ["A", "A", "B", "B"])
    finally:
        for network in networks:
            agent.stop_of(network.name).set()
        manager.executor.shutdown(wait=True)


def test_the_restart_makes_the_unsafe_only_decision_again_and_keeps_the_running_networks_images(agent, monkeypatch):
    order_done = threading.Event()

    def process_network(network):
        if network.name == "A":
            order_done.wait(30)
            return
        agent.stop_of(network.name).wait(30)

    monkeypatch.setattr(agent, "process_network", process_network)
    networks = [SimpleNamespace(name="A"), SimpleNamespace(name="B")]
    manager = agent.TaskManager()
    manager.start_threads(networks)
    try:
        agent.platform_test_images.update({"A": ["a-tz"], "B": ["b-tz"]})
        agent.unsafe_only_decided.set()
        restart = threading.Thread(target=agent.initiate_restart, args=(networks, manager), daemon=True)
        restart.start()
        # B is started again and leaves the rule until its handle counts
        # itself; A, still in its order, stays in it.
        wait_until(lambda: "B" not in agent.platform_test_images)
        assert agent.platform_test_images == {"A": ["a-tz"]} and not agent.unsafe_only_decided.is_set()
        order_done.set()
        restart.join(10)
        assert agent.platform_test_images == {}
    finally:
        order_done.set()
        for network in networks:
            agent.stop_of(network.name).set()
        manager.executor.shutdown(wait=True)


def test_the_slot_is_tried_and_two_networks_never_both_hold_it(agent):
    taken = []

    def take(name):
        taken.append((name, agent.try_acquire_task_slot(name)))

    threads = [threading.Thread(target=take, args=(f"n{i}",)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    holders = [name for name, held in taken if held]
    assert len(taken) == 8 and len(holders) == 1 and agent.get_task_running_on() == holders[0]
    assert not agent.release_task_slot("another") and agent.get_task_running_on() == holders[0]
    assert agent.release_task_slot(holders[0]) and agent.get_task_running_on() is None


def bare(agent, events):
    """An EtnyPoXNode of network "B" built without __init__, its start
    tests recorded in `events`: the load of the passed tests and each
    test's run with its own_slot; a run gives way (None) while another
    network holds the slot, as __run_integration_test_if_due does, and
    otherwise runs (True)."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("network-restart")
    node._EtnyPoXNode__network = "B"
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__trustedzones = {"b-tz": "sgx"}
    node._EtnyPoXNode__integration_images = ["b-tz"]
    node._EtnyPoXNode__unsafe_only_stop_logged = False
    node._EtnyPoXNode__record_step = None
    node._EtnyPoXNode__load_passed_integration_tests = lambda: events.append(("load", agent.get_task_running_on()))
    node._EtnyPoXNode__run_integration_test_if_due = (
        lambda image, own_slot=False: events.append(("run", image, own_slot))
        or (None if agent.get_task_running_on() not in (None, "B") else True))
    node._EtnyPoXNode__log_runnable_trustedzones = lambda: None
    return node


def test_the_start_tests_load_once_and_give_way_where_the_slot_is_held(agent):
    events = []
    node = bare(agent, events)
    assert agent.try_acquire_task_slot("A")
    assert node._EtnyPoXNode__run_start_integration_tests() is False
    assert events == [("load", "A"), ("run", "b-tz", True)]
    assert not agent.tests_settled("B").is_set() and agent.get_task_running_on() == "A"
    assert agent.release_task_slot("A")
    assert node._EtnyPoXNode__run_start_integration_tests() is True
    assert events == [("load", "A"), ("run", "b-tz", True), ("run", "b-tz", True)]
    assert agent.tests_settled("B").is_set() and agent.get_task_running_on() is None


class OnePass(threading.Event):
    """A network's stop that ends the idle loop after one pass: its wait
    sets it."""

    def wait(self, timeout=None):
        self.set()
        return True


def test_the_idle_loop_runs_the_start_tests_once_the_slot_is_free(agent, monkeypatch):
    events = []
    node = bare(agent, events)
    node._EtnyPoXNode__matching = None
    node._EtnyPoXNode__network_config = SimpleNamespace(block_time=5)
    node._EtnyPoXNode__maybe_clear_ipfs_cache = lambda: None
    node._EtnyPoXNode__maybe_sync_ipfs_peers = lambda: None
    node._EtnyPoXNode__maybe_retry_integration_tests = lambda: events.append(("retry",))
    node.storage = SimpleNamespace(connect=lambda attempts: True, connected=False)
    node._EtnyPoXNode__start_tests_pending = True
    # A pass while another network holds the slot runs nothing of the slot's.
    assert agent.try_acquire_task_slot("A")
    monkeypatch.setattr(agent, "stop_of", lambda name: OnePass())
    node.resume_processing()
    assert events == [] and node._EtnyPoXNode__start_tests_pending
    # Once it is free the next pass runs the start tests, then the retries.
    assert agent.release_task_slot("A")
    node.resume_processing()
    assert events == [("load", None), ("run", "b-tz", True)]
    assert not node._EtnyPoXNode__start_tests_pending
    node.resume_processing()
    assert events[-1] == ("retry",)
