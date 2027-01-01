"""What an order's stored challenge is held to beside its base64 and its CID
(utils.challenge_envelope_fault, utils.order_challenge): the tests of the
opener of a suite 2 challenge's envelope that need no key, form, suite, kind,
orderId, lengths and point, in the order of the specification's
suite2-envelope.json `opener.tests`. The cases of that file
(vectors.challenges) and of challenge-blob.json (vectors.sealed, .checks),
whole: one whose answer needs the key passes these tests. Beside them each
test failed in turn by an envelope of this module's own, those the files
hold no case of (form, suite) among them. The layout's figures are the
file's."""
import base64

import pytest

import utils
from litvm_spec import spec_json
from stored_challenges import BASE_POINT, envelope, line

PRIME = 2 ** 384 - 2 ** 128 - 2 ** 96 + 2 ** 32 - 1
NEEDS_KEY = ("aead", "utf8")
TESTS = ["form", "suite", "kind", "orderId", "lengths", "point"]
FIELD = "its challenge (metadata1 field 4)"


def judged(stored):
    """The agent's answer to the stored line `stored`, named by its CID."""
    return utils.order_challenge(stored, utils.unixfs_cid(stored))


def test_each_challenge_case_of_the_specification_fails_the_test_it_names_or_passes_those_that_need_no_key():
    found = []
    for case in spec_json("suite2-envelope.json")["vectors"]["challenges"]:
        sealed = bytes.fromhex(case["hex"][2:])
        assert (len(sealed), len(base64.b64encode(sealed))) == (case["envelopeBytes"], case["lineChars"])
        why = case["expected"].get("why")
        if case["name"] == "order-7":
            # One field's envelope, whose order id is 0, read for order 7: as
            # the challenge it is it passes.
            assert why == "orderId" and not any(sealed[17:25])
            why = None
        assert utils.challenge_envelope_fault(sealed) == (None if why in NEEDS_KEY else why), case["name"]
        stored = base64.b64encode(sealed)
        assert judged(stored) == ((stored.decode(), None) if why is None or why in NEEDS_KEY else
                                  (None, f"{FIELD} is no envelope of a suite 2 challenge ({why})")), case["name"]
        found.append(why)
    assert len(found) == 10 and {"kind", "lengths", "point", "aead", None} == set(found)


def test_each_sealed_line_of_the_challenge_blobs_cases_is_taken_and_the_json_envelope_is_not():
    vectors = spec_json("challenge-blob.json")["vectors"]
    lines = [vectors["sealed"]["line"]] + [case["line"] for case in vectors["checks"]]
    faults = [judged(text.encode())[1] for text in lines]
    names = ["sealed"] + [case["name"] for case in vectors["checks"]]
    assert dict(zip(names, faults)) == {
        "sealed": None, "blob": None, "first-coefficient-3329": None, "one-field": None, "does-not-open": None,
        "suite-1-envelope": f"{FIELD} is no envelope of a suite 2 challenge (form)"}


def point(x, y, first=4):
    return bytes([first]) + x.to_bytes(48, "big") + y.to_bytes(48, "big")


