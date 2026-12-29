"""broker.appointing_nodes, the announcing nodes of a
<NETWORK>_APPOINT_ACCEPT value: the addresses separated by commas, each
without the white space at its ends, an empty entry passed over, each in
lower case; the empty set for an empty value; None where an entry is not 0x
and 40 hex digits."""
import pytest

import broker

ONE = "0x" + "a9" * 20
TWO = "0x" + "b4" * 20


def test_one_address():
    assert broker.appointing_nodes(ONE) == {ONE}


def test_two_addresses_with_white_space_about_them_and_an_empty_entry_between_two_commas():
    assert broker.appointing_nodes(f"  {ONE} ,, \t{TWO}\n") == {ONE, TWO}


def test_either_letter_case_is_answered_in_lower_case():
    assert broker.appointing_nodes("0x" + "A9" * 20 + ",0x" + "b4" * 20) == {ONE, TWO}
    assert broker.appointing_nodes("0x" + "aB" * 20) == {"0x" + "ab" * 20}


@pytest.mark.parametrize("value", ["", None, " , ,"], ids=["the empty text", "none", "empty entries"])
def test_a_value_of_no_entry_is_the_empty_set(value):
    assert broker.appointing_nodes(value) == set()


@pytest.mark.parametrize("value", [
    "0x" + "a9" * 19 + "a", "a9" * 21, "0x" + "a9" * 19 + "ag", f"{ONE},0x" + "b4" * 19, f"{ONE},{TWO}x"],
    ids=["short of 40 hex digits", "without 0x", "another character", "one address and one short entry",
         "one address and one with a character after it"])
def test_an_entry_not_of_its_form_names_no_node(value):
    assert broker.appointing_nodes(value) is None
