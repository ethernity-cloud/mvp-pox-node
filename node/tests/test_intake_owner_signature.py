"""ipfs_intake: a payload lodged before the request names it is taken on the
signature of the request's owner, its task caller (session-rows.json
suite2Inputs.reserved.windows.owner), an EIP-191 signature of
owner_signature_message, counted per request in the ledger, so that a
session's runner lodges an input's bytes before it commits the row that
names them. On a request whose doTerms does not hold the reserved flag the
owner is its downer, whatever code that address holds, and nothing is asked
of it; on one that holds the flag, the holder its downer names through
holderOf where the downer answers ERC-165 for IReservationResolver, and no
one where it finds no holder or answers no resolver. A doTerms whose terms
are not recorded is no answer: it is read again within the chain wait."""
import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace

from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3
from web3.exceptions import ContractLogicError

import config
from intake_requests import post
from ipfs_intake import (IntakeLedger, NO_HOLDER, NO_RESOLVER, OWNER_SIGNED_PAYLOADS_PER_REQUEST, PayloadIntake,
                         RESOLVER_INTERFACE_ID, owner_signature_message, signed_by)
from litvm_spec import spec_json
from utils import unixfs_cid

MESSAGE = owner_signature_message("bloxberg_testnet", 4935)
CID = unixfs_cid(b"payload")
NETWORK = "polygon_amoy"
REQUEST = 77
BROKER = "0x" + "bb" * 20


def sign(account, message=MESSAGE):
    return account.sign_message(encode_defunct(text=message)).signature.hex()


class FakeStorage:
    api_up = True

    def add_bytes_raw(self, body, name):
        return CID

    def provide(self, cid):
        pass


# The names of doTerms' outputs in the order of the PoX's ABI.
TERMS = [output["name"] for output in next(
    entry for entry in json.loads(Path(config.abi_filepath).read_text())
    if entry.get("type") == "function" and entry["name"] == "doTerms")["outputs"]]


def terms(reserved, recorded=True):
    """doTerms' answer in the order of its outputs: `reserved` and
    `recorded` by their names, every other output 0."""
    named = {"reserved": reserved, "recorded": recorded}
    return tuple(named.get(name, 0) for name in TERMS)


def fake_backend(downer, code=b"", supports=None, holder=None, reserved=False, recorded=(True,)):
    """A backend whose request's downer is `downer`, with `code` at it; the
    contract there answers `supports` to supportsInterface (an exception
    raises) and `holder` ((found, address)) to holderOf. The PoX's doTerms
    answers the flag `reserved` and, at its n-th read, `recorded[n]` (the
    last for every later read). `calls` holds each read by its name: the
    request, its terms, the code at the downer's address, the downer's
    supportsInterface and holderOf."""
    calls = []

    def get_code(address):
        calls.append(("get_code", address))
        return code

    class Resolver:
        def __init__(self, address, abi):
            self.address = address
            self.abi = abi

        def caller(self):
            resolver = self

            class Caller:
                def supportsInterface(self, interface_id):
                    calls.append(("supportsInterface", interface_id))
                    if isinstance(supports, Exception):
                        raise supports
                    return supports

                def holderOf(self, do_req):
                    calls.append(("holderOf", do_req))
                    return holder
            return Caller()

    eth = SimpleNamespace(get_code=get_code, contract=Resolver)
    w3 = SimpleNamespace(eth=eth, to_checksum_address=Web3.to_checksum_address)

    def request(do_req):
        calls.append(("_getDORequest", do_req))
        return downer, 1, 1, 1, 1, 1, 1, 0

    def do_terms(do_req):
        read = sum(1 for name, _ in calls if name == "doTerms")
        calls.append(("doTerms", do_req))
        return terms(reserved, recorded[min(read, len(recorded) - 1)])

    class Contract:
        def __init__(self):
            self.w3 = w3

        def caller(self):
            return SimpleNamespace(_getDORequest=request, doTerms=do_terms,
                                   _getDORequestsCount=lambda: REQUEST + 1)

    return Contract(), FakeStorage(), calls


