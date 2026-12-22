"""The PoX a network's handle binds and the contracts it names.

A handle binds the PoX of its network's table only where the address holds
code and VERSION() answers RELEASE_VERSION, the word of the release this
agent serves, and no other. Such a PoX names its matching contract
(matchingAddress), its pricing (pricingAddress), its reader (readerAddress),
its reservation broker (reservationBrokerAddress), its token (erc20Address)
and its approvals contract (approvalsAddress); the broker alone may be the
zero address, a PoX without reserved orders. Every other answer is no PoX of
this agent (NotRelease), whose text says what the PoX answered; a read the
RPC does not answer is no answer, and propagates."""
from eth_abi.exceptions import DecodingError
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

ZERO_ADDRESS = '0x' + '00' * 20
# What a call raises when the contract has no such function: it reverts, or
# its answer does not decode.
FUNCTION_ABSENT = (ContractLogicError, BadFunctionCallOutput, DecodingError)
# The VERSION() of the PoX this agent serves (pox-smart-contract-litvm
# Ethernity20.sol VERSION).
RELEASE_VERSION = "2.0"
# The most characters of a PoX's VERSION() answer a log line quotes.
VERSION_QUOTED_MAX = 32
# matchingAddress() and approvalsAddress() of the PoX, as
# pox-smart-contract-litvm abi/EthernityImplementationV2_2_0.json declares
# them; the agent's docker/pox.abi carries the PoX's other reads.
NAMES_ABI = [{"type": "function", "name": name, "stateMutability": "view", "inputs": [],
              "outputs": [{"name": "", "type": "address"}]} for name in ("matchingAddress", "approvalsAddress")]
# The contracts a PoX of the release names, each with the function that
# names it and whether the zero address is admitted there.
NAMED = (('matching', 'matchingAddress', False), ('pricing', 'pricingAddress', False),
         ('reader', 'readerAddress', False), ('broker', 'reservationBrokerAddress', True),
         ('token', 'erc20Address', False), ('approvals', 'approvalsAddress', False))


class NotRelease(Exception):
    """The PoX a network's table names is not the release's PoX; str() is
    what it answered, a text that completes "The PoX at <address> ..."."""


def _named(pox, names, function):
    """The address the PoX's `function` answers: read through `names` (under
    NAMES_ABI) for the two functions it holds, through `pox` for the
    others. NotRelease where the call reverts or its answer does not
    decode."""
    contract = names if function in ('matchingAddress', 'approvalsAddress') else pox
    try:
        return str(getattr(contract.functions, function)().call())
    except FUNCTION_ABSENT:
        raise NotRelease(f"answers VERSION() \"{RELEASE_VERSION}\" but its {function}() reverts or its answer does "
                         f"not decode") from None


def release_addresses(w3, pox):
    """{what: address} of the contracts NAMED, as the PoX `pox` (a web3
    contract under the agent's PoX ABI) names them, each in the text the
    call answers. NotRelease where the PoX's address holds no code, where
    VERSION() reverts or does not decode or answers another word than
    RELEASE_VERSION, where a function of NAMED reverts or does not decode,
    and where it names the zero address for a contract that is not
    admitted without one."""
    if not bytes(w3.eth.get_code(pox.address)):
        raise NotRelease("holds no code")
    try:
        version = str(pox.functions.VERSION().call())
    except FUNCTION_ABSENT:
        raise NotRelease("has no VERSION(): the call reverts or its answer does not decode") from None
    if version != RELEASE_VERSION:
        raise NotRelease(f"answers VERSION() {version[:VERSION_QUOTED_MAX]!r}, not \"{RELEASE_VERSION}\"")
    names = w3.eth.contract(address=pox.address, abi=NAMES_ABI)
    addresses = {}
    for what, function, zero_admitted in NAMED:
        address = _named(pox, names, function)
        if address.lower() == ZERO_ADDRESS and not zero_admitted:
            raise NotRelease(f"answers VERSION() \"{RELEASE_VERSION}\" but names no {what} contract ({function}() "
                             f"answers the zero address)")
        addresses[what] = address
    return addresses


def bind(w3, address, abi, decode_tuples=False):
    """The contract at `address` under `abi`, or None at the zero address.
    With `decode_tuples` a struct a call answers is a named tuple whose
    fields carry the names `abi` gives them."""
    if address.lower() == ZERO_ADDRESS:
        return None
    return w3.eth.contract(address=w3.to_checksum_address(address), abi=abi, decode_tuples=decode_tuples)
