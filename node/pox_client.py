"""The reads of the release's PoX and of the contracts it names
(pox20.release_addresses): PoxClient.

Every read takes the block it is answered at, so that several are read at
one block; a caller reads at or past a block it names with at_or_past. An
answer of several values is a named tuple of the ABI's own output names,
never read by position; an answer of one value is that value (a struct a
named tuple of its fields' names). A read that gives no value ends in one of
three typed ends: Refused, the contract's refusal with its reason; NotYet,
the RPC's head behind the block asked for; NoAnswer, no answer of the
RPC."""
import time
from collections import namedtuple

from eth_abi import decode
from eth_abi.exceptions import DecodingError
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple
from web3.exceptions import BadFunctionCallOutput, BlockNotFound, ContractLogicError, ContractPanicError

import matching
import pox20

# The texts of an RPC's answer that the block asked for is above its head:
# geth's and Bor's "header not found", OpenEthereum's "unknown block", and
# "block cannot be found" and "block not found".
NOT_YET_TEXTS = ('header not found', 'unknown block', 'block cannot be found', 'block not found')
# Error(string)'s selector: a refusal's reason string.
REASON_SELECTOR = bytes.fromhex('08c379a0')

# The views of the client, each with the contract it is read of: the PoX's
# of a node, of a request, of an order and of the gas table; PoxMatching's
# parameter sets.
VIEWS = {
    'recordOf': 'pox', 'offerOf': 'pox', 'orderOfDPRequest': 'pox', 'ordersOfNode': 'pox', 'orderLinkOf': 'pox',
    'bondOf': 'pox', 'endTerms': 'pox', 'balanceOfLedger': 'pox',
    '_getDORequest': 'pox', 'getDORequestStamp': 'pox', 'getDORequestBid': 'pox', 'doStamp': 'pox',
    'doFees': 'pox', 'getDORequestImages': 'pox', 'imageOf': 'pox',
    '_getOrder': 'pox', 'getOrderStatus': 'pox', 'sessionOf': 'pox', 'orderTerms': 'pox', 'orderDeclared': 'pox',
    'orderReport': 'pox', 'orderPlacedAt': 'pox', 'orderApprovedAt': 'pox', 'orderTerminatedAt': 'pox',
    'orderResultAt': 'pox', 'settlementOutcome': 'pox',
    'gasTableCount': 'pox', 'gasTableOf': 'pox',
    'parameterSetCount': 'matching', 'parameterSet': 'matching',
}

# The constants of a gas table: the three words addGasTable writes, each
# constant its bits at its place (spec/gas-table.json `layout`).
GAS_TABLE_LAYOUT = (
    ('first', (('gStart', 0, 24), ('gStartSession', 24, 24), ('gResult', 48, 24), ('gResultSession', 72, 24),
               ('gRow', 96, 24), ('gRowFirst', 120, 24), ('gCommitInRow', 144, 24), ('gKeyFirst', 168, 24),
               ('gVerdict', 192, 24), ('threshold', 240, 8), ('road', 248, 8))),
    ('second', (('gVote', 0, 24), ('gNotice', 24, 24), ('gExpire', 48, 24), ('gBuy', 72, 24), ('gDrop', 96, 24),
                ('gEpoch', 120, 24), ('gStep', 144, 24), ('gPlace', 168, 24), ('gFail', 192, 24),
                ('gContest', 216, 20), ('gEnd', 236, 20))),
    ('third', (('gBack', 0, 24),)),
)
# The newest gas table: its version (0: none added, every constant 0) and
# its constants by name.
GasTable = namedtuple('GasTable', ('version',) + tuple(name for _, constants in GAS_TABLE_LAYOUT
                                                       for name, _, _ in constants))
# A block's header as the client reads it: its number and its time.
Header = namedtuple('Header', 'number timestamp')


class ReadEnd(Exception):
    """A read that gives no value; str() says what was read and why."""


class Refused(ReadEnd):
    """The contract refused the read: `reason` is its reason string, its
    custom error as Name(arguments), or None for a refusal without one."""

    def __init__(self, what, reason):
        super().__init__(f"{what}: refused ({reason if reason is not None else 'no reason'})")
        self.reason = reason


class NotYet(ReadEnd):
    """The RPC has not shown the chain as far as the read needs it: its head
    is behind the block asked for. Read again."""


class NoAnswer(ReadEnd):
    """The RPC gave no answer: it was not reached, it did not answer in
    time, or its answer is no answer of the read."""


def gas_table_of(version, first, second, third):
    """The GasTable of `version` from its three words."""
    words = {'first': int(first), 'second': int(second), 'third': int(third)}
    values = [int(version)]
    for word, constants in GAS_TABLE_LAYOUT:
        values += [(words[word] >> at) & ((1 << bits) - 1) for _, at, bits in constants]
    return GasTable(*values)


def _not_yet(error):
    text = str(error).lower()
    return isinstance(error, BlockNotFound) or any(t in text for t in NOT_YET_TEXTS)


