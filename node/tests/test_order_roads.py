"""The task slot is tested and taken under one hold of its lock
(try_acquire_task_slot). The count of kept image trees is at least 1, and a
setting that gives none is read as the default with one warning
(config.images_kept_from). The object store's compose and the SGX
provisioning script are named by absolute paths from the agent's own files
(swift_stream_service.SWIFT_STREAM_COMPOSE, etny-node.py
SGX_PROVISION_SCRIPT), whatever the working directory; nothing under
ubuntu/ is opened. What these tests show is the same on Windows and on
POSIX."""
import importlib.util
import logging
import os
from pathlib import Path

import pytest

import config
import swift_stream_service

NODE = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node_roads", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_slot_is_taken_only_where_it_is_free(agent):
    assert agent.get_task_running_on() is None
    assert agent.try_acquire_task_slot("one") and not agent.try_acquire_task_slot("two")
    assert agent.get_task_running_on() == "one"
    # A release by a network that does not hold the slot leaves it.
    assert not agent.release_task_slot("two") and agent.get_task_running_on() == "one"
    assert agent.release_task_slot("one") and agent.try_acquire_task_slot("two")
    assert agent.release_task_slot("two") and agent.get_task_running_on() is None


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
                        lambda args, timeout, logger, env: ran.append((list(args), timeout)) or (0, ""))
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
