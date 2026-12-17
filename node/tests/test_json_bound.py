"""The reader json_bound (loads, load_answer, JSON_MAX_DEPTH) and each parse
that goes through it:
scone_image._manifest (an image tree's manifest), utils.
ListCacheWithTimestamp (the pin cache's file), etny-node.py
__session_staged_outputs (a session output's commits object),
gas_ledger.parse_authorization (a staged authorization),
capability.parse_capability_time_etny (a capability's time statements),
cas_resolver._fetch_identity (a CAS's answer) and utils.get_node_geo
(ipinfo.io's answer). A text whose arrays and objects nest deeper than
JSON_MAX_DEPTH outside its strings is refused, as a text that is no JSON
is, by a linear scan before the parser runs. The two remote answers are read by
load_answer within a bound in bytes and one in time (urllib.request.urlopen
stood in by an answer whose read1 gives its bytes in pieces and can wait
really; the suite opens no connection).

Each test runs under a recursion limit of 100,000, the limit of the
agent's process: each caller's input at the bound is read, one level
deeper is refused with the refusal the caller gives a text that is no JSON,
and 100,000 levels deep are refused the same way (a session output's
commits as deep as its object's bound lets), before the parser runs.

The scan's own tests read 1 MiB texts of escaped backslashes, escaped
quotes, quotes and empty arrays: the memory loads takes beyond the text,
as tracemalloc traces it (it traces the allocations of CPython's regular
expression engine as of every other part of the interpreter, on Windows and
on POSIX alike), stays below a few times the text's size, and the time
below a bound with its margin; a fuzz of 100,000 texts with a fixed seed
reaches no RecursionError under a recursion limit three levels above what
32 levels need, once the scan lets a text through."""
import base64
import importlib.util
import io
import json
import logging
import os
import random
import sys
import time
import tracemalloc
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

import capability
import cas_resolver
import gas_ledger
import json_bound
import scone_image
import utils
from json_bound import JSON_MAX_DEPTH, NestedTooDeep, loads
from scone_image import NotAnEnclaveImage
from test_bucket_object_bounds import bucket_reader
from test_cas_resolver_recheck import ADDRESS, CERT, MRENCLAVE, SELECTION, _identity
from test_order_bucket import BUCKET
from test_order_object_pins import output
from test_order_run import ORDER
from test_scone_image import BASE, Tree, run
from utils import ListCacheWithTimestamp

NODE = Path(__file__).resolve().parents[1]
DEPTHS = pytest.mark.parametrize("depth", [JSON_MAX_DEPTH, JSON_MAX_DEPTH + 1, 100_000],
                                 ids=["at the bound", "one level deeper", "100,000 levels"])
V1 = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"


@pytest.fixture(autouse=True)
def web3_limit():
    """The interpreter's recursion limit at 100,000, the limit of the
    agent's process, for the test's time."""
    before = sys.getrecursionlimit()
    sys.setrecursionlimit(100_000)
    yield
    sys.setrecursionlimit(before)


def nested(depth, inner="0"):
    """`inner` inside `depth` arrays."""
    return "[" * depth + inner + "]" * depth


def objects(depth):
    """0 inside `depth` objects, each of one key."""
    return '{"a":' * depth + "0" + "}" * depth


def mixed(depth):
    """0 inside `depth` levels that are arrays and objects by turns."""
    opening = "".join("[" if level % 2 else '{"a":' for level in range(depth))
    closing = "".join("]" if level % 2 else "}" for level in reversed(range(depth)))
    return opening + "0" + closing


def in_object(depth, **fields):
    """A JSON object of `fields` with one more key, "x", whose value nests
    to `depth` levels in all."""
    return json.dumps(fields)[:-1] + (", " if fields else "") + '"x": ' + nested(depth - 1) + "}"


def read_whole(depth):
    return depth <= JSON_MAX_DEPTH


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_bound_is_at_most_512():
    assert 5 < JSON_MAX_DEPTH <= 512


@DEPTHS
def test_the_reader_reads_to_the_bound_and_refuses_deeper_before_it_parses(depth):
    for text in (nested(depth), in_object(depth)):
        if read_whole(depth):
            assert loads(text) is not None and loads(text.encode()) == loads(text)
        else:
            with pytest.raises(NestedTooDeep):
                loads(text)
            with pytest.raises(ValueError):
                loads(text.encode("utf-16"))


