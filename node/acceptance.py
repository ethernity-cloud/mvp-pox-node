"""The node's acceptance of the hand-over of a reserved order
(pox-smart-contract-litvm ReservationNodes.sol acceptHandover,
withdrawAcceptance): the look for one (Acceptance.look), its record,
AcceptanceFile, node/<network>/acceptance.json, a file of the PoX, and its
ends, Acceptance.ended.

The look is made where <NETWORK>_FARM_ACCEPT is true, and only where
<NETWORK>_ACCEPT_RESERVED is true and the PoX names a broker (else said
once, nothing read but for a record that stands, which is looked after to
its end whatever they are): at each pass of the idle loop and with the minute's
tick of an order's run, at most once in LOOK_SECONDS, at one head at or past
the last send of the node to the broker mined in the process and the block
the record's acceptance stands from (Acceptance.head; a head below them is a
look that waits, the record as it stood). It reads
the HandoverRequested logs of the broker the PoX names over the blocks
after the last one read up to RPC_REPLICA_LAG_BLOCKS below the head, in
ranges of logs_chunk_blocks (a process's first look back from the head, a
range at a time, to the first block whose time is more than
farmClaimSeconds before the head's). An announcement is the node's where
the farm it records is the node's own (farmOf at the head), whatever
appointee it names, or where it names the node its appointee and its
announcing node (dproc) stands in <NETWORK>_APPOINT_ACCEPT (`appoint`, the
set broker.appointing_nodes answers); an appointment of the node by another
announcing node is passed over, said once an announcement. One that names
the node its appointee may be accepted at once, one of the node's farm from
appointeeClaimSeconds after the announcement (its block's time) where
another appointee is named, none past farmClaimSeconds. A
<NETWORK>_APPOINT_ACCEPT not of its form names no node and is said once at
ERROR, without its value, at the process's first look; one that names
nodes beside FARM_ACCEPT false is said once and nothing is read. One at a
time: while a record stands no other
is asked, and an announcement whose reservation names another acceptor, or
one the broker refused the node, is not asked for; one inside its claim whose
reservation names the node the acceptor while no record stands is recorded
as the node's acceptance, mined at the look's head
(Acceptance._taken_up). Before acceptHandover(order)
every read at one head, and no acceptance where one fails or gives no
answer: the node not paused in PoxMatching (nodeTermsOf) and no pause of it
in the queue, since its next announce alone ends a pause and none is sent
while an acceptance stands that can be withdrawn (standing.unpause_step),
the announcement read again at each look until then; the reservation ACTIVE
with a broker, its current order the announced one with its window and no
successor or acceptor; no reason to take no order and no leave; the node's
commitment open and not suspended, its exclusion from the reservation
passed; the window's template version
(reservationOf's templateVersion at the announcement's block, less one for
each TemplateSet log of the reservation in that block after the
announcement's, or, where the
RPC answers no read at that block, the current version where no
TemplateSet log of the reservation stands after the announcement's, else
the one below the lowest set after it), its strings held to the digest and,
each UTF-8 text, to the form of a request's strings, its trustedzone one the
node runs; the
reader's reservedOffer of the node's offer with the version's resources,
the announced order's GFLOPS (orderTerms) as the most and the keys of its
metadata1 (keysOf), fitting whatever status it answers beside it, where it
fits with no bound of GFLOPS alone the standing first replacing an
AVAILABLE offer by one that states that figure (standing.Accepting), not
while the node is paused; the
node's record in force past the projected time of toBlock; no order of the
process held (by the placement of any network) with its result deadline
unstated or after the successor's due moment; the bond of one offer; the
place read by eth_call from the node answering "not due", or, below the due
block while the PoX holds neither a result nor an outcome of the announced
order, 2^256 - 1 (the broker's _sync booked something else in the same
call), but where a pending order of the reservation ran on the node and
holds an outcome the broker fails its node for (_failed_pending);
remainingHours
at least the lesser of the version's orderHours plus 24 and the whole
hours, rounded up, from the due moment to the reservation's end. With them
passed the image the version's strings name and their stored challenge are
held (`content`): what of them is not is asked for and the acceptance waits
for it, one of them refused drops the announcement; while the node is kept
off the image (its securelock did not start, or its certified build is not
taken) the announcement is kept and looked at again, the offer not replaced
for it; while the free disk is short (`disk_short`) none is asked for and the
acceptance waits. A trustedzone of the
node's whose integration test is due or runs and has not failed stands
against the acceptance as the offer's GFLOPS do: the other reads are made,
nothing is accepted and no offer replaced before that test passed. The reads
are made and the two are asked for from the first
look that finds the announcement, another appointee's time, that of the
offer's replacement and that of the test included, and the
image tree of each announcement whose reads pass, the offer's GFLOPS and a
test that is due aside,
is in use (`awaited`) until
its claim is over, its reads fail or its acceptance stands. The acceptance is
asked of
the queue under acceptHandover:<order>, the record written first, its test
that reservationOf names the node the acceptor; one the broker refuses or
reverts ends the record and is not asked again: one refused for an acceptor
that stands (ALREADY_ACCEPTED), which may be the node itself, and one that
reverted, whose receipt gives no reason, is no hand-over refused to the node,
and is recorded as its acceptance at the first look inside the claim whose
head names the node the acceptor. One the queue lost, or
holds no more, unmined, is asked again inside its claim once the same reads
pass at a later head (_ask_again): it waits while the image or the challenge
is not held, the free disk is short, the node's offer is not read since its start or the
trustedzone's integration test is waited for as by an acceptance that
stands, and the record ends where the claim is over, the node leaves the network, a reason
to take no order stands (the slot on another network aside), the image or
the challenge is refused or one of those reads fails. Mined, the acceptance
stands as one fact of the process: no network places an order of its own
whose result deadline is after the due moment (placement_held), on another
network where others place on the node's offer it is a reason to take no
order (ELSEWHERE), and the standing holds the node's offer for it (its
listing ended, no announce, at most the predecessor's GFLOPS, no renewal or
replacement that cancels it, and no reason to take no order and no leave
that cancels it or pauses the node while the record stands). While the
claim is open (the head's time at most farmClaimSeconds past
the announcement, the head below the record's due block and no placement
notice of the placement on the node read) it is withdrawn once
(withdrawAcceptance under withdrawAcceptance:<order>, its test that the
node is the acceptor no more) where a reason to take no order arises (the
slot on another network aside), a leave is asked, the reads before the
send no longer pass (the node the acceptor aside, and a trustedzone of the
node's whose integration test is due or runs and has not failed since its
last pass, or has failed without judging the platform or the image, none of
its enclaves started, or the object store giving no answer at the end of its
wait, and nothing of the image refused, and is tried again
TEST_BEFORE_CLAIM_END_SECONDS or more before the claim's end, or runs again
up to RUNNING_TEST_BEFORE_CLAIM_END_SECONDS before it; and the reads
of the node's offer once the standing has read it
in the process), or the image or the challenge of the
version's metadata1 is refused (one that is not held withdraws none) or one
of its strings is no UTF-8 text, and asked again there while those reasons
stand where the queue holds the withdrawal no more or holds it lost and
reservationOf names the node the acceptor still, but not one the broker
refused or reverted (which the record keeps, WITHDRAW_REFUSED); once it is
closed the acceptance stands,
and a reason to take no order, the image, the challenge or a string refused
and a trustedzone whose integration test failed are said once at WARNING:
the broker
fails the node HANDOVER_NOT_SERVED, at or before the window's toBlock,
where it is not placed on more than three times brokerGraceSeconds and
their blocks after a placement notice of the placement on it, whatever its
own tests answer. From the acceptance on the image and the challenge are
judged and fetched at each look (`content`).

The record names the broker the acceptance was made on, the reservation,
the announced order, the window's blocks (fromBlock, toBlock) and its
template version, the block of its announcement and that block's time, the
successor's due block (fromBlock less the blocks of the broker's
handoverPrepSeconds, 0 where fromBlock is not above them) and its projected
time, the announced order's GFLOPS, the node's offer, the block of the
acceptance mined, or of the head the chain was first read to name the node
the acceptor at (None while it is not mined), the keys of its sends by their
kind, written before each is asked, the count of its places that
reverted, and the block of the newest placement notice of the placement on
the node read (`noticed`; a record without it names none). A process
started again reads it and takes the rest from the chain.

Its ends, read at one head of the broker the record names (no view of the
broker answers a window's acceptor or a node's standing acceptance): the
node's order of the reservation placed (reservationOf's successor placed,
or a current order other than the announced one, that is the node's); a
HandoverAcceptanceVoided log of the node's acceptance, or another acceptor or
none while the announced order is current, which is the node's own withdrawal
where the record names one the broker did not refuse; a NodeSwapped log of
the node on the announced order with HANDOVER_NOT_SERVED (the broker's
failure of the acceptor, a breach of its commitment, said at ERROR); at
the first head more than RPC_REPLICA_LAG_BLOCKS above the window's toBlock
with neither log read, the window passed with no order of the reservation
placed on the node (past toBlock the broker holds the node out of no other
reservation and its fail of HANDOVER_NOT_SERVED records nothing on the
node); while reservationOf names the announced order its current order, an
acceptor other than the node once the acceptance is mined; once it names it
no longer, every case but one: with no order current, the announced
order's result (orderResultAt answering a time; an order a verdict ended
answers the time 0) in a block from fromBlock to toBlock and
handoverOf(announced order) found, where the next placement is the
acceptor's still. The logs are read over the blocks after the last read,
from the block of the acceptance mined, up to RPC_REPLICA_LAG_BLOCKS below
the head, in ranges of logs_chunk_blocks, and up to the head where the
reservation shows an end, which a log explains or which is said as the
window closed with no hand-over to the node. Over the same ranges the
broker's OrderNoticed logs of the reservation and the announced order with
HANDOVER_NOT_SERVED are read, each a placement notice of the placement on
the node: the newest's block written into the record, each said once at
WARNING with its block, its sender and the earliest block of the broker's
failure of the node, its block and the blocks of three times
brokerGraceSeconds (the failure admitted from there, at or before toBlock,
once the block's time is more than three graces past the notice's, while
that notice stands and no order is placed on the node's offer, whatever
the node's own tests answer; past toBlock the same send voids the
acceptance). At the end the record is taken out and every send of it the
queue holds waiting is taken out (sends.Sender.drop)."""
import json
import logging
import threading
import time

