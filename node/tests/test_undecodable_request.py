"""A DO request one of whose metadata strings is not UTF-8 is skipped by the
request loop (process_dp_request) at the first read that answers so: one log
line, its id kept in doreq_cache.txt, no further read in a later pass or
after a restart, and every other request of the pass judged. A read that
fails in any other way is tried 20 times and then ends the pass, an HTTP
answer whose body is not UTF-8 among them.

The node is test_request_cids' (an EtnyPoXNode built without __init__); its
PoX is a web3 contract on the agent's own ABI, over a provider that opens no
socket and answers each eth_call with the ABI encoding of the answer, which
web3 decodes."""
import itertools
import json
import logging
from pathlib import Path

import pytest
from eth_abi import encode
from web3 import Web3
from web3.providers.base import JSONBaseProvider

import config
from test_request_cids import (CACHES, CODE, INPUT, NODE_ADDRESS, Chain, agent, intake, metadata,  # noqa: F401
                               refused_lines)

POX = Web3.to_checksum_address("0x" + "33" * 20)
OTHER_NODE = b"0x" + b"44" * 20
# What an RPC answers in place of a result: an error object, and the body of
# an HTTP 200 answer that is not UTF-8.
RPC_ERROR = json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32005, "message": "limit exceeded"}}).encode()
LATIN_1_PAGE = "<html>Serveur occup\u00e9</html>".encode("latin-1")
ATTEMPTS = 20


def contract_on(w3, address, abi_path, names):
    """The web3 contract at `address` on the functions and events `names` of
    the agent's ABI file `abi_path`."""
    abi = [entry for entry in json.loads(Path(abi_path).read_text()) if entry.get("name") in names]
    return w3.eth.contract(address=address, abi=abi)


def returned(function, values):
    """The bytes `function` (a web3 contract function) returns for `values`,
    each string given as its bytes: string and bytes have one encoding."""
    return encode([output["type"].replace("string", "bytes") for output in function.abi["outputs"]], values)


class Body(bytes):
    """The body of an RPC's HTTP answer, taken as it stands."""


class Provider(JSONBaseProvider):
    """An RPC that answers `method` with `answer(method, params)`, the params
    as their JSON reads: the result (bytes as their hex text), or a whole
    Body in the answer's place."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def make_request(self, method, params):
        params = json.loads(self.encode_rpc_request(method, params))["params"]
        result = b"\x01" if method == "eth_chainId" else self.answer(method, params)
        if not isinstance(result, Body):
            result = "0x" + result.hex() if isinstance(result, bytes) else result
            result = json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
        return self.decode_rpc_response(bytes(result))


class Pox(Chain):
    """test_request_cids' PoX behind a web3 contract (`contract`): the
    requests' metadata are `requests`, the strings as bytes. `reads` holds
    the request id of each eth_call of _getDORequestMetadata, `passes` counts
    those of _getDORequestsCount; `bodies` ({id: iterable}) gives a Body for
    each of the first calls for a request's metadata, or None for a call its
    strings answer, as they answer every later one."""

    def __init__(self, requests, bodies=None):
        super().__init__(requests)
        self.reads = []
        self.passes = 0
        self.bodies = {request: iter(given) for request, given in (bodies or {}).items()}
        self.w3 = Web3(Provider(self.answer))
        self.contract = contract_on(self.w3, POX, config.abi_filepath, (
            "_getDPRequest", "_getDORequestsCount", "_getDORequest", "_getDORequestMetadata"))

    def answer(self, method, params):
        function, arguments = self.contract.decode_function_input(params[0]["data"])
        if function.fn_name == "_getDORequestsCount":
            self.passes += 1
            return returned(function, [self._getDORequestsCount()])
        (request,) = arguments.values()
        if function.fn_name == "_getDORequestMetadata":
            self.reads.append(request)
            body = next(self.bodies.get(request, iter(())), None)
            if body is not None:
                return body
        return returned(function, getattr(self, function.fn_name)(request))


def honest(**strings):
    """test_request_cids' metadata, each string as its UTF-8 bytes."""
    client, *texts = metadata(**strings)
    return (client, *(text.encode() for text in texts))


