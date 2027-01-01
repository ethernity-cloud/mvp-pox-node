"""After the result (etny-node.py __open_file_window, __file_windows_upkeep,
__maybe_sync_ipfs_peers; order_run.files_window): the members' window of
the result's file (verdict-word.json memberRecords.servedFiles.window, its
cases replayed): a running count over the files, each done half a second
for each 262,144 bytes or part of them times the validators and one after
the later of the count and its block's time, its window ending limitSeconds
after, where no parameter set is in force the figure of the network's chain
(result-fields.json v6.limits.networks, v6.limits.unlisted). Once the result
is posted the enclaves are removed and the task slot
is free; Kubo's collection stays held, a result.txt the process has not
looked for and whose pin is not recorded is looked for in the order's folder
and its bucket, the pin is tried on and the
validators' IPFS nodes are looked at every 60 s until the window is over,
whatever IPFS_PEER_SYNC_SECONDS is and whichever handle of the network's
runs then (file_windows_of, __bind_file_windows);
one line from half of it on where no validator is connected. The window of
100 MB and of nothing; the next order begins inside a window. Driven on
test_order_bucket's agent."""
import logging
import os
import time
from types import SimpleNamespace

import pytest

import order_rows
import order_run
import utils
from litvm_spec import spec_json
from test_ipfs_bounds import collecting_storage
from test_order_bucket import (BUCKET, Client, bucket_node, signed_transaction, store_at, taken,
                               written_by_the_enclave)
from test_order_run import ORDER, agent, run
from test_registry_answers import Listener, loopback

VALIDATOR = "/ip4/192.0.2.1/tcp/4001/p2p/12D3KooW" + "A" * 44


def limits():
    """{network: limitSeconds} of result-fields.json v6.limits.networks."""
    return {row["network"]: row["limitSeconds"] for row in spec_json("result-fields.json")["v6"]["limits"]["networks"]}


def test_the_figures_of_the_window_are_the_specifications():
    window = spec_json("verdict-word.json")["memberRecords"]["servedFiles"]["window"]
    assert "half a second for each 262,144 bytes or part of them" in window
    assert "validatorCount() at the judged block and one" in window and "limitSeconds" in window
    assert order_rows.SEND_SECONDS == 0.5 and order_rows.FILE_CHUNK_BYTES == utils.BLOCK_SIZE == spec_json(
        "output-seal.json")["pointer"]["blockBytes"]


def test_the_limit_where_no_parameter_set_is_in_force_is_the_figure_of_the_networks_chain():
    """Each row of result-fields.json v6.limits.networks, its network's
    chain the chainId gas-table.json networks gives it: the agent's figure
    is the row's limitSeconds; a chain of no row takes v6.limits.unlisted;
    the agent holds no chain the table does not."""
    fields = spec_json("result-fields.json")["v6"]
    assert "a chain without a row takes unlisted" in fields["limits"]["networksRule"]
    networks = spec_json("gas-table.json")["networks"]
    chains = {}
    for network, seconds in limits().items():
        chain = networks[network]["chainId"]
        assert order_run.unset_limit(chain) == seconds, network
        chains.setdefault(chain, set()).add(seconds)
    assert all(len(figures) == 1 for figures in chains.values())
    assert set(order_run.LIMIT_SECONDS_UNSET) == set(chains)
    unlisted = fields["limits"]["unlisted"]["limitSeconds"]
    assert order_run.LIMIT_SECONDS_UNLISTED == unlisted
    assert order_run.unset_limit(4690) == order_run.unset_limit(31337) == unlisted


def test_the_window_of_each_case_of_the_specification_ends_where_its_file_stops_being_served():
    cases = [c for c in spec_json("verdict-word.json")["memberRecords"]["servedFiles"]["cases"]
             if c["held"] is not None and not c["waived"] and c["kind"] is not None
             and c["bytes"] <= c["fileMaxBytes"] and c["expected"]["reading"] in ("served", "unserved")]
    assert len(cases) >= 6
    for case in cases:
        files = [tuple(before) for before in case["before"]] + [(case["at"], case["bytes"])]
        end = order_run.files_window(files, case["seats"], limits()[case["network"]])
        assert (case["held"] <= end) is (case["expected"]["reading"] == "served"), case["name"]


