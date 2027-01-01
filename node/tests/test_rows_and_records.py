"""A session input row, a predecessor's input row read by a successor (the
hand-over), an ESR record and a state CID the fence resolves hand their CID
to Kubo, and name an object after it, only as a CID in canonical text: a
row or a record whose CID text is `<cid>/<name>`, `/ipns/<name>` or the CID
in upper-case base32 is set aside, with one log line, before Kubo's
stand-in or the object store's is asked anything for it, and the row or
record after it is delivered. A session's input row whose seq is no
decimal number below 256 (replay.session_row_seq) is set aside the same
way, with one log line; a predecessor's such row is passed over as a row of
another format is (parse_input_row answers None), with no log line. A pin
a caller makes before its fetch is
removed when the fetch ends without the content (the content refused, a
broken answer, a store that failed); a pin that stood is not. A row whose
get timed out while the daemon answered its probe is not asked of Kubo
again in the order. A fetched row or object is checked in blocks and
uploaded from one copy of the file the fetch wrote (utils.private_copy),
so a fetch that replaces that file after the check changes nothing that is
uploaded. Driven on EtnyPoXNode and Storage objects built without
__init__."""
import errno
import hashlib
import importlib.util
import logging
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct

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
    """The object store's stand-in: records (call, object name); an object
    put from a file (its path, no data) is kept with the file's bytes, its
    name in `from_files`."""

    def __init__(self):
        self.calls = []
        self.objects = {}
        self.from_files = set()

    def is_object_in_bucket(self, bucket, name):
        self.calls.append(("is_object_in_bucket", name))
        return False, ""

    def put_file_content(self, bucket, name, path, data=None):
        self.calls.append(("put_file_content", name))
        if data is None:
            self.from_files.add(name)
            self.objects[name] = Path(path).read_bytes()
        else:
            self.objects[name] = data.read()
        return True, ""

    def list_object_names(self, bucket):
        self.calls.append(("list_object_names", bucket))
        return []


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
    node._EtnyPoXNode__pox_is_12 = True
    node._EtnyPoXNode__esr_fetch_deferrals = utils.FetchDeferrals()
    node._esr_timed_out = set()
    node._EtnyPoXNode__esr_get_deferrals = utils.FetchDeferrals()
    node._EtnyPoXNode__order_handover = None
    monkeypatch.setattr(agent.config, "session_input_fetch_seconds", 30, raising=False)
    monkeypatch.setattr(agent.config, "esr_stage_fetch_seconds", 30, raising=False)
    monkeypatch.setattr(agent.config, "esr_scan_lookback_blocks", 1000, raising=False)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 1000))
    monkeypatch.chdir(base)
    return node, kubo, store


def rows_of(*rows):
    """A PoX whose DO request 0 holds the metadata rows `rows`."""
    caller = SimpleNamespace(_getMetadataCountForRequest=lambda request: len(rows),
                             _getMetadataValueForRequest=lambda request, index: rows[index])
    return SimpleNamespace(caller=lambda **kwargs: caller)


def asked(kubo, store, cid):
    """The calls of Kubo's and the object store's stand-ins that name `cid`."""
    return [call for call in kubo.calls + store.calls if cid in str(call[1])]


@pytest.mark.parametrize("bad", BAD, ids=BAD_IDS)
def test_a_session_row_whose_cid_is_no_canonical_cid_is_set_aside_and_the_next_row_is_delivered(
        agent, monkeypatch, tmp_path, caplog, bad):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    sha = hashlib.sha256(BLOB).hexdigest()
    node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{ORDER}:{bad}:{sha}"), ("etny-si", f"v1:1:{ORDER}:{GOOD}:{sha}"))
    st = {"do_req": 0, "rows_seen": 0, "delivered": set()}
    node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
    assert asked(kubo, store, bad) == []
    assert kubo.calls == [("pin/ls", GOOD)]
    assert store.calls == [("is_object_in_bucket", "session.input.1"), ("put_file_content", "session.input.1")]
    assert store.objects == {"session.input.1": BLOB}
    assert st["rows_seen"] == 2 and st["delivered"] == {1}
    assert [record.getMessage() for record in caplog.records if "set aside" in record.getMessage()] == [
        f"[session] order {ORDER}: input 0 names {bad[:64]!r}, not a CID in canonical text; set aside"]
    node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
    assert len(kubo.calls) == 1 and len(store.calls) == 2


