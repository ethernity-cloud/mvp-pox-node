"""The node's keeper's place on a reservation broker
(pox-smart-contract-litvm ReservationKeepers.sol place, _placeHop;
ReservationPlacements.sol placementStep, _due): place(id, [the node's
offer], metadata1, metadata2, metadata3), read by eth_call from the node at
a head and asked of the wallet's queue where it answers an order.

The place of the acceptor of a hand-over (AcceptorPlace), on the record of
the node's acceptance (acceptance.Acceptance), at each pass of the idle
loop: nothing before the record's due block; from it, while the node holds
no order and no placement of its own, the record's ends read at the pass's
head (Acceptance.ended) and, where none holds, the place read by eth_call
from the node at that head, of the broker the record names, with the
node's one offer (the standing's) and the strings of the window's template
version (pox_client.PoxClient.template_strings of that broker, held to its
stringsDigest). The call's answer is the count of the broker's grace; the
agent keeps none:
- an order: the place is asked of the queue at that pass, under
  acceptorPlace:<reservation>:<order>, its key written into the record
  first; its test, that reservationOf holds a successor placed or another
  current order than the announced one; one that reverted is asked again
  while the call answers an order, three sends in all at most, the record
  counting them; the order it places is found and run by the placement
  (placement.Placement's look for an order another party placed);
- 2^256 - 1, a send that would stand and place nothing: where the
  announced order's result stands in a block of its window while
  reservationOf still names that order its current order with no successor
  placed (a switch made with none placed waits for a send), the place that
  applies the switch, once a record, under acceptorSwitch:<reservation>:
  <order>, at the first pass whose head is more than twice
  brokerGraceSeconds past the result's block by the broker's count ((head
  less that block) x blockMillis / 1000 floored), where rankedOffers(id,
  false, 0, 256) names the node's offer and the head's time and
  brokerGraceSeconds stand below the reservation's end; its test, that
  reservationOf names the announced order its current order no more. Else
  the place that stands and places nothing, once a record whatever state
  the answer came of (an allocation that does not cover the order, which
  the send records as the broker's exhausted wait, among them), under
  acceptorStand:<reservation>:<order>; its test, that the same call no
  longer answers 2^256 - 1. Neither places an order nor is credited;
- "broker's grace", "not due" and "nothing to place": nothing, the next
  pass;
- "not the acceptor": the acceptance was taken, the record ends;
- "strings do not match the template": the version below at the next pass,
  four versions at most, from the record's version down;
- any other text (the named offer's reason, "allocation exhausted",
  "offers invalid"): said once with the text, read again at the next pass.
A place of the node the queue holds waiting is taken out (sends.Sender.drop)
at the pass whose call no longer answers an order. Each send's gas limit is
its estimate and a quarter, its price the network's, signed again at its
nonce where the base fee rises above it (sends.Sends._follow_base_fee). A
place mined is said with the order its receipt's
OrderPlaced names and the credit its KeeperRefunded names; one that
reverted is said by the queue, at ERROR, and once more that another sender
placed first where the call then answers "nothing to place".

The place on a reservation in which the node holds no acceptance
(ReservationLook), of the broker the PoX names, with the standing's offer
where it is AVAILABLE and accepts reserved orders: nothing is read where
the PoX names no broker, <NETWORK>_ACCEPT_RESERVED is false, the node keeps
no such offer, holds an order, a placement of its own or an acceptance, a
reason to take no order stands or a leave is taken. A look in the idle loop
at most once in LOOK_SECONDS, every read at one head: reservationCount(),
then every reservation the node follows and IDS_A_LOOK ids from a cursor
that wraps at the count (kept in the process); for each id of the cursor
reservationOf's current template version, its strings (Strings) and the
place read by eth_call from the node: an order (the placement is due, past
the broker's grace for the node, the node's offer passing every test) makes
the reservation followed, "strings do not match the template" tries the
three versions below at this look, and every other answer is the next id.
A reservation followed stands in keeper.json, a file of the PoX
(KeeperFile): its id, the head of the first sight, the version that
answered, the reservation's current order at the first sight and the count
of its places that reverted, written before a send is asked. At each look
it is read again by the same call: an order: the node's place k among
rankedOffers(id, false, 0, 256), from 0 (an offer not named sends nothing),
and the place is sent from the first look at or past the first head more
than brokerGraceSeconds past the first sight by the broker's count, plus k
x TURN_BLOCKS blocks, once the version's metadata1 is of a request's form,
its trustedzone one the node runs and its image held (`image`; wanted: the
next look; refused, as strings refused: said once, the following ends and
the reservation is followed no more under that version in the process);
"nothing to place" or
"not due": another sender placed it, the following ends; the node's offer's
reason, "allocation exhausted" or "offers invalid": said once, the
following ends. The place goes under keeperPlace:<id>:<first sight head>,
its test that reservationOf holds a successor placed or a current order
other than at the first sight, three sends in all at most where it
reverts; the order it places is found and run by the placement."""
import json

