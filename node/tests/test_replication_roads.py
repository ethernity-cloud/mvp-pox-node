"""The roads into the pin cache hand Kubo, and the cache, a string only as a
CID in canonical text, and the cleanup (__clear_ipfs_cache) removes only
what the cache names after Kubo took its unpin: the replication of protocol
results and ESR state, and of the latest CAS session bodies, pins and
records a token
only where it passes canonical_cid; a pin asked of a Storage
with no IPFS connection is not
recorded; an entry whose unpin made no call keeps its files and its entry
until a pass where Kubo answers; a cache file's keys that are no canonical
CIDs are dropped at its load, and neither Kubo nor Storage.rm is asked for
them. Driven on EtnyPoXNode and Storage objects built without __init__,
over a stand-in Kubo; every case compares the whole temporary directory
before and after."""
import contextlib
import importlib.util
import json
import logging
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import order_rows
import utils
from utils import Cache, ListCacheWithTimestamp, Storage

NODE = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("replication-roads")
# 46 characters that begin Qm and are no CID in canonical text.
TOKEN = "Qm" + "0" * 44
CID = utils.unixfs_cid(b"an object a request names")
OLD_CID = utils.unixfs_cid(b"an object recorded eight days ago")
POX = "0x" + "5A" * 20
CLIENT = "0x" + "22" * 20
ENCLAVE = "0x" + "33" * 20
KEY = b"\x01" * 32
# The agent's state files, compared apart from the tree.
CACHES = "caches"
DAY = 86400


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def layout(tmp_path):
    """The base path tmp_path/repo/node/bloxberg_testnet with an order's
    folder, the pending pins directory and an entry named TOKEN;
    tmp_path/CACHES for the agent's state files. Returns the base path."""
    base = tmp_path / "repo" / "node" / "bloxberg_testnet"
    (base / "orders" / "12").mkdir(parents=True)
    (base / "orders" / "12" / "placed_at").write_text("1")
    (base / "pending_pins").mkdir()
    (base / TOKEN).write_text("an entry of the token's name")
    (tmp_path / CACHES).mkdir()
    return base


def snapshot(root):
    """{relative path: (kind, bytes of a regular file, its mtime in ns)} of
    everything under `root` but CACHES, no link followed."""
    found = {}
    for directory, dirs, files in os.walk(root):
        if os.path.relpath(directory, root).split(os.sep)[0] == CACHES:
            continue
        for name in dirs + files:
            path = os.path.join(directory, name)
            relative = os.path.relpath(path, root)
            if relative == CACHES:
                continue
            status = os.lstat(path)
            regular = stat.S_ISREG(status.st_mode)
            found[relative] = (stat.S_IFMT(status.st_mode), Path(path).read_bytes() if regular else None,
                               status.st_mtime_ns if regular else None)
    return found


class Streamed:
    """Kubo's streamed answer of a pin: its progress, then the pin, or the
    error `failed`."""

    def __init__(self, cid, failed=None):
        self.lines = [b'{"Progress": 1}', json.dumps(
            {"Pins": [cid]} if failed is None else {"Type": "error", "Message": failed}).encode()]

    def iter_lines(self):
        return iter(self.lines)

    def close(self):
        pass


class Kubo:
    """A stand-in for Kubo's API (Storage._api_call): each call is recorded
    as (command, arg), the list of the recursive pins with no arg; an
    argument it does not pin answers an error. `stated` is the size a root
    states where it is not 1,000 bytes, and the CIDs of `unserved` are those
    nobody serves, whose root and whose pin fail."""

    def __init__(self, pinned=()):
        self.calls = []
        self.pinned = set(pinned)
        self.stated = {}
        self.unserved = set()

    def __call__(self, command, params=None, stream=False, **kwargs):
        arg = (params or {}).get("arg")
        self.calls.append((command, arg))
        if command == "pin/ls" and arg is None:
            return {"Keys": {cid: {"Type": "recursive"} for cid in self.pinned}}
        if command == "files/stat":
            cid = arg[len("/ipfs/"):]
            if cid in self.unserved:
                raise Exception(f"IPFS API error: files/stat 500 - {cid}: context deadline exceeded")
            return {"Type": "file", "Size": self.stated.get(cid, 1000)}
        if command == "pin/add" and arg in self.unserved:
            raise Exception(f"IPFS API error: pin/add 500 - {arg}: context deadline exceeded")
        if command == "pin/add" and stream:
            self.pinned.add(arg)
            return Streamed(arg)
        if command == "pin/ls":
            if arg in self.pinned:
                return {"Keys": {arg: {"Type": "recursive"}}}
            raise Exception(f"IPFS API error: pin/ls 500 - path {arg!r} is not pinned")
        if command == "pin/add":
            if not utils.canonical_cid(arg):
                raise Exception(f"IPFS API error: pin/add 500 - invalid path {arg!r}: not pinned")
            self.pinned.add(arg)
            return {"Pins": [arg]}
        if command == "pin/rm":
            if arg not in self.pinned:
                raise Exception(f"IPFS API error: pin/rm 500 - {arg!r} not pinned or pinned indirectly")
            self.pinned.discard(arg)
            return {"Pins": [arg]}
        raise AssertionError(f"no stand-in for {command}")

    def args(self):
        return [arg for _, arg in self.calls]


