"""The node's keeper's place on a reservation broker
(pox-smart-contract-litvm ReservationKeepers.sol place, _placeHop;
ReservationPlacements.sol placementStep, _due): place(id, [the node's
offer], metadata1, metadata2, metadata3), read by eth_call from the node at
a head and asked of the wallet's queue where it answers an order or, on a
reservation in which the node holds no acceptance, the broker's placement
notice. The broker answers an order's id where it places one, 2^256 - 2
(NOTED) where it records a placement notice and places nothing, 2^256 - 1
(NONE) where it places nothing and records none (an allocation short of
the order, which it records as its exhausted wait, among them), and a
refusal's text where it refuses; a send that places no order is credited
nothing.

The place of the acceptor of a hand-over (AcceptorPlace), on the record of
the node's acceptance (acceptance.Acceptance), at each pass of the idle
loop: nothing before the record's due block while the record names no
placement notice of the placement on the node (a notice proves the
placement due, whatever the due block the acceptance counted); from it, or
from the first pass after a notice was read, while the node holds no order
and no placement of its own, the record's ends read at the pass's head
(Acceptance.ended) and, where none holds, the place read by eth_call
from the node at that head, of the broker the record names, with the
node's one offer (the standing's) and the strings of the window's template
version (pox_client.PoxClient.template_strings of that broker, held to its
stringsDigest). The broker takes the acceptor's place from the due block
on with no grace, a switch made with none placed that waits for the
placement applied in the same send:
- an order: the place is asked of the queue at that pass, under
  acceptorPlace:<reservation>:<order>, its key written into the record
  first; its test, that reservationOf holds a successor placed or another
  current order than the announced one; one that reverted is asked again
  while the call answers an order, the record counting them, three sends in
  all at most while the record names no placement notice and at each pass
  whose call answers an order while it names one (under a standing notice
  the broker fails the node three graces and their blocks after it); the
  order it places is found and run by the placement (placement.Placement's
  look for an order another party placed);
- 2^256 - 2: once the send's own switch and bookings are applied the
  placement due names the node its acceptor no more: nothing is asked,
  said once, the record's ends deciding at the next passes;
- 2^256 - 1: nothing is asked, said once; the place is read again at each
  pass;
- "broker's grace" (the node is the placement's acceptor no more), "not
  due" and "nothing to place": nothing, the next pass;
- "not the acceptor": the acceptance was taken, the record ends;
- "strings do not match the template", and with no call where a string of
  the version is no UTF-8 text: the version below at the next pass,
  four versions at most, from the record's version down to the first
  (FIRST_VERSION), then from the record's again;
- any other text (the named offer's reason, "allocation exhausted",
  "offers invalid"): said once with the text, read again at the next pass.
A place of the node the queue holds waiting is taken out (sends.Sender.drop)
at the pass whose call no longer answers an order. A place mined is said by
its receipt's logs of the broker: with an OrderPlaced that names the node,
that order and the credits its KeeperRefunded of the node name; with none,
that it placed no order, the record standing; with no receipt read, or the
queue file's, which holds no logs, that its order is not read. One that
reverted is said by the queue, at ERROR, and once more where the call then
answers "nothing to place", with that answer.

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
place read by eth_call from the node: an order's id, or 2^256 - 2 where
rankedOffers(id, false, 0, 256) names the node's offer, makes the
reservation followed (the placement is due and the broker takes the node's
place: of the order under a placement notice more than a grace and its
blocks old, else the place that records the notice), "strings do not
match the template", or a string of the version that is no UTF-8 text
(said once), tries the three versions below at this look, none
below the first, and every other answer is the next id. A reservation followed stands in keeper.json,
a file of the PoX (KeeperFile), written before a send is asked. At each
look it is read again by the same call, the node at place k among
rankedOffers(id, false, 0, 256), from 0 (an offer not named sends
nothing):
- 2^256 - 2: the place that records the broker's placement notice, from
  the first look at or past the first head more than brokerGraceSeconds
  past the first sight by the broker's count, plus k x TURN_BLOCKS blocks,
  under keeperNotice:<id>:<first sight head>:<n>, n the count of the
  following's sends that recorded a notice and of its keeperNotice sends
  that ended otherwise; its test, that the same call answers 2^256 - 2 no
  more; once that count reaches sends.SENDS_OF_ONE_MAX the following ends;
- an order: the place of the order from the first head at which the call
  answered an order, plus k x TURN_BLOCKS blocks, under keeperPlace:<id>:
  <first sight head>, its test that reservationOf holds a successor placed
  or a current order other than at the first sight, three sends in all at
  most where it reverts;
- each once the version's metadata1 is of a request's form, its trustedzone
  one the node runs (one of the network whose integration test has not
  passed: the next look, said once) and its image and its stored challenge
  held (`content`; wanted, an image the node is kept off now, or the free
  disk short: the next look, what is waited for said once; one
  of them refused, as strings refused and a trustedzone that is none of the
  network: said once, the following ends and the reservation is followed no
  more under that version in the process);
- "broker's grace" and 2^256 - 1: nothing, the next look;
- "not due": where reservationOf holds a successor placed or another
  current order than at the first sight, the
  following ends; else nothing, the next look (the broker answers it a
  sender other than the holder within replicaAllowanceSeconds after the
  setTemplate of the version the order is posted from);
- "nothing to place" (the order placed, the reservation paused or with no
  broker, its window closed, its end passed): the following ends; the
  node's offer's reason, "allocation exhausted", "offers invalid" or any
  other text: said once, the following ends.
A place of the node the queue holds waiting is taken out at the look whose
call does not answer its kind. A send mined is said by its receipt's logs
of the broker: an OrderPlaced that names the node ends the following with
that order and every credit its KeeperRefunded of the node names, in the
receipt's order; an OrderNoticed of the reservation with
HANDOVER_NOT_SERVED whose keeper is the node and no such OrderPlaced is a
placement notice recorded, credited nothing by that send, counted in
keeper.json with its block; neither, that it placed no order; no receipt
read, or the queue file's, that its order is not read; in the three the
following stands and the next look's call decides. Where a placement of a
wallet other than the assigned broker, the holder and the placement's
acceptor follows under a notice, the broker credits the notice's sender
the placed order's gContest from the assigned broker's held rewards, at
most what they hold, and nothing where another placement follows or the
notice ends unused. Each send's gas limit is its estimate and a quarter,
its price the network's, signed again at its nonce where the base fee rises
above it (sends.Sends._follow_base_fee)."""
import json