from web3.logs import DISCARD

import placement
import sends
from missed_window import figure, turn_block
from pox_client import ReadEnd, Refused
from utils import request_cids, shown, write_beside

# What place answers for a send that stands and places nothing
# (ReservationState.sol NONE).
NONE = 2**256 - 1
# The template versions a place tries, the record's and the three below it.
VERSIONS_TRIED = 4
# The offers rankedOffers is asked for.
RANKED_ENTRIES = 256
# The sends of the acceptor's place, by their kind, and the kind of the
# place on a reservation without an acceptance.
PLACE = 'acceptorPlace'
SWITCH = 'acceptorSwitch'
STAND = 'acceptorStand'
KEEPER = 'keeperPlace'
# The look of the reservations without an acceptance: at most once in
# LOOK_SECONDS, IDS_A_LOOK ids from the cursor, TURN_BLOCKS blocks between two
# places of rankedOffers; figures of the agent's own.
LOOK_SECONDS = 60
IDS_A_LOOK = 8
TURN_BLOCKS = 4
# The answers that end the following of a reservation: another sender placed.
PLACED_BY_ANOTHER = ('nothing to place', 'not due')
# The answers of the call that read the place again at the next pass.
WAIT = ("broker's grace", 'not due')
NOTHING = 'nothing to place'
NOT_ACCEPTOR = 'not the acceptor'
STRINGS = 'strings do not match the template'


def credit_text(client, broker, node, status):
    """What the receipt of a keeper's send mined (`status`) says of its
    credit: the token weis its KeeperRefunded of the node names; none where
    it names none; not read where no receipt was read or the receipt is the
    queue file's, which holds no logs."""
    receipt = status.receipt
    if receipt is None:
        return "its credit is not read: no receipt was read"
    if 'logs' not in receipt:
        return "its credit is not read: its receipt is the queue file's, which holds no logs"
    contract = client.contract_at('broker', broker)
    amounts = [int(log['args']['amountWei'])
               for log in contract.events.KeeperRefunded().process_receipt(receipt, errors=DISCARD)
               if str(log['address']).lower() == str(broker).lower() and str(log['args']['keeper']).lower() == node]
    if not amounts:
        return "its receipt names no credit"
    return f"the broker credited {sum(amounts)} wei of the token to the node's wallet"


def placed_order(client, broker, node, receipt):
    """The order the receipt's OrderPlaced of the broker names on `node`,
    None where it names none or holds no logs."""
    if receipt is None or 'logs' not in receipt:
        return None
    contract = client.contract_at('broker', broker)
    for log in contract.events.OrderPlaced().process_receipt(receipt, errors=DISCARD):
        if str(log['address']).lower() == str(broker).lower() and str(log['args']['dproc']).lower() == node:
            return int(log['args']['orderId'])
    return None


class Strings:
    """The strings of the template versions of the reservations a node
    places on, read once each and kept in the process by (broker,
    reservation, version): a version's strings do not change."""

    def __init__(self, client):
        self.client = client
        self.kept = {}

    def of(self, broker, reservation, version, block):
        """(metadata1, metadata2, metadata3) of `version` of `reservation`
        of the broker at `broker`, read at `block` where not kept;
        pox_client.ReadEnd where it is not read."""
        key = (str(broker).lower(), int(reservation), int(version))
        if key not in self.kept:
            found = self.client.template_strings(reservation, version, block, broker=broker)
            self.kept[key] = (found.metadata1, found.metadata2, found.metadata3)
        return self.kept[key]