class Chain:
    """One order on the PoX, whose result names `token`, as the PoX's caller
    counts it and the handle's client (pox_client.PoxClient) reads its
    result, its approval and the parameter set in force then (`params`, None
    for none); the orders whose result was read in `read`."""

    def __init__(self, token):
        self.token = token
        self.read = []
        self.params = None

    def view(self, name, *args, block):
        assert name == "orderApprovedAt" and block == 100
        return 1_700_000_000 + args[0]

    def parameters_in_force(self, t, block):
        assert block == 100
        return self.params(t) if callable(self.params) else self.params

    def caller(self, **kwargs):
        return self

    def _getOrdersCount(self):
        return 1

    def header(self):
        return SimpleNamespace(number=100)

    def order_result(self, order_id, at):
        self.read.append((order_id, at))
        return f"v3:0xdead:{self.token}"


def cas_session_registry_of(token):
    """(SessionRegistry, w3): one session registered, whose latest body is
    `token`; its record's strings are bytes, as CAS_SESSION_REGISTRY_ABI
    reads them."""
    record = (b"\x01" * 32, CLIENT, b"session-a", 1, token.encode(), b"", 0, 0, True)
    functions = SimpleNamespace(record=lambda session_hash: SimpleNamespace(call=lambda: record),
                                latest=lambda name: SimpleNamespace(call=lambda: b"\x01" * 32))
    registry = SimpleNamespace(address="0x" + "44" * 20, functions=functions)
    w3 = SimpleNamespace(eth=SimpleNamespace(block_number=100, get_logs=lambda query: [{"topics": [b"t", b"\x01" * 32]}]),
                         keccak=lambda text: b"\x02" * 32)
    return registry, w3


def esr_of(token):
    """(Enclave State Registry, w3): a registry whose StateCommitted logs
    name one (enclave, key), whose state is version 1 of the pointer of
    `token`, one of no kind where it is no CID."""
    kind, digest = order_rows.cid_pointer(token) or (0, bytes(32))
    state = SimpleNamespace(kind=kind, digest=digest, version=1, committedBlock=90)
    functions = SimpleNamespace(getState=lambda enclave, key: SimpleNamespace(call=lambda: state))
    committed = SimpleNamespace(get_logs=lambda from_block, to_block: [
        {"args": {"enclave": ENCLAVE, "key": KEY, "version": 1}, "blockNumber": 90}])
    registry = SimpleNamespace(address="0x" + "44" * 20, functions=functions,
                               events=SimpleNamespace(StateCommitted=lambda: committed))
    return registry, SimpleNamespace(eth=SimpleNamespace(block_number=100))


def storage_on(base, cache, kubo, connected):
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.target = str(base)
    s.download_directories = (str(base), str(base.parent))
    s.cache = cache
    s.api_up = connected
    s.client_connect_url = "/ip4/10.0.0.1/tcp/5001/http"
    s.gateway = None
    s._api_call = kubo
    s._ensure_provider_path = lambda suspect=False: None
    s.connect = lambda attempts=3, restart=True: False
    s.removed = []
    rm = s.rm

    def recorded_rm(cid):
        s.removed.append(cid)
        return rm(cid)

    s.rm = recorded_rm
    return s