from web3 import Web3

import placement
import standing
from constants import RPC_REPLICA_LAG_BLOCKS
from keeper_place import NONE, Strings, lacking_text
from matching_node import PAUSE_KEYS
from matching_rules import SLOT_ELSEWHERE
from pox_client import NotText, NotYet, ReadEnd, Refused
from sends import LOST, MINED, OUT, REFUSED, REVERTED, WAITING
from standing import WITHDRAW_REFUSED
from utils import block_ranges, request_cids, shown, write_beside

# HANDOVER_NOT_SERVED of IReservationBroker.FailureReason (its tenth name).
HANDOVER_NOT_SERVED = 9
# A reservation's state ACTIVE (IReservationBroker.State).
ACTIVE = 1
# The settlement outcomes of a pending order the broker books with no failure
# of its node: none yet, validated, reclaimed (ReservationKeepers.sol
# _outcomeSeen).
OUTCOMES_UNFAILED = (0, 1, 5)
ZERO_ADDRESS = '0x' + '00' * 20
# How often at most the look is made, in seconds; a figure of the agent's own.
LOOK_SECONDS = 60
# The kinds of the sends of an acceptance.
ACCEPT = 'acceptHandover'
WITHDRAW = 'withdrawAcceptance'
# The hand-overs the broker refused the node that the file keeps, the newest.
REFUSED_KEPT = 64
# Why no acceptance is asked while the standing keeps no offer of the node,
# between an offer's cancel and the add of the one that replaces it among
# others.
NO_OFFER = 'the node keeps no offer'
# Why a node paused in PoxMatching accepts no hand-over, and withdraws the
# acceptance it holds inside its claim: the broker places no order on a
# paused node (ReservationPlacements.sol _nodeTermsFault, "node paused"), and
# no announce is sent while an acceptance stands that can be withdrawn
# (standing.unpause_step).
PAUSED = 'the node is paused in PoxMatching until its next announce'
# How long before its claim's end the next try of an integration test whose
# failures judged nothing falls due at the latest for an acceptance that
# stands to wait for it, in seconds; a figure of the agent's own, for the
# fetch of a tree the node holds in part, the test and the block of a
# withdrawal.
TEST_BEFORE_CLAIM_END_SECONDS = 600
# How long before its claim's end an acceptance that stands waits for such a
# try that runs, in seconds; a figure of the agent's own, for one look and the
# blocks of a withdrawal.
RUNNING_TEST_BEFORE_CLAIM_END_SECONDS = 240
# The broker's refusal of an acceptance while another stands above it, the
# node's own among them (ReservationNodes.sol acceptHandover).
ALREADY_ACCEPTED = 'already accepted'
# The reason to take no order, on another network where others place on the
# node's offer, of an acceptance that stands.
ELSEWHERE = 'the node holds an acceptance of a hand-over on another network'
# The fields of a record, each an integer but the broker (an address), the
# offer, the block of the acceptance and the block of a placement notice (an
# integer or None, the last absent where none was read), the keys of its
# sends ({kind: key}) and, once the broker refused or reverted its
# withdrawal, WITHDRAW_REFUSED true.
INTEGER_FIELDS = ('reservation', 'order', 'fromBlock', 'toBlock', 'version', 'announced', 'announcedAt', 'dueBlock',
                  'dueAt', 'gflops', 'reverts')

# The process's orders and acceptances, one fact of the process for every
# network: the result deadline of the order each network's placement holds
# (None while it is not stated), the successor's due moment of each
# network's standing acceptance, and the announced order of each network whose
# hand-over waits for the node's offer to state its GFLOPS, with the
# time.monotonic() its claim ends at.
_lock = threading.Lock()
_orders = {}
_accepted = {}
_offer_awaited = {}


def hold_order(network):
    """The placement of `network` holds an order or a placement."""
    with _lock:
        _orders.setdefault(network, None)


def state_deadline(network, deadline):
    """The order `network` runs ends by its result deadline `deadline`."""
    with _lock:
        _orders[network] = int(deadline)


def free_order(network):
    with _lock:
        _orders.pop(network, None)


def orders_after(due):
    """The networks whose order held ends after the time `due`, or states
    no result deadline."""
    with _lock:
        return sorted(n for n, deadline in _orders.items() if deadline is None or deadline > int(due))


def stand(network, record):
    """The acceptance `record` of `network` stands as one fact of the
    process."""
    with _lock:
        _accepted[network] = int(record['dueAt'])


def take_up(network, path, pox):
    """The process's start, before any handle is built: the record the file
    `path` of the PoX `pox` holds stands for `network` (stand), as the
    network's own ticks have it from then on."""
    record = AcceptanceFile(path, pox).record
    if record is not None:
        stand(network, record)


def earliest_due():
    """The earliest successor's due moment of the process's standing
    acceptances, None for none."""
    with _lock:
        return min(_accepted.values()) if _accepted else None


def accepted_on(network):
    """Whether an acceptance of the node stands on `network`."""
    with _lock:
        return network in _accepted


def accepted_elsewhere(network):
    """Whether an acceptance of the node stands on another network than
    `network`."""
    with _lock:
        return any(n != network for n in _accepted)


def await_offer(network, order, seconds=0.0):
    """The hand-over of `order` on `network` waits for the node's offer to
    state the order's GFLOPS for `seconds` from now at the most, what is left
    of its claim; none of that network does where None."""
    with _lock:
        if order is None:
            _offer_awaited.pop(network, None)
        else:
            _offer_awaited[network] = (int(order), time.monotonic() + seconds)