def test_the_window_of_100_mb_and_of_nothing():
    t = 1_800_000_000
    assert order_run.files_window([(t, 104_857_600)], 9, 600) == t + 0.5 * 400 * 10 + 600
    assert order_run.files_window([(t, 104_857_601)], 9, 600) == t + 0.5 * 401 * 10 + 600
    assert order_run.files_window([(t, 0)], 9, 600) == t + 600
    assert order_run.files_window([], 9, 600) is None
    assert order_run.files_window([(t, 262_144), (t + 1, 1)], 3, 360) == t + 0.5 * 4 + 0.5 * 4 + 360


def posted_node(agent, monkeypatch, tmp_path, enclave=None):
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, Client(), enclave=enclave)
    run(node)
    return node, results


def test_a_posted_results_window_holds_the_collection_and_frees_the_slot(agent, monkeypatch, tmp_path):
    node, results = posted_node(agent, monkeypatch, tmp_path)
    assert taken(node, results, written_by_the_enclave())
    window, = node._EtnyPoXNode__file_windows
    size = len(written_by_the_enclave()["result.txt"])
    assert (window.order, window.size, window.limit) == (ORDER, size, order_run.unset_limit(8995))
    assert window.end == window.at + 0.5 * 1 * (0 + 1) + order_run.unset_limit(8995)
    assert window.cid == utils.unixfs_cid(written_by_the_enclave()["result.txt"]) and window.result_read
    hold, = node.holds
    assert hold.held
    assert agent.get_task_running_on() is None and agent.try_acquire_task_slot("bloxberg_testnet")
    agent.release_task_slot("bloxberg_testnet")


def test_a_result_posted_on_chain_80002_with_no_parameter_set_ends_its_window_360_s_after_its_file_is_done(
        agent, monkeypatch, tmp_path):
    enclave = written_by_the_enclave(transaction=signed_transaction(ORDER, chain_id=80002))
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, Client(), enclave=enclave)
    node._EtnyPoXNode__network_config.chain_id = 80002
    run(node)
    assert taken(node, results, enclave)
    window, = node._EtnyPoXNode__file_windows
    amoy, = [row["limitSeconds"] for row in spec_json("result-fields.json")["v6"]["limits"]["networks"]
             if row["network"] == "amoy"]
    assert window.limit == amoy == 360
    assert window.end == window.at + 0.5 * 1 * (0 + 1) + 360


def test_a_result_whose_file_does_not_stand_at_the_runs_end_is_posted_and_its_window_holds_until_its_end(
        agent, monkeypatch, tmp_path):
    """The stored result is taken and its result.txt is not in the order's
    folder after it: the result is posted with no pin asked, and the window
    counts the file with no bytes."""
    monkeypatch.setattr(order_rows, "PIN_WAIT_SECONDS", 0)
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, Client())
    take = order_run.Run._take_objects

    def taken_and_lost(run_):
        take(run_)
        os.remove(run_.result_path)
    monkeypatch.setattr(order_run.Run, "_take_objects", taken_and_lost)
    run(node)
    assert results == [] and node.storage.pins == []
    assert [key for key, *_ in node._EtnyPoXNode__sender.wanted] == [f"result:{ORDER}"]
    window, = node._EtnyPoXNode__file_windows
    hold, = node.holds
    assert window.size == 0 and window.end == window.at + order_run.unset_limit(8995) and hold.held
    node._EtnyPoXNode__file_windows_upkeep(None)
    assert node._EtnyPoXNode__file_windows == [] and not hold.held