def node_on(agent, monkeypatch, tmp_path, base, chain, connected=True, kubo=None, mirror=False):
    """(node, kubo): an EtnyPoXNode of network bloxberg_testnet on the base
    path `base` and the PoX `chain`, its Storage on the stand-in `kubo`, its
    pin cache and esr_progress under tmp_path/CACHES; no trustedzone to keep,
    no ESR or SessionRegistry unless a road sets one; the disk free; the
    process a mirror's where `mirror`, whose image registry has no
    registration."""
    kubo = kubo or Kubo()
    cache = ListCacheWithTimestamp(10_000, tmp_path / CACHES / "ipfs_cache.txt", LOGGER)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    node._EtnyPoXNode__etny = node._EtnyPoXNode__pox_client = chain
    node._EtnyPoXNode__esr = None
    node._EtnyPoXNode__cas_session_registry = None
    node._EtnyPoXNode__cas_sessreg_last_block = 0
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", rpc_delay=0, logs_chunk_blocks=1000,
                                                        contract_address=POX)
    node._EtnyPoXNode__trustedzones = {}
    node._EtnyPoXNode__replication_only = False
    node.cache_config = SimpleNamespace(base_path=base)
    node.esr_progress = Cache(10_000, str(tmp_path / CACHES / "esr_progress.json"))
    node.ipfs_cache = cache
    node.storage = storage_on(base, cache, kubo, connected)
    # Every string handed to the bookkept pin or to Storage's pin calls.
    node.asked = []
    for owner, name in ((node, "_EtnyPoXNode__repl_pin"), (node.storage, "is_pinned"), (node.storage, "pin_add")):
        def recorded(cid, *args, call=getattr(owner, name), **kwargs):
            node.asked.append(cid)
            return call(cid, *args, **kwargs)
        setattr(owner, name, recorded)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 1000))
    monkeypatch.setattr(agent, "collect_garbage", lambda storage, logger: None)
    monkeypatch.setattr(agent, "_registered_image_gc", {"at": 0, "due": False})
    node._EtnyPoXNode__replicate_registered_images = lambda: None
    for name, value in (("replication_only", mirror), ("esr_min_free_storage_gb", 10),
                        ("ipfs_pin_retention_days_default", 7),
                        ("image_tree_retention_days_default", 2),
                        ("esr_result_scan_orders", 200), ("esr_pin_max_attempts", 10),
                        ("esr_pin_attempts_per_cycle", 2)):
        monkeypatch.setattr(agent.config, name, value, raising=False)
    return node, kubo


def replicate(node, road, token):
    """Runs the replication road `road` once, its source naming `token`."""
    if road == "protocol result":
        node._EtnyPoXNode__replicate_protocol_results()
    elif road == "CAS session body":
        node._EtnyPoXNode__cas_session_registry, node._EtnyPoXNode__w3 = cas_session_registry_of(token)
        node._EtnyPoXNode__replicate_cas_session_registry()
    elif road == "ESR state":
        node._EtnyPoXNode__esr, node._EtnyPoXNode__w3 = esr_of(token)
        node._EtnyPoXNode__replicate_esr_state()
        node._EtnyPoXNode__esr = None


ROADS = ["protocol result", "CAS session body", "ESR state"]
# The roads that record what they pin in the pin cache: every one.
RECORDING = ROADS


def clean_up(agent, monkeypatch, node, days=0):
    """Runs the cleanup pass `days` days from now."""
    real = time.time
    monkeypatch.setattr(agent, "time", SimpleNamespace(time=lambda: real() + days * DAY, sleep=lambda seconds: None,
                                                       monotonic=time.monotonic))
    node._EtnyPoXNode__clear_ipfs_cache()
    monkeypatch.setattr(agent, "time", time)


def cache_file(tmp_path):
    with open(tmp_path / CACHES / "ipfs_cache.txt", encoding="utf-8") as f:
        return json.load(f)


