"""The docker-compose a node holds and the options an enclave compose's `up`
runs with (utils.compose_up_of; etny-node.py read_compose_up,
__enclave_up_run). A node provisioned before 2026-10-01 holds
docker-compose 1.25.5 (Compose v1), one provisioned since the Compose v2
plugin (ubuntu/etny-node-provision-docker.sh). Where `up --help` lists --pull with a value and names no
list of values without never, `up` runs with `--pull never --no-build`,
however the help wraps; otherwise with the options its help lists of
--no-build, and only once `docker image inspect` of every image the
services name exits 0; a service whose image docker does not hold starts no
environment. The help texts are the ones the two versions print:
compose_up_help_1.25.5.txt, Compose 1.25.5's `up --help`, and
compose_up_help_5.6.1.txt, Compose v5.6.1's lines that name pull or build;
beside them the line Compose v2 documents, whole and wrapped at 80
columns. The
agent's commands go to stand-ins; the same on Windows and on POSIX."""
import importlib.util
import logging
import time
from pathlib import Path

import pytest

import compose_form
import utils

NODE = Path(__file__).resolve().parents[1]
# `docker-compose up --help` as nodes printed it (the module's text).
V1_HELP = (NODE / "tests" / "compose_up_help_1.25.5.txt").read_text()
V2_HELP = (NODE / "tests" / "compose_up_help_5.6.1.txt").read_text()
# The line of --pull Compose v2 documents, whole and as the docker CLI wraps
# its flags at 80 columns.
DOCUMENTED_V2_HELP = """Options:
      --no-build                     Don't build an image, even if it's policy
      --pull string                  Pull image before running ("always"|"missing"|"never") (default "policy")
      --quiet-pull                   Pull without printing progress information
"""
WRAPPED_V2_HELP = """Options:
      --no-build                     Don't build an image, even if it's
                                     policy
      --pull string                  Pull image before running
                                     ("always"|"missing"|"never")
                                     (default "policy")
      --quiet-pull                   Pull without printing progress
                                     information
"""


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("help_text", [V2_HELP, DOCUMENTED_V2_HELP, WRAPPED_V2_HELP],
                         ids=["v5.6.1's lines", "the documented line", "wrapped at 80 columns"])
def test_compose_v2_takes_pull_never_however_its_help_wraps(help_text):
    assert utils.compose_up_of("5.6.1\n", help_text) == utils.ComposeUp("5.6.1", ("--pull", "never", "--no-build"),
                                                                         True)


def test_compose_v1_1_25_5_takes_no_pull_and_runs_with_no_build_alone():
    assert utils.compose_up_of("1.25.5\n", V1_HELP) == utils.ComposeUp("1.25.5", ("--no-build",), False)
    assert "--quiet-pull" in utils.help_options(V1_HELP) and "--pull" not in utils.help_options(V1_HELP)


@pytest.mark.parametrize("help_text", [DOCUMENTED_V2_HELP, WRAPPED_V2_HELP], ids=["whole", "wrapped"])
def test_a_pull_option_whose_values_do_not_name_never_is_not_taken(help_text):
    help_text = help_text.replace('|"never")', ')')
    assert utils.compose_up_of("2.0.0", help_text) == utils.ComposeUp("2.0.0", ("--no-build",), False)


def test_a_pull_option_with_no_value_is_not_taken():
    help_text = "Options:\n      --pull                         Pull images\n"
    assert utils.compose_up_of("9.0.0", help_text) == utils.ComposeUp("9.0.0", (), False)


def test_an_options_text_is_joined_up_to_the_next_option_and_ends_at_a_line_that_is_not_indented():
    assert utils.help_options(WRAPPED_V2_HELP)["--pull"] == utils.HelpOption(
        "--pull string", '--pull string Pull image before running ("always"|"missing"|"never") (default "policy")')
    assert utils.help_options(V1_HELP)["-t"] == utils.help_options(V1_HELP)["--timeout"] == utils.HelpOption(
        "-t, --timeout TIMEOUT", "-t, --timeout TIMEOUT Use this timeout in seconds for container shutdown when "
                                 "attached or when containers are already running. (default: 10)")
    assert utils.help_options("  --a one\n  two\nUsage: x\n  three\n") == {
        "--a": utils.HelpOption("--a one", "--a one two")}


def test_answers_not_read_give_no_option_and_no_version():
    assert utils.compose_up_of(None, "") == utils.ComposeUp(None, (), False)
    assert utils.compose_up_of("  \n", "") == utils.ComposeUp(None, (), False)


def test_until_the_start_reads_it_up_runs_with_pull_never(agent):
    assert agent._compose_up == utils.ComposeUp(None, agent.ENCLAVE_UP_OPTIONS, True)


@pytest.mark.parametrize("version, help_text, options, level", [
    ("1.25.5", V1_HELP, ("--no-build",), logging.WARNING),
    ("v2.24.5", V2_HELP, ("--pull", "never", "--no-build"), logging.INFO)], ids=["v1", "v2"])
