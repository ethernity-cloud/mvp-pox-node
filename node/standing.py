"""The node's standing on a PoX 2.0 network: its bond, its record, its one
offer and the offer's listing in PoxMatching (pox-smart-contract-litvm
interfaces/IEthernityCloudV2.sol bond, bondOf, endTerms, addDPRequestV2,
offerOf, _cancelDPRequest, unbond, withdrawBond, withdrawFor,
payoutAddressOf; PoxMatchingNodes.sol announce).

decide is one function from what was read at one block (Reading) and what
the node holds beside the chain (Held) to at most one step, in this order:
the operator's money command (--withdraw, --unbond: a request file the
running agent answers once its sends are mined; command_step); while no
parameter set is in force, the bond and the record alone; a ban,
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
templates PoxMatching registers are not its own, or whose flag of reserved
orders (offerOf's acceptsReservedOrders) is not the node's (<NETWORK>_
ACCEPT_RESERVED where the PoX names a broker, false where it names none);
the node's commitment to reserved orders where its offers accept them
(commit_step: commitReserved on the broker for twice its commitMinSeconds,
made again where less than one of it is left); the tip of an AVAILABLE
offer that the tip the node computes (offer_tip) is more than its
TIP_KEEP_PERCENT percent from, changed once a slot at most: setOfferTip,
which ends the offer's listing, then the announce; the announce of the offer
where no period is open on it; the holds: where
others place on the offer (the set's claims, an offer that takes reserved
orders) a reason to take no order pauses its open period, or cancels it
where no listing is open, and while it stands no offer is added that others
would place on (the set's claims, or the flag of reserved orders the add
would carry). A step with nothing to send gives way to the next. Where
none of them gives a step, under no ban and no leave, at a look made in the
idle loop: the node's own withdrawal (withdraw_step), withdrawFor of its
payout address once that address's ledger balance on the PoX is above
<NETWORK>_WITHDRAW_ABOVE_WEI. The heartbeat is matching_node's and waits
for no step.

Standing.tick, one call of the handle's idle loop, reads the node's state
at a block at or past the node's last send to the PoX, to PoxMatching and
to the token mined (sends.Sends.last_mined) and at or past the block
standing.json names, decides, and asks the wallet's queue of sends for the
step's send, under a key the state it was decided on gives, so that a
process started again asks for the same send. While that send is waiting
or out it is the step: nothing else is decided until it is mined or
ended. In an order's run the same tick is made (Standing.requests_tick)
where an operator's request stands unanswered or the standing's send is
out, and nothing otherwise."""
import argparse
import json
import os
import threading
import time
from collections import namedtuple

from web3 import Web3
from web3.logs import DISCARD

import matching
import matching_node
import matching_rules as rules
import node_record
import sends
from constants import CU_REMEASURE_MARGIN_SECONDS
from offer_shape import OFFER_RESOURCE_MAX
from pox_client import ReadEnd
from utils import GFLOPS_PER_CU, shown, write_beside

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
# The operator's commands, each carried by a request file
# node/<network>/<command>.json (request_path) that the command writes and
# the running agent answers: the leave of the network (--leave), the
# withdrawal of the bond whose time has come and of the ledger balances
# (--withdraw), the unbonding of the bond (--unbond).
LEAVE = 'leave'
WITHDRAW = 'withdraw'
UNBOND = 'unbond'
COMMANDS = (LEAVE, WITHDRAW, UNBOND)
# The money commands, in the order a look takes their requests, one at a
# time, and the kinds of their sends.
MONEY_COMMANDS = (WITHDRAW, UNBOND)
MONEY_SENDS = ('unbond', 'withdrawBond', 'withdrawFor')
# How often a command reads its request file for the running agent's
# answer, and for how long, in seconds: a leave is answered at the look
# that takes it, a money command once its sends are mined.
ANSWER_POLL_SECONDS = 1.0
ANSWER_SECONDS = {LEAVE: 180, WITHDRAW: 900, UNBOND: 900}
# The kind of the node's own withdrawal (withdraw_step), which is none of
# MONEY_SENDS: its send is written into no request file.
WITHDRAWAL = 'withdrawal'

# What the node's state is at one block: the block's header
# (pox_client.Header), the parameter set in force at its time (None for
# none), recordOf, the standing offers it lists as (id, offerOf), bondOf,
# endTerms, balanceOfLedger, the token's allowance of the PoX and balance
# (None where the bond is held), nodeStanding, the node's current period
# (matching.Period, None for none), ordersOfNode, whether an order of the
# node placed at or after its last top-up was paid (None where the bond is
# held or no top-up stands), and, where a --withdraw request stands and
# payoutAddressOf names another address than the node, that address and
# its balanceOfLedger (None else); where the node's offers accept reserved
# orders, the broker's commitmentOf the node and its params() (None else);
# where a look of the idle loop reads for the node's own withdrawal
# (<NETWORK>_WITHDRAW_ABOVE_WEI above 0), the node's payout address
# (payoutAddressOf), that address's balanceOfLedger and whether a farm's
# join is stored for the node (farmJoinOf's joined), None else.
Reading = namedtuple('Reading', 'head params record offers bond terms ledger allowance tokens standing period orders '
                                'paid payout payout_ledger commitment broker account account_ledger joined',
                     defaults=(None,) * 7)
