"""The run's file and the process started again during an order.

order_run: the run's state (run_state) is its file orders/<id>/run.json
(run_text, run_of, read_run, live_runs), written by the run (Run._keep)
before each send it asks of the queue, whose key it names, before each start
of the trustedzone for the registry's next member and at the end of each
tick where the state changed, its end among it; a write that fails takes no
step. The agent ended at each step of a run and started again (a new queue
taking up its file, the run from its file) sends one start and one result
and ends POSTED: on the chain stand-in of test_result_send with a real queue.

etny-node.py: the agent's write of the file leaves the file before it or the
file after it (__run_keep, utils.write_beside); the process's start reads the
run files of every network and looks at the trustedzone once before any
handle (take_up_runs): it takes up the run whose trustedzone runs, else the
first whose file holds its transaction.call and whose order placement.json
names, takes the task slot for its network (take_up_task_slot), which that
network's placement takes over (take_over_task_slot), and its removal passes
over the compose project of a run whose trustedzone runs
(terminate_stale_enclave_containers); neither where the run's enclaves have no
file of their user of the object store (run_without_store): a compose that
mounts none, or a mounted one that does not stand where the run file holds
neither the call nor the result; the run taken up goes on from its file,
nothing fetched, removed, cleaned or started (__run_order, __go_on; the runs
that go on with no container are test_run_restart's); a file that names a
start sessionOf holds and no transaction.call, its bucket holding none,
closes the order at once (__start_stands, __call_in_bucket; the starts whose
send the queue still holds are test_run_restart's); no start test runs while
the slot the start took is held. SIGHUP writes the run's file once its tick
in progress is over and the queues' files, removes nothing and ends the
process (install_sighup_handler, order_run.keep_running, sends.keep_files).
placement: an order found PROCESSING at the process's start is taken up and
run (Placement._take_up)."""
import json
import logging
import os
import threading
from types import SimpleNamespace

import pytest
from web3 import Web3

import compose_form
import order_run
import placement
import sends
import store_access
import utils
from test_order_run import (CHALLENGE_TEXT, COMPOSE_TEXT, DEVICES, DO_REQUEST, MOUNTS, ORDER as AGENT_ORDER,
                            TRUSTEDZONE, Chain as AgentChain, EnvironmentStarted, agent, order_node)  # noqa: F401
from test_order_run_tick import finished, ticks, vector, run_on
from test_network_restart import bare
from test_placement_orders import placed
from test_result_send import ACCOUNT, LOG, Net as ResultNet, plain_cover, results_of
from placement_net import Net as PlacementNet

POX = "0x" + "aa" * 20
WALLET = vector()["expected"]["taskWallet"]


# ------------------------------------------------------------ the file's form

def a_state(order_id=7, pox=POX, **members):
    state = order_run.run_state(order_id, "etny-pynithy-testnet-v3", pox, {"bucket": ["payload.etny"]})
    state.update(members)
    return state


def test_a_state_reads_back_from_its_text_and_each_member_of_another_form_is_refused():
    state = a_state(start={"wallet": WALLET, "attestation": "0x0102", "block": 1001}, restarts=2,
                    call={"cover": [1, 0, "0x" + "11" * 32, "0x" + "00" * 32], "kind": 2, "digest": "0x" + "22" * 32},
                    result={"stored": "v3:0x01", "cid": None, "code": 0}, receipt=1003, posted=1003,
                    posted_at=1_800_000_000, closing=None, closed=None, sends=["start:7", "result:7"],
                    end=[order_run.POSTED, "posted"])
    assert set(state) == set(order_run.RUN_MEMBERS)
    assert order_run.run_of(order_run.run_text(state).encode(), 7, POX.upper()) == state
    for name, value in (("order", "7"), ("restarts", -1), ("start", {"wallet": WALLET.upper(), "attestation": "0x01"}),
                        ("start", {"wallet": WALLET, "attestation": "0x1"}), ("call", {"cover": [1, 0], "kind": 2,
                                                                                         "digest": "0x00"}),
                        ("result", {"stored": "v3:0x01"}), ("receipt", True), ("sends", [7]),
                        ("end", ["another", "text"]), ("staged", {"bucket": "payload.etny"})):
        assert order_run.run_of(order_run.run_text(dict(state, **{name: value})).encode(), 7, POX) is None, name
    extra = dict(state, more=1)
    assert order_run.run_of(order_run.run_text(extra).encode(), 7, POX) is None
    window = {"at": 1_800_000_000, "size": 5, "limit": 600, "end": 1_800_000_601.5, "bins": "1f"}
    for value in (window, dict(window, end=None)):
        ended = dict(state, window=value)
        assert order_run.run_of(order_run.run_text(ended).encode(), 7, POX) == ended
    for name, value in (("at", -1), ("size", "5"), ("limit", None), ("end", -1.0), ("bins", "1F"), ("bins", ""),
                        ("more", 1)):
        ended = dict(state, window=dict(window, **{name: value}))
        assert order_run.run_of(order_run.run_text(ended).encode(), 7, POX) is None, name
    assert order_run.run_of(order_run.run_text(state).encode(), 8, POX) is None
    assert order_run.run_of(order_run.run_text(state).encode(), 7, "0x" + "bb" * 20) is None


