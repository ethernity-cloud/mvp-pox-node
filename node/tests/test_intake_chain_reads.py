"""The payload intake's chain reads (ipfs_intake.PayloadIntake._chain_read,
_rows_name, _request_owner, _not_on_chain; config.py
IPFS_INTAKE_MAX_CHAIN_READS): a permit given back goes to the request that
has waited longest, before the request that gave it back takes one again,
and a request that leaves the line at the end of its wait while a permit is
handed to it gives that permit on; no read of a request's own is begun past
its chain wait; the rows' read of one upload ends at its chain wait
(chain_wait_seconds from its first read) whatever its reads answer, with
503 where a read found no permit, and where a read still raised, with the
answer one read of the PoX's count of DO requests decides (404 where the
request's id is at or above it, 503 otherwise); and the 403 `the DO request
does not name this cid` is answered only once every row of the bound was
read.

Driven through PayloadIntake.upload, the function the handler calls, with
PoX stand-ins whose reads wait a few milliseconds, really, as an RPC's call
takes its time, on the real clock with the figures set
small. The same on Windows and on POSIX: nothing here reads a socket."""
import io
import threading
import time
from types import SimpleNamespace

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

import utils
from intake_requests import post
from ipfs_intake import PayloadIntake, RESOLVER_INTERFACE_ID, owner_signature_message
from test_intake_bounds import PINNED, in_thread, started, stop, wait_for
from test_intake_cid import BODY, CID, NETWORK, REQUEST, Contract

# A request whose metadata names no payload and whose key/value rows name
# none of the runs' bodies.
RUN = 11
RUNS = [(f"a body no row names {index}".encode(), utils.unixfs_cid(f"a body no row names {index}".encode()))
        for index in range(24)]
# Payloads request REQUEST's metadata names beside CID.
NAMED = [(f"a payload the metadata names {index}".encode(),
          utils.unixfs_cid(f"a payload the metadata names {index}".encode())) for index in range(24)]
NOT_NAMED = (403, {"error": "the DO request does not name this cid"})
BUSY = (503, {"error": "the intake reads the chain for as many requests as it holds; try again"})
SILENT = (503, {"error": "the chain did not answer; try again"})
NOT_THERE = (404, {"error": f"DO request {RUN} not found on chain"})


class Rows(Contract):
    """test_intake_cid's PoX whose every read waits `seconds`, really:
    request REQUEST's metadata names CID and the CIDs of NAMED; request
    RUN's names nothing, and RUN holds `rows` key/value rows, none naming a
    payload. Each read is recorded in `begun` as (request, read, the
    time.monotonic() it began)."""

    def __init__(self, seconds, rows):
        super().__init__()
        self.seconds, self.rows = seconds, rows
        self.begun = []
        self.lock = threading.Lock()

    def read(self, do_req, name):
        with self.lock:
            self.begun.append((do_req, name, time.monotonic()))
        time.sleep(self.seconds)

    def count(self, do_req=RUN, name="row"):
        with self.lock:
            return len([1 for request, read, _ in self.begun if request == do_req and read == name])

    def caller(self):
        contract = self

        class Caller:
            def _getDORequestMetadata(self, do_req):
                contract.read(do_req, "metadata")
                named = ":".join(["v3", CID] + [cid for _, cid in NAMED]) if do_req == REQUEST else "v3:"
                return "0x", "v3:tree:etny-pynithy-testnet:compose:challenge:cert", named, "v3:", ""

            def _getMetadataCountForRequest(self, do_req):
                contract.read(do_req, "count")
                return contract.rows

            def _getMetadataValueForRequest(self, do_req, index):
                contract.read(do_req, "row")
                return "etny-si", f"v1:{index}:x"
        return Caller()


def runs(one, count):
    """`count` uploads without a signature for RUN, each of a body no row
    names, each on a thread of its own: [(thread, answers)]."""
    return [in_thread(post, one, NETWORK, RUN, cid, body) for body, cid in RUNS[:count]]


