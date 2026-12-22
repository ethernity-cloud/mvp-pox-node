"""pox20: a handle binds a PoX whose address holds code and whose VERSION()
answers "2.0" and no other word, and the six contracts it names
(matchingAddress, pricingAddress, readerAddress, reservationBrokerAddress,
erc20Address, approvalsAddress), the broker alone admitted at the zero
address; every other answer is pox20.NotRelease, whose text says what the
PoX answered, and a read the RPC does not answer propagates."""
from types import SimpleNamespace

import pytest
from eth_abi.exceptions import InsufficientDataBytes
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

import pox20

POX = "0x" + "ee" * 20
NAMED = {"matchingAddress": "0x" + "11" * 20, "pricingAddress": "0x" + "22" * 20, "readerAddress": "0x" + "33" * 20,
         "reservationBrokerAddress": "0x" + "44" * 20, "erc20Address": "0x" + "55" * 20,
         "approvalsAddress": "0x" + "66" * 20}


class Contract:
    """A contract at `address` whose functions answer `answers` on call(),
    or raise the answer that is an exception; each call is recorded."""

    def __init__(self, address, answers, calls):
        self.address = address
        self.functions = SimpleNamespace(**{name: self.__function(name, value, calls)
                                            for name, value in answers.items()})

    @staticmethod
    def __function(name, value, calls):
        def call():
            calls.append(name)
            if isinstance(value, BaseException):
                raise value
            return value
        return lambda: SimpleNamespace(call=call)


class W3:
    """A chain whose PoX at POX holds `code` and answers `answers`: the
    agent's PoX ABI reaches every function but matchingAddress and
    approvalsAddress, which the contract bound under pox20.NAMES_ABI
    reaches."""

    def __init__(self, answers, code=b"\x60\x80"):
        self.calls = []
        self.answers = answers
        self.code = code
        self.bound = []
        w3 = self

        class Eth:
            def get_code(self, address):
                w3.calls.append(("get_code", address))
                return w3.code

            def contract(self, address, abi, decode_tuples=False):
                w3.bound.append((address, abi))
                names = {"matchingAddress", "approvalsAddress"}
                if abi is pox20.NAMES_ABI:
                    held = {k: v for k, v in w3.answers.items() if k in names}
                else:
                    held = {}
                return Contract(address, held, w3.calls)
        self.eth = Eth()

    def to_checksum_address(self, address):
        return address

    def pox(self):
        names = {"matchingAddress", "approvalsAddress"}
        return Contract(POX, {k: v for k, v in self.answers.items() if k not in names}, self.calls)


def answers(**over):
    return {"VERSION": "2.0", **NAMED, **over}


def test_a_pox_of_the_release_names_its_six_contracts():
    w3 = W3(answers())
    named = pox20.release_addresses(w3, w3.pox())
    assert named == {"matching": NAMED["matchingAddress"], "pricing": NAMED["pricingAddress"],
                     "reader": NAMED["readerAddress"], "broker": NAMED["reservationBrokerAddress"],
                     "token": NAMED["erc20Address"], "approvals": NAMED["approvalsAddress"]}
    # The code first, then VERSION(), then the six names, the matching
    # contract the PoX's own answer.
    assert w3.calls[:2] == [("get_code", POX), "VERSION"]
    assert w3.calls[2:] == ["matchingAddress", "pricingAddress", "readerAddress", "reservationBrokerAddress",
                            "erc20Address", "approvalsAddress"]
    assert w3.bound == [(POX, pox20.NAMES_ABI)]


def test_a_pox_without_a_broker_is_the_release_s_and_binds_none():
    w3 = W3(answers(reservationBrokerAddress=pox20.ZERO_ADDRESS))
    named = pox20.release_addresses(w3, w3.pox())
    assert named["broker"] == pox20.ZERO_ADDRESS
    assert pox20.bind(w3, named["broker"], "[broker]") is None
    assert pox20.bind(w3, named["reader"], "[reader]").address == NAMED["readerAddress"]


@pytest.mark.parametrize("word", ["1.2", "1.0", "2.0.1", " 2.0", "2.1", ""])
def test_another_word_is_no_pox_of_the_release_and_nothing_further_is_read(word):
    w3 = W3(answers(VERSION=word))
    with pytest.raises(pox20.NotRelease) as refused:
        pox20.release_addresses(w3, w3.pox())
    assert str(refused.value) == f"answers VERSION() {word!r}, not \"2.0\""
    assert w3.calls == [("get_code", POX), "VERSION"]


def test_a_long_answer_is_quoted_up_to_its_bound():
    w3 = W3(answers(VERSION="9" * 100))
    with pytest.raises(pox20.NotRelease) as refused:
        pox20.release_addresses(w3, w3.pox())
    assert repr("9" * pox20.VERSION_QUOTED_MAX) in str(refused.value)
    assert "9" * (pox20.VERSION_QUOTED_MAX + 1) not in str(refused.value)


@pytest.mark.parametrize("error", [ContractLogicError("execution reverted"), BadFunctionCallOutput("empty"),
                                   InsufficientDataBytes("0 bytes")])
def test_a_version_that_reverts_or_does_not_decode_is_no_pox_of_the_release(error):
    w3 = W3(answers(VERSION=error))
    with pytest.raises(pox20.NotRelease) as refused:
        pox20.release_addresses(w3, w3.pox())
    assert str(refused.value) == "has no VERSION(): the call reverts or its answer does not decode"


def test_an_address_that_holds_no_code_is_no_pox_and_nothing_is_called():
    w3 = W3(answers(), code=b"")
    with pytest.raises(pox20.NotRelease) as refused:
        pox20.release_addresses(w3, w3.pox())
    assert str(refused.value) == "holds no code"
    assert w3.calls == [("get_code", POX)]


@pytest.mark.parametrize("function, what", [("matchingAddress", "matching"), ("pricingAddress", "pricing"),
                                            ("readerAddress", "reader"), ("erc20Address", "token"),
                                            ("approvalsAddress", "approvals")])
def test_a_contract_named_by_the_zero_address_is_no_pox_of_the_release(function, what):
    w3 = W3(answers(**{function: pox20.ZERO_ADDRESS}))
    with pytest.raises(pox20.NotRelease) as refused:
        pox20.release_addresses(w3, w3.pox())
    assert f"names no {what} contract ({function}() answers the zero address)" in str(refused.value)


@pytest.mark.parametrize("function", list(NAMED))
def test_a_name_that_reverts_is_no_pox_of_the_release(function):
    w3 = W3(answers(**{function: ContractLogicError("execution reverted")}))
    with pytest.raises(pox20.NotRelease) as refused:
        pox20.release_addresses(w3, w3.pox())
    assert f"its {function}() reverts or its answer does not decode" in str(refused.value)


@pytest.mark.parametrize("where", ["VERSION", "matchingAddress", "erc20Address"])
def test_an_rpc_failure_is_no_answer_and_propagates(where):
    w3 = W3(answers(**{where: ConnectionError("refused")}))
    with pytest.raises(ConnectionError):
        pox20.release_addresses(w3, w3.pox())


def test_an_rpc_failure_of_the_code_read_propagates():
    w3 = W3(answers())

    def refused(address):
        raise ConnectionError("refused")
    w3.eth.get_code = refused
    with pytest.raises(ConnectionError):
        pox20.release_addresses(w3, w3.pox())
