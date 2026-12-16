"""utils.enclave_compose_env: the environment of a docker-compose run on an
enclave compose is the variables of utils.ENCLAVE_COMPOSE_ENVIRONMENT the
process's environment sets, with which docker-compose finds the daemon and
its own files, and COMPOSE_API_VERSION where the process sets it to `auto`
or to a version number (utils.compose_api_version: Compose v1 1.25.5 starts
an environment on an engine whose least API is above 1.25 only with it);
no other variable of the process is passed (a
queue count it carries among them: the compose the agent writes holds
SCONE_QUEUES as a number), and os.environ itself is left as it is. The
agent's start (etny-node.py read_compose_up) says in one line whether
docker-compose is given the COMPOSE_API_VERSION the process sets. The same
on Windows and on POSIX."""
import importlib.util
import logging
import os
from pathlib import Path

import pytest

from utils import ENCLAVE_COMPOSE_ENVIRONMENT, enclave_compose_env

NODE = Path(__file__).resolve().parents[1]


def changed_names(env, environment):
    """The names whose value differs between the mappings `env` and
    `environment`, a name one of them lacks included. Names alone: a failed
    assertion on them prints no variable's value."""
    return sorted(name for name in set(env) | set(environment) if env.get(name) != environment.get(name))


def test_the_environment_is_the_listed_variables_alone(monkeypatch):
    monkeypatch.delenv("COMPOSE_API_VERSION", raising=False)
    for name in ENCLAVE_COMPOSE_ENVIRONMENT:
        monkeypatch.setenv(name, f"the value of {name}")
    monkeypatch.setenv("ETNY_TEST_NOT_LISTED", "not listed")
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "not listed")
    monkeypatch.setenv("ETNY_SCONE_QUEUES", "64")
    before = dict(os.environ)
    env = enclave_compose_env()
    assert sorted(env) == sorted(ENCLAVE_COMPOSE_ENVIRONMENT)
    assert changed_names(env, {name: before[name] for name in ENCLAVE_COMPOSE_ENVIRONMENT}) == []
    assert changed_names(os.environ, before) == []


def test_a_listed_variable_the_process_does_not_set_is_not_passed(monkeypatch):
    for name in ENCLAVE_COMPOSE_ENVIRONMENT + ("COMPOSE_API_VERSION",):
        monkeypatch.delenv(name, raising=False)
    assert enclave_compose_env() == {}


@pytest.mark.parametrize("value, passed", [
    ("auto", True), ("1.40", True), ("1.25", True), ("999.999", True), ("1.4", True),
    ("latest", False), ("", False), ("1", False), ("1.40.0", False), ("auto ", False), ("1.40;x", False),
    ("1000.1", False), ("AUTO", False), ("１.４０", False)],
    ids=["auto", "1.40", "1.25", "999.999", "1.4", "latest", "empty", "1", "1.40.0", "auto and a blank",
         "1.40 and more", "four digits", "upper case", "digits outside ASCII"])
def test_compose_api_version_is_passed_in_its_forms_alone(monkeypatch, value, passed):
    for name in ENCLAVE_COMPOSE_ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("COMPOSE_API_VERSION", value)
    assert enclave_compose_env() == ({"COMPOSE_API_VERSION": value} if passed else {})


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("value, line", [
    (None, None), ("auto", (logging.INFO, "docker-compose is given COMPOSE_API_VERSION=auto")),
    ("latest", (logging.WARNING, "COMPOSE_API_VERSION is set to a value that is neither auto nor a version number; "
                                 "docker-compose is not given it"))], ids=["unset", "auto", "another form"])
def test_the_start_says_in_one_line_whether_docker_compose_is_given_compose_api_version(agent, monkeypatch, caplog,
                                                                                          value, line):
    if value is None:
        monkeypatch.delenv("COMPOSE_API_VERSION", raising=False)
    else:
        monkeypatch.setenv("COMPOSE_API_VERSION", value)
    monkeypatch.setattr(agent, "run_subprocess_status", lambda args, timeout, logger, env=None: (
        0, "1.25.5\n" if args[1] == "version" else ""))
    monkeypatch.setattr(agent, "_compose_up", agent._compose_up)
    with caplog.at_level(logging.INFO):
        agent.read_compose_up(logging.getLogger("compose-env"))
    lines = [(r.levelno, r.getMessage()) for r in caplog.records if "COMPOSE_API_VERSION" in r.getMessage()]
    assert lines == ([] if line is None else [line])