@pytest.mark.parametrize("bad", BAD, ids=BAD_IDS)
def test_a_predecessors_row_whose_cid_is_no_canonical_cid_is_set_aside_and_the_next_row_is_spooled(
        agent, monkeypatch, tmp_path, caplog, bad):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    sha = hashlib.sha256(BLOB).hexdigest()
    node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{PREDECESSOR}:{bad}:{sha}"),
                                      ("etny-si", f"v1:1:{PREDECESSOR}:{GOOD}:{sha}"))
    st = node._EtnyPoXNode__order_handover = {
        "order_id": ORDER, "predecessor": {"do_req": 0, "order": PREDECESSOR}, "spool_rows_seen": 0,
        "spooled": set(), "spool_refused": set(), "spool_pending": {}, "spool_thread": None}
    node._EtnyPoXNode__spool_predecessor_inputs(ORDER)
    st["spool_thread"].join(30)
    assert asked(kubo, store, bad) == [] and store.calls == []
    assert kubo.calls == [("pin/ls", GOOD)]
    assert st["spooled"] == {1} and st["spool_pending"] == {} and st["spool_rows_seen"] == 2
    assert (tmp_path / "base" / "orders" / str(ORDER) / "replay" / "1").read_bytes() == BLOB
    assert [record.getMessage() for record in caplog.records if "set aside" in record.getMessage()] == [
        f"Order {ORDER}: the predecessor's input 0 names {bad[:64]!r}, not a CID in canonical text; set aside"]


# Seq texts of a session's input row that are no decimal number below
# replay.SESSION_ROWS_MAX (256) in ASCII digits with no leading zero.
BAD_SEQS = ["256", "-1", "+1", " 1", "1_0", "01", "\N{ARABIC-INDIC DIGIT THREE}", "1e2", "0x1", "", "9" * 4300]
BAD_SEQ_IDS = ["256", "a sign", "a plus", "a blank", "an underscore", "a leading zero", "an Arabic-Indic digit",
               "an exponent", "hexadecimal", "empty", "4300 digits"]


def test_a_rows_seq_is_a_decimal_number_below_the_count_of_rows_a_session_holds():
    import replay
    assert replay.SESSION_ROWS_MAX == 256
    assert [replay.session_row_seq(text) for text in ("0", "7", "10", "255")] == [0, 7, 10, 255]
    assert [replay.session_row_seq(text) for text in BAD_SEQS + [None, 7]] == [None] * (len(BAD_SEQS) + 2)
    sha = hashlib.sha256(BLOB).hexdigest()
    assert replay.parse_input_row(f"v1:255:{PREDECESSOR}:{GOOD}:{sha}") == replay.InputRow(255, PREDECESSOR, GOOD,
                                                                                          sha)
    for text in BAD_SEQS:
        assert replay.parse_input_row(f"v1:{text}:{PREDECESSOR}:{GOOD}:{sha}") is None


# Order id texts of a row that are no 1 to 78 ASCII digits.
BAD_ORDER_IDS = ["-41", "+41", " 41", "41 ", "4_1", "\N{ARABIC-INDIC DIGIT FOUR}1", "41.0", "0x29", "", "4" * 79,
                 "9" * 4300]
BAD_ORDER_ID_IDS = ["a sign", "a plus", "a leading blank", "a trailing blank", "an underscore",
                    "an Arabic-Indic digit", "a fraction", "hexadecimal", "empty", "79 digits", "4300 digits"]


