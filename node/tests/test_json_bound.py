"""The reader of nested JSON (json_bound.loads, JSON_MAX_DEPTH) and each
parse that goes through it: scone_image._manifest (an image tree's
manifest), etny-node.py __session_staged_outputs (a session output's
commits object), gas_ledger.parse_authorization (a staged authorization),
capability.parse_capability_time_etny (a capability's time statements),
cas_resolver._fetch_identity (a CAS's answer, and recheck_cas, which takes
it) and utils.get_node_geo (ipinfo.io's answer). A text whose arrays and
objects nest deeper than JSON_MAX_DEPTH outside its strings is refused, as
a text that is no JSON is, by a scan before the parser runs.

Each test runs under a recursion limit of 100,000, the limit of the
agent's process (importing web3 sets it): each caller's input at the bound
is read, one level deeper is refused with the refusal the caller gives a
text that is no JSON, and 100,000 levels deep are refused the same way.

The scan's own tests read 1 MiB texts of escaped backslashes, escaped
quotes, quotes and empty arrays: the memory loads takes beyond the text,
as tracemalloc traces it (it traces the allocations of CPython's regular
expression engine as of every other part of the interpreter, on Windows and
on POSIX alike), stays below a few times the text's size, and the time
below a bound with its margin; a fuzz of 100,000 texts with a fixed seed
reaches no RecursionError under a recursion limit three levels above what
32 levels need, once the scan lets a text through."""
import importlib.util
import io
import json
import logging
import random
import sys
import time
import tracemalloc
from pathlib import Path

import pytest

import capability
import cas_resolver
import gas_ledger
import utils
from json_bound import JSON_MAX_DEPTH, NestedTooDeep, loads
from scone_image import NotAnEnclaveImage
from test_cas_resolver_recheck import SELECTION, _identity
from test_scone_image import BASE, Tree, run

NODE = Path(__file__).resolve().parents[1]
DEPTHS = pytest.mark.parametrize("depth", [JSON_MAX_DEPTH, JSON_MAX_DEPTH + 1, 100_000],
                                 ids=["at the bound", "one level deeper", "100,000 levels"])
V1 = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"


@pytest.fixture(autouse=True)
def web3_limit():
    """The interpreter's recursion limit at 100,000, as importing web3 sets
    it on a node, for the test's time."""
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
    spec = importlib.util.spec_from_file_location("etny_node_json_bound", NODE / "etny-node.py")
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
TEXTS_OF_ONE_MIB = {
    "a string of 2^19 escaped backslashes": '"' + '\\\\' * (M // 2) + '"',
    "a string of 2^19 escaped quotes": '"' + '\\"' * (M // 2) + '"',
    "2^20 quotes": '"' * M,
    "2^19 empty arrays": '[]' * (M // 2),
}
# The memory loads may take beyond the text it is given, as tracemalloc
# traces it: the decoded text and the parsed string are of the text's size
# (1 MiB) at most.
MEMORY_MOST = 8 * M
# The time loads may take for one of those texts: it took 0.4 to 0.5 s for
# each of them on a workstation's CPython 3.11.5, and the bound leaves a
# margin of eight times that.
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


@pytest.mark.parametrize("name", list(TEXTS_OF_ONE_MIB))
def test_the_scan_holds_a_fixed_amount_of_memory_whatever_the_text(name):
    assert peak_beyond(TEXTS_OF_ONE_MIB[name]) < MEMORY_MOST


@pytest.mark.parametrize("name", list(TEXTS_OF_ONE_MIB))
def test_one_mib_of_each_text_is_read_within_its_bound_in_time(name):
    begun = time.perf_counter()
    try:
        loads(TEXTS_OF_ONE_MIB[name])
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


# ------------------------------------------------------------ the six callers

@DEPTHS
def test_an_image_manifest_nested_deeper_than_the_bound_is_not_json_this_verification_reads(depth):
    tree = Tree()
    manifest = tree.blob(in_object(depth, schemaVersion=2).encode())
    tree.files[f"{BASE}/repositories/etny-securelock/_manifests/tags/latest/current/link"] = manifest.encode()
    with pytest.raises(NotAnEnclaveImage) as refused:
        run(tree)
    assert ("not JSON" in str(refused.value)) == (not read_whole(depth))


class Bucket:
    """An order's bucket as SwiftStreamService.get_file_content answers it:
    (True, the object's text) for an object it holds, (False, None) for one
    it does not."""

    def __init__(self, objects):
        self.objects = objects

    def get_file_content(self, bucket_name, file_name):
        if file_name in self.objects:
            return True, self.objects[file_name]
        return False, None


COMMIT_NAME = '"session.commit.0.json"'
# A staged output proof, v1:<seq>:<orderId>:<ack>:<status>:<code>:<cid>:<sha256>:<sig>, whose output has no
# ciphertext (no cid).
PROOF = "v1:0:7:0:ok:0::" + "00" * 32 + ":" + "11" * 65


@DEPTHS
def test_a_session_outputs_commits_nested_deeper_than_the_bound_name_no_commit(agent, depth):
    node = object.__new__(agent.EtnyPoXNode)
    node.swift_stream_service = Bucket({"session.output.0.proof": PROOF,
                                        "session.output.0.commits": nested(depth, COMMIT_NAME)})
    staged = node._EtnyPoXNode__session_staged_outputs("bucket", 7, {"proof_next": 0})
    assert len(staged) == 1 and staged[0][:3] == (0, PROOF, "ok")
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
    monkeypatch.setattr(cas_resolver.urllib.request, "urlopen", lambda url, timeout=None: Answer(body))
    if read_whole(depth):
        assert cas_resolver._fetch_identity("cas.example", 1)["mrenclave"] == "00"
    else:
        with pytest.raises(ValueError):
            cas_resolver._fetch_identity("cas.example", 1)


@DEPTHS
def test_a_kept_cas_whose_identity_nests_deeper_than_the_bound_is_resolved_again(monkeypatch, caplog, depth):
    body = in_object(depth, **_identity()).encode()
    monkeypatch.setattr(cas_resolver.urllib.request, "urlopen", lambda url, timeout=None: Answer(body))
    with caplog.at_level(logging.INFO, logger="json-bound"):
        kept = cas_resolver.recheck_cas(SELECTION, 7, logging.getLogger("json-bound"))
    assert kept is read_whole(depth)
    assert ("did not answer" in caplog.text) == (not read_whole(depth))


@DEPTHS
def test_a_location_answer_nested_deeper_than_the_bound_gives_no_location(monkeypatch, depth):
    body = in_object(depth, loc="45.7,21.2").encode()
    monkeypatch.setattr(utils.urllib.request, "urlopen", lambda url, timeout=None: Answer(body))
    assert utils.get_node_geo() == ("45.7,21.2" if read_whole(depth) else "")
