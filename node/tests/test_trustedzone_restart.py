"""The containers of an order's run before its start object is read
(order_run.Run, etny-node.py __restart_trustedzone, __trustedzone_look,
utils.trustedzone_refused): the securelock's log ends nothing; a
trustedzone the CAS refused (a refusal in its log, whether docker runs it
again or not, or an exit with status 1) is started again with a compose
file written anew for the registry's next member while the start window
lasts; a trustedzone that does not run once the window has passed ends
nothing, one line saying so, and the node closes the order at the end of
the wait for transaction.call. The chain, the store, docker and the
registry's sweep are stand-ins; the clock is moved by hand."""
import logging

import pytest

import cas_resolver
import order_run
import sends
import utils
from test_order_run import CHALLENGE_TEXT, ORDER, agent, order_node
from test_order_run_tick import EPOCH, vector, run_on, ticks

REFUSAL = "CAS sent an error: the session's policy does not admit this enclave"
MEMBERS = ["cas1.example:19765", "cas2.example:19765", "cas3.example:19765"]


# ------------------------------------------------------------ the rule

@pytest.mark.parametrize("state, log_text, refused", [
    ({"Status": "running", "ExitCode": 0, "RestartCount": 0}, "", False),
    ({"Status": "running", "ExitCode": 0, "RestartCount": 1}, f"line\n{REFUSAL}\n", True),
    ({"Status": "exited", "ExitCode": 1, "RestartCount": 20}, "", True),
    ({"Status": "restarting", "ExitCode": 1, "RestartCount": 3}, "", True),
    ({"Status": "exited", "ExitCode": 0, "RestartCount": 0}, "", False),
    ({"Status": "exited", "ExitCode": 2, "RestartCount": 0}, "", False),
    (None, "", False)],
    ids=["running", "a refusal logged by a container that runs again", "exited with status 1",
         "restarting after status 1", "exited with status 0", "exited with another status", "no container"])
def test_a_trustedzone_is_refused_by_a_refusal_in_its_log_or_an_exit_with_status_1(state, log_text, refused):
    assert utils.trustedzone_refused(state, log_text) is refused


# ------------------------------------------------------------ the run

def test_one_member_refuses_and_the_next_serves():
    run, chain, store, sender, clock = run_on()
    run.containers.trustedzone_is = order_run.Trustedzone(True, True)
    run.tick()
    assert run.containers.restarts == [True] and run.state["restarts"] == 1
    run.containers.trustedzone_is = order_run.Trustedzone(True, False)
    ticks(run, clock, 60)
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    ticks(run, clock, 10)
    assert run.containers.restarts == [True] and [key for key, *rest in sender.wanted] == ["start:7"]
    assert run.end is None


UNSTARTED = ("Order 7: Task execution failed, no transaction.call was read by the end of the wait for it, 300 s "
             "before the order's result deadline")
NOT_RUNNING = ("Order 7: its trustedzone does not run and no transaction.call is read; the wait for it goes on to its "
               "end, 300 s before the order's result deadline, and the node closes the order then")


def test_all_members_refuse_restarts_until_the_window_ends_and_the_node_closes_the_order_at_the_waits_end(caplog):
    """The closing's send is the node's own result with zeros for its cover,
    asked once, at the end of the wait; the run ends when the chain holds
    the order CLOSED."""
    run, chain, store, sender, clock = run_on(order_end=1000, deadline=300)
    run.containers.trustedzone_is = order_run.Trustedzone(True, True)
    assert ticks(run, clock, 300) is None
    assert len(run.containers.restarts) == 30
    run.containers.trustedzone_is = order_run.Trustedzone(False, True)
    with caplog.at_level(logging.WARNING):
        assert ticks(run, clock, 1000 + EPOCH - 300 - 300) is None
    assert len(run.containers.restarts) == 30 and sender.wanted == []
    assert [r.getMessage() for r in caplog.records].count(NOT_RUNNING) == 1
    assert ticks(run, clock, 5) is None
    assert [(key, call, kind) for key, call, kind, gas, percent in sender.wanted] == [
        ("close:7", ("close", "v3:" + UNSTARTED, (0, 0, bytes(32), bytes(32))), "result")]
    sender.statuses["close:7"] = sends.Status(sends.MINED, 4, "0xab", 1000, None, None)
    chain.status = order_run.CLOSED
    assert ticks(run, clock, 60).kind == order_run.CLOSED_BY_CHAIN
    assert len(sender.wanted) == 1


def test_a_trustedzone_that_stops_after_the_windows_end_ends_nothing_before_the_waits_end():
    run, chain, store, sender, clock = run_on(order_end=1000, deadline=100)
    assert ticks(run, clock, 600) is None and sender.wanted == []
    run.containers.trustedzone_is = order_run.Trustedzone(False, False)
    assert ticks(run, clock, 1000 + EPOCH - 300 - 600) is None
    assert run.state["closing"] is None and sender.wanted == []
    ticks(run, clock, 5)
    assert run.state["closing"] == "v3:" + UNSTARTED and [key for key, *rest in sender.wanted] == ["close:7"]