# What the node holds beside the chain for a decision: the id of the offer
# it holds (standing.json, None for none), the record and templates under
# which a cancel of its offer for a reason of the validators holds it back
# ((version, digest, templates), None for none), the template bits of the
# trustedzones the node runs that PoxMatching registers, what its offer's
# tip is computed from (TipFacts), the reasons it takes no order
# (matching_node hold_reasons), under
# which an offer others place on is held (hold_step) and none is added
# while the set in force serves by claims or the add would accept reserved
# orders (`reserved`), whether it posts a bond
# (<NETWORK>_POST_BOND), its bond posts ([time, amount], standing.json), and
# for a renewal: whether one is due (renewal_due), whether no order and no
# test runs, the word the node states now (None for none) and the record
# version whose renewal cancelled its offer (standing.json, None for none);
# whether the node leaves the network (--leave); <NETWORK>_TIP_KEEP_PERCENT,
# the slot of the node's last tip change (standing.json, None for none) and
# the slot of the reading; the money command whose request stands (Asked,
# None for none); whether the node's offers accept reserved orders
# (<NETWORK>_ACCEPT_RESERVED where the PoX names a broker), the broker's
# refusal of its commitment with the state it was refused on
# (standing.json, None for none), and what its own withdrawal is decided on
# (Withdrawal, None for none).
Held = namedtuple('Held', 'offer refused templates tip holding post_bond posts due free stated renewing leaving '
                          'keep tip_slot slot command reserved commit_refused withdrawal',
                  defaults=(False, True, None, None, False, 10, None, None, None, False, None, None))
# What the node's own withdrawal is decided on (withdraw_step): the node's
# address, <NETWORK>_WITHDRAW_ABOVE_WEI, whether the look is the idle loop's,
# whether the wallet holds less than MINIMUM_GAS_AT_START, and the refusal
# standing.json keeps ([reason, payee, balance], None for none).
Withdrawal = namedtuple('Withdrawal', 'node above idle short refused')
# A money command's request as its file holds it: the command (WITHDRAW or
# UNBOND), its send asked of the queue and not yet seen mined (None for
# none), and its sends mined. A send is {key, send, to, payee, amount}: its
# key in the queue, its kind, whom a withdrawFor pays ('node' or 'payout',
# None for another kind) and that address, and the amount the reading it was
# decided on showed; one mined carries its block too.
Asked = namedtuple('Asked', 'command out sent')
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
# does not cover; 'commit': the commitment to reserved orders; of
# MONEY_SENDS; WITHDRAWAL: the node's own withdrawal; 'answer': a money
# command's answer, which sends nothing) and its arguments.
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
    if held.command is not None:
        return command_step(r, held), lines
    if r.params is not None and rules.banned(t, r.standing.bannedUntil):
        lines.append(Line('ban', f"The node is banned until {r.standing.bannedUntil}: its AVAILABLE offer is "
                                 f"cancelled and nothing else is sent until then"))
        for offer_id, offer in r.offers:
            if int(offer.status) == AVAILABLE:
                return Step('cancel', (offer_id,)), lines
        return None, lines
    if held.leaving:
        return leave_step(r, held, lines), lines
    step = standing_step(r, held, lines)
    if step is None:
        step = withdraw_step(r, held, lines)
    return step, lines


def standing_step(r, held, lines):
    """The step of the bond, the record, the one offer, its renewal or
    replacement, the commitment, the hold, the tip and the announce, in that
    order (decide), or None where none of them sends anything."""
    t = int(r.head.timestamp)
    step, stop = bond_step(r, held, lines)
    if step is not None or stop:
        return step
    if not in_force(r.record, t):
        return Step('record', ())
    if r.params is None:
        lines.append(Line('set', "No parameter set of PoxMatching is in force: the node holds its bond and its "
                                 "record, and makes no offer and no announce until one is"))
        return None
    if r.params.claims:
        lines.append(Line('claims', "The parameter set in force serves its requests by claims, which this agent "
                                    "sends none of: the node takes no order on this network"))
    kept = kept_offer(r.offers, held.offer)
    for offer_id, offer in r.offers:
        if kept is not None and offer_id != kept[0] and int(offer.status) == AVAILABLE:
            lines.append(Line('second', f"The node holds offer {kept[0]}: its second AVAILABLE offer {offer_id} is "
                                        f"cancelled"))
            return Step('cancel', (offer_id,))
    if kept is None:
        if held.renewing is not None and int(r.record.version) <= int(held.renewing):
            lines.append(Line('renewal', f"No offer is added until a record version after {held.renewing} is in "
                                         f"force"))
            return None
        if held.holding and (r.params.claims or held.reserved):
            lines.append(Line('add', f"No offer is added while the node holds it: {'; '.join(held.holding)}"))
            return None
        return add_step(r, held, lines)
    step = renewal_step(r, held, kept, lines)
    if step is not None:
        return step
    step = commit_step(r, held, lines)
    if step is not None:
        return step
    offer_id, offer = kept
    if held.holding and others_place(r, offer):
        return hold_step(r, held, kept, lines)
    step = tip_step(held, kept, lines)
    if step is not None:
        return step
    if int(offer.status) == AVAILABLE and not period_open_on(r.period, offer_id):
        paused = r.period is not None and int(r.period.end_reason) == matching.END_PAUSED
        paused_at = int(r.period.to) if paused else None
        if paused_at is not None and t < paused_at + int(r.params.minPauseSeconds):
            lines.append(Line('announce', f"Offer {offer_id} is announced once {r.params.minPauseSeconds} s have "
                                          f"passed since the pause at {paused_at}"))
            return None
        return Step('announce', (offer_id,))
    return None