def _asked(read, what):
    """What `read()` answers; NotYet where the RPC answers that the block is
    above its head, NoAnswer where it gives no answer."""
    try:
        return read()
    except ContractLogicError as error:
        if _not_yet(error):
            raise NotYet(f"{what}: {error}") from None
        raise
    except (BadFunctionCallOutput, DecodingError) as error:
        raise NoAnswer(f"{what}: the answer does not decode ({type(error).__name__})") from None
    except Exception as error:
        if _not_yet(error):
            raise NotYet(f"{what}: {error}") from None
        raise NoAnswer(f"{what}: {type(error).__name__}: {error}") from None


def _topic(entry):
    return keccak(text=f"{entry['name']}({','.join(collapse_if_tuple(i) for i in entry['inputs'])})")


class PoxClient:
    """The reads of one network's PoX at `pox_address` and of the contracts
    it names (`named`, pox20.release_addresses' answer), under `abis`
    ({'pox', 'matching'}: each a parsed ABI, the files of
    config.abi_filepath and matching_abi_filepath). `delay_seconds`, the
    network's rpc_delay, is slept before each request."""

    def __init__(self, w3, pox_address, named, abis, delay_seconds=0.0):
        self.w3 = w3
        self.delay_seconds = float(delay_seconds)
        self.abis = abis
        self.contracts = {'pox': pox20.bind(w3, pox_address, abis['pox'], decode_tuples=True),
                          'matching': pox20.bind(w3, named['matching'], abis['matching'], decode_tuples=True)}
        self.answers = {}

    # ------------------------------------------------------------ the blocks

    def header(self, block='latest'):
        """The Header of `block` ('latest' for the newest)."""
        self._wait()
        found = _asked(lambda: self.w3.eth.get_block(block), f"the header of block {block}")
        return Header(int(found['number']), int(found['timestamp']))

    def at_or_past(self, number):
        """The newest Header, where its number is at or above `number`;
        NotYet where the head is below it."""
        head = self.header()
        if head.number < int(number):
            raise NotYet(f"the head {head.number} is below block {number}")
        return head

    # ------------------------------------------------------------- the views

    def view(self, name, *args, block):
        """The answer of view `name` (VIEWS) with `args` at `block`, by the
        ABI's own names; Refused, NotYet or NoAnswer where there is none."""
        what = f"{name} at block {block}"
        inputs = self._entry(VIEWS[name], name)['inputs']
        args = [self.w3.to_checksum_address(a) if i['type'] == 'address' else a for i, a in zip(inputs, args)]
        fn = getattr(self.contracts[VIEWS[name]].functions, name)(*args)
        self._wait()
        try:
            answer = _asked(lambda: fn.call(block_identifier=int(block)), what)
        except ContractLogicError as error:
            raise Refused(what, self._reason(error)) from None
        return self._named(VIEWS[name], name, answer)

    def gas_table(self, block):
        """The newest gas table at `block` (gasTableCount, gasTableOf) as its
        named constants."""
        version = self.view('gasTableCount', block=block)
        words = self.view('gasTableOf', version, block=block)
        return gas_table_of(version, words.first, words.second, words.third)

    def parameters_in_force(self, t, block):
        """The parameter set PoxMatching holds in force at time `t`, read at
        `block` (parameterSetCount, then parameterSet from the newest down to
        the last whose effectAt is at or before `t`), its fields by name
        (matching.parameters_of, which refuses a set of other fields); None
        where no set is in force at `t`."""
        for index in range(self.view('parameterSetCount', block=block) - 1, -1, -1):
            params = matching.parameters_of(self.view('parameterSet', index, block=block))
            if int(params.effectAt) <= int(t):
                return params
        return None

    # ------------------------------------------------------------- inside

    def _wait(self):
        if self.delay_seconds > 0:
            time.sleep(self.delay_seconds)

    def _entry(self, contract, name, kind='function'):
        return next(e for e in self.abis[contract] if e.get('type') == kind and e.get('name') == name)

    def _named(self, contract, name, answer):
        outputs = self._entry(contract, name)['outputs']
        if len(outputs) == 1:
            return answer
        key = (contract, name)
        if key not in self.answers:
            self.answers[key] = namedtuple(name.lstrip('_'), [o['name'] for o in outputs])
        return self.answers[key](*answer)

    def _reason(self, error):
        """The reason of a refusal: the text after "execution reverted: ",
        else its data's Error(string) or a custom error of the client's ABIs
        as Name(arguments), else None."""
        message = str(error.args[0]) if error.args else ''
        if isinstance(error, ContractPanicError):
            return message
        if message.startswith('execution reverted:'):
            return message[len('execution reverted:'):].strip() or None
        data = getattr(error, 'data', None)
        if not isinstance(data, str) or not data.startswith('0x') or len(data) < 10:
            return None
        raw = bytes.fromhex(data[2:])
        if raw[:4] == REASON_SELECTOR:
            try:
                return decode(['string'], raw[4:])[0]
            except Exception:
                return data
        for abi in self.abis.values():
            for entry in abi:
                if entry.get('type') == 'error' and _topic(entry)[:4] == raw[:4]:
                    types = [collapse_if_tuple(i) for i in entry['inputs']]
                    try:
                        values = decode(types, raw[4:])
                    except Exception:
                        return data
                    return f"{entry['name']}({', '.join(str(v) for v in values)})"
        return data