@pytest.mark.parametrize("road", ROADS)
def test_a_token_that_only_looks_like_a_cid_reaches_neither_kubo_nor_the_cache_and_the_cleanup_removes_nothing(
        agent, monkeypatch, tmp_path, road):
    base = layout(tmp_path)
    before = snapshot(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(TOKEN))
    replicate(node, road, TOKEN)
    assert TOKEN not in node.asked and TOKEN not in kubo.args() and kubo.calls == []
    assert not node.ipfs_cache.contains(TOKEN) and TOKEN not in cache_file(tmp_path)
    clean_up(agent, monkeypatch, node, days=8)
    assert kubo.calls == [] and node.storage.removed == []
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("road", RECORDING)
def test_a_canonical_cid_of_each_road_is_pinned_and_recorded(agent, monkeypatch, tmp_path, road):
    base = layout(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID))
    replicate(node, road, CID)
    assert ("pin/add", CID) in kubo.calls and node.ipfs_cache.contains(CID)


def test_the_mirror_pins_the_result_of_each_order_that_holds_one_and_reads_each_once(agent, monkeypatch, tmp_path):
    """Four orders: one whose result names a file, one with no result yet,
    one the node closed with a text that names none, one whose log the RPC
    gives no answer for; the next round reads the second and the fourth
    alone."""
    base = layout(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID))
    chain = node._EtnyPoXNode__etny
    results = {0: f"v3:0xdead:{CID}", 1: None, 2: "v3:Order 2: Task execution failed", 3: ConnectionError("no answer")}

    def order_result(order_id, at):
        chain.read.append(order_id)
        if isinstance(results[order_id], Exception):
            raise results[order_id]
        return results[order_id]
    chain._getOrdersCount, chain.order_result = lambda: 4, order_result
    # Not every result was read: what the road names is not known whole.
    assert node._EtnyPoXNode__replicate_protocol_results() is None
    assert chain.read == [3, 2, 1, 0] and ("pin/add", CID) in kubo.calls
    chain.read.clear()
    results.update({1: f"v3:0xbeef:{OLD_CID}", 3: "v3:Order 3: Task execution failed"})
    assert node._EtnyPoXNode__replicate_protocol_results() == {CID, OLD_CID}
    assert chain.read == [3, 1] and {CID, OLD_CID} <= set(node.ipfs_cache.get_values)
    # The newest two orders alone: the results of the older ones are kept no
    # more.
    monkeypatch.setattr(agent.config, "esr_result_scan_orders", 2)
    assert node._EtnyPoXNode__replicate_protocol_results() == set()
    assert node.esr_progress.get("results_read") == {"pox": POX.lower(), "orders": {"2": None, "3": None}}


def test_what_was_read_of_a_result_is_read_by_no_later_start_and_a_result_that_failed_alone_is(agent, monkeypatch,
                                                                                                 tmp_path):
    """Each start makes its handle and its caches of the files anew; the
    results of another PoX's orders are of none of this one's."""
    base = layout(tmp_path)
    results = {0: f"v3:0xdead:{CID}", 1: None, 2: "v3:Order 2: Task execution failed", 3: ConnectionError("no answer")}

    def started():
        node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID))
        chain = node._EtnyPoXNode__etny

        def order_result(order_id, at):
            chain.read.append(order_id)
            if isinstance(results[order_id], Exception):
                raise results[order_id]
            return results[order_id]
        chain._getOrdersCount, chain.order_result = lambda: 4, order_result
        chain.params = lambda t: SimpleNamespace(fileMaxBytes=t - 1_700_000_000 + 5_000)
        return node, chain
    node, chain = started()
    assert node._EtnyPoXNode__replicate_protocol_results() is None and chain.read == [3, 2, 1, 0]
    assert node.esr_progress.get("results_read") == {"pox": POX.lower(), "orders": {"2": None, "0": [CID, 5_000]}}
    results[3] = f"v3:0xbeef:{OLD_CID}"
    node, chain = started()
    assert node._EtnyPoXNode__replicate_protocol_results() == {CID, OLD_CID} and chain.read == [3, 1]
    node, chain = started()
    assert node._EtnyPoXNode__replicate_protocol_results() == {CID, OLD_CID} and chain.read == [1]
    node, chain = started()
    node._EtnyPoXNode__network_config.contract_address = "0x" + "77" * 20
    assert node._EtnyPoXNode__replicate_protocol_results() == {CID, OLD_CID} and chain.read == [3, 2, 1, 0]
    assert node.esr_progress.get("results_read")["pox"] == "0x" + "77" * 20


