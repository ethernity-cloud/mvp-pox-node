"""A predecessor's input fetched for a successor (etny-node.py
__fetch_predecessor_input) and an ESR record hand their CID to Kubo, and name
an object after it, only as a CID in canonical text: an ESR record the log
scan reads whose CID text is `<cid>/<name>`, `/ipns/<name>` or the CID in
upper-case base32 is set aside, with one log line. A pin a caller makes
before its fetch is removed when the fetch ends without the content (the
content refused, a broken answer, a store that failed); a pin that stood is
not. An input whose get timed out while the daemon answered its probe is not
asked of Kubo again where the caller gives its set of timed-out gets. A
fetched input is checked in blocks and spooled from one copy of the file
the fetch wrote (utils.private_copy), so a fetch that replaces that file
after the check changes nothing that is spooled. Driven on EtnyPoXNode and
Storage objects built without __init__."""
import errno
import hashlib
import importlib.util
import logging
import os
import re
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
ORDER = 42
PREDECESSOR = 41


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


class Store:
    """The object store's stand-in: records (call, object name)."""

    def __init__(self):
        self.calls = []
        self.objects = {}


class Cache:
    def __init__(self, held=()):
        self.held = set(held)

    def contains(self, cid):
        return cid in self.held

    def add(self, cid):
        self.held.add(cid)


def node_on(agent, monkeypatch, tmp_path):
    """(node, kubo, store): a node on the base path tmp_path/base holding
    GOOD's bytes, which its Storage's cache names; the working directory
    the base path."""
    base = tmp_path / "base"
    base.mkdir()
    (base / GOOD).write_bytes(BLOB)
    kubo, store = Kubo(), Store()
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.target = str(base)
    s.connected = True
    s.cache = Cache([GOOD])
    s._api_call = kubo
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    node.storage = s
    node.swift_stream_service = store
    node.cache_config = SimpleNamespace(base_path=base)
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", rpc_delay=0, logs_chunk_blocks=1000)
    monkeypatch.setattr(agent.config, "session_input_fetch_seconds", 30, raising=False)
    monkeypatch.setattr(agent.config, "esr_scan_lookback_blocks", 1000, raising=False)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 1000))
    monkeypatch.chdir(base)
    return node, kubo, store


def input_row(seq, cid=GOOD, content=BLOB):
    """A predecessor's input row as __fetch_predecessor_input takes it: its
    seq, its CID and the sha256 of `content` in hex."""
    return SimpleNamespace(seq=seq, cid=cid, sha256=hashlib.sha256(content).hexdigest())


def spool_of(tmp_path, seq):
    return tmp_path / "base" / "orders" / str(ORDER) / "replay" / str(seq)


def refusing(node, kubo):
    """Kubo's stand-in pins NAMED too, and the Storage refuses NAMED's
    content (ArchiveRefused) where it is fetched; the CIDs it was asked
    to fetch are returned."""
    fetched, download = [], node.storage.download
    answer = kubo.__call__

    def pinned_too(command, params=None, **kwargs):
        if command == "pin/ls" and (params or {}).get("arg") == NAMED:
            kubo.calls.append((command, NAMED))
            return {"Keys": {NAMED: {"Type": "recursive"}}}
        return answer(command, params, **kwargs)

    def fetch(cid, *args, **kwargs):
        fetched.append(cid)
        if cid == NAMED:
            raise utils.ArchiveRefused(cid, f"{cid} is a directory, and a file is asked")
        return download(cid, *args, **kwargs)

    node.storage._api_call = pinned_too
    node.storage.download = fetch
    return fetched