def with_bytes(field, added=b"\xff"):
    """An honest request's metadata whose metadata`field` ends with `added`."""
    return tuple(value + added if index == field else value for index, value in enumerate(honest()))


def pinned_elsewhere():
    return (*honest()[:4], OTHER_NODE)


def walk(agent, monkeypatch, tmp_path, pox, passes=None):
    """test_request_cids.intake of a node on `pox`'s web3 contract. Returns
    (node, placements)."""
    def setup(node):
        node._EtnyPoXNode__etny = pox.contract
        node._EtnyPoXNode__w3 = pox.w3
        node._EtnyPoXNode__address = NODE_ADDRESS

    node, _, placements = intake(agent, monkeypatch, tmp_path, pox, passes=passes, setup=setup)
    return node, placements


def skipped(request):
    return f"Skipping DO Request {request}: one of its metadata strings is not UTF-8"


def cached(tmp_path):
    return sorted(json.loads((tmp_path / CACHES / "doreq_cache.txt").read_text()))


@pytest.mark.parametrize("field", [1, 2, 3, 4])
def test_the_requests_on_both_sides_of_one_that_is_not_utf8_are_judged_and_the_oldest_is_placed(
        agent, monkeypatch, tmp_path, caplog, field):
    caplog.set_level(logging.INFO)
    pox = Pox([honest(), with_bytes(field), pinned_elsewhere()])
    _, placements = walk(agent, monkeypatch, tmp_path, pox)
    assert placements == [0] and pox.passes == 1
    # The read of request 1, and the call its undecoded bytes are looked for in.
    assert pox.reads == [2, 1, 1, 0] and pox.events.count("_getDORequest(1)") == 1
    assert refused_lines(caplog) == [skipped(1)]
    # Request 2 is cached as pinned to another node.
    assert cached(tmp_path) == [1, 2]


@pytest.mark.parametrize("added", [b"\xff", b"\xe2\x82", b"\xed\xa0\x80"],
                         ids=["a byte of no character", "a character cut off", "a surrogate"])
@pytest.mark.parametrize("field", [1, 2, 3, 4])
def test_a_request_that_is_not_utf8_is_read_in_one_pass_alone_and_not_after_a_restart(
        agent, monkeypatch, tmp_path, caplog, field, added):
    caplog.set_level(logging.INFO)
    requests = [honest(tree="orders"), with_bytes(field, added), pinned_elsewhere()]
    pox = Pox(requests)
    _, placements = walk(agent, monkeypatch, tmp_path, pox, passes=4)
    assert placements == [] and pox.passes == 4
    assert pox.reads == [2, 1, 1, 0]
    assert refused_lines(caplog) == [
        skipped(1), "Skipping DO Request 0: its image tree (metadata1 field 1) is not a CID in canonical text"]
    assert cached(tmp_path) == [0, 1, 2]
    # Another node object, its cache read from doreq_cache.txt, and a request
    # created since.
    caplog.clear()
    restarted = Pox([*requests, honest()])
    node, placements = walk(agent, monkeypatch, tmp_path, restarted)
    assert placements == [3] and restarted.reads == [3]
    assert refused_lines(caplog) == [] and sorted(node.doreq_cache.get_values) == [0, 1, 2]


def test_a_newer_request_the_pass_takes_after_the_one_that_is_not_utf8_is_placed(agent, monkeypatch, tmp_path, caplog):
    # With these ids cached the pass takes request 3 before request 8.
    caplog.set_level(logging.INFO)
    (tmp_path / CACHES).mkdir()
    (tmp_path / CACHES / "doreq_cache.txt").write_text(json.dumps([0, 1, 2, 4, 5, 6, 7]))
    pox = Pox([with_bytes(1) if request == 3 else honest() for request in range(9)])
    _, placements = walk(agent, monkeypatch, tmp_path, pox)
    assert placements == [8] and pox.passes == 1
    assert pox.reads == [3, 3, 8] and refused_lines(caplog) == [skipped(3)]