class Looking:
    """A node whose order's result is posted and its pin not recorded, and
    the members' window of its file as the next process takes it up: counted
    as `size` bytes, its result.txt not looked for, the order's folder
    without it. `client` the store's client (Client), `reads` the objects
    asked of the store, `down` whether the store gives no answer; `lines`
    what the log says of result.txt."""

    def __init__(self, agent, monkeypatch, tmp_path, caplog, size):
        monkeypatch.setattr(order_rows, "PIN_WAIT_SECONDS", 0)
        self.client = client = Client()
        self.node, _, _ = bucket_node(agent, monkeypatch, tmp_path, client)
        self.reads, self.down, self.caplog = [], False, caplog
        self.node.storage.cache = SimpleNamespace(contains=lambda cid: False)
        run(self.node)
        self.objects = client.buckets[BUCKET]
        opened, = self.node._EtnyPoXNode__file_windows
        now = int(time.time())
        opened.state[order_run.WINDOW_MEMBER].update(at=now, size=size, end=now + 600)
        self.window = agent.file_window(opened.state, order_run.result_file_pin(opened.pin.path, opened.cid, ORDER), [],
                                        counted=True)
        self.node._EtnyPoXNode__file_windows[:] = [self.window]
        self.path, self.bytes = opened.pin.path, written_by_the_enclave()["result.txt"]
        os.remove(self.path)
        self.node.storage.pins.clear()
        self.node.logger = logging.getLogger("result-window")
        caplog.set_level(logging.INFO)
        store, read = self.node.swift_stream_service, self.node.swift_stream_service.read_object

        def read_object(bucket, name, most, path=None):
            self.reads.append((bucket, name, most))
            if self.down:
                raise ConnectionError("connection refused")
            return read(bucket, name, most, path)
        store.read_object = read_object

    def look(self):
        self.node._EtnyPoXNode__file_windows_upkeep(None)

    @property
    def lines(self):
        return [(r.levelname, r.getMessage()) for r in self.caplog.records if "result.txt" in r.getMessage()]


@pytest.mark.parametrize("counted", [0, None], ids=["counted with no bytes", "counted whole"])
def test_a_result_txt_missing_inside_the_window_is_read_again_from_the_bucket_once_pinned_and_counted(
        agent, monkeypatch, tmp_path, caplog, counted):
    size = len(written_by_the_enclave()["result.txt"])
    p = Looking(agent, monkeypatch, tmp_path, caplog, size if counted is None else counted)
    p.look()
    with open(p.path, "rb") as f:
        assert f.read() == p.bytes
    assert p.reads == [(BUCKET, "result.txt", order_rows.ORDER_DATA_MAX_BYTES)] and p.node.storage.pins == [p.path]
    assert p.lines == [("INFO", f"Order {ORDER}: its result.txt did not stand whole in the order's folder; it is read "
                                f"again from its bucket ({p.window.cid})")]
    assert p.window.size == size == p.window.state[order_run.WINDOW_MEMBER]["size"]
    end = p.window.at + 600 if counted is None else p.window.at + 0.5 + p.window.limit
    assert p.window.end == end == p.window.state[order_run.WINDOW_MEMBER]["end"]
    p.look()
    assert len(p.reads) == 1 and len(p.lines) == 1


def test_a_result_txt_neither_in_the_folder_nor_in_the_bucket_inside_the_window_is_said_once(
        agent, monkeypatch, tmp_path, caplog):
    p = Looking(agent, monkeypatch, tmp_path, caplog, 0)
    del p.objects["result.txt"]
    p.look()
    p.look()
    assert len(p.reads) == 1 and p.node.storage.pins == [] and not os.path.exists(p.path)
    (level, line), = p.lines
    assert level == "WARNING" and line.startswith(f"Order {ORDER}: the node does not hold its result.txt "
                                                  f"({p.window.cid}): its result.txt was not taken (")
    assert line.endswith("; its result is posted and its file is not served")
    assert p.node._EtnyPoXNode__file_windows == [p.window]


def test_a_store_that_gives_no_answer_inside_the_window_is_asked_again_at_the_next_look(
        agent, monkeypatch, tmp_path, caplog):
    p = Looking(agent, monkeypatch, tmp_path, caplog, 0)
    p.down = True
    p.look()
    p.look()
    assert p.lines == [("WARNING", f"Order {ORDER}: its result.txt was not read again (connection refused); next look")]
    assert len(p.reads) == 2 and p.node.storage.pins == []
    p.down = False
    p.look()
    assert len(p.lines) == 2 and p.node.storage.pins == [p.path] and p.window.size == len(p.bytes)


