"""An ESR record hands its CID to Kubo, and names an object after it, only as
a CID in canonical text: the log scan reads getState by its outputs' names
and takes the CID of its pointer, and a record whose pointer is of no kind of
session-rows.json pointerKinds is set aside, with one log line. Driven on
EtnyPoXNode and Storage objects built without
__init__ and on the chain stand-in."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

import order_rows
import pox20
import utils
from chain_stand_in import Chain, abi_of
from litvm_spec import spec_json
from utils import Storage

NODE = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("rows-and-records")
BLOB = b"the ciphertext of the next row"
GOOD = utils.unixfs_cid(BLOB)
ENCLAVE = "0x" + "33" * 20
REGISTRY = "0x" + "e5" * 20
KEYS = (b"\x01" * 32, b"\x02" * 32)


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Kubo:
    """Kubo's API stand-in: records (command, arg); pin/ls answers pinned for
    GOOD and an error quoting the argument for any other."""

    def __init__(self):
        self.calls = []

    def __call__(self, command, params=None, **kwargs):
        arg = (params or {}).get("arg")
        self.calls.append((command, arg))
        if command == "pin/ls" and arg == GOOD:
            return {"Keys": {GOOD: {"Type": "recursive"}}}
        raise Exception(f"IPFS API error: {command} 500 - path {arg!r} is not pinned")


class Cache:
    def __init__(self, held=()):
        self.held = set(held)

    def contains(self, cid):
        return cid in self.held

    def add(self, cid):
        self.held.add(cid)


def node_on(agent, monkeypatch, tmp_path):
    """(node, kubo): a node on the base path tmp_path/base holding GOOD's
    bytes, which its Storage's cache names; the working directory the base
    path."""
    base = tmp_path / "base"
    base.mkdir()
    (base / GOOD).write_bytes(BLOB)
    kubo = Kubo()
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.target = str(base)
    s.api_up = True
    s.cache = Cache([GOOD])
    s._api_call = kubo
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    node.storage = s
    node.cache_config = SimpleNamespace(base_path=base)
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", rpc_delay=0, logs_chunk_blocks=1000)
    monkeypatch.setattr(agent.config, "esr_scan_lookback_blocks", 1000, raising=False)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 1000))
    monkeypatch.chdir(base)
    return node, kubo


def registry_of(node, tmp_path, states):
    """The node on a chain whose Enclave State Registry holds `states`
    ({key: (kind, digest, version)}) of ENCLAVE, each logged in a
    StateCommitted."""
    chain = Chain(head=100)
    chain.deploy(REGISTRY, "esr")
    chain.answer(REGISTRY, "getState", lambda args, block: dict(
        zip(("kind", "digest", "version"), states[args[1]]), committedBlock=90))
    for key, (kind, digest, version) in states.items():
        chain.emit(REGISTRY, "StateCommitted", 90, enclave=ENCLAVE, key=key, kind=kind, digest=digest, version=version,
                   sequence=1, previousKeyBlock=0, previousCommitBlock=0)
    w3 = Web3(chain)
    node._EtnyPoXNode__esr = pox20.bind(w3, REGISTRY, abi_of("esr"), decode_tuples=True)
    node._EtnyPoXNode__w3 = w3
    node.esr_progress = utils.Cache(1000, str(tmp_path / "esr_progress.json"))


@pytest.mark.parametrize("kind", [0, 4, 255])
def test_an_esr_record_the_log_scan_reads_whose_pointer_is_of_no_kind_is_set_aside(agent, monkeypatch, tmp_path,
                                                                                   caplog, kind):
    """A registry is read from its StateCommitted logs, each (enclave, key)
    confirmed with getState: the record whose pointer is of `kind` is set
    aside with one line, the other kept."""
    node, kubo = node_on(agent, monkeypatch, tmp_path)
    registry_of(node, tmp_path, {KEYS[0]: (kind, b"\x07" * 32, 1), KEYS[1]: (*order_rows.cid_pointer(GOOD), 1)})
    node._EtnyPoXNode__scan_current_states()
    assert node.esr_progress.get("current_states") == {
        f"{Web3.to_checksum_address(ENCLAVE)}/{KEYS[1].hex()}": {"cid": GOOD, "version": 1, "block": 90}}
    assert [record.getMessage() for record in caplog.records if "set aside" in record.getMessage()] == [
        f"ESR record {Web3.to_checksum_address(ENCLAVE)}/{KEYS[0].hex()[:10]} names 'a pointer of kind {kind}', not a "
        f"CID in canonical text; set aside"]


def test_a_state_of_a_version_below_its_newest_events_is_read_once_more_at_the_scans_head_by_name(agent, monkeypatch,
                                                                                                  tmp_path):
    node, kubo = node_on(agent, monkeypatch, tmp_path)
    registry_of(node, tmp_path, {KEYS[0]: (*order_rows.cid_pointer(GOOD), 3)})
    chain = node._EtnyPoXNode__w3.provider
    chain.answer(REGISTRY, "getState", dict(
        zip(("kind", "digest", "version"), (*order_rows.cid_pointer(GOOD), 2)), committedBlock=70))
    node._EtnyPoXNode__scan_current_states()
    assert [params[1] for method, params in chain.requests if method == "eth_call"] == ["latest", hex(100)]
    assert node.esr_progress.get("current_states") == {
        f"{Web3.to_checksum_address(ENCLAVE)}/{KEYS[0].hex()}": {"cid": GOOD, "version": 2, "block": 100}}


def test_a_state_is_read_by_its_names_and_its_cid_is_its_pointers_of_each_kind(agent, monkeypatch, tmp_path):
    node, kubo = node_on(agent, monkeypatch, tmp_path)
    kinds = [c for c in spec_json("session-commits.json")["objects"]["cid"]["cases"]]
    cids = list(dict.fromkeys(c["record"]["cid"] for c in kinds))
    assert {order_rows.cid_pointer(cid)[0] for cid in cids} == {1, 2, 3}
    states = {bytes([n + 1]) * 32: (*order_rows.cid_pointer(cid), n + 1) for n, cid in enumerate(cids)}
    states[b"\x99" * 32] = (2, b"\x07" * 32, 0)
    registry_of(node, tmp_path, states)
    node._EtnyPoXNode__scan_current_states()
    table = node.esr_progress.get("current_states")
    assert {(state["cid"], state["version"]) for state in table.values()} == {(cid, n + 1) for n, cid in enumerate(cids)}
    assert node.esr_progress.get("esr_last_block") == 100
