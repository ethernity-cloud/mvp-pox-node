"""An ESR record hands its CID to Kubo, and names an object after it, only as
a CID in canonical text: an ESR record the log scan reads whose CID text is
`<cid>/<name>`, `/ipns/<name>` or the CID in upper-case base32 is set aside,
with one log line. Driven on EtnyPoXNode and Storage objects built without
__init__."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from utils import Storage

NODE = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("rows-and-records")
BLOB = b"the ciphertext of the next row"
GOOD = utils.unixfs_cid(BLOB)
NAMED = utils.unixfs_cid(b"the object a bad row names")
BAD = [f"{NAMED}/name", "/ipns/k51qzi5uqu5dlvj2baxnqndepeb86cbk3ng7n3i46uzyxzyqj2xjonzllnv0v8", NAMED.upper()]
BAD_IDS = ["a cid and a name", "an ipns name", "upper-case base32"]
ENCLAVE = "0x" + "33" * 20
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
    s.connected = True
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


@pytest.mark.parametrize("bad", BAD, ids=BAD_IDS)
def test_an_esr_record_the_log_scan_reads_whose_cid_is_no_canonical_cid_is_set_aside(
        agent, monkeypatch, tmp_path, caplog, bad):
    """A registry is read from its StateCommitted logs, each (enclave, key)
    confirmed with getState: the record naming `bad` is set aside with one
    line, the other kept."""
    node, kubo = node_on(agent, monkeypatch, tmp_path)
    cids = {KEYS[0]: bad, KEYS[1]: GOOD}
    logs = [{"args": {"enclave": ENCLAVE, "key": key}} for key in KEYS]
    events = SimpleNamespace(StateCommitted=lambda: SimpleNamespace(get_logs=lambda from_block, to_block: logs))
    node._EtnyPoXNode__esr = SimpleNamespace(events=events, caller=lambda: SimpleNamespace(
        getState=lambda enclave, key: (cids[key], 1, 0)))
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(block_number=100))
    node._EtnyPoXNode__esr_last_block = 0
    node.esr_progress = utils.Cache(1000, str(tmp_path / "esr_progress.json"))
    records = node._EtnyPoXNode__esr_records_via_log_scan()
    assert [(record["key"], record["cid"]) for record in records] == [(KEYS[1].hex(), GOOD)]
    assert [record.getMessage() for record in caplog.records if "set aside" in record.getMessage()] == [
        f"ESR record {ENCLAVE}/{KEYS[0].hex()[:10]} names {bad[:80]!r}, not a CID in canonical text; set aside"]