from web3.logs import DISCARD

import placement
import sends
from missed_window import turn_block
from pox_client import NotText, ReadEnd, Refused
from utils import request_cids, shown, write_beside

# What place answers for a send that stands and places nothing, and for one
# that records the broker's placement notice and places nothing
# (ReservationShared.sol NONE, NOTED).
NONE = 2**256 - 1
NOTED = 2**256 - 2
# HANDOVER_NOT_SERVED of IReservationBroker.FailureReason, the reason of a
# placement notice's OrderNoticed.
HANDOVER_NOT_SERVED = 9
# The template versions a place tries, the record's and the three below it,
# and the first version of a reservation's template, below which none is
# tried.
VERSIONS_TRIED = 4
FIRST_VERSION = 1
# The offers rankedOffers is asked for.
RANKED_ENTRIES = 256
# The sends of the acceptor's place and of the place on a reservation
# without an acceptance, by their kind.
PLACE = 'acceptorPlace'
KEEPER = 'keeperPlace'
NOTICE = 'keeperNotice'
# The look of the reservations without an acceptance: at most once in
# LOOK_SECONDS, IDS_A_LOOK ids from the cursor, TURN_BLOCKS blocks between two
# places of rankedOffers; figures of the agent's own.
LOOK_SECONDS = 60
IDS_A_LOOK = 8
TURN_BLOCKS = 4
# The broker's answers the places read.
GRACE = "broker's grace"
NOT_DUE = 'not due'
WAIT = (GRACE, NOT_DUE)
NOTHING = 'nothing to place'
NOT_ACCEPTOR = 'not the acceptor'
STRINGS = 'strings do not match the template'