def test_a_result_that_is_no_text_names_no_file_and_is_read_once(agent, monkeypatch, tmp_path):
    """Order 7's result holds a byte of no encoding after a CID, order 6's
    names a file, each read by the release's client of a chain: the newest
    results are known whole, and neither is read again."""
    import test_request_strings as strings
    chain = strings.result_chain(logs=0)
    chain.answer(strings.POX, "orderResultAt", {"at": 1_800_000_000, "blockNumber": 970})
    chain.emit(strings.POX, "OrderResult", 970, orderId=7, result=b"v3:0xbeef:" + OLD_CID.encode() + b"\xff")
    chain.emit(strings.POX, "OrderResult", 970, orderId=6, result=f"v3:0xdead:{CID}")
    client = strings.client_on(chain)
    node, kubo = node_on(agent, monkeypatch, tmp_path, layout(tmp_path), Chain(CID))
    monkeypatch.setattr(agent.config, "esr_result_scan_orders", 2)
    double = node._EtnyPoXNode__etny
    double._getOrdersCount, double.order_result = lambda: 8, lambda order_id, at: client.order_result(order_id, 1000)
    for _ in range(2):
        assert node._EtnyPoXNode__replicate_protocol_results() == {CID}
    assert node.esr_progress.get("results_read")["orders"]["7"] is None and len(strings.log_queries(chain)) == 2
    assert ("pin/add", CID) in kubo.calls and ("pin/add", OLD_CID) not in kubo.calls


def test_a_handle_that_reads_no_order_replicates_no_result_and_asks_the_chain_nothing(agent, monkeypatch, tmp_path):
    node, kubo = node_on(agent, monkeypatch, tmp_path, layout(tmp_path), Chain(CID))
    chain, node._EtnyPoXNode__pox_client = node._EtnyPoXNode__pox_client, None
    chain._getOrdersCount = None
    assert node._EtnyPoXNode__replicate_protocol_results() == set() and kubo.calls == [] and chain.read == []


@pytest.mark.parametrize("road", ROADS)
def test_a_pin_asked_with_no_ipfs_connection_is_not_recorded(agent, monkeypatch, tmp_path, road):
    base = layout(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), connected=False)
    replicate(node, road, CID)
    assert kubo.calls == []
    assert not node.ipfs_cache.contains(CID) and cache_file(tmp_path) == {}


def test_an_entry_whose_unpin_made_no_call_keeps_its_files_and_its_entry_until_a_pass_where_kubo_answers(
        agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    (base / OLD_CID).write_text("fetched eight days ago")
    before = snapshot(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), connected=False, kubo=Kubo(pinned=[OLD_CID]))
    node.ipfs_cache.add(OLD_CID)
    clean_up(agent, monkeypatch, node, days=8)
    assert kubo.calls == [] and node.storage.removed == []
    assert node.ipfs_cache.contains(OLD_CID) and snapshot(tmp_path) == before
    node.storage.api_up = True
    clean_up(agent, monkeypatch, node, days=8)
    assert kubo.calls == [("pin/rm", OLD_CID)] and node.storage.removed == [OLD_CID]
    assert not node.ipfs_cache.contains(OLD_CID)
    assert snapshot(tmp_path) == {path: entry for path, entry in before.items()
                                  if path != os.path.join("repo", "node", "bloxberg_testnet", OLD_CID)}


@pytest.mark.parametrize("form", ["list", "dict"])
def test_a_cache_files_keys_that_are_no_canonical_cids_are_dropped_and_neither_kubo_nor_rm_is_asked_for_them(
        agent, monkeypatch, tmp_path, form):
    base = layout(tmp_path)
    (base / OLD_CID).write_text("fetched eight days ago")
    before = snapshot(tmp_path)
    names = [TOKEN, f"{CID}/docker", CID.upper(), f"{CID} ", "orders", OLD_CID]
    path = tmp_path / CACHES / "ipfs_cache.txt"
    if form == "list":
        path.write_text(json.dumps(names), encoding="utf-8")
    else:
        path.write_text(json.dumps({name: {"timestamp": time.time() - 8 * DAY} for name in names}), encoding="utf-8")
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), kubo=Kubo(pinned=[OLD_CID]))
    assert node.ipfs_cache.get_values == [OLD_CID] and list(cache_file(tmp_path)) == [OLD_CID]
    clean_up(agent, monkeypatch, node, days=8)
    assert kubo.calls == [("pin/rm", OLD_CID)] and node.storage.removed == [OLD_CID]
    assert snapshot(tmp_path) == {path: entry for path, entry in before.items()
                                  if path != os.path.join("repo", "node", "bloxberg_testnet", OLD_CID)}


