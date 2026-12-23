"""The node's standing on a PoX 2.0 network: its bond, its record, its one
offer and the offer's listing in PoxMatching (pox-smart-contract-litvm
interfaces/IEthernityCloudV2.sol bond, bondOf, endTerms, addDPRequestV2,
offerOf, _cancelDPRequest; PoxMatchingNodes.sol announce).

decide is one function from what was read at one block (Reading) and what
the node holds beside the chain (Held) to at most one step, in this order:
while no parameter set is in force, the bond and the record alone; a ban,
under which the AVAILABLE offer is cancelled and nothing else is sent; a
leave (--leave, a request file the running agent answers), under which the
AVAILABLE offer is cancelled, a BOOKED one after its order and paused
before where others place on it, and nothing else is sent; the bond; the record, whose step is the record step's tick (record_step); the
one offer, a second AVAILABLE one cancelled and, with none, addDPRequestV2;
the renewal of the record from CU_REMEASURE_MARGIN_SECONDS before its end
or after a changed setting, with no order and no test running (setRecord
alone where the word the node states covers the offer, else the offer's
cancel, setRecord, the add and the announce, each on the state of the one
before; a BOOKED offer's after its order) and the offer replaced where the
templates PoxMatching registers are not its own; the tip of an AVAILABLE
offer that the tip the node computes (offer_tip) is more than its
TIP_KEEP_PERCENT percent from, changed once a slot at most: setOfferTip,
which ends the offer's listing, then the announce; the announce of the offer
where no period is open on it; the holds: where
others place on the offer (the set's claims, an offer that takes reserved
orders) a reason to take no order pauses its open period, or cancels it
where no listing is open. A step with nothing to send gives way to the
next. The heartbeat is matching_node's and waits for no step.

Standing.tick, one call of the handle's idle loop, reads the node's state
at a block at or past the node's last send to the PoX, to PoxMatching and
to the token mined (sends.Sends.last_mined) and at or past the block
standing.json names, decides, and asks the wallet's queue of sends for the
step's send, under a key the state it was decided on gives, so that a
process started again asks for the same send. While that send is waiting
or out it is the step: nothing else is decided until it is mined or
ended."""
import argparse
import json
import os
import threading
import time
from collections import namedtuple

import matching
import matching_node
import matching_rules as rules
import node_record
import sends
from constants import CU_REMEASURE_MARGIN_SECONDS
from offer_shape import OFFER_RESOURCE_MAX
from pox_client import ReadEnd
from utils import GFLOPS_PER_CU, write_beside

# The states of a DP request (offerOf's status).
AVAILABLE = 0
BOOKED = 1
CANCELED = 2
# The most tip in weis per CU-hour an offer states (addDPRequestV2: at most
# type(uint72).max).
TIP_MAX = 2**72 - 1
# How long after a look, or after a send of the standing ended, the next
# look is made, in seconds; a send mined is followed by a look at the next
# tick.
LOOK_SECONDS = 60
# The fields of addDPRequestV2's Resources, in the order of the struct; the
# first four each from 1 to OFFER_RESOURCE_MAX.
RESOURCE_FIELDS = ('cpu', 'memGB', 'storageGB', 'bandwidthMbps', 'enclaveGiB', 'epcUnits', 'gflops')
OFFER_FIELDS = node_record.OFFER_FIELDS
# The offers the node cancelled itself that standing.json keeps, the newest.
CANCELS_KEPT = 16
# A bond post after the node's first is a top-up, of at most one offer's
# bond: one after another only TOP_UP_SECONDS after the last one or once an
# order placed since was paid (settlementOutcome 1).
TOP_UP_SECONDS = 7 * 86400
# The orders read back from the node's last order (orderLinkOf) for one
# paid since the last post.
TOP_UP_ORDERS_READ = 32
# How often the line of a bond the wallet's tokens do not cover is said
# again, in seconds.
TOKENS_LINE_SECONDS = 600
# settlementOutcome's answer for an order a verdict paid.
OUTCOME_PAID = 1
# How often the template bits of the node's trustedzones are read again,
# in seconds, beside a new record version.
TEMPLATES_READ_SECONDS = 3600
# How often the --leave command reads its request file for the running
# agent's answer, and for how long, in seconds.
LEAVE_ANSWER_POLL_SECONDS = 1.0
LEAVE_ANSWER_SECONDS = 180

# What the node's state is at one block: the block's header
# (pox_client.Header), the parameter set in force at its time (None for
# none), recordOf, the standing offers it lists as (id, offerOf), bondOf,
# endTerms, balanceOfLedger, the token's allowance of the PoX and balance
# (None where the bond is held), nodeStanding, the node's current period
# (matching.Period, None for none), ordersOfNode, and whether an order of
# the node placed at or after its last top-up was paid (None where the bond
# is held or no top-up stands).
Reading = namedtuple('Reading', 'head params record offers bond terms ledger allowance tokens standing period orders '
                                'paid')