@pytest.mark.parametrize("chain_wait", [60, 0.5], ids=["a chain wait longer than a run", "a chain wait shorter"])
def test_a_request_its_metadata_names_is_answered_while_two_runs_of_rows_go_on(tmp_path, chain_wait):
    contract = Rows(0.005, 300)
    one, storage = started(tmp_path, contract, chain_wait_seconds=chain_wait, max_chain_reads=2)
    try:
        running = runs(one, 2)
        wait_for(lambda: contract.count() >= 20)
        begun = time.monotonic()
        assert post(one, NETWORK, REQUEST, CID, BODY) == PINNED
        # One run alone reads 301 times 5 ms.
        assert time.monotonic() - begun < 301 * 0.005 / 10
        assert all(thread.is_alive() for thread, _ in running)
        for thread, answers in running:
            thread.join(30)
            assert answers == [NOT_NAMED if chain_wait == 60 else BUSY]
    finally:
        stop(one)


def test_a_permit_is_held_for_one_read(tmp_path):
    read = 0.05
    contract = Rows(read, 1000)
    one, storage = started(tmp_path, contract, chain_wait_seconds=3, max_chain_reads=2)
    try:
        running = runs(one, 4)
        # Every run is in its rows: two read under the permits, two wait.
        wait_for(lambda: contract.count(RUN, "count") == 4)
        time.sleep(3 * read)
        asked = time.monotonic()
        assert post(one, NETWORK, REQUEST, CID, BODY) == PINNED
        metadata = [at for request, name, at in contract.begun if request == REQUEST and name == "metadata"]
        assert len(metadata) == 1
        # Two requests ahead of it over two permits, and one: two reads.
        assert metadata[0] - asked < (2 / 2 + 1) * read + 0.05
        for thread, answers in running:
            thread.join(30)
            assert answers == [BUSY]
    finally:
        stop(one)


def test_the_rows_read_of_an_upload_ends_at_its_chain_wait_whatever_its_reads_answer(tmp_path):
    contract = Rows(0.02, 100)
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.5)
    try:
        body, cid = RUNS[0]
        assert post(one, NETWORK, RUN, cid, body) == BUSY
        ended = time.monotonic()
        counted = [at for request, name, at in contract.begun if request == RUN and name == "count"]
        assert len(counted) == 1 and 0.5 <= ended - counted[0] < 0.5 + 0.02 + 0.25
        assert 10 <= contract.count() < 100
        assert one._in_flight == set() and one._body_bytes == 0 and storage.calls == []
    finally:
        stop(one)


class Failing(Rows):
    """Rows whose count of RUN's rows raises, as an RPC that does not
    answer; its count of DO requests answers `requests` (RUN + 1 by
    default: the PoX holds RUN), or raises it where it is an exception, each
    read of it recorded as (None, "requests", the time.monotonic() it
    began); request REQUEST's metadata read waits for the Event `gate`,
    where one is given, once it began, holding its permit."""

    def __init__(self, seconds, rows, requests=RUN + 1, gate=None):
        super().__init__(seconds, rows)
        self.requests, self.gate = requests, gate

    def caller(self):
        base, contract = super().caller(), self

        class Caller:
            def _getDORequestMetadata(self, do_req):
                answer = base._getDORequestMetadata(do_req)
                if do_req == REQUEST and contract.gate is not None:
                    contract.gate.wait(10)
                return answer

            def _getMetadataCountForRequest(self, do_req):
                contract.read(do_req, "count")
                raise ValueError("the RPC did not answer")

            def _getDORequestsCount(self):
                contract.read(None, "requests")
                if isinstance(contract.requests, Exception):
                    raise contract.requests
                return contract.requests
        return Caller()


class Gated(Rows):
    """Rows whose metadata read of REQUEST waits for the Event `gate`
    after it began, holding its permit."""

    def __init__(self, seconds, rows):
        super().__init__(seconds, rows)
        self.gate = threading.Event()

    def caller(self):
        base, contract = super().caller(), self

        class Caller:
            def _getDORequestMetadata(self, do_req):
                answer = base._getDORequestMetadata(do_req)
                if do_req == REQUEST:
                    contract.gate.wait(10)
                return answer

            def _getMetadataCountForRequest(self, do_req):
                return base._getMetadataCountForRequest(do_req)

            def _getMetadataValueForRequest(self, do_req, index):
                return base._getMetadataValueForRequest(do_req, index)
        return Caller()


class Holding(io.RawIOBase):
    """A body whose first read starts `start` and waits until `ready()`
    holds, then gives `data` whole."""

    def __init__(self, data, start, ready):
        super().__init__()
        self.data, self.start, self.ready = data, start, ready
        self.given = False

    def read1(self, n=-1):
        if self.given:
            return b""
        self.start()
        wait_for(self.ready)
        self.given = True
        return self.data