def cache_writes(monkeypatch, tmp_path):
    """The contents written as the pin cache's file through
    utils.write_beside after the call, each written as well."""
    writes, write_beside, path = [], utils.write_beside, os.fspath(tmp_path / CACHES / "ipfs_cache.txt")

    def recorded(target, text, sync=True):
        if os.fspath(target) == path:
            writes.append(json.loads(text))
        return write_beside(target, text, sync=sync)

    monkeypatch.setattr(utils, "write_beside", recorded)
    return writes


def test_a_cleanup_pass_writes_its_removals_to_the_pin_caches_file_once(agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    old = [utils.unixfs_cid(f"an object fetched eight days ago, {i}".encode()) for i in range(5)]
    for cid in old:
        (base / cid).write_text("fetched")
    (tmp_path / CACHES / "ipfs_cache.txt").write_text(
        json.dumps({cid: {"timestamp": time.time()} for cid in old + [CID]}), encoding="utf-8")
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), kubo=Kubo(pinned=old + [CID]))
    writes = cache_writes(monkeypatch, tmp_path)
    clean_up(agent, monkeypatch, node, days=8)
    assert sorted(node.storage.removed) == sorted(old + [CID])
    assert writes == [{}] and cache_file(tmp_path) == {}


class RoundEnded(BaseException):
    """Raised by the stand-in of time.sleep at the replication loop's sleep
    of its interval: the round is over."""


def one_round(agent, monkeypatch, node):
    """Runs one round of run_esr_replication_loop, ended at the sleep of its
    interval."""
    interval = float(getattr(agent.config, "esr_replication_interval_seconds", 300))

    def sleep(seconds):
        if seconds == interval:
            raise RoundEnded

    monkeypatch.setattr(agent, "time", SimpleNamespace(time=time.time, sleep=sleep, monotonic=time.monotonic))
    with pytest.raises(RoundEnded):
        node.run_esr_replication_loop()
    monkeypatch.setattr(agent, "time", time)


def test_a_replication_round_writes_its_records_to_the_pin_caches_file_once(agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), mirror=True)
    writes = cache_writes(monkeypatch, tmp_path)
    one_round(agent, monkeypatch, node)
    assert node.asked.count(CID) >= 2 and ("pin/add", CID) in kubo.calls
    assert [list(content) for content in writes] == [[CID]]


class EndingKubo(Kubo):
    """Kubo's stand-in that runs `on_ask` once, at the first pin/ls or
    pin/add of a CID it is asked, before it answers."""

    def __init__(self, pinned=(), on_ask=None):
        super().__init__(pinned)
        self.on_ask = on_ask

    def __call__(self, command, params=None, **kwargs):
        if self.on_ask is not None and command in ("pin/ls", "pin/add") and (params or {}).get("arg") is not None:
            on_ask, self.on_ask = self.on_ask, None
            on_ask()
        return super().__call__(command, params, **kwargs)


@pytest.mark.parametrize("road", RECORDING)
def test_a_fetch_that_ends_while_a_road_holds_its_cid_leaves_the_pin_the_road_records(
        agent, monkeypatch, tmp_path, road):
    """A fetch of the CID pinned it (its `made`) and ends without the content
    while the road asks Kubo about it, or, for the states, whose road reads
    the list of Kubo's pins and asks nothing of a CID among them, after it:
    the release, left to the road's hold, finds the CID the road recorded and
    removes no pin."""
    base = layout(tmp_path)
    fetch = contextlib.ExitStack()
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID),
                         kubo=EndingKubo(pinned=[CID], on_ask=fetch.close))
    fetch.enter_context(node.storage.fetch_of(CID)).add(CID)
    replicate(node, road, CID)
    fetch.close()
    assert (kubo.on_ask is None) == (road != "ESR state")
    assert ("pin/rm", CID) not in kubo.calls and CID in kubo.pinned
    assert node.ipfs_cache.contains(CID)


