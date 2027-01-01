"""Stored client challenges for the tests that run an order or judge a request
(utils.order_challenge): the envelope of a suite 2 challenge by the layout of
pox-smart-contract-litvm spec/suite2-envelope.json, its encapsulation and its
ciphertext any bytes, its P-384 point the curve's base point (FIPS 186-4
D.1.2.4), so that it passes the opener's tests that need no key and opens
under none; and the line a runner stores of it, its base64."""
import base64
import random

# The uncompressed base point of P-384.
BASE_POINT = bytes.fromhex(
    "04"
    "aa87ca22be8b05378eb1c71ef320ad746e1d3b628ba79b9859f741e082542a385502f25dbf55296c3a545e3872760ab7"
    "3617de4a96262c6f5d9e98bf9292dc29f8f41dbd289a147ce9da3113b5f0b8c00a60b1ce1d7e819d7a431d7c90ea0e5f")


def envelope(ciphertext=80, seed=0, magic=b"ECE2", form=1, suite="005100020002", mode=0, kind=1, version=1, order=0,
             enc=None, lengths=None, point=BASE_POINT):
    """The bytes of an envelope: its header, each field as given, encLen and
    ctLen the pair `lengths` or the lengths of what follows, 1,568 bytes
    drawn from `seed` with `point` after them (or `enc` whole), and
    `ciphertext` drawn bytes."""
    drawn = random.Random(seed)

    def taken(count):
        return drawn.getrandbits(8 * count).to_bytes(count, "big") if count else b""
    enc = taken(1568) + point if enc is None else enc
    given = (len(enc), ciphertext) if lengths is None else lengths
    header = (magic + bytes([form]) + bytes.fromhex(suite) + bytes([mode, kind]) + version.to_bytes(4, "big")
              + order.to_bytes(8, "big") + given[0].to_bytes(2, "big") + given[1].to_bytes(4, "big"))
    return header + enc + taken(ciphertext)


def line(ciphertext=80, seed=0, **fields):
    """The stored line of an envelope: 2,368 characters for the 80 bytes of a
    challenge of 64."""
    return base64.b64encode(envelope(ciphertext, seed, **fields))