def withdraw_step(r, held, lines):
    """withdrawFor of the node's payout address (r.account) on its whole
    ledger balance (r.account_ledger), the node's own withdrawal: where
    held.withdrawal (Withdrawal) sets an amount above 0, the look is the
    idle loop's, the wallet holds at least MINIMUM_GAS_AT_START, no order of
    the node stands placed (ordersOfNode's liveOrders 0) and the balance is
    above the setting. None, said: while a farm's join is stored for the
    node (farmJoinOf), and while the refusal standing.json keeps stands on
    the same payee and balance; None otherwise."""
    w = held.withdrawal
    if w is None or not int(w.above) or not w.idle or w.short or r.account is None:
        return None
    if int(r.orders.liveOrders):
        return None
    account = str(r.account)
    if r.joined:
        lines.append(Line('withdraw', f"A farm's join is stored for the node on the PoX: WITHDRAW_ABOVE_WEI "
                                      f"withdraws nothing of its payout address {account}"))
        return None
    balance = int(r.account_ledger)
    if balance <= int(w.above):
        return None
    if w.refused is not None and (str(w.refused[1]).lower(), int(w.refused[2])) == (account.lower(), balance):
        lines.append(Line('withdraw', f"withdrawFor({account}) ended {shown(str(w.refused[0]))} on the ledger "
                                      f"balance {balance}; it is not asked again before the balance or the payout "
                                      f"address changes"))
        return None
    whom = "the node" if account.lower() == str(w.node).lower() else f"its payout address {account}"
    lines.append(Line('withdraw', f"The ledger balance of {whom} on the PoX holds {balance} wei of the token, above "
                                  f"WITHDRAW_ABOVE_WEI ({w.above}): withdrawFor({account}) is sent from the node's "
                                  f"wallet and pays that address its whole balance"))
    return Step(WITHDRAWAL, (account, balance))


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


