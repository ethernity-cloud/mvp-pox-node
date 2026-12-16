"""The roads an order runs on besides the placement: a resumed order
(process_dp_request on a PROCESSING order) takes the task slot as every
other order does, tested and taken under one hold of its lock
(try_acquire_task_slot), and on every road the slot is released and the
order's environment removed where the run raises (the resumed road, the
order approved after its window). The count of kept image trees is at least
1, and a setting that gives none is read as the default with one warning
(config.images_kept_from). The object store's compose and the SGX
provisioning script are named by absolute paths from the agent's own files
(swift_stream_service.SWIFT_STREAM_COMPOSE, etny-node.py
SGX_PROVISION_SCRIPT), whatever the working directory; nothing under
ubuntu/ is opened. Driven on EtnyPoXNodes built without __init__; what
these tests show is the same on Windows and on POSIX."""
import importlib.util
import logging
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
import swift_stream_service
import utils
from models import Order, OrderStatus, RequestStatus

NODE = Path(__file__).resolve().parents[1]
CLIENT = "0x" + "22" * 20
NODE_ADDRESS = "0x" + "11" * 20
ORDER = 41


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node_roads", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Chain:
    """The PoX of order ORDER, PROCESSING, of DO request 3 of one hour."""

    def caller(self, **kwargs):
        return self

    def _getOrder(self, order_id):
        return (CLIENT, NODE_ADDRESS, 3, 7, OrderStatus.PROCESSING)

    def _getDORequest(self, request):
        return (CLIENT, 1, 1, 1, 1, 1, 3, RequestStatus.BOOKED)


def road_node(agent, monkeypatch, tmp_path, run):
    """(node, events): an EtnyPoXNode whose orders' folder is under tmp_path,
    whose process_order is `run` and whose environment's removal is recorded
    in `events`; its sleeps sleep nothing."""
    events = []
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("roads")
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__network_config = SimpleNamespace(block_time=2, rpc_delay=0)
    node._EtnyPoXNode__etny = Chain()
    node._EtnyPoXNode__dprequest = 7
    node._EtnyPoXNode__enclave_environment_down = lambda: events.append(("down", agent.get_task_running_on()))
    node.process_order = run
    node.dpreq_cache = SimpleNamespace(add=lambda request: events.append(("dpreq_cache", request)))
    utils.record_order_placement(node.orders_dir(), ORDER, int(time.time()))
    monkeypatch.setattr(agent, "stop_event", threading.Event())
    return node, events


def test_a_resumed_order_waits_for_the_slot_runs_under_it_and_releases_it_and_its_environment_where_it_raises(
        agent, monkeypatch, tmp_path):
    ran = []

    def run(order_id):
        ran.append((order_id, agent.get_task_running_on()))
        raise RuntimeError("the run raised")

    node, events = road_node(agent, monkeypatch, tmp_path, run)
    node._getOrder = lambda: [ORDER, Order(Chain()._getOrder(ORDER))]
    agent.reset_task_running_on()
    assert agent.try_acquire_task_slot("another network")
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            agent.release_task_slot("another network")

    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=sleep, time=time.time, monotonic=time.monotonic))
    with pytest.raises(RuntimeError, match="the run raised"):
        node.process_dp_request()
    assert len(sleeps) == 3
    assert ran == [(ORDER, "bloxberg_testnet")]
    assert events == [("down", "bloxberg_testnet")]
    assert agent.get_task_running_on() is None


def test_a_resumed_order_that_finds_the_stop_set_takes_no_slot_and_runs_nothing(agent, monkeypatch, tmp_path):
    node, events = road_node(agent, monkeypatch, tmp_path, lambda order_id: pytest.fail("no order runs"))
    node._getOrder = lambda: [ORDER, Order(Chain()._getOrder(ORDER))]
    agent.reset_task_running_on()
    agent.stop_event.set()
    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=lambda seconds: None, time=time.time,
                                                       monotonic=time.monotonic))
    node.process_dp_request()
    assert agent.get_task_running_on() is None and events == []


def test_the_slot_is_taken_only_where_it_is_free(agent):
    agent.reset_task_running_on()
    assert agent.try_acquire_task_slot("one") and not agent.try_acquire_task_slot("two")
    assert agent.get_task_running_on() == "one"
    assert agent.release_task_slot("one") and agent.try_acquire_task_slot("two")
    agent.reset_task_running_on()


def test_an_order_approved_after_its_window_whose_run_raises_releases_the_slot_and_its_environment(
        agent, monkeypatch, tmp_path):
    def run(order_id):
        raise RuntimeError("the run raised")

    node, events = road_node(agent, monkeypatch, tmp_path, run)
    utils.record_pending_approval(node.orders_dir(), ORDER, 7, 3)
    agent.reset_task_running_on()
    assert node._EtnyPoXNode__take_up_approved_order() is True
    assert events == [("down", "bloxberg_testnet")]
    assert agent.get_task_running_on() is None
    assert utils.pending_approvals(node.orders_dir()) == {}


@pytest.mark.parametrize("text, count", [("1", 1), ("5", 5), ("12", 12)])
def test_the_count_of_kept_trees_is_a_whole_number_of_at_least_one(text, count):
    assert config.images_kept_from(text) == count


@pytest.mark.parametrize("text", ["0", "-1", "x", "", "2.5"])
def test_a_count_of_kept_trees_below_one_or_no_number_is_read_as_the_default_with_one_warning(text, caplog):
    """The warning names the setting."""
    with caplog.at_level(logging.WARNING, logger="ETNY NODE"):
        assert config.images_kept_from(text) == config.IMAGE_TREES_KEPT_DEFAULT == 5
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "ENCLAVE_IMAGE_TREES_KEPT" in warnings[0].getMessage()


def test_the_object_stores_compose_is_named_by_its_absolute_path_beside_the_agents_code(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert os.path.isabs(swift_stream_service.SWIFT_STREAM_COMPOSE)
    assert Path(swift_stream_service.SWIFT_STREAM_COMPOSE) == NODE / "docker" / "docker-compose-swift-stream.yml"
    assert Path(swift_stream_service.SWIFT_STREAM_COMPOSE).is_file()
    ran = []
    monkeypatch.setattr(swift_stream_service, "run_subprocess_status",
                        lambda args, timeout, logger: ran.append((list(args), timeout)) or (0, ""))
    swift_stream_service.object_store_up(logging.getLogger("roads"), 30)
    assert ran == [(["docker-compose", "-f", swift_stream_service.SWIFT_STREAM_COMPOSE, "up", "-d", "swift-stream"],
                    30)]


def test_the_sgx_provisioning_script_is_named_by_its_absolute_path_in_the_checkout(agent, monkeypatch, tmp_path):
    """The path alone is compared: nothing under ubuntu/ is opened."""
    monkeypatch.chdir(tmp_path)
    assert os.path.isabs(agent.SGX_PROVISION_SCRIPT)
    assert Path(agent.SGX_PROVISION_SCRIPT) == NODE.parent / "ubuntu" / "etny-node-provision-sgx.sh"
    called = []
    monkeypatch.setattr(agent.subprocess, "call", lambda args: called.append(list(args)))
    agent.SGXDriver()
    assert called == [["bash", agent.SGX_PROVISION_SCRIPT]]
