"""The reads of the release's PoX and of the contracts it names
(pox20.release_addresses): PoxClient.

Every read takes the block it is answered at, so that several are read at
one block; a caller reads at or past a block it names with at_or_past. An
answer of several values is a named tuple of the ABI's own output names,
never read by position; an answer of one value is that value (a struct a
named tuple of its fields' names). A read that gives no value ends in one of
four typed ends: Refused, the contract's refusal with its reason; NotYet,
the RPC's head behind the block asked for, or a state the chain has not
shown yet; NoAnswer, no answer of the RPC; NotText, a log one of whose texts
is no UTF-8, the same at every read. A view is read of the contract
its VIEWS entry names, or under that contract's ABI at an address its caller
names (`at`: the broker's views of an order's data owner). A placement is
read as the PoX answers it by eth_call from the node at a block (simulate),
the PoX's OrderRejected logs over a range of blocks (rejections), the
InputRow and OutputRow logs of any order in one block (input_rows,
output_rows), and a broker's HandoverRequested, TemplateSet,
HandoverAcceptanceVoided and NodeSwapped logs over a range of blocks
(handovers_requested, templates_set, acceptances_voided, nodes_swapped).

The strings of a DO request stand in one event of one block alone:
DORequestData, in the block getDORequestStamp's createdBlock names; a
reservation template's in TemplateLogged, in its version's loggedBlock, of
several the one whose strings hash to the digest the version holds
(pox-smart-contract-litvm spec/contract-blocks.json `logs`). Each is read
with one eth_getLogs over that one block with the contract, the event's
topic and the ids; no log, a second DORequestData and "block cannot be
found" are NotYet, read again. A DO request's strings never change and are
kept in memory once read. A block number the state names is a number of the
contract's chain; the client reads a network whose BLOCK_NUMBERS is own,
where it is the chain's own number (own_range), and
block_numbers_refusal tests a network's chain against its BLOCK_NUMBERS
once, at its first header."""
import time
from collections import OrderedDict, namedtuple

from eth_abi import decode, encode
from eth_abi.exceptions import DecodingError
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple
from web3.exceptions import BadFunctionCallOutput, BlockNotFound, ContractLogicError, ContractPanicError

import matching
import pox20

# What networks.ini's BLOCK_NUMBERS names (contract-blocks.json `networks`;
# config.BLOCK_NUMBERS_KINDS): own, the contracts count the chain's own
# blocks; parent, its parent chain's.
OWN = 'own'
PARENT = 'parent'
# The contract of a chain that counts its parent's blocks that answers the
# parent's number of an own block (contract-blocks.json `calls`), and
# blockL1Num(uint64)'s selector.
BLOCK_NUMBERS_ADDRESS = '0x00000000000000000000000000000000000000C8'
BLOCK_L1_NUM_SELECTOR = bytes.fromhex('6f275ef2')
# The texts of an RPC's answer that the block asked for is above its head:
# geth's and Bor's "header not found", OpenEthereum's "unknown block", and
# "block cannot be found" and "block not found" of eth_getLogs.
NOT_YET_TEXTS = ('header not found', 'unknown block', 'block cannot be found', 'block not found')
# Error(string)'s selector: a refusal's reason string.
REASON_SELECTOR = bytes.fromhex('08c379a0')
# The DO requests whose strings are kept, the oldest read dropped first (and
# read again when it is asked for).
STRINGS_KEPT = 4096
# The topic of the enclave state registry's StateCommitted log (esr.abi),
# whose data begins with the pointer's kind and digest.
STATE_COMMITTED = keccak(text='StateCommitted(address,bytes32,uint8,bytes32,uint64,uint256,uint64,uint64)')