class AcceptorPlace:
    """The place of the node `node` as the acceptor of a hand-over: the
    reads of `client` (pox_client.PoxClient), the sends of `sender`
    (sends.Sender), the acceptance `acceptance` (acceptance.Acceptance),
    `offer()` the offer the standing keeps (matching_node.Offer, None for
    none) and `busy()` whether the node holds an order or a placement of
    its own (placement.Placement's order and placing)."""

    def __init__(self, node, client, sender, acceptance, offer, busy, logger):
        self.node = str(node).lower()
        self.client = client
        self.sender = sender
        self.acceptance = acceptance
        self.offer = offer
        self.busy = busy
        self.logger = logger
        self.strings = Strings(client)
        self.said = set()
        # The record the process's counts stand for, the version the next
        # call tries (0: the record's, 1 the one below, ...), the reverted
        # sends counted and the mined ones said, by their hash.
        self.of = None
        self.tried = 0
        self.counted = set()
        self.told = set()

    # ------------------------------------------------------------- a pass

    def tick(self):
        """One pass of the idle loop: the record's sends looked at in the
        queue, then, from the due block and with neither an order nor a
        placement of the node, the record's ends and the place's call
        (the module's text). Returns what the pass did: None for nothing,
        'ended', 'asked' or the call's answer."""
        record = self.acceptance.record
        if record is None:
            self._forget()
            return None
        self._follow(record)
        self._settle(record)
        record = self.acceptance.record
        if self.busy():
            return None
        try:
            head = self._head(record)
            if head.number < record['dueBlock']:
                return None
            end = self.acceptance.ended(head)
            if end is not None:
                if end == 'served' and record['reverts']:
                    self.logger.info(f"Another sender placed first on reservation {record['reservation']}: the "
                                     f"node's place of it is not asked again")
                self._forget()
                return 'ended'
        except ReadEnd as e:
            self._once('read', f"The acceptor's place waits: a read gave no answer ({e})")
            return None
        self.said.discard('read')
        record = self.acceptance.record
        offer = self.offer()
        if offer is None:
            self._once('offer', f"The acceptor's place on reservation {record['reservation']} waits: the node keeps no "
                                f"offer")
            return None
        self.said.discard('offer')
        version = record['version'] - self.tried
        try:
            strings = self.strings.of(record['broker'], record['reservation'], version, head.number)
            answer = self.client.simulate('place', record['reservation'], [int(offer.dp_request_id)], *strings,
                                          sender=self.node, block=head.number, at=record['broker'])
        except Refused as e:
            return self._refused(record, e.reason, version)
        except ReadEnd as e:
            self._once('read', f"The acceptor's place on reservation {record['reservation']} waits: a read gave no "
                               f"answer ({e})")
            return None
        if int(answer) == NONE:
            self.sender.drop(self._key(record, PLACE))
            return self._none(record, head, int(offer.dp_request_id), strings)
        return self._order(record, int(offer.dp_request_id), strings, int(answer))

    def _forget(self):
        self.of, self.tried = None, 0
        self.said.clear()

    def _follow(self, record):
        """The process's counts are those of `record`: a new record starts
        them anew."""
        mark = (record['broker'], record['reservation'], record['order'])
        if self.of != mark:
            self._forget()
            self.of = mark

    def _head(self, record):
        seen = self.sender.last_mined(record['broker'])
        return self.client.at_or_past(seen) if seen else self.client.header()

    def _key(self, record, kind):
        return record['sends'].get(kind) or f"{kind}:{record['reservation']}:{record['order']}"

    # ----------------------------------------------------------- the answers

    def _refused(self, record, reason, version):
        """The call refused with `reason` (the module's text)."""
        self.sender.drop(self._key(record, PLACE))
        rid = record['reservation']
        if reason == NOT_ACCEPTOR:
            self.acceptance.end(f"The broker answers the node's place on reservation {rid} {shown(str(reason))}: its "
                                f"acceptance of the hand-over of order {record['order']} was taken; the node holds "
                                f"nothing for it")
            self._forget()
            return 'ended'
        if reason == STRINGS:
            self.tried += 1
            if self.tried >= VERSIONS_TRIED or version - 1 < 0:
                self.tried = 0
                self._once('strings', f"The broker refuses the strings of template versions {record['version']} down "
                                      f"to {version} of reservation {rid} for the node's place; they are tried again "
                                      f"from version {record['version']}")
            return reason
        if reason == NOTHING and record['sends'].get(PLACE) and record['reverts']:
            self._once('first', f"Another sender placed first on reservation {rid}: the node's place of it is not "
                                f"asked again")
        if reason in WAIT or reason == NOTHING:
            return reason
        self._once(f"refused {reason}", f"The broker answers the node's place on reservation {rid} "
                                        f"{shown(str(reason))}; it is read again at the next pass")
        return reason

    def _order(self, record, offer, strings, order):
        """The call answers `order`: the place asked of the queue, where it
        is not held and has reverted fewer than SENDS_OF_ONE_MAX times."""
        key = self._key(record, PLACE)
        status = self.sender.status(key)
        held = status is not None and status.state in sends.HELD
        if not held and record['reverts'] >= sends.SENDS_OF_ONE_MAX:
            self._once('reverted', f"The node's place on reservation {record['reservation']} reverted "
                                   f"{record['reverts']} times; it is not sent again")
            return order
        if PLACE not in record['sends']:
            self.acceptance.file.name(PLACE, key)
        self.sender.want(key, self._call(record, offer, strings), PLACE, self._placed_test(record))
        if not held:
            self.logger.info(f"The node's place on reservation {record['reservation']} is asked of the queue as {key}: "
                             f"the broker answers it order {order} on offer {offer}")
        return 'asked'

    def _none(self, record, head, offer, strings):
        """The call answers 2^256 - 1: the place that applies a switch made
        with none placed, or the place that stands, each once a record (the
        module's text)."""
        view, rid, order = self.client.view, record['reservation'], record['order']
        r = self.acceptance.reading
        result = view('orderResultAt', order, block=head.number)
        landed = int(result.blockNumber)
        waits = (r.hasOrder and int(r.currentOrder) == order and not r.successorPlaced and landed
                 and record['fromBlock'] <= landed <= record['toBlock'])
        if waits:
            return self._switch(record, head, offer, strings, r, landed)
        if STAND in record['sends']:
            self._once('stood', f"The broker answers the node's place on reservation {rid} with no order; the place "
                                f"that stands and places nothing was asked once of this acceptance and is not asked "
                                f"again")
            return NONE
        key = self._key(record, STAND)
        self.acceptance.file.name(STAND, key)
        call = self._call(record, offer, strings)
        self.sender.want(key, call, STAND, self._stands_test(record, offer, strings))
        self.logger.info(f"The broker answers the node's place on reservation {rid} with no order: its place that "
                         f"stands and places nothing is asked of the queue once, as {key}")
        return 'asked'

    def _switch(self, record, head, offer, strings, r, landed):
        """The place that applies the switch of the announced order, whose
        result landed in block `landed` inside its window with none placed:
        once a record, from the first head more than twice
        brokerGraceSeconds past that block, where rankedOffers names the
        node's offer and the head's time and the grace stand below the
        reservation's end."""
        rid, order = record['reservation'], record['order']
        if SWITCH in record['sends']:
            return NONE
        params = self.client.view('params', block=head.number, at=record['broker'])
        grace, millis = int(params.brokerGraceSeconds), max(1, int(params.blockMillis))
        if figure(head.number, landed, millis) <= 2 * grace:
            self._once('switch', f"The result of order {order} landed in block {landed}, inside its window, with no "
                                 f"successor placed: the node's place that applies the switch waits until more than "
                                 f"twice the broker's grace of {grace} s is past that block")
            return NONE
        ranked = self.client.view('rankedOffers', rid, False, 0, RANKED_ENTRIES, block=head.number,
                                  at=record['broker'])
        if offer not in [int(i) for i in ranked]:
            self._once('ranked', f"rankedOffers of reservation {rid} does not name the node's offer {offer}: the "
                                 f"node sends no place that applies the switch of order {order}")
            return NONE
        if int(head.timestamp) + grace >= int(r.end):
            self._once('end', f"Reservation {rid} ends at {r.end}, within the broker's grace of {grace} s: the node "
                              f"sends no place that applies the switch of order {order}")
            return NONE
        key = self._key(record, SWITCH)
        self.acceptance.file.name(SWITCH, key)
        self.sender.want(key, self._call(record, offer, strings), SWITCH, self._switched_test(record))
        self.logger.info(f"The result of order {order} landed in block {landed}, inside its window, with no successor "
                         f"placed: the node's place that applies the switch is asked of the queue as {key}")
        return 'asked'

    # ------------------------------------------------------------ the sends

    def _call(self, record, offer, strings):
        broker = self.client.contract_at('broker', record['broker'])
        return broker.functions.place(record['reservation'], [offer], *strings)

    def _placed_test(self, record):
        """The queue's test of the acceptor's place: reservationOf holds a
        successor placed or another current order than the announced one."""
        def test(block):
            try:
                r = self.client.view('reservationOf', record['reservation'], block=block, at=record['broker'])
            except ReadEnd:
                return None
            return bool(r.successorPlaced) or (bool(r.hasOrder) and int(r.currentOrder) != record['order'])
        return test

    def _switched_test(self, record):
        """The queue's test of the place that applies a switch:
        reservationOf names the announced order its current order no
        more."""
        def test(block):
            try:
                r = self.client.view('reservationOf', record['reservation'], block=block, at=record['broker'])
            except ReadEnd:
                return None
            return not (r.hasOrder and int(r.currentOrder) == record['order'])
        return test

    def _stands_test(self, record, offer, strings):
        """The queue's test of the place that stands: the same call read by
        eth_call from the node no longer answers 2^256 - 1."""
        def test(block):
            try:
                answer = self.client.simulate('place', record['reservation'], [offer], *strings, sender=self.node,
                                              block=block, at=record['broker'])
            except Refused:
                return True
            except ReadEnd:
                return None
            return int(answer) != NONE
        return test

    def _settle(self, record):
        """The record's places looked at in the queue: one mined said once
        with its order and its credit, a place of the node that reverted
        counted once in the record."""
        rid, broker = record['reservation'], record['broker']
        for kind in (PLACE, SWITCH, STAND):
            key = record['sends'].get(kind)
            status = None if key is None else self.sender.status(key)
            if status is None or status.tx_hash is None:
                continue
            if status.state == sends.MINED and status.tx_hash not in self.told:
                self.told.add(status.tx_hash)
                where = f"in block {status.block}" if status.receipt is not None else f"by block {status.block}"
                if kind == PLACE:
                    order = placed_order(self.client, broker, self.node, status.receipt)
                    what = f"order {order} is placed on its offer" if order is not None else "it placed an order"
                    self.logger.info(f"The node's place on reservation {rid} is mined {where}: {what}; "
                                     f"{credit_text(self.client, broker, self.node, status)}")
                else:
                    what = (f"it applied the switch of order {record['order']}" if kind == SWITCH
                            else "it stands and places nothing")
                    self.logger.info(f"The node's place on reservation {rid} that places no order is mined {where}: "
                                     f"{what}; it is credited nothing")
            elif status.state == sends.REVERTED and kind == PLACE and status.tx_hash not in self.counted:
                self.counted.add(status.tx_hash)
                self.acceptance.file.update(reverts=record['reverts'] + 1)
                record = self.acceptance.record

    def _once(self, topic, text):
        if topic not in self.said:
            self.said.add(topic)
            self.logger.info(text)


