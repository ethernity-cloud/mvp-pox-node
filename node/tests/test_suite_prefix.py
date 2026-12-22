"""The suite prefix of a DO request's string (utils.suite_of): a string whose
first bytes are `v`, a digit 3 to 9, then `:` or `s:` names the suite of the
digit less 2, a session with `s:`; any other first bytes name suite 1 and
no session, the bytes compared as they are. Held to every vector and every
pair of pox-smart-contract-litvm spec/reserved-prefixes.json `suitePrefix`
at SPEC_COMMIT (tests/litvm_spec.py)."""
import pytest

import utils
from litvm_spec import spec_json


def prefixes():
    return spec_json("reserved-prefixes.json")["suitePrefix"]


def test_every_vector_names_its_suite_and_its_session():
    vectors = prefixes()["vectors"]
    assert len(vectors) == 20
    for vector in vectors:
        assert utils.suite_of(vector["text"]) == (vector["suite"], vector["session"]), vector["name"]
        assert utils.suite_of(vector["text"].encode("utf-8")) == (vector["suite"], vector["session"]), vector["name"]


def test_every_pair_names_its_suites_and_whether_they_agree():
    for pair in prefixes()["agreements"]:
        payload, _ = utils.suite_of(pair["payload"])
        given, _ = utils.suite_of(pair["input"])
        assert (payload, given) == (pair["payloadSuite"], pair["inputSuite"]), pair["name"]
        assert (payload == given) is pair["agree"], pair["name"]


@pytest.mark.parametrize("text, expected", [
    ("v3s:" + "x" * 1000, (1, True)),
    ("v9:", (7, False)),
    ("v4\u00e9:", (1, False)),
    (b"v4s:\xff", (2, True)),
    (b"\xffv4:", (1, False)),
])
def test_the_bytes_are_compared_as_they_are(text, expected):
    assert utils.suite_of(text) == expected