def lacking_text(names):
    """How a line names what of a template's content the node does not hold,
    `names` the one or two of 'image' and 'challenge' a content's WANTED
    state answers (acceptance.Acceptance's `content`): (the subject with its
    verb, the pronoun with its verb, the pronoun)."""
    subject = ' and '.join(f"its {name}" for name in names)
    return (f"{subject} is", "it is", "it") if len(names) == 1 else (f"{subject} are", "they are", "them")


def credit_text(client, broker, node, status):
    """What the receipt of a keeper's send mined (`status`) says of its
    credit: the token weis each KeeperRefunded of the node names, in the
    receipt's order; none where it names none; not read where no receipt
    was read or the receipt is the queue file's, which holds no logs."""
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
    return f"the broker credited {', then '.join(f'{a} wei' for a in amounts)} of the token to the node's wallet"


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


def noticed(client, broker, reservation, node, receipt):
    """Whether the receipt holds an OrderNoticed of the broker of
    `reservation` with HANDOVER_NOT_SERVED whose keeper is `node`: a
    placement notice the node's place recorded."""
    if receipt is None or 'logs' not in receipt:
        return False
    contract = client.contract_at('broker', broker)
    return any(str(log['address']).lower() == str(broker).lower() and int(log['args']['id']) == int(reservation)
               and int(log['args']['reason']) == HANDOVER_NOT_SERVED and str(log['args']['keeper']).lower() == node
               for log in contract.events.OrderNoticed().process_receipt(receipt, errors=DISCARD))


def mined_where(status):
    return f"in block {status.block}" if status.receipt is not None else f"by block {status.block}"