def test_a_run_file_cut_short_above_its_bound_or_absent_reads_as_none(tmp_path):
    path = tmp_path / order_run.RUN_FILE
    assert order_run.read_run(path, 7, POX) is None
    text = order_run.run_text(a_state())
    path.write_text(text[:-1])
    assert order_run.read_run(path, 7, POX) is None
    path.write_text(text)
    assert order_run.read_run(path, 7, POX) == a_state()
    path.write_text(text + " " * order_run.RUN_FILE_MAX_BYTES)
    assert order_run.read_run(path, 7, POX) is None


def test_the_live_runs_are_the_folders_of_order_ids_whose_file_reads_with_no_end(tmp_path):
    for name, state in (("7", a_state()), ("8", a_state(8, end=[order_run.CLOSED_BY_CHAIN, "closed"])),
                        ("9", a_state(9, pox="0x" + "bb" * 20)), ("probe_2", a_state()), ("10", a_state(11))):
        (tmp_path / name).mkdir()
        (tmp_path / name / order_run.RUN_FILE).write_text(order_run.run_text(state))
    assert order_run.live_runs(str(tmp_path), POX) == [(7, a_state())]
    assert order_run.live_runs(str(tmp_path / "none"), POX) == []


# ------------------------------------------------------------ the run's writes

class Kept:
    """The run's file as the run writes it: each text in `texts`; a write
    raises OSError while `failing`."""

    def __init__(self):
        self.texts = []
        self.failing = False

    def __call__(self, text):
        if self.failing:
            raise OSError(28, "No space left on device")
        self.texts.append(text)

    def last(self):
        return json.loads(self.texts[-1])


def kept_run(**options):
    run, chain, store, sender, clock = run_on(**options)
    kept = run.keep = Kept()
    return run, chain, store, sender, clock, kept


def test_each_send_and_each_restart_for_the_next_member_is_named_by_the_file_before_it_is_taken():
    run, chain, store, sender, clock, kept = kept_run()
    want = sender.want

    def wanting(key, *args, **kwargs):
        assert key in kept.last()["sends"]
        return want(key, *args, **kwargs)
    sender.want = wanting
    restart = run.containers.restart

    def restarting():
        assert kept.last()["restarts"] == run.state["restarts"]
        return restart()
    run.containers.restart = restarting
    run.deadline = 30
    run.containers.trustedzone_is = order_run.Trustedzone(False, True)
    ticks(run, clock, 20)
    assert len(run.containers.restarts) == 2 and kept.last()["restarts"] == 2
    run.containers.trustedzone_is = order_run.Trustedzone(True, False)
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    ticks(run, clock, 10)
    assert [key for key, *_ in sender.wanted] == ["start:7"]
    assert kept.last()["start"] == {"wallet": WALLET, "attestation": vector()["expected"]["attestation"]}
    chain.status = order_run.CLOSED
    clock[0] += order_run.READ_SECONDS
    end = ticks(run, clock, 10)
    assert end.kind == order_run.CLOSED_BY_CHAIN and kept.last()["end"] == [end.kind, end.text]


def test_a_file_not_written_takes_no_step_until_it_is():
    run, chain, store, sender, clock, kept = kept_run()
    kept.failing = True
    run.deadline = 30
    run.containers.trustedzone_is = order_run.Trustedzone(False, True)
    ticks(run, clock, 20)
    assert run.containers.restarts == [] and run.state["restarts"] == 0
    run.containers.trustedzone_is = order_run.Trustedzone(True, False)
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    ticks(run, clock, 20)
    assert sender.wanted == [] and kept.texts == []
    kept.failing = False
    ticks(run, clock, 5)
    assert [key for key, *_ in sender.wanted] == ["start:7"] and kept.last()["sends"] == ["start:7"]


