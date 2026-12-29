"""The node's own announced hand-overs past their windows: their records,
HandoverFile, node/<network>/own_handover.json, a file of the PoX, and the
void of a window's acceptance, OwnHandover (pox-smart-contract-litvm
ReservationKeepers.sol fail, _notServed, _settleLate; ReservationSteps.sol
_settleDeposit).

The standing writes a record at the look that counts the node's
requestHandover mined (standing.Standing._count_out), before the command's
answer, of the window it announced (standing.handover_step): the data owner
the announcement was sent to, the reservation, the order, the window's
blocks (fromBlock, toBlock), the deposit, the result's share the broker
reserves from it, the address the rest of the deposit returns to (the
reward address of the node's farm where it has one, else the node), the
block of the announcement, the key of the void once it is asked (None
before) and the count of its sends that reverted. A process started again
reads the records and takes the rest from the chain.

Where the node's result lands inside its window with an acceptor standing
and no successor placed, the broker's switch leaves the window with that
acceptance: the booking of the node's order pays the result's share alone,
and the rest of the deposit waits for the send that ends the acceptance,
the placement on the acceptor or fail(id, order, HANDOVER_NOT_SERVED). Past
toBlock that fail voids the acceptance, records nothing on its node, is
admitted from any wallet, is credited nothing, and settles the deposit in
the same send where the order is booked, by an earlier send or by the
fail's own bookings of the orders whose settlement outcome the PoX holds.

The void each record names is looked at in the queue at each pass of the
idle loop and at each tick of an order's run (tick, its status alone): one
mined is said once, with the settlement its receipt's HandoverGasSettled of
the order names (the amount into the reservation's allocation and the
amount returned to the address the record holds), or that its receipt names
none, or that its receipt is not read, and the record is taken out; one
that reverted is counted in the record. The look is made at most once in
LOOK_SECONDS, at the same passes, at one head, for each record from the
first head above its toBlock (a send asked there is mined in a later block,
so no fail of the node is mined at or before toBlock, where it would be the
failure of the node that accepted; at or below it nothing of the data owner
is read for it): of the data owner reservationOf(id) and
pendingOrdersOf(id), the order booked where it is neither the reservation's
current order nor one of its pending orders, where it is not booked the
PoX's settlementOutcome(order); then fail(id, order, HANDOVER_NOT_SERVED)
read by eth_call from the node. Refused "not failable", "unknown order",
"not the reservation's order" or "unknown reservation": no acceptance of
the window stands to void, and the record is taken out with one line, as
is the record of a void mined that the queue holds no more with no line
said (a process started again after it was mined). Any other refusal is
said once with its text and read again at the next look. Answered, the order not booked and no
outcome of it held: nothing is sent, said once. Answered, the order booked
or its outcome held: on a chain with a base fee (hasBaseFee() of the
pricing the data owner's pricing() names, read once a record in the
process) the send's cost is held to what it returns at least, the deposit
less the result's share; the cost, the estimate of the same call from the
node (eth_estimateGas) and a quarter, times the maxFeePerGas of the
network's price at the head's base fee (sends.network_price; off EIP-1559
its gasPrice), in token weis at the reader's quote() tokenPerPol, divided
by 10^18 and rounded up. Where the network's price stands above its ceiling
nothing is asked; where the cost is not below what it returns nothing is
asked, one WARNING a record in the process states both figures, and each
later look compares again. Else the fail is asked of the wallet's queue
under handoverVoid:<order>, which the record names first, its gas limit its
estimate and a quarter, its price the network's (the broker holds the void
to no gas price cap), its test that the same call read by eth_call from the
node is refused; one that reverted is asked again while the call answers
and the order's state holds, sends.SENDS_OF_ONE_MAX sends in all. The
broker credits the void nothing: it is sent because it returns the rest of
the node's own deposit, which no other wallet's send is credited for past
toBlock."""
import json
import time

from web3 import Web3
from web3.logs import DISCARD

import sends
from keeper_place import mined_where, unread
from pox_client import ReadEnd, Refused
from utils import shown, write_beside