@DEPTHS
@pytest.mark.parametrize("form", [nested, objects, mixed], ids=["arrays", "objects", "arrays and objects"])
def test_arrays_objects_and_both_mixed_read_alike_as_text_and_as_bytes_in_three_encodings(form, depth):
    text = form(depth)
    for raw in (text, text.encode("utf-8"), text.encode("utf-16"), text.encode("utf-32")):
        if read_whole(depth):
            assert loads(raw) == json.loads(text)
        else:
            with pytest.raises(NestedTooDeep):
                loads(raw)


def test_brackets_in_strings_and_escaped_quotes_are_not_counted():
    text = json.dumps(["[" * 1_000 + '\\"{' * 1_000, {"k": "]" * 10}])
    assert loads(text) == json.loads(text)
    assert loads(nested(JSON_MAX_DEPTH, json.dumps("[\"" * 50))) is not None


# ------------------------------------------------------------ the scan itself

M = 1024 * 1024
# Texts of 1 MiB the scan reads: one string of escaped backslashes, one of
# escaped quotes, a run of quotes, and a run of empty arrays.
MIB_TEXTS = {
    "a string of 2^19 escaped backslashes": '"' + '\\\\' * (M // 2) + '"',
    "a string of 2^19 escaped quotes": '"' + '\\"' * (M // 2) + '"',
    "2^20 quotes": '"' * M,
    "2^19 empty arrays": '[]' * (M // 2),
}
# The memory loads may take beyond the text it is given, as tracemalloc
# traces it: the decoded text and the parsed string are of the text's size
# (1 MiB) at most.
MEMORY_MOST = 8 * M
# The time loads may take for one of those texts: a scan of them took 0.3 to
# 0.4 s (CPython 3.11.5), and the bound leaves a margin of ten times that.
SCAN_SECONDS = 4.0


def peak_beyond(text):
    """The peak of the memory tracemalloc traces, beyond what stood before
    the call, while loads reads `text` (a refusal of the text taken as its
    end)."""
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        try:
            loads(text)
        except ValueError:
            pass
        return tracemalloc.get_traced_memory()[1] - before
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("name", list(MIB_TEXTS))
def test_the_scan_holds_a_fixed_amount_of_memory_whatever_the_text(name):
    assert peak_beyond(MIB_TEXTS[name]) < MEMORY_MOST


@pytest.mark.parametrize("name", list(MIB_TEXTS))
def test_one_mib_of_each_text_is_read_within_its_bound_in_time(name):
    begun = time.perf_counter()
    try:
        loads(MIB_TEXTS[name])
    except ValueError:
        pass
    assert time.perf_counter() - begun < SCAN_SECONDS


def least_limit_for_32_levels():
    """The least recursion limit under which json.loads reads 32 nested
    arrays and 32 nested objects at this depth of the stack."""
    def parses(text, limit):
        before = sys.getrecursionlimit()
        try:
            sys.setrecursionlimit(limit)
            json.loads(text)
            return True
        except RecursionError:
            # The limit is below the stack's depth here, or json's parse
            # passed it.
            return False
        finally:
            sys.setrecursionlimit(before)

    limit = 20
    while not (parses("[" * 32 + "]" * 32, limit) and parses('{"a":' * 32 + "1" + "}" * 32, limit)):
        limit += 1
    return limit


# The pieces of the fuzz: brackets, braces, quotes, escapes and their mixes.
PIECES = ['[', ']', '{', '}', '"', '\\', ',', ':', '1', 'a', ' ', '\n', '\\"', '\\\\', '"a":', '[[', '{"a":[',
          '"]"', '"[', 'u', '\\u005b', '\\u0022']


def test_no_text_the_scan_lets_through_reaches_the_recursion_limit_a_few_levels_above_32():
    low = least_limit_for_32_levels() + 3
    draw = random.Random(5)
    through = 0
    for round_ in range(100_000):
        text = "".join(draw.choice(PIECES) for _ in range(draw.randint(1, 120)))
        if round_ % 4 == 0:
            text = "[" * draw.randint(0, 60) + text
        if round_ % 7 == 0:
            text = '{"k":' * draw.randint(0, 60) + text
        if round_ % 5 == 0:
            text = "]" * draw.randint(0, 60) + text
        before = sys.getrecursionlimit()
        sys.setrecursionlimit(low)
        try:
            loads(text)
            through += 1
        except NestedTooDeep:
            pass
        except ValueError:
            through += 1
        finally:
            sys.setrecursionlimit(before)
    assert through > 50_000


def nest(depth):
    """A value `depth` + 1 levels deep whose strings hold brackets, quotes
    and backslashes."""
    value = "x]\"[{\\"
    for index in range(depth):
        value = [value, {"k\\\"[": index}] if index % 2 else {"a[\"": value, "b": []}
    return value


def test_values_to_31_levels_with_marks_inside_their_strings_read_alike_in_every_form():
    for depth in range(0, 31):
        value = nest(depth)
        for dump in (json.dumps(value), json.dumps(value, ensure_ascii=False, indent=1)):
            for raw in (dump, dump.encode(), dump.encode("utf-16"), dump.encode("utf-32-le")):
                assert loads(raw) == value


@DEPTHS
def test_an_image_manifest_nested_deeper_than_the_bound_is_not_json_this_verification_reads(depth):
    tree = Tree()
    manifest = tree.blob(in_object(depth, schemaVersion=2).encode())
    tree.files[f"{BASE}/repositories/etny-securelock/_manifests/tags/latest/current/link"] = manifest.encode()
    with pytest.raises(NotAnEnclaveImage) as refused:
        run(tree)
    assert ("not JSON" in str(refused.value)) == (not read_whole(depth))


@DEPTHS
def test_a_pin_cache_file_nested_deeper_than_the_bound_is_set_aside(tmp_path, depth):
    path = tmp_path / "ipfs_cache.txt"
    path.write_text(json.dumps({V1: {"timestamp": 1000}})[:-2] + ', "x": ' + nested(depth - 2) + "}}",
                    encoding="utf-8")
    cache = ListCacheWithTimestamp(10, path, logging.getLogger("json-bound"))
    unreadable = [name for name in os.listdir(tmp_path) if name.endswith(".unreadable")]
    if read_whole(depth):
        assert cache.get_values == [V1] and unreadable == []
    else:
        assert cache.get_values == [] and len(unreadable) == 1


COMMIT_NAME = '"session.commit.0.json"'


# The commits object is read up to SESSION_OUTPUT_COMMITS_MAX_BYTES, which
# holds at most 16,372 levels around one name: one deeper text is not read
# whole, and no parse is made of it.
@pytest.mark.parametrize("depth", [JSON_MAX_DEPTH, JSON_MAX_DEPTH + 1,
                                   (utils.SESSION_OUTPUT_COMMITS_MAX_BYTES - len(COMMIT_NAME)) // 2],
                         ids=["at the bound", "one level deeper", "as deep as the object's bound lets"])
def test_a_session_outputs_commits_nested_deeper_than_the_bound_name_no_commit(agent, tmp_path, depth):
    objects = output(0, b"an output")
    objects["session.output.0.commits"] = nested(depth, COMMIT_NAME).encode()
    assert len(objects["session.output.0.commits"]) <= utils.SESSION_OUTPUT_COMMITS_MAX_BYTES
    node, client, pins = bucket_reader(agent, objects, tmp_path)
    staged = node._EtnyPoXNode__session_staged_outputs(BUCKET, ORDER, {"proof_next": 0})
    assert len(staged) == 1
    assert (staged[0][3] != []) == read_whole(depth)


AUTHORIZATION = {"enclave": "0x" + "ab" * 20, "keyHash": "0x" + "cd" * 32, "cid": V1, "expectedVersion": 1,
                 "relayNonce": 2, "nonce": 3, "signature": "0x" + "ef" * 65}


@DEPTHS
def test_a_staged_authorization_nested_deeper_than_the_bound_is_malformed(depth):
    raw = in_object(depth, **AUTHORIZATION).encode()
    if read_whole(depth):
        assert gas_ledger.parse_authorization(raw)[0] == AUTHORIZATION["enclave"]
    else:
        with pytest.raises(ValueError):
            gas_ledger.parse_authorization(raw)


@DEPTHS
def test_a_time_statement_nested_deeper_than_the_bound_is_not_json(depth):
    with pytest.raises(ValueError) as refused:
        capability.parse_capability_time_etny(in_object(depth, validator="x") + "\n" + "{}\n")
    assert ("is not JSON" in str(refused.value)) == (not read_whole(depth))


class Answer(io.BytesIO):
    """An HTTP answer of urllib.request.urlopen: its body, and its
    headers' charset."""

    def info(self):
        return type("Headers", (), {"get_param": staticmethod(lambda name: "utf-8")})()


@DEPTHS
def test_a_cas_identity_nested_deeper_than_the_bound_is_refused(monkeypatch, depth):
    body = in_object(depth, mrenclave="00").encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=None: Answer(body))
    if read_whole(depth):
        assert cas_resolver._fetch_identity("cas.example", 1)["mrenclave"] == "00"
    else:
        with pytest.raises(ValueError):
            cas_resolver._fetch_identity("cas.example", 1)


@DEPTHS
def test_a_location_answer_nested_deeper_than_the_bound_gives_no_location(monkeypatch, depth):
    body = in_object(depth, loc="45.7,21.2").encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=None: Answer(body))
    assert utils.get_node_geo() == ("45.7,21.2" if read_whole(depth) else "")


# ------------------------------------------------- the two remote answers

class Served:
    """An answer of urllib.request.urlopen: read1(n) gives at most `n`
    bytes of `body`, at most `piece` a call, each after `wait` seconds,
    really; where `body` is None its pieces are spaces with no end. `given`
    counts the bytes given; its header names the charset `charset`."""

    def __init__(self, body, piece=1_000, wait=0.0, charset="utf-8"):
        self.body, self.piece, self.wait, self.charset = body, piece, wait, charset
        self.given = 0

    def read1(self, n=-1):
        time.sleep(self.wait)
        n = self.piece if n < 0 else min(n, self.piece)
        chunk = b" " * n if self.body is None else self.body[self.given:self.given + n]
        self.given += len(chunk)
        return chunk

    def info(self):
        charset = self.charset
        return type("Headers", (), {"get_param": staticmethod(lambda name: charset)})()

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def serving(monkeypatch, answers):
    """urllib.request.urlopen stood in: the answer of a URL is
    answers[its host] (Served); returns the list of (url, timeout) of each
    request opened."""
    opened = []

    def urlopen(url, timeout=None):
        opened.append((url, timeout))
        return answers[urllib.parse.urlsplit(url).hostname]

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return opened


def padded(value, size):
    """The JSON text of `value`, spaces after it up to `size` bytes."""
    text = json.dumps(value).encode()
    assert len(text) <= size
    return text + b" " * (size - len(text))


IDENTITY = _identity()
IDENTITY_MOST = 4_000
SECONDS = 0.5
# Pieces of spaces with no end, one every tenth of the bound in time.
ENDLESS = dict(body=None, piece=10, wait=SECONDS / 10)


@pytest.fixture
def small_identity(monkeypatch):
    monkeypatch.setattr(cas_resolver, "CAS_IDENTITY_MAX_BYTES", IDENTITY_MOST)


def test_a_cas_answer_of_its_bound_is_read_and_one_byte_more_is_refused(monkeypatch, small_identity):
    at, past = Served(padded(IDENTITY, IDENTITY_MOST)), Served(padded(IDENTITY, IDENTITY_MOST + 1))
    opened = serving(monkeypatch, {"at.example": at, "past.example": past})
    assert cas_resolver._fetch_identity("at.example", SECONDS, 9081) == IDENTITY
    with pytest.raises(ValueError):
        cas_resolver._fetch_identity("past.example", SECONDS, 9081)
    assert past.given == IDENTITY_MOST + 1
    assert opened == [("http://at.example:9081/validator/identity", SECONDS),
                      ("http://past.example:9081/validator/identity", SECONDS)]


def test_a_cas_answer_whose_pieces_never_end_is_ended_at_its_bound_in_time(monkeypatch, small_identity):
    serving(monkeypatch, {"slow.example": Served(**ENDLESS)})
    begun = time.monotonic()
    with pytest.raises(TimeoutError):
        cas_resolver._fetch_identity("slow.example", SECONDS, 9081)
    assert SECONDS <= time.monotonic() - begun < SECONDS + ENDLESS["wait"] + 0.15


class Registry:
    """web3 as resolve_cas reads a ValidatorRegistry and its CasKeyStore:
    one active validator, ADDRESS, of the measurement MRENCLAVE and the
    certificate hash CERT, whose endpoints are `multiaddrs`."""

    def __init__(self, multiaddrs):
        self.multiaddrs = multiaddrs
        self.eth = SimpleNamespace(contract=self.contract)
        self.ens = SimpleNamespace(address=lambda name: None)

    @staticmethod
    def to_checksum_address(address):
        return address

    def contract(self, address, abi):
        calls = {"validatorCount": lambda: 1, "keyStore": lambda: "0xstore", "validatorSet": lambda index: ADDRESS,
                 "isValidator": lambda validator: True,
                 "validators": lambda validator: (bytes.fromhex(MRENCLAVE), bytes.fromhex(CERT), True, 0, 0, 1,
                                                  ADDRESS),
                 "ensNamesOf": lambda validator: [], "multiaddrsOf": lambda validator: list(self.multiaddrs)}
        return SimpleNamespace(caller=lambda: SimpleNamespace(**calls))


# The endpoints of one validator, each answering otherwise: its answer one
# byte past the bound, an answer whose pieces never end, an answer nested
# one level past the reader's depth, and one that attests.
ENDPOINTS = {
    "10.0.0.1": lambda: Served(padded(IDENTITY, IDENTITY_MOST + 1)),
    "10.0.0.2": lambda: Served(**ENDLESS),
    "10.0.0.3": lambda: Served(nested(JSON_MAX_DEPTH + 1).encode()),
    "10.0.0.4": lambda: Served(padded(IDENTITY, IDENTITY_MOST)),
}


def test_resolve_cas_passes_over_an_answer_too_long_too_late_or_too_deep_and_selects_the_next(monkeypatch,
                                                                                             small_identity):
    opened = serving(monkeypatch, {host: answer() for host, answer in ENDPOINTS.items()})
    selection = cas_resolver.resolve_cas(Registry([f"/ip4/{host}/tcp/19765" for host in ENDPOINTS]), "0xregistry",
                                         logging.getLogger("json-bound"), probe_timeout=SECONDS, start_at=0)
    assert selection["host"] == "10.0.0.4" and selection["address"] == ADDRESS
    assert [urllib.parse.urlsplit(url).hostname for url, _ in opened] == list(ENDPOINTS)


@pytest.mark.parametrize("host", list(ENDPOINTS))
def test_recheck_cas_keeps_a_selection_only_while_its_answer_is_read(monkeypatch, small_identity, host):
    serving(monkeypatch, {host: ENDPOINTS[host]()})
    kept = dict(SELECTION, host=host, port=19765, mrenclave=MRENCLAVE, cert_hash=CERT)
    assert cas_resolver.recheck_cas(kept, SECONDS, logging.getLogger("json-bound")) is (host == "10.0.0.4")


LOCATION = {"ip": "192.0.2.1", "city": "Cluj-Napoca", "loc": "46.7712,23.6236", "timezone": "Europe/Bucharest"}
GEO_MOST = 2_000


@pytest.fixture
def small_geo(monkeypatch):
    monkeypatch.setattr(utils, "NODE_GEO_MAX_BYTES", GEO_MOST)
    monkeypatch.setattr(utils, "NODE_GEO_SECONDS", SECONDS)


@pytest.mark.parametrize("answer, location", [
    (lambda: Served(padded(LOCATION, GEO_MOST)), LOCATION["loc"]),
    (lambda: Served(padded(LOCATION, GEO_MOST + 1)), ""),
    (lambda: Served(**ENDLESS), ""),
    (lambda: Served(nested(100_000).encode()), ""),
    (lambda: Served(in_object(JSON_MAX_DEPTH + 1, loc=LOCATION["loc"]).encode()), ""),
    (lambda: Served(base64.b64encode(json.dumps(LOCATION).encode()), charset="base64"), ""),
    (lambda: Served(json.dumps(LOCATION).encode(), charset="base64"), LOCATION["loc"]),
], ids=["of its bound", "one byte past its bound", "pieces with no end", "100,000 levels",
        "one level past the reader's depth", "base64 bytes whose header names base64",
        "JSON whose header names base64"])
def test_the_location_answer_is_read_within_its_bounds_and_by_no_charset_its_header_names(monkeypatch, small_geo,
                                                                                         answer, location):
    served = answer()
    opened = serving(monkeypatch, {"ipinfo.io": served})
    begun = time.monotonic()
    assert utils.get_node_geo() == location
    assert time.monotonic() - begun < SECONDS + ENDLESS["wait"] + 0.15
    assert opened == [("https://ipinfo.io/json", SECONDS)] and served.given <= GEO_MOST + 1


def test_a_manifest_one_byte_past_its_bound_does_not_reach_the_reader(monkeypatch):
    read = []
    reader = json_bound.loads
    monkeypatch.setattr(json_bound, "loads", lambda raw: read.append(len(raw)) or reader(raw))
    tree = Tree()
    manifest = tree.blob(padded({"schemaVersion": 2}, scone_image.MANIFEST_MAX_BYTES + 1))
    tree.files[f"{BASE}/repositories/etny-securelock/_manifests/tags/latest/current/link"] = manifest.encode()
    with pytest.raises(NotAnEnclaveImage, match="larger than"):
        run(tree)
    assert all(size <= scone_image.MANIFEST_MAX_BYTES for size in read)
