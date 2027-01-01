"""What the agent removes of an enclave environment, and when
(etny-node.py remove_enclave_environment, enclave_environment_left,
terminate_stale_enclave_containers, __run_order, __enclave_environment_down,
__pull_enclave_images, __run_integration_test_if_due).

A removal names containers by the agent's fixed names and the project's
label alone, and reads back what stands: the containers of those names and
of that label, and the networks of that label, each listing answered. Within
an order that removal is made, and read back, before the order's bucket is
cleaned and made; where anything stands, or a listing does not answer, the
order closes as one whose environment did not start. The end of an
environment keeps it marked up until a removal's read-back answers that
nothing stands, and removes every user of the object store and every file of
one after it, whatever it answers. The start reads the registry container's removal back
before any container of the compose starts. An integration test that raises
removes its environment. Driven on stand-ins for docker's commands (no
program runs); the same on Windows and on POSIX."""
import errno
import logging
import os
import time
from types import SimpleNamespace

import pytest

import store_access
import utils
from store_standin import AdminStore, admin_answer, no_connection
from test_order_bucket import failed
from test_order_run import ORDER, CHALLENGE_TEXT, agent, order_node, run

LOG = logging.getLogger("environment")
LABEL = "label=com.docker.compose.project=etny-enclave"


class Docker:
    """Docker's listing and removal commands over `containers` ({name: ID})
    and `networks` ({name: ID}), each of the project's label where its name
    is in `labelled`; `unanswered` names the listings that exit 1. Each
    command is appended to `commands` with its time limit."""

    def __init__(self, containers=None, networks=None, labelled=(), unanswered=()):
        self.containers = dict(containers or {})
        self.networks = dict(networks or {})
        self.labelled = set(labelled)
        self.unanswered = set(unanswered)
        self.commands = []

    def status(self, args, timeout, logger, env=None):
        self.commands.append((list(args), timeout))
        if args[:4] == ["docker", "rm", "-f", "-v"]:
            for ref in args[4:]:
                for name, found in list(self.containers.items()):
                    if ref in (name, found):
                        del self.containers[name]
        elif args[:3] == ["docker", "network", "rm"]:
            for name, found in list(self.networks.items()):
                if found in args[3:]:
                    del self.networks[name]
        return 0, ""

    def bounded(self, args, timeout):
        self.commands.append((list(args), timeout))
        filters = [args[i + 1] for i, arg in enumerate(args) if arg == "--filter"]
        if args[:3] == ["docker", "ps", "-aq"]:
            kind = "names" if filters[0].startswith("name=") else "label"
            if kind in self.unanswered:
                return 1, "Cannot connect to the Docker daemon"
            if kind == "label":
                return 0, "".join(f"{found}\n" for name, found in self.containers.items() if name in self.labelled)
            names = [value[len("name=^/?"):-1] for value in filters]
            return 0, "".join(f"{found}\n" for name, found in self.containers.items() if name in names)
        if args[:4] == ["docker", "network", "ls", "-q"]:
            return 0, "".join(f"{found}\n" for name, found in self.networks.items() if name in self.labelled)
        raise AssertionError(f"no such command {args}")


def on(monkeypatch, module, docker):
    monkeypatch.setattr(module, "run_subprocess_status", docker.status)
    monkeypatch.setattr(module, "run_subprocess_bounded", docker.bounded)


def test_a_removal_names_the_fixed_names_and_the_label_and_reads_back_that_nothing_stands(agent, monkeypatch):
    docker = Docker({"las": "a" * 12, "etny-enclave-x-1": "b" * 12, "an-operators-container": "c" * 12},
                    {"etny-enclave_default": "d" * 12}, labelled={"etny-enclave-x-1", "etny-enclave_default"})
    on(monkeypatch, agent, docker)
    assert agent.remove_enclave_environment(logging.getLogger("t"), agent.ENVIRONMENT_CONTAINER_NAMES) is None
    assert docker.containers == {"an-operators-container": "c" * 12} and docker.networks == {}
    commands = [command for command, _ in docker.commands]
    assert commands[0] == ["docker", "rm", "-f", "-v", *agent.ENVIRONMENT_CONTAINER_NAMES]
    assert ["docker", "ps", "-aq", "--filter", "name=^/?etny-securelock$", "--filter", "name=^/?etny-trustedzone$",
            "--filter", "name=^/?las$", "--filter", "name=^/?registry$"] in commands
    assert not [arg for command in commands for arg in command if arg.startswith("ancestor=")]


@pytest.mark.parametrize("docker, standing", [
    (Docker(unanswered={"label"}), "docker did not answer the listing of the enclave containers"),
    (Docker(unanswered={"names"}), "docker did not answer the listing of the enclave containers")],
    ids=["the label's listing", "the names' listing"])