def test_a_predecessors_input_whose_content_the_node_refuses_is_never_spooled_and_the_next_one_is(
        agent, monkeypatch, tmp_path, caplog):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    fetched = refusing(node, kubo)
    assert node._EtnyPoXNode__fetch_predecessor_input(ORDER, input_row(0, NAMED)) is False
    assert node._EtnyPoXNode__fetch_predecessor_input(ORDER, input_row(1)) == str(spool_of(tmp_path, 1))
    assert fetched == [NAMED, GOOD]
    assert spool_of(tmp_path, 1).read_bytes() == BLOB and not spool_of(tmp_path, 0).exists()
    assert f"Order {ORDER}: the predecessor's input 0 is set aside: the node refuses its content" in caplog.text


def pinning_then_refusing(node, kubo, pinned_before, ending=None):
    """The Storage pins NAMED from the swarm (its swarm pin a stand-in that
    lands), Kubo's stand-in answering pin/ls for NAMED as pinned where
    `pinned_before` and once that pin landed, and the read of NAMED from
    Kubo raises `ending`, the refusal of its content where None; no
    gateway is configured. The swarm pins and pin/rm calls are appended to
    the list returned."""
    pins, pinned = [], {NAMED} if pinned_before else set()
    answer = kubo.__call__

    def pin_answers(command, params=None, **kwargs):
        if command == "pin/ls" and (params or {}).get("arg") in pinned:
            kubo.calls.append((command, params["arg"]))
            return {"Keys": {params["arg"]: {"Type": "recursive"}}}
        return answer(command, params, **kwargs)

    def pin_add_watched(cid, timeout, watch, interval=10, stall=None, reported=None):
        pins.append(("add", cid))
        pinned.add(cid)

    def read(cid, out_path, kind, deadline=None, limit=None):
        if ending is not None:
            raise ending
        raise utils.ArchiveRefused(cid, f"{cid} is a directory, and a file is asked")

    s = node.storage
    s.gateway = None
    s._api_call = pin_answers
    s._ensure_provider_path = lambda suspect=False: None
    s.pin_add_watched = pin_add_watched
    s.pin_rm = lambda cid: pins.append(("rm", cid)) or True
    s._download_from_local_ipfs = read
    return pins


@pytest.mark.parametrize("pinned_before", [False, True], ids=["pinned by the caller", "pinned before"])
def test_the_pin_a_caller_made_before_its_fetch_is_removed_when_the_content_is_refused_and_one_that_stood_is_not(
        agent, monkeypatch, tmp_path, pinned_before):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    pins = pinning_then_refusing(node, kubo, pinned_before)
    assert node._EtnyPoXNode__fetch_predecessor_input(ORDER, input_row(0, NAMED)) is False
    assert pins == ([] if pinned_before else [("add", NAMED), ("rm", NAMED)])
    assert not spool_of(tmp_path, 0).exists()


@pytest.mark.parametrize("ending", [utils.BrokenAnswer("the answer holds no member"),
                                    utils.AnswerNotStored("no space left on device")],
                         ids=["a broken answer", "a store that failed"])
def test_the_pin_a_caller_made_before_its_fetch_is_removed_when_the_fetch_ends_without_the_content(
        agent, monkeypatch, tmp_path, ending):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    pins = pinning_then_refusing(node, kubo, False, ending)
    # Not fetchable yet: the input is asked again at a later fetch.
    assert node._EtnyPoXNode__fetch_predecessor_input(ORDER, input_row(0, NAMED)) is None
    assert pins == [("add", NAMED), ("rm", NAMED)]
    assert not spool_of(tmp_path, 0).exists() and utils._fetches_holding == {}


def timing_out(node):
    """Kubo pins every CID, its `get` times out (the stand-in of the read
    raises requests' ReadTimeout and appends the CID to the list returned),
    the daemon answers its probe, and no gateway is configured."""
    import requests
    gets = []
    s = node.storage
    s.gateway = None
    s.pin_state = lambda cid: True
    s.daemon_answers = lambda: True

    def read(cid, out_path, kind, deadline=None, limit=None):
        gets.append(cid)
        raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=30)")

    s._download_from_local_ipfs = read
    return gets