def intake(tmp_path, contract, storage):
    one = PayloadIntake(ledger_path=str(tmp_path / "ledger.json"), bind="127.0.0.1:0",
                        logger=logging.getLogger("test-intake"), chain_wait_seconds=5)
    one.register_network(NETWORK, contract, storage, logging.getLogger("test-intake"))
    return one


def lodge(one, account):
    """PayloadIntake.upload, the function the handler calls, of b"payload"
    for REQUEST on `account`'s signature."""
    signature = sign(account, owner_signature_message(NETWORK, REQUEST))
    return post(one, NETWORK, REQUEST, CID, b"payload", signature)


def owner_of(one, backend):
    """The intake's _request_owner of REQUEST over `backend`, within a
    chain wait of 5 s (no read of the stand-ins raises)."""
    return one._request_owner(backend, REQUEST, time.monotonic() + 5)


def test_the_resolver_interface_id_is_the_specs():
    spec = spec_json("broker-interface-id.json")
    assert "0x" + RESOLVER_INTERFACE_ID.hex() == spec["resolver"]["interfaceId"]


def test_an_accounts_request_that_is_not_reserved_is_lodged_by_its_owner_on_two_reads(tmp_path):
    owner, other = Account.create(), Account.create()
    contract, storage, calls = fake_backend(owner.address)
    one = intake(tmp_path, contract, storage)
    assert lodge(one, other) == (403, {"error": "the signature is not the request owner's"})
    assert calls == [("_getDORequest", REQUEST), ("doTerms", REQUEST)]
    calls.clear()
    assert lodge(one, owner) == (200, {"status": "pinned", "cid": CID})
    assert calls == [("_getDORequest", REQUEST), ("doTerms", REQUEST)]


def test_a_request_that_is_not_reserved_whose_owner_is_a_resolver_naming_a_holder_is_not_lodged_by_the_holder(
        tmp_path):
    """Nothing is asked of the owner of a request that is not reserved: no
    code, no supportsInterface, no holderOf."""
    holder = Account.create()
    contract, storage, calls = fake_backend(BROKER, code=b"\x60\x80", supports=True,
                                            holder=(True, holder.address))
    one = intake(tmp_path, contract, storage)
    assert lodge(one, holder) == (403, {"error": "the signature is not the request owner's"})
    assert calls == [("_getDORequest", REQUEST), ("doTerms", REQUEST)]
    assert owner_of(one, one.backends[NETWORK]).lower() == BROKER


def test_a_reserved_requests_terms_are_read_before_the_resolver_and_its_holder_lodges_and_its_downer_does_not(
        tmp_path):
    holder, downer_key = Account.create(), Account.create()
    contract, storage, calls = fake_backend(BROKER, code=b"\x60\x80", supports=True,
                                            holder=(True, holder.address), reserved=True)
    one = intake(tmp_path, contract, storage)
    assert lodge(one, downer_key) == (403, {"error": "the signature is not the request owner's"})
    assert calls == [("_getDORequest", REQUEST), ("doTerms", REQUEST),
                     ("get_code", Web3.to_checksum_address(BROKER)), ("supportsInterface", RESOLVER_INTERFACE_ID),
                     ("holderOf", REQUEST)]
    assert lodge(one, holder) == (200, {"status": "pinned", "cid": CID})


def test_a_reserved_request_whose_resolver_finds_no_holder_lodges_nothing(tmp_path):
    anyone = Account.create()
    contract, storage, calls = fake_backend(BROKER, code=b"\x60\x80", supports=True,
                                            holder=(False, "0x" + "00" * 20), reserved=True)
    one = intake(tmp_path, contract, storage)
    assert lodge(one, anyone) == (403, {"error": "the request's owner resolves no holder"})
    assert owner_of(one, one.backends[NETWORK]) == NO_HOLDER


