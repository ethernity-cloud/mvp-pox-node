"""The payload intake's chain reads (ipfs_intake.PayloadIntake._chain_read,
_Permits, _request_owner; config.py IPFS_INTAKE_MAX_CHAIN_READS): a permit
given back goes to the request that has waited longest, before the request
that gave it back takes one again; a request that leaves the line at the end
of its wait while a permit is handed to it gives that permit on, so that
none is lost; and a signed upload's reads before its body are the owner's
alone, those of each road of the owner's rule: the request and its terms,
and on a reserved request the downer's code, its supportsInterface and its
holderOf.

Driven through PayloadIntake.upload, the function the handler calls, with
PoX stand-ins whose reads wait a few milliseconds, really, as an RPC's call
takes its time, on the real clock with the figures set small, and through
_Permits itself. The same on Windows and on POSIX: nothing here reads a
socket."""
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
from ipfs_intake import RESOLVER_INTERFACE_ID, _Permits, owner_signature_message
from test_intake_bounds import in_thread, started, stop, wait_for
from test_intake_cid import BODY, CID, NETWORK, REQUEST, Contract
from test_intake_owner_signature import terms

# The answers to a signature of another key: one not the owner's, and a
# reserved request whose downer names no owner.
NOT_OWNERS = "the signature is not the request owner's"
NO_HOLDER_TEXT = "the request's owner resolves no holder"

# Payloads request REQUEST's metadata names beside CID.
NAMED = [(f"a payload the metadata names {index}".encode(),
          utils.unixfs_cid(f"a payload the metadata names {index}".encode())) for index in range(24)]


class Slow(Contract):
    """test_intake_cid's PoX whose every metadata read waits `seconds`,
    really: request REQUEST's metadata names CID and the CIDs of NAMED."""

    def __init__(self, seconds):
        super().__init__()
        self.seconds = seconds

    def caller(self):
        contract = self

        class Caller:
            def _getDORequestMetadata(self, do_req):
                time.sleep(contract.seconds)
                named = ":".join(["v3", CID] + [cid for _, cid in NAMED]) if do_req == REQUEST else "v3:"
                return "0x", "v3:tree:etny-pynithy-testnet:compose:challenge:cert", named, "v3:", ""
        return Caller()


def test_a_permit_given_back_goes_to_the_request_that_waited_longest_before_its_giver_takes_one_again():
    permits = _Permits(1)
    assert permits.take(0)
    waiting = in_thread(permits.take, 5)
    wait_for(lambda: len(permits._line) == 1)
    permits.give()
    waiting[0].join(5)
    assert waiting[1] == [True]
    assert not permits.take(0.05)
    permits.give()
    assert permits.take(0)


class Barrier(Slow):
    """Slow whose metadata reads of REQUEST, once `meet` is set, each wait
    at a barrier of two for at most 5 s: both pass only where two such
    reads run at once."""

    def __init__(self, seconds):
        super().__init__(seconds)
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
        return Caller()


def test_requests_that_leave_the_line_while_permits_are_handed_over_lose_no_permit(tmp_path):
    """No permit is lost where requests leave the line at the end of their
    wait while permits are handed over."""
    # Twenty reads of 30 ms over two permits take 0.3 s: requests leave the
    # line at the end of their wait of 0.2 s.
    contract = Barrier(0.03)
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.2, max_chain_reads=2)
    try:
        waiting = [in_thread(post, one, NETWORK, REQUEST, cid, body) for body, cid in NAMED[:20]]
        for thread, answers in waiting:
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


def recording_backend(downer, code=b"", supports=False, holder=None, reserved=False):
    """(contract, reads): a PoX stand-in whose request's downer is
    `downer`, with `code` at it, the contract there answering `supports`
    to supportsInterface and `holder` to holderOf, and whose doTerms
    answers the flag `reserved`, its terms recorded; every chain read is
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

            def do_terms(do_req):
                reads.append("doTerms")
                return terms(reserved)
            return SimpleNamespace(_getDORequest=request, doTerms=do_terms)

    return Pox(), reads


# The reads before a signed upload's body on each road of the owner's rule,
# and the answer to a signature of another key than the owner's: (the
# request reserved, the downer an account, its supportsInterface, holderOf's
# found, the reads, the error).
ROADS = {
    "not reserved, an account": (False, True, False, True, ["_getDORequest", "doTerms"], NOT_OWNERS),
    "not reserved, a resolver": (False, False, True, True, ["_getDORequest", "doTerms"], NOT_OWNERS),
    "reserved, an account": (True, True, False, True, ["_getDORequest", "doTerms", "get_code"], NO_HOLDER_TEXT),
    "reserved, a contract that is no resolver": (True, False, False, True,
                                                 ["_getDORequest", "doTerms", "get_code", "supportsInterface"],
                                                 NO_HOLDER_TEXT),
    "reserved, a resolver that finds no holder": (True, False, True, False,
                                                  ["_getDORequest", "doTerms", "get_code", "supportsInterface",
                                                   "holderOf"], NO_HOLDER_TEXT),
    "reserved, a resolver": (True, False, True, True,
                             ["_getDORequest", "doTerms", "get_code", "supportsInterface", "holderOf"], NOT_OWNERS),
}


@pytest.mark.parametrize("road", list(ROADS))
def test_a_signature_of_another_key_is_refused_after_the_owners_reads_alone_and_the_body_is_not_read(tmp_path,
                                                                                                    road):
    """The chain reads before a signed upload's body."""
    reserved, account, supports, found, expected, error = ROADS[road]
    owner, other = Account.create(), Account.create()
    downer = owner.address if account else "0x" + "bb" * 20
    contract, reads = recording_backend(downer, code=b"" if account else b"\x60\x80", supports=supports,
                                        holder=(found, owner.address), reserved=reserved)
    one, storage = started(tmp_path, contract, chain_wait_seconds=5)
    try:
        signature = other.sign_message(encode_defunct(text=owner_signature_message(NETWORK, REQUEST))).signature.hex()
        body = Untouched()
        assert post(one, NETWORK, REQUEST, CID, BODY, signature=signature, reader=body) == (403, {"error": error})
        assert body.reads == 0 and storage.calls == []
        assert reads == expected
    finally:
        stop(one)