X, Y = (int.from_bytes(BASE_POINT[at:at + 48], "big") for at in (1, 49))
# The y of the curve's point of x 0: the prime is 3 modulo 4.
ROOT_OF_B = pow(utils.P384_B, (PRIME + 1) // 4, PRIME)

FAILING = {
    "no byte": ("form", b""),
    "30 bytes": ("form", envelope()[:30]),
    "AAAA, three zero bytes": ("form", base64.b64decode("AAAA")),
    "another magic": ("form", envelope(magic=b"ECE3")),
    "another format": ("form", envelope(form=2)),
    "a JSON object": ("form", b'{"ciphertext":"ab","nonce":"00","authTag":"00","x":"1","y":"2"}'),
    "another kem_id": ("suite", envelope(suite="005000020002")),
    "another kdf_id": ("suite", envelope(suite="005100010002")),
    "another aead_id": ("suite", envelope(suite="005100020001")),
    "the PSK mode": ("suite", envelope(mode=1)),
    "no kind's byte, 0": ("suite", envelope(kind=0)),
    "no kind's byte, 7": ("suite", envelope(kind=7)),
    "a ready object in the base mode": ("suite", envelope(kind=6)),
    "a ready object in its own mode": ("kind", envelope(kind=6, mode=1)),
    "a session input": ("kind", envelope(kind=4)),
    "an order's id": ("orderId", envelope(order=1)),
    "an order id of its highest byte": ("orderId", envelope(order=1 << 56)),
    "encLen 1,664": ("lengths", envelope(lengths=(1664, 81))),
    "an encapsulation of 1,664 bytes": ("lengths", envelope(enc=bytes(1664))),
    "a ciphertext cut by one byte": ("lengths", envelope()[:-1]),
    "a byte after the ciphertext": ("lengths", envelope() + b"\0"),
    "a ciphertext of 16 bytes": ("lengths", envelope(16)),
    "a ciphertext of 4,113 bytes": ("lengths", envelope(4113)),
    "a header alone": ("lengths", envelope(0, enc=b"")),
    "a compressed point's first byte": ("point", envelope(point=point(X, Y, 2))),
    "a hybrid point's first byte": ("point", envelope(point=point(X, Y, 7))),
    "a point off the curve": ("point", envelope(point=point(X, Y ^ 1))),
    "x at the field prime, a point once reduced": ("point", envelope(point=point(PRIME, ROOT_OF_B))),
    "y above the field prime": ("point", envelope(point=point(X, 2 ** 384 - 1))),
    "zeros": ("point", envelope(point=bytes(97))),
}


@pytest.mark.parametrize("case", list(FAILING))
def test_an_envelope_that_fails_a_test_is_no_challenge_and_the_first_it_fails_is_named(case):
    why, sealed = FAILING[case]
    assert utils.challenge_envelope_fault(sealed) == why
    assert judged(base64.b64encode(sealed)) == (None, f"{FIELD} is no envelope of a suite 2 challenge ({why})")


def test_each_test_is_failed_by_a_case_and_they_are_judged_in_the_specifications_order():
    assert list(dict.fromkeys(why for why, _ in FAILING.values())) == TESTS
    tests = [test["why"] for test in spec_json("suite2-envelope.json")["opener"]["tests"]]
    assert tests == TESTS + list(NEEDS_KEY)
    # An envelope that fails every one is named by the first; each test
    # mended, by the next.
    wrong = dict(form=2, suite="005000020002", kind=2, order=5, lengths=(1, 1), point=bytes(97))
    for name, mended in zip(TESTS, ("form", "suite", "kind", "order", "lengths", "point")):
        assert utils.challenge_envelope_fault(envelope(**wrong)) == name
        del wrong[mended]
    assert utils.challenge_envelope_fault(envelope(**wrong)) is None


@pytest.mark.parametrize("ciphertext", [17, 80, 1730, 4112])
def test_a_challenge_of_each_length_within_its_bounds_is_taken_byte_for_byte(ciphertext):
    stored = line(ciphertext, seed=ciphertext)
    assert judged(stored) == (stored.decode("ascii"), None)
    assert judged(stored + b"\n")[1] == f"{FIELD} is not standard base64"
    other = utils.unixfs_cid(line(ciphertext, seed=1))
    assert utils.order_challenge(stored, other) == (None, f"{FIELD} is not the raw CIDv1 of its bytes")


def test_both_roots_of_a_points_y_and_its_least_x_are_taken():
    assert utils.challenge_envelope_fault(envelope(point=point(X, PRIME - Y))) is None
    assert ROOT_OF_B * ROOT_OF_B % PRIME == utils.P384_B
    assert utils.challenge_envelope_fault(envelope(point=point(0, ROOT_OF_B))) is None


def test_the_figures_are_the_specifications():
    spec = spec_json("suite2-envelope.json")
    at = {entry["field"]: entry for entry in spec["layout"]}
    assert spec["headerBytes"] == utils.ENVELOPE_HEADER_BYTES == at["ctLen"]["offset"] + at["ctLen"]["bytes"]
    assert [(at[name]["offset"], at[name]["bytes"]) for name in (
        "magic", "format", "kemId", "kdfId", "aeadId", "mode", "kind", "orderId", "encLen", "ctLen")] == [
        (0, 4), (4, 1), (5, 2), (7, 2), (9, 2), (11, 1), (12, 1), (17, 8), (25, 2), (27, 4)]
    assert at["magic"]["value"].encode() == utils.ENVELOPE_MAGIC and int(at["format"]["value"], 16) == utils.ENVELOPE_FORMAT
    assert bytes.fromhex("".join(at[name]["value"][2:] for name in ("kemId", "kdfId", "aeadId"))) == utils.ENVELOPE_SUITE
    tests = {test["why"]: test["test"] for test in spec["opener"]["tests"]}
    assert f"encLen is {utils.ENVELOPE_ENC_BYTES:,}" in tests["lengths"]
    assert f"ctLen is {utils.CHALLENGE_CT_MIN} to {utils.CHALLENGE_CT_MAX:,}" in tests["lengths"]
    assert f"the last {utils.ENVELOPE_POINT_BYTES} bytes of enc" in tests["point"]
    assert "0x01 for kind 0x06, 0x00 for kinds 0x01 to 0x05" in tests["suite"]
    assert utils.ENVELOPE_MODES == {**{kind: 0 for kind in range(1, 6)}, 6: 1}
    assert utils.P384_PRIME == PRIME and (Y * Y - X ** 3 + 3 * X - utils.P384_B) % PRIME == 0
