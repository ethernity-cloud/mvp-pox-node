"""How the agent runs an order's and an integration test's enclave compose
(etny-node.py __start_enclave_environment, __enclave_environment_down,
__run_integration_test), driven on an EtnyPoXNode built without __init__
whose commands are recorded and not run: no docker, no chain. An order's
docker-compose.yml (compose_form.compose_file_text) gives SCONE_QUEUES as
a number: 16 for a node of 8 CPUs. Every docker-compose run on it is an `up` with
`--pull never --no-build` that gets the variables of
utils.ENCLAVE_COMPOSE_ENVIRONMENT the process sets and no other, none of the
three the object store's compose takes among them; the docker commands run in
the process's own environment, which the agent leaves as it is; every command
has a time
limit above 0 and at most its bound. What these tests show is the same on
Windows and on POSIX."""
import contextlib
import importlib.util
import logging
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import compose_form
import store_access
from store_standin import ORDER_STORE, TEST_STORE, AdminStore, without_users
from utils import ENCLAVE_COMPOSE_ENVIRONMENT

# The variables the object store's compose takes.
STORE_VARIABLES = (store_access.ROOT_USER_VARIABLE, store_access.ROOT_PASSWORD_VARIABLE, store_access.FORM_VARIABLE)
NODE = Path(__file__).resolve().parents[1]
IMAGE = "etny-pynithy"
# CIDs in canonical text, the only strings the agent fetches
# (utils.canonical_cid).
TREE = "QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN"
TREE_COMPOSE = "QmT7h7TvJb9Ww4BnYSanmPWP2YrfHR9WDWMcEbNTfWedHE"
# The project every docker-compose run on an enclave compose names.
PROJECT = "etny-enclave"
UP = ["up", "-d", "--pull", "never", "--no-build"]
# The docker-compose runs on an enclave compose whose images docker does not
# hold, in order: the services but the securelock, then the securelock.
ENCLAVE_COMPOSE_RUNS = [UP + ["las", "etny-trustedzone"], UP + ["etny-securelock"]]

# A dApp's compose as the SDKs publish it since sdk-py 0.10.3 and sdk-js
# 1.8.3: both enclaves take SCONE_QUEUES from ETNY_SCONE_QUEUES.
COMPOSE = """services:
  las:
    container_name: las
    image: localhost:5000/etny-las
    entrypoint: "/las_entrypoint.sh"
    command: "/usr/local/bin/las -a 0.0.0.0"
    restart: on-failure
  etny-securelock:
    container_name: etny-securelock
    image: localhost:5000/etny-securelock
    environment:
      - SCONE_QUEUES=${ETNY_SCONE_QUEUES:-4}
    restart: on-failure
    depends_on:
      - las
  etny-trustedzone:
    container_name: etny-trustedzone
    image: localhost:5000/etny-trustedzone
    environment:
      - SCONE_QUEUES=${ETNY_SCONE_QUEUES:-4}
    restart: on-failure
    depends_on:
      - las
networks:
  ethernity:
    external: true
"""


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Environment(dict):
    """A copy of an environment whose repr is its variables' names. pytest
    prints the operands of a failed assertion and the arguments of the
    function it fails in; of this mapping it prints no variable's value."""

    def __repr__(self):
        return f"Environment({sorted(self)})"


def recorded_node(agent, monkeypatch, tmp_path):
    """(node, calls): an EtnyPoXNode of a node with 8 CPUs, working in
    `tmp_path`, whose commands are
    appended to `calls` as (args, timeout, env) and not run, env the
    Environment the command is given or None; docker holds none of the
    images, so they are pulled, from a registry that answers at once
    (registry_answers); its starts make no users of the object store."""
    calls = []

    def run_subprocess_status(args, timeout, logger, env=None):
        calls.append((list(args), timeout, None if env is None else Environment(env)))
        return 0, ""

    # The docker image inspects, of a name or an ID: docker holds none; the
    # listings of containers and networks answer that none stands.
    def run_subprocess_bounded(args, timeout):
        calls.append((list(args), timeout, None))
        return (0, "") if args[:3] in (["docker", "ps", "-aq"], ["docker", "network", "ls"]) else (1, "")

    def object_store_up(logger, timeout):
        calls.append((["object store up"], timeout, None))

    monkeypatch.setattr(agent, "run_subprocess_status", run_subprocess_status)
    monkeypatch.setattr(agent, "run_subprocess_bounded", run_subprocess_bounded)
    monkeypatch.setattr(agent, "object_store_up", object_store_up)
    AdminStore(monkeypatch)
    monkeypatch.setattr(agent, "registry_answers", lambda host, port, seconds: True)
    # Docker holds the registry image (held_registry_image).
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds=None: "sha256:" + "a" * 64)
    monkeypatch.setattr(agent, "await_enclave_runtime", lambda name, timeout: (True, 0.0))
    monkeypatch.setattr(agent.config, "enclave_start_stagger_seconds", 90.0)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ETNY_TEST_KEPT", "kept")
    for name in STORE_VARIABLES:
        monkeypatch.setenv(name, "set in the process")
    monkeypatch.setattr(agent.placement, "_images", {})
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node.cache_config = SimpleNamespace(base_path=tmp_path,
                                        tested_las_filepath=lambda name: tmp_path / f"las-tested-{name}.yml",
                                        tested_las_id_filepath=lambda name: tmp_path / f"las-tested-{name}.id")
    node.storage = SimpleNamespace(download_many=lambda hashes, kind, attempts, delay, **bounds: True)
    node._EtnyPoXNode__number_of_cpus = 8
    node._EtnyPoXNode__enclave_up = False
    return without_users(node), calls