def test_a_rows_order_id_is_read_only_as_1_to_78_ascii_digits():
    import replay
    assert [utils.uint256_of(text) for text in ("0", "41", "041", "9" * 78)] == [0, 41, 41, int("9" * 78)]
    assert [utils.uint256_of(text) for text in BAD_ORDER_IDS + [None, 41]] == [None] * (len(BAD_ORDER_IDS) + 2)
    sha = hashlib.sha256(BLOB).hexdigest()
    for text in BAD_ORDER_IDS:
        assert replay.parse_input_row(f"v1:1:{text}:{GOOD}:{sha}") is None, text
        assert replay.parse_output_row(f"v1:1:{text}:1:ok:0:{GOOD}:{sha}:0x00") is None, text
        assert replay.parse_wallet_row(f"v1:{text}:0x{'11' * 20}:00") is None, text
        assert utils.session_wallet_attestation(f"v1:{text}:0x{'11' * 20}:{'ab' * 8}", 41) is None, text
    assert replay.parse_wallet_row(f"v1:{'9' * 78}:0x{'11' * 20}:00").order_id == int("9" * 78)
    assert utils.session_wallet_attestation(f"v1:41:0x{'11' * 20}:{'ab' * 8}", 41) == (f"0x{'11' * 20}", "ab" * 8)


def test_an_output_rows_seq_and_ack_are_read_as_a_sessions_seq_and_its_code_as_a_bounded_number():
    import replay
    sha = hashlib.sha256(BLOB).hexdigest()
    row = replay.parse_output_row(f"v1:255:41:254:error:-54:{GOOD}:{sha}:0x00")
    assert (row.seq, row.order_id, row.ack, row.code) == (255, 41, 254, -54)
    for text in BAD_SEQS:
        assert replay.parse_output_row(f"v1:{text}:41:1:ok:0:{GOOD}:{sha}:0x00") is None, text
        assert replay.parse_output_row(f"v1:1:41:{text}:ok:0:{GOOD}:{sha}:0x00") is None, text
    for code in ("+5", "5.0", "1e2", " 5", "9" * 11, ""):
        assert replay.parse_output_row(f"v1:1:41:1:ok:{code}:{GOOD}:{sha}:0x00") is None, code


def test_an_output_row_whose_ack_is_not_a_sessions_seq_answers_no_input_and_the_input_is_replayed():
    """The predecessor's wallet signed rows with the acks -1 and 300, which
    acknowledge no input of the session, and one with the ack 0: input 0 is
    answered, input 1 replayed."""
    import replay
    account = Account.from_key("0x" + "cd" * 32)
    sha = hashlib.sha256(BLOB).hexdigest()

    def signed(seq, ack):
        row = replay.OutputRow(seq, PREDECESSOR, ack, "ok", 0, GOOD, sha, "")
        signature = account.sign_message(encode_defunct(text=replay.output_row_message(row))).signature
        return f"v1:{seq}:{PREDECESSOR}:{ack}:ok:0:{GOOD}:{sha}:0x{bytes(signature).hex()}"

    inputs = [f"v1:{seq}:{PREDECESSOR}:{GOOD}:{sha}" for seq in (0, 1)]
    outputs = [(0, signed(0, -1)), (1, signed(1, 300)), (2, signed(2, 0))]
    assert [row.seq for row in replay.replay_set(PREDECESSOR, inputs, outputs, account.address, None)] == [1]


@pytest.mark.parametrize("order_id", BAD_ORDER_IDS, ids=BAD_ORDER_ID_IDS)
def test_a_session_row_whose_order_id_is_no_1_to_78_ascii_digits_is_no_row_of_the_order(
        agent, monkeypatch, tmp_path, caplog, order_id):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    sha = hashlib.sha256(BLOB).hexdigest()
    node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{order_id}:{NAMED}:{sha}"),
                                      ("etny-si", f"v1:1:{ORDER}:{GOOD}:{sha}"))
    st = {"do_req": 0, "rows_seen": 0, "delivered": set()}
    node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
    assert asked(kubo, store, NAMED) == []
    assert store.objects == {"session.input.1": BLOB} and st["rows_seen"] == 2 and st["delivered"] == {1}