# HANDOVER_NOT_SERVED of IReservationBroker.FailureReason (its tenth name).
HANDOVER_NOT_SERVED = 9
# The kind of the void's send.
VOID = 'handoverVoid'
# How often at most the look is made, in seconds; a figure of the agent's own.
LOOK_SECONDS = 60
# The refusals of the void read by eth_call by which no acceptance of the
# window stands to void.
ENDING = ('not failable', 'unknown order', "not the reservation's order", 'unknown reservation')
# The fields of a record: the data owner and the address the rest of the
# deposit returns to (addresses), each other an integer but the void's key
# (a text, None before it is asked).
ADDRESS_FIELDS = ('owner', 'returnsTo')
INTEGER_FIELDS = ('reservation', 'order', 'fromBlock', 'toBlock', 'deposit', 'share', 'announced', 'reverts')


def record_of(window, block):
    """The record of the hand-over whose window `window`
    (standing.handover_step's window of requestHandover) a requestHandover
    mined in `block` announced; None for a window that names not every
    member of a record."""
    try:
        record = {'owner': str(window['owner']).lower(), 'reservation': int(window['reservation']),
                  'order': int(window['order']), 'fromBlock': int(window['fromBlock']),
                  'toBlock': int(window['toBlock']), 'deposit': int(window['deposit']), 'share': int(window['share']),
                  'returnsTo': str(window['returnsTo']).lower(), 'announced': int(block), 'key': None, 'reverts': 0}
    except (KeyError, TypeError, ValueError):
        return None
    return record if of_form(record) else None


def of_form(record):
    """Whether `record` is a record of HandoverFile's form."""
    if not isinstance(record, dict):
        return False
    if not all(isinstance(record.get(name), str) and Web3.is_address(record[name]) for name in ADDRESS_FIELDS):
        return False
    if not all(type(record.get(name)) is int for name in INTEGER_FIELDS):
        return False
    return record.get('key') is None or isinstance(record.get('key'), str)