# What the node holds beside the chain for a decision: the id of the offer
# it holds (standing.json, None for none), the record and templates under
# which a cancel of its offer for a reason of the validators holds it back
# ((version, digest, templates), None for none), the template bits of the
# trustedzones the node runs that PoxMatching registers, what its offer's
# tip is computed from (TipFacts), the reasons it takes no order
# (matching_node hold_reasons), under
# which an offer others place on is held (hold_step) and none is added
# while the set in force serves by claims, whether it posts a bond
# (<NETWORK>_POST_BOND), its bond posts ([time, amount], standing.json), and
# for a renewal: whether one is due (renewal_due), whether no order and no
# test runs, the word the node states now (None for none) and the record
# version whose renewal cancelled its offer (standing.json, None for none);
# whether the node leaves the network (--leave); <NETWORK>_TIP_KEEP_PERCENT,
# the slot of the node's last tip change (standing.json, None for none) and
# the slot of the reading.
Held = namedtuple('Held', 'offer refused templates tip holding post_bond posts due free stated renewing leaving '
                          'keep tip_slot slot',
                  defaults=(False, True, None, None, False, 10, None, None))
# What the tip of an offer is computed from (offer_tip): the operator's tip
# in token weis per CU-hour (<NETWORK>_TIP_PER_CU_HOUR_WEI), the gas of the
# node's placement (gas_profile.GasProfile), and the reader's quote() of the
# average gas price in weis and of the token weis per 1e18 weis of the gas
# token.
TipFacts = namedtuple('TipFacts', 'configured gas avg_gas_price_wei token_per_pol')