def command_step(r, held):
    """The step of the money command held.command (Asked), decided on the
    state alone, each send on the state the one before left. --withdraw:
    withdrawBond where the amount being unbonded is above 0 and its time
    (withdrawableAt) has come, then withdrawFor of the node's ledger balance
    and of its payout address's (r.payout) where each is above 0, then the
    answer: its sends mined and the amount still being unbonded with its
    time. --unbond: where the bonded amount is 0 the answer (its unbond
    mined, the amount being unbonded and its time); while no send of it is
    mined, a refusal where no --leave was taken in this process or recordOf
    lists an offer of the node; else unbond of the whole bonded amount."""
    asked = held.command
    answer = {'sent': list(asked.sent), 'unbonding': int(r.bond.unbonding),
              'withdrawableAt': int(r.bond.withdrawableAt)}
    if asked.command == WITHDRAW:
        if int(r.bond.unbonding) > 0 and int(r.head.timestamp) >= int(r.bond.withdrawableAt):
            return Step('withdrawBond', (int(r.bond.unbonding),))
        if int(r.ledger) > 0:
            return Step('withdrawFor', ('node', int(r.ledger)))
        if r.payout is not None and int(r.payout_ledger) > 0:
            return Step('withdrawFor', ('payout', int(r.payout_ledger)))
        return Step('answer', (answer,))
    if int(r.bond.amount) == 0:
        return Step('answer', (answer,))
    if not asked.sent:
        if not held.leaving:
            return Step('answer', ({'refused': 'leave'},))
        if r.offers:
            return Step('answer', ({'refused': 'offer', 'offers': [[int(i), int(o.status)] for i, o in r.offers]},))
    return Step('unbond', (int(r.bond.amount),))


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
    registers of the node's trustedzones are not the offer's, or its flag
    of reserved orders is not the node's (held.reserved), its cancel, then
    the add and the announce. None where none stands (said where the
    renewal waits)."""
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
    if available and bool(offer.acceptsReservedOrders) != bool(held.reserved):
        lines.append(Line('replace', f"Offer {offer_id} {'accepts' if offer.acceptsReservedOrders else 'accepts no'} "
                                     f"reserved orders, and the node's offers "
                                     f"{'accept them' if held.reserved else 'accept none'}: it is cancelled, added and "
                                     f"announced again"))
        return Step('cancel', (offer_id,))
    return None


def commit_state(r):
    """The state a refusal of the node's commitment stands on: the
    commitment's until and recommitAfter (commitmentOf) and the broker's
    commitMinSeconds (params()), at the reading `r`."""
    return [int(r.commitment.until), int(r.commitment.recommitAfter), int(r.broker.commitMinSeconds)]


def commit_step(r, held, lines):
    """commitReserved(until) of the node's commitment to reserved orders,
    where its offers accept them (held.reserved) and its commitment
    (r.commitment) holds less than the broker's commitMinSeconds (r.broker)
    past the reading's time: `until` twice commitMinSeconds past it. None,
    said: while the commitment's recommitAfter is ahead; and while a
    refusal of the broker (held.commit_refused: "commitment too short",
    "window not shortened", "recommit delay running") stands on the state it
    was refused on (commit_state)."""
    if not held.reserved or r.commitment is None or r.broker is None:
        return None
    t, minimum = int(r.head.timestamp), int(r.broker.commitMinSeconds)
    if t < int(r.commitment.recommitAfter):
        lines.append(Line('commit', f"The node commits to reserved orders again from {r.commitment.recommitAfter}: "
                                    f"the broker's recommit delay runs"))
        return None
    if int(r.commitment.until) - t >= minimum:
        return None
    refused = held.commit_refused
    if refused is not None and list(refused[1:]) == commit_state(r):
        lines.append(Line('commit', f"The broker refused the node's commitment ({shown(refused[0])}); it is not "
                                    f"sent again before the commitment or the broker's commitMinSeconds changes"))
        return None
    until = t + 2 * minimum
    lines.append(Line('commit', f"The node commits to reserved orders until {until}, twice the broker's "
                                f"commitMinSeconds of {minimum}: commitReserved"))
    return Step('commit', (until,))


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
    computes for the word's GFLOPS (offer_tip), accepting reserved orders
    where held.reserved, or None (said):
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
    return Step('add', (resources, offer_tip(held.tip, resources['gflops']), int(held.templates), bool(held.reserved)))


class StandingFile:
    """standing.json of the PoX `pox`: {pox, offer, adds, posts, cancels,
    refused, block, renewing, settings, tips, tipSlot, commands,
    commitRefused, withdrawals, withdrawal, withdrawRefused}: the id of
    the offer the node holds (None for none), how many adds of the node were
    mined, its bond posts mined ([time, amount], the time of the block the
    post was decided at), the offers it cancelled itself, the (version,
    digest, templates) a cancel of the validators holds back (None for
    none), the newest block of a mined send of the standing, the record
    version whose renewal cancelled the offer (None for none), [version,
    settings]: the settings a record's word is made of as they stood when
    that version was first read in force, how many tip changes of the node
    were mined and the slot of the reading the last was decided at (None for
    none), how many sends of the money commands were mined, the broker's
    refusal of the node's commitment, [reason, until, recommitAfter,
    commitMinSeconds] of the reading it was decided on (None for none), how
    many of the node's own withdrawals were mined, the one asked of the
    queue and not yet ended ([key, payee, balance], None for none), and the
    refusal of one, [reason, payee, balance] of the reading it was decided
    on (None for none). An absent file, one that does not read or one of
    another PoX is a file of none."""

    FIELDS = {'offer': None, 'adds': 0, 'posts': [], 'cancels': [], 'refused': None, 'block': 0, 'renewing': None,
              'settings': None, 'tips': 0, 'tipSlot': None, 'commands': 0, 'commitRefused': None, 'withdrawals': 0,
              'withdrawal': None, 'withdrawRefused': None}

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
    settings a record's word is made of; `request_folder` the network's
    folder, where the operator's request files stand (request_path; None:
    no request is taken); `broker` the reservation broker the PoX names (a
    web3 contract under the broker's ABI, None for none) and
    `accept_reserved` <NETWORK>_ACCEPT_RESERVED: where both stand the offer
    accepts reserved orders and the node keeps its commitment to them;
    `withdraw_above` <NETWORK>_WITHDRAW_ABOVE_WEI, above which the node
    withdraws its payout address's ledger balance (withdraw_step).
    `clock` is time.monotonic in the agent."""

    def __init__(self, node, pox, token, client, sender, matching, record_tick, file, names, tip, logger,
                 clock=time.monotonic, post_bond=True, stated=None, busy=lambda: False, settings=tuple,
                 request_folder=None, keep_percent=10, broker=None, accept_reserved=False, withdraw_above=0):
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
        self.request_folder = None if request_folder is None else str(request_folder)
        self.broker = broker
        self.accept_reserved = bool(accept_reserved)
        self.withdraw_above = int(withdraw_above)
        self.logger = logger
        self.clock = clock
        self.out = None
        self.look_at = None
        self.said = {}
        self.templates = None
        self.offer = None
        # Whether the tick in progress is the idle loop's, and whether the
        # wallet holds less than MINIMUM_GAS_AT_START, as its caller told it.
        self.idle = False
        self.wallet_short = False
        # Whether others place orders on the offer the node keeps
        # (others_place), as the last look read it.
        self.others = False
        self.holding = ()
        # The offer whose announce is the last decision's step
        # (matching_node.Offer), which the heartbeat announces as the slot's
        # heartbeat in the place of a beat; None for none. Whether the last
        # decision holds the offer (hold_step).
        self.announcing = None
        self.pause_held = False
        # The money command whose request the last look found standing
        # (Asked), None for none.
        self.asked = None

    # ------------------------------------------------------------- a tick

    def tick(self, holding=(), idle=False, wallet_short=False):
        """One call of the idle loop (`idle`), `holding` the reasons the node
        takes no order and `wallet_short` whether the wallet holds less than
        MINIMUM_GAS_AT_START: the send still out is looked at ('sent' while
        it is waiting or out; a money command's send that ended unmined ends
        the command, answered); else, at its time, a look: the node's own
        withdrawal standing.json names out that this process did not ask
        (_withdrawal_held), the money command whose request stands (_asked),
        whose send its file names out the look waits for while the queue
        holds it waiting or out (_out_held, 'sent'), the reading (read), its
        step (decide) and the step's send asked for, a money command's
        written into its request file first, the node's own withdrawal into
        standing.json first, or the command's answer written, or the record
        step's tick, which a record in force whose renewal is due also gets
        with no order and no test running, asked to renew where a setting
        changed or the offer was cancelled for it. Returns the step's kind,
        'sent', 'idle' or 'wait' (a read failed, said)."""
        self.holding = tuple(holding)
        self.idle = bool(idle)
        self.wallet_short = bool(wallet_short)
        now = self.clock()
        if self.out is not None:
            status = self.sender.status(self.out.key)
            if status is not None and status.state in (sends.WAITING, sends.OUT):
                return 'sent'
            out, self.out = self.out, None
            if status is not None and status.state == sends.MINED:
                self._mined(out, status)
            else:
                self._end(out, status)
                return 'idle'
        elif self.look_at is not None and now < self.look_at:
            return 'idle'
        self.look_at = now + LOOK_SECONDS
        try:
            kept = self._withdrawal_held()
            if kept is not None:
                return kept
            self.asked = self._asked()
            if self.asked is not None and self.asked.out is not None and self._out_held():
                self.look_at = None
                return 'sent'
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
        if step.kind == 'answer':
            self._answer(step.args[0])
            return 'answer'
        if step.kind in MONEY_SENDS:
            self._put_out(step, reading)
        key, status = self._ask(step, reading)
        self.out = Out(step, key, reading)
        if status.state == sends.MINED:
            self.out = None
            self._mined(Out(step, key, reading), status)
        return step.kind

    def requests_tick(self, holding):
        """The standing's tick in an order's run, so that a command asked
        during an order is taken within its wait: tick, with the reasons
        `holding()` gives, where an operator's request stands unanswered in
        its request file (--leave, --withdraw, --unbond; request_path) or a
        send of the standing is out; None otherwise, nothing read."""
        if self.out is None and (self.request_folder is None
                                 or all(read_request(self._path(command)) is None for command in COMMANDS)):
            return None
        return self.tick(holding())

    def _end(self, out, status):
        """What a send of the standing that ended unmined (`status`, None
        where the queue holds it no more) leaves: the line of an ended send,
        and the next look in LOOK_SECONDS; a money command's answered
        (_ended); a refusal of the commitment, or of the node's own
        withdrawal, refused at its estimate or reverted, kept in
        standing.json with what it was decided on; the node's own withdrawal
        no more out in standing.json."""
        self.look_at = self.clock() + LOOK_SECONDS
        self._say('send', f"The standing's send {out.key} ended {status.state if status is not None else 'unknown'}"
                          f"{f' ({status.reason})' if status is not None and status.reason else ''}; "
                          f"the state is read again in {LOOK_SECONDS} s")
        refused = status is not None and status.state in (sends.REFUSED, sends.REVERTED)
        if out.step.kind in MONEY_SENDS:
            self._ended(out, status)
        if out.step.kind == 'commit' and refused:
            self.file.update(commitRefused=[status.reason or status.state] + commit_state(out.reading))
        if out.step.kind == WITHDRAWAL:
            payee, balance = out.step.args
            self.file.update(withdrawal=None, withdrawRefused=([status.reason or status.state, payee.lower(), balance]
                                                               if refused else self.file['withdrawRefused']))

    def _withdrawal_held(self):
        """The node's own withdrawal standing.json names out where this
        process holds no send of the standing (a process started again): the
        queue's send under its key, waiting or out, is the standing's send
        again, asked with its call and its test ('sent'); mined, it is
        counted (_mined) and the look goes on (None); ended or not held, it
        ends (_end, 'idle'). None where standing.json names none, or names
        one not of its form, which is taken out."""
        kept = self.file['withdrawal']
        if self.out is not None or kept is None:
            return None
        if not (isinstance(kept, list) and len(kept) == 3 and isinstance(kept[0], str) and isinstance(kept[1], str)
                and Web3.is_address(kept[1]) and type(kept[2]) is int):
            self.file.update(withdrawal=None)
            return None
        key, payee, balance = kept
        out = Out(Step(WITHDRAWAL, (Web3.to_checksum_address(payee), balance)), key, None)
        status = self.sender.status(key)
        if status is not None and status.state in (sends.WAITING, sends.OUT):
            self._want(key, self.pox.functions.withdrawFor(out.step.args[0]), WITHDRAWAL,
                       self._withdrawn(out.step.args[0], balance))
            self.out = out
            return 'sent'
        if status is not None and status.state == sends.MINED:
            self._mined(out, status)
            return None
        self._end(out, status)
        return 'idle'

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
        last sends to the PoX, to PoxMatching, to the token and to the
        broker mined and the block standing.json names."""
        blocks = [self.sender.last_mined(c.address)
                  for c in (self.pox, self.matching.chain.matching, self.token, self.broker) if c is not None]
        return max([int(b) for b in blocks if b is not None] + [int(self.file['block'])])

    def read(self):
        """The Reading at the head, at or past seen(); pox_client.NotYet
        where the RPC's head is below it. The payout address and its ledger
        balance are read where the look found a --withdraw request standing,
        and at a look of the idle loop with WITHDRAW_ABOVE_WEI above 0, with
        farmJoinOf the node, for its own withdrawal."""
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
        payout = payout_ledger = account = account_ledger = joined = None
        withdrawing = self.asked is not None and self.asked.command == WITHDRAW
        own = self.idle and self.withdraw_above > 0
        if withdrawing or own:
            named = str(view('payoutAddressOf', self.node, block=block))
            other = named.lower() != self.node
            named_ledger = view('balanceOfLedger', named, block=block) if other else ledger
            if withdrawing and other:
                payout, payout_ledger = named, named_ledger
            if own:
                account, account_ledger = named, named_ledger
                joined = bool(view('farmJoinOf', self.node, block=block).joined)
        commitment = broker = None
        if self._reserved():
            commitment, broker = view('commitmentOf', self.node, block=block), view('params', block=block)
        return Reading(head, self.matching.params(head.timestamp), record, offers, bond, terms, ledger, allowance,
                       tokens, view('nodeStanding', self.node, block=block), self.matching.own_period(block),
                       orders, paid, payout, payout_ledger, commitment, broker, account, account_ledger, joined)

    def _reserved(self):
        """Whether the node's offers accept reserved orders: its
        <NETWORK>_ACCEPT_RESERVED, where the PoX names a broker."""
        return self.accept_reserved and self.broker is not None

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
        TEMPLATES_READ_SECONDS), what the tip is computed from (tip(), None
        while a money command stands, whose step is decided without it), the
        hold reasons, POST_BOND, and
        whether a renewal is due (renewal_due), whether no order and no test
        runs, the word the node states, TIP_KEEP_PERCENT, standing.json's
        slot of the last tip change, the reading's slot
        (matching_rules.slot_of the matching's slot length), the money
        command the look found standing, whether the node's offers accept
        reserved orders (_reserved), standing.json's refusal of its
        commitment, and what its own withdrawal is decided on (Withdrawal:
        WITHDRAW_ABOVE_WEI, the caller's facts, standing.json's refusal of
        one where it is of its form)."""
        version, now = int(r.record.version), self.clock()
        if self.templates is None or self.templates[0] != version or now - self.templates[2] >= TEMPLATES_READ_SECONDS:
            self.templates = (version, self.matching.template_mask(sorted(self.names())), now)
        refused = self.file['refused']
        renewing = self.file['renewing']
        due = renewal_due(r, self._changed(r), renewing)
        free = int(r.orders.liveOrders) == 0 and not self.busy()
        stated = self.stated(int(r.head.timestamp)) if due and free and self.stated is not None else None
        slot = rules.slot_of(int(r.head.timestamp), self.matching.slot_seconds)
        tip = self.tip() if self.asked is None else None
        kept = self.file['withdrawRefused']
        withdraw_refused = (kept if isinstance(kept, list) and len(kept) == 3 and isinstance(kept[1], str)
                            and type(kept[2]) is int else None)
        withdrawal = Withdrawal(self.node, self.withdraw_above, self.idle, self.wallet_short, withdraw_refused)
        return Held(self.file['offer'], tuple(refused) if refused is not None else None, self.templates[1], tip,
                    self.holding, self.post_bond, tuple(tuple(post) for post in self.file['posts']), due, free,
                    stated, renewing, self.leaving, self.keep_percent, self.file['tipSlot'], slot, self.asked,
                    self._reserved(), self.file['commitRefused'], withdrawal)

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
        then the offer kept (kept_offer) is the one held, and whether others
        place on it (others_place) is kept; with a record in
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
        self.others = kept is not None and r.params is not None and others_place(r, kept[1])

    # ------------------------------------------------------------ the sends

    def _ask(self, step, r):
        """(key, sends.Status) of the step's send asked of the queue; a
        money command's under a key of the count of those mined
        (standing.json commands), its test whether the chain shows what the
        send carries: the amount moved to the amount being unbonded, nothing
        being unbonded, the payee's ledger balance below the amount."""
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
        if step.kind == 'unbond':
            amount, before = step.args[0], r.bond

            def unbonded(block):
                bond = view('bondOf', node, block=block)
                return (int(bond.amount) == int(before.amount) - amount
                        and int(bond.unbonding) >= int(before.unbonding) + amount)
            return self._want(self._money_key(step, r), self.pox.functions.unbond(amount), 'unbond', at(unbonded))
        if step.kind == 'withdrawBond':
            return self._want(self._money_key(step, r), self.pox.functions.withdrawBond(), 'withdrawBond',
                              at(lambda b: int(view('bondOf', node, block=b).unbonding) == 0))
        if step.kind == 'withdrawFor':
            amount, payee = step.args[1], self._payee(step, r)
            return self._want(self._money_key(step, r), self.pox.functions.withdrawFor(payee), 'withdrawFor',
                              at(lambda b: int(view('balanceOfLedger', payee, block=b)) < amount))
        if step.kind == 'commit':
            until = step.args[0]
            return self._want(f"commit:{r.commitment.until}", self.broker.functions.commitReserved(until), 'commit',
                              at(lambda b: int(view('commitmentOf', node, block=b).until) >= until))
        if step.kind == WITHDRAWAL:
            payee, balance = step.args
            key = f"{WITHDRAWAL}:{payee.lower()}:{self.file['withdrawals']}"
            self.file.update(withdrawal=[key, payee.lower(), int(balance)])
            return self._want(key, self.pox.functions.withdrawFor(payee), WITHDRAWAL, self._withdrawn(payee, balance))
        resources, tip, templates, reserved = step.args
        before = {i for i, _ in r.offers}
        return self._want(f"offer:{self.file['adds']}", self.pox.functions.addDPRequestV2(
            tuple(resources[name] for name in RESOURCE_FIELDS), tip, templates, reserved), 'offer',
            at(lambda b: bool({int(i) for i in view('recordOf', node, block=b).offerIds} - before)))

    def _want(self, key, call, kind, test):
        return key, self.sender.want(key, call, kind, test)

    def _withdrawn(self, payee, balance):
        """The queue's test of the node's own withdrawFor(payee) decided on
        the ledger balance `balance`: the payee's balanceOfLedger below it at
        the block (None where it is not read)."""
        def test(block):
            try:
                return int(self.client.view('balanceOfLedger', payee, block=block)) < int(balance)
            except ReadEnd:
                return None
        return test

    def _mined(self, out, status):
        """What a send of the standing mined leaves in standing.json: its
        block, and an add counted, a bond post recorded, a tip change
        counted with the slot of the reading it was decided at, a money
        command's send counted (_count_out), a commitment's refusal cleared,
        or the node's own withdrawal counted, no more out and its refusal
        cleared, its line said (_paid_text); the next look is made at
        once."""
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
        elif kind in MONEY_SENDS:
            self._count_out(int(status.block or 0))
        elif kind == 'commit':
            self.file.update(block=block, commitRefused=None)
        elif kind == WITHDRAWAL:
            self.file.update(block=block, withdrawals=int(self.file['withdrawals']) + 1, withdrawal=None,
                             withdrawRefused=None)
            self.logger.info(self._paid_text(out.step.args, status))
        else:
            self.file.update(block=block)
        self.look_at = None

    def _paid_text(self, args, status):
        """The line of the node's own withdrawFor(payee) decided on the
        ledger balance `balance` (`args`) mined (`status`): the amount the
        PoX's Withdrawn log of the payee in its receipt names; that it moved
        nothing where its receipt holds no such log; the balance it was
        decided on, said as that, where no receipt was read or its receipt is
        the one the queue's file holds, which holds no logs."""
        payee, balance = args
        whom = "the node's wallet" if payee.lower() == self.node else "the payout address"
        receipt = status.receipt
        if receipt is None or 'logs' not in receipt:
            where = f"by block {status.block}" if receipt is None else f"block {status.block}"
            return (f"withdrawFor paid {whom} {payee} the ledger balance it was decided on, {balance} wei of the "
                    f"token ({where}; {'no receipt was read' if receipt is None else 'its receipt holds no logs'})")
        for log in self.pox.events.Withdrawn().process_receipt(receipt, errors=DISCARD):
            if (str(log['address']).lower() == str(self.pox.address).lower()
                    and str(log['args']['account']).lower() == payee.lower()):
                return (f"withdrawFor paid {log['args']['amount']} wei of the token to {whom} {payee} "
                        f"(block {status.block})")
        return (f"withdrawFor({payee}) is mined in block {status.block} and moved nothing: its receipt holds no "
                f"Withdrawn log of it")

    # --------------------------------------------------- the operator's word

    def _path(self, command):
        return request_path(self.request_folder, command)

    @property
    def leaving(self):
        """Whether the node leaves the network: a --leave request of its
        file was taken in this process (it holds to the process's end, the
        daily restart's new handles among it)."""
        with _leaving_lock:
            return self.request_folder is not None and self._path(LEAVE) in _leaving

    def _leave(self, r):
        """A --leave request standing in the leave file is taken (leaving)
        and answered with what stays: the offer and the bond posted."""
        if self.request_folder is None or read_request(self._path(LEAVE)) is None:
            return
        with _leaving_lock:
            _leaving.add(self._path(LEAVE))
        kept = kept_offer(r.offers, self.file['offer'])
        offer = None if kept is None else {'id': kept[0], 'status': int(kept[1].status)}
        write_answer(self._path(LEAVE), {'leaving': True, 'offer': offer, 'bond': int(r.bond.amount),
                                         'unbonding': int(r.bond.unbonding)})
        self.logger.info(f"A --leave request is taken: the node leaves this network until the agent ends; its "
                         f"bond of {r.bond.amount} stays posted")

    def _asked(self):
        """The Asked of the first money command (MONEY_COMMANDS) whose
        request stands unanswered in its file, None for none."""
        if self.request_folder is None:
            return None
        for command in MONEY_COMMANDS:
            record = read_request(self._path(command))
            if record is not None:
                return Asked(command, record.get('out'), list(record.get('sent', [])))
        return None

    def _out_held(self):
        """Whether the send the money command's request file names out, which
        a handle or a process started again has not followed, is waiting or
        out in the queue; mined, it is counted (_count_out); ended or not
        held, it is taken out of the file and the state decides again. The
        Asked is read again."""
        status = self.sender.status(self.asked.out['key'])
        if status is not None and status.state in (sends.WAITING, sends.OUT):
            return True
        if status is not None and status.state == sends.MINED:
            self._count_out(int(status.block or 0))
        else:
            write_into(self._path(self.asked.command), out=None)
        self.asked = self._asked()
        return False

    def _money_key(self, step, r):
        """The key of a money command's send: its kind, a withdrawFor's payee
        and the count of the money commands' sends mined (standing.json
        commands), so that a look after a restart asks for the same send."""
        payee = f"{self._payee(step, r).lower()}:" if step.kind == 'withdrawFor' else ""
        return f"{step.kind}:{payee}{self.file['commands']}"

    def _payee(self, step, r):
        """The address the withdrawFor `step` pays, checksummed: the node's
        or the payout address of the reading `r`."""
        return Web3.to_checksum_address(self.node if step.args[0] == 'node' else r.payout)

    def _put_out(self, step, r):
        """Writes the money command's send of `step` into its request file
        as out, before it is asked of the queue; the first of a request is
        said."""
        to = step.args[0] if step.kind == 'withdrawFor' else None
        write_into(self._path(self.asked.command), out={
            'key': self._money_key(step, r), 'send': step.kind, 'to': to,
            'payee': None if to is None else self._payee(step, r), 'amount': int(step.args[-1])})
        if not self.asked.sent:
            self.logger.info(f"A --{self.asked.command} request is taken: its sends go one at a time, each on "
                             f"the state the one before left")

    def _count_out(self, block):
        """The money command's send out, mined in `block`: counted in
        standing.json (commands, its block the newest) and moved to its
        request file's sends with its block."""
        self.file.update(block=max(int(self.file['block']), int(block)), commands=int(self.file['commands']) + 1)
        path = self._path(self.asked.command)
        record = read_request(path)
        if record is None or not isinstance(record.get('out'), dict):
            return
        write_into(path, sent=list(record.get('sent', [])) + [dict(record['out'], block=int(block))], out=None)

    def _answer(self, answer):
        """Writes the money command's answer into its request file and says
        it, the network named by its folder; the next look is made at the
        next tick."""
        command = self.asked.command
        write_answer(self._path(command), answer)
        network = os.path.basename(self.request_folder)
        self.logger.info(f"The --{command} request is answered: {answer_text(command, network, answer)}")
        self.look_at = None

    def _ended(self, out, status):
        """The answer of the money command whose send `out` ended unmined
        (`status`, None where the queue holds it no more): the send, its end
        and its reason, the sends mined before it and the amount being
        unbonded of the reading it was decided on."""
        record = read_request(self._path(self.asked.command)) or {}
        self._answer({'sent': list(record.get('sent', [])), 'unbonding': int(out.reading.bond.unbonding),
                      'withdrawableAt': int(out.reading.bond.withdrawableAt),
                      'ended': {'send': out.key, 'state': status.state if status is not None else 'unknown',
                                'reason': status.reason if status is not None else None}})