def test_the_start_reads_the_version_and_the_options_once_and_logs_them(agent, monkeypatch, caplog, version,
                                                                          help_text, options, level):
    asked = []

    def answer(args, timeout, logger, env=None):
        asked.append((args, timeout))
        return 0, version + "\n" if args[1] == "version" else help_text

    monkeypatch.setattr(agent, "run_subprocess_status", answer)
    monkeypatch.setattr(agent, "_compose_up", agent._compose_up)
    with caplog.at_level(logging.INFO):
        agent.read_compose_up(logging.getLogger("compose-up"))
    assert asked == [(["docker-compose", "version", "--short"], agent.DOCKER_INSPECT_SECONDS),
                     (["docker-compose", "up", "--help"], agent.DOCKER_INSPECT_SECONDS)]
    assert agent._compose_up.options == options
    assert [(r.levelno, version in r.getMessage()) for r in caplog.records] == [(level, True)]


def up_node(agent, monkeypatch, compose_up, held):
    """(node, ran): an EtnyPoXNode built without __init__ on a node whose
    docker-compose is `compose_up`; `docker image inspect` exits 0 for the
    references in `held`; every command is appended to `ran`."""
    ran = []

    def bounded(args, timeout):
        ran.append(args)
        return (0 if args[-1] in held else 1), ""

    def status(args, timeout, logger, env=None):
        ran.append(args)
        return 0, ""

    monkeypatch.setattr(agent, "_compose_up", compose_up)
    monkeypatch.setattr(agent, "run_subprocess_bounded", bounded)
    monkeypatch.setattr(agent, "run_subprocess_status", status)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("compose-up")
    node.order_docker_compose_file = "orders/7/docker-compose.yml"
    node._EtnyPoXNode__enclave_compose_env = lambda: {}
    return node, ran


SERVICES = [compose_form.LAS, "etny-trustedzone"]
REFERENCES = [compose_form.IMAGE_REFERENCES[s] for s in SERVICES]
COMPOSE = ["docker-compose", "-p", "etny-enclave", "-f", "orders/7/docker-compose.yml"]


def test_where_pull_never_is_taken_up_runs_with_it_and_reads_no_image(agent, monkeypatch):
    node, ran = up_node(agent, monkeypatch, utils.ComposeUp("2.24.5", agent.ENCLAVE_UP_OPTIONS, True), held=())
    node._EtnyPoXNode__enclave_up_run(SERVICES, time.monotonic() + 60, "the enclave containers did not start")
    assert ran == [COMPOSE + ["up", "-d", "--pull", "never", "--no-build", *SERVICES]]


def test_where_it_is_not_taken_up_runs_once_docker_holds_every_image(agent, monkeypatch):
    node, ran = up_node(agent, monkeypatch, utils.ComposeUp("1.25.5", ("--no-build",), False), held=REFERENCES)
    node._EtnyPoXNode__enclave_up_run(SERVICES, time.monotonic() + 60, "the enclave containers did not start")
    assert ran == [["docker", "image", "inspect", "--format", "{{.Id}}", "--", r] for r in REFERENCES] + [
        COMPOSE + ["up", "-d", "--no-build", *SERVICES]]


def test_where_it_is_not_taken_an_image_docker_does_not_hold_starts_no_environment(agent, monkeypatch):
    node, ran = up_node(agent, monkeypatch, utils.ComposeUp("1.25.5", ("--no-build",), False),
                        held=REFERENCES[:1])
    with pytest.raises(agent.EnclaveFailed) as failed:
        node._EtnyPoXNode__enclave_up_run(SERVICES, time.monotonic() + 60, "the enclave containers did not start")
    assert str(failed.value) == ("the enclave containers did not start - docker holds no image "
                                 f"{REFERENCES[1].replace(':', ' ')} and docker-compose 1.25.5 takes no --pull "
                                 f"never")
    assert all(args[0] == "docker" for args in ran)


def test_where_it_is_not_taken_an_inspect_with_no_exit_code_starts_no_environment_and_says_so(agent, monkeypatch):
    node, ran = up_node(agent, monkeypatch, utils.ComposeUp("1.25.5", ("--no-build",), False), held=REFERENCES)
    answers = {REFERENCES[0]: 0, REFERENCES[1]: None}

    def bounded(args, timeout):
        ran.append((args, timeout))
        return answers[args[-1]], ""

    monkeypatch.setattr(agent, "run_subprocess_bounded", bounded)
    with pytest.raises(agent.EnclaveFailed) as failed:
        node._EtnyPoXNode__enclave_up_run(SERVICES, time.monotonic() + 600, "the enclave containers did not start")
    assert str(failed.value) == (f"the enclave containers did not start - docker's inspect of "
                                 f"{REFERENCES[1].replace(':', ' ')} gave no answer within "
                                 f"{agent.DOCKER_INSPECT_SECONDS} s (ended at its bound or not run)")
    assert [args[-1] for args, _ in ran] == REFERENCES


def test_where_it_is_not_taken_a_deadline_passed_before_an_inspect_closes_as_the_deadline(agent, monkeypatch):
    node, ran = up_node(agent, monkeypatch, utils.ComposeUp("1.25.5", ("--no-build",), False), held=REFERENCES)
    with pytest.raises(agent.EnclaveFailed) as failed:
        node._EtnyPoXNode__enclave_up_run(SERVICES, time.monotonic() - 1, "the enclave containers did not start")
    assert str(failed.value) == f"the enclave environment did not start within {agent.ORDER_START_SECONDS} s"
    assert ran == []