def offer_awaited():
    """(network, order) of a hand-over of the process that waits for the
    node's offer (await_offer), its claim not over; None for none."""
    with _lock:
        now = time.monotonic()
        return next(((network, order) for network, (order, until) in _offer_awaited.items() if now < until), None)


def due_block(from_block, params):
    """The successor's due block of a window that opens at `from_block`
    under the broker's params() `params`: fromBlock less handoverPrepSeconds
    x 1000 / blockMillis floored (ReservationSlots.prepBlocks), 0 where
    fromBlock is not above them."""
    prep = int(params.handoverPrepSeconds) * 1000 // max(1, int(params.blockMillis))
    return int(from_block) - prep if int(from_block) > prep else 0


def of_form(record):
    """Whether `record` is a record of AcceptanceFile's form."""
    if not isinstance(record, dict) or not isinstance(record.get('broker'), str):
        return False
    if not Web3.is_address(record['broker']):
        return False
    if not all(type(record.get(name)) is int for name in INTEGER_FIELDS):
        return False
    if not all(record.get(name) is None or type(record.get(name)) is int for name in ('offer', 'accepted', 'noticed')):
        return False
    if record.get(WITHDRAW_REFUSED) not in (None, True):
        return False
    sends = record.get('sends')
    return isinstance(sends, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in sends.items())