def test_a_cas_session_body_that_is_no_longer_the_latest_ages_out_and_the_latest_stays(
        agent, monkeypatch, tmp_path):
    """The latest body is recorded at each round, so its entry stays young;
    a body the road does not pin again keeps the time of its last record and the
    cleanup unpins it after the retention."""
    base = layout(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID))
    replicate(node, "CAS session body", CID)
    assert node.ipfs_cache.contains(CID)
    node.ipfs_cache.mem[CID]["timestamp"] -= 8 * DAY
    node._EtnyPoXNode__cas_sessreg_last_block = 0
    replicate(node, "CAS session body", CID)
    assert time.time() - node.ipfs_cache.get_timestamp(CID) < DAY
    node.ipfs_cache.mem[CID]["timestamp"] -= 8 * DAY
    clean_up(agent, monkeypatch, node)
    assert not node.ipfs_cache.contains(CID) and ("pin/rm", CID) in kubo.calls


def test_a_round_whose_storage_is_not_connected_connects_again_once_without_a_restart(
        agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), connected=False, mirror=True)
    asked = []
    node.storage.connect = lambda attempts=3, restart=True: asked.append((attempts, restart)) or True
    one_round(agent, monkeypatch, node)
    assert asked == [(1, False)] and node.storage.api_up
    assert ("pin/add", CID) in kubo.calls and node.ipfs_cache.contains(CID)


def test_a_round_that_stays_without_a_connection_asks_kubo_nothing_and_says_so_once(
        agent, monkeypatch, tmp_path, caplog):
    base = layout(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), connected=False, mirror=True)
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    one_round(agent, monkeypatch, node)
    assert kubo.calls == [] and node.asked == [] and not node.ipfs_cache.contains(CID)
    assert [record.getMessage() for record in caplog.records if record.name == LOGGER.name] == [
        "[esr-replication] no IPFS connection; this round asks Kubo nothing"]


@pytest.mark.parametrize("connected", [True, False], ids=["Kubo answers the pin", "no IPFS connection"])
def test_the_cleanup_refreshes_a_kept_entry_only_once_kubo_answered_its_pin(agent, monkeypatch, tmp_path, connected):
    """A hash to keep (the latest trustedzone's image) is pinned and its
    entry refreshed where pin_add answered True; where no call was made, the
    entry keeps its time."""
    base = layout(tmp_path)
    recorded = time.time() - 8 * DAY
    (tmp_path / CACHES / "ipfs_cache.txt").write_text(json.dumps({CID: {"timestamp": recorded}}), encoding="utf-8")
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), connected=connected)
    node._EtnyPoXNode__trustedzones = {"etny-pynithy-testnet": "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (CID, OLD_CID)
    clean_up(agent, monkeypatch, node, days=0)
    assert node.ipfs_cache.contains(CID) and node.storage.removed == []
    if connected:
        assert kubo.calls == [("pin/add", CID)] and node.ipfs_cache.get_timestamp(CID) > recorded + 7 * DAY
    else:
        assert kubo.calls == [] and node.ipfs_cache.get_timestamp(CID) == recorded


def test_a_kept_hashs_pin_that_raises_is_logged_and_the_pass_goes_on_to_the_next_entry(
        agent, monkeypatch, tmp_path, caplog):
    """The kept hash comes first in the cache; its pin/add raises (a pin
    that waits behind a collection past IPFS_TIMEOUT); the expired entry
    after it is still unpinned and removed."""
    base = layout(tmp_path)
    recorded = time.time() - 8 * DAY
    (tmp_path / CACHES / "ipfs_cache.txt").write_text(
        json.dumps({CID: {"timestamp": recorded}, OLD_CID: {"timestamp": recorded}}), encoding="utf-8")
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID))
    kubo.pinned.add(OLD_CID)
    node._EtnyPoXNode__trustedzones = {"etny-pynithy-testnet": "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (CID, CID)
    answer = node.storage._api_call

    def timing_out(command, params=None, **kwargs):
        if command == "pin/add":
            kubo.calls.append((command, (params or {}).get("arg")))
            raise Exception("IPFS API error: pin/add read timed out")
        return answer(command, params=params, **kwargs)

    node.storage._api_call = timing_out
    clean_up(agent, monkeypatch, node, days=0)
    assert kubo.calls == [("pin/add", CID), ("pin/rm", OLD_CID)]
    assert node.ipfs_cache.get_values == [CID] and node.ipfs_cache.get_timestamp(CID) == recorded
    assert any("a hash to keep, failed" in record.getMessage() for record in caplog.records)


def test_what_a_cleanup_pass_removes_is_not_removed_again_at_the_next_start(agent, monkeypatch, tmp_path, caplog):
    """Two expired entries whose files stand under the base path, the
    working directory another network's base path. The processing handle's
    pass removes them; the replication handle of the same network, which
    holds the same pin cache object, records a CID after it. The next start
    loads the file again and its pass removes nothing."""
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    base = layout(tmp_path)
    (base.parent / "polygon_amoy").mkdir()
    monkeypatch.chdir(base.parent / "polygon_amoy")
    expired = [CID, OLD_CID]
    recorded = time.time() - 8 * DAY
    path = tmp_path / CACHES / "ipfs_cache.txt"
    path.write_text(json.dumps({cid: {"timestamp": recorded} for cid in expired}), encoding="utf-8")
    for cid in expired:
        (base / cid).write_bytes(b"a fetched file")

    def start():
        node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), kubo=Kubo(pinned=expired))
        node.ipfs_cache = node.storage.cache = ListCacheWithTimestamp.shared(10_000, path, LOGGER)
        replication = ListCacheWithTimestamp.shared(10_000, path, LOGGER)
        return node, kubo, replication

    node, kubo, replication = start()
    clean_up(agent, monkeypatch, node)
    replication.add(utils.unixfs_cid(b"a result the replication records"))
    assert [record.getMessage() for record in caplog.records if "IPFS cleanup removed" in record.getMessage()] == [
        "IPFS cleanup removed 2 expired pin(s) (retention 168h)"]
    assert not any((base / cid).exists() for cid in expired) and not set(expired) & set(cache_file(tmp_path))
    caplog.clear()
    monkeypatch.setattr(utils, "_shared_pin_caches", {})
    node, kubo, replication = start()
    clean_up(agent, monkeypatch, node)
    assert [record.getMessage() for record in caplog.records if "IPFS cleanup removed" in record.getMessage()] == []
    assert kubo.calls == []