@pytest.mark.parametrize("seq", BAD_SEQS, ids=BAD_SEQ_IDS)
def test_a_session_row_whose_seq_is_no_decimal_number_below_256_is_set_aside_and_the_next_row_is_delivered(
        agent, monkeypatch, tmp_path, caplog, seq):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    sha = hashlib.sha256(BLOB).hexdigest()
    node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:{seq}:{ORDER}:{NAMED}:{sha}"),
                                      ("etny-si", f"v1:1:{ORDER}:{GOOD}:{sha}"))
    st = {"do_req": 0, "rows_seen": 0, "delivered": set()}
    node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
    assert asked(kubo, store, NAMED) == []
    assert store.objects == {"session.input.1": BLOB} and st["rows_seen"] == 2 and st["delivered"] == {1}
    assert [record.getMessage() for record in caplog.records if "set aside" in record.getMessage()] == [
        f"[session] order {ORDER}: input row 0 names the seq {seq[:20]!r}, not a decimal number below 256; set aside"]


def test_a_predecessors_row_whose_seq_is_no_decimal_number_below_256_is_not_spooled_and_the_next_row_is(
        agent, monkeypatch, tmp_path):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    sha = hashlib.sha256(BLOB).hexdigest()
    node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:300:{PREDECESSOR}:{NAMED}:{sha}"),
                                      ("etny-si", f"v1:1:{PREDECESSOR}:{GOOD}:{sha}"))
    st = node._EtnyPoXNode__order_handover = {
        "order_id": ORDER, "predecessor": {"do_req": 0, "order": PREDECESSOR}, "spool_rows_seen": 0,
        "spooled": set(), "spool_refused": set(), "spool_pending": {}, "spool_thread": None}
    node._EtnyPoXNode__spool_predecessor_inputs(ORDER)
    st["spool_thread"].join(30)
    assert asked(kubo, store, NAMED) == []
    assert st["spooled"] == {1} and st["spool_rows_seen"] == 2
    assert os.listdir(tmp_path / "base" / "orders" / str(ORDER) / "replay") == ["1"]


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


def test_a_session_row_whose_content_the_node_refuses_is_set_aside_and_the_next_row_is_delivered(
        agent, monkeypatch, tmp_path, caplog):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    fetched = refusing(node, kubo)
    sha = hashlib.sha256(BLOB).hexdigest()
    node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{ORDER}:{NAMED}:{sha}"),
                                      ("etny-si", f"v1:1:{ORDER}:{GOOD}:{sha}"))
    st = {"do_req": 0, "rows_seen": 0, "delivered": set()}
    node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
    assert fetched == [NAMED, GOOD]
    assert store.objects == {"session.input.1": BLOB} and st["rows_seen"] == 2 and st["delivered"] == {1}
    assert [record.getMessage() for record in caplog.records if "set aside" in record.getMessage()] == [
        f"Order {ORDER}: the session's input 0 is set aside: the node refuses its content"]
    node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
    assert fetched == [NAMED, GOOD]


def test_a_predecessors_row_whose_content_the_node_refuses_is_never_staged_and_the_next_row_is_spooled(
        agent, monkeypatch, tmp_path, caplog):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    fetched = refusing(node, kubo)
    sha = hashlib.sha256(BLOB).hexdigest()
    node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{PREDECESSOR}:{NAMED}:{sha}"),
                                      ("etny-si", f"v1:1:{PREDECESSOR}:{GOOD}:{sha}"))
    st = node._EtnyPoXNode__order_handover = {
        "order_id": ORDER, "predecessor": {"do_req": 0, "order": PREDECESSOR}, "spool_rows_seen": 0,
        "spooled": set(), "spool_refused": set(), "spool_pending": {}, "spool_thread": None}
    node._EtnyPoXNode__spool_predecessor_inputs(ORDER)
    st["spool_thread"].join(30)
    assert fetched == [NAMED, GOOD]
    assert st["spool_refused"] == {0} and st["spooled"] == {1} and st["spool_pending"] == {}
    assert (tmp_path / "base" / "orders" / str(ORDER) / "replay" / "1").read_bytes() == BLOB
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