def test_a_listing_that_does_not_answer_is_named(agent, monkeypatch, docker, standing):
    on(monkeypatch, agent, docker)
    assert agent.remove_enclave_environment(logging.getLogger("t"), ("las",)) == standing


def test_a_container_the_removal_leaves_is_named_by_its_id(agent, monkeypatch):
    docker = Docker({"las": "a" * 12})
    on(monkeypatch, agent, docker)
    monkeypatch.setattr(docker, "status", lambda args, timeout, logger, env=None: (1, "Error: removal refused"))
    monkeypatch.setattr(agent, "run_subprocess_status", docker.status)
    assert agent.remove_enclave_environment(logging.getLogger("t"), ("las",)) == (
        f"docker still holds the enclave containers or networks {'a' * 12}")


def test_a_removal_takes_what_is_left_of_its_deadline_and_none_is_begun_past_it(agent, monkeypatch):
    docker = Docker()
    on(monkeypatch, agent, docker)
    agent.remove_enclave_environment(logging.getLogger("t"), ("las",), time.monotonic() + 7)
    assert all(timeout <= 7 for _, timeout in docker.commands)
    docker.commands.clear()
    with pytest.raises(utils.DeadlinePassed):
        agent.remove_enclave_environment(logging.getLogger("t"), ("las",), time.monotonic() - 1)
    assert docker.commands == []