def test_an_error_of_the_store_that_outlasts_its_restarts_is_no_answer_of_the_result_txt_inside_the_window(
        agent, monkeypatch, tmp_path, caplog):
    p = Looking(agent, monkeypatch, tmp_path, caplog, 0)
    p.client.failing[("stat_object", "result.txt")] = "InternalError"
    p.look()
    p.look()
    (level, line), = p.lines
    assert level == "WARNING" and line.startswith(f"Order {ORDER}: its result.txt was not read again (")
    assert "InternalError" in line and line.endswith("); next look")
    assert len(p.reads) == 2 and p.node.storage.pins == [] and not p.window.result_read
    p.client.failing.clear()
    p.look()
    assert p.window.result_read and p.node.storage.pins == [p.path] and p.window.size == len(p.bytes)


def test_a_store_that_takes_connections_and_answers_nothing_holds_a_look_at_the_window_its_bound_and_is_asked_again(
        agent, monkeypatch, tmp_path, caplog, loopback):
    p = Looking(agent, monkeypatch, tmp_path, caplog, 0)
    monkeypatch.setattr(agent, "WINDOW_STORE_SECONDS", 0.3)
    store, silent = p.node.swift_stream_service, Listener(loopback, "hold")
    try:
        p.node.swift_stream_service = store_at(silent.port)
        for looks in (1, 2):
            begun = time.monotonic()
            p.look()
            assert 0.2 < time.monotonic() - begun < 5 and silent.taken >= looks
    finally:
        silent.close()
    (level, line), = p.lines
    assert level == "WARNING" and line.startswith(f"Order {ORDER}: its result.txt was not read again (")
    assert p.node.storage.pins == [] and not p.window.result_read
    p.node.swift_stream_service = store
    p.look()
    assert p.window.result_read and p.node.storage.pins == [p.path] and p.window.size == len(p.bytes)


def test_a_result_txt_that_stands_whole_or_whose_pin_is_recorded_is_not_asked_of_the_bucket(
        agent, monkeypatch, tmp_path, caplog):
    p = Looking(agent, monkeypatch, tmp_path, caplog, 0)
    p.node.storage.cache = SimpleNamespace(contains=lambda cid: True)
    p.look()
    assert p.reads == [] and not p.window.result_read
    p.node.storage.cache = SimpleNamespace(contains=lambda cid: False)
    with open(p.path, "wb") as f:
        f.write(p.bytes)
    p.look()
    assert p.reads == [] and p.lines == [] and p.window.result_read and p.node.storage.pins == [p.path]
    assert p.window.size == len(p.bytes)


def test_a_result_that_names_no_file_holds_nothing(agent, monkeypatch, tmp_path):
    zero = "0x" + "00" * 32
    enclave = {**written_by_the_enclave(), "transaction.call": f"v3:{ORDER}:0:0:{zero}:{zero}:0:{'00' * 32}".encode()}
    node, results = posted_node(agent, monkeypatch, tmp_path, enclave=enclave)
    posted = [text for key, text, *rest in node._EtnyPoXNode__sender.wanted if key == f"result:{ORDER}"]
    assert posted == [f"v3:{enclave['transaction.txt'].decode()}"]
    assert results == [] and node._EtnyPoXNode__file_windows == [] and node.holds == []


def window_at(node, at, end, said=False):
    """An open window of the node's from `at` to `end` (seconds since the
    epoch), its rows counted with the 0 validators of a network that names no
    registry, its hold taken and its pin a stand-in."""
    asks = []
    hold = utils.CollectionHold()
    hold.take()
    window = SimpleNamespace(order=ORDER, at=at, size=1, limit=600, end=end, half=at + (end - at) / 2, hold=hold,
                             pin=SimpleNamespace(ask=lambda node, now: asks.append(now)), unpinned=[], cid="c",
                             code=0, said=said, result_read=True,
                             state={"rows": {"next": 1, "done": end - 600, "validators": 0}})
    node._EtnyPoXNode__file_windows.append(window)
    return window, asks


class PeersKubo:
    """Kubo's API as swarm/peers answers it: an open connection to each
    peer id of `peers`, which a test changes."""

    def __init__(self):
        self.peers = set()
        self.calls = []

    def __call__(self, command, params=None, **kwargs):
        self.calls.append(command)
        assert command == "swarm/peers"
        return {"Peers": [{"Peer": peer, "Addr": "/ip4/192.0.2.1/tcp/4001"} for peer in sorted(self.peers)]}