ROADS = ["a session's input row", "a predecessor's input row", "an ESR object fetched from the network"]


@pytest.mark.parametrize("pinned_before", [False, True], ids=["pinned by the caller", "pinned before"])
@pytest.mark.parametrize("road", ROADS)
def test_the_pin_a_caller_made_before_its_fetch_is_removed_when_the_content_is_refused_and_one_that_stood_is_not(
        agent, monkeypatch, tmp_path, road, pinned_before):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    pins = pinning_then_refusing(node, kubo, pinned_before)
    sha = hashlib.sha256(BLOB).hexdigest()
    if road == "a session's input row":
        node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{ORDER}:{NAMED}:{sha}"))
        node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, {"do_req": 0, "rows_seen": 0, "delivered": set()})
    elif road == "a predecessor's input row":
        node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{PREDECESSOR}:{NAMED}:{sha}"))
        st = node._EtnyPoXNode__order_handover = {
            "order_id": ORDER, "predecessor": {"do_req": 0, "order": PREDECESSOR}, "spool_rows_seen": 0,
            "spooled": set(), "spool_refused": set(), "spool_pending": {}, "spool_thread": None}
        node._EtnyPoXNode__spool_predecessor_inputs(ORDER)
        st["spool_thread"].join(30)
        assert st["spool_refused"] == {0}
    else:
        node._EtnyPoXNode__stage_esr_objects_from_network("bucket", [NAMED])
    assert pins == ([] if pinned_before else [("add", NAMED), ("rm", NAMED)])
    assert store.objects == {}


@pytest.mark.parametrize("ending", [utils.BrokenAnswer("the answer holds no member"),
                                    utils.AnswerNotStored("no space left on device")],
                         ids=["a broken answer", "a store that failed"])
@pytest.mark.parametrize("road", ROADS)
def test_the_pin_a_caller_made_before_its_fetch_is_removed_when_the_fetch_ends_without_the_content(
        agent, monkeypatch, tmp_path, road, ending):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    pins = pinning_then_refusing(node, kubo, False, ending)
    sha = hashlib.sha256(BLOB).hexdigest()
    if road == "a session's input row":
        node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{ORDER}:{NAMED}:{sha}"))
        st = {"do_req": 0, "rows_seen": 0, "delivered": set()}
        node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
        # The row is read again at the next tick.
        assert st["rows_seen"] == 0
    elif road == "a predecessor's input row":
        node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{PREDECESSOR}:{NAMED}:{sha}"))
        st = node._EtnyPoXNode__order_handover = {
            "order_id": ORDER, "predecessor": {"do_req": 0, "order": PREDECESSOR}, "spool_rows_seen": 0,
            "spooled": set(), "spool_refused": set(), "spool_pending": {}, "spool_thread": None}
        node._EtnyPoXNode__spool_predecessor_inputs(ORDER)
        st["spool_thread"].join(30)
        assert list(st["spool_pending"]) == [0]
    else:
        node._EtnyPoXNode__stage_esr_objects_from_network("bucket", [NAMED])
    assert pins == [("add", NAMED), ("rm", NAMED)]
    assert store.objects == {} and utils._fetches_holding == {}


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


@pytest.mark.parametrize("road", ["a session's input row", "a predecessor's input row"])
def test_a_rows_get_that_timed_out_while_the_daemon_answered_is_not_asked_of_kubo_again_in_the_order(
        agent, monkeypatch, tmp_path, road):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    gets = timing_out(node)
    sha = hashlib.sha256(BLOB).hexdigest()
    if road == "a session's input row":
        node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{ORDER}:{NAMED}:{sha}"))
        st = {"do_req": 0, "rows_seen": 0, "delivered": set()}
        for _ in range(3):
            node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
        # The row is read again at each tick, and not delivered.
        assert st["rows_seen"] == 0 and st["delivered"] == set()
    else:
        node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:0:{PREDECESSOR}:{NAMED}:{sha}"))
        st = node._EtnyPoXNode__order_handover = {
            "order_id": ORDER, "predecessor": {"do_req": 0, "order": PREDECESSOR}, "spool_rows_seen": 0,
            "spooled": set(), "spool_refused": set(), "spool_pending": {}, "spool_thread": None}
        for _ in range(3):
            node._EtnyPoXNode__spool_predecessor_inputs(ORDER)
            st["spool_thread"].join(30)
        assert list(st["spool_pending"]) == [0] and st["spooled"] == set()
    assert gets == [NAMED] and st["kubo_timed_out"] == {NAMED}
    assert store.objects == {}