# The views of the client, each with the contract it is read of: the PoX's
# of a node, of a request, of an order, of its verdict, of the gas table, an
# order's result gas constant and a keeper's credit on it; the reader's
# settlement of an order, its test of an offer for a reserved order, the
# keys of a template's metadata1 and its quote; PoxMatching's parameter sets
# and a node's standing; the reservation broker's template versions, the
# windows of an order, its parameters, a node's commitment, the reservation
# of an order and its state, its current template, an order's end slot, a
# node's farm and a farm's reward address, the broker's pricing, the offers
# it ranks for a reservation's placement, a node's exclusion from a
# reservation, a reservation's hours left, its orders not booked and the
# count of reservations; the pricing's flag of a chain with a base fee; the
# token's allowance and balance.
VIEWS = {
    'recordOf': 'pox', 'offerOf': 'pox', 'orderOfDPRequest': 'pox', 'ordersOfNode': 'pox', 'orderLinkOf': 'pox',
    'bondOf': 'pox', 'endTerms': 'pox', 'balanceOfLedger': 'pox', 'payoutAddressOf': 'pox', 'farmJoinOf': 'pox',
    'nodeTermsOf': 'pox',
    '_getDORequestsCount': 'pox', '_getDORequest': 'pox', 'getDORequestStamp': 'pox', 'getDORequestBid': 'pox',
    'doStamp': 'pox', 'doTerms': 'pox', 'doFees': 'pox', 'getDORequestImages': 'pox', 'imageOf': 'pox',
    '_getOrder': 'pox', 'getOrderStatus': 'pox', 'sessionOf': 'pox', 'orderTerms': 'pox', 'orderDeclared': 'pox',
    'orderReport': 'pox', 'orderPlacedAt': 'pox', 'orderApprovedAt': 'pox', 'orderTerminatedAt': 'pox',
    'orderResultAt': 'pox', 'orderResultDigest': 'pox', 'settlementOutcome': 'pox', 'verdictOf': 'pox',
    'orderPaidUntil': 'pox',
    'gasTableCount': 'pox', 'gasTableOf': 'pox', 'resultGasOf': 'pox', 'keeperCreditOf': 'pox',
    'settlementOf': 'reader', 'quote': 'reader',
    'parameterSetCount': 'matching', 'parameterSet': 'matching', 'nodeStanding': 'matching',
    'templateVersionOf': 'broker', 'handoverOf': 'broker', 'succeededHandoverOf': 'broker', 'params': 'broker',
    'commitmentOf': 'broker', 'orderReservation': 'broker', 'reservationOf': 'broker', 'pricing': 'broker',
    'templateOf': 'broker', 'orderEndSlot': 'broker', 'farmOf': 'broker', 'farmRewardOf': 'broker',
    'rankedOffers': 'broker', 'excludedUntil': 'broker', 'remainingHours': 'broker', 'pendingOrdersOf': 'broker',
    'reservationCount': 'broker',
    'reservedOffer': 'reader', 'keysOf': 'reader',
    'hasBaseFee': 'pricing',
    'allowance': 'token', 'balanceOf': 'token',
}
# The sends the client reads by eth_call from a sender (PoxClient.simulate)
# and estimates (PoxClient.estimate): what the PoX answers a placement of
# that sender at a block, and what the reservation broker answers a keeper's
# notice, a node's announcement of a hand-over, a keeper's place and a fail
# (the void of the acceptance of the node's own hand-over).
SIMULATED = {'_placeOrder': 'pox', 'notice': 'broker', 'requestHandover': 'broker', 'place': 'broker',
             'fail': 'broker'}

# The constants of a gas table: the three words addGasTable writes, each
# constant its bits at its place (spec/gas-table.json `layout`).
GAS_TABLE_LAYOUT = (
    ('first', (('gStart', 0, 24), ('gStartSession', 24, 24), ('gResult', 48, 24), ('gResultSession', 72, 24),
               ('gRow', 96, 24), ('gRowFirst', 120, 24), ('gCommitInRow', 144, 24), ('gKeyFirst', 168, 24),
               ('gVerdict', 192, 24), ('gNoticeSpot', 216, 24), ('threshold', 240, 8), ('road', 248, 8))),
    ('second', (('gVote', 0, 24), ('gNotice', 24, 24), ('gExpire', 48, 24), ('gBuy', 72, 24), ('gDrop', 96, 24),
                ('gEpoch', 120, 24), ('gStep', 144, 24), ('gPlace', 168, 24), ('gFail', 192, 24),
                ('gContest', 216, 24))),
    ('third', (('gBack', 0, 24), ('gEnd', 24, 24), ('gPlaceSpot', 48, 24), ('gReject', 72, 24))),
)
# The newest gas table: its version (0: none added, every constant 0) and
# its constants by name.
GasTable = namedtuple('GasTable', ('version',) + tuple(name for _, constants in GAS_TABLE_LAYOUT
                                                       for name, _, _ in constants))