def peers_storage():
    """A Storage of the suite's own, built without __init__, whose Kubo is a
    PeersKubo; its answer to Storage.connected is the Kubo's."""
    storage = utils.Storage.__new__(utils.Storage)
    storage.logger = logging.getLogger("result-window")
    storage.api_up = True
    storage._api_call = PeersKubo()
    return storage


@pytest.fixture
def upkept(agent, monkeypatch, tmp_path):
    node, results = posted_node(agent, monkeypatch, tmp_path)
    for window in node._EtnyPoXNode__file_windows:
        window.hold.give()
    node._EtnyPoXNode__file_windows.clear()
    node.storage = peers_storage()
    yield node
    for window in node._EtnyPoXNode__file_windows:
        window.hold.give()


def test_a_window_holds_the_collection_until_its_end_and_tries_the_pin_on(upkept):
    now = time.time()
    window, asks = window_at(upkept, now - 100, now + 1000)
    upkept._EtnyPoXNode__file_windows_upkeep([VALIDATOR])
    assert utils.collection_held() and len(asks) == 1 and upkept._EtnyPoXNode__file_windows == [window]
    window.end = now - 1
    upkept._EtnyPoXNode__file_windows_upkeep([VALIDATOR])
    assert upkept._EtnyPoXNode__file_windows == [] and not window.hold.held


def test_one_line_from_half_the_window_where_no_validator_is_connected(upkept, caplog):
    now = time.time()
    early, _ = window_at(upkept, now - 10, now + 1000)
    late, _ = window_at(upkept, now - 1000, now + 100)
    with caplog.at_level(logging.WARNING):
        upkept._EtnyPoXNode__file_windows_upkeep([VALIDATOR])
        upkept._EtnyPoXNode__file_windows_upkeep([VALIDATOR])
    lines = [r.getMessage() for r in caplog.records if "no validator's IPFS node is connected" in r.getMessage()]
    assert lines == [f"Order {ORDER}: half of the members' window of its result's file has passed and no "
                     f"validator's IPFS node is connected (1 named)"]
    assert late.said and not early.said
    assert upkept.storage._api_call.calls == ["swarm/peers"]
    upkept.storage._api_call.peers.add(VALIDATOR.rsplit("/", 1)[1])
    again, _ = window_at(upkept, now - 1000, now + 100)
    upkept._EtnyPoXNode__file_windows_upkeep([VALIDATOR])
    assert not again.said


def test_the_validators_nodes_are_looked_at_every_60_s_while_a_window_is_open(agent, upkept, monkeypatch):
    looks = []
    upkept.storage.reprovide_recent = lambda: looks.append(time.time())
    upkept.storage.sync_chain_peers = lambda addrs: None
    monkeypatch.setattr(agent.config, "ipfs_peer_sync_seconds", 300)
    upkept._EtnyPoXNode__last_ipfs_peer_sync_at = time.time() - 61
    upkept._EtnyPoXNode__maybe_sync_ipfs_peers()
    assert looks == []
    now = time.time()
    window, asks = window_at(upkept, now - 100, now + 1000)
    upkept._EtnyPoXNode__maybe_sync_ipfs_peers()
    assert len(looks) == 1 and len(asks) == 1


@pytest.mark.parametrize("seconds", [0, -1])
def test_with_no_peer_synced_an_open_window_is_looked_after_every_60_s_and_closed_at_its_end(agent, upkept,
                                                                                            monkeypatch, seconds):
    synced = []
    upkept.storage.reprovide_recent = lambda: synced.append("announced")
    upkept.storage.sync_chain_peers = synced.append
    monkeypatch.setattr(agent.config, "ipfs_peer_sync_seconds", seconds)
    now = time.time()
    window, asks = window_at(upkept, now - 100, now + 1000)
    upkept._EtnyPoXNode__last_ipfs_peer_sync_at = now - 61
    upkept._EtnyPoXNode__maybe_sync_ipfs_peers()
    upkept._EtnyPoXNode__maybe_sync_ipfs_peers()
    assert len(asks) == 1 and utils.collection_held()
    window.end = now - 1
    upkept._EtnyPoXNode__last_ipfs_peer_sync_at = now - 61
    upkept._EtnyPoXNode__maybe_sync_ipfs_peers()
    assert upkept._EtnyPoXNode__file_windows == [] and not utils.collection_held() and synced == []