def test_an_esr_objects_get_that_timed_out_is_asked_once_across_the_stagings_of_an_order_and_deferred_after_it(
        agent, monkeypatch, tmp_path):
    """The three stagings of one order share the order's set: Kubo's get is
    asked once, no gateway is configured, and the fetch ends; the next
    order's staging leaves the object out for its wait."""
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    gets = timing_out(node)
    node._EtnyPoXNode__esr = esr_of((KEYS[1], NAMED))
    for _ in range(3):
        assert node.stage_esr_state_for_read("bucket") == 0
    assert gets == [NAMED] and node._esr_timed_out == {NAMED}
    node._esr_timed_out = set()
    assert node.stage_esr_state_for_read("bucket") == 0
    assert gets == [NAMED] and store.objects == {}
    assert node._EtnyPoXNode__esr_get_deferrals.deferred(NAMED)


def test_the_stagings_on_the_orders_thread_end_at_their_bound_and_leave_the_rest_to_the_staging_thread(
        agent, monkeypatch, tmp_path):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    node._EtnyPoXNode__esr = esr_of((KEYS[1], GOOD))
    monkeypatch.setattr(agent.config, "esr_stage_fetch_seconds", 0, raising=False)
    started = []
    monkeypatch.setattr(agent.threading, "Thread", lambda target, args, name, daemon: SimpleNamespace(
        start=lambda: started.append((target.__name__, args))))
    assert node.stage_esr_state_for_read("bucket") == 0
    assert started == [("__stage_esr_objects_from_network", ("bucket", [GOOD]))] and store.objects == {}


def test_a_predecessors_row_is_spooled_where_orders_is_on_another_file_system(agent, monkeypatch, tmp_path):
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
    node._EtnyPoXNode__order_handover = None
    row = agent.replay.InputRow(3, PREDECESSOR, GOOD, hashlib.sha256(BLOB).hexdigest())
    spool = node._EtnyPoXNode__fetch_predecessor_input(ORDER, row)
    assert spool == os.path.join(str(tmp_path / "base" / "orders"), str(ORDER), "replay", "3")
    assert Path(spool).read_bytes() == BLOB and os.listdir(os.path.dirname(spool)) == ["3"]


def test_a_session_row_whose_digest_read_raises_is_read_again_at_the_next_tick(agent, monkeypatch, tmp_path):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    sha = hashlib.sha256(BLOB).hexdigest()
    node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:1:{ORDER}:{GOOD}:{sha}"))
    digest_matches = agent.replay.digest_matches
    raised = []

    def failing_once(path, sha_hex):
        if not raised:
            raised.append(True)
            raise OSError(5, "Input/output error")
        return digest_matches(path, sha_hex)

    monkeypatch.setattr(agent.replay, "digest_matches", failing_once)
    st = {"do_req": 0, "rows_seen": 0, "delivered": set()}
    node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
    assert st["rows_seen"] == 0 and st["delivered"] == set() and store.objects == {}
    node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, st)
    assert st["delivered"] == {1} and store.objects == {"session.input.1": BLOB}


