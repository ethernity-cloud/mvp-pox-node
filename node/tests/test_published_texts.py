"""The texts a validator publishes on chain as the agent reads them
(cas_resolver.published_texts): a contract's string[] read as its entries'
bytes, each taken as UTF-8 text by itself. An entry that is no such text is
passed over where one outside its form is, said with the same line where
there is one, and every other entry of the validator, and every other
validator, stands: a CAS's endpoints and ENS names (resolve_cas), the
validators' IPFS nodes (validator_ipfs_multiaddrs) and the members' REST
endpoints (record_request.Members.read; the record asked for and signed is
test_record_step's).

The answers are encoded by eth_abi and decoded by web3 over chain_stand_in."""
import logging

import pytest
from eth_abi import encode
from web3 import Web3

import cas_resolver
import record_request
import utils
from chain_stand_in import Chain, Contract, abi_of

LOG = logging.getLogger("published-texts")
REGISTRY, STORE, IPFS, APPROVALS = ("0x" + digits * 20 for digits in ("72", "73", "74", "a1"))
VALIDATORS = ["0x" + digits * 20 for digits in ("0a", "0b", "0c")]
NO_TEXT = b"/ip4/\xff"
PEER = "12D3KooW" + "A" * 44
MRENCLAVE, CERT = b"\x11" * 32, b"\x22" * 32


@pytest.fixture(autouse=True)
def own_process(monkeypatch):
    """A process that has passed over no published multiaddr."""
    monkeypatch.setattr(cas_resolver, "_passed_over_said", set())


def endpoint(n):
    return f"/ip4/198.51.100.{n}/tcp/19765".encode()


def ipfs(n):
    return f"/ip4/198.51.100.{n}/tcp/4001/p2p/{PEER}".encode()


def chain_of(**published):
    """web3 over a registry of VALIDATORS, each active, its key store and the
    contract of the validators' IPFS nodes; `published` {view: {validator:
    the entries' bytes}}."""
    chain = Chain(chain_id=31337)
    for address, abi in ((REGISTRY, cas_resolver.VALIDATOR_REGISTRY_ABI), (STORE, cas_resolver.CAS_KEY_STORE_ABI),
                         (IPFS, cas_resolver.IPFS_ENDPOINTS_ABI)):
        chain.contracts[address] = Contract(address, abi)
    chain.deploy(APPROVALS, "approvals")
    chain.answer(APPROVALS, "seats", [Web3.to_checksum_address(v) for v in VALIDATORS])
    chain.answer(APPROVALS, "registry", REGISTRY)
    chain.answer(REGISTRY, "setEpoch", 3)
    chain.answer(REGISTRY, "keyStore", STORE)
    chain.answer(REGISTRY, "validatorCount", len(VALIDATORS))
    chain.answer(REGISTRY, "validatorSet", lambda arguments, block: VALIDATORS[arguments[0]])
    chain.answer(REGISTRY, "isValidator", True)
    chain.answer(REGISTRY, "validators", (MRENCLAVE, CERT, True, 0, 0, 1, VALIDATORS[0]))
    for address, views in ((STORE, ("multiaddrsOf", "ensNamesOf")), (IPFS, ("ipfsMultiaddrsOf",))):
        for view in views:
            chain.answer(address, view, lambda arguments, block, view=view: published.get(view, {}).get(
                arguments[0].lower(), []))
    return Web3(chain)


@pytest.mark.parametrize("texts", [[], [""], ["/ip4/198.51.100.7/tcp/19765", "é", "x" * 100]])
def test_the_bytes_of_a_list_of_strings_are_encoded_as_the_strings(texts):
    assert encode(["bytes[]"], [[text.encode() for text in texts]]) == encode(["string[]"], [texts])
    assert cas_resolver.published_texts([text.encode() for text in texts]) == texts


def test_an_entry_that_is_no_utf8_text_is_none_in_its_place():
    assert cas_resolver.published_texts([endpoint(7), NO_TEXT, b"", b"\xc3\xa9", b"\xed\xa0\x80"]) == [
        endpoint(7).decode(), None, "", "é", None]


BESIDE = pytest.mark.parametrize("beside", [[], [endpoint(1)]], ids=["alone", "beside one of the form"])


@BESIDE
def test_the_other_members_endpoints_are_read_beside_an_entry_that_is_no_text(beside):
    w3 = chain_of(multiaddrsOf={VALIDATORS[0]: [NO_TEXT, *beside], VALIDATORS[1]: [endpoint(2)],
                                VALIDATORS[2]: [endpoint(3)]})
    approvals = w3.eth.contract(address=Web3.to_checksum_address(APPROVALS), abi=abi_of("approvals"))
    found = record_request.Members(w3, approvals).read(w3.provider.head)
    assert found.endpoints == {VALIDATORS[0]: [("198.51.100.1", 9081)] * len(beside),
                               VALIDATORS[1]: [("198.51.100.2", 9081)], VALIDATORS[2]: [("198.51.100.3", 9081)]}


@BESIDE
def test_a_cas_is_resolved_beside_an_entry_that_is_no_text(monkeypatch, caplog, beside):
    """A validator's own endpoint of the form is asked beside such an entry,
    and, where it has none, the next validator's."""
    caplog.set_level(logging.DEBUG, logger=LOG.name)
    asked = []
    monkeypatch.setattr(cas_resolver, "_fetch_identity", lambda host, timeout, port: asked.append(host) or {})
    monkeypatch.setattr(cas_resolver, "_attest", lambda *args: None)
    w3 = chain_of(multiaddrsOf={VALIDATORS[0]: [NO_TEXT, *beside], VALIDATORS[1]: [endpoint(2)]},
                  ensNamesOf={VALIDATORS[0]: [b"cas\xff.eth"]})
    selection = cas_resolver.resolve_cas(w3, REGISTRY, LOG, start_at=0)
    assert selection["index"] == (0 if beside else 1) and asked == ["198.51.100.1" if beside else "198.51.100.2"]
    assert [message for message in caplog.messages if "validator #" in message or "ENS" in message] == [
        r"CAS resolver: no ENS resolution for 'cas\\xff.eth'"]


@pytest.mark.parametrize("beside", [[], [ipfs(1)]], ids=["alone", "beside one of the form"])
def test_every_other_ipfs_node_is_named_beside_an_entry_that_is_no_text(caplog, beside):
    w3 = chain_of(ipfsMultiaddrsOf={VALIDATORS[0]: [NO_TEXT, *beside], VALIDATORS[1]: [ipfs(2)],
                                    VALIDATORS[2]: [ipfs(3)]})
    found = cas_resolver.validator_ipfs_multiaddrs(w3, REGISTRY, IPFS, LOG)
    assert found == [entry.decode() for entry in (*beside, ipfs(2), ipfs(3))]
    assert [record.getMessage() for record in caplog.records if record.name == LOG.name] == [
        f"IPFS peers: validator {Web3.to_checksum_address(VALIDATORS[0])} publishes '/ip4/\\\\xff', which is no "
        f"multiaddr of at most 256 printable characters; skipped"]


def test_an_entry_that_is_no_text_is_shown_within_the_bound_of_a_line():
    long = b"/ip4/" + b"\xff" * 100_000
    assert len(cas_resolver.entry_shown(long)) <= utils.SHOWN_MAX_CHARACTERS + 5
    assert cas_resolver.entry_shown(b"/ip4/x\n") == utils.shown("/ip4/x\n")
