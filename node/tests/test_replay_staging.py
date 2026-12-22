"""replay (PHASE-E-PLAN.md E34): the successor's spool path of a
predecessor's input and the check of a file's bytes against a row's digest,
read in blocks; and capability.verify_p384 over the fixture fence
signatures of pox-smart-contract-litvm spec/session-fence.json under the
trustedzone key of spec/capability-record.json at SPEC_COMMIT
(tests/litvm_spec.py; the test that reads a spec file skips where no
checkout holds the commit)."""
from pathlib import Path

from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

import capability
import replay
from litvm_spec import spec_json


def pem_of(private):
    return private.public_key().public_bytes(serialization.Encoding.PEM,
                                            serialization.PublicFormat.SubjectPublicKeyInfo).decode()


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