def offer_tip(facts, gflops):
    """The tip in token weis per CU-hour of an offer of `gflops` GFLOPS (0:
    one CU) from `facts` (TipFacts): the operator's tip and the gas of the
    node's placement at the average gas price, converted to the token and
    spread over one CU-hour of the offer (`gflops` / GFLOPS_PER_CU CU),
    rounded up; at most TIP_MAX."""
    gflops = int(gflops) or GFLOPS_PER_CU
    numerator = int(facts.gas) * int(facts.avg_gas_price_wei) * int(facts.token_per_pol) * GFLOPS_PER_CU
    denominator = 10**18 * gflops
    return min(int(facts.configured) + (numerator + denominator - 1) // denominator, TIP_MAX)


def tip_moved(stated, computed, keep_percent):
    """Whether the tip `computed` is more than `keep_percent` percent from
    the tip `stated` an offer states (any change of a tip of 0)."""
    return abs(int(computed) - int(stated)) * 100 > int(keep_percent) * int(stated)
# A step: its kind ('cancel', 'approve', 'bond', 'record', 'add', 'tip',
# 'announce', 'pause', 'renew': the cancel of the offer a renewal's word
# does not cover) and its arguments.
Step = namedtuple('Step', 'kind args')
# A line a decision says: its topic and its text, said where the text is
# not the topic's last, and again every `every` seconds where that is set.
Line = namedtuple('Line', 'topic text every', defaults=(None,))


def in_force(record, t):
    """Whether recordOf's answer `record` is admitted and unexpired at time
    `t`."""
    return bool(record.admitted) and int(record.expiresAt) > int(t)


def bond_needed(terms, offers):
    """The bond the node's standing offers and the one it adds need: the
    end terms' bond per offer for each, at least one."""
    return int(terms.bondPerOffer) * max(1, len(offers))


def kept_offer(offers, held):
    """The offer of `offers` ((id, offerOf), recordOf's order) the node
    keeps: the one it holds where it is listed, else the first BOOKED, else
    the first; None for none."""
    ids = [i for i, _ in offers]
    if held is not None and int(held) in ids:
        return next(o for o in offers if o[0] == int(held))
    booked = [o for o in offers if int(o[1].status) == BOOKED]
    return booked[0] if booked else (offers[0] if offers else None)


def offer_resources(word):
    """addDPRequestV2's Resources of an offer inside the record word `word`:
    the word's fields, the cores, memory, storage and bandwidth each at most
    OFFER_RESOURCE_MAX."""
    fields = node_record.fields_of(word)
    return {name: min(OFFER_RESOURCE_MAX, fields[name]) if name in OFFER_FIELDS else fields[name]
            for name in RESOURCE_FIELDS}


def period_open_on(period, offer_id):
    """Whether `period` (matching.Period, None for none) is open on the
    offer `offer_id`."""
    return period is not None and int(period.to) == 0 and int(period.dp_request_id) == int(offer_id)


def decide(r, held):
    """(Step or None, [Line]) of the Reading `r` and the Held `held`."""
    lines = []
    t = int(r.head.timestamp)
    if r.params is not None and rules.banned(t, r.standing.bannedUntil):
        lines.append(Line('ban', f"The node is banned until {r.standing.bannedUntil}: its AVAILABLE offer is "
                                 f"cancelled and nothing else is sent until then"))
        for offer_id, offer in r.offers:
            if int(offer.status) == AVAILABLE:
                return Step('cancel', (offer_id,)), lines
        return None, lines
    if held.leaving:
        return leave_step(r, held, lines), lines
    step, stop = bond_step(r, held, lines)
    if step is not None or stop:
        return step, lines
    if not in_force(r.record, t):
        return Step('record', ()), lines
    if r.params is None:
        lines.append(Line('set', "No parameter set of PoxMatching is in force: the node holds its bond and its "
                                 "record, and makes no offer and no announce until one is"))
        return None, lines
    if r.params.claims:
        lines.append(Line('claims', "The parameter set in force serves its requests by claims, which this agent "
                                    "sends none of: the node takes no order on this network"))
    kept = kept_offer(r.offers, held.offer)
    for offer_id, offer in r.offers:
        if kept is not None and offer_id != kept[0] and int(offer.status) == AVAILABLE:
            lines.append(Line('second', f"The node holds offer {kept[0]}: its second AVAILABLE offer {offer_id} is "
                                        f"cancelled"))
            return Step('cancel', (offer_id,)), lines
    if kept is None:
        if held.renewing is not None and int(r.record.version) <= int(held.renewing):
            lines.append(Line('renewal', f"No offer is added until a record version after {held.renewing} is in "
                                         f"force"))
            return None, lines
        if held.holding and r.params.claims:
            lines.append(Line('add', f"No offer is added while the node holds it: {'; '.join(held.holding)}"))
            return None, lines
        return add_step(r, held, lines), lines
    step = renewal_step(r, held, kept, lines)
    if step is not None:
        return step, lines
    offer_id, offer = kept
    if held.holding and others_place(r, offer):
        return hold_step(r, held, kept, lines), lines
    step = tip_step(held, kept, lines)
    if step is not None:
        return step, lines
    if int(offer.status) == AVAILABLE and not period_open_on(r.period, offer_id):
        paused = r.period is not None and int(r.period.end_reason) == matching.END_PAUSED
        paused_at = int(r.period.to) if paused else None
        if paused_at is not None and t < paused_at + int(r.params.minPauseSeconds):
            lines.append(Line('announce', f"Offer {offer_id} is announced once {r.params.minPauseSeconds} s have "
                                          f"passed since the pause at {paused_at}"))
            return None, lines
        return Step('announce', (offer_id,)), lines
    return None, lines


def tip_step(held, kept, lines):
    """setOfferTip of the AVAILABLE offer `kept` ((id, offerOf)) at the tip
    the node computes for its GFLOPS (offer_tip) where that is more than
    held.keep percent from the offer's tip (tip_moved) and the node changed
    no tip in the reading's slot; where it changed one, said, None until the
    next slot; None for a BOOKED offer and a tip that moved less."""
    offer_id, offer = kept
    if int(offer.status) != AVAILABLE:
        return None
    stated = int(offer.tipPerCuHourWei)
    tip = offer_tip(held.tip, node_record.fields_of(int(offer.resources))['gflops'])
    if not tip_moved(stated, tip, held.keep):
        return None
    if held.tip_slot is not None and held.slot is not None and int(held.tip_slot) == int(held.slot):
        lines.append(Line('tip', f"Offer {offer_id} keeps its tip {stated} until the next slot: the node computes "
                                 f"{tip}, and it changed its tip in this slot"))
        return None
    lines.append(Line('tip', f"Offer {offer_id} states the tip {stated} and the node computes {tip}, more than "
                             f"{held.keep} % from it: setOfferTip, then announce"))
    return Step('tip', (offer_id, tip))


def leave_step(r, held, lines):
    """The leave's step (--leave): an AVAILABLE offer cancelled; a BOOKED
    one, where others place on it, its open period paused, and cancelled
    once its order ends; nothing else is sent (the heartbeat goes on while
    an offer stands)."""
    lines.append(Line('leave', f"The node leaves this network: it takes no order, its AVAILABLE offer is "
                               f"cancelled, a BOOKED one after its order, its heartbeats go on until then, and its "
                               f"bond of {r.bond.amount} stays posted"))
    for offer_id, offer in r.offers:
        if int(offer.status) == AVAILABLE:
            return Step('cancel', (offer_id,))
    for offer_id, offer in r.offers:
        if r.params is not None and others_place(r, offer) and period_open_on(r.period, offer_id):
            return Step('pause', (int(r.period.ordinal),))
    return None


def renewal_due(r, changed, renewing):
    """Whether the record's renewal is due at the reading `r`: the record in
    force with CU_REMEASURE_MARGIN_SECONDS or less left, a setting its word
    is made of changed since it was first read in force (`changed`), or a
    renewal under way (`renewing`, the version whose renewal cancelled the
    offer)."""
    t = int(r.head.timestamp)
    if renewing is not None:
        return True
    return in_force(r.record, t) and (int(r.record.expiresAt) - t <= CU_REMEASURE_MARGIN_SECONDS or bool(changed))


def renewal_step(r, held, kept, lines):
    """The step of a renewal or a replacement of the offer `kept` ((id,
    offerOf)), with no order and no test running: where the word the node
    states does not cover the offer, its cancel ('renew', the record set and
    the offer added and announced after it, each on the state of the one
    before), a BOOKED one after its order; where the templates PoxMatching
    registers of the node's trustedzones are not the offer's, its cancel,
    then the add and the announce. None where neither stands (said where
    the renewal waits)."""
    offer_id, offer = kept
    available = int(offer.status) == AVAILABLE
    if held.due and not held.free:
        lines.append(Line('renewal', f"The renewal of record version {r.record.version} waits until no order and "
                                     f"no test runs"))
        return None
    if not held.free:
        return None
    if held.due and held.stated is not None and not node_record.covers_together(held.stated, [offer.resources]):
        if available:
            lines.append(Line('renewal', f"Record version {r.record.version} is renewed: the word the node states "
                                         f"does not cover offer {offer_id}, which is cancelled; the record is set, "
                                         f"the offer added and announced, each in turn"))
            return Step('renew', (offer_id,))
        lines.append(Line('renewal', f"Record version {r.record.version} is renewed after the order of offer "
                                     f"{offer_id}"))
        return None
    if available and held.templates and int(offer.templates) != int(held.templates):
        lines.append(Line('replace', f"Offer {offer_id} serves templates {offer.templates} and PoxMatching registers "
                                     f"{held.templates} of the node's trustedzones: it is cancelled, added and "
                                     f"announced again"))
        return Step('cancel', (offer_id,))
    return None


def others_place(r, offer):
    """Whether others than the node place orders on its offer `offer`
    (offerOf's answer): the parameter set in force serves its requests by
    claims, or the offer takes reserved orders."""
    return bool(r.params.claims) or bool(offer.acceptsReservedOrders)


def hold_step(r, held, kept, lines):
    """The hold of the offer `kept` ((id, offerOf)) others place on, said:
    the pause of the period open on it, else its cancel where it is
    AVAILABLE, no listing being open; None where neither stands."""
    offer_id, offer = kept
    lines.append(Line('hold', f"The node holds offer {offer_id}: {'; '.join(held.holding)}"))
    if period_open_on(r.period, offer_id):
        return Step('pause', (int(r.period.ordinal),))
    if int(offer.status) == AVAILABLE:
        return Step('cancel', (offer_id,))
    return None


def top_up_held_back(r, held):
    """Whether a top-up waits: a top-up stands (a post after the first of
    held.posts), the last one less than TOP_UP_SECONDS before the reading's
    time, and no order placed since was paid (r.paid)."""
    if len(held.posts) < 2:
        return False
    return int(r.head.timestamp) - int(held.posts[-1][0]) < TOP_UP_SECONDS and not r.paid


def bond_step(r, held, lines):
    """(step, stop) of the bond, where the bonded amount is below
    bond_needed (None and False where it is held): with POST_BOND false
    nothing, said, and no later step; a top-up held back
    (top_up_held_back) said and the AVAILABLE offer cancelled, no later
    step; else the token's approve of the PoX for what the ledger balance
    does not cover of what lacks, a top-up at most one offer's bond, while
    the allowance is below it, said every TOKENS_LINE_SECONDS where the
    wallet's tokens do not cover it and the next step given way to; else
    bond of what lacks."""
    needed = bond_needed(r.terms, r.offers)
    lacking = needed - int(r.bond.amount)
    if lacking <= 0:
        return None, False
    if not held.post_bond:
        lines.append(Line('bond', f"The bond holds {r.bond.amount}, below the {needed} its offer needs, and "
                                  f"POST_BOND is false: no bond is posted and the node serves nothing on this "
                                  f"network"))
        return None, True
    if top_up_held_back(r, held):
        until = int(held.posts[-1][0]) + TOP_UP_SECONDS
        lines.append(Line('bond', f"The bond holds {r.bond.amount}, below the {needed} its offer needs: the node "
                                  f"tops it up once in {TOP_UP_SECONDS} s without an order paid between, and "
                                  f"posted last at {held.posts[-1][0]}; it takes its offer back and posts again "
                                  f"from {until} or after an order paid"))
        for offer_id, offer in r.offers:
            if int(offer.status) == AVAILABLE:
                return Step('cancel', (offer_id,)), True
        return None, True
    if held.posts:
        lacking = min(lacking, int(r.terms.bondPerOffer))
    cover = max(0, lacking - int(r.ledger))
    if cover > 0 and int(r.allowance) < cover:
        if int(r.tokens) < cover:
            lines.append(Line('tokens', f"The bond lacks {lacking}: the ledger balance covers {lacking - cover} and "
                                        f"the wallet holds {r.tokens} of the token, {cover - int(r.tokens)} fewer "
                                        f"than the rest", TOKENS_LINE_SECONDS))
            return None, False
        return Step('approve', (cover,)), False
    return Step('bond', (lacking,)), False


def add_step(r, held, lines):
    """addDPRequestV2 of the offer of the record in force at the tip the node
    computes for the word's GFLOPS (offer_tip), or None (said):
    the record's word with a field of OFFER_FIELDS at 0 carries none; the
    bond of one offer not held, no template of the record's trustedzones
    registered, and a cancel of the validators under the same record and
    templates add none."""
    resources = offer_resources(r.record.word)
    empty = [name for name in OFFER_FIELDS if resources[name] < 1]
    if empty:
        lines.append(Line('add', f"No offer is added: the record's word states 0 for {', '.join(empty)}"))
        return None
    if int(r.bond.amount) < int(r.terms.bondPerOffer):
        lines.append(Line('add', f"No offer is added: the bond holds {r.bond.amount}, below the bond of one offer "
                                 f"{r.terms.bondPerOffer}"))
        return None
    if not held.templates:
        lines.append(Line('add', "No offer is added: PoxMatching registers none of the record's trustedzones"))
        return None
    if held.refused is not None and tuple(held.refused) == (int(r.record.version), bytes(r.record.digest).hex(),
                                                              int(held.templates)):
        lines.append(Line('add', f"No offer is added under record version {r.record.version} and templates "
                                 f"{held.templates}: the validators cancelled the node's offer under them"))
        return None
    return Step('add', (resources, offer_tip(held.tip, resources['gflops']), int(held.templates)))


class StandingFile:
    """standing.json of the PoX `pox`: {pox, offer, adds, posts, cancels,
    refused, block, renewing, settings, tips, tipSlot}: the id of the offer
    the node holds (None for none), how many adds of the node were mined,
    its bond posts mined ([time, amount], the time of the block the post was
    decided at), the offers it cancelled itself, the (version, digest,
    templates) a cancel of the validators holds back (None for none), the
    newest block of a mined send of the standing, the record version whose
    renewal cancelled the offer (None for none), [version, settings]: the
    settings a record's word is made of as they stood when that version was
    first read in force, how many tip changes of the node were mined and the
    slot of the reading the last was decided at (None for none). An absent
    file, one that does not read or one of another PoX is a file of none."""

    FIELDS = {'offer': None, 'adds': 0, 'posts': [], 'cancels': [], 'refused': None, 'block': 0, 'renewing': None,
              'settings': None, 'tips': 0, 'tipSlot': None}

    def __init__(self, path, pox):
        self.path = str(path)
        self.pox = str(pox).lower()
        self.state = self._load()

    def _load(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                held = json.load(f)
            if str(held['pox']).lower() != self.pox:
                raise ValueError('another PoX')
            return {name: held.get(name, default) for name, default in self.FIELDS.items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {name: (list(default) if isinstance(default, list) else default)
                    for name, default in self.FIELDS.items()}

    def __getitem__(self, name):
        return self.state[name]

    def update(self, **values):
        self.state.update(values)
        write_beside(self.path, json.dumps(dict(self.state, pox=self.pox)))


# A send of the standing the tick asked for: its step, its key and the
# reading it was decided on.
Out = namedtuple('Out', 'step key reading')


class Standing:
    """The standing of the node `node` on one network: the PoX `pox` (a web3
    contract under the PoX's ABI), the token `token` (under the token's
    ABI), the reads of `client` (pox_client.PoxClient), the sends of
    `sender` (sends.Sender), the node's standing in PoxMatching `matching`
    (matching_node.MatchingNode, whose parameter sets the idle loop reads),
    the record step's tick `record_tick`, standing.json `file`
    (StandingFile), `names()` the trustedzones the node runs, `tip()` what
    its offer's tip is computed from (TipFacts, read at each look; a read
    that fails raises), `keep_percent` <NETWORK>_TIP_KEEP_PERCENT and
    `post_bond` <NETWORK>_POST_BOND; for a renewal
    `stated(t)` the word the node states at time `t` (None for none),
    `busy()` whether a task runs (an order or a test) and `settings()` the
    settings a record's word is made of; `leave_file` the network's
    leave.json (leave_path). `clock` is time.monotonic in the agent."""

    def __init__(self, node, pox, token, client, sender, matching, record_tick, file, names, tip, logger,
                 clock=time.monotonic, post_bond=True, stated=None, busy=lambda: False, settings=tuple,
                 leave_file=None, keep_percent=10):
        self.node = str(node).lower()
        self.pox = pox
        self.token = token
        self.client = client
        self.sender = sender
        self.matching = matching
        self.record_tick = record_tick
        self.file = file
        self.names = names
        self.tip = tip
        self.keep_percent = int(keep_percent)
        self.post_bond = bool(post_bond)
        self.stated = stated
        self.busy = busy
        self.settings = settings
        self.leave_file = None if leave_file is None else str(leave_file)
        self.logger = logger
        self.clock = clock
        self.out = None
        self.look_at = None
        self.said = {}
        self.templates = None
        self.offer = None
        self.holding = ()
        # The offer whose announce is the last decision's step
        # (matching_node.Offer), which the heartbeat announces as the slot's
        # heartbeat in the place of a beat; None for none. Whether the last
        # decision holds the offer (hold_step).
        self.announcing = None
        self.pause_held = False

    # ------------------------------------------------------------- a tick

    def tick(self, holding=()):
        """One call of the idle loop, `holding` the reasons the node takes
        no order: the send still out is looked at ('sent' while it is
        waiting or out); else, at its time, a look: the reading (read), its
        step (decide) and the step's send asked for, or the record step's
        tick, which a record in force whose renewal is due also gets with no
        order and no test running, asked to renew where a setting changed or
        the offer was cancelled for it. Returns the step's kind, 'sent',
        'idle' or 'wait' (a read failed, said)."""
        self.holding = tuple(holding)
        now = self.clock()
        if self.out is not None:
            status = self.sender.status(self.out.key)
            if status is not None and status.state in (sends.WAITING, sends.OUT):
                return 'sent'
            out, self.out = self.out, None
            if status is not None and status.state == sends.MINED:
                self._mined(out, status)
            else:
                self.look_at = now + LOOK_SECONDS
                self._say('send', f"The standing's send {out.key} ended "
                                  f"{status.state if status is not None else 'unknown'}"
                                  f"{f' ({status.reason})' if status is not None and status.reason else ''}; "
                                  f"the state is read again in {LOOK_SECONDS} s")
                return 'idle'
        elif self.look_at is not None and now < self.look_at:
            return 'idle'
        self.look_at = now + LOOK_SECONDS
        try:
            reading = self.read()
            self._follow(reading)
            self._leave(reading)
            held = self.held(reading)
            step, lines = decide(reading, held)
        except Exception as e:
            self._say('read', f"The standing waits: a read failed ({e})")
            return 'wait'
        self.said.pop('read', None)
        if held.due and held.free and in_force(reading.record, reading.head.timestamp):
            self.record_tick(renew=self._changed(reading) or held.renewing is not None)
        topics = {line.topic for line in lines}
        for topic in [t for t in self.said if t not in topics and t not in ('send', 'read')]:
            del self.said[topic]
        for line in lines:
            self._say(line.topic, line.text, line.every)
        self.announcing = (matching_node.Offer(step.args[0], True, 0) if step is not None and step.kind == 'announce'
                           else None)
        self.pause_held = 'hold' in topics
        if step is None:
            return 'idle'
        if step.kind == 'record':
            self.record_tick()
            return 'record'
        key, status = self._ask(step, reading)
        self.out = Out(step, key, reading)
        if status.state == sends.MINED:
            self.out = None
            self._mined(Out(step, key, reading), status)
        return step.kind

    def _say(self, topic, text, every=None):
        """Logs `text` where it is not the last said of `topic`, or where
        `every` seconds have passed since that was said."""
        now = self.clock()
        last = self.said.get(topic)
        if last is None or last[0] != text or (every is not None and now - last[1] >= every):
            self.said[topic] = (text, now)
            self.logger.info(text)

    # ------------------------------------------------------------ the reads

    def seen(self):
        """The block a reading stands at or past: the newest of the node's
        last sends to the PoX, to PoxMatching and to the token mined and the
        block standing.json names."""
        blocks = [self.sender.last_mined(c.address) for c in (self.pox, self.matching.chain.matching, self.token)
                  if c is not None]
        return max([int(b) for b in blocks if b is not None] + [int(self.file['block'])])

    def read(self):
        """The Reading at the head, at or past seen(); pox_client.NotYet
        where the RPC's head is below it."""
        seen = self.seen()
        head = self.client.at_or_past(seen) if seen else self.client.header()
        block = head.number
        view = self.client.view
        record = view('recordOf', self.node, block=block)
        offers = tuple((int(i), view('offerOf', int(i), block=block)) for i in record.offerIds)
        bond, terms = view('bondOf', self.node, block=block), view('endTerms', block=block)
        ledger = view('balanceOfLedger', self.node, block=block)
        orders = view('ordersOfNode', self.node, block=block)
        allowance = tokens = paid = None
        if int(bond.amount) < bond_needed(terms, offers):
            allowance = view('allowance', self.node, self.pox.address, block=block)
            tokens = view('balanceOf', self.node, block=block)
            if len(self.file['posts']) > 1:
                paid = self._paid_since(int(self.file['posts'][-1][0]), orders, block)
        return Reading(head, self.matching.params(head.timestamp), record, offers, bond, terms, ledger, allowance,
                       tokens, view('nodeStanding', self.node, block=block), self.matching.own_period(block),
                       orders, paid)

    def _paid_since(self, since, orders, block):
        """Whether an order of the node placed at or after time `since` was
        paid (settlementOutcome OUTCOME_PAID): its last order (ordersOfNode)
        and those before it (orderLinkOf's previousOrderId), at most
        TOP_UP_ORDERS_READ, while their placement is at or after `since`."""
        if not orders.found:
            return False
        order = int(orders.lastOrderId)
        for _ in range(TOP_UP_ORDERS_READ):
            link = self.client.view('orderLinkOf', order, block=block)
            if int(link.placedAt) < since:
                return False
            if int(self.client.view('settlementOutcome', order, block=block)) == OUTCOME_PAID:
                return True
            if not link.hasPrevious:
                return False
            order = int(link.previousOrderId)
        return False

    def held(self, r):
        """The Held of the reading `r`: standing.json's offer, refusal,
        posts and renewal, the template bits of the trustedzones the node
        runs (read again at a new record version and every
        TEMPLATES_READ_SECONDS), what the tip is computed from (tip()), the
        hold reasons, POST_BOND, and
        whether a renewal is due (renewal_due), whether no order and no test
        runs, the word the node states, TIP_KEEP_PERCENT, standing.json's
        slot of the last tip change and the reading's slot
        (matching_rules.slot_of the matching's slot length)."""
        version, now = int(r.record.version), self.clock()
        if self.templates is None or self.templates[0] != version or now - self.templates[2] >= TEMPLATES_READ_SECONDS:
            self.templates = (version, self.matching.template_mask(sorted(self.names())), now)
        refused = self.file['refused']
        renewing = self.file['renewing']
        due = renewal_due(r, self._changed(r), renewing)
        free = int(r.orders.liveOrders) == 0 and not self.busy()
        stated = self.stated(int(r.head.timestamp)) if due and free and self.stated is not None else None
        slot = rules.slot_of(int(r.head.timestamp), self.matching.slot_seconds)
        return Held(self.file['offer'], tuple(refused) if refused is not None else None, self.templates[1], self.tip(),
                    self.holding, self.post_bond, tuple(tuple(post) for post in self.file['posts']), due, free,
                    stated, renewing, self.leaving, self.keep_percent, self.file['tipSlot'], slot)

    def _changed(self, r):
        """Whether a setting a record's word is made of changed since the
        record in force was first read in force (standing.json settings)."""
        kept = self.file['settings']
        return (kept is not None and int(kept[0]) == int(r.record.version)
                and list(kept[1]) != list(self.settings()))

    def _follow(self, r):
        """standing.json after the reading `r`: the offer it holds, where
        recordOf no longer lists it and the node did not cancel it, was
        cancelled by others: a drop (dropNode) where the node's last
        heartbeat is two slots old or more, said, else the validators'
        cancel, which holds back an add under the same record and templates;
        then the offer kept (kept_offer) is the one held; with a record in
        force, a renewal whose version is passed ends, and the settings of a
        version first read in force are kept."""
        held = self.file['offer']
        listed = [i for i, _ in r.offers]
        if held is not None and int(held) not in listed and int(held) not in self.file['cancels']:
            if int(r.standing.beatAgeSlots) >= 2:
                self.logger.warning(f"Offer {held} was cancelled by a drop: the node's last heartbeat is "
                                    f"{r.standing.beatAgeSlots} slots old")
            else:
                templates = self.held(r).templates
                self.file.update(refused=[int(r.record.version), bytes(r.record.digest).hex(), int(templates)])
                self.logger.warning(f"Offer {held} was cancelled by the validators: no offer is added again under "
                                    f"record version {r.record.version} and templates {templates}")
            self.file.update(offer=None)
        kept = kept_offer(r.offers, self.file['offer'])
        if kept is not None and self.file['offer'] != kept[0]:
            self.file.update(offer=kept[0])
        version = int(r.record.version)
        if in_force(r.record, r.head.timestamp):
            renewing = self.file['renewing']
            if renewing is not None and version > int(renewing):
                self.file.update(renewing=None)
            settings = self.file['settings']
            if settings is None or int(settings[0]) != version:
                self.file.update(settings=[version, list(self.settings())])
        self.offer = None if kept is None else matching_node.Offer(kept[0], int(kept[1].status) == AVAILABLE,
                                                                   int(kept[1].tipPerCuHourWei))

    # ------------------------------------------------------------ the sends

    def _ask(self, step, r):
        """(key, sends.Status) of the step's send asked of the queue."""
        if step.kind == 'announce':
            offer_id = step.args[0]
            templates = next(int(o.templates) for i, o in r.offers if i == offer_id)
            return self.matching.announce(matching_node.Offer(offer_id, True, 0), percent=r.params.fullBlockPercent,
                                          mask=templates & self.held(r).templates)
        if step.kind == 'pause':
            return self.matching.pause(step.args[0])
        node, view = self.node, self.client.view

        def at(read):
            def test(block):
                try:
                    return read(block)
                except ReadEnd:
                    return None
            return test
        if step.kind == 'renew':
            self.file.update(renewing=int(r.record.version))
        if step.kind in ('cancel', 'renew'):
            offer_id = step.args[0]
            if offer_id not in self.file['cancels']:
                self.file.update(cancels=(list(self.file['cancels']) + [offer_id])[-CANCELS_KEPT:])
            return self._want(f"cancel:{offer_id}", self.pox.functions._cancelDPRequest(offer_id), 'cancel',
                              at(lambda b: int(view('offerOf', offer_id, block=b).status) == CANCELED))
        if step.kind == 'approve':
            amount, pox = step.args[0], self.pox.address
            return self._want(f"approve:{len(self.file['posts'])}", self.token.functions.approve(pox, amount),
                              'approve', at(lambda b: int(view('allowance', node, pox, block=b)) >= amount))
        if step.kind == 'bond':
            wanted = int(r.bond.amount) + step.args[0]
            return self._want(f"bond:{len(self.file['posts'])}", self.pox.functions.bond(step.args[0]), 'bond',
                              at(lambda b: int(view('bondOf', node, block=b).amount) >= wanted))
        if step.kind == 'tip':
            offer_id, tip = step.args
            return self._want(f"tip:{offer_id}:{self.file['tips']}", self.pox.functions.setOfferTip(offer_id, tip),
                              'tip', at(lambda b: int(view('offerOf', offer_id, block=b).tipPerCuHourWei) == tip))
        resources, tip, templates = step.args
        before = {i for i, _ in r.offers}
        return self._want(f"offer:{self.file['adds']}", self.pox.functions.addDPRequestV2(
            tuple(resources[name] for name in RESOURCE_FIELDS), tip, templates, False), 'offer',
            at(lambda b: bool({int(i) for i in view('recordOf', node, block=b).offerIds} - before)))

    def _want(self, key, call, kind, test):
        return key, self.sender.want(key, call, kind, test)

    def _mined(self, out, status):
        """What a send of the standing mined leaves in standing.json: its
        block, and an add counted, a bond post recorded or a tip change
        counted with the slot of the reading it was decided at; the next look
        is made at once."""
        block = max(int(self.file['block']), int(status.block or 0))
        kind = out.step.kind
        if kind == 'bond':
            post = [int(out.reading.head.timestamp), int(out.step.args[0])]
            self.file.update(block=block, posts=list(self.file['posts']) + [post])
        elif kind == 'add':
            self.file.update(block=block, adds=int(self.file['adds']) + 1)
        elif kind == 'tip':
            self.file.update(block=block, tips=int(self.file['tips']) + 1,
                             tipSlot=rules.slot_of(int(out.reading.head.timestamp), self.matching.slot_seconds))
        else:
            self.file.update(block=block)
        self.look_at = None

    # ------------------------------------------------------------ the leave

    @property
    def leaving(self):
        """Whether the node leaves the network: a --leave request of its
        file was taken in this process (it holds to the process's end, the
        daily restart's new handles among it)."""
        with _leaving_lock:
            return self.leave_file is not None and self.leave_file in _leaving

    def _leave(self, r):
        """A --leave request standing in the leave file is taken (leaving)
        and answered with what stays: the offer and the bond posted."""
        if self.leave_file is None or read_leave_request(self.leave_file) is None:
            return
        with _leaving_lock:
            _leaving.add(self.leave_file)
        kept = kept_offer(r.offers, self.file['offer'])
        offer = None if kept is None else {'id': kept[0], 'status': int(kept[1].status)}
        write_leave_answer(self.leave_file, {'leaving': True, 'offer': offer, 'bond': int(r.bond.amount),
                                             'unbonding': int(r.bond.unbonding)})
        self.logger.info(f"A --leave request is taken: the node leaves this network until the agent ends; its "
                         f"bond of {r.bond.amount} stays posted")


# The leave files whose --leave request was taken in this process.
_leaving = set()
_leaving_lock = threading.Lock()


def leave_path(base_path):
    """node/<network>/leave.json: the --leave command's request and the
    running agent's answer."""
    return os.path.join(str(base_path), 'leave.json')


def write_leave_request(path, requested_at):
    """Writes a --leave request, replacing any earlier file."""
    write_beside(path, json.dumps({'request': {}, 'requested_at': int(requested_at)}))


def read_leave_request(path):
    """The time of the request standing in the leave file, None where there
    is none, it was answered, or the file does not read."""
    try:
        with open(path, encoding='utf-8') as f:
            record = json.load(f)
        if 'answer' in record:
            return None
        return int(record['requested_at'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def write_leave_answer(path, answer):
    """Writes `answer` (a mapping) under the request of the leave file."""
    try:
        with open(path, encoding='utf-8') as f:
            record = json.load(f)
    except (OSError, ValueError):
        record = {}
    if not isinstance(record, dict):
        record = {}
    record['answer'] = dict(answer)
    write_beside(path, json.dumps(record))


def read_leave_answer(path):
    """The answer of the leave file, None while none is written."""
    try:
        with open(path, encoding='utf-8') as f:
            answer = json.load(f).get('answer')
        return dict(answer) if isinstance(answer, dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def await_leave_answer(path, sleep=time.sleep, now=time.monotonic):
    """The running agent's answer in the leave file, read every
    LEAVE_ANSWER_POLL_SECONDS for LEAVE_ANSWER_SECONDS on the clock `now`;
    None where none came."""
    deadline = now() + LEAVE_ANSWER_SECONDS
    while True:
        answer = read_leave_answer(path)
        if answer is not None or now() >= deadline:
            return answer
        sleep(LEAVE_ANSWER_POLL_SECONDS)


def leave_command_arguments(argv):
    """The arguments of `etny-node.py --leave --network <name>`: a
    Namespace with network; SystemExit on another command line, as
    argparse ends."""
    parser = argparse.ArgumentParser(prog='etny-node.py --leave',
                                     description='Asks the running agent to leave a network: no new order, the '
                                                 'offer cancelled, a BOOKED one after its order')
    parser.add_argument('--leave', action='store_true', required=True)
    parser.add_argument('-n', '--network', required=True, help='the network the node leaves')
    return parser.parse_args(argv)