def test_a_fetched_row_or_object_is_checked_in_blocks_and_uploaded_from_one_copy_of_its_file(
        agent, monkeypatch, tmp_path):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    fetched = tmp_path / "base" / GOOD
    checked = []
    # The digests are read four bytes at a time. Each check is made on the
    # path it is given, and then another fetch of the CID replaces the
    # fetched file whole with other bytes (os.replace), as a fetch on
    # another thread does.
    monkeypatch.setattr(agent.replay, "DIGEST_READ_BYTES", 4)

    def replaced_after(check):
        def checking(path, *args):
            checked.append(str(path))
            answer = check(path, *args)
            other = tmp_path / "other"
            other.write_bytes(b"the bytes of another fetch")
            os.replace(other, fetched)
            return answer
        return checking

    monkeypatch.setattr(agent, "unixfs_file_cid", replaced_after(utils.unixfs_file_cid))
    monkeypatch.setattr(agent.replay, "digest_matches", replaced_after(agent.replay.digest_matches))
    sha = hashlib.sha256(BLOB).hexdigest()
    # A session's input row, an ESR object, and the replay set's rows: one
    # spooled, one fetched and spooled at its staging.
    node._EtnyPoXNode__etny = rows_of(("etny-si", f"v1:1:{ORDER}:{GOOD}:{sha}"))
    node._EtnyPoXNode__session_deliver_inputs("bucket", ORDER, {"do_req": 0, "rows_seen": 0, "delivered": set()})
    fetched.write_bytes(BLOB)
    node._EtnyPoXNode__esr = esr_of((KEYS[1], GOOD))
    assert node.stage_esr_state_for_read("bucket") == 1
    fetched.write_bytes(BLOB)
    spooled = tmp_path / "base" / "orders" / str(ORDER) / "replay" / "0"
    spooled.parent.mkdir(parents=True)
    spooled.write_bytes(BLOB)
    rows = [agent.replay.InputRow(0, PREDECESSOR, GOOD, sha), agent.replay.InputRow(1, PREDECESSOR, GOOD, sha)]
    node._EtnyPoXNode__stage_replay_blobs("bucket", ORDER, rows)
    # What each upload read is what its check read: the uploads read the
    # copies, not the fetched file another fetch replaced.
    names = {"session.input.1", f"state.{GOOD}.enc", "session.replay.0", "session.replay.1"}
    assert store.from_files == names and store.objects == {name: BLOB for name in names}
    assert len(checked) == 3 and str(fetched) not in checked
    # Each copy stands in a staging directory beside the fetched file, the
    # predecessor's row's in the spool's directory, beside its spool path.
    replay_dir = tmp_path / "base" / "orders" / str(ORDER) / "replay"
    for path in checked:
        assert os.path.basename(path) == utils.STAGED_RESULT
        staging = os.path.dirname(path)
        assert (os.path.dirname(staging) == str(fetched.parent)
                and re.fullmatch(f"{GOOD}\\.[a-z0-9_]{{8}}\\.unpacking", os.path.basename(staging))
                or os.path.dirname(staging) == str(replay_dir)
                and re.fullmatch("1\\.[a-z0-9_]{8}\\.unpacking", os.path.basename(staging)))
    assert (tmp_path / "base" / "orders" / str(ORDER) / "replay" / "1").read_bytes() == BLOB
    # No copy is left beside the fetched file.
    assert sorted(os.listdir(tmp_path / "base")) == sorted([GOOD, "orders"])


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


def esr_of(*records):
    """An Enclave State Registry enumerating `records`, (key, cid) of
    ENCLAVE, version 1 each, the CIDs as bytes (esr.abi)."""
    caller = SimpleNamespace(entryCount=lambda: len(records),
                             getEntriesFrom=lambda start, page: ([ENCLAVE] * len(records), [k for k, _ in records],
                                                                 [c.encode() for _, c in records], [1] * len(records),
                                                                 [0] * len(records), len(records)))
    return SimpleNamespace(caller=lambda: caller)