@pytest.mark.parametrize("body", [RPC_ERROR, LATIN_1_PAGE], ids=["an RPC error", "an HTTP page that is not UTF-8"])
def test_a_read_that_fails_otherwise_is_tried_20_times_and_ends_the_pass(agent, monkeypatch, tmp_path, caplog, body):
    caplog.set_level(logging.INFO)
    pox = Pox([honest(), honest(), pinned_elsewhere()], bodies={1: itertools.repeat(Body(body))})
    _, placements = walk(agent, monkeypatch, tmp_path, pox, passes=3)
    # The loop ended by itself in its first pass; request 0 was not reached.
    assert placements == [] and pox.passes == 1 and pox.events.count("_getDORequest(0)") == 0
    assert pox.events.count("_getDORequest(1)") == ATTEMPTS
    # After each read a page ended, the call its bytes are looked for in gets
    # a page too.
    assert pox.reads == [2] + [1] * (ATTEMPTS if body is RPC_ERROR else 2 * ATTEMPTS)
    assert refused_lines(caplog) == [] and cached(tmp_path) == [2]
    assert caplog.messages[-1] == (f"Failed to fetch DORequest/metadata after {ATTEMPTS} attempts; skipping to next DO "
                                   f"request")


@pytest.mark.parametrize("bodies", [[RPC_ERROR], [LATIN_1_PAGE], [LATIN_1_PAGE, LATIN_1_PAGE, RPC_ERROR]],
                         ids=["an RPC error", "a page", "two pages and an error"])
def test_a_request_read_after_a_failed_read_is_judged_as_any_other(agent, monkeypatch, tmp_path, caplog, bodies):
    caplog.set_level(logging.INFO)
    pox = Pox([honest(), pinned_elsewhere()], bodies={0: map(Body, bodies)})
    _, placements = walk(agent, monkeypatch, tmp_path, pox)
    assert placements == [0] and pox.passes == 1
    assert refused_lines(caplog) == [] and cached(tmp_path) == [1]


@pytest.mark.parametrize("body", [RPC_ERROR, LATIN_1_PAGE], ids=["an RPC error", "a page"])
def test_a_request_that_is_not_utf8_whose_second_call_fails_is_skipped_at_the_next_try(
        agent, monkeypatch, tmp_path, caplog, body):
    caplog.set_level(logging.INFO)
    pox = Pox([honest(), with_bytes(1)], bodies={1: [None, Body(body)]})
    _, placements = walk(agent, monkeypatch, tmp_path, pox)
    assert placements == [0] and pox.reads == [1, 1, 1, 1, 0]
    assert refused_lines(caplog) == [skipped(1)]


@pytest.mark.parametrize("strings", [
    {"image": f"{metadata()[1]}\u00e9"}, {"code_metadata": f"v3:{CODE}:na\u00efve \u2713"},
    {"data_metadata": f"v3:{INPUT}:\u6570\u636e \U0001f512"}], ids=["metadata1", "metadata2", "metadata3"])
def test_a_request_whose_text_is_utf8_beyond_ascii_is_placed(agent, monkeypatch, tmp_path, caplog, strings):
    caplog.set_level(logging.INFO)
    pox = Pox([honest(**strings)])
    _, placements = walk(agent, monkeypatch, tmp_path, pox)
    assert placements == [0] and pox.reads == [0] and refused_lines(caplog) == []


def test_a_request_whose_node_field_is_utf8_beyond_ascii_is_cached_as_pinned_to_another_node(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    pox = Pox([(*honest()[:4], "n\u0153ud".encode())])
    _, placements = walk(agent, monkeypatch, tmp_path, pox, passes=3)
    assert placements == [] and pox.reads == [0]
    assert refused_lines(caplog) == [] and cached(tmp_path) == [0]
