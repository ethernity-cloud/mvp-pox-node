"""record_request: the members of the approvals contract and the request
POST /validator/record (pox-smart-contract-litvm spec/record-request.json).
The members are the approvals contract's seats, its registry's set epoch
and each seat's REST endpoints as cas_resolver takes a CAS's, read on the
chain stand-in, each endpoint's URL naming the address it is asked at
(test_member_addresses holds those addresses); the exchange posts the
request's JSON, follows no
redirect, takes a refusal's status and body as an answer's, and ends an
answer that passes its bytes or its time."""
import email.message
import io
import json
import time
import urllib.error
import urllib.request
import urllib.response

import pytest
from web3 import Web3

import cas_resolver
import record_request
from chain_stand_in import Chain, Contract, abi_of
from litvm_spec import module_specs

REQUEST = module_specs("record-request.json")
URL = "http://198.51.100.7:9081/validator/record"
TEXT = json.dumps(REQUEST["vectors"]["main"]["body"], separators=(",", ":"))
ANSWER = REQUEST["vectors"]["answers"][0]


class Body:
    """An open answer as urllib's opener gives it: its status, and its body
    in `pieces` read one a read1, each after `wait` seconds; `endless`
    repeats the last piece for good."""

    def __init__(self, status, pieces, wait=0.0, endless=False):
        self.status, self.pieces, self.wait, self.endless = status, list(pieces), wait, endless
        self.reads = 0

    def getcode(self):
        return self.status

    def read1(self, most):
        self.reads += 1
        if self.wait:
            time.sleep(self.wait)
        if not self.pieces:
            return b""
        piece = self.pieces[0] if self.endless and len(self.pieces) == 1 else self.pieces.pop(0)
        return piece[:most]

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Opener:
    """An opener whose open() answers `answer`, or raises `raises`; the
    requests it was given are recorded with their time-outs."""

    def __init__(self, answer=None, raises=None):
        self.answer, self.raises, self.opened = answer, raises, []

    def open(self, request, timeout):
        self.opened.append((request, timeout))
        if self.raises is not None:
            raise self.raises
        return self.answer


def test_the_route_and_its_bounds():
    assert REQUEST["request"]["method"] == "POST" and REQUEST["request"]["path"] == record_request.RECORD_PATH
    assert "20 s each" in REQUEST["node"]["steps"][3]
    assert record_request.EXCHANGE_SECONDS == 20 and record_request.ANSWER_MAX_BYTES == 4096


def test_an_answer_is_its_status_and_its_json():
    opener = Opener(Body(200, [json.dumps(ANSWER).encode()]))
    assert record_request.exchange(URL, TEXT, opener) == (200, ANSWER)
    (request, timeout), = opener.opened
    assert request.get_method() == "POST" and request.full_url == URL and timeout == 20
    assert request.data == TEXT.encode("utf-8") and request.get_header("Content-type") == "application/json"


def test_a_refusal_is_answered_with_its_status_and_its_body():
    refusal = {"error": "the bond of one offer is not held", "refused": "bond"}
    refused = urllib.error.HTTPError(URL, 403, "Forbidden", email.message.Message(),
                                     io.BytesIO(json.dumps(refusal).encode()))
    assert record_request.exchange(URL, TEXT, Opener(raises=refused)) == (403, refusal)


def test_a_late_answer_is_no_answer():
    body = Body(200, [b" "], wait=0.05, endless=True)
    begun = time.monotonic()
    with pytest.raises(record_request.NoAnswer, match="not read within 0.3 s"):
        record_request.exchange(URL, TEXT, Opener(body), seconds=0.3)
    assert time.monotonic() - begun < 1.5


def test_an_endless_answer_is_no_answer_past_its_bytes():
    body = Body(200, [b" " * 1000], endless=True)
    with pytest.raises(record_request.NoAnswer, match="more than 4096 bytes"):
        record_request.exchange(URL, TEXT, Opener(body))
    # At most the bound and one byte were read.
    assert body.reads == 5


def test_an_answer_of_4096_bytes_is_read():
    text = json.dumps(ANSWER)
    padded = (text + " " * (4096 - len(text))).encode()
    assert record_request.exchange(URL, TEXT, Opener(Body(200, [padded]))) == (200, ANSWER)


def test_a_number_of_more_than_twenty_digits_or_with_a_fraction_is_null_and_not_converted():
    body = (b'{"refused":"expiry","latest":' + b"9" * 3900 + b',"reason":1.5,"version":1e999999,"setEpoch":'
            + b"9" * 20 + b',"expiry":-' + b"9" * 20 + b"}")
    begun = time.monotonic()
    assert record_request.exchange(URL, TEXT, Opener(Body(403, [body]))) == (403, {
        "refused": "expiry", "latest": None, "reason": None, "version": None, "setEpoch": 10 ** 20 - 1,
        "expiry": -(10 ** 20 - 1)})
    assert time.monotonic() - begun < 1


