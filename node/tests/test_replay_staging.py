"""replay (PHASE-E-PLAN.md E34, F.6; PRICING-PLAN.md section 6): the switch
mirrors replay.js switchDecision; the replay set is the predecessor's input
rows without a signed output row landed by its bound (a row unsigned or
signed by another wallet answers nothing, an etny-sw row verifying under
none of the certificates leaves no wallet and every input replayed, a row
logged after the bound answers nothing, the set in seq order), with vectors
built here (eth_account for the rows, cryptography for the P-384
attestation) and the replayed example of pox-smart-contract-litvm
spec/result-v5.json at SPEC_COMMIT (tests/litvm_spec.py; the tests that read
a spec file skip where no checkout holds the commit); the attestation's form
by network kind (MATCHING-SYNC-PLAN.md C03; OD10 B; reserved-prefixes.json at
pox-smart-contract-litvm 2f600f6); the certificate walk."""
import hashlib
from pathlib import Path

import pytest
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from eth_account import Account
from eth_account.messages import encode_defunct

import broker
import capability
import replay
import utils
from constants import RPC_REPLICA_LAG_BLOCKS
from litvm_spec import spec_json
PREDECESSOR = 4101
WINDOW = broker.HandoverOf(True, PREDECESSOR, True, 4102, 52_646_900, 52_647_800)

TASK_KEY = Account.from_key("0x" + "5a" * 32)
OTHER_KEY = Account.from_key("0x" + "6b" * 32)
WALLET = TASK_KEY.address.lower()


def input_cid(seq):
    return utils.unixfs_cid(f"input {seq}".encode())


def input_row(seq, order_id=PREDECESSOR, cid=None):
    return f"v1:{seq}:{order_id}:{cid or input_cid(seq)}:{'%064x' % seq}"


def output_row(seq, ack, signer=TASK_KEY, order_id=PREDECESSOR, status='ok', code=0, sig=None):
    cid, sha = f"bafkreiout{seq}", '%064x' % (1000 + seq)
    if sig is None:
        message = f"etny-so|{order_id}|{seq}|{ack}|{status}|{code}|{cid}|{sha}"
        sig = signer.sign_message(encode_defunct(text=message)).signature.hex()
        if not sig.startswith('0x'):
            sig = '0x' + sig
    return f"v1:{seq}:{order_id}:{ack}:{status}:{code}:{cid}:{sha}:{sig}"


def p384_key():
    return ec.generate_private_key(ec.SECP384R1(), default_backend())