class AcceptanceFile:
    """acceptance.json of the PoX `pox`: {pox, record, refused}, the record
    of the node's acceptance (None for none) and the hand-overs whose
    acceptance the broker refused the node, [[reservation, order]], the
    newest REFUSED_KEPT. An absent file, one that does not read and one of
    another PoX are a file of none, a record not of its form no record."""

    def __init__(self, path, pox):
        self.path = str(path)
        self.pox = str(pox).lower()
        self.record, self.refused = self._load()

    def _load(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                held = json.load(f)
            if str(held['pox']).lower() != self.pox:
                return None, []
            record = held.get('record')
            refused = [[int(rid), int(order)] for rid, order in held.get('refused', [])]
            return (dict(record) if of_form(record) else None), refused
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None, []

    def put(self, record):
        """Writes `record` as the node's acceptance (None: none)."""
        self.record = None if record is None else dict(record)
        self._write()

    def refuse(self, reservation, order):
        """Keeps the hand-over of `order` of `reservation` as one the broker
        refused the node."""
        self.refused = (self.refused + [[int(reservation), int(order)]])[-REFUSED_KEPT:]
        self._write()

    def _write(self):
        write_beside(self.path, json.dumps({'pox': self.pox, 'record': self.record, 'refused': self.refused}))

    def update(self, **values):
        """Writes `values` by their names into the record."""
        self.put(dict(self.record, **values))

    def name(self, kind, key):
        """Writes `key` as the key of the record's send of `kind`, before
        that send is asked."""
        self.update(sends=dict(self.record['sends'], **{kind: key}))


class Acceptance:
    """The acceptance of the node `node` on the network `network`: the
    reads of `client` (pox_client.PoxClient), the sends of `sender`
    (sends.Sender), its record `file` (AcceptanceFile), the network's
    logs_chunk_blocks `logs_chunk`, <NETWORK>_FARM_ACCEPT `farm_accept`,
    the announcing nodes whose appointment of the node it accepts `appoint`
    (broker.appointing_nodes of <NETWORK>_APPOINT_ACCEPT, in lower case;
    None for a value not of its form, which names none) and
    <NETWORK>_ACCEPT_RESERVED `accept_reserved`, `broker` the address of the
    broker the PoX names (None for none), `offer()` the offer the standing
    keeps (matching_node.Offer, None for none), `offer_read()` whether the
    standing has read it since it was built, `trustedzone(metadata1)` why
    the node does not run the trustedzone a metadata1 names, None where it
    runs it, `untested(metadata1)` what that trustedzone waits for where
    it is an integration test alone that has judged nothing: (False, 0.0) of
    one that is due or runs and has not failed, (True, the seconds until its
    next try, None while one runs) of one that failed before it judged the
    platform or the image, None where the node runs it or for anything else, and
    `content(strings)` the state of the image and the stored challenge a
    template's strings name: (placement.HELD, None) where the node holds
    both, (placement.REFUSED, which is refused and why),
    (placement.NOT_NOW, what keeps the node off the image now) or
    (placement.WANTED, those of 'image' and 'challenge' it does not hold),
    each asked for, and `disk_short()` why the free disk takes no further
    image, None where it does: while it is short no acceptance is sent, and
    one that stands is not withdrawn for it. `reading` is
    reservationOf of the last head ended read it at (None for none).
    `clock` is time.monotonic in the agent."""

    def __init__(self, node, client, sender, file, logger, logs_chunk, network='', farm_accept=False,
                 appoint=frozenset(), accept_reserved=False, broker=None, offer=lambda: None,
                 offer_read=lambda: True, trustedzone=lambda metadata1: None, untested=lambda metadata1: None,
                 content=lambda strings: (placement.HELD, None), disk_short=lambda: None, clock=time.monotonic):
        self.node = str(node).lower()
        self.client = client
        self.sender = sender
        self.file = file
        self.logger = logger
        self.logs_chunk = int(logs_chunk)
        self.network = network
        self.farm_accept = bool(farm_accept)
        self.appoint = appoint
        self.accept_reserved = bool(accept_reserved)
        self.broker = None if broker is None or str(broker).lower() == ZERO_ADDRESS else str(broker).lower()
        self.offer = offer
        self.offer_read = offer_read
        self.trustedzone = trustedzone
        self.untested = untested
        self.content = content
        self.disk_short = disk_short
        self.clock = clock
        self.strings = Strings(client)
        self.reading = None
        # The last block whose logs of the record's end were read, and the
        # record they were read for, in the process.
        self.logs_read = None
        # The look: its next time, the last block whose HandoverRequested
        # logs were read (None before the first look), the announcements
        # found that may be accepted ({(reservation, order): announcement}),
        # the GFLOPS the offer is replaced to for one of them ((reservation,
        # order, gflops), None for none), and the lines said.
        self.look_at = None
        self.read_to = None
        self.found = {}
        # Those of them an acceptance of this process was recorded for, and
        # those of `unasked`, until their claim is over: one whose record
        # ended and that the chain names the node the acceptor of is recorded
        # again (_taken_up).
        self.recorded = {}
        # The (reservation, order) the broker refused the node for an
        # acceptor that stands (ALREADY_ACCEPTED), and those whose acceptance
        # reverted: each is kept in `recorded`, in `found` no more.
        self.unasked = set()
        # The image tree of each of them whose reads before the send passed,
        # the offer's GFLOPS and a test that is due aside, at the last look
        # that made them, and of the one of `bound`, {(reservation, order):
        # tree}.
        self.awaited = {}
        self.bound = None
        await_offer(self.network, None)
        self.said = set()
        # Whether an acceptance, or an announcement the offer was narrowed
        # for, ended in the process: the offer states the word's GFLOPS
        # again (standing.Accepting with no GFLOPS).
        self.narrowed = False
        # The keys of the acceptance's and the withdrawal's sends this
        # process asked of the queue.
        self.wanted = set()

    @property
    def record(self):
        return self.file.record

    # ------------------------------------------------------------ the facts

    def facts(self):
        """What the acceptance asks of the node's standing
        (standing.Accepting): the GFLOPS of the announced order and its
        record, which stands, or the GFLOPS an announcement waits for the
        offer to state; None for neither."""
        record = self.record
        if record is not None:
            return standing.Accepting(record['gflops'], True, record)
        if self.bound is not None:
            return standing.Accepting(self.bound[2], False)
        return standing.Accepting(None, False) if self.narrowed else None

    # -------------------------------------------------------------- the sends

    def tick(self):
        """At each pass: the record's acceptance and withdrawal looked at in
        the queue (statuses alone): the acceptance mined recorded with its
        block, refused at its estimate or reverted ending the record (not
        asked again; one refused for an acceptor that stands or reverted,
        whose receipt gives no reason, is looked for on the chain to its
        claim's end, _taken_up); the withdrawal mined ending
        the record, one refused or reverted written into it
        (WITHDRAW_REFUSED), said then and not asked again."""
        record = self.record
        if record is None:
            return
        stand(self.network, record)
        what = f"the hand-over of order {record['order']} (reservation {record['reservation']})"
        key = record['sends'].get(ACCEPT)
        status = None if key is None or record['accepted'] is not None else self.sender.status(key)
        if status is not None and status.state == MINED:
            self.file.update(accepted=int(status.block))
            self.logger.info(f"The node's acceptance of {what} is mined in block {status.block}: its offer is held "
                             f"for the successor, due at block {record['dueBlock']}, and no order of the node's own "
                             f"ending after {standing.utc(record['dueAt'])} is placed meanwhile")
        elif status is not None and status.state in (REFUSED, REVERTED):
            text = (f"The node's acceptance of {what} reverted in block {status.block}; it is not asked again"
                    if status.state == REVERTED else
                    f"The broker refused the node's acceptance of {what} "
                    f"({shown(str(status.reason or status.state))}); it is not asked again")
            if status.state == REVERTED or status.reason == ALREADY_ACCEPTED:
                of = (record['reservation'], record['order'])
                self.unasked.add(of)
                if of in self.found:
                    self.recorded[of] = self.found.pop(of)
                text += (", and is recorded as the node's at the first look inside its claim that reads the node the "
                         "acceptor")
            else:
                self.file.refuse(record['reservation'], record['order'])
            self.end(text)
            return
        key = record['sends'].get(WITHDRAW)
        status = None if key is None else self.sender.status(key)
        if status is not None and status.state == MINED:
            self.file.refuse(record['reservation'], record['order'])
            self.end(f"The node's acceptance of {what} is withdrawn in block {status.block}: the node holds nothing "
                     f"for it")
        elif status is not None and status.state in (REFUSED, REVERTED) and not record.get(WITHDRAW_REFUSED):
            self.file.update(**{WITHDRAW_REFUSED: True})
            self.logger.info(f"The broker refused the node's withdrawal of its acceptance of {what} "
                             f"({shown(str(status.reason or status.state))}); the acceptance stands")

    # ------------------------------------------------------------- the look

    def look(self, holding=tuple, leaving=False):
        """The look of the module's text, at most once in LOOK_SECONDS,
        `holding()` the reasons the node takes no order and `leaving`
        whether it leaves the network. Where a setting or the PoX keeps the
        node from accepting, no announcement is read, and a record that
        stands is looked after to its end all the same. Returns what it
        did: None for no look, 'asked', 'taken up', 'withdrawn', 'held',
        'ended', 'wait' (a read gave no answer, or the head is below a send
        of the node's, each said once until a look is made) or 'none'."""
        if self.appoint is None and 'appoint form' not in self.said:
            self.said.add('appoint form')
            self.logger.error(f"{self._appoint_setting()} is not a list of addresses (0x and 40 hex digits, separated "
                              f"by commas): it names no node, and no appointment is accepted until it is corrected "
                              f"and the agent is started again")
        accepts = self.farm_accept and self.accept_reserved and self.broker is not None
        if not self.farm_accept and self.appoint:
            self._once('appoint farm', f"{self._appoint_setting()} names announcing nodes and FARM_ACCEPT is "
                                       f"false: the node accepts no hand-over and nothing is read for it")
        elif self.farm_accept and not accepts:
            self._once('setting', "FARM_ACCEPT is true, and the node accepts hand-overs only with ACCEPT_RESERVED "
                                  "true on a network whose PoX names a reservation broker: nothing is read for it")
        if not accepts and self.record is None:
            return None
        now = self.clock()
        if self.look_at is not None and now < self.look_at:
            return None
        self.look_at = now + LOOK_SECONDS
        self.tick()
        head, did = None, 'none'
        try:
            head = self.head()
            if accepts:
                params = self.client.view('params', block=head.number, at=self.broker)
                self._announcements(head, params)
            if self.record is not None:
                did = self._held(head, list(holding()), leaving)
            elif accepts:
                did = self._consider(head, params, list(holding()), leaving)
        except ReadEnd as e:
            if head is None and isinstance(e, NotYet):
                self._once('behind', f"The acceptance's look waits: the RPC's newest block is below the block the "
                                     f"acceptance or the node's last send to the broker stands in ({e})")
            else:
                self._once('read', f"The acceptance's look waits: a read gave no answer ({e})")
            return 'wait'
        self.said -= {'behind', 'read'}
        return did

    def head(self):
        """The newest pox_client.Header, at or past the last block a send of
        the node to the broker (the record's, else the one the PoX names) was
        mined in in this process and the block the record's acceptance
        stands from, which its file carries into another process:
        reservationOf at a block below either does not name the node the
        acceptor the chain holds it to be. pox_client.NotYet where the head
        is below them."""
        record = self.record
        mined = self.sender.last_mined(self.broker if record is None else record['broker'])
        floor = max(mined or 0, (0 if record is None else record['accepted']) or 0)
        return self.client.at_or_past(floor) if floor else self.client.header()

    def _appoint_setting(self):
        return f"{str(self.network).upper()}_APPOINT_ACCEPT"

    def _announcements(self, head, params):
        """The HandoverRequested logs after the last read up to
        RPC_REPLICA_LAG_BLOCKS below `head` (a first look back to the claim's
        time) that are the node's (of its farm, or naming it the appointee of
        an announcing node `appoint` holds), kept as announcements
        {reservation, order, fromBlock, toBlock, farm, appointed, block,
        index, time}; an appointment of the node by another announcing node
        said once; those past farmClaimSeconds, refused or of the node's own
        order dropped, one refused for an acceptor that stands or whose
        acceptance reverted (`unasked`) kept in `recorded`, one whose reads passed and whose claim is over
        said (`awaited`)."""
        last = head.number - RPC_REPLICA_LAG_BLOCKS
        farm = str(self.client.view('farmOf', self.node, block=head.number, at=self.broker)).lower()
        logs = []
        if self.read_to is None:
            floor, first = int(head.timestamp) - int(params.farmClaimSeconds), last + 1
            while first > 0:
                start = max(0, first - self.logs_chunk)
                logs += self.client.handovers_requested(start, first - 1)
                first = start
                if self.client.header(start).timestamp < floor:
                    break
        else:
            for start, stop in block_ranges(self.read_to + 1, last, self.logs_chunk):
                logs += self.client.handovers_requested(start, stop)
        self.read_to = max(last, self.read_to or 0)
        refused = {tuple(item) for item in self.file.refused}
        for args, block, index in logs:
            key = (int(args['id']), int(args['orderId']))
            appointed, of, dproc = str(args['appointed']).lower(), str(args['farm']).lower(), str(args['dproc']).lower()
            appointment = appointed == self.node and dproc != self.node
            mine = (of != ZERO_ADDRESS and of == farm) or (appointment and dproc in (self.appoint or ()))
            if not mine and appointment:
                setting = self._appoint_setting()
                self._once(f"appointed {key}", f"The hand-over of order {key[1]} (reservation {key[0]}) announced by "
                                               f"{dproc} appoints the node, and {setting} does not name {dproc}: it is "
                                               f"not accepted; the node accepts that node's appointments once its "
                                               f"address stands in {setting} and the agent is started again")
            if not mine or key in self.found or key in self.recorded or key in refused or dproc == self.node:
                continue
            kept = self.recorded if key in self.unasked else self.found
            kept[key] = {'reservation': key[0], 'order': key[1], 'fromBlock': int(args['fromBlock']),
                         'toBlock': int(args['toBlock']), 'farm': of, 'appointed': appointed, 'block': block,
                         'index': index, 'time': int(self.client.header(block).timestamp)}
        for key, a in list(self.found.items()):
            until = a['time'] + int(params.farmClaimSeconds)
            if int(head.timestamp) <= until and key not in refused:
                continue
            del self.found[key]
            if self.awaited.pop(key, None) is not None and key not in refused:
                self.logger.info(f"The hand-over of order {key[1]} (reservation {key[0]}) is not accepted: its claim "
                                 f"ended at {standing.utc(until)}")
        for key, a in list(self.recorded.items()):
            if int(head.timestamp) > a['time'] + int(params.farmClaimSeconds) or key in refused:
                del self.recorded[key]
                self.unasked.discard(key)
        if self.bound is not None and self.bound[:2] not in self.found:
            self.bound, self.narrowed = None, True
            await_offer(self.network, None)

    def _consider(self, head, params, holding, leaving):
        """With no record: an announcement whose acceptor the chain names the
        node is recorded first, whatever reason to take no order stands
        (_taken_up). Else the first announcement found whose claim admits
        the node, whose reads pass and whose image and challenge the node
        holds (_content_held) is accepted. The reads are made and the two
        asked for while another appointee's time runs too, and while the
        offer states more GFLOPS than the announced order or the trustedzone's
        integration test is due or runs (`untested`): the offer is
        replaced for it (`bound`) once that time is over and its GFLOPS alone
        stand against the acceptance. Each look decides whether that one
        waits for the offer (await_offer), for which no test or probe of the
        process runs: it does where its GFLOPS alone stand against it, and
        where the standing keeps no offer and no test of its trustedzone is
        due (between the offer's cancel and the add that replaces it), and not
        where anything else does, a reason to take no order or a leave among
        it. The image tree of
        each announcement whose reads pass, the offer's GFLOPS and a test
        that is due aside, is kept (`awaited`) until its claim is over or its
        reads fail, of the one the offer is replaced for until its claim is
        over."""
        if self._taken_up(head, params):
            return 'taken up'
        if not self.found:
            return 'none'
        if holding or leaving:
            await_offer(self.network, None)
            self._once('holding', f"No hand-over is accepted while the node "
                                  f"{'leaves this network' if leaving else 'holds: ' + '; '.join(holding)}")
            return 'none'
        self.said.discard('holding')
        t = int(head.timestamp)
        for key, a in sorted(self.found.items(), key=lambda item: (item[1]['block'], item[1]['index'])):
            waits = (a['appointed'] not in (ZERO_ADDRESS, self.node)
                     and t < a['time'] + int(params.appointeeClaimSeconds))
            why, drop, ready = self._checks(head, params, a)
            what = (f"The hand-over of order {a['order']} (reservation {a['reservation']}) is not accepted at block "
                    f"{head.number}")
            bound = self.bound is not None and self.bound[:2] == key
            until = a['time'] + int(params.farmClaimSeconds)
            if ready is None:
                if not bound:
                    self.awaited.pop(key, None)
                elif why == NO_OFFER:
                    await_offer(self.network, key[1], until - t)
                else:
                    await_offer(self.network, None)
                self._once(f"{key} {why}", f"{what}: {why}")
                if drop:
                    del self.found[key]
                continue
            held = self._content_held(key, a, ready, head, until)
            replaces = ready.get('replaces', False) and held is not None
            if bound and not replaces:
                await_offer(self.network, None)
            if held is None:
                continue
            if replaces and waits:
                why += " once the appointee's time is over"
            elif replaces:
                self.bound, self.narrowed = (*key, ready['gflops']), False
                await_offer(self.network, key[1], until - t)
            if why is not None:
                self._once(f"{key} {why}", f"{what}: {why}")
            elif held and not waits:
                self._accept(a, ready)
                return 'asked'
        return 'none'

    def _content_held(self, key, a, ready, head, until):
        """Whether the free disk takes the order's images (`disk_short`) and
        the image and the stored challenge the strings of the window's
        template version name are held (`content`), which an acceptance
        waits for: what is not held is asked for, where the disk is not
        short, and looked at again at the next look, until the claim's end
        `until`. None where the order cannot be taken at this look: one of
        them refused, which drops the announcement `a`, found as `key`, or
        the node kept off the image (NOT_NOW), which keeps it, since what
        keeps the node off can end inside the claim. Each said once."""
        strings = self.strings.of(self.broker, a['reservation'], ready['version'], head.number)
        self.awaited[key] = request_cids((None,) + tuple(strings))[0].tree
        said = f"The hand-over of order {a['order']} (reservation {a['reservation']}) is not accepted"
        short = self.disk_short()
        if short is not None:
            self._once(f"{key} disk", f"{said} at block {head.number}: {short}; it is accepted once the disk holds "
                                      f"that much, until its claim ends at {standing.utc(until)}")
            return False
        state, what = self.content(strings)
        if state == placement.HELD:
            return True
        if state == placement.REFUSED:
            del self.found[key], self.awaited[key]
            self._once(f"{key} content refused", f"{said}: {what}")
            return None
        if state == placement.NOT_NOW:
            self._once(f"{key} content {what}", f"{said} at block {head.number}: {what}; it is accepted once nothing "
                                                f"keeps the node off its image, until its claim ends at "
                                                f"{standing.utc(until)}")
            return None
        subject, pronoun, them = lacking_text(what)
        self._once(f"{key} content {what}", f"{said} at block {head.number}: {subject} not held yet; {pronoun} "
                                            f"fetched, and the hand-over is accepted once the node holds {them}, "
                                            f"until its claim ends at {standing.utc(until)}")
        return False

    def _version(self, a, head, broker):
        """The window's template version of the announcement `a`
        (the module's text), said once by the road it was read."""
        rid = a['reservation']
        try:
            version = int(self.client.view('reservationOf', rid, block=a['block'], at=broker).templateVersion)
        except ReadEnd:
            later = [int(args['version']) for args, block, index in self._set_after(a, head, broker)]
            if later:
                version, road = min(later) - 1, "the one below the lowest a TemplateSet log sets after the announcement"
            else:
                version = int(self.client.view('reservationOf', rid, block=head.number, at=broker).templateVersion)
                road = "the current one, no TemplateSet log standing after the announcement"
            road = f"the RPC answers no read at the announcement's block {a['block']}: {road}"
        else:
            # The read is of the state after the whole block: each version
            # set in it behind the announcement raised the figure by one.
            behind = [index for _, _, index in self.client.templates_set(rid, a['block'], a['block'], broker)
                      if index > a['index']]
            version -= len(behind)
            road = f"read at the announcement's block {a['block']}"
            if behind:
                road += f", less the {len(behind)} TemplateSet log(s) of that block after the announcement"
        self._once(f"version {rid} {a['order']}", f"The hand-over of order {a['order']} (reservation {rid}) is of "
                                                   f"template version {version} ({road})")
        return version

    def _set_after(self, a, head, broker):
        logs = []
        for start, stop in block_ranges(a['block'], head.number, self.logs_chunk):
            logs += [log for log in self.client.templates_set(a['reservation'], start, stop, broker)
                     if (log[1], log[2]) > (a['block'], a['index'])]
        return logs

    def _checks(self, head, params, a, accepted=False):
        """(why, drop, ready) of the reads before the acceptance of `a` at
        `head` (the module's text), the node's pause first (nodeTermsOf, or a
        pause of it the queue holds): `why` the first that fails (None where
        all pass), `drop` whether the announcement is asked for no more,
        `ready` {version, gflops, offer, dueBlock, dueAt} where all pass or
        where all but the trustedzone do, whose integration test is due or
        runs and has not failed (`untested`; `why` names it then),
        {version, gflops, replaces} where the node's AVAILABLE offer fits but
        for its GFLOPS, `replaces` where these alone stand against the
        acceptance and the offer is replaced for the announcement, None
        otherwise. Where the node is the acceptor (`accepted`) its acceptance
        is no failure, and neither is such a trustedzone; while the node's offer
        is not read (`offer_read`) none of the reads that need it is made and
        none of them fails. A read that gives no answer raises its
        pox_client.ReadEnd."""
        view, b, t, node = self.client.view, head.number, int(head.timestamp), self.node
        broker, rid, order = (self.record['broker'] if accepted else self.broker), a['reservation'], a['order']
        if self.sender.holds(PAUSE_KEYS) or view('nodeTermsOf', node, block=b).paused:
            return PAUSED, False, None
        r = view('reservationOf', rid, block=b, at=broker)
        if int(r.state) != ACTIVE or str(r.broker).lower() == ZERO_ADDRESS:
            return f"reservation {rid} is not ACTIVE with a broker", False, None
        if not (r.hasOrder and int(r.currentOrder) == order) or r.successorPlaced or not int(r.handoverToBlock):
            return f"the window of order {order} is closed or its successor placed", True, None
        acceptor = str(r.handoverAcceptedBy).lower()
        if acceptor != ZERO_ADDRESS and not (accepted and acceptor == node):
            return f"reservation {rid} names {r.handoverAcceptedBy} the acceptor", True, None
        commitment = view('commitmentOf', node, block=b, at=broker)
        if int(commitment.until) <= t or int(commitment.suspendedUntil) > t:
            return (f"the node's commitment runs until {commitment.until} and suspends it until "
                    f"{commitment.suspendedUntil}"), False, None
        if int(view('excludedUntil', rid, node, block=b, at=broker)) > t:
            return f"the node is excluded from reservation {rid}", False, None
        version = int(self.record['version']) if accepted else self._version(a, head, broker)
        try:
            strings = self.strings.of(broker, rid, version, b)
            _, refusal = request_cids((None,) + tuple(strings))
        except NotText as e:
            refusal = e.refusal
        if refusal:
            return f"the strings of template version {version} are refused: {refusal}", True, None
        why, due_test = self._not_run(strings[0]), None
        if why is not None:
            if not self._test_waited_for(strings[0], t, a['time'] + int(params.farmClaimSeconds), accepted):
                return why, False, None
            due_test = None if accepted else why
        offer = self.offer()
        if offer is None:
            if accepted and not self.offer_read():
                return None, False, None
            return due_test or NO_OFFER, False, None
        terms = view('templateVersionOf', rid, version, block=b, at=broker)
        gflops = int(view('orderTerms', order, block=b).gflops)
        keys = view('keysOf', strings[0], block=b)
        resources = tuple(terms.resources)
        fit = view('reservedOffer', int(offer.dp_request_id), resources, gflops, keys.trustedZoneKey, keys.imageKey,
                   block=b)
        if not fit.fits:
            loose = view('reservedOffer', int(offer.dp_request_id), resources, 0, keys.trustedZoneKey, keys.imageKey,
                         block=b)
            if loose.fits and offer.available and not accepted:
                why = due_test or (f"offer {offer.dp_request_id} states more than the {gflops} GFLOPS of order {order}: "
                                   f"it is replaced by one that states them")
                return why, False, {'version': version, 'gflops': gflops, 'replaces': due_test is None}
            return f"offer {offer.dp_request_id} does not fit the reservation's template version {version}", False, None
        millis = max(1, int(params.blockMillis))
        due = due_block(a['fromBlock'], params)
        due_at = standing.project_time(due, b, t, millis)
        record = view('recordOf', node, block=b)
        if not record.admitted or int(record.expiresAt) <= standing.project_time(a['toBlock'], b, t, millis):
            return f"the node's record ends at {record.expiresAt}, before the window's toBlock", False, None
        held = [n for n in orders_after(due_at) if not (accepted and n == self.network)]
        if held:
            return f"an order held on {', '.join(held)} ends after the successor's due moment", False, None
        if int(view('bondOf', node, block=b).amount) < int(view('endTerms', block=b).bondPerOffer):
            return "the node's bond is below one offer's", False, None
        try:
            answer = int(self.client.simulate('place', rid, [int(offer.dp_request_id)], *strings, sender=node, block=b,
                                              at=broker))
            if answer != NONE:
                why = "the placement is due already"
            elif b < due and self._unended(order, b):
                why = self._failed_pending(rid, b, broker)
            else:
                why = "the place answers no order"
        except Refused as e:
            why = None if e.reason == 'not due' else f"the place answers {shown(str(e.reason))}"
        if why is not None:
            return why, False, None
        hours = min(int(terms.orderHours) + 24, -(-(int(r.end) - due_at) // 3600))
        if int(view('remainingHours', rid, block=b, at=broker).hoursLeft) < hours:
            return f"reservation {rid} holds fewer than {hours} hours left", False, None
        return due_test, False, {'version': version, 'gflops': gflops, 'offer': int(offer.dp_request_id),
                                 'dueBlock': due, 'dueAt': due_at}

    def _not_run(self, metadata1):
        """Why the node does not run the trustedzone `metadata1` names, None
        where it does (`trustedzone`)."""
        refusal = self.trustedzone(metadata1)
        if refusal is None:
            return None
        return f"the node does not run its trustedzone ({refusal[1] if isinstance(refusal, tuple) else refusal})"

    def _test_waited_for(self, metadata1, t, until, accepted):
        """Whether the trustedzone `metadata1` names, which the node does not
        run, is waited for at the time `t` of a claim that ends at `until`:
        its integration test is due or runs and has not failed, or, where the
        node is the acceptor (`accepted`), failed without judging anything
        and is tried again TEST_BEFORE_CLAIM_END_SECONDS or more before the
        claim's end, or runs again and the claim has
        RUNNING_TEST_BEFORE_CLAIM_END_SECONDS or more left (`untested`)."""
        waits = self.untested(metadata1)
        if waits is None:
            return False
        failed, seconds = waits
        needed = (RUNNING_TEST_BEFORE_CLAIM_END_SECONDS if seconds is None
                  else TEST_BEFORE_CLAIM_END_SECONDS + seconds)
        return not failed or (accepted and t + needed <= until)

    def _unended(self, order, block):
        """Whether the PoX holds neither a result nor a settlement outcome of
        `order` at `block`. A place read by eth_call below the due block
        that applies a transition the broker had not booked yet (a pending
        order's outcome, an order's start) answers 2^256 - 1 in the place of
        "not due" (ReservationKeepers.sol _placeHop); of the transitions such
        a call applies, the announced order's own result or outcome alone
        changes its window."""
        return (not int(self.client.view('orderResultAt', order, block=block).at)
                and not int(self.client.view('settlementOutcome', order, block=block)))

    def _failed_pending(self, reservation, block, broker):
        """Why a place that answers no order while the broker at `broker` has
        a booking to make fails the node's acceptance all the same, None
        where it does not: a pending order of `reservation` (pendingOrdersOf
        at `block`) ran on the node and holds a settlement outcome the
        broker fails its node for when it books it
        (ReservationKeepers.sol _outcomeSeen: every one set but
        OUTCOMES_UNFAILED), which excludes the node from the reservation."""
        for order in self.client.view('pendingOrdersOf', reservation, block=block, at=broker):
            if str(self.client.view('_getOrder', int(order), block=block).dproc).lower() != self.node:
                continue
            outcome = int(self.client.view('settlementOutcome', int(order), block=block))
            if outcome not in OUTCOMES_UNFAILED:
                return (f"order {order} of the reservation ran on the node and holds outcome {outcome}, for which the "
                        f"broker excludes the node from it at its booking")
        return None

    def _accept(self, a, ready):
        """The record of `a` written, then acceptHandover asked of the queue."""
        record = self._recorded(a, ready, None)
        self._want(record, ACCEPT)
        self.logger.info(f"The node accepts the hand-over of order {a['order']} (reservation {a['reservation']}, "
                         f"blocks {a['fromBlock']} to {a['toBlock']}, announced in block {a['block']}): "
                         f"acceptHandover is asked of the queue as {record['sends'][ACCEPT]}; the successor falls due "
                         f"at block {ready['dueBlock']}")

    def _taken_up(self, head, params):
        """Whether an announcement inside its claim (`found`, or `recorded`
        before in this process) whose acceptor the chain names the node at
        `head`, a block of its window or before it with no successor placed,
        was recorded as the acceptance that stands from that head, no
        record standing: its file lost, its send mined after its record
        ended, or the block of the acceptance replaced. Its version, GFLOPS
        and due moment are read as an acceptance has them; the next look
        judges it as any that stands."""
        for a in sorted((*self.found.values(), *self.recorded.values()), key=lambda a: (a['block'], a['index'])):
            if head.number > a['toBlock']:
                continue
            r = self.client.view('reservationOf', a['reservation'], block=head.number, at=self.broker)
            if (str(r.handoverAcceptedBy).lower() != self.node or r.successorPlaced or not r.hasOrder
                    or int(r.currentOrder) != a['order']):
                continue
            offer, due = self.offer(), due_block(a['fromBlock'], params)
            terms = {'version': self._version(a, head, self.broker),
                     'gflops': int(self.client.view('orderTerms', a['order'], block=head.number).gflops),
                     'offer': None if offer is None else int(offer.dp_request_id), 'dueBlock': due,
                     'dueAt': standing.project_time(due, head.number, int(head.timestamp),
                                                    max(1, int(params.blockMillis)))}
            self._recorded(a, terms, int(head.number))
            self.logger.info(f"The chain names the node the acceptor of the hand-over of order {a['order']} "
                             f"(reservation {a['reservation']}, blocks {a['fromBlock']} to {a['toBlock']}) at block "
                             f"{head.number} and no record named it: it is recorded as the node's acceptance, the "
                             f"successor due at block {due}")
            return True
        return False

    def _recorded(self, a, terms, accepted):
        """The record of the node's acceptance of `a` under `terms` (_checks'
        `ready`), written: `accepted` the block it stands from, None while
        its send is not mined. It is the one the node holds; no announcement
        waits for the offer any more."""
        of = (a['reservation'], a['order'])
        record = {'broker': self.broker, 'reservation': a['reservation'], 'order': a['order'],
                  'fromBlock': a['fromBlock'], 'toBlock': a['toBlock'], 'version': terms['version'],
                  'announced': a['block'], 'announcedAt': a['time'], 'dueBlock': terms['dueBlock'],
                  'dueAt': terms['dueAt'], 'gflops': terms['gflops'], 'offer': terms['offer'], 'accepted': accepted,
                  'sends': {ACCEPT: f"{ACCEPT}:{a['order']}"}, 'reverts': 0}
        self.file.put(record)
        self.bound, self.narrowed = None, False
        await_offer(self.network, None)
        self.found.pop(of, None)
        self.awaited.pop(of, None)
        self.recorded[of] = a
        stand(self.network, record)
        return record

    def _want(self, record, kind):
        """The record's send of `kind` (ACCEPT, WITHDRAW) asked of the queue
        under the key the record names. One the queue holds that this process
        did not ask (one taken up from the queue's file) takes its call and
        its test from this ask and is sent no second time."""
        functions = self.client.contract_at('broker', record['broker']).functions
        call = (functions.acceptHandover if kind == ACCEPT else functions.withdrawAcceptance)(record['order'])
        self.wanted.add(record['sends'][kind])
        self.sender.want(record['sends'][kind], call, kind, self._acceptor_test(record, kind == ACCEPT))

    def _want_taken_up(self, record):
        """The record's acceptance and withdrawal that the queue holds waiting
        or out and this process did not ask yet asked of it (_want)."""
        for kind in (ACCEPT, WITHDRAW):
            key = record['sends'].get(kind)
            status = None if key is None or key in self.wanted else self.sender.status(key)
            if status is not None and status.state in (WAITING, OUT):
                self._want(record, kind)

    def _acceptor_test(self, record, accepts):
        """The queue's test of the acceptance (`accepts`) or of its
        withdrawal: whether reservationOf names the node the acceptor, or
        names it no more."""
        def test(block):
            try:
                r = self.client.view('reservationOf', record['reservation'], block=block, at=record['broker'])
            except ReadEnd:
                return None
            return (str(r.handoverAcceptedBy).lower() == self.node) == accepts
        return test

    def _held(self, head, holding, leaving):
        """With a record: its ends; its sends a process started again took up
        from the queue's file asked once (_want_taken_up); an acceptance whose
        send is lost or no more in the queue unmined judged anew and asked
        again (_ask_again); once mined, the image and
        the challenge judged and fetched, and while the claim is open the withdrawal where
        its reasons stand (the module's text), one the record names and the
        queue holds no more, or holds lost, asked again there (ended read
        reservationOf naming the node the acceptor at the same head); once it
        is closed the line of a reason, a content refused and a trustedzone
        whose test failed among them."""
        if self.ended(head) is not None:
            return 'ended'
        record = self.record
        self._want_taken_up(record)
        what = f"the hand-over of order {record['order']} (reservation {record['reservation']})"
        if record['accepted'] is None:
            status = self.sender.status(record['sends'][ACCEPT])
            if status is not None and status.state != LOST:
                return 'held'
            named = self._acceptor_test(record, True)(head.number)
            if named:
                self.file.update(accepted=int(head.number))
            elif named is not None:
                return self._ask_again(head, record, what, holding, leaving)
            return 'held'
        strings, state, refusal = self._content_of(record, head)
        reasons = [reason for reason in holding if reason != SLOT_ELSEWHERE]
        params = self.client.view('params', block=head.number, at=record['broker'])
        if standing.claim_closed(record, head, params):
            if state == placement.REFUSED:
                reasons.append(refusal)
            not_run = None if strings is None else self._not_run(strings[0])
            waits = None if not_run is None else self.untested(strings[0])
            if not_run is not None and (waits is None or waits[0]):
                reasons.append(not_run)
            if reasons:
                self._warn(f"The node holds its offer past the claim of {what}: {'; '.join(reasons)}; the broker "
                           f"fails the node HANDOVER_NOT_SERVED, a failure and a breach of its commitment, at or "
                           f"before the window's toBlock {record['toBlock']} where it is not placed on more than "
                           f"three times the broker's grace and their blocks after a placement notice of the "
                           f"placement on it, whatever its own tests answer")
            return 'held'
        named = WITHDRAW in record['sends']
        if named:
            status = self.sender.status(record['sends'][WITHDRAW])
            if record.get(WITHDRAW_REFUSED) or (status is not None and status.state != LOST):
                return 'held'
        why = self._against(head, params, record, reasons, leaving, state, refusal)[0]
        if why is None:
            return 'held'
        key = f"{WITHDRAW}:{record['order']}"
        self.file.name(WITHDRAW, key)
        self._want(self.record, WITHDRAW)
        again = " again, the one asked before not mined and no more in the queue" if named else ""
        self.logger.info(f"The node withdraws its acceptance of {what} inside the claim: {why}; withdrawAcceptance is "
                         f"asked of the queue as {key}{again}")
        return 'withdrawn'

    def _content_of(self, record, head):
        """(strings, state, refusal): the strings of the template version
        `record` names and what `content` answers of them, an image the node
        is kept off (NOT_NOW) refused to an acceptance that is asked or
        stands; (None, REFUSED, the refusal) where one of them is no UTF-8
        text."""
        try:
            strings = self.strings.of(record['broker'], record['reservation'], record['version'], head.number)
        except NotText as e:
            return None, placement.REFUSED, (f"the strings of template version {record['version']} are refused: "
                                             f"{e.refusal}")
        state, what = self.content(strings)
        if state == placement.NOT_NOW:
            return strings, placement.REFUSED, f"its image is refused ({what})"
        return strings, state, what

    def _ask_again(self, head, record, what, holding, leaving):
        """The acceptance of `record` (`what` names its hand-over), which the
        queue lost or holds no more and the chain does not hold, asked again
        where the reads before a first one pass at `head` inside its claim.
        Where a reason of a withdrawal stands (_against), or the claim is
        over, the record ends; while the image or the challenge is not held,
        the free disk is short, which one line says, the node's offer is not
        read or its trustedzone's test is waited for (_test_waited_for), the
        acceptance waits."""
        params = self.client.view('params', block=head.number, at=record['broker'])
        strings, state, refusal = self._content_of(record, head)
        if standing.claim_closed(record, head, params):
            why, ready = 'its claim is over', None
        else:
            reasons = [reason for reason in holding if reason != SLOT_ELSEWHERE]
            why, ready = self._against(head, params, record, reasons, leaving, state, refusal)
        if why is not None:
            self.end(f"The node's acceptance of {what} was not mined and is not asked again: {why}; the node holds "
                     f"nothing for it")
            return 'ended'
        short = self.disk_short()
        if short is not None:
            until = standing.utc(int(record['announcedAt']) + int(params.farmClaimSeconds))
            self._once(f"{record['reservation']} {record['order']} disk again",
                       f"The node's acceptance of {what} was not mined and waits to be asked again: {short}; it is "
                       f"asked once the disk holds that much, until the claim ends at {until}")
        elif state == placement.HELD and ready is not None and self.trustedzone(strings[0]) is None:
            self._want(record, ACCEPT)
        return 'held'

    def _against(self, head, params, record, reasons, leaving, state, refusal):
        """(why, ready) at `head` inside the claim of the hand-over `record`
        names: `why` what stands against the node's acceptance of it, a leave,
        a reason of `reasons` to take no order, its image or its challenge
        refused (`state` and `refusal`, of `content`) or a read before the
        send that fails (_checks), None where nothing does; `ready` as
        _checks answers it."""
        if leaving:
            return 'it leaves this network', None
        if reasons:
            return '; '.join(reasons), None
        if state == placement.REFUSED:
            return refusal, None
        announcement = dict(record, block=record['announced'], index=0, time=record['announcedAt'])
        why, _, ready = self._checks(head, params, announcement, accepted=True)
        return why, ready

    def _warn(self, text):
        if text not in self.said:
            self.said.add(text)
            self.logger.warning(text)

    def _once(self, topic, text):
        if topic not in self.said:
            self.said.add(topic)
            self.logger.info(text)

    def ended(self, head):
        """The record's end at `head` (pox_client.Header), its end said and
        the record taken out (end): 'served', 'failed', 'withdrawn' (the
        node's withdrawal the record names, its hand-over not accepted
        again), 'voided' or 'closed'
        by the reads of the module's text at that head; None where it
        stands. A read that gives no answer raises its
        pox_client.ReadEnd."""
        record = self.record
        broker, rid, order = record['broker'], record['reservation'], record['order']
        view = self.client.view
        r = view('reservationOf', rid, block=head.number, at=broker)
        self.reading = r
        what = f"the hand-over of order {order} (reservation {rid})"
        placed = (int(r.successorOrder) if r.successorPlaced
                  else int(r.currentOrder) if r.hasOrder and int(r.currentOrder) != order else None)
        if placed is not None and str(view('_getOrder', placed, block=head.number).dproc).lower() == self.node:
            self.end(f"The node's acceptance of {what} is served: order {placed} of the reservation is placed on "
                     f"the node's offer")
            return 'served'
        voided, swapped = self._logs(record, head.number - RPC_REPLICA_LAG_BLOCKS, head)
        if not voided and not swapped and head.number > record['toBlock'] + RPC_REPLICA_LAG_BLOCKS:
            self.end(f"The window of order {order} (reservation {rid}) passed its toBlock {record['toBlock']} with no "
                     f"order of the reservation placed on the node: the node holds nothing for it")
            return 'closed'
        current = r.hasOrder and int(r.currentOrder) == order
        stands = False
        if current:
            stands = record['accepted'] is None or str(r.handoverAcceptedBy).lower() == self.node
        elif not r.hasOrder:
            result = view('orderResultAt', order, block=head.number)
            landed = int(result.blockNumber) if int(result.at) else 0
            inside = landed and record['fromBlock'] <= landed <= record['toBlock']
            stands = bool(inside) and bool(view('handoverOf', order, block=head.number, at=broker).found)
        if stands and not voided and not swapped:
            return None
        if not voided and not swapped:
            voided, swapped = self._logs(record, head.number, head)
        if swapped:
            self.end(f"The broker failed the node's acceptance of {what} as HANDOVER_NOT_SERVED: a failure of the "
                     f"node and a breach of its commitment; the node holds nothing for it", logging.ERROR)
            return 'failed'
        withdrawn = WITHDRAW in record['sends'] and not record.get(WITHDRAW_REFUSED)
        if withdrawn and (voided or current):
            self.file.refuse(rid, order)
            self.end(f"The node's acceptance of {what} is withdrawn: the node holds nothing for it")
            return 'withdrawn'
        if voided:
            self.end(f"The node's acceptance of {what} is voided (HandoverAcceptanceVoided): the node holds "
                     f"nothing for it")
            return 'voided'
        self.end(f"The window of order {order} (reservation {rid}) closed with no hand-over to the node: the node "
                 f"holds nothing for it")
        return 'closed'

    def end(self, text, level=logging.INFO):
        """The record's end: each of its sends the queue holds waiting
        taken out, the record taken out, `text` said at `level`."""
        for key in self.record['sends'].values():
            self.sender.drop(key)
        self.file.put(None)
        with _lock:
            _accepted.pop(self.network, None)
        self.narrowed = True
        self.reading = None
        self.logs_read = None
        self.logger.log(level, text)

    def _logs(self, record, last, head):
        """(voided, swapped): whether a HandoverAcceptanceVoided log of the
        node's acceptance and a NodeSwapped log of the node on the announced
        order with HANDOVER_NOT_SERVED stand over the blocks after the last
        read up to `last`, from the block of the acceptance mined (none
        before it); the OrderNoticed logs of HANDOVER_NOT_SERVED of the
        announced order read over the same blocks (_noticed, at `head`)."""
        if record['accepted'] is None:
            return False, False
        key = (record['broker'], record['reservation'], record['order'], record['accepted'])
        if self.logs_read is None or self.logs_read[0] != key:
            self.logs_read = (key, int(record['accepted']) - 1)
        voided = swapped = False
        for first, stop in block_ranges(self.logs_read[1] + 1, last, self.logs_chunk):
            voided = voided or bool(self.client.acceptances_voided(key[1], key[2], self.node, first, stop, key[0]))
            swapped = swapped or any(int(log['reason']) == HANDOVER_NOT_SERVED for log in self.client.nodes_swapped(
                key[1], key[2], self.node, first, stop, key[0]))
            for args, block, _ in self.client.orders_noticed(key[1], key[2], first, stop, key[0]):
                if int(args['reason']) == HANDOVER_NOT_SERVED:
                    self._noticed(args, block, head)
            self.logs_read = (key, stop)
        return voided, swapped

    def _noticed(self, args, block, head):
        """A placement notice of the placement on the node in `block`
        (`args` of its OrderNoticed), read at `head`: its block written into
        the record where it is the newest, said once at WARNING with the
        earliest block of the broker's failure of the node."""
        record = self.record
        if record.get('noticed') is not None and int(block) <= record['noticed']:
            return
        params = self.client.view('params', block=head.number, at=record['broker'])
        self.file.update(noticed=int(block))
        grace, millis = int(params.brokerGraceSeconds), max(1, int(params.blockMillis))
        blocks = 3 * grace * 1000 // millis
        self.logger.warning(
            f"A placement notice of the placement on the node's acceptance of the hand-over of order "
            f"{record['order']} (reservation {record['reservation']}) was recorded in block {block} by "
            f"{str(args['keeper']).lower()}: the broker may fail the node HANDOVER_NOT_SERVED, a failure of the node and a breach "
            f"of its commitment, from block {int(block) + blocks} on ({blocks} blocks, three times the broker's grace "
            f"of {grace} s at {millis} ms a block, once that block's time is more than {3 * grace} s past the "
            f"notice's) at or before the window's toBlock {record['toBlock']}, while that notice stands and no order "
            f"is placed on the node's offer, whatever the node's own tests answer; past toBlock the same send voids "
            f"the acceptance and records nothing on the node. The node's place of the order is asked at each pass of "
            f"the idle loop while the broker answers it an order and the node holds an offer and no order of its own")