@pytest.mark.parametrize("ended", [True, False], ids=["ended by the deadline", "not answered with time left"])
def test_a_listing_the_deadline_ended_is_no_read_back_and_holds_nothing_back(agent, monkeypatch, ended):
    """The read-back's listing of the names gives no answer: at the deadline
    of the order it was cut at, or with time left before it."""
    monkeypatch.setattr(agent, "_environment_standing", None)
    clock = [1_000.0]
    monkeypatch.setattr(agent, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(utils, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    docker = Docker(unanswered={"names"})
    listing = docker.bounded

    def bounded(args, timeout):
        code, output = listing(args, timeout)
        if code != 0:
            clock[0] += timeout
        return code, output
    monkeypatch.setattr(docker, "bounded", bounded)
    on(monkeypatch, agent, docker)
    deadline = clock[0] + (4 if ended else 60)
    if ended:
        with pytest.raises(utils.DeadlinePassed):
            agent.remove_enclave_environment(logging.getLogger("t"), ("las",), deadline)
        assert agent._environment_standing is None and docker.commands[-1][1] == 4
    else:
        assert agent.remove_enclave_environment(logging.getLogger("t"), ("las",), deadline) == (
            "docker did not answer the listing of the enclave containers")
        assert agent._environment_standing[0] == "docker did not answer the listing of the enclave containers"


def test_an_earlier_environment_that_stands_closes_the_order_before_its_bucket_is_prepared(
        agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    standing =f"docker still holds the enclave containers or networks {'e' * 12}"
    monkeypatch.setattr(agent, "remove_enclave_environment",
                        lambda logger, names=(), deadline=None: events.append(("environment removed", names))
                        or standing)
    run(node)
    assert results == [(ORDER, failed(f"the containers of an earlier environment were not removed ({standing})"))]
    names = [event[0] for event in events]
    assert names.index("environment removed") > names.index("object store up")
    assert not [name for name in names if name in ("delete_bucket", "create_bucket", "upload_file", "start")]


def environment_node(agent, up=True):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("environment")
    node._EtnyPoXNode__enclave_up = up
    return node


def test_the_end_of_an_environment_keeps_it_marked_up_until_a_read_back_answers(agent, monkeypatch, caplog):
    docker = Docker({"etny-enclave-x-1": "b" * 12}, labelled={"etny-enclave-x-1"}, unanswered={"label"})
    on(monkeypatch, agent, docker)
    node = environment_node(agent)
    with caplog.at_level(logging.WARNING):
        node._EtnyPoXNode__enclave_environment_down()
    assert node._EtnyPoXNode__enclave_up is True
    assert "The enclave environment was not removed: docker did not answer the listing" in caplog.text
    docker.unanswered.clear()
    node._EtnyPoXNode__enclave_environment_down()
    assert node._EtnyPoXNode__enclave_up is False and docker.containers == {}


@pytest.mark.parametrize("answered", [True, False], ids=["nothing stands", "a listing not answered"])
def test_every_store_user_and_its_file_go_once_the_removal_of_the_containers_is_read_back(agent, monkeypatch, caplog,
                                                                                          answered):
    docker = Docker({"etny-enclave-x-1": "b" * 12}, labelled={"etny-enclave-x-1"},
                    unanswered=() if answered else {"label"})
    on(monkeypatch, agent, docker)
    admin = AdminStore(monkeypatch)
    store_access.make_users(LOG, store_access.ORDER_RUN, "etny-pynithy-testnet-v3")
    assert len(admin.users) == 2 and all(store_access.file_stands(service) for service in store_access.SERVICES)
    admin.users["another"] = ["a secret", None]
    admin.calls = docker.commands
    node = environment_node(agent)
    caplog.set_level(logging.INFO)
    node._EtnyPoXNode__enclave_environment_down()
    assert admin.users == {} and admin.policies == {}
    assert not any(store_access.file_stands(service) for service in store_access.SERVICES)
    first = docker.commands.index(("user_list", None))
    assert first == len(docker.commands) - 7 and docker.commands[first - 1][0][0] == "docker"
    assert node._EtnyPoXNode__enclave_up is not answered
    assert caplog.messages[-1] == "The object store's users are removed: 3 users, 2 policies"
    # A later end of an environment marked down removes nothing.
    docker.commands.clear()
    if answered:
        node._EtnyPoXNode__enclave_environment_down()
        assert docker.commands == []


@pytest.mark.parametrize("failing, said", [
    ("the store", "NewConnectionError"), ("a removal", "MinioAdminException, status 500"),
    ("a file", "what the directory {}etny-trustedzone holds was not removed (PermissionError, Permission denied)")])
def test_a_removal_of_the_store_users_that_fails_is_said_in_one_line_and_raises_nothing(agent, monkeypatch, caplog,
                                                                                        failing, said):
    docker = Docker()
    on(monkeypatch, agent, docker)
    admin = AdminStore(monkeypatch)
    store_access.make_users(LOG, store_access.ORDER_RUN, "etny-pynithy-testnet-v3")
    names = [value for name, (secret, _) in admin.users.items() for value in (name, secret)]
    if failing == "the store":
        admin.down = no_connection()
    elif failing == "a removal":
        admin.failing = {("user_remove", None): admin_answer(500)}
    else:
        store_access.os.failing = {("unlink", "store.json"): errno.EACCES}
    node = environment_node(agent)
    with caplog.at_level(logging.WARNING):
        node._EtnyPoXNode__enclave_environment_down()
    assert node._EtnyPoXNode__enclave_up is False
    said = said.format(os.path.join(store_access.RUN_DIRECTORY, ""))
    assert caplog.messages == [f"The object store's users were not removed with the enclave environment ({said}); the "
                               f"next start removes them before it makes any"]
    assert not [value for value in names if value in caplog.text]


@pytest.mark.parametrize("code, listed", [(0, "f" * 12 + "\n"), (1, "")], ids=["still listed", "not answered"])
def test_a_registry_whose_removal_is_not_read_back_fails_the_start_before_the_compose(
        agent, monkeypatch, tmp_path, code, listed):
    node = environment_node(agent, up=False)
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    node._EtnyPoXNode__pox_is_20 = False
    node._EtnyPoXNode__fetch_image_tree = lambda *args, **kwargs: True
    node._EtnyPoXNode__image_id_read = lambda image: (0, "sha256:" + "1" * 64)
    node._EtnyPoXNode__drop_enclave_images = lambda dropped, deadline: None
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds=None: "sha256:" + "ab" * 32)
    monkeypatch.setattr(agent, "registry_answers", lambda host, port, seconds: True)
    monkeypatch.setattr(agent, "record_enclave_image_tree", lambda *args: [])
    commands = []
    monkeypatch.setattr(agent, "run_subprocess_status",
                        lambda args, timeout, logger, env=None: commands.append(list(args)) or (0, ""))
    monkeypatch.setattr(agent, "run_subprocess_bounded",
                        lambda args, timeout: commands.append(list(args)) or (code, listed))
    with pytest.raises(agent.EnclaveFailed, match="^the docker registry was not removed"):
        node._EtnyPoXNode__pull_enclave_images(["localhost:5000/etny-trustedzone:latest"],
                                              "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi",
                                              time.monotonic() + 300)
    assert commands[-1] == ["docker", "ps", "-aq", "--filter", "name=^/?registry$"]
    assert ["docker", "rm", "-f", "-v", "registry"] in commands


def test_an_integration_test_that_raises_removes_its_environment(agent, monkeypatch):
    node = environment_node(agent)
    node._EtnyPoXNode__run_integration_test = lambda image, deadline: (_ for _ in ()).throw(RuntimeError("no answer"))
    cleaned = []
    node._EtnyPoXNode__clean_up_integration_test = lambda: cleaned.append(True)
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds=None: "sha256:" + "ab" * 32)
    monkeypatch.setattr(agent, "integration_test_retry", {})
    monkeypatch.setattr(agent, "integration_test_passed", {})
    assert node._EtnyPoXNode__run_integration_test_if_due("etny-pynithy") is True
    assert cleaned == [True]