# The leave files whose --leave request was taken in this process.
_leaving = set()
_leaving_lock = threading.Lock()


def request_path(base_path, command):
    """node/<network>/<command>.json: the request of the operator's command
    `command` (COMMANDS) and the running agent's answer."""
    return os.path.join(str(base_path), f'{command}.json')


def write_request(path, requested_at):
    """Writes a request, replacing any earlier file."""
    write_beside(path, json.dumps({'request': {}, 'requested_at': int(requested_at)}))


def read_request(path):
    """The record of the request standing in the file `path` ({request,
    requested_at}, and a money command's out and sent, Asked's), None where
    there is none, it was answered, or the file does not read as one."""
    try:
        with open(path, encoding='utf-8') as f:
            record = json.load(f)
        if 'answer' in record:
            return None
        int(record['requested_at'])
        out, sent = record.get('out'), record.get('sent', [])
        if out is not None and not (isinstance(out, dict) and isinstance(out.get('key'), str)):
            return None
        if not isinstance(sent, list) or not all(isinstance(entry, dict) for entry in sent):
            return None
        return record
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def write_into(path, **values):
    """Writes `values` by their keys into the request file `path`; a file
    that does not read is written with them alone."""
    try:
        with open(path, encoding='utf-8') as f:
            record = json.load(f)
    except (OSError, ValueError):
        record = {}
    if not isinstance(record, dict):
        record = {}
    record.update(values)
    write_beside(path, json.dumps(record))


