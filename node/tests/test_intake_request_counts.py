"""What counts against a DO request's bound of payloads at the payload
intake (ipfs_intake.PayloadIntake.upload; OWNER_SIGNED_PAYLOADS_PER_REQUEST,
config.py IPFS_INTAKE_UNSIGNED_PER_REQUEST). The mark of an upload in flight
is taken after its body for every upload, and a second upload of the same
(network, request, CID) is answered 409 while it stands. The count against
the request's bound takes, with the payloads lodged, the uploads in flight
the chain or the owner has named: an upload with the owner's signature, or
one the request's metadata names, at its mark; an upload without a
signature that the metadata does not name only once its rows' read found
the row that names it, where it is held to the bound (429) before its add.

Driven through PayloadIntake.upload, the function the handler calls, with
PoX stand-ins whose reads wait at a gate where the test holds a request in
its rows, and a Kubo stand-in whose add waits at a gate (test_intake_bounds
Holding). No runner matches a 429's text (ethernity-cloud-runner-js pox-2.0
ipfs.js flushPending and deliverSigned, ethernity-cloud-runner-py pox-2.0
ipfs.py flush_pending match `does not name this cid` and `unknown
network`). The same on Windows and on POSIX."""
import threading
from types import SimpleNamespace

from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

import ipfs_intake
import utils
from intake_requests import post
from ipfs_intake import owner_signature_message
from test_intake_bounds import Holding, in_thread, started, stop, wait_for
from test_intake_cid import NETWORK, REQUEST, Contract

OWNER = Account.create()
SIGNED = OWNER.sign_message(encode_defunct(text=owner_signature_message(NETWORK, REQUEST))).signature.hex()
BODIES = [f"payload {index} of the request".encode() for index in range(4)]
CIDS = [utils.unixfs_cid(body) for body in BODIES]
NOT_NAMED = (403, {"error": "the DO request does not name this cid"})


def pinned(cid):
    return 200, {"status": "pinned", "cid": cid}


def past_the_bound(count):
    return 429, {"error": f"the request has {count} payloads lodged or in flight already"}


class Requests(Contract):
    """The PoX: request REQUEST, whose owner is OWNER (an account: no code at
    its address), whose metadata names the CIDs of `metadata_names`, and
    whose key/value rows are `rows` (the newest last); the count of its rows
    waits for the Event `gate` where one is given. `counting` counts the
    reads of the count begun, `rows_read` the rows read."""

    def __init__(self, rows=(), metadata_names=(), gate=None):
        super().__init__(owner=OWNER.address)
        self.rows, self.metadata_names, self.gate = list(rows), list(metadata_names), gate
        self.counting = self.rows_read = 0
        self.w3 = SimpleNamespace(eth=SimpleNamespace(get_code=lambda address: b""),
                                  to_checksum_address=Web3.to_checksum_address)

    def caller(self):
        base, contract = super().caller(), self

        class Caller:
            def _getDORequest(self, do_req):
                return base._getDORequest(do_req)

            def _getDORequestMetadata(self, do_req):
                return ("0x", "v3:tree:etny-pynithy-testnet:compose:challenge:cert",
                        ":".join(["v3"] + contract.metadata_names), "v3:", "")

            def _getMetadataCountForRequest(self, do_req):
                contract.counting += 1
                if contract.gate is not None:
                    contract.gate.wait(10)
                return len(contract.rows)

            def _getMetadataValueForRequest(self, do_req, index):
                contract.rows_read += 1
                return "etny-si", contract.rows[index]
        return Caller()


def test_what_counts_against_a_requests_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(ipfs_intake, "OWNER_SIGNED_PAYLOADS_PER_REQUEST", 2)
    gate = threading.Event()
    contract = Requests(rows=["v1:0:x"], gate=gate)
    one, storage = started(tmp_path, contract, chain_wait_seconds=5, unsigned_per_request=2)
    try:
        standing = [in_thread(post, one, NETWORK, REQUEST, CIDS[index], BODIES[index]) for index in range(2)]
        wait_for(lambda: contract.counting == 2)
        assert post(one, NETWORK, REQUEST, CIDS[2], BODIES[2], signature=SIGNED) == pinned(CIDS[2])
        gate.set()
        for thread, answers in standing:
            thread.join(10)
            assert answers == [NOT_NAMED]
    finally:
        stop(one)


def test_an_unsigned_upload_a_row_names_counts_once_its_row_is_read_and_is_held_to_the_bound(tmp_path,
                                                                                            monkeypatch):
    monkeypatch.setattr(ipfs_intake, "OWNER_SIGNED_PAYLOADS_PER_REQUEST", 1)
    gates = {CIDS[0]: threading.Event()}
    storage = Holding(gates)
    contract = Requests(rows=[f"v1:1:{CIDS[1]}", f"v1:0:{CIDS[0]}"])
    one, _ = started(tmp_path, contract, storage, chain_wait_seconds=5, unsigned_per_request=1)
    try:
        first = in_thread(post, one, NETWORK, REQUEST, CIDS[0], BODIES[0])
        wait_for(lambda: storage.waiting == 1)
        read = contract.rows_read
        assert post(one, NETWORK, REQUEST, CIDS[1], BODIES[1]) == past_the_bound(1)
        assert contract.rows_read == read + 2
        assert post(one, NETWORK, REQUEST, CIDS[2], BODIES[2], signature=SIGNED) == past_the_bound(1)
        gates[CIDS[0]].set()
        first[0].join(10)
        assert first[1] == [pinned(CIDS[0])]
        assert one._in_flight == set() and one._counted == set()
    finally:
        stop(one)


def test_a_second_upload_of_a_key_in_flight_is_answered_409_on_every_road(tmp_path):
    """The mark of an upload in flight, counted or not."""
    gate = threading.Event()
    gates = {CIDS[1]: threading.Event(), CIDS[2]: threading.Event()}
    storage = Holding(gates)
    contract = Requests(rows=["v1:0:x"], metadata_names=[CIDS[1]], gate=gate)
    one, _ = started(tmp_path, contract, storage, chain_wait_seconds=5)
    try:
        in_rows = in_thread(post, one, NETWORK, REQUEST, CIDS[0], BODIES[0])
        named = in_thread(post, one, NETWORK, REQUEST, CIDS[1], BODIES[1])
        signed = in_thread(post, one, NETWORK, REQUEST, CIDS[2], BODIES[2], signature=SIGNED)
        wait_for(lambda: contract.counting == 1 and storage.waiting == 2)
        busy = (409, {"error": "this upload is already being processed"})
        assert post(one, NETWORK, REQUEST, CIDS[0], BODIES[0]) == busy
        assert post(one, NETWORK, REQUEST, CIDS[1], BODIES[1]) == busy
        assert post(one, NETWORK, REQUEST, CIDS[2], BODIES[2], signature=SIGNED) == busy
        gate.set()
        for gate_of_an_add in gates.values():
            gate_of_an_add.set()
        for (thread, answers), answer in zip((in_rows, named, signed),
                                             (NOT_NAMED, pinned(CIDS[1]), pinned(CIDS[2]))):
            thread.join(10)
            assert answers == [answer]
    finally:
        stop(one)