def test_a_body_that_is_no_json_and_a_connection_that_fails_are_no_answer():
    with pytest.raises(record_request.NoAnswer, match="JSONDecodeError"):
        record_request.exchange(URL, TEXT, Opener(Body(200, [b"<html>"])))
    with pytest.raises(record_request.NoAnswer, match="URLError"):
        record_request.exchange(URL, TEXT, Opener(raises=urllib.error.URLError("refused")))


class Redirecting(urllib.request.HTTPHandler):
    """urllib's HTTP handler without a socket: the record route answers 302
    to /elsewhere, which answers the answer of the vectors."""

    def http_open(self, req):
        headers = email.message.Message()
        if req.selector == record_request.RECORD_PATH:
            headers["Location"] = "/elsewhere"
            answer = urllib.response.addinfourl(io.BytesIO(b""), headers, req.full_url, 302)
            answer.msg = "Found"
        else:
            answer = urllib.response.addinfourl(io.BytesIO(json.dumps(ANSWER).encode()), headers, req.full_url, 200)
            answer.msg = "OK"
        return answer


def test_a_redirect_is_not_followed():
    assert any(isinstance(h, record_request.NoRedirect) for h in record_request.OPENER.handlers)
    assert not any(type(h) is urllib.request.HTTPRedirectHandler for h in record_request.OPENER.handlers)
    follows = urllib.request.build_opener(Redirecting)
    assert record_request.exchange(URL, TEXT, follows) == (200, ANSWER)
    with pytest.raises(record_request.NoAnswer, match="redirect"):
        record_request.exchange(URL, TEXT, urllib.request.build_opener(record_request.NoRedirect, Redirecting))


# ---------------------------------------------------------------- the members

APPROVALS = "0x" + "a1" * 20
REGISTRY = "0x" + "72" * 20
STORE = "0x" + "73" * 20
SEATS = [m["address"] for m in REQUEST["vectors"]["members"]] + [REQUEST["vectors"]["validator"]]
ADDRESSES = {
    SEATS[0]: ["/ip4/198.51.100.7/tcp/19765", "/onion3/" + "a" * 56 + "/tcp/19765", "/dns4/m2.example/tcp/19766"],
    SEATS[1]: ["/ip4/198.51.100.8/tcp/1000", "/ip4/198.51.100.8/tcp/18765"],
    SEATS[2]: [],
    SEATS[3]: ["/ip4/198.51.100.9/tcp/19767/p2p/x"],
}


def members_chain():
    chain = Chain(chain_id=31337)
    chain.deploy(APPROVALS, "approvals")
    chain.answer(APPROVALS, "seats", [Web3.to_checksum_address(s) for s in SEATS])
    chain.answer(APPROVALS, "registry", REGISTRY)
    for address, abi in ((REGISTRY, cas_resolver.VALIDATOR_REGISTRY_ABI), (STORE, cas_resolver.CAS_KEY_STORE_ABI)):
        chain.contracts[address.lower()] = Contract(address, abi)
    chain.answer(REGISTRY, "setEpoch", 3)
    chain.answer(REGISTRY, "keyStore", STORE)
    chain.answer(STORE, "multiaddrsOf", lambda arguments, block: [
        multiaddr.encode() for multiaddr in ADDRESSES[arguments[0].lower()]])
    return chain


def test_the_members_are_the_seats_their_set_epoch_and_their_rest_endpoints():
    chain = members_chain()
    w3 = Web3(chain)
    approvals = w3.eth.contract(address=Web3.to_checksum_address(APPROVALS), abi=abi_of("approvals"))
    names = {"m2.example": ["203.0.113.9"]}
    members = record_request.Members(w3, approvals, resolve=lambda host, *rest: [
        (2, 1, 6, "", (address, 0)) for address in names[host]])
    found = members.read(chain.head)
    assert found.seats == [s.lower() for s in SEATS] and found.epoch == 3
    # The REST port pairs with each enclave port (cas_resolver.rest_port_for);
    # an onion address, one of a /p2p suffix and a port that pairs with none
    # are passed over.
    assert found.endpoints == {
        SEATS[0]: [("198.51.100.7", 9081), ("m2.example", 9082)],
        SEATS[1]: [("198.51.100.8", 8081)],
        SEATS[2]: [],
        SEATS[3]: [],
    }
    # Each endpoint's URL names the address it is asked at and the route.
    assert [members.urls(endpoint) for endpoint in found.endpoints[SEATS[0]]] == [
        ["http://198.51.100.7:9081/validator/record"], ["http://203.0.113.9:9082/validator/record"]]
    # Every read is made at the block asked for.
    calls = [params for method, params in chain.requests if method == "eth_call"]
    assert calls and all(params[1] == hex(chain.head) for params in calls)