def write_answer(path, answer):
    """Writes `answer` (a mapping) under the request of the file `path`."""
    write_into(path, answer=dict(answer))


def read_answer(path):
    """The answer of the request file `path`, None while none is written."""
    try:
        with open(path, encoding='utf-8') as f:
            answer = json.load(f).get('answer')
        return dict(answer) if isinstance(answer, dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def await_answer(path, seconds, sleep=time.sleep, now=time.monotonic):
    """The running agent's answer in the request file `path`, read every
    ANSWER_POLL_SECONDS for `seconds` on the clock `now`; None where none
    came."""
    deadline = now() + seconds
    while True:
        answer = read_answer(path)
        if answer is not None or now() >= deadline:
            return answer
        sleep(ANSWER_POLL_SECONDS)


# What each command asks of the running agent, and the network it names.
COMMAND_HELP = {
    LEAVE: ('Asks the running agent to leave a network: no new order, the offer cancelled, a BOOKED one after its '
            'order', 'the network the node leaves'),
    WITHDRAW: ("Asks the running agent to withdraw the node's unbonded bond whose time has come and the ledger "
               "balances of the node and of its payout address", 'the network of the PoX withdrawn from'),
    UNBOND: ("Asks the running agent to unbond the node's whole bond, on a network it leaves and holds no offer on",
             'the network of the PoX the bond is posted on'),
}


def command_arguments(command, argv):
    """The arguments of `etny-node.py --<command> --network <name>`, the
    command one of COMMANDS: a Namespace with network; SystemExit on
    another command line, as argparse ends."""
    description, network = COMMAND_HELP[command]
    parser = argparse.ArgumentParser(prog=f'etny-node.py --{command}', description=description)
    parser.add_argument(f'--{command}', action='store_true', required=True)
    parser.add_argument('-n', '--network', required=True, help=network)
    return parser.parse_args(argv)


def utc(t):
    """The unix time `t` as a UTC date and time."""
    return time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(int(t)))