def changed_names(env, environment):
    """The names whose value differs between the mappings `env` and
    `environment`, a name one of them lacks included. Names alone: a failed
    assertion on them prints no variable's value."""
    return sorted(name for name in set(env) | set(environment) if env.get(name) != environment.get(name))


def assert_the_enclave_runs_alone_carry(agent, calls, compose_file, queues, environment):
    """The docker-compose runs on `compose_file` among `calls` are
    ENCLAVE_COMPOSE_RUNS, each in the variables of
    ENCLAVE_COMPOSE_ENVIRONMENT `environment` sets, ETNY_TEST_KEPT not among
    them; the compose gives each enclave SCONE_QUEUES at `queues`; every
    other command of `calls` is given no environment; every command has a
    time limit above 0 and at most the start deadline; os.environ is
    `environment` still."""
    runs = [(args, env) for args, _, env in calls if args[:1] == ["docker-compose"] and compose_file in args]
    assert [args[:5] for args, _ in runs] == [["docker-compose", "-p", PROJECT, "-f", compose_file]] * len(runs)
    assert [args[5:] for args, _ in runs] == ENCLAVE_COMPOSE_RUNS
    listed = {name: environment[name] for name in ENCLAVE_COMPOSE_ENVIRONMENT if name in environment}
    for args, env in runs:
        assert env is not None, args
        assert "ETNY_TEST_KEPT" not in env and "ETNY_SCONE_QUEUES" not in env, args
        assert not set(STORE_VARIABLES) & set(env), args
        assert changed_names(env, listed) == [], args
    text = Path(compose_file).read_text()
    assert text.count(f'      - "SCONE_QUEUES={queues}"\n') == 2 and "$" not in text
    others = [env for args, _, env in calls if not (args[:1] == ["docker-compose"] and compose_file in args)]
    assert others and all(env is None for env in others)
    assert all(0 < timeout <= agent.ORDER_START_SECONDS for _, timeout, _ in calls)
    assert changed_names(os.environ, environment) == []


def test_an_orders_compose_runs_carry_the_nodes_count(agent, monkeypatch, tmp_path):
    queues = "16"
    node, calls = recorded_node(agent, monkeypatch, tmp_path)
    compose, _ = compose_form.compose_values(COMPOSE.encode())
    node._EtnyPoXNode__write_order_compose(74, compose, ORDER_STORE)
    environment = Environment(os.environ)
    node._EtnyPoXNode__start_enclave_environment(TREE, compose, time.monotonic() + agent.ORDER_START_SECONDS)
    node._EtnyPoXNode__enclave_environment_down()
    assert_the_enclave_runs_alone_carry(agent, calls, str(tmp_path / "orders" / "74" / "docker-compose.yml"), queues,
                                        environment)


def test_an_integration_tests_compose_runs_carry_the_nodes_count(agent, monkeypatch, tmp_path):
    queues = "16"
    node, calls = recorded_node(agent, monkeypatch, tmp_path)

    # The test's prerequisites write its compose as the agent does; its
    # enclave has written the objects the agent reads.
    def prerequisites(bucket_name, order_id, compose, deadline):
        node._EtnyPoXNode__write_order_compose(order_id, compose, TEST_STORE)

    def download_many(hashes, kind, attempts, delay, **bounds):
        if hashes == [TREE_COMPOSE]:
            (tmp_path / TREE_COMPOSE).write_text(COMPOSE)
        return True

    node.build_prerequisites_integration_test = prerequisites
    node.wait_for_enclave_v2 = lambda bucket_name, object_name, timeout: True
    node.storage = SimpleNamespace(download_many=download_many)
    node.swift_stream_service = SimpleNamespace(read_object=lambda bucket_name, object_name, max_bytes, path=None: (
                                                    True, b"written"),
                                                delete_bucket=lambda bucket_name: None,
                                                within=lambda deadline: contextlib.nullcontext())
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (TREE, TREE_COMPOSE)
    environment = Environment(os.environ)
    assert node._EtnyPoXNode__run_integration_test(IMAGE) == (TREE, "written", "written")
    assert [call for call in calls if call[0] == ["object store up"]] == [
        (["object store up"], pytest.approx(agent.OBJECT_STORE_UP_SECONDS, abs=5), None)]
    assert_the_enclave_runs_alone_carry(agent, calls,
                                        str(tmp_path / "orders" / "integration_test" / "docker-compose.yml"),
                                        queues, environment)