def test_an_esr_pin_asked_with_no_ipfs_connection_counts_no_attempt(agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), connected=False)
    node.esr_progress.add("pin_attempts", {OLD_CID: 3})
    replicate(node, "ESR state", CID)
    assert kubo.calls == [] and node.esr_progress.get("pin_attempts") == {OLD_CID: 3}
    node.esr_progress.add("pin_attempts", {CID: 2})
    replicate(node, "ESR state", CID)
    assert node.esr_progress.get("pin_attempts") == {CID: 2}


def test_an_entry_whose_timestamp_is_a_text_ages_from_the_load_and_the_cleanup_takes_it_then(
        agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    (base / OLD_CID).write_text("fetched")
    (tmp_path / CACHES / "ipfs_cache.txt").write_text(json.dumps({OLD_CID: {"timestamp": "yesterday"}}),
                                                      encoding="utf-8")
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID), kubo=Kubo(pinned=[OLD_CID]))
    clean_up(agent, monkeypatch, node, days=6)
    assert kubo.calls == [] and node.ipfs_cache.contains(OLD_CID)
    clean_up(agent, monkeypatch, node, days=8)
    assert kubo.calls == [("pin/rm", OLD_CID)] and node.storage.removed == [OLD_CID]
    assert not node.ipfs_cache.contains(OLD_CID) and not (base / OLD_CID).exists()


def test_the_cleanup_drops_an_entry_that_is_no_canonical_cid_with_no_call_for_it(agent, monkeypatch, tmp_path, caplog):
    base = layout(tmp_path)
    before = snapshot(tmp_path)
    node, kubo = node_on(agent, monkeypatch, tmp_path, base, Chain(CID))
    # Put in the cache's memory past add and the load, which take no such entry.
    node.ipfs_cache.mem[TOKEN] = {"timestamp": time.time() - 8 * DAY}
    clean_up(agent, monkeypatch, node, days=8)
    assert kubo.calls == [] and node.storage.removed == [] and not node.ipfs_cache.contains(TOKEN)
    assert f"Dropping {TOKEN!r} from the pin cache: not a CID in canonical text" in caplog.text
    assert snapshot(tmp_path) == before