def sent_text(entry):
    """What a money command's send mined (Asked's sent entry) did."""
    amount, block = entry['amount'], entry['block']
    if entry['send'] == 'unbond':
        return f"unbond moved {amount} of the bonded amount to the amount being unbonded (block {block})"
    if entry['send'] == 'withdrawBond':
        return f"withdrawBond credited the {amount} unbonded to the node's ledger balance (block {block})"
    whom = "the node's wallet" if entry['to'] == 'node' else "the payout address"
    return f"withdrawFor paid {amount} to {whom} {entry['payee']} (block {block})"


def answer_text(command, network, answer):
    """The line of the running agent's answer `answer` to the command
    `command` on `network`, the amounts in token weis: for --withdraw and
    --unbond the sends mined, a send that ended unmined, a refusal, and the
    amount being unbonded with the time --withdraw takes it from."""
    if command == LEAVE:
        offer = answer.get('offer')
        return (f"the node leaves {network}: it takes no order; "
                + (f"offer {offer['id']} is cancelled{' after its order' if offer['status'] == BOOKED else ''}; "
                   if offer else "it holds no offer; ")
                + f"its bond of {answer.get('bond')} stays posted on the PoX; the leave holds until the agent ends")
    if answer.get('refused') == 'leave':
        return (f"--unbond is refused on {network}: the running agent took no --leave there; ask --leave first, "
                f"then --unbond once the node holds no offer")
    if answer.get('refused') == 'offer':
        offers = ', '.join(f"{i} ({'BOOKED' if int(status) == BOOKED else 'AVAILABLE'})"
                           for i, status in answer['offers'])
        return (f"--unbond is refused on {network}: the node holds offer {offers}, which the leave cancels, a "
                f"BOOKED one after its order; ask --unbond again once it is cancelled")
    sent = [sent_text(entry) for entry in answer.get('sent', [])]
    unbonding = int(answer.get('unbonding', 0))
    pending = (f"; {unbonding} of the bond is being unbonded: --withdraw takes it from "
               f"{utc(answer['withdrawableAt'])}" if unbonding > 0 else "")
    ended = answer.get('ended')
    if ended is not None:
        reason = f" ({ended['reason']})" if ended.get('reason') else ""
        return (f"--{command} on {network} ended: its send {ended['send']} ended {ended['state']}{reason}"
                + (f"; before it {'; '.join(sent)}" if sent else "") + pending)
    if command == WITHDRAW:
        if not sent:
            return (f"nothing to withdraw on {network}: no unbonded bond is due and the ledger balances of the node "
                    f"and of its payout address hold 0" + pending)
        return f"withdrawn on {network}: {'; '.join(sent)}" + pending
    if not sent:
        return f"nothing to unbond on {network}: the bond holds 0" + pending
    return (f"unbonded on {network}: {'; '.join(sent)}" + pending
            + f"; {network.upper()}_POST_BOND=false keeps the agent from posting the bond again at its next start")