# A block's header as the client reads it: its number and its time.
Header = namedtuple('Header', 'number timestamp')
# The strings of a DO request (DORequestData) and of a template version
# (TemplateLogged), with the ids the event names, by the event's names.
RequestStrings = namedtuple('RequestStrings', 'doRequestId metadata1 metadata2 metadata3 metadata4')
TemplateStrings = namedtuple('TemplateStrings', 'id version digest metadata1 metadata2 metadata3')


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
    behind the block asked for, or a state or a log it does not hold yet.
    Read again."""


class NoAnswer(ReadEnd):
    """The RPC gave no answer: it was not reached, it did not answer in
    time, or its answer is no answer of the read."""


class NotText(ReadEnd):
    """A text of a log read, of a request's strings, a template's or a
    result, is no UTF-8. The log is the chain's: each read of it ends so,
    nothing of it is taken, and no byte of it is replaced. `refusal` names
    the text."""

    def __init__(self, event, block, name):
        self.refusal = f"its {name} is no UTF-8 text"
        super().__init__(f"{event} of block {block}: {self.refusal}")


class BlockNumbersRefused(pox20.NotRelease):
    """The chain of a network does not count its blocks as its BLOCK_NUMBERS
    names, or counts its parent chain's, which the agent does not read:
    nothing is sent on the network. str() completes "The PoX at <address>
    ..."."""


def own_range(number, at):
    """The own blocks (first, last) of contract number `number` as far as own
    block `at`, on a network whose BLOCK_NUMBERS is own
    (contract-blocks.json `ownRange`): None for 0, which no own block holds;
    NotYet where `number` is above `at`; else the block itself."""
    number, at = int(number), int(at)
    if number == 0:
        return None
    if number > at:
        raise NotYet(f"block {number} is above block {at}")
    return number, number


def gas_table_of(version, first, second, third):
    """The GasTable of `version` from its three words."""
    words = {'first': int(first), 'second': int(second), 'third': int(third)}
    values = [int(version)]
    for word, constants in GAS_TABLE_LAYOUT:
        values += [(words[word] >> at) & ((1 << bits) - 1) for _, at, bits in constants]
    return GasTable(*values)


def block_numbers_refusal(w3, kind):
    """The text of BlockNumbersRefused where the newest header of `w3`'s
    chain does not show its block numbers as `kind` names them
    (contract-blocks.json `check`), None where it does: on own the header
    carries no l1BlockNumber; on parent numberOf(the newest block), the
    header's l1BlockNumber or blockL1Num of BLOCK_NUMBERS_ADDRESS, is
    answered and is not the block's own number. NoAnswer or NotYet where a
    read gives no answer."""
    header = _asked(lambda: w3.eth.get_block('latest'), "the newest header")
    number = int(header['number'])
    l1 = header.get('l1BlockNumber')
    if kind == OWN:
        if l1 is None:
            return None
        return (f"stands on a chain whose newest header carries l1BlockNumber, a chain that counts its parent's "
                f"blocks, while networks.ini names its block numbers {OWN}")
    if l1 is None:
        call = {'to': w3.to_checksum_address(BLOCK_NUMBERS_ADDRESS),
                'data': '0x' + (BLOCK_L1_NUM_SELECTOR + encode(['uint64'], [number])).hex()}
        try:
            answer = bytes(_asked(lambda: w3.eth.call(call, 'latest'), "blockL1Num of the newest block"))
        except ContractLogicError:
            answer = b''
        l1 = decode(['uint64'], answer)[0] if len(answer) == 32 else None
    l1 = None if l1 is None else int(l1, 16) if isinstance(l1, str) else int(l1)
    if l1 is None or l1 == number:
        return (f"stands on a chain that counts its own blocks (numberOf of block {number} is "
                f"{'not answered' if l1 is None else 'the block itself'}), while networks.ini names its block "
                f"numbers {PARENT}")
    return None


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


def _texts(entry, log):
    """{name: bytes} of the texts of `log`, a log of the event `entry`, as
    the chain holds them: a string's encoding is that of its bytes."""
    data = [i for i in entry['inputs'] if not i.get('indexed')]
    values = decode(['bytes' if i['type'] == 'string' else collapse_if_tuple(i) for i in data], bytes(log['data']))
    return {i['name']: value for i, value in zip(data, values) if i['type'] == 'string'}