class KeeperFile:
    """keeper.json of the PoX `pox`: {pox, follows}, the reservations the
    node follows by id ({id: {head, version, current, reverts}}: the head of
    the first sight, the version that answered, the reservation's current
    order at the first sight ([hasOrder, currentOrder]) and the count of the
    node's places of it that reverted). An absent file, one that does not
    read and one of another PoX are a file of none."""

    def __init__(self, path, pox):
        self.path = str(path)
        self.pox = str(pox).lower()
        self.follows = self._load()

    def _load(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                held = json.load(f)
            if str(held['pox']).lower() != self.pox:
                return {}
            return {int(rid): {'head': int(f['head']), 'version': int(f['version']),
                               'current': [bool(f['current'][0]), int(f['current'][1])], 'reverts': int(f['reverts'])}
                    for rid, f in held['follows'].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            return {}

    def put(self, rid, follow):
        """Writes `follow` as the following of reservation `rid` (None: it
        ends)."""
        if follow is None:
            self.follows.pop(int(rid), None)
        else:
            self.follows[int(rid)] = dict(follow)
        write_beside(self.path, json.dumps({'pox': self.pox, 'follows': {str(k): v for k, v in self.follows.items()}}))


class ReservationLook:
    """The place of the node `node` on the reservations of the broker at
    `broker` (the PoX's, None for none) in which it holds no acceptance: the
    reads of `client`, the sends of `sender`, keeper.json `file`
    (KeeperFile), <NETWORK>_ACCEPT_RESERVED `accept_reserved`, `offer()` the
    standing's kept offer where it is AVAILABLE and accepts reserved orders
    (its id, None for none), `busy()` whether the node holds an order or a
    placement of its own, `accepting()` whether the record of an acceptance
    stands, `trustedzone(metadata1)` and `image(strings)` as
    acceptance.Acceptance takes them. `clock` is time.monotonic in the
    agent."""

    def __init__(self, node, client, sender, file, logger, broker, accept_reserved, offer, busy, accepting,
                 trustedzone, image, clock):
        self.node = str(node).lower()
        self.client = client
        self.sender = sender
        self.file = file
        self.logger = logger
        self.broker = broker
        self.accept_reserved = bool(accept_reserved)
        self.offer = offer
        self.busy = busy
        self.accepting = accepting
        self.trustedzone = trustedzone
        self.image = image
        self.clock = clock
        self.strings = Strings(client)
        self.cursor = 0
        self.look_at = None
        self.said = set()
        self.counted = set()
        # The reservations whose following ended at this look, and the
        # (reservation, version) whose strings or image were refused, which
        # are followed no more in the process.
        self.ended = set()
        self.refused = set()

    def _key(self, rid, follow):
        return f"{KEEPER}:{rid}:{follow['head']}"

    def tick(self, holding=tuple, leaving=False):
        """One pass of the idle loop: the sends of the reservations followed
        looked at in the queue, then, where nothing holds it back, the look
        (the module's text) at its time. Returns the ids the look read, None
        for no look."""
        self._settle()
        if self.broker is None or not self.accept_reserved:
            return None
        offer = self.offer()
        if offer is None or self.busy() or self.accepting() or leaving or holding():
            return None
        now = self.clock()
        if self.look_at is not None and now < self.look_at:
            return None
        self.look_at = now + LOOK_SECONDS
        try:
            seen = self.sender.last_mined(self.broker)
            head = self.client.at_or_past(seen) if seen else self.client.header()
            params = self.client.view('params', block=head.number, at=self.broker)
            count = int(self.client.view('reservationCount', block=head.number, at=self.broker))
        except ReadEnd as e:
            self._once('read', f"The look of the reservations waits: a read gave no answer ({e})")
            return None
        ids = list(self.file.follows)
        for _ in range(min(IDS_A_LOOK, count)):
            if self.cursor >= count:
                self.cursor = 0
            if self.cursor not in ids:
                ids.append(self.cursor)
            self.cursor += 1
        self.ended = set()
        for rid in ids:
            try:
                if rid in self.file.follows:
                    self._follow(rid, head, params, int(offer))
                elif rid not in self.ended:
                    self._first(rid, head, params, int(offer))
            except ReadEnd as e:
                self._once(f"read {rid}", f"Reservation {rid}: a read gave no answer ({e}); it is read again at the "
                                          f"next look")
        return ids

    def _call(self, rid, version, offer, head):
        """The place read by eth_call of `version`'s strings: (answer,
        strings), the answer an order's id or a refusal's text."""
        strings = self.strings.of(self.broker, rid, version, head.number)
        try:
            return int(self.client.simulate('place', rid, [offer], *strings, sender=self.node, block=head.number,
                                            at=self.broker)), strings
        except Refused as e:
            return e.reason, strings

    def _first(self, rid, head, params, offer):
        """A reservation of the cursor: followed where the place answers an
        order, of its current version or of one of the three below."""
        r = self.client.view('reservationOf', rid, block=head.number, at=self.broker)
        version = int(r.templateVersion)
        for tried in range(VERSIONS_TRIED):
            if version - tried < 0:
                return
            answer, _ = self._call(rid, version - tried, offer, head)
            if answer != STRINGS:
                break
        if not isinstance(answer, int) or answer == NONE or (rid, version - tried) in self.refused:
            return
        follow = {'head': int(head.number), 'version': version - tried,
                  'current': [bool(r.hasOrder), int(r.currentOrder)], 'reverts': 0}
        self.file.put(rid, follow)
        grace, millis = int(params.brokerGraceSeconds), max(1, int(params.blockMillis))
        self.logger.info(f"A placement of reservation {rid} stands past the broker's grace since block {head.number}: "
                         f"the node's place of it goes from block {turn_block(head.number, grace, millis)} plus "
                         f"{TURN_BLOCKS} blocks for each offer rankedOffers names before the node's")
        self._follow(rid, head, params, offer)

    def _follow(self, rid, head, params, offer):
        """A reservation followed, read again by the same call (the module's
        text)."""
        follow = self.file.follows[rid]
        key = self._key(rid, follow)
        answer, strings = self._call(rid, follow['version'], offer, head)
        if not isinstance(answer, int) or answer == NONE:
            self.sender.drop(key)
            if answer in PLACED_BY_ANOTHER:
                return self._end(rid, f"Another sender placed the order of reservation {rid}: the node's place of "
                                      f"it is not sent")
            if answer in WAIT or answer == NONE:
                return None
            return self._end(rid, f"The broker answers the node's place on reservation {rid} "
                                  f"{shown(str(answer))}: the node follows it no more")
        ranked = [int(i) for i in self.client.view('rankedOffers', rid, False, 0, RANKED_ENTRIES, block=head.number,
                                                   at=self.broker)]
        if offer not in ranked:
            self._once(f"ranked {rid}", f"rankedOffers of reservation {rid} does not name the node's offer {offer}: "
                                        f"the node sends no place of it")
            return None
        grace, millis = int(params.brokerGraceSeconds), max(1, int(params.blockMillis))
        place = ranked.index(offer)
        start = turn_block(follow['head'], grace, millis) + TURN_BLOCKS * place
        if head.number < start:
            self._once(f"turn {rid}", f"The node stands at place {place} of rankedOffers of reservation {rid}: its "
                                      f"place goes from block {start}")
            return None
        status = self.sender.status(key)
        if status is None or status.state not in sends.HELD:
            if follow['reverts'] >= sends.SENDS_OF_ONE_MAX:
                return self._end(rid, f"The node's place on reservation {rid} reverted {follow['reverts']} times; "
                                      f"the node follows it no more")
            _, refusal = request_cids((None,) + tuple(strings))
            refused = refusal or self.trustedzone(strings[0])
            if refused:
                self.refused.add((rid, follow['version']))
                return self._end(rid, f"Reservation {rid}: its template's strings are not taken "
                                      f"({refused[1] if isinstance(refused, tuple) else refused})")
            state, why = self.image(strings)
            if state == placement.REFUSED:
                self.refused.add((rid, follow['version']))
                return self._end(rid, f"Reservation {rid}: its image is refused ({why}); the node follows it no more")
            if state != placement.HELD:
                self._once(f"image {rid}", f"Reservation {rid}: its image is fetched before the node's place")
                return None
        broker = self.client.contract_at('broker', self.broker)
        self.sender.want(key, broker.functions.place(rid, [offer], *strings), KEEPER, self._placed(rid, follow))
        if status is None or status.state not in sends.HELD:
            self.logger.info(f"The node's place on reservation {rid} is asked of the queue as {key} at block "
                             f"{head.number}, the node at place {place} of rankedOffers")
        return None

    def _placed(self, rid, follow):
        """The queue's test of the place: reservationOf holds a successor
        placed or another current order than at the first sight."""
        def test(block):
            try:
                r = self.client.view('reservationOf', rid, block=block, at=self.broker)
            except ReadEnd:
                return None
            return bool(r.successorPlaced) or [bool(r.hasOrder), int(r.currentOrder)] != follow['current'] and \
                bool(r.hasOrder)
        return test

    def _settle(self):
        """The places of the reservations followed looked at in the queue:
        one mined said with its order and its credit and the following
        ended, one that reverted counted once."""
        for rid, follow in list(self.file.follows.items()):
            status = self.sender.status(self._key(rid, follow))
            if status is None or status.tx_hash is None:
                continue
            if status.state == sends.MINED:
                order = placed_order(self.client, self.broker, self.node, status.receipt)
                where = f"in block {status.block}" if status.receipt is not None else f"by block {status.block}"
                what = f"order {order} is placed on its offer" if order is not None else "it placed an order"
                self._end(rid, f"The node's place on reservation {rid} is mined {where}: {what}; "
                               f"{credit_text(self.client, self.broker, self.node, status)}")
            elif status.state == sends.REVERTED and status.tx_hash not in self.counted:
                self.counted.add(status.tx_hash)
                self.file.put(rid, dict(follow, reverts=follow['reverts'] + 1))

    def _end(self, rid, text):
        follow = self.file.follows.get(rid)
        if follow is not None:
            self.sender.drop(self._key(rid, follow))
        self.file.put(rid, None)
        self.ended.add(rid)
        self.logger.info(text)
        return None

    def _once(self, topic, text):
        if topic not in self.said:
            self.said.add(topic)
            self.logger.info(text)