def pem_of(private):
    return private.public_key().public_bytes(serialization.Encoding.PEM,
                                            serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def wallet_row(private, order_id=PREDECESSOR, wallet=WALLET, statement_form=False):
    """An etny-sw row signed in the plain form (the UTF-8 text) or the
    statement form (0xFF || "ecld-stmt-1" || 0x00 || the text)."""
    message = f"etny-sw|{order_id}|{wallet}".encode()
    if statement_form:
        message = b"\xffecld-stmt-1\x00" + message
    return f"v1:{order_id}:{wallet}:{private.sign(message, ec.ECDSA(hashes.SHA256())).hex()}"


# ------------------------------------------------------------------ the switch

def test_no_window_is_kind_none_with_no_replay():
    assert replay.switch_bound(None, 52_647_000, (0, 0), 1) == replay.Switch('none', 0, None)


def test_a_result_inside_the_window_is_result_block_for_an_inheritor_and_none_for_the_placed_successor():
    result_at = (1_800_000_000, 52_647_000)
    assert replay.switch_bound(WINDOW, 52_647_005, result_at, 1_800_000_000) == replay.Switch('resultBlock', 52_647_000, 52_647_000)
    assert replay.switch_bound(WINDOW, 52_647_005, result_at, 1_800_000_500) == replay.Switch('resultBlock', 52_647_000, 52_647_000)
    assert replay.switch_bound(WINDOW, 52_647_005, result_at, 1_799_999_999) == replay.Switch('none', 0, 52_647_000)


def test_to_block_passed_without_a_result_inside_is_kind_to_block():
    assert replay.switch_bound(WINDOW, WINDOW.to_block + 1, (0, 0), 1) == replay.Switch('toBlock', WINDOW.to_block, WINDOW.to_block)
    # A result past toBlock is a miss: the bound stays toBlock.
    assert replay.switch_bound(WINDOW, WINDOW.to_block + 5, (1, WINDOW.to_block + 2), 1) == replay.Switch('toBlock', WINDOW.to_block, WINDOW.to_block)
    # A result before fromBlock is not inside the window either.
    assert replay.switch_bound(WINDOW, WINDOW.to_block + 1, (1, WINDOW.from_block - 1), 1).kind == 'toBlock'


def test_the_window_still_open_without_a_result_is_undecided():
    assert replay.switch_bound(WINDOW, WINDOW.to_block, (0, 0), 1) is None
    assert replay.switch_bound(WINDOW, WINDOW.from_block + 1, (0, 0), 1) is None


def test_the_reads_are_pinned_eight_blocks_below_the_head():
    assert replay.pinned_block(100) == 100 - RPC_REPLICA_LAG_BLOCKS == 92


# --------------------------------------------------------------- the row parse

def test_the_rows_are_parsed_by_shape():
    assert replay.parse_input_row(input_row(3)) == replay.InputRow(3, PREDECESSOR, input_cid(3), '%064x' % 3)
    assert replay.parse_input_row("v1:close:4101") is None
    assert replay.parse_input_row("v2:0:4101:cid:sha") is None
    row = replay.parse_output_row(output_row(2, 1))
    assert (row.seq, row.order_id, row.ack, row.status, row.code) == (2, PREDECESSOR, 1, 'ok', 0)
    assert replay.parse_output_row("v1:0:4101:0:ok:0:cid:sha") is None
    assert replay.parse_wallet_row(f"v1:4101:{WALLET}:abcd") == replay.WalletRow(4101, WALLET, 'abcd')
    assert replay.parse_wallet_row(f"v1:x:{WALLET}:abcd") is None
    assert replay.trustedzone_name("v3:bafyimage:etny-nodenithy-amoy:bafycompose:ch:pk") == "etny-nodenithy-amoy"
    assert replay.trustedzone_name("v1:x") == ""


def test_the_output_row_signer_is_recovered_over_its_fields():
    assert replay.output_row_signer(replay.parse_output_row(output_row(0, 0))) == WALLET
    assert replay.output_row_signer(replay.parse_output_row(output_row(0, 0, signer=OTHER_KEY))) == OTHER_KEY.address.lower()
    assert replay.output_row_signer(replay.parse_output_row(output_row(0, 0, sig='0x' + 'ff' * 65))) is None
    assert replay.output_row_signer(replay.parse_output_row(output_row(0, 0, sig='zz'))) is None


# --------------------------------------------------------- the attestation

@pytest.mark.parametrize("statement_form", [True, False])
def test_the_task_wallet_is_attested_under_a_registry_certificate(statement_form):
    private, other = p384_key(), p384_key()
    row = replay.parse_wallet_row(wallet_row(private, statement_form=statement_form))
    assert replay.wallet_attested_by(row, PREDECESSOR, [pem_of(other), pem_of(private)], False) == WALLET
    assert replay.wallet_attested_by(row, PREDECESSOR, [pem_of(other)], False) is None
    assert replay.wallet_attested_by(row, PREDECESSOR, [], False) is None
    assert replay.wallet_attested_by(row, 4102, [pem_of(private)], False) is None
    assert replay.wallet_attested_by(None, PREDECESSOR, [pem_of(private)], False) is None
    # The DER of the key as hex is a certificate text too.
    der_hex = private.public_key().public_bytes(serialization.Encoding.DER,
                                                serialization.PublicFormat.SubjectPublicKeyInfo).hex()
    rows = [wallet_row(other, statement_form=statement_form), wallet_row(private, statement_form=statement_form)]
    assert replay.attested_wallet(rows, PREDECESSOR, ['0x' + der_hex], False) == WALLET


def test_on_a_matching_network_only_the_statement_form_attests_the_wallet():
    """reserved-prefixes.json statementForm.cutRule at
    pox-smart-contract-litvm 2f600f6: an etny-sw row verifies in the
    statement form alone where the pricing names a PoxMatching, in the
    plain form and the statement form elsewhere."""
    private = p384_key()
    plain = replay.parse_wallet_row(wallet_row(private))
    statement = replay.parse_wallet_row(wallet_row(private, statement_form=True))
    assert replay.wallet_attested_by(statement, PREDECESSOR, [pem_of(private)], True) == WALLET
    assert replay.wallet_attested_by(plain, PREDECESSOR, [pem_of(private)], True) is None
    assert replay.attested_wallet([wallet_row(private)], PREDECESSOR, [pem_of(private)], True) is None
    prefixes = spec_json("reserved-prefixes.json")
    rule = {r["statement"]: r for r in prefixes["statementForm"]["cutRule"]["rows"]}["etny-sw row"]
    assert (rule["matchingNetwork"], rule["otherNetwork"]) == (
        "the statement form only", "the plain form and the statement form")


@pytest.mark.parametrize("matching_network", [True, False])
def test_the_spec_statement_vectors_verify_in_their_form(matching_network):
    """reserved-prefixes.json's signed statements under capability-record.json's
    trustedzone key: the etny-sw row and the etny-cu|v2 line in the
    statement form verify on every network; the plain-form signature of the
    v2 line verifies as a statement on none; the v2 line's cusig verifies
    over its statement bytes and not as plain text."""
    record, prefixes = spec_json("capability-record.json"), spec_json("reserved-prefixes.json")
    pem = record["trustedzoneKey"]["publicKeyPem"]
    examples = {e["name"]: e for e in prefixes["statementForm"]["examples"]}
    assert capability.STATEMENT_PREFIX.hex() == prefixes["statementForm"]["prefixHex"] == record["statementPrefixHex"]
    sw = examples["etny-sw"]
    assert hashlib.sha256(capability.statement_bytes(sw["statement"])).hexdigest() == sw["statementBytesSha256"]
    assert capability.verify_statement(pem, sw["statement"], sw["signatureDerHex"], matching_network)
    order, wallet, sig = sw["row"].split(":")[1:]
    row = replay.WalletRow(int(order), wallet, sig)
    assert replay.wallet_attested_by(row, int(order), [pem], matching_network) == wallet.lower()
    v2 = examples["etny-cu-v2"]
    assert v2["statement"] == record["line"] and v2["signatureDerHex"] == record["signatureDerHex"]
    assert capability.verify_statement(pem, v2["statement"], v2["signatureDerHex"], matching_network)
    assert capability.verify_p384(pem, capability.statement_bytes(record["line"]), record["signatureDerHex"])
    assert not capability.verify_p384(pem, record["line"], record["signatureDerHex"])
    plain = examples["etny-cu-v2-plain"]
    assert capability.verify_p384(pem, plain["statement"], plain["signatureDerHex"])
    assert not capability.verify_p384(pem, capability.statement_bytes(plain["statement"]), plain["signatureDerHex"])


def test_verify_p384_checks_the_fixture_fence_signatures_under_the_trustedzone_key():
    pem = spec_json("capability-record.json")["trustedzoneKey"]["publicKeyPem"]
    for example in spec_json("session-fence.json")["examples"].values():
        assert capability.verify_p384(pem, example["signedText"], example["signatureDerHex"])
        assert not capability.verify_p384(pem, example["signedText"] + " ", example["signatureDerHex"])
    assert capability.verify_p384("not a key", "x", "00") is False
    assert capability.verify_p384(pem, "x", "zz") is False
    assert capability.p384_public_key("") is None
    # A secp256k1 key is not a P-384 key.
    k1 = ec.generate_private_key(ec.SECP256K1(), default_backend())
    assert capability.p384_public_key(pem_of(k1)) is None


# ------------------------------------------------------------ the replay set

INPUTS = [input_row(0), input_row(1), input_row(2), input_row(3), "v1:close:4101", input_row(0, order_id=4100)]


def seqs(rows):
    return [row.seq for row in rows]


def test_signed_rows_answer_and_unsigned_or_foreign_rows_do_not():
    outputs = [(5, output_row(0, 0)), (6, output_row(1, 2, signer=OTHER_KEY)), (7, output_row(2, 1, sig='0x' + 'ff' * 65)),
               (8, output_row(3, 3, order_id=4102))]
    assert seqs(replay.replay_set(PREDECESSOR, INPUTS, outputs, WALLET, None)) == [1, 2, 3]


def test_no_wallet_replays_every_input():
    outputs = [(5, output_row(0, 0)), (6, output_row(1, 1)), (7, output_row(2, 2)), (8, output_row(3, 3))]
    assert seqs(replay.replay_set(PREDECESSOR, INPUTS, outputs, None, None)) == [0, 1, 2, 3]
    assert seqs(replay.replay_set(PREDECESSOR, INPUTS, outputs, WALLET, None)) == []


def test_a_row_logged_after_the_bound_answers_nothing():
    outputs = [(5, output_row(0, 0)), (6, output_row(1, 1)), (7, output_row(2, 2))]
    assert seqs(replay.replay_set(PREDECESSOR, INPUTS, outputs, WALLET, 6)) == [1, 2, 3]
    assert replay.first_late_row([{'args': {'rowNumber': 7}}, {'args': {'rowNumber': 6}}]) == 6
    assert replay.first_late_row([]) is None


def test_the_set_comes_in_seq_order_and_a_notice_row_answers_too():
    inputs = [input_row(3), input_row(1), input_row(2), input_row(0)]
    outputs = [(9, output_row(0, 2, status='error', code=54))]
    assert seqs(replay.replay_set(PREDECESSOR, inputs, outputs, WALLET, None)) == [0, 1, 3]


def test_an_input_row_whose_cid_is_no_canonical_cid_is_left_out_as_a_row_of_another_format():
    cid = input_cid(1)
    inputs = [input_row(0), input_row(1, cid="orders"), input_row(2, cid=f"{cid}a"),
              input_row(3, cid=cid.upper()), input_row(4, cid="Qm" + "0" * 44), input_row(5)]
    assert seqs(replay.replay_set(PREDECESSOR, inputs, [], None, None)) == [0, 5]


def test_the_fixture_forced_example_leaves_its_second_input_and_the_successor_answers_it_first():
    result = spec_json("result-v5.json")
    forced = result["examples"]["forced"]["inputs"]
    replayed = result["examples"]["replayed"]["inputs"]
    wallet = forced["taskWallet"].lower()
    outputs = list(enumerate(forced["outputValues"]))
    assert replay.output_row_signer(replay.parse_output_row(forced["outputValues"][0])) == wallet
    rows = replay.replay_set(PREDECESSOR, forced["inputRows"], outputs, wallet, None)
    assert seqs(rows) == replayed["replayedSeqs"] == [1]
    assert [f"v1:{r.seq}:{r.order_id}:{r.cid}:{r.sha256}" for r in rows] == replayed["replayedInputRows"]
    first = replay.parse_output_row(replayed["outputValues"][0])
    assert (first.order_id, first.ack) == (replayed["orderId"], 1)
    assert replay.output_row_signer(first) == replayed["taskWallet"].lower()
    assert Account.from_key(replayed["taskWalletPrivateKey"]).address.lower() == replayed["taskWallet"].lower()


# ------------------------------------------------------- the certificate walk

class HashWalkRegistry:
    """A registry that answers only the hash walk, as ECImageRegistry,
    ECImageRegistryV2 and ECImageRegistryV4 do (MATCHING-SYNC-PLAN.md D01:
    none of them declares trustedZoneVersions): trustedZoneVersionsHash
    reverts past the last hash, getTrustedZoneImageCertPublicKey answers
    each hash's certificate."""

    def __init__(self, hashes, certs):
        self.hashes = hashes
        self.certs = certs

    def trustedZoneVersionsHash(self, name, version, i):
        assert (name, version) == ('tz', 'v3')
        if i >= len(self.hashes):
            raise ValueError("execution reverted")
        return self.hashes[i]

    def getTrustedZoneImageCertPublicKey(self, ipfs_hash):
        if self.certs[ipfs_hash] is None:
            raise ValueError("execution reverted")
        return self.certs[ipfs_hash]

    def __getattr__(self, name):
        raise AttributeError(f"the registry declares no {name}")


def test_every_listed_hash_has_its_certificate_held(monkeypatch):
    registry = HashWalkRegistry(['bafyA', 'bafyB', 'bafyC', 'bafyD', 'bafyE'],
                                {'bafyA': 'CERT-A', 'bafyB': 'CERT-B', 'bafyC': '', 'bafyD': 'CERT-A',
                                 'bafyE': None})
    walk = (registry.trustedZoneVersionsHash, registry.getTrustedZoneImageCertPublicKey)
    assert replay.registry_certificates(*walk, 'tz') == ['CERT-A', 'CERT-B']
    monkeypatch.setattr(replay, 'MAX_TRUSTEDZONE_VERSIONS', 1)
    assert replay.registry_certificates(*walk, 'tz') == ['CERT-A']
    assert replay.registry_certificates(lambda *a: (_ for _ in ()).throw(ValueError()), walk[1], 'tz') == []


def test_the_agent_walks_the_registry_by_its_hash_view():
    # etny-node.py names the view registry_certificates walks, which the
    # registry ABI the agent binds carries.
    source = (Path(__file__).resolve().parents[1] / "etny-node.py").read_text(encoding="utf-8")
    assert "replay.registry_certificates(registry.trustedZoneVersionsHash," in source
    assert "registry.trustedZoneVersions," not in source


def test_the_spool_path_and_the_digest_check(tmp_path, monkeypatch):
    assert replay.spooled_input_path(str(tmp_path), 4102, 7).endswith(str(Path('4102') / 'replay' / '7'))
    (tmp_path / 'abc').write_bytes(b'abc')
    (tmp_path / 'abd').write_bytes(b'abd')
    assert replay.digest_matches(str(tmp_path / 'abc'), 'BA7816BF8F01CFEA414140DE5DAE2223B00361A396177A9CB410FF61F20015AD')
    assert not replay.digest_matches(str(tmp_path / 'abd'),
                                     'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
    # The file is read in blocks of DIGEST_READ_BYTES: two bytes a block
    # give the digest of the whole.
    monkeypatch.setattr(replay, 'DIGEST_READ_BYTES', 2)
    assert replay.digest_matches(str(tmp_path / 'abc'), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