def test_an_inputs_get_that_timed_out_while_the_daemon_answered_is_not_asked_of_kubo_again(
        agent, monkeypatch, tmp_path):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    gets = timing_out(node)
    timed_out = set()
    for _ in range(3):
        assert node._EtnyPoXNode__fetch_predecessor_input(ORDER, input_row(0, NAMED), timed_out) is None
    assert gets == [NAMED] and timed_out == {NAMED}
    assert not spool_of(tmp_path, 0).exists()


def test_a_predecessors_input_is_spooled_where_orders_is_on_another_file_system(agent, monkeypatch, tmp_path):
    """os.replace raises EXDEV for a source outside orders/ and a
    destination inside it, as a rename across file systems does."""
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    orders = os.path.abspath(str(tmp_path / "base" / "orders")) + os.sep
    replace = os.replace

    def across(source, destination):
        if os.path.abspath(str(destination)).startswith(orders) and not os.path.abspath(str(source)).startswith(
                orders):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return replace(source, destination)

    monkeypatch.setattr(os, "replace", across)
    spool = node._EtnyPoXNode__fetch_predecessor_input(ORDER, input_row(3))
    assert spool == os.path.join(str(tmp_path / "base" / "orders"), str(ORDER), "replay", "3")
    assert Path(spool).read_bytes() == BLOB and os.listdir(os.path.dirname(spool)) == ["3"]


def test_a_fetched_input_is_checked_in_blocks_and_spooled_from_one_copy_of_its_file(agent, monkeypatch, tmp_path):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    fetched = tmp_path / "base" / GOOD
    checked = []
    # The digest is read four bytes at a time. The check is made on the path
    # it is given, and then another fetch of the CID replaces the fetched
    # file whole with other bytes (os.replace), as a fetch on another thread
    # does.
    monkeypatch.setattr(agent.replay, "DIGEST_READ_BYTES", 4)
    digest_matches = agent.replay.digest_matches

    def checking(path, *args):
        checked.append(str(path))
        answer = digest_matches(path, *args)
        other = tmp_path / "other"
        other.write_bytes(b"the bytes of another fetch")
        os.replace(other, fetched)
        return answer

    monkeypatch.setattr(agent.replay, "digest_matches", checking)
    spool = node._EtnyPoXNode__fetch_predecessor_input(ORDER, input_row(1))
    # What the spool holds is what its check read: the copy, not the fetched
    # file another fetch replaced.
    assert Path(spool).read_bytes() == BLOB
    assert len(checked) == 1 and str(fetched) not in checked
    # The copy stood in a staging directory in the spool's directory, beside
    # its spool path.
    assert os.path.basename(checked[0]) == utils.STAGED_RESULT
    staging = os.path.dirname(checked[0])
    assert os.path.dirname(staging) == os.path.dirname(spool)
    assert re.fullmatch("1\\.[a-z0-9_]{8}\\.unpacking", os.path.basename(staging))
    assert os.listdir(os.path.dirname(spool)) == ["1"]


def test_a_private_copy_holds_the_bytes_of_its_one_open_and_leaves_nothing_beside_the_file(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (base / GOOD).write_bytes(BLOB)
    with utils.private_copy(str(base / GOOD), GOOD, LOGGER) as copy:
        (base / GOOD).write_bytes(b"the bytes of another fetch")
        assert Path(copy).read_bytes() == BLOB
    assert os.listdir(base) == [GOOD]
    with pytest.raises(utils.AnswerNotStored):
        with utils.private_copy(str(base / NAMED), NAMED, LOGGER):
            pass
    assert os.listdir(base) == [GOOD]


@pytest.mark.parametrize("bad", BAD, ids=BAD_IDS)
def test_an_esr_record_the_log_scan_reads_whose_cid_is_no_canonical_cid_is_set_aside(
        agent, monkeypatch, tmp_path, caplog, bad):
    """A registry is read from its StateCommitted logs, each (enclave, key)
    confirmed with getState: the record naming `bad` is set aside with one
    line, the other kept."""
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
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