def test_the_agents_write_leaves_the_file_before_it_or_the_file_after_it(agent, monkeypatch, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    keep = node._EtnyPoXNode__run_keep(7)
    path = tmp_path / "orders" / "7" / order_run.RUN_FILE
    keep(order_run.run_text(a_state()))
    assert order_run.read_run(path, 7, POX) == a_state()
    after = a_state(restarts=1, sends=["start:7"])
    fsync = os.fsync

    def stopped(descriptor):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(os, "fsync", stopped)
    with pytest.raises(OSError):
        keep(order_run.run_text(after))
    assert order_run.read_run(path, 7, POX) == a_state()
    assert sorted(p.name for p in path.parent.iterdir()) == [order_run.RUN_FILE]
    monkeypatch.setattr(os, "fsync", fsync)
    keep(order_run.run_text(after))
    assert order_run.read_run(path, 7, POX) == after


# ------------------------------------------------ the agent ended at each step

class Restarts:
    """test_result_send's order 7 with the queue's file and the run's file in
    `folder`; restart() is a process that ended at that point, nothing
    written after it, and started again: a new queue taking up its file and
    a run from its file."""

    def __init__(self, folder):
        self.net = net = ResultNet()
        self.pox = net.vectors["pox"]
        self.run_path = folder / order_run.RUN_FILE
        self.queue_path = str(folder / "sends.json")
        net.queue.take_up(self.queue_path)
        for name in (order_run.START_OBJECT, order_run.CALL_OBJECT, order_run.TRANSACTION_OBJECT):
            net.store.objects.pop(name)
        net.run = self.new_run(order_run.run_state(7, "bucket", self.pox))
        self.restarts = 0

    def keep(self, text):
        utils.write_beside(self.run_path, text)

    def new_run(self, state):
        old = self.net.run
        return order_run.Run(7, "bucket", 0, old.order_end, old.chain, old.store, old.containers,
                             sends.Sender(self.net.queue, self.net.network), lambda t: None, LOG,
                             clock=self.net.clock, state=state, keep=self.keep)

    def restart(self):
        net = self.net
        net.clock.t += 30
        net.queue = sends.Sends(net.vectors["chainId"], ACCOUNT.address, LOG, net.clock)
        net.queue.take_up(self.queue_path)
        net.queue.attach(net.w3, ACCOUNT, net.network)
        state = order_run.read_run(self.run_path, 7, self.pox)
        assert state is not None and state["end"] is None
        net.run = self.new_run(state)
        self.restarts += 1

    def program_ends(self):
        plain = self.net.vectors["result"]["plain"]
        self.net.store.objects[order_run.TRANSACTION_OBJECT] = plain["transactionTxt"].encode()
        self.net.store.objects[order_run.CALL_OBJECT] = plain["call"].encode()

    def start_object(self):
        self.net.store.objects[order_run.START_OBJECT] = vector()["object"].encode()

    def state_of(self, key):
        status = self.net.queue.status(key)
        return None if status is None else status.state

    def handed(self, name):
        return {t["hash"] for t in self.net.chain.handed if t["name"] == name}


def before_the_start_object(r):
    for _ in range(3):
        r.net.step()
    r.restart()
    r.start_object()


def taken_up_send_is_asked(r, key):
    """The run's first tick after the restart asks the send the queue took
    up from its file once: it has its call and its test, and stays out."""
    assert r.net.queue.sends[key].test is None and r.state_of(key) == sends.OUT
    r.net.run.tick()
    assert r.net.queue.sends[key].test is not None and r.net.queue.sends[key].call is not None
    assert r.state_of(key) == sends.OUT


def between_the_starts_send_and_its_receipt(r):
    r.start_object()
    while r.state_of(r.net.run.start_key) != sends.OUT:
        r.net.step(mine=False)
    r.restart()
    taken_up_send_is_asked(r, r.net.run.start_key)


def during_the_program(r):
    r.start_object()
    while r.net.run.state["start"] is None or r.net.run.state["start"].get("block") is None:
        r.net.step()
    r.net.step()
    r.restart()
    r.program_ends()


def between_the_call_and_the_results_send(r):
    r.start_object()
    while r.net.run.state["start"] is None or r.net.run.state["start"].get("block") is None:
        r.net.step()
    r.program_ends()
    r.net.run.tick()
    assert r.net.run.state["result"] is not None and r.state_of(r.net.run.result_key) == sends.WAITING
    r.restart()


def between_the_results_send_and_its_receipt(r):
    r.start_object()
    while r.net.run.state["start"] is None or r.net.run.state["start"].get("block") is None:
        r.net.step()
    r.program_ends()
    while r.state_of(r.net.run.result_key) != sends.OUT:
        r.net.step(mine=False)
    r.restart()
    taken_up_send_is_asked(r, r.net.run.result_key)


@pytest.mark.parametrize("ended", [before_the_start_object, between_the_starts_send_and_its_receipt, during_the_program,
                                   between_the_call_and_the_results_send, between_the_results_send_and_its_receipt],
                         ids=lambda f: f.__name__.replace("_", " "))
def test_the_agent_ended_at_a_step_of_the_run_and_started_again_sends_one_start_and_one_result(tmp_path, ended):
    r = Restarts(tmp_path)
    ended(r)
    assert r.restarts == 1
    if r.net.store.objects.get(order_run.CALL_OBJECT) is None:
        if r.net.store.objects.get(order_run.START_OBJECT) is None:
            r.start_object()
        for _ in range(3):
            r.net.step()
        r.program_ends()
    end, _ = r.net.until_end()
    assert end.kind == order_run.POSTED
    assert [t["name"] for t in r.net.chain.mined if t["status"] == 1] == ["start", "_addResultToOrderV2"]
    assert len(r.handed("start")) == 1 and len(r.handed("_addResultToOrderV2")) == 1
    assert results_of(r.net) == [(r.net.vectors["result"]["plain"]["stored"], plain_cover(r.net))]
    state = order_run.read_run(r.run_path, 7, r.pox)
    assert state["end"] == [end.kind, end.text] and state["sends"] == ["start:7", "result:7"]


# ------------------------------------------------------------ the process's start

@pytest.fixture
def start_state(agent, monkeypatch, tmp_path):
    """The process's start on two networks whose folders are tmp_path/<name>:
    no run taken up, no slot taken, docker's commands recorded in `commands`
    and the trustedzone's look answered by `look` (None: no container)."""
    monkeypatch.setattr(agent, "_runs_taken_up", {})
    monkeypatch.setattr(agent, "_slot_taken_up", {})
    monkeypatch.setattr(agent, "_run_containers_kept", False)
    monkeypatch.setattr(agent, "_enclave_cleanup_done", False)
    monkeypatch.setattr(agent, "integration_tests_settled", {})
    monkeypatch.setattr(agent, "CacheConfig", lambda name: SimpleNamespace(
        base_path=tmp_path / name, placement_filepath=tmp_path / name / "placement.json",
        acceptance_filepath=tmp_path / name / "acceptance.json"))
    monkeypatch.setattr(agent.acceptance, "_accepted", {})
    state = SimpleNamespace(commands=[], look=None, listed="")

    def bounded(args, timeout):
        state.commands.append(list(args))
        if args[:3] == ["docker", "container", "inspect"]:
            return (0, "\t".join(state.look) + "\n") if state.look is not None else (1, "")
        return 0, state.listed if args[:3] == ["docker", "ps", "-a"] else ""
    monkeypatch.setattr(agent, "run_subprocess_bounded", bounded)
    monkeypatch.setattr(agent, "run_subprocess_status",
                        lambda args, timeout, logger, env=None: state.commands.append(list(args)) or (0, ""))
    assert agent.get_task_running_on() is None
    yield state
    agent.release_task_slot("A")
    agent.release_task_slot("B")
    assert agent.get_task_running_on() is None and not utils.collection_held()


NETWORKS = [SimpleNamespace(name="A", contract_address=POX), SimpleNamespace(name="B", contract_address=POX)]


def order_compose(folder, mounts=MOUNTS):
    """docker-compose.yml of an order's folder as the agent writes it, its
    enclaves given the mounts `mounts`."""
    values, _ = compose_form.compose_values(COMPOSE_TEXT.encode())
    (folder / "docker-compose.yml").write_text(compose_form.compose_file_text(values, 16, DEVICES, mounts=mounts))


def users_files(*services):
    """The files of the store users of `services`, standing."""
    for service in services:
        folder = os.path.join(store_access.RUN_DIRECTORY, service)
        os.makedirs(folder)
        with open(os.path.join(folder, "store.json"), "w", encoding="utf-8") as file:
            file.write("{}")


def run_file_of(tmp_path, network, order_id, **members):
    """An order's folder with its run file and its compose, whose enclaves
    are given the files of their store users."""
    folder = tmp_path / network / "orders" / str(order_id)
    folder.mkdir(parents=True)
    (folder / order_run.RUN_FILE).write_text(order_run.run_text(a_state(order_id, **members)))
    order_compose(folder)
    return folder


def test_a_run_whose_trustedzone_runs_in_its_folder_is_taken_up_with_the_slot_and_its_project_kept(
        agent, tmp_path, start_state):
    folder = run_file_of(tmp_path, "B", 7, start={"wallet": WALLET, "attestation": "0x01"})
    users_files(*MOUNTS)
    start_state.look = ("running", agent.ENCLAVE_COMPOSE_PROJECT, str(folder))
    assert agent.take_up_runs(NETWORKS) == agent.ENCLAVE_COMPOSE_PROJECT
    assert agent._runs_taken_up == {"B": (7, a_state(start={"wallet": WALLET, "attestation": "0x01"}))}
    assert agent.get_task_running_on() == "B" and agent.slot_taken_up("B") and utils.collection_held()
    assert [c[:3] for c in start_state.commands] == [["docker", "container", "inspect"]]
    # The start's removal passes over the project: etny-validator and the
    # registry alone by name, and the order folders' projects but the kept one.
    start_state.listed = (f"{'a' * 12}\t{agent.ENCLAVE_COMPOSE_PROJECT}\t{folder}\n"
                          f"{'b' * 12}\t41\t{tmp_path / 'A' / 'orders' / '41'}\n")
    start_state.commands.clear()
    agent.terminate_stale_enclave_containers([str(tmp_path / "A" / "orders"), str(tmp_path / "B" / "orders")],
                                             keep=agent.ENCLAVE_COMPOSE_PROJECT)
    removals = [c for c in start_state.commands if c[:2] in (["docker", "rm"], ["docker", "network"])
                and "ls" not in c]
    assert removals == [["docker", "rm", "-f", "-v", "etny-validator", "registry"],
                        ["docker", "rm", "-f", "-v", "b" * 12]]
    assert not any("label=com.docker.compose.project=etny-enclave" in " ".join(c) for c in start_state.commands)
    # The network's run takes it once, whatever its order; no other run is
    # taken up after it.
    assert agent.take_up_run("A", 7) is None and agent.take_up_run("B", 8) is None
    assert agent._runs_taken_up == {}


@pytest.mark.parametrize("look", [None, ("exited", "etny-enclave", "{folder}"), ("running", "other", "{folder}"),
                                  ("running", "etny-enclave", "{other}")],
                         ids=["no container", "not running", "another project", "another order's folder"])
def test_a_run_whose_trustedzone_does_not_stand_is_not_taken_up_and_the_start_removes_as_before(
        agent, tmp_path, start_state, caplog, look):
    folder = run_file_of(tmp_path, "A", 7)
    users_files(*MOUNTS)
    if look is not None:
        start_state.look = tuple(f.format(folder=folder, other=tmp_path / "A" / "orders" / "8") for f in look)
    with caplog.at_level(logging.INFO):
        assert agent.take_up_runs(NETWORKS) is None
    assert agent._runs_taken_up == {} and agent.get_task_running_on() is None and not utils.collection_held()
    assert caplog.messages == ["[A] Order 7: its run file stands and its trustedzone does not run: its run is not "
                               "taken up"]


def test_an_acceptance_a_networks_file_holds_stands_from_the_process_start_on(agent, tmp_path, start_state):
    """acceptance.json of B's PoX holds a record, A's one of another PoX:
    B's stands before any handle is built."""
    record = {"broker": "0x" + "b7" * 20, "reservation": 1, "order": 41, "fromBlock": 9, "toBlock": 10, "version": 1,
              "announced": 1, "announcedAt": 1, "dueBlock": 5, "dueAt": 77, "gflops": 1, "offer": 1, "accepted": 2,
              "sends": {}, "reverts": 0}
    for name, pox in (("A", "0x" + "bb" * 20), ("B", POX)):
        (tmp_path / name).mkdir()
        agent.acceptance.AcceptanceFile(tmp_path / name / "acceptance.json", pox).put(record)
    assert agent.take_up_runs(NETWORKS) is None
    assert agent.acceptance._accepted == {"B": 77} and agent.acceptance.earliest_due() == 77
    assert agent.acceptance.accepted_elsewhere("A") and not agent.acceptance.accepted_elsewhere("B")


# transaction.call as a run's state keeps it, one output and no result.txt.
CALL = {"cover": [1, 0, "0x" + "11" * 32, "0x" + "00" * 32], "kind": 0, "digest": "0x" + "00" * 32}


def placement_names(tmp_path, network, order_id):
    """placement.json of `network` naming the order `order_id`."""
    placement.PlacementFile(tmp_path / network / "placement.json", POX).hold(
        order={"id": order_id, "request": 3, "created": 1})


@pytest.mark.parametrize("look", [None, ("exited", "etny-enclave", "{folder}")], ids=["no container", "exited"])
def test_a_run_whose_file_holds_its_call_is_taken_up_with_the_slot_and_its_project_is_removed(
        agent, tmp_path, start_state, look):
    folder = run_file_of(tmp_path, "B", 7, call=CALL)
    placement_names(tmp_path, "B", 7)
    if look is not None:
        start_state.look = tuple(f.format(folder=folder) for f in look)
    assert agent.take_up_runs(NETWORKS) is None
    assert agent._runs_taken_up == {"B": (7, a_state(call=CALL))}
    assert agent.get_task_running_on() == "B" and agent.slot_taken_up("B") and utils.collection_held()


def test_a_run_whose_trustedzone_runs_goes_before_one_whose_file_holds_its_call(agent, tmp_path, start_state):
    run_file_of(tmp_path, "A", 6, call=CALL)
    placement_names(tmp_path, "A", 6)
    folder = run_file_of(tmp_path, "B", 7)
    users_files(*MOUNTS)
    start_state.look = ("running", agent.ENCLAVE_COMPOSE_PROJECT, str(folder))
    assert agent.take_up_runs(NETWORKS) == agent.ENCLAVE_COMPOSE_PROJECT
    assert agent._runs_taken_up == {"B": (7, a_state())} and agent.get_task_running_on() == "B"


TZ, SL = MOUNTS
# The stored result taken, as a run's state keeps it.
TAKEN = {"stored": "v3:0x01", "cid": None, "code": 0}
NOT_TAKEN = "its run is not taken up and its enclaves are removed"
FROM_THE_CALL = "; it goes on from its transaction.call once the placement takes its order up"


def running_run(agent, tmp_path, start_state, **members):
    """Order 7 of network B, named by its placement.json, its trustedzone
    running in its folder, which is returned."""
    folder = run_file_of(tmp_path, "B", 7, **members)
    placement_names(tmp_path, "B", 7)
    start_state.look = ("running", agent.ENCLAVE_COMPOSE_PROJECT, str(folder))
    return folder


def no_run_taken_up(agent, start_state, caplog, why):
    """The start takes no run up, keeps no container, says `why` and takes
    the slot for the order placement.json names."""
    with caplog.at_level(logging.WARNING):
        assert agent.take_up_runs(NETWORKS) is None
    assert agent._runs_taken_up == {} and agent._run_containers_kept is False and agent.store_may_start() is True
    assert agent.get_task_running_on() == "B" and agent.slot_taken_up("B")
    assert caplog.messages == [f"[B] Order 7: its run file stands and {why}"]


@pytest.mark.parametrize("standing, missing", [([], f"{TZ} and {SL}"), ([TZ], SL), ([SL], TZ)],
                         ids=["no file", "the trustedzone's alone", "the securelock's alone"])
def test_a_run_whose_trustedzone_runs_is_not_taken_up_where_a_file_of_its_store_users_does_not_stand(
        agent, tmp_path, start_state, caplog, standing, missing):
    running_run(agent, tmp_path, start_state, start={"wallet": WALLET, "attestation": "0x01"})
    users_files(*standing)
    no_run_taken_up(agent, start_state, caplog,
                    f"the object store's file of {missing} does not stand: {NOT_TAKEN}")


def test_a_run_whose_compose_mounts_one_services_file_needs_that_one_alone(agent, tmp_path, start_state):
    folder = running_run(agent, tmp_path, start_state)
    order_compose(folder, {TZ: MOUNTS[TZ]})
    users_files(TZ)
    assert agent.take_up_runs(NETWORKS) == agent.ENCLAVE_COMPOSE_PROJECT and "B" in agent._runs_taken_up


@pytest.mark.parametrize("members", [{"call": CALL}, {"result": TAKEN}, {"call": CALL, "result": TAKEN}],
                         ids=["its call", "its result", "both"])
def test_a_run_whose_file_holds_its_call_or_its_result_is_taken_up_without_the_files_of_its_store_users(
        agent, tmp_path, start_state, members):
    running_run(agent, tmp_path, start_state, **members)
    assert agent.take_up_runs(NETWORKS) == agent.ENCLAVE_COMPOSE_PROJECT
    assert agent._runs_taken_up == {"B": (7, a_state(**members))} and agent._run_containers_kept is True


@pytest.mark.parametrize("compose", ["no mount", "another mount", "no compose file", "no text"])
@pytest.mark.parametrize("members, goes_on", [({}, ""), ({"call": CALL}, FROM_THE_CALL), ({"result": TAKEN}, "")],
                         ids=["no call", "its call", "its result"])
def test_a_run_whose_compose_mounts_no_store_users_file_is_not_taken_up_whatever_its_run_file_holds(
        agent, tmp_path, start_state, caplog, members, goes_on, compose):
    folder = running_run(agent, tmp_path, start_state, **members)
    users_files(*MOUNTS)
    order_compose(folder, {} if compose == "no mount" else {TZ: "/run/other:/run/ecld:ro"})
    if compose == "no compose file":
        (folder / "docker-compose.yml").unlink()
    elif compose == "no text":
        (folder / "docker-compose.yml").write_bytes(b"\xff")
    no_run_taken_up(agent, start_state, caplog,
                    f"its compose file gives no enclave a file of the object store: {NOT_TAKEN}{goes_on}")


@pytest.mark.parametrize("named", [None, 9], ids=["no order", "another order"])
def test_a_run_whose_order_placement_json_does_not_name_is_not_taken_up_by_its_call(agent, tmp_path, start_state,
                                                                                     named):
    """The slot is taken for the network whose placement.json names an order
    alone, whose placement takes it over."""
    run_file_of(tmp_path, "A", 7, call=CALL)
    if named is not None:
        placement_names(tmp_path, "A", named)
    assert agent.take_up_runs(NETWORKS) is None
    assert agent._runs_taken_up == {}
    assert agent.get_task_running_on() == (None if named is None else "A")


def test_no_run_file_reads_no_container_and_an_order_placement_json_holds_takes_the_slot(agent, tmp_path,
                                                                                          start_state):
    (tmp_path / "A" / "orders" / "7").mkdir(parents=True)
    (tmp_path / "A" / "orders" / "7" / order_run.RUN_FILE).write_text(order_run.run_text(a_state())[:40])
    (tmp_path / "B").mkdir()
    placement.PlacementFile(tmp_path / "B" / "placement.json", POX).hold(order={"id": 9, "request": 3, "created": 1})
    assert agent.take_up_runs(NETWORKS) is None
    assert start_state.commands == [] and agent._runs_taken_up == {}
    assert agent.get_task_running_on() == "B" and agent.slot_taken_up("B")


def test_the_placement_takes_the_slot_over_and_gives_the_starts_hold_back_once_its_own_is_taken(
        agent, tmp_path, start_state):
    agent.take_up_task_slot("B")
    assert not agent.try_acquire_task_slot("B") and not agent.try_acquire_task_slot("A")
    hold = agent.take_over_task_slot("B")
    assert hold is not None and hold.held and agent.take_over_task_slot("B") is None
    hold.give()
    assert agent.get_task_running_on() == "B" and not agent.slot_taken_up("B") and not utils.collection_held()
    agent.release_task_slot("B")
    # A slot the start took that is released gives its hold back with it.
    agent.take_up_task_slot("A")
    assert utils.collection_held()
    agent.release_task_slot("A")
    assert agent.get_task_running_on() is None and not utils.collection_held()


def test_two_networks_the_other_ones_test_due_no_test_runs_before_the_order_taken_up(agent, start_state):
    events_a, events_b = [], []
    node_a, node_b = bare(agent, events_a), bare(agent, events_b)
    node_a._EtnyPoXNode__network = "A"
    agent.take_up_task_slot("A")
    assert node_a._EtnyPoXNode__run_start_integration_tests() is False
    assert node_b._EtnyPoXNode__run_start_integration_tests() is False
    assert events_a == [("load", "A")] and events_b == [("load", "A"), ("run", "b-tz", True)]
    assert agent.get_task_running_on() == "A"
    # The order's run ends: the slot is free and the tests run.
    hold = agent.take_over_task_slot("A")
    hold.give()
    agent.release_task_slot("A")
    assert node_b._EtnyPoXNode__run_start_integration_tests() is True


# ------------------------------------------------------------ the run taken up

def taken_up_node(agent, monkeypatch, tmp_path, state=None, status=None):
    """test_order_run's node of order AGENT_ORDER with its run file `state`
    in its folder, its bucket holding no object; the order CLOSED on the
    chain where `status` says so."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    node.swift_stream_service.object_size = lambda bucket, name: None
    node.storage.cache = SimpleNamespace(contains=lambda cid: False)
    node.storage.pin_file_deferred = lambda path, **kwargs: None
    node.storage.pinning = lambda cid: False
    node.storage.spooled_files = lambda: []
    node._EtnyPoXNode__dial_validators = lambda: None
    node._EtnyPoXNode__enclave_up = False
    if status is not None:
        node._EtnyPoXNode__etny.status = status
    if state is not None:
        folder = base / "orders" / str(AGENT_ORDER)
        folder.mkdir(parents=True)
        (folder / order_run.RUN_FILE).write_text(order_run.run_text(state))
    return node, base, events, results


def agent_state(**members):
    state = order_run.run_state(AGENT_ORDER, utils.order_bucket_name(TRUSTEDZONE, "v3"), "0x" + "aa" * 20,
                                {"bucket": ["payload.etny"]})
    state.update(members)
    return state


def strings():
    return AgentChain().request_strings(DO_REQUEST, 1000)


def test_a_run_taken_up_goes_on_from_its_file_and_nothing_of_it_is_fetched_removed_cleaned_or_started(
        agent, monkeypatch, tmp_path):
    state = agent_state(start={"wallet": WALLET, "attestation": "0x01", "block": 990}, restarts=1,
                        sends=[f"start:{AGENT_ORDER}"])
    node, base, events, results = taken_up_node(agent, monkeypatch, tmp_path, state, status=2)
    monkeypatch.setattr(agent, "_runs_taken_up", {"bloxberg_testnet": (AGENT_ORDER, json.loads(json.dumps(state)))})
    node.process_order(AGENT_ORDER, strings())
    # The chain holds the order CLOSED at the run's first tick: its end, and
    # the enclaves removed then, and nothing else.
    assert events == [("environment removed", ())] and results == []
    assert node._EtnyPoXNode__sender.wanted == []
    kept = order_run.read_run(base / "orders" / str(AGENT_ORDER) / order_run.RUN_FILE, AGENT_ORDER, "0x" + "aa" * 20)
    assert kept["end"][0] == order_run.CLOSED_BY_CHAIN and kept["start"] == state["start"] and kept["restarts"] == 1


def test_a_run_file_of_another_bucket_is_not_the_orders_and_its_run_begins_as_one_with_none(
        agent, monkeypatch, tmp_path):
    node, base, events, results = taken_up_node(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "_runs_taken_up", {"bloxberg_testnet": (AGENT_ORDER, agent_state(bucket="other-v3"))})
    with pytest.raises(EnvironmentStarted):
        node.process_order(AGENT_ORDER, strings())
    assert [e[0] for e in events].count("fetch_file") == 3 and ("environment removed", tuple(
        agent.ENVIRONMENT_CONTAINER_NAMES)) in events
    assert agent._runs_taken_up == {}


@pytest.mark.parametrize("recorded", [True, False], ids=["its start recorded", "no start recorded"])
def test_a_run_file_naming_a_start_whose_trustedzone_does_not_stand_closes_at_once_where_sessionof_holds_it(
        agent, monkeypatch, tmp_path, recorded):
    state = agent_state(start={"wallet": WALLET, "attestation": "0x01"}, sends=[f"start:{AGENT_ORDER}"])
    node, base, events, results = taken_up_node(agent, monkeypatch, tmp_path, state)
    monkeypatch.setattr(agent, "_runs_taken_up", {})
    head = b"\x22" * 32
    node._EtnyPoXNode__etny.session = SimpleNamespace(
        taskWallet=Web3.to_checksum_address(WALLET) if recorded else "0x" + "00" * 20,
        startedAt=99 if recorded else 0, outputs=1, inputs=0, outputHead=head, inputHead=bytes(32))
    if not recorded:
        with pytest.raises(EnvironmentStarted):
            node.process_order(AGENT_ORDER, strings())
        assert [e[0] for e in events].count("fetch_file") == 3
        return
    node.process_order(AGENT_ORDER, strings())
    text = (f"Order {AGENT_ORDER}: Task execution failed, its start is recorded and its trustedzone does not run: "
            f"no enclave is started for it again")
    assert events == [] and results == [(AGENT_ORDER, text)]
    assert node._EtnyPoXNode__sender.wanted == [(f"close:{AGENT_ORDER}", "v3:" + text, (1, 0, head, bytes(32)),
                                                  "result", 400_000)]


# ------------------------------------------------------------ SIGHUP

class Exited(BaseException):
    """os._exit's stand-in: the process's end."""


def test_sighup_during_the_program_writes_the_state_once_the_tick_is_over_and_leaves_the_enclaves(
        agent, monkeypatch, tmp_path):
    handlers, exits, commands = {}, [], []
    monkeypatch.setattr(agent.signal, "SIGHUP", 1, raising=False)
    monkeypatch.setattr(agent.signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))

    def exiting(code):
        exits.append(code)
        raise Exited(code)
    monkeypatch.setattr(agent.os, "_exit", exiting)
    monkeypatch.setattr(agent, "run_subprocess_status", lambda *args, **kwargs: commands.append(args) or (0, ""))
    monkeypatch.setattr(agent, "run_subprocess_bounded", lambda *args, **kwargs: commands.append(args) or (0, ""))
    monkeypatch.setattr(order_run, "_running", set())
    queue = sends.Sends(1, ACCOUNT.address, LOG)
    queue.path, queue.dirty = str(tmp_path / "sends_1.json"), True
    monkeypatch.setattr(sends, "_queues", {(1, ACCOUNT.address.lower()): queue})
    agent.install_sighup_handler()
    run, chain, store, sender, clock, kept = kept_run()
    run.state["pox"] = POX
    path = tmp_path / "orders" / "7" / order_run.RUN_FILE
    path.parent.mkdir(parents=True)
    run.keep = lambda text: utils.write_beside(path, text)
    # The program runs: its start sent and recorded.
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    ticks(run, clock, 10)
    sender.statuses["start:7"] = sends.Status(sends.MINED, 4, "0xab", 1001, None, None)
    ticks(run, clock, 10)
    assert run.state["start"]["block"] == 1001
    # A tick is in progress, held in its read of the bucket, when SIGHUP
    # comes: the agent ends once the tick is over, its state written.
    entered, release = threading.Event(), threading.Event()
    read = run.store

    def held(name, max_bytes, path=None):
        if name == order_run.CALL_OBJECT:
            entered.set()
            release.wait(30)
        return read(name, max_bytes, path)
    run.store = held
    finished(store)
    ticking = threading.Thread(target=run.tick)
    ticking.start()
    assert entered.wait(30)

    def signalled():
        try:
            handlers[1](1, None)
        except Exited:
            pass
    handler = threading.Thread(target=signalled)
    handler.start()
    handler.join(0.5)
    assert handler.is_alive() and exits == []
    release.set()
    ticking.join(30)
    handler.join(30)
    assert exits == [0] and commands == []
    taken = order_run.live_runs(str(tmp_path / "orders"), POX)
    assert taken == [(7, run.state)] and run.state["result"] is not None and run.state["end"] is None
    assert json.loads((tmp_path / "sends_1.json").read_text())["wallet"] == ACCOUNT.address


# ------------------------------------------------------------ the placement

@pytest.mark.parametrize("file_kept", [True, False], ids=["placement.json", "the chain alone"])
def test_an_order_found_processing_at_the_process_start_takes_the_slot_and_runs(tmp_path, file_kept):
    net = PlacementNet(tmp_path)
    net.add()
    net.chain.mine()
    order_id = placed(net)
    net.at("approve", order=order_id)
    net.chain.mine()
    net.restart()
    if not file_kept:
        (tmp_path / "placement.json").unlink()
        net.placement = net.new_placement()
    net.ticks(3)
    assert [run[0] for run in net.runs] == [order_id] and net.slot.holder is None