def cost_in_tokens(gas, price, token_per_pol):
    """The token weis `gas` costs at `price` weis a gas, at `token_per_pol`
    token weis per 1e18 weis of the gas token, rounded up."""
    return -(-int(gas) * int(price) * int(token_per_pol) // 10**18)


class HandoverFile:
    """own_handover.json of the PoX `pox`: {pox, records}, the records of
    the node's announced hand-overs, one an order. An absent file, one that
    does not read and one of another PoX are a file of none, a record not of
    its form no record."""

    def __init__(self, path, pox):
        self.path = str(path)
        self.pox = str(pox).lower()
        self.records = self._load()

    def _load(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                held = json.load(f)
            if str(held['pox']).lower() != self.pox:
                return []
            return [dict(record) for record in held['records'] if of_form(record)]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return []

    def add(self, record):
        """Keeps `record`, in the place of one of the same order."""
        self.records = [r for r in self.records if r['order'] != record['order']] + [dict(record)]
        self._write()

    def update(self, order, **values):
        """Writes `values` by their names into the record of `order`."""
        self.records = [dict(r, **values) if r['order'] == order else r for r in self.records]
        self._write()

    def remove(self, order):
        """Takes the record of `order` out."""
        self.records = [r for r in self.records if r['order'] != order]
        self._write()

    def _write(self):
        write_beside(self.path, json.dumps({'pox': self.pox, 'records': self.records}))


class OwnHandover:
    """The void of the acceptance of the node `node`'s own announced
    hand-overs (the module's text): the reads of `client`
    (pox_client.PoxClient), the sends of `sender` (sends.Sender, whose
    network's price the void takes), the records `file` (HandoverFile).
    `clock` is time.monotonic in the agent."""

    def __init__(self, node, client, sender, file, logger, clock=time.monotonic):
        self.node = str(node).lower()
        self.client = client
        self.sender = sender
        self.file = file
        self.logger = logger
        self.clock = clock
        self.look_at = None
        # The keys this process asked of the queue, the reverted sends
        # counted by their hash, the flag of a chain with a base fee of each
        # record's data owner by its order, and the lines said.
        self.wanted = set()
        self.counted = set()
        self.base_fee = {}
        self.said = set()

    @staticmethod
    def key(record):
        return f"{VOID}:{record['order']}"

    @staticmethod
    def _what(record):
        return f"the acceptance of its hand-over of order {record['order']} (reservation {record['reservation']})"

    # ------------------------------------------------------------ the sends

    def tick(self):
        """At each pass: the void each record names looked at in the queue
        (its status alone): mined, said with its settlement and the record
        taken out; reverted, counted once in the record; refused at its
        estimate, said once."""
        for record in list(self.file.records):
            key = record['key']
            status = None if key is None else self.sender.status(key)
            if status is None:
                continue
            if status.state == sends.MINED:
                self.file.remove(record['order'])
                self.logger.info(f"The node's void of {self._what(record)} is mined {mined_where(status)}: "
                                 f"{self._settled(record, status)}")
            elif status.state == sends.REVERTED and status.tx_hash not in self.counted:
                self.counted.add(status.tx_hash)
                self.file.update(record['order'], reverts=record['reverts'] + 1)
                self.logger.info(f"The node's void of {self._what(record)} reverted in block {status.block}; the "
                                 f"broker's answer at the next look decides")
            elif status.state == sends.REFUSED:
                self._once(f"refused {key} {status.reason}",
                           f"The broker refused the node's void of {self._what(record)} at its estimate "
                           f"({shown(str(status.reason or status.state))}); the broker's answer at the next look "
                           f"decides")

    def _settled(self, record, status):
        """What the receipt of the void mined (`status`) says of the
        deposit: the amounts its HandoverGasSettled of the order names, that
        it names none, or that it is not read."""
        why = unread(status)
        if why is not None:
            return f"its settlement of the deposit is not read ({why})"
        broker = self.client.contract_at('broker', record['owner'])
        for log in broker.events.HandoverGasSettled().process_receipt(status.receipt, errors=DISCARD):
            if str(log['address']).lower() == record['owner'] and int(log['args']['orderId']) == record['order']:
                return (f"the broker settled the deposit, {log['args']['toAllocationWei']} wei of the token to the "
                        f"reservation's allocation and {log['args']['returnedWei']} wei returned to "
                        f"{record['returnsTo']}")
        return "its receipt names no settlement of the deposit"

    # ------------------------------------------------------------ the look

    def look(self):
        """The look of the module's text, at most once in LOOK_SECONDS, the
        queue's sends looked at first (tick). Returns None for no look, else
        what it did of each record by its order: 'early' (its head at or
        below toBlock), 'held' (its void waiting, out or mined), 'ended',
        'refused', 'unbooked', 'bound' (its void reverted
        SENDS_OF_ONE_MAX times), 'price' (the network's price above its
        ceiling), 'cost', 'asked' or 'wait' (a read gave no answer, said)."""
        if not self.file.records:
            return None
        now = self.clock()
        if self.look_at is not None and now < self.look_at:
            return None
        self.look_at = now + LOOK_SECONDS
        self.tick()
        try:
            head = self.client.header()
        except ReadEnd as e:
            self._once('head', f"The void of the node's own hand-overs waits: the head was not read ({e})")
            return {}
        done = {}
        for record in list(self.file.records):
            if int(head.number) <= record['toBlock']:
                done[record['order']] = 'early'
                continue
            try:
                done[record['order']] = self._look_one(record, head)
            except ReadEnd as e:
                self._once(f"read {record['order']}", f"The node's void of {self._what(record)} waits: a read gave "
                                                      f"no answer ({e}); it is read again at the next look")
                done[record['order']] = 'wait'
        return done

    def _look_one(self, record, head):
        """The look at `head` of the record `record`, past its toBlock."""
        owner, rid, order, block = record['owner'], record['reservation'], record['order'], int(head.number)
        status = None if record['key'] is None else self.sender.status(record['key'])
        if status is not None and status.state in sends.HELD:
            if record['key'] not in self.wanted:
                self._want(record, None)
            return 'held'
        reservation = self.client.view('reservationOf', rid, block=block, at=owner)
        pending = [int(o) for o in self.client.view('pendingOrdersOf', rid, block=block, at=owner)]
        booked = not (reservation.hasOrder and int(reservation.currentOrder) == order) and order not in pending
        outcome = 0 if booked else int(self.client.view('settlementOutcome', order, block=block))
        try:
            self.client.simulate('fail', rid, order, HANDOVER_NOT_SERVED, sender=self.node, block=block, at=owner)
        except Refused as e:
            reason = shown(str(e.reason))
            if e.reason in ENDING:
                self.file.remove(order)
                self.logger.info(f"The broker refuses fail({rid}, {order}, {HANDOVER_NOT_SERVED}) past the window's "
                                 f"toBlock {record['toBlock']} ({reason}): no acceptance of the node's hand-over of "
                                 f"order {order} stands to void, and the node sends nothing for its deposit")
                return 'ended'
            self._once(f"refused {order} {e.reason}", f"The broker refuses the node's void of {self._what(record)} "
                                                      f"at block {block} ({reason}); it is read again at the next "
                                                      f"look")
            return 'refused'
        if not booked and not outcome:
            self._once(f"unbooked {order}",
                       f"The broker answers the node's fail({rid}, {order}, {HANDOVER_NOT_SERVED}) past the window's "
                       f"toBlock {record['toBlock']}, and order {order} is not booked (the reservation's current "
                       f"order or one of its pending orders) and the PoX holds no outcome of it: nothing is sent, "
                       f"and it is read again at the next look")
            return 'unbooked'
        if record['reverts'] >= sends.SENDS_OF_ONE_MAX:
            self._once(f"bound {order}", f"The node's void of {self._what(record)} reverted "
                                         f"{sends.SENDS_OF_ONE_MAX} times; it is not sent again, and "
                                         f"fail({rid}, {order}, {HANDOVER_NOT_SERVED}) from any wallet returns the "
                                         f"rest of the deposit to {record['returnsTo']}")
            return 'bound'
        held = self._held(record, block)
        if held is not None:
            return held
        self._want(record, block)
        return 'asked'

    def _held(self, record, block):
        """On a chain with a base fee, why the void is not asked at `block`:
        'price' where the network's price stands above its ceiling, 'cost'
        where its cost in token weis is not below what it returns at least
        (the deposit less the result's share), said once at WARNING; None
        where it is asked, and on a chain without a base fee."""
        owner, order = record['owner'], record['order']
        if order not in self.base_fee:
            pricing = self.client.view('pricing', block=block, at=owner)
            self.base_fee[order] = bool(self.client.view('hasBaseFee', block=block, at=pricing))
        if not self.base_fee[order]:
            return None
        gas = self.client.estimate('fail', record['reservation'], order, HANDOVER_NOT_SERVED, sender=self.node,
                                   at=owner)
        limit = gas + gas // 4
        network = self.sender.network
        fields = sends.network_price(network, (self.client.base_fee(block) or 0) if network.eip1559 else None)
        if fields is None:
            self._once(f"price {order}", f"The node's void of {self._what(record)} waits: the network's price at "
                                         f"block {block} stands above its ceiling; it is read again at the next look")
            return 'price'
        price = int(fields['maxFeePerGas'] if 'maxFeePerGas' in fields else fields['gasPrice'])
        cost = cost_in_tokens(limit, price, self.client.view('quote', block=block).tokenPerPol)
        returns = max(0, record['deposit'] - record['share'])
        if cost < returns:
            return None
        if f"cost {order}" not in self.said:
            self.said.add(f"cost {order}")
            self.logger.warning(f"The node's void of {self._what(record)} would cost {cost} wei of the token at "
                                f"block {block} ({limit} gas at {price} wei a gas), not below the {returns} wei of "
                                f"the deposit it returns at least: it is not sent while that holds, and "
                                f"fail({record['reservation']}, {order}, {HANDOVER_NOT_SERVED}) from any wallet "
                                f"returns the rest of the deposit to {record['returnsTo']}")
        return 'cost'

    def _want(self, record, block):
        """The void of `record` asked of the queue under its key, which the
        record names first; said where it is asked at `block` (None: a send
        a process started again took up from the queue's file, which this ask
        gives its call and its test and sends nothing again)."""
        order, key = record['order'], self.key(record)
        if record['key'] != key:
            self.file.update(order, key=key)
        call = self.client.contract_at('broker', record['owner']).functions.fail(record['reservation'], order,
                                                                                 HANDOVER_NOT_SERVED)
        self.sender.want(key, call, VOID, self._test(record))
        self.wanted.add(key)
        if block is not None:
            self.logger.info(f"The node's fail({record['reservation']}, {order}, {HANDOVER_NOT_SERVED}), the void of "
                             f"{self._what(record)} past the window's toBlock {record['toBlock']}, is asked of the "
                             f"queue as {key} at block {block}: the broker credits it nothing, and it returns the "
                             f"rest of the node's deposit to {record['returnsTo']}")

    def _test(self, record):
        """The queue's test of the void: the same call read by eth_call from
        the node at the block is refused."""
        def voided(block):
            try:
                self.client.simulate('fail', record['reservation'], record['order'], HANDOVER_NOT_SERVED,
                                     sender=self.node, block=block, at=record['owner'])
            except Refused:
                return True
            except ReadEnd:
                return None
            return False
        return voided

    def _once(self, topic, text):
        if topic not in self.said:
            self.said.add(topic)
            self.logger.info(text)
