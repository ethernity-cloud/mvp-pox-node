"""broker (PHASE-E-PLAN.md E30, F.3): the farm invitation of
pox-smart-contract-litvm spec/farm-invite.json at SPEC_COMMIT
(tests/litvm_spec.py; the module skips where no checkout holds the commit)
parsed from its configuration string and its signer recovered with
eth_account under the fixture's EIP-712 domain (the agent never does this
live: the domain is the broker's); the refusal record."""
from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import keccak

import broker
from litvm_spec import module_specs

FIXTURE = module_specs("farm-invite.json")
EXAMPLE = FIXTURE["example"]
NODE = "0x" + "11" * 20
FARM = EXAMPLE["farm"]


def test_the_configuration_string_is_taken_apart():
    assert broker.parse_farm_invite(EXAMPLE["configString"]) == (FARM, EXAMPLE["expiresAt"], EXAMPLE["signature"])
    assert broker.parse_farm_invite(f" {EXAMPLE['configString']}\n") == (FARM, EXAMPLE["expiresAt"], EXAMPLE["signature"])


def test_malformed_strings_are_none():
    farm, expires, sig = EXAMPLE["configString"].split(":")
    for value in ("", None, f"{farm}:{expires}", f"{farm}:{expires}:{sig}:x", f"{farm[:-1]}:{expires}:{sig}",
                  f"{farm}:soon:{sig}", f"{farm}:-1:{sig}", f"{farm}:01:{sig}", f"{farm}:{expires}:{sig[:-2]}",
                  f"{farm}:{expires}:{sig[2:]}", f"{farm}:{expires}:0x{'zz' * 65}"):
        assert broker.parse_farm_invite(value) is None, value


def test_the_signer_recovered_under_the_fixture_domain_is_the_farm_owner():
    farm, expires_at, signature = broker.parse_farm_invite(EXAMPLE["configString"])
    signable = encode_typed_data(
        domain_data=FIXTURE["domain"], message_types=FIXTURE["types"],
        message_data={"farm": farm, "node": EXAMPLE["node"], "expiresAt": expires_at})
    assert keccak(b"\x19" + signable.version + signable.header + signable.body).hex() == EXAMPLE["digest"][2:]
    recovered = Account.recover_message(signable, signature=signature)
    assert recovered.lower() == EXAMPLE["recoveredOwner"].lower() == farm
    # The owner key of the fixture signs the same digest.
    assert Account.from_key(FIXTURE["keys"]["ownerPrivateKey"]).address.lower() == farm
    # Another node's invitation does not recover to the farm.
    other = encode_typed_data(
        domain_data=FIXTURE["domain"], message_types=FIXTURE["types"],
        message_data={"farm": farm, "node": NODE, "expiresAt": expires_at})
    assert Account.recover_message(other, signature=signature).lower() != farm


def test_the_refusal_record_is_keyed_by_invitation_and_broker(tmp_path):
    path = broker.farm_refusal_path(tmp_path)
    invite = EXAMPLE["configString"]
    assert broker.farm_join_refused(path, invite, "0xB0A0") is False
    broker.record_farm_join_refused(path, invite, "0xb0a0", "invitation used")
    assert broker.farm_join_refused(path, invite, "0xB0A0") is True
    assert broker.farm_join_refused(path, invite, "0xB0A1") is False
    assert broker.farm_join_refused(path, invite + "0", "0xB0A0") is False