def test_before_the_window_ends_a_trustedzone_that_stopped_ends_nothing():
    run, chain, store, sender, clock = run_on(deadline=900)
    run.containers.trustedzone_is = order_run.Trustedzone(False, False)
    assert ticks(run, clock, 600) is None and run.containers.restarts == []


def test_a_compose_that_names_no_cas_is_not_started_again():
    run, chain, store, sender, clock = run_on()
    run.containers.names_cas = False
    run.containers.trustedzone_is = order_run.Trustedzone(True, True)
    assert ticks(run, clock, 120) is None and run.containers.restarts == []


def test_once_the_start_object_is_read_the_containers_end_nothing():
    run, chain, store, sender, clock = run_on(deadline=100)
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    run.containers.trustedzone_is = order_run.Trustedzone(False, True)
    assert ticks(run, clock, 600) is None and run.containers.restarts == []


def test_a_look_docker_does_not_answer_ends_nothing():
    run, chain, store, sender, clock = run_on(deadline=100)

    def silent():
        raise OSError("docker gave no answer to the inspect of etny-trustedzone within 5 s")

    run.containers.trustedzone = silent
    assert ticks(run, clock, 600) is None


# ------------------------------------------------------------ the agent

def test_the_trustedzone_is_started_again_with_a_compose_written_anew_for_the_next_member(
        agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    compose = agent.compose_form.compose_values(
        b"services:\n  etny-securelock:\n    image: localhost:5000/etny-securelock\n"
        b"  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n    environment:\n"
        b"      - SCONE_CAS_ADDR=cas.ethernity.cloud\n"
        b"networks:\n  ethernity:\n    external: true\n")[0]
    swept = []

    def resolve_cas(w3, registry, logger, probe_timeout=10, tor_available=False, start_at=None):
        swept.append(start_at)
        index = (start_at or 0) % len(MEMBERS)
        return {"address": f"0x{index:040x}", "host": MEMBERS[index].split(":")[0], "port": 19765,
                "scone_cas_addr": MEMBERS[index], "mrenclave": "aa", "cert_hash": "bb", "index": index}

    monkeypatch.setattr(cas_resolver, "resolve_cas", resolve_cas)
    monkeypatch.setitem(agent.config.validator_registry_addresses, "BLOXBERG_TESTNET", "0x" + "ee" * 20)
    monkeypatch.setattr(agent.config, "cas_resolver_probe_timeout", 1, raising=False)
    node._EtnyPoXNode__w3 = None
    node._EtnyPoXNode__cas_selection = {"selection": resolve_cas(None, None, None, start_at=0), "at": 0}
    swept.clear()
    commands = []
    monkeypatch.setattr(agent, "run_subprocess_status", lambda command, timeout, logger, **kwargs: commands.append(
        command) or (0, ""))
    monkeypatch.setattr(agent, "_compose_up", utils.ComposeUp("5.6.1", ("--pull", "never", "--no-build"), True))
    assert node._EtnyPoXNode__restart_trustedzone(ORDER, compose, agent.time.monotonic() + 60) is True
    assert node._EtnyPoXNode__restart_trustedzone(ORDER, compose, agent.time.monotonic() + 60) is True
    assert swept == [1, 2]
    written = (base / "orders" / str(ORDER) / "docker-compose.yml").read_text()
    assert "SCONE_CAS_ADDR=cas3.example:19765" in written and "cas2.example" not in written
    assert [command[command.index("up"):] for command in commands] == [
        ["up", "-d", *agent._compose_up.options, "--force-recreate", "--no-deps", "etny-trustedzone"]] * 2


def test_the_agents_look_reads_the_trustedzone_alone_and_its_log_where_it_is_troubled(agent, monkeypatch):
    asked = []

    def ended_at(command, timeout, merged):
        asked.append(command[:2])
        if command[1] == "inspect":
            return 0, '/etny-trustedzone 1 {"Status":"running","ExitCode":0}\n'
        return 0, f"started\n{REFUSAL}\n"

    monkeypatch.setattr(utils, "run_ended_at", ended_at)
    node = object.__new__(agent.EtnyPoXNode)
    assert node._EtnyPoXNode__trustedzone_look() == order_run.Trustedzone(True, True)
    assert asked == [["docker", "inspect"], ["docker", "logs"]]

    def silent(command, timeout, merged):
        return None, ""

    monkeypatch.setattr(utils, "run_ended_at", silent)
    with pytest.raises(OSError):
        node._EtnyPoXNode__trustedzone_look()