def handle_after(agent, node, replication_only=False):
    """A handle of `node`'s network built after it, its windows those its
    construction binds (__bind_file_windows)."""
    after = object.__new__(agent.EtnyPoXNode)
    after.logger = logging.getLogger("result-window")
    after._EtnyPoXNode__network = node._EtnyPoXNode__network
    after._EtnyPoXNode__network_config = node._EtnyPoXNode__network_config
    after._EtnyPoXNode__replication_only = replication_only
    after._EtnyPoXNode__file_windows = after._EtnyPoXNode__bind_file_windows()
    return after


def test_a_window_open_at_its_handles_end_is_the_next_handles_with_its_pin_and_its_hold_given_back_once(
        agent, monkeypatch, tmp_path):
    """The handle whose order's result is posted ends with the members'
    window of the result's file open and its pin not recorded: Kubo's
    collection stays held off, the network's next handle asks the pin and
    gives the hold back at the window's end, and the collection asked then
    makes its call. A replication-only handle takes up no window."""
    monkeypatch.setattr(agent, "_file_windows", {})
    monkeypatch.setattr(order_rows, "PIN_WAIT_SECONDS", 0)
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, Client())
    monkeypatch.setattr(agent, "CollectionHold", utils.CollectionHold)
    node.storage.cache = SimpleNamespace(contains=lambda cid: False)
    node._EtnyPoXNode__file_windows = node._EtnyPoXNode__bind_file_windows()
    run(node)
    window, = node._EtnyPoXNode__file_windows
    try:
        node.close()
        assert handle_after(agent, node, replication_only=True)._EtnyPoXNode__file_windows == []
        after = handle_after(agent, node)
        assert after._EtnyPoXNode__file_windows == [window]
        asks = []
        after.storage, asked, _ = collecting_storage()
        after.storage.pin_file_deferred = lambda path, name, attempts, delay: asks.append(path)
        after.storage.pinning = lambda cid: False
        after.storage.cache = node.storage.cache
        now = time.time()
        window.at, window.half, window.end = now - 10, now + 500, now + 1000
        # The attempts of the ask the run made are over.
        window.pin.asked_at -= order_rows.PIN_ATTEMPTS * order_rows.PIN_RETRY_SECONDS
        after._EtnyPoXNode__file_windows_upkeep(None)
        assert asks == [window.pin.path] == node.storage.pins
        assert utils.collection_held() and after.storage.collect_garbage() is False and asked == []
        window.at, window.end = now - 1000, now - 1
        after._EtnyPoXNode__file_windows_upkeep(None)
        assert after._EtnyPoXNode__file_windows == [] and not utils.collection_held()
        assert after.storage.collect_garbage() is True and asked[-1][0] == "repo/gc"
    finally:
        window.hold.give()


def test_the_next_order_begins_inside_the_window(agent, monkeypatch, tmp_path):
    """The first order's window holds Kubo's collection of the process (the
    agent's own CollectionHold); the task slot is free and the next order
    is run and posted while it stands."""
    (tmp_path / "first").mkdir()
    (tmp_path / "next").mkdir()
    node, results = posted_node(agent, monkeypatch, tmp_path / "first")
    monkeypatch.setattr(agent, "CollectionHold", utils.CollectionHold)
    try:
        window, = node._EtnyPoXNode__file_windows
        window.hold = utils.CollectionHold()
        window.hold.take()
        assert utils.collection_held() and agent.get_task_running_on() is None
        second, second_results = posted_node(agent, monkeypatch, tmp_path / "next")
        assert taken(second, second_results, written_by_the_enclave()) and utils.collection_held()
        assert len(second._EtnyPoXNode__file_windows) == 1 and node._EtnyPoXNode__file_windows == [window]
    finally:
        window.hold.give()