def test_a_reserved_request_whose_downer_answers_no_resolver_lodges_nothing_and_the_line_names_why(tmp_path, caplog):
    """The downer without code, a contract whose supportsInterface answers
    false and one whose supportsInterface reverts: not even the downer's own
    key lodges, and the line names that the downer answers no resolver."""
    caplog.set_level(logging.INFO, logger="test-intake")
    for n, (code, supports) in enumerate([(b"", None), (b"\x60\x80", False),
                                          (b"\x60\x80", ContractLogicError("execution reverted"))]):
        downer = Account.create()
        contract, storage, calls = fake_backend(downer.address, code=code, supports=supports,
                                                holder=(True, downer.address), reserved=True)
        one = intake(tmp_path / str(n), contract, storage)
        caplog.clear()
        assert lodge(one, downer) == (403, {"error": "the request's owner resolves no holder"})
        assert ("holderOf", REQUEST) not in calls
        assert owner_of(one, one.backends[NETWORK]) == NO_RESOLVER
        assert [r.getMessage() for r in caplog.records if "refusing" in r.getMessage()] == [
            f"[intake] {NETWORK} request {REQUEST}: the request holds the reserved flag and its data owner answers "
            f"no IReservationResolver (no code, or ERC-165 not answered true); refusing {CID}"]


def test_terms_not_recorded_are_read_again_and_then_the_rule_is_taken(tmp_path):
    owner = Account.create()
    contract, storage, calls = fake_backend(owner.address, recorded=(False, True))
    one = intake(tmp_path, contract, storage)
    one.CHAIN_RETRY_SECONDS = 0.05
    assert lodge(one, owner) == (200, {"status": "pinned", "cid": CID})
    assert calls == [("_getDORequest", REQUEST), ("doTerms", REQUEST), ("doTerms", REQUEST)]


def test_terms_not_recorded_to_the_end_of_the_chain_wait_answer_as_a_chain_read_that_did_not_answer(tmp_path):
    owner = Account.create()
    contract, storage, calls = fake_backend(owner.address, recorded=(False,))
    one = intake(tmp_path, contract, storage)
    one.CHAIN_RETRY_SECONDS = 0.05
    one.chain_wait_seconds = 0.3
    assert lodge(one, owner) == (503, {"error": "the chain did not answer; try again"})
    assert sum(1 for name, _ in calls if name == "doTerms") > 1 and one.ledger.count(NETWORK, REQUEST) == 0


def test_the_message_names_the_network_and_the_request():
    assert MESSAGE == "etny-intake|bloxberg_testnet|4935"
    assert owner_signature_message("ethereum_sepolia", "12") == "etny-intake|ethereum_sepolia|12"


def test_the_owners_signature_is_recognised_with_or_without_the_prefix_whatever_the_case_of_the_address():
    owner = Account.create()
    signature = sign(owner)
    bare = signature[2:] if signature.startswith("0x") else signature
    assert signed_by(MESSAGE, bare, owner.address)
    assert signed_by(MESSAGE, "0x" + bare, owner.address.lower())


def test_another_keys_signature_a_signature_of_another_message_and_garbage_are_not():
    owner, other = Account.create(), Account.create()
    assert not signed_by(MESSAGE, sign(other), owner.address)
    assert not signed_by(MESSAGE, sign(owner, owner_signature_message("bloxberg_testnet", 4936)), owner.address)
    assert not signed_by(MESSAGE, "0xnot-a-signature", owner.address)
    assert not signed_by(MESSAGE, "", owner.address)


def test_the_ledger_counts_a_requests_uploads(tmp_path):
    ledger = IntakeLedger(str(tmp_path / "ledger.json"))
    for cid in ("bafkreia", "bafkreib", "bafkreic"):
        ledger.add("bloxberg_testnet", 7, cid)
    ledger.add("bloxberg_testnet", 8, "bafkreia")
    ledger.add("ethereum_sepolia", 7, "bafkreid")
    assert ledger.count("bloxberg_testnet", 7) == 3
    assert ledger.count("bloxberg_testnet", "8") == 1
    assert ledger.count("bloxberg_testnet", 9) == 0
    assert OWNER_SIGNED_PAYLOADS_PER_REQUEST >= 256 + 4