@pytest.mark.parametrize("bad", BAD, ids=BAD_IDS)
def test_an_esr_record_whose_cid_is_no_canonical_cid_is_set_aside_and_the_next_record_is_staged(
        agent, monkeypatch, tmp_path, caplog, bad):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    node._EtnyPoXNode__esr = esr_of((KEYS[0], bad), (KEYS[1], GOOD))
    assert node.stage_esr_state_for_read("bucket") == 1
    assert asked(kubo, store, bad) == []
    assert kubo.calls == [("pin/ls", GOOD)]
    assert store.calls == [("is_object_in_bucket", f"state.{GOOD}.enc"), ("put_file_content", f"state.{GOOD}.enc")]
    assert [record.getMessage() for record in caplog.records if "set aside" in record.getMessage()] == [
        f"ESR record {ENCLAVE}/{KEYS[0].hex()[:10]} names {bad[:80]!r}, not a CID in canonical text; set aside"]
    node.stage_esr_state_for_read("bucket")
    assert len([record for record in caplog.records if "set aside" in record.getMessage()]) == 1


@pytest.mark.parametrize("bad", BAD, ids=BAD_IDS)
def test_an_esr_record_the_log_scan_reads_whose_cid_is_no_canonical_cid_is_set_aside(
        agent, monkeypatch, tmp_path, caplog, bad):
    """A registry without the enumeration is read from its StateCommitted
    logs, each (enclave, key) confirmed with getState: the record naming
    `bad` is set aside with one line, the other kept."""
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    cids = {KEYS[0]: bad, KEYS[1]: GOOD}
    logs = [{"args": {"enclave": ENCLAVE, "key": key}} for key in KEYS]
    events = SimpleNamespace(StateCommitted=lambda: SimpleNamespace(process_log=lambda raw: raw))
    node._EtnyPoXNode__esr = SimpleNamespace(address="0x" + "99" * 20, events=events, caller=lambda: SimpleNamespace(
        getState=lambda enclave, key: (cids[key], 1, 0)))
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(block_number=100, get_logs=lambda query: logs))
    node._EtnyPoXNode__esr_last_block = 0
    node.esr_progress = utils.Cache(1000, str(tmp_path / "esr_progress.json"))
    records = node._EtnyPoXNode__esr_records_via_log_scan()
    assert [(record["key"], record["cid"]) for record in records] == [(KEYS[1].hex(), GOOD)]
    assert [record.getMessage() for record in caplog.records if "set aside" in record.getMessage()] == [
        f"ESR record {ENCLAVE}/{KEYS[0].hex()[:10]} names {bad[:80]!r}, not a CID in canonical text; set aside"]


def commit(key, cid, block, version=1):
    return {"blockNumber": block, "args": {"enclave": ENCLAVE, "key": key, "cid": cid, "version": version}}


@pytest.mark.parametrize("bad", BAD, ids=BAD_IDS)
def test_a_fence_state_cid_that_is_no_canonical_cid_is_set_aside_and_the_next_one_is_staged(
        agent, monkeypatch, tmp_path, caplog, bad):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    bound = 100
    logs = [commit(KEYS[0], bad, 90), commit(KEYS[1], GOOD, 95), commit(KEYS[0], NAMED, 110, 2),
            commit(KEYS[1], NAMED, 111, 2)]
    node._EtnyPoXNode__esr = object()
    node._EtnyPoXNode__esr_state_committed_logs = lambda start, stop: [log for log in logs
                                                                       if start <= log["blockNumber"] <= stop]
    st = node._EtnyPoXNode__order_handover = {"fence_ticks": 0, "fence_scanned_to": None, "head": 120,
                                              "fence_pairs": {}, "fence_staged": set(), "fence_done": False}
    node._EtnyPoXNode__stage_fence_blobs("bucket", ORDER, bound)
    assert asked(kubo, store, bad) == []
    assert kubo.calls == [("pin/ls", GOOD)]
    assert store.calls == [("list_object_names", "bucket"), ("is_object_in_bucket", f"state.{GOOD}.enc"),
                           ("put_file_content", f"state.{GOOD}.enc")]
    assert st["fence_staged"] == {GOOD} and len(st["fence_pairs"]) == 2
    assert [record.getMessage() for record in caplog.records if "set aside" in record.getMessage()] == [
        f"Order {ORDER}: the fence's state of {ENCLAVE.lower()}/{KEYS[0].hex()[:10]} names {bad[:64]!r}, not a CID "
        f"in canonical text; set aside"]