def test_a_rows_read_that_raises_or_gets_no_permit_to_the_end_of_its_chain_wait_gives_back_the_mark_and_bytes(
        tmp_path, monkeypatch):
    """A rows' read that raises (503: the count of DO requests holds the
    request) and one that gets no permit (503)."""
    monkeypatch.setattr(PayloadIntake, "CHAIN_RETRY_SECONDS", 0.05)
    body, cid = RUNS[0]
    contract = Failing(0.001, 10)
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.3)
    try:
        assert post(one, NETWORK, RUN, cid, body) == SILENT
        assert contract.count(RUN, "count") >= 2 and one._in_flight == set() and one._body_bytes == 0
    finally:
        stop(one)
    contract = Gated(0.001, 10)
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.3, max_chain_reads=1)
    try:
        held = []
        reader = Holding(body, lambda: held.append(in_thread(post, one, NETWORK, REQUEST, CID, BODY)),
                         lambda: contract.count(REQUEST, "metadata") == 1)
        assert post(one, NETWORK, RUN, cid, body, reader=reader) == BUSY
        assert contract.count(RUN, "count") == 0 and one._in_flight == set() and one._body_bytes == 0
        contract.gate.set()
        thread, answers = held[0]
        thread.join(10)
        assert answers == [PINNED]
    finally:
        stop(one)


@pytest.mark.parametrize("requests, answer", [(RUN + 1, SILENT), (ValueError("the RPC did not answer"), SILENT),
                                              (RUN, NOT_THERE)],
                         ids=["a count above the request's id", "a count that raises", "a count at the request's id"])
def test_a_rows_read_that_raises_to_the_end_of_its_chain_wait_is_answered_by_one_read_of_the_count_after_it(
        tmp_path, monkeypatch, requests, answer):
    """The rows' road, the body already read."""
    monkeypatch.setattr(PayloadIntake, "CHAIN_RETRY_SECONDS", 0.05)
    body, cid = RUNS[0]
    contract = Failing(0.001, 10, requests)
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.3)
    try:
        reader = io.BytesIO(body)
        assert post(one, NETWORK, RUN, cid, body, reader=reader) == answer
        rows = [at for request, name, at in contract.begun if request == RUN and name == "count"]
        counts = [at for request, name, at in contract.begun if name == "requests"]
        assert reader.tell() == len(body) and len(rows) >= 2
        assert len(counts) == 1 and counts[0] - rows[0] >= 0.3 - 0.01
        assert one._in_flight == set() and one._body_bytes == 0 and storage.calls == []
    finally:
        stop(one)


def test_a_rows_read_whose_count_gets_no_permit_within_chain_retry_seconds_is_answered_503(tmp_path, monkeypatch):
    """The rows' road, the body already read: the rows' read raised, and the
    one permit is then held by another request's read to past the rows'
    chain wait and the count's wait."""
    monkeypatch.setattr(PayloadIntake, "CHAIN_RETRY_SECONDS", 0.1)
    body, cid = RUNS[0]
    contract = Failing(0.001, 10, gate=threading.Event())
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.3, max_chain_reads=1)
    try:
        reader = io.BytesIO(body)
        begun = time.monotonic()
        waiting = in_thread(post, one, NETWORK, RUN, cid, body, reader=reader)
        wait_for(lambda: contract.count(RUN, "count") >= 1)
        holding = in_thread(post, one, NETWORK, REQUEST, CID, BODY)
        wait_for(lambda: contract.count(REQUEST, "metadata") == 1)
        waiting[0].join(10)
        assert waiting[1] == [SILENT] and contract.count(None, "requests") == 0
        assert 0.3 + 0.1 <= time.monotonic() - begun < 0.3 + 0.1 + 0.5
        assert reader.tell() == len(body) and one._in_flight == set() and storage.calls == []
        contract.gate.set()
        holding[0].join(10)
        assert holding[1] == [PINNED]
    finally:
        contract.gate.set()
        stop(one)


