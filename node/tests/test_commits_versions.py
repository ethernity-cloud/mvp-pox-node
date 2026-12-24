"""The expectedVersion of a record of a row's .commits object
(order_rows.records_of, record_why): a JSON number whose value is a whole
number of 0 to VERSION_MAX, whatever its literal
(pox-smart-contract-litvm spec/session-commits.json record.numberRule).
The object's numbers are read as decimal.Decimal, and the value is held
finite, then to 0 and VERSION_MAX as a Decimal, then integral, before it is
converted: each literal below is read within a second. The numbers cases
of session-commits.json whole; a row whose .commits names a version of an
exponent of 300,000,000 is held back within a tick, said once, and sent
once its object is in the form, on rows_net's stand-ins."""
import json
import time

import pytest

import order_rows
from litvm_spec import spec_json
from rows_net import Net
from test_session_records import compact, fold_records, stage_saves, until

# The most seconds one read of a .commits object takes here.
READ_SECONDS = 1.0
REFUSED = "its record 0 is outside the record form (expectedVersion)"


def written(literal):
    """The .commits object of the fold's record 1 (expectedVersion 1, its
    previous a CID) with its expectedVersion written as `literal`."""
    record = fold_records()[1]
    assert record["expectedVersion"] == 1
    text = compact([record])
    assert text.count(b'"expectedVersion":1,') == 1
    return text.replace(b'"expectedVersion":1,', b'"expectedVersion":' + literal.encode() + b",")


def timed(data):
    begun = time.monotonic()
    found = order_rows.records_of(data)
    assert time.monotonic() - begun < READ_SECONDS
    return found


@pytest.mark.parametrize("literal, why", [
    ("1e300000000", REFUSED),
    ("1E+300000000", REFUSED),
    ("1e9999999999999999999", REFUSED),
    ("1e-300000000", REFUSED),
    ("1E+19", REFUSED),
    ("1.5", REFUSED),
    ("-1", REFUSED),
    ("9" * 30_000, REFUSED),
    (str(order_rows.VERSION_MAX + 1), REFUSED),
    ("NaN", "it is no JSON"),
    ("Infinity", "it is no JSON"),
    ("true", REFUSED),
    ('"7"', REFUSED),
], ids=lambda value: value[:24])
def test_a_version_outside_its_form_is_refused_within_a_second(literal, why):
    records, found = timed(written(literal))
    assert records is None and found == why


@pytest.mark.parametrize("literal, value", [
    (str(order_rows.VERSION_MAX), order_rows.VERSION_MAX),
    ("9007199254740991.0", order_rows.VERSION_MAX),
    ("9.007199254740991e15", order_rows.VERSION_MAX),
    ("7", 7), ("7.0", 7), ("7e0", 7), ("0.7e1", 7), ("700e-2", 7),
], ids=lambda value: str(value)[:24])
def test_a_version_of_its_form_is_taken_as_a_whole_number_within_a_second(literal, value):
    records, why = timed(written(literal))
    assert why is None and records[0]["expectedVersion"] == value and type(records[0]["expectedVersion"]) is int


def test_a_first_commit_is_taken_at_version_zero_whatever_its_literal():
    record = fold_records()[0]
    assert record["expectedVersion"] == 0 and record["previous"] == ""
    for literal in ("0", "0.0", "0e5", "-0", "0E-300000000"):
        text = compact([record]).replace(b'"expectedVersion":0,', b'"expectedVersion":' + literal.encode() + b",")
        records, why = timed(text)
        assert why is None and records[0]["expectedVersion"] == 0, literal


def test_the_numbers_cases_of_the_specification_are_read_as_it_states():
    cases = spec_json("session-commits.json")["numbers"]["cases"]
    assert [c["written"] for c in cases] == ["7.0", "7e0", "7.5", '"7"', "9007199254740992"]
    for case in cases:
        envelope = case["envelopeJson"]
        commits = envelope[envelope.index('"commits":') + len('"commits":'):envelope.index(',"objects":')]
        assert json.loads(envelope)["esr"]["commits"] == json.loads(commits)
        assert ('"expectedVersion":' + case["written"] + ",") in commits
        records, why = timed(commits.encode())
        if all(case["verifies"]):
            assert why is None and [r["expectedVersion"] for r in records] == [7, 0], case["name"]
        else:
            assert records is None and why == REFUSED, case["name"]
        # The object the trustedzone writes holds the records that verify,
        # its numbers plain decimals.
        written_records, why = timed(case["commitsObject"].encode())
        assert why is None and written_records == json.loads(case["commitsObject"]), case["name"]
        assert len(written_records) == case["verifies"].count(True)


def test_a_row_whose_version_has_a_huge_exponent_is_held_back_within_a_tick_and_sent_once_in_form(tmp_path, caplog):
    net = Net(tmp_path)
    records = stage_saves(net, 0, [1])
    net.store.objects["session.output.0.commits"] = written("1e300000000")
    begun = time.monotonic()
    for _ in range(3):
        net.tick()
    assert time.monotonic() - begun < 3 * READ_SECONDS
    assert net.chain.handed == []
    lines = [r.getMessage() for r in caplog.records if "outside its form" in r.getMessage()]
    assert lines == [f"Order 7: its session.output.0.commits is outside its form ({REFUSED}); its row and those "
                     f"behind it wait, and it is read again at each tick"]
    net.store.objects["session.output.0.commits"] = compact(records)
    assert until(net, lambda: len(net.session.outputs) == 1)
    assert [t["name"] for t in net.sent("addOutputWithCommits")] == ["addOutputWithCommits"]
