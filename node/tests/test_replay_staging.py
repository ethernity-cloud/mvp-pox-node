"""capability.verify_p384 over signatures a P-384 key of the test makes,
ECDSA over SHA-256 in DER."""
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import capability


def pem_of(private):
    return private.public_key().public_bytes(serialization.Encoding.PEM,
                                            serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def test_verify_p384_checks_a_signature_under_its_key_alone():
    key = ec.generate_private_key(ec.SECP384R1(), default_backend())
    pem = pem_of(key)
    text = "the signed text"
    signature = key.sign(text.encode(), ec.ECDSA(hashes.SHA256())).hex()
    assert capability.verify_p384(pem, text, signature)
    assert not capability.verify_p384(pem, text + " ", signature)
    other = pem_of(ec.generate_private_key(ec.SECP384R1(), default_backend()))
    assert not capability.verify_p384(other, text, signature)
    assert capability.verify_p384("not a key", "x", "00") is False
    assert capability.verify_p384(pem, "x", "zz") is False
    assert capability.p384_public_key("") is None
    # A secp256k1 key is not a P-384 key.
    k1 = ec.generate_private_key(ec.SECP256K1(), default_backend())
    assert capability.p384_public_key(pem_of(k1)) is None