def _is_text(value):
    try:
        value.decode('utf-8')
    except UnicodeDecodeError:
        return False
    return True


class PoxClient:
    """The reads of one network's PoX at `pox_address` and of the contracts
    it names (`named`, pox20.release_addresses' answer), under `abis`
    ({'pox', 'matching', 'broker'}, 'reader' where the reader is read,
    'pricing' where the pricing is and 'token' where the token is: each a
    parsed ABI, the files of config.abi_filepath, matching_abi_filepath,
    broker_abi_filepath, reader_abi_filepath, pricing_abi_filepath and
    erc20_abi_filepath). `delay_seconds`, the network's rpc_delay, is slept
    before each request. The broker's reads raise NoAnswer where the PoX
    names none and no other address is named (view's `at`), the reader's
    where `abis` holds no 'reader', the pricing's where it holds no
    'pricing', the token's where it holds no 'token'."""

    def __init__(self, w3, pox_address, named, abis, delay_seconds=0.0):
        self.w3 = w3
        self.delay_seconds = float(delay_seconds)
        self.abis = abis
        self.contracts = {'pox': pox20.bind(w3, pox_address, abis['pox'], decode_tuples=True),
                          'matching': pox20.bind(w3, named['matching'], abis['matching'], decode_tuples=True),
                          'broker': pox20.bind(w3, named['broker'], abis['broker'], decode_tuples=True),
                          'reader': (pox20.bind(w3, named['reader'], abis['reader'], decode_tuples=True)
                                     if 'reader' in abis else None),
                          'pricing': (pox20.bind(w3, named['pricing'], abis['pricing'], decode_tuples=True)
                                      if 'pricing' in abis else None),
                          'token': (pox20.bind(w3, named['token'], abis['token']) if 'token' in abis
                                    else None)}
        self.answers = {}
        self.strings = OrderedDict()
        # The contracts bound at an address a caller names, by (what, address
        # in lower case).
        self.named = {}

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

    def view(self, name, *args, block, at=None):
        """The answer of view `name` (VIEWS) with `args` at `block`, by the
        ABI's own names, of the contract VIEWS names or, where `at` is
        given, of the contract at that address under the same ABI; Refused,
        NotYet or NoAnswer where there is none."""
        what = f"{name} at block {block}" + (f" of {at}" if at is not None else "")
        contract = self.contracts[VIEWS[name]] if at is None else self.contract_at(VIEWS[name], at)
        if contract is None:
            raise NoAnswer(f"{what}: the PoX names no {VIEWS[name]} contract" if at is None
                           else f"{what}: the zero address holds no contract")
        inputs = self._entry(VIEWS[name], name)['inputs']
        args = [self.w3.to_checksum_address(a) if i['type'] == 'address' else a for i, a in zip(inputs, args)]
        fn = getattr(contract.functions, name)(*args)
        self._wait()
        try:
            answer = _asked(lambda: fn.call(block_identifier=int(block)), what)
        except ContractLogicError as error:
            raise Refused(what, self._reason(error)) from None
        return self._named(VIEWS[name], name, answer)

    def simulate(self, name, *args, sender, block, at=None):
        """What the send `name` (SIMULATED) with `args` from `sender` answers
        by eth_call at `block`, by the ABI's own names (None for a send that
        answers nothing), of the contract SIMULATED names or, where `at` is
        given, of the contract at that address under the same ABI; Refused
        with the contract's reason where it refuses, NotYet or NoAnswer where
        there is no answer."""
        what = f"{name} from {sender} at block {block}" + (f" of {at}" if at is not None else "")
        contract = self.contracts[SIMULATED[name]] if at is None else self.contract_at(SIMULATED[name], at)
        if contract is None:
            raise NoAnswer(f"{what}: the zero address holds no contract")
        fn = getattr(contract.functions, name)(*args)
        self._wait()
        try:
            answer = _asked(lambda: fn.call({'from': self.w3.to_checksum_address(sender)},
                                            block_identifier=int(block)), what)
        except ContractLogicError as error:
            raise Refused(what, self._reason(error)) from None
        return self._named(SIMULATED[name], name, answer)

    def estimate(self, name, *args, sender, at=None):
        """The gas eth_estimateGas answers for the send `name` (SIMULATED)
        with `args` from `sender` at the RPC's newest block, as the queue of
        sends reads it, of the contract SIMULATED names or, where `at` is
        given, of the contract at that address under the same ABI; Refused
        with the contract's reason where it refuses, NotYet or NoAnswer where
        there is no answer."""
        what = f"the estimate of {name} from {sender}" + (f" of {at}" if at is not None else "")
        contract = self.contracts[SIMULATED[name]] if at is None else self.contract_at(SIMULATED[name], at)
        if contract is None:
            raise NoAnswer(f"{what}: the zero address holds no contract")
        fn = getattr(contract.functions, name)(*args)
        self._wait()
        try:
            return int(_asked(lambda: fn.estimate_gas({'from': self.w3.to_checksum_address(sender)}), what))
        except ContractLogicError as error:
            raise Refused(what, self._reason(error)) from None

    def base_fee(self, block):
        """The baseFeePerGas of block `block`'s header, None for a header
        that carries none."""
        self._wait()
        found = _asked(lambda: self.w3.eth.get_block(int(block)), f"the header of block {block}")
        fee = found.get('baseFeePerGas')
        return None if fee is None else int(fee)

    def rejections(self, first, last):
        """The args (orderId, doRequestId) of the PoX's OrderRejected logs over
        the own blocks `first` to `last`, in one eth_getLogs."""
        return self._logs('pox', 'OrderRejected', (), (int(first), int(last)))

    def money_moved(self, event, account, first, last):
        """(args, block, log index) of the PoX's logs of `event`
        (BondUnbonding or BondWithdrawn of a node, Withdrawn of an account:
        args amount among others) whose indexed address is `account`, over
        the own blocks `first` to `last`, in one eth_getLogs."""
        return self._logs('pox', event, (int(account, 16),), (int(first), int(last)), placed=True)

    def money_moved_by(self, event, account, receipt):
        """The args of the PoX's logs of `event` whose indexed address is
        `account` (money_moved) that `receipt`, a transaction's with its
        logs, holds."""
        bound, topic = self.contracts['pox'], _topic(self._entry('pox', event, 'event'))
        return [dict(getattr(bound.events, event)().process_log(log)['args']) for log in receipt['logs']
                if str(log['address']).lower() == str(bound.address).lower() and len(log['topics']) > 1
                and bytes(log['topics'][0]) == topic and int(bytes(log['topics'][1]).hex(), 16) == int(account, 16)]

    def input_rows(self, order_id, block, at):
        """The args (orderId, position, previousBlock, previousHead, row) of
        the PoX's InputRow logs of order `order_id` in own block `block`,
        read with own block `at` as the newest, in one eth_getLogs of that
        block alone (contract-blocks.json `logs`): none for block 0; NotYet
        where `block` is above `at`."""
        blocks = own_range(block, at)
        if blocks is None:
            return []
        return self._logs('pox', 'InputRow', (int(order_id),), blocks)

    def output_rows(self, order_id, block, at):
        """The args (orderId, position, previousBlock, previousHead, row,
        signature) of the PoX's OutputRow logs of order `order_id` in own
        block `block`, read with own block `at` as the newest, in one
        eth_getLogs of that block alone: none for block 0; NotYet where
        `block` is above `at`."""
        blocks = own_range(block, at)
        if blocks is None:
            return []
        return self._logs('pox', 'OutputRow', (int(order_id),), blocks)

    def row_states(self, order_id, position, block, at):
        """[(kind, digest)] of the state objects of the output row at
        `position` of order `order_id`, which landed in own block `block`,
        read with own block `at` as the newest: the pointers the
        StateCommitted logs of the row's transaction name, in the logs'
        order (verdict-word.json memberRecords.servedFiles.rule), from the
        transaction's receipt. NoAnswer where the block's logs hold no such
        row or the RPC no such receipt."""
        what = f"the state objects of output row {position} of order {order_id} in block {block}"
        bound, blocks = self.contracts['pox'], own_range(block, at)
        for log in self._logs_of(bound, 'pox', 'OutputRow', (int(order_id),), blocks) if blocks is not None else []:
            if int(bound.events.OutputRow().process_log(log)['args']['position']) != int(position):
                continue
            self._wait()
            receipt = _asked(lambda: self.w3.eth.get_transaction_receipt(log['transactionHash']), what)
            named = [bytes(entry['data']) for entry in receipt['logs']
                     if entry['topics'] and bytes(entry['topics'][0]) == STATE_COMMITTED]
            return [(int.from_bytes(data[:32], 'big'), data[32:64]) for data in named]
        raise NoAnswer(f"{what}: no log of the row is read")

    def acceptances_voided(self, reservation_id, order_id, node, first, last, at):
        """The args (id, orderId, successorNode) of the HandoverAcceptanceVoided
        logs of the broker at `at` of the hand-over of order `order_id` of
        reservation `reservation_id` to `node`, over the own blocks `first` to
        `last`, in one eth_getLogs."""
        return self._logs('broker', 'HandoverAcceptanceVoided', (int(reservation_id), int(order_id), int(node, 16)),
                          (int(first), int(last)), at=at)

    def orders_noticed(self, reservation_id, order_id, first, last, at):
        """(args, block, log index) of the OrderNoticed logs (args id,
        orderId, reason, keeper) of the broker at `at` of order `order_id` of
        reservation `reservation_id`, over the own blocks `first` to `last`,
        in one eth_getLogs."""
        return self._logs('broker', 'OrderNoticed', (int(reservation_id), int(order_id)), (int(first), int(last)),
                          at=at, placed=True)

    def handovers_requested(self, first, last):
        """(args, block, log index) of the HandoverRequested logs of the
        broker the PoX names (args id, orderId, dproc, fromBlock, toBlock,
        farm, appointed) over the own blocks `first` to `last`, in one
        eth_getLogs."""
        return self._logs('broker', 'HandoverRequested', (), (int(first), int(last)), placed=True)

    def templates_set(self, reservation_id, first, last, at):
        """(args, block, log index) of the TemplateSet logs (args id,
        version, label, feePercent, hourCostWei) of reservation
        `reservation_id` of the broker at `at` over the own blocks `first`
        to `last`, in one eth_getLogs."""
        return self._logs('broker', 'TemplateSet', (int(reservation_id),), (int(first), int(last)), at=at,
                          placed=True)

    def nodes_swapped(self, reservation_id, order_id, node, first, last, at):
        """The args (id, orderId, dproc, reason, excludedUntil) of the
        NodeSwapped logs of the broker at `at` of `node` on order `order_id`
        of reservation `reservation_id`, over the own blocks `first` to
        `last`, in one eth_getLogs."""
        return self._logs('broker', 'NodeSwapped', (int(reservation_id), int(order_id), int(node, 16)),
                          (int(first), int(last)), at=at)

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

    # ----------------------------------------------------------- the strings

    def request_strings(self, request_id, at):
        """The RequestStrings of DO request `request_id`: getDORequestStamp
        read at own block `at`, then its DORequestData in the block its
        createdBlock names, the one log of that block; kept once read. NotYet
        where the block is above `at`, where the stamp names block 0, and
        where the block holds no such log or more than one; NotText where one
        of the four is no UTF-8. Several threads may ask at once (the payload
        intake's)."""
        request_id = int(request_id)
        kept = self.strings.get(request_id)
        if kept is not None:
            return kept
        stamp = self.view('getDORequestStamp', request_id, block=at)
        blocks = own_range(stamp.createdBlock, at)
        if blocks is None:
            raise NotYet(f"DO request {request_id}: its stamp names block 0")
        logs = self._logs('pox', 'DORequestData', (request_id,), blocks)
        if len(logs) != 1:
            raise NotYet(f"DO request {request_id}: block {blocks[0]} holds {len(logs)} DORequestData logs of it")
        strings = RequestStrings(**logs[0])
        self.strings[request_id] = strings
        while len(self.strings) > STRINGS_KEPT:
            self.strings.popitem(last=False)
        return strings

    def order_result(self, order_id, at):
        """The text of the result the PoX holds of order `order_id`, read
        at own block `at`: its OrderResult log in the block orderResultAt
        names, the one log of that block; None where orderResultAt answers
        the time 0 (no result of it posted). NotYet where the block is above
        `at` and where the block holds no such log or more than one; NotText
        where the result is no UTF-8."""
        found = self.view('orderResultAt', order_id, block=at)
        if not int(found.at):
            return None
        blocks = own_range(found.blockNumber, at)
        logs = self._logs('pox', 'OrderResult', (int(order_id),), blocks) if blocks is not None else []
        if len(logs) != 1:
            raise NotYet(f"order {order_id}: block {found.blockNumber} holds {len(logs)} OrderResult logs of it")
        return logs[0]['result']

    def template_strings(self, reservation_id, version, at, broker=None):
        """The TemplateStrings of `version` of reservation `reservation_id`:
        the broker's templateVersionOf read at own block `at`, then of the
        TemplateLogged logs of that version in its loggedBlock the one whose
        strings hash to its stringsDigest (keccak256 of the ABI encoding of
        the three); of the broker the PoX names, or of the broker at the
        address `broker` where it is given. NotYet where the block is above
        `at`, where the version names block 0 and where no log of the block
        hashes to the digest; NotText where one of the three that hash to it
        is no UTF-8."""
        terms = self.view('templateVersionOf', int(reservation_id), int(version), block=at, at=broker)
        blocks = own_range(terms.loggedBlock, at)
        if blocks is None:
            raise NotYet(f"template {version} of reservation {reservation_id}: it names block 0")

        def named(texts):
            strings = [texts['metadata1'], texts['metadata2'], texts['metadata3']]
            return keccak(encode(['bytes', 'bytes', 'bytes'], strings)) == bytes(terms.stringsDigest)
        for log in self._logs('broker', 'TemplateLogged', (int(reservation_id), int(version)), blocks, at=broker,
                              named=named):
            return TemplateStrings(**log)
        raise NotYet(f"template {version} of reservation {reservation_id}: no TemplateLogged of block {blocks[0]} "
                     f"holds the strings of its digest")

    # ------------------------------------------------------------- inside

    def _wait(self):
        if self.delay_seconds > 0:
            time.sleep(self.delay_seconds)

    def contract_at(self, what, address):
        """The contract at `address` under the ABI of `what` (a key of the
        client's contracts), bound once, for its reads and its calls; None
        at the zero address."""
        key = (what, str(address).lower())
        if key not in self.named:
            self.named[key] = pox20.bind(self.w3, str(address), self.abis[what], decode_tuples=True)
        return self.named[key]

    def _entry(self, contract, name, kind='function'):
        return next(e for e in self.abis[contract] if e.get('type') == kind and e.get('name') == name)

    def _named(self, contract, name, answer):
        outputs = self._entry(contract, name)['outputs']
        if not outputs:
            return None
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

    def _logs(self, contract, event, ids, blocks, at=None, placed=False, named=None):
        """The args of the logs of `event` of `contract` (or of the contract
        at the address `at` under its ABI, where it is given) whose indexed
        ids are `ids`, over the own blocks `blocks` (first, last), in one
        eth_getLogs, each with its block and its index in the block as
        (args, block, index) where `placed`; a log another address emitted
        or marked removed is no log of it, nor, where `named` is given, one
        of whose texts (_texts) it answers False. NotText where a text of one
        of them is no UTF-8."""
        bound = self.contracts[contract] if at is None else self.contract_at(contract, at)
        if bound is None:
            raise NoAnswer(f"{event}: the PoX names no {contract} contract" if at is None
                           else f"{event}: the zero address holds no contract")
        entry, out = self._entry(contract, event, 'event'), []
        for log in self._logs_of(bound, contract, event, ids, blocks):
            if named is not None and not named(_texts(entry, log)):
                continue
            try:
                args = dict(getattr(bound.events, event)().process_log(log)['args'])
            except UnicodeDecodeError:
                raise NotText(event, int(log['blockNumber']), next(
                    name for name, text in _texts(entry, log).items() if not _is_text(text))) from None
            out.append((args, int(log['blockNumber']), int(log['logIndex'])) if placed else args)
        return out

    def _logs_of(self, bound, contract, event, ids, blocks):
        """The logs _logs reads, as the RPC answers them, of `event` of the
        bound contract `bound` under the ABI of `contract`."""
        entry = self._entry(contract, event, 'event')
        topics = ['0x' + _topic(entry).hex()] + ['0x' + int(i).to_bytes(32, 'big').hex() for i in ids]
        query = {'fromBlock': int(blocks[0]), 'toBlock': int(blocks[1]), 'address': bound.address, 'topics': topics}
        self._wait()
        found = _asked(lambda: self.w3.eth.get_logs(query), f"{event} of blocks {blocks[0]} to {blocks[1]}")
        return [log for log in found
                if not log.get('removed') and str(log['address']).lower() == str(bound.address).lower()]