def unread(status):
    """Why the order of a send mined is not read (`status`), None where its
    receipt was read from the chain."""
    if status.receipt is None:
        return "no receipt was read"
    if 'logs' not in status.receipt:
        return "its receipt is the queue file's, which holds no logs"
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
        pox_client.NotText where one of them is no UTF-8 text, and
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
        """One pass of the idle loop: the record's place looked at in the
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
            head = self.acceptance.head()
            if head.number < record['dueBlock'] and record.get('noticed') is None:
                return None
            end = self.acceptance.ended(head)
            if end is not None:
                if end == 'served' and record['reverts']:
                    self.logger.info(f"The node's place of reservation {record['reservation']} had reverted; an order "
                                     f"of the reservation is placed on the node's offer, and the place is not asked "
                                     f"again")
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
        except NotText:
            # Strings that are no text are in no place of the node: the
            # version is passed over as one whose strings the broker refuses.
            return self._refused(record, STRINGS, version)
        except ReadEnd as e:
            self._once('read', f"The acceptor's place on reservation {record['reservation']} waits: a read gave no "
                               f"answer ({e})")
            return None
        if int(answer) in (NOTED, NONE):
            self.sender.drop(self._key(record))
            return self._none(record, int(answer))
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

    def _key(self, record):
        return record['sends'].get(PLACE) or f"{PLACE}:{record['reservation']}:{record['order']}"

    # ----------------------------------------------------------- the answers

    def _refused(self, record, reason, version):
        """The call refused with `reason` (the module's text)."""
        self.sender.drop(self._key(record))
        rid = record['reservation']
        if reason == NOT_ACCEPTOR:
            self.acceptance.end(f"The broker answers the node's place on reservation {rid} {shown(str(reason))}: its "
                                f"acceptance of the hand-over of order {record['order']} was taken; the node holds "
                                f"nothing for it")
            self._forget()
            return 'ended'
        if reason == STRINGS:
            self.tried += 1
            if self.tried >= VERSIONS_TRIED or version <= FIRST_VERSION:
                self.tried = 0
                self._once('strings', f"The broker refuses the strings of template versions {record['version']} down "
                                      f"to {version} of reservation {rid} for the node's place; they are tried again "
                                      f"from version {record['version']}")
            return reason
        if reason == NOTHING and record['sends'].get(PLACE) and record['reverts']:
            self._once('first', f"The broker answers the node's place on reservation {rid} {shown(str(reason))} after "
                                f"the node's place reverted: it is not asked while the broker answers so")
        if reason in WAIT or reason == NOTHING:
            return reason
        self._once(f"refused {reason}", f"The broker answers the node's place on reservation {rid} "
                                        f"{shown(str(reason))}; it is read again at the next pass")
        return reason

    def _none(self, record, answer):
        """The call answers 2^256 - 2 or 2^256 - 1: nothing is asked, said
        once (the module's text)."""
        rid = record['reservation']
        if answer == NOTED:
            self._once('noted', f"The broker answers the node's place on reservation {rid} with its placement notice: "
                                f"the placement due names the node its acceptor no more; nothing is asked, and the "
                                f"acceptance's ends are read at the next passes")
        else:
            self._once('none', f"The broker answers the node's place on reservation {rid} with no order: nothing is "
                               f"asked, and the place is read again at each pass")
        return answer

    def _order(self, record, offer, strings, order):
        """The call answers `order`: the place asked of the queue, where it
        is not held and has reverted fewer than SENDS_OF_ONE_MAX times or the
        record names a placement notice."""
        key = self._key(record)
        status = self.sender.status(key)
        held = status is not None and status.state in sends.HELD
        if not held and record['reverts'] >= sends.SENDS_OF_ONE_MAX and record.get('noticed') is None:
            self._once('reverted', f"The node's place on reservation {record['reservation']} reverted "
                                   f"{record['reverts']} times; it is not sent again")
            return order
        if PLACE not in record['sends']:
            self.acceptance.file.name(PLACE, key)
        broker = self.client.contract_at('broker', record['broker'])
        self.sender.want(key, broker.functions.place(record['reservation'], [offer], *strings), PLACE,
                         self._placed_test(record))
        if not held:
            self.logger.info(f"The node's place on reservation {record['reservation']} is asked of the queue as {key}: "
                             f"the broker answers it order {order} on offer {offer}")
        return 'asked'

    # ------------------------------------------------------------ the sends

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

    def _settle(self, record):
        """The record's place looked at in the queue: one mined said once by
        its receipt's logs, one that reverted counted once in the record."""
        rid, broker = record['reservation'], record['broker']
        key = record['sends'].get(PLACE)
        status = None if key is None else self.sender.status(key)
        if status is None or status.tx_hash is None:
            return
        if status.state == sends.MINED and status.tx_hash not in self.told:
            self.told.add(status.tx_hash)
            where, why = mined_where(status), unread(status)
            if why is not None:
                self.logger.info(f"The node's place on reservation {rid} is mined {where}: its order is not read "
                                 f"({why}); the acceptance's ends and the place are read at the next passes")
                return
            order = placed_order(self.client, broker, self.node, status.receipt)
            credit = credit_text(self.client, broker, self.node, status)
            if order is not None:
                self.logger.info(f"The node's place on reservation {rid} is mined {where}: order {order} is placed on "
                                 f"its offer; {credit}")
            else:
                self.logger.info(f"The node's place on reservation {rid} is mined {where}: it placed no order "
                                 f"({credit}); the acceptance stands and the place is read again at the next pass")
        elif status.state == sends.REVERTED and status.tx_hash not in self.counted:
            self.counted.add(status.tx_hash)
            self.acceptance.file.update(reverts=record['reverts'] + 1)

    def _once(self, topic, text):
        if topic not in self.said:
            self.said.add(topic)
            self.logger.info(text)


class KeeperFile:
    """keeper.json of the PoX `pox`: {pox, follows}, the reservations the
    node follows by id ({id: {head, version, current, reverts, ordered,
    notices, noticed}}: the head of the first sight, the version that
    answered, the reservation's current order at the first sight
    ([hasOrder, currentOrder]), the count of the node's places of the order
    that reverted, the head of the first look whose call answered an order
    (None before it), the count of the node's sends that recorded a
    placement notice and of its keeperNotice sends that ended otherwise, and
    the block of the newest notice it recorded (None for none)). A
    following without the last three members is one with none of them. An
    absent file, one that does not read and one of another PoX are a file
    of none."""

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
                               'current': [bool(f['current'][0]), int(f['current'][1])], 'reverts': int(f['reverts']),
                               'ordered': None if f.get('ordered') is None else int(f['ordered']),
                               'notices': int(f.get('notices', 0)),
                               'noticed': None if f.get('noticed') is None else int(f['noticed'])}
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
    stands, `trustedzone(metadata1)` the (kind, why) of a trustedzone the
    node does not run (placement.NOT_NOW for one whose integration test has
    not passed, placement.OUT for any other), None for one it runs, and
    `content(strings)` as acceptance.Acceptance takes it, or
    (placement.NOT_NOW, why) while the node is kept off the image or the free
    disk is short. `clock` is time.monotonic in the agent."""

    def __init__(self, node, client, sender, file, logger, broker, accept_reserved, offer, busy, accepting,
                 trustedzone, content, clock):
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
        self.content = content
        self.clock = clock
        self.strings = Strings(client)
        self.cursor = 0
        self.look_at = None
        self.said = set()
        # The sends of the followings counted once reverted and said once
        # mined, by their hash.
        self.counted = set()
        self.told = set()
        # The reservations whose following ended at this look, and the
        # (reservation, version) whose strings, image or challenge were
        # refused, which are followed no more in the process.
        self.ended = set()
        self.refused = set()

    def _key(self, rid, follow):
        return f"{KEEPER}:{rid}:{follow['head']}"

    def _notice_key(self, rid, follow):
        return f"{NOTICE}:{rid}:{follow['head']}:{follow['notices']}"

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
        strings), the answer an integer or a refusal's text; (STRINGS, None),
        said once, where one of them is no UTF-8 text."""
        try:
            strings = self.strings.of(self.broker, rid, version, head.number)
        except NotText as e:
            self._once(f"text {rid} {version}", f"Reservation {rid}: the strings of its template version {version} are "
                                                f"refused: {e.refusal}")
            return STRINGS, None
        try:
            return int(self.client.simulate('place', rid, [offer], *strings, sender=self.node, block=head.number,
                                            at=self.broker)), strings
        except Refused as e:
            return e.reason, strings

    def _ranked(self, rid, head):
        return [int(i) for i in self.client.view('rankedOffers', rid, False, 0, RANKED_ENTRIES, block=head.number,
                                                 at=self.broker)]

    def _first(self, rid, head, params, offer):
        """A reservation of the cursor: followed where the place answers an
        order's id, or 2^256 - 2 with the node's offer ranked, of its
        current version or of one of the three below, FIRST_VERSION the
        lowest."""
        r = self.client.view('reservationOf', rid, block=head.number, at=self.broker)
        version = int(r.templateVersion)
        for tried in range(VERSIONS_TRIED):
            if version - tried < FIRST_VERSION:
                return
            answer, _ = self._call(rid, version - tried, offer, head)
            if answer != STRINGS:
                break
        if not isinstance(answer, int) or answer == NONE or (rid, version - tried) in self.refused:
            return
        if answer == NOTED and offer not in self._ranked(rid, head):
            return
        follow = {'head': int(head.number), 'version': version - tried,
                  'current': [bool(r.hasOrder), int(r.currentOrder)], 'reverts': 0,
                  'ordered': None if answer == NOTED else int(head.number), 'notices': 0, 'noticed': None}
        self.file.put(rid, follow)
        if answer == NOTED:
            grace, millis = int(params.brokerGraceSeconds), max(1, int(params.blockMillis))
            self.logger.info(f"The placement of reservation {rid} is due at block {head.number} and the broker takes "
                             f"the node's place under a placement notice alone: the node's place that records the "
                             f"notice goes from block {turn_block(head.number, grace, millis)} plus {TURN_BLOCKS} "
                             f"blocks for each offer rankedOffers names before the node's, its place of the order "
                             f"from the first block at which the broker answers it an order, plus as many")
        else:
            self.logger.info(f"The placement of reservation {rid} is due at block {head.number} and the broker "
                             f"answers the node's place an order: the node's place of the order goes from that block "
                             f"plus {TURN_BLOCKS} blocks for each offer rankedOffers names before the node's")
        self._follow(rid, head, params, offer)

    def _follow(self, rid, head, params, offer):
        """A reservation followed, read again by the same call (the module's
        text)."""
        follow = self.file.follows[rid]
        answer, strings = self._call(rid, follow['version'], offer, head)
        if answer == NOTED:
            self.sender.drop(self._key(rid, follow))
            return self._send(rid, follow, head, params, offer, strings, True)
        if isinstance(answer, int) and answer != NONE:
            self.sender.drop(self._notice_key(rid, follow))
            if follow['ordered'] is None:
                follow = dict(follow, ordered=int(head.number))
                self.file.put(rid, follow)
            return self._send(rid, follow, head, params, offer, strings, False)
        self.sender.drop(self._key(rid, follow))
        self.sender.drop(self._notice_key(rid, follow))
        if answer == NONE or answer == GRACE:
            return None
        if answer == NOT_DUE and not self._placed(rid, follow)(head.number):
            self._once(f"not due {rid}", f"The broker answers the node's place on reservation {rid} "
                                         f"{shown(str(answer))} at block {head.number} with no order placed by another "
                                         f"sender: the node's place waits")
            return None
        if answer in (NOT_DUE, NOTHING):
            return self._end(rid, f"The broker answers the node's place on reservation {rid} {shown(str(answer))} at "
                                  f"block {head.number}: the node's place of it is not sent, and the node follows it "
                                  f"no more")
        return self._end(rid, f"The broker answers the node's place on reservation {rid} {shown(str(answer))}: the "
                              f"node follows it no more")

    def _send(self, rid, follow, head, params, offer, strings, notice):
        """The place that records the notice (`notice`) or the place of the
        order, from its first block, k of rankedOffers (the module's
        text)."""
        ranked = self._ranked(rid, head)
        if offer not in ranked:
            self._once(f"ranked {rid}", f"rankedOffers of reservation {rid} does not name the node's offer {offer}: "
                                        f"the node sends no place of it")
            return None
        grace, millis = int(params.brokerGraceSeconds), max(1, int(params.blockMillis))
        place = ranked.index(offer)
        start = (turn_block(follow['head'], grace, millis) if notice else follow['ordered']) + TURN_BLOCKS * place
        what = "its place that records the placement notice" if notice else "its place of the order"
        if head.number < start:
            self._once(f"turn {rid} {notice}", f"The node stands at place {place} of rankedOffers of reservation "
                                               f"{rid}: {what} goes from block {start}")
            return None
        key = self._notice_key(rid, follow) if notice else self._key(rid, follow)
        status = self.sender.status(key)
        held = status is not None and status.state in sends.HELD
        if not held:
            if notice and follow['notices'] >= sends.SENDS_OF_ONE_MAX:
                return self._end(rid, f"The node's places on reservation {rid} that record the broker's placement "
                                      f"notice were sent {follow['notices']} times; the node follows it no more")
            if not notice and follow['reverts'] >= sends.SENDS_OF_ONE_MAX:
                return self._end(rid, f"The node's place on reservation {rid} reverted {follow['reverts']} times; "
                                      f"the node follows it no more")
            _, refusal = request_cids((None,) + tuple(strings))
            kind, why = (placement.OUT, refusal) if refusal else self.trustedzone(strings[0]) or (None, None)
            if kind == placement.NOT_NOW:
                self._once(f"trustedzone {rid} {why}", f"Reservation {rid}: {why}; the node's place waits for it")
                return None
            if kind is not None:
                self.refused.add((rid, follow['version']))
                return self._end(rid, f"Reservation {rid}: its template's strings are not taken ({why})")
            state, what = self.content(strings)
            if state == placement.REFUSED:
                self.refused.add((rid, follow['version']))
                return self._end(rid, f"Reservation {rid}: {what}; the node follows it no more")
            if state == placement.NOT_NOW:
                self._once(f"content {rid} {what}", f"Reservation {rid}: {what}; the node's place waits")
                return None
            if state != placement.HELD:
                self._once(f"content {rid} {what}", f"Reservation {rid}: {lacking_text(what)[0]} fetched before the "
                                                    f"node's place")
                return None
        broker = self.client.contract_at('broker', self.broker)
        test = self._unnoticed(rid, offer, strings) if notice else self._placed(rid, follow)
        self.sender.want(key, broker.functions.place(rid, [offer], *strings), NOTICE if notice else KEEPER, test)
        if not held:
            which = "that records the broker's placement notice " if notice else ""
            self.logger.info(f"The node's place on reservation {rid} {which}is asked of the queue as {key} at block "
                             f"{head.number}, the node at place {place} of rankedOffers")
        return None

    def _placed(self, rid, follow):
        """The queue's test of the place of the order: reservationOf holds a
        successor placed or another current order than at the first
        sight."""
        def test(block):
            try:
                r = self.client.view('reservationOf', rid, block=block, at=self.broker)
            except ReadEnd:
                return None
            return bool(r.successorPlaced) or [bool(r.hasOrder), int(r.currentOrder)] != follow['current'] and \
                bool(r.hasOrder)
        return test

    def _unnoticed(self, rid, offer, strings):
        """The queue's test of the place that records the notice: the same
        call read by eth_call from the node answers 2^256 - 2 no more."""
        def test(block):
            try:
                answer = self.client.simulate('place', rid, [offer], *strings, sender=self.node, block=block,
                                              at=self.broker)
            except Refused:
                return True
            except ReadEnd:
                return None
            return int(answer) != NOTED
        return test

    def _settle(self):
        """The sends of the reservations followed looked at in the queue:
        one mined said once by its receipt's logs (the module's text), one
        that reverted counted once."""
        for rid, follow in list(self.file.follows.items()):
            for kind, key in ((KEEPER, self._key(rid, follow)), (NOTICE, self._notice_key(rid, follow))):
                status = self.sender.status(key)
                if status is None or status.tx_hash is None:
                    continue
                if status.state == sends.MINED and status.tx_hash not in self.told:
                    self.told.add(status.tx_hash)
                    if self._mined(rid, follow, kind, status):
                        break
                elif status.state == sends.REVERTED and status.tx_hash not in self.counted:
                    self.counted.add(status.tx_hash)
                    self.file.put(rid, dict(follow, **({'reverts': follow['reverts'] + 1} if kind == KEEPER
                                                       else {'notices': follow['notices'] + 1})))
                follow = self.file.follows[rid]

    def _mined(self, rid, follow, kind, status):
        """A send of the following of `rid` mined (`status`), said by its
        receipt's logs; whether the following ended."""
        where, why = mined_where(status), unread(status)
        counted = dict(follow, notices=follow['notices'] + 1)
        if why is not None:
            if kind == NOTICE:
                self.file.put(rid, counted)
            self.logger.info(f"The node's place on reservation {rid} is mined {where}: its order is not read ({why}); "
                             f"the broker's answer at the next look decides")
            return False
        order = placed_order(self.client, self.broker, self.node, status.receipt)
        credit = credit_text(self.client, self.broker, self.node, status)
        if order is not None:
            self._end(rid, f"The node's place on reservation {rid} is mined {where}: order {order} is placed on its "
                           f"offer; {credit}")
            return True
        if noticed(self.client, self.broker, rid, self.node, status.receipt):
            self.file.put(rid, dict(counted, noticed=int(status.block)))
            self.logger.info(f"The node's place on reservation {rid} is mined {where}: it recorded the broker's "
                             f"placement notice and placed no order; {credit}")
            return False
        if kind == NOTICE:
            self.file.put(rid, counted)
        self.logger.info(f"The node's place on reservation {rid} is mined {where}: it placed no order and recorded no "
                         f"placement notice ({credit}); the broker's answer at the next look decides")
        return False

    def _end(self, rid, text):
        follow = self.file.follows.get(rid)
        if follow is not None:
            self.sender.drop(self._key(rid, follow))
            self.sender.drop(self._notice_key(rid, follow))
        self.file.put(rid, None)
        self.ended.add(rid)
        self.logger.info(text)
        return None

    def _once(self, topic, text):
        if topic not in self.said:
            self.said.add(topic)
            self.logger.info(text)