class Barrier(Rows):
    """Rows whose metadata reads of REQUEST, once `meet` is set, each wait
    at a barrier of two for at most 5 s: both pass only where two such
    reads run at once."""

    def __init__(self, seconds, rows):
        super().__init__(seconds, rows)
        self.meet = False
        self.barrier = threading.Barrier(2)
        self.met = []

    def caller(self):
        base, contract = super().caller(), self

        class Caller:
            def _getDORequestMetadata(self, do_req):
                if do_req == REQUEST and contract.meet:
                    contract.barrier.wait(5)
                    contract.met.append(do_req)
                return base._getDORequestMetadata(do_req)

            def _getMetadataCountForRequest(self, do_req):
                return base._getMetadataCountForRequest(do_req)

            def _getMetadataValueForRequest(self, do_req, index):
                return base._getMetadataValueForRequest(do_req, index)
        return Caller()


def test_requests_that_leave_the_line_while_permits_are_handed_over_lose_no_permit(tmp_path):
    """No permit is lost where requests leave the line at the end of their
    wait while permits are handed over."""
    # Twenty reads of 30 ms over two permits take 0.3 s: requests leave the
    # line at the end of their wait of 0.2 s.
    contract = Barrier(0.03, 1000)
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.2, max_chain_reads=2)
    try:
        running = runs(one, 2)
        wait_for(lambda: contract.count() >= 2)
        waiting = [in_thread(post, one, NETWORK, REQUEST, cid, body) for body, cid in NAMED[:20]]
        for thread, answers in running + waiting:
            thread.join(30)
        assert {answers[0][0] for _, answers in waiting} <= {200, 503}
        assert 503 in {answers[0][0] for _, answers in waiting}
        contract.meet = True
        two = [in_thread(post, one, NETWORK, REQUEST, cid, body) for body, cid in NAMED[20:22]]
        for thread, answers in two:
            thread.join(30)
            assert answers[0][0] == 200
        assert len(contract.met) == 2
    finally:
        stop(one)


class Untouched(io.RawIOBase):
    """A body whose reads are counted, and that gives nothing."""

    def __init__(self):
        super().__init__()
        self.reads = 0

    def read1(self, n=-1):
        self.reads += 1
        return b""


def recording_backend(downer, code=b"", supports=False, holder=None):
    """(contract, reads): a PoX stand-in whose request's downer is
    `downer`, with `code` at it, the contract there answering `supports`
    to supportsInterface and `holder` to holderOf; every chain read is
    appended to `reads` by its name."""
    reads = []

    class Resolver:
        def __init__(self, address, abi):
            self.address = address

        def caller(self):
            class Caller:
                def supportsInterface(self, interface_id):
                    reads.append("supportsInterface")
                    assert interface_id == RESOLVER_INTERFACE_ID
                    return supports

                def holderOf(self, do_req):
                    reads.append("holderOf")
                    return holder
            return Caller()

    def get_code(address):
        reads.append("get_code")
        return code

    eth = SimpleNamespace(get_code=get_code, contract=Resolver)
    w3 = SimpleNamespace(eth=eth, to_checksum_address=Web3.to_checksum_address)

    class Pox:
        def __init__(self):
            self.w3 = w3

        def caller(self):
            def request(do_req):
                reads.append("_getDORequest")
                return downer, 1, 1, 1, 1, 1, 1, 0
            return SimpleNamespace(_getDORequest=request)

    return Pox(), reads


@pytest.mark.parametrize("kind", ["an account", "a contract that is no resolver", "a resolver"])
def test_a_signature_of_another_key_is_refused_after_the_owners_reads_alone_and_the_body_is_not_read(tmp_path,
                                                                                                    kind):
    """The chain reads before a signed upload's body."""
    owner, other = Account.create(), Account.create()
    downer = owner.address if kind == "an account" else "0x" + "bb" * 20
    contract, reads = recording_backend(downer, code=b"" if kind == "an account" else b"\x60\x80",
                                        supports=kind == "a resolver", holder=(True, owner.address))
    one, storage = started(tmp_path, contract, chain_wait_seconds=5)
    try:
        signature = other.sign_message(encode_defunct(text=owner_signature_message(NETWORK, REQUEST))).signature.hex()
        body = Untouched()
        assert post(one, NETWORK, REQUEST, CID, BODY, signature=signature, reader=body) == (
            403, {"error": "the signature is not the request owner's"})
        assert body.reads == 0 and storage.calls == []
        assert reads == {"an account": ["_getDORequest", "get_code"],
                         "a contract that is no resolver": ["_getDORequest", "get_code", "supportsInterface"],
                         "a resolver": ["_getDORequest", "get_code", "supportsInterface", "holderOf"]}[kind]
    finally:
        stop(one)
