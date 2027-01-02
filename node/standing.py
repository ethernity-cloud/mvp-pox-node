"""The node's standing on a PoX 2.0 network: its bond, its record, its one
offer and the offer's listing in PoxMatching (pox-smart-contract-litvm
interfaces/IEthernityCloudV2.sol bond, bondOf, endTerms, addDPRequestV2,
offerOf, _cancelDPRequest, unbond, withdrawBond, withdrawFor,
payoutAddressOf, farmJoinOf, setPayoutAddress; PoxMatchingNodes.sol
announce).

decide is one function from what was read at one block (Reading) and what
the node holds beside the chain (Held) to at most one step, in this order:
the operator's money command (--withdraw, --unbond: a request file the
running agent answers once its sends are mined; command_step) or its
hand-over (--handover: the announcement of a window of the reserved order
the node runs, with what its deposit pays, a request file the running agent
answers once its sends are mined, the window kept for the void of its
acceptance past toBlock, own_handover; handover_step); while no
parameter set is in force, the bond and the record alone; a ban,
under which the AVAILABLE offer is cancelled and nothing else is sent; a
leave (--leave, a request file the running agent answers), under which the
AVAILABLE offer is cancelled, a BOOKED one after its order and paused
before where others place on it, and nothing else is sent, all of it once
no record of an acceptance of a hand-over stands: while one does the steps
below are made as for a node that stays, but that no wallet is named; the
bond; the
record, whose step is the record step's tick (record_step); the node's
rewards wallet (payout_step), named once, where <NETWORK>_PAYOUT_ADDRESS
holds one and the PoX pays the node itself, and the undoing of a farm's join
that a change of the PoX's broker left behind, neither while the queue holds
a joinFarm of the node; the
one offer, a second AVAILABLE one cancelled and, with none, addDPRequestV2;
the renewal of the record from CU_REMEASURE_MARGIN_SECONDS before its end
or after a changed setting, with no order and no test running (setRecord
alone where the word the node states covers the offer, else the offer's
cancel, setRecord, the add and the announce, each on the state of the one
before; a BOOKED offer's after its order) and the offer replaced where the
templates PoxMatching registers are not its own, once the integration tests
of the node's start have run, or whose flag of reserved
orders (offerOf's acceptsReservedOrders) is not the node's (<NETWORK>_
ACCEPT_RESERVED where the PoX names a broker, true there whatever the
setting is while the record of an acceptance of a hand-over stands, false
where it names none);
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
would carry); the node's acceptance of a hand-over (acceptance.Acceptance,
Accepting): its offer at most the announced order's GFLOPS (an AVAILABLE one
that states more replaced first), and while its record stands the listing
ended by setOfferTip at the offer's own tip, no tip change, no announce but
the one that ends a pause of the node once the acceptance can be withdrawn
no more (unpause_step), no renewal or replacement that cancels the offer,
and no reason to take no order and no leave that cancels the offer or pauses
its period, since the broker places the successor on an AVAILABLE offer of a
node that is not paused; where no offer stands, both keep the add back while
the acceptance can still be withdrawn (withdrawable), the task slot taken on
another network never, and neither does from then on; once one ended, an
offer that states fewer GFLOPS than the word gives replaced. A step with
nothing to send gives way to the next. Where none of them gives a step, under no ban and no leave, at a look made in the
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
ended. In an order's run the same tick is made (Standing.requests_tick),
with what the run hands it of its order (RunFacts), where an operator's
request stands unanswered or the standing's send is out, and nothing
otherwise."""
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
import own_handover
import sends
from broker import JOIN_KEYS
from constants import CU_REMEASURE_MARGIN_SECONDS, RPC_REPLICA_LAG_BLOCKS
from offer_shape import OFFER_RESOURCE_MAX
from pox_client import ReadEnd, Refused
from utils import GFLOPS_PER_CU, block_ranges, shown, write_beside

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
# (--withdraw), the unbonding of the bond (--unbond), the announcement of a
# hand-over window of the reserved order the node runs (--handover).
LEAVE = 'leave'
WITHDRAW = 'withdraw'
UNBOND = 'unbond'
HANDOVER = 'handover'
COMMANDS = (LEAVE, WITHDRAW, UNBOND, HANDOVER)
# The money commands and the kinds of their sends; the commands whose
# request a look takes before any other step, one at a time, in this order;
# the kinds of the hand-over's sends.
MONEY_COMMANDS = (WITHDRAW, UNBOND)
MONEY_SENDS = ('unbond', 'withdrawBond', 'withdrawFor')
# The PoX's log of what each of them moved (pox_client.PoxClient.money_moved):
# the first two of the node, which the node's own send alone emits, the third
# of the payee, which a withdrawFor of any wallet and the payee's own withdraw
# emit.
MONEY_LOGS = {'unbond': 'BondUnbonding', 'withdrawBond': 'BondWithdrawn', 'withdrawFor': 'Withdrawn'}
ASKED_COMMANDS = MONEY_COMMANDS + (HANDOVER,)
HANDOVER_SENDS = ('handoverApprove', 'requestHandover')
# How often a command reads its request file for the running agent's
# answer, and for how long, in seconds: a leave is answered at the look
# that takes it, a money command and a hand-over once their sends are mined.
ANSWER_POLL_SECONDS = 1.0
ANSWER_SECONDS = {LEAVE: 180, WITHDRAW: 900, UNBOND: 900, HANDOVER: 900}
# The seconds of a day, of whose times a reservation's hand-over slot is one
# (its template's handoverTimeOfDay, seconds since midnight UTC).
DAY_SECONDS = 86400
# The seconds the agent's count of a hand-over window gives the
# requestHandover asked at a look to be mined (handover_margin): the queue
# signs it at its next pass, last among the sends waiting.
HANDOVER_MINED_SECONDS = 60
ZERO_ADDRESS = '0x' + '00' * 20
# The kind of the node's own withdrawal (withdraw_step), which is none of
# MONEY_SENDS: its send is written into no request file.
WITHDRAWAL = 'withdrawal'
# The kind of setPayoutAddress (payout_step), and what the key of each
# begins with, the address it names and the count of those mined after it.
PAYOUT = 'payout'
PAYOUT_KEYS = f'{PAYOUT}:'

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
# join is stored for the node (farmJoinOf's joined), None else; where a
# --handover request stands, what its step is decided on (HandoverReading,
# None where no reserved order runs); payoutAddressOf the node where the
# look read it (None else) and farmJoinOf the node as the standing last read
# it (Standing._payout_reads); and while the record of an acceptance of a
# hand-over stands, the params() of the broker it was made on (None else).
Reading = namedtuple('Reading', 'head params record offers bond terms ledger allowance tokens standing period orders '
                                'paid payout payout_ledger commitment broker account account_ledger joined handover '
                                'named join claim',
                     defaults=(None,) * 11)
# What an order's run hands the standing (Standing.requests_tick): its
# order, its windows (order_windows.Windows, None for none), its end by the
# chain's time (orderPlacedAt plus its hours, None for unknown) and the
# newest header it read (pox_client.Header, None for none).
RunFacts = namedtuple('RunFacts', 'order windows end head')
# What a hand-over of the reserved order the node runs is decided on, read
# of its data owner `owner` but the token's and the PoX's: the order, the
# reservation's id (orderReservation; None where it names none) and
# reservationOf, the current template (templateOf), orderEndSlot, the node's
# commitmentOf, the broker's params(), farmOf the node, the token's
# allowance of the owner and balance of the node, the order's end
# (RunFacts); of the PoX the order's resultGasOf, its orderTerms and
# keeperCreditOf(order, 0), the credit of a place on it before the broker
# divides it by the gas level of the order's template version; and the
# address the rest of the deposit returns to, the reward address of the
# node's farm (farmRewardOf) where it has one, else the node.
HandoverReading = namedtuple('HandoverReading', 'order owner id reservation template end_slot commitment params farm '
                                                'allowance tokens end result_gas terms credit returns',
                             defaults=(None,) * 14)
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
# (Standing._reserved), the broker's refusal of its commitment with the
# state it was refused on (standing.json, None for none), what its own
# withdrawal is decided on (Withdrawal, None for none), what its acceptance
# of a hand-over asks of it (Accepting, None for none), whether the integration tests of the
# node's start, whose passes name the templates its offer serves, are still
# to run, and what the naming of its rewards wallet is decided on (Naming,
# None for none).
Held = namedtuple('Held', 'offer refused templates tip holding post_bond posts due free stated renewing leaving '
                          'keep tip_slot slot command reserved commit_refused withdrawal accepting tests_pending '
                          'naming',
                  defaults=(False, True, None, None, False, 10, None, None, None, False, None, None, None, False,
                            None))
# What the node's acceptance of a hand-over asks of its standing
# (acceptance.Acceptance.facts; Held's `accepting`, None for none): the
# GFLOPS the offer states at most, the announced order's (None once an
# acceptance of the process ended: the word's again), whether the
# acceptance's record stands (else an announcement waits for the offer to
# state them before it is accepted), and that record
# (acceptance.AcceptanceFile; None where none stands).
Accepting = namedtuple('Accepting', 'gflops stands record', defaults=(None,))
# The member of an acceptance's record that is true once the broker refused
# or reverted the node's withdrawal of it.
WITHDRAW_REFUSED = 'withdrawRefused'
# What the node's own withdrawal is decided on (withdraw_step): the node's
# address, <NETWORK>_WITHDRAW_ABOVE_WEI, whether the look is the idle loop's,
# whether the wallet holds less than MINIMUM_GAS_AT_START, and the refusal
# standing.json keeps ([reason, payee, balance], None for none).
Withdrawal = namedtuple('Withdrawal', 'node above idle short refused')
# What the naming of the node's rewards wallet is decided on (payout_step):
# the node's address, the wallet its setting names (payout_wallet, None for
# none), the setting's variable, the broker the PoX names (the zero address
# for none), and the refusal standing.json keeps ([reason, the address the
# send named, payoutAddressOf's answer], None for none).
Naming = namedtuple('Naming', 'node wallet setting broker refused')
# A command's request as its file holds it: the command (of ASKED_COMMANDS),
# its send asked of the queue and not yet seen mined (None for none), its
# sends mined, and what the request names (a --handover's appointee). A
# money command's send is {key, send, to, payee, amount}: its key in the
# queue, its kind, whom a withdrawFor pays ('node' or 'payout', None for
# another kind) and that address, the amount the reading it was decided
# on showed, and while it is out the number of that reading's head (`head`);
# a hand-over's {key, send, amount} for the token's approve of
# the deposit, {key, send, window} for requestHandover (handover_window and
# what the answer states); one mined carries its block too, and `by` where
# that is the block of a read that found it mined (Standing._count_out).
Asked = namedtuple('Asked', 'command out sent request', defaults=({},))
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
# does not cover; 'commit': the commitment to reserved orders; 'unlist':
# the end of the offer's listing by setOfferTip at its own tip, for an
# acceptance of a hand-over that stands or for one of no template that
# outlived it; PAYOUT: setPayoutAddress; of MONEY_SENDS or HANDOVER_SENDS;
# WITHDRAWAL: the node's own withdrawal; 'answer': a command's answer, which sends nothing) and its arguments.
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


def paused(r):
    """Whether the node is paused at the reading `r`: its newest period ended
    by a pause, which its next announce alone ends (PoxMatchingNodes.sol)."""
    return r.period is not None and int(r.period.end_reason) == matching.END_PAUSED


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
    if held.leaving and not stands(held.accepting):
        return leave_step(r, lines), lines
    step = standing_step(r, held, lines)
    if step is None and not held.leaving:
        step = withdraw_step(r, held, lines)
    return step, lines


def stands(accepting):
    """Whether the record of an acceptance of a hand-over stands
    (Accepting, None for none)."""
    return accepting is not None and accepting.stands


def claim_closed(record, head, params):
    """Whether the broker under the params() `params` refuses at `head` the
    withdrawal of the acceptance `record` holds as "claim closed"
    (ReservationNodes.sol withdrawAcceptance): the head's time more than
    farmClaimSeconds past the announcement, the head at or past the
    successor's due block, or a placement notice of the placement on the
    node read."""
    return (int(head.timestamp) > int(record['announcedAt']) + int(params.farmClaimSeconds)
            or int(head.number) >= int(record['dueBlock']) or record.get('noticed') is not None)


def withdrawable(r, accepting):
    """Whether the acceptance that stands (`accepting`, Accepting) can still
    be withdrawn at the reading `r`, or is not mined: no withdrawal of it
    refused and its claim open (claim_closed)."""
    record = accepting.record
    return record['accepted'] is None or not (record.get(WITHDRAW_REFUSED) or claim_closed(record, r.head, r.claim))


def accepted_state(r, accepting):
    """What an answer of --leave and of --unbond states of the acceptance
    that stands (`accepting`, Accepting) at the reading `r`: its
    reservation, the announced order, the successor's due block and the
    window's toBlock with the time each is projected to (project_time), and
    `kept`, whether it can be withdrawn no more (withdrawable)."""
    record, millis = accepting.record, max(1, int(r.claim.blockMillis))

    def at(block):
        return project_time(block, r.head.number, r.head.timestamp, millis)
    return {'reservation': record['reservation'], 'order': record['order'], 'dueBlock': record['dueBlock'],
            'dueAt': at(record['dueBlock']), 'toBlock': record['toBlock'], 'toAt': at(record['toBlock']),
            'kept': not withdrawable(r, accepting)}


def standing_step(r, held, lines):
    """The step of the bond, the record, the rewards wallet, the one offer,
    its renewal or
    replacement, the commitment, the hold, the tip and the announce, in that
    order (decide), or None where none of them sends anything. While the
    record of an acceptance of a hand-over stands (held.accepting) the
    AVAILABLE offer's open listing is ended by setOfferTip at its own
    tip ('unlist'), and no hold, no tip change and no announce but
    unpause_step's is sent, whatever reason to take no order stands; a leave
    (said) names no rewards wallet and is made once the record ended
    (leave_step). A listing of no template that outlives the record is ended
    in the same way. With no offer standing, a reason to take no order, but
    the task slot taken on another network, and a leave keep the add back
    while the acceptance can still be withdrawn (withdrawable), and not from
    then on. With no such record an announce names the templates of the offer
    whose trustedzones the node runs (held.templates), and is not sent while
    it would name none: the mask of an open period is replaced by another
    announce alone."""
    accepting = held.accepting
    accepted = stands(accepting)
    if accepted:
        held = held._replace(holding=tuple(reason for reason in held.holding if reason != rules.SLOT_ELSEWHERE))
    if held.leaving:
        record = accepting.record
        lines.append(Line('leave', f"The node leaves this network once its acceptance of the hand-over of order "
                                   f"{record['order']} (reservation {record['reservation']}) ended: until then its "
                                   f"offer is not cancelled, and its bond, its record and its commitment are kept"))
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
    step = None if held.leaving else payout_step(r, held, lines)
    if step is not None:
        return step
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
        if ((held.leaving or (held.holding and (r.params.claims or held.reserved)))
                and (not accepted or withdrawable(r, accepting))):
            why = held.holding or (rules.LEAVING,)
            lines.append(Line('add', f"No offer is added while the node holds it: {'; '.join(why)}"))
            return None
        return add_step(r, held, lines)
    step = renewal_step(r, held, kept, lines)
    if step is not None:
        return step
    step = commit_step(r, held, lines)
    if step is not None:
        return step
    offer_id, offer = kept
    listed = int(offer.status) == AVAILABLE and period_open_on(r.period, offer_id)
    if listed and (accepted or not int(r.period.tz_mask)):
        lines.append(Line('accepting', f"The node holds offer {offer_id} for its acceptance of a hand-over: its listing "
                                       f"is ended by setOfferTip at its tip {offer.tipPerCuHourWei}, and it is "
                                       f"announced no more" if accepted else
                          f"The listing of offer {offer_id} names no template, made for an acceptance of a hand-over "
                          f"that ended: it is ended by setOfferTip at the offer's tip {offer.tipPerCuHourWei}"))
        return Step('unlist', (offer_id, int(offer.tipPerCuHourWei), int(r.period.ordinal)))
    if accepted:
        return unpause_step(r, accepting, kept, lines)
    if held.holding and others_place(r, offer):
        return hold_step(r, held, kept, lines)
    step = tip_step(held, kept, lines)
    if step is not None:
        return step
    if int(offer.status) == AVAILABLE and not listed:
        if paused(r) and t < int(r.period.to) + int(r.params.minPauseSeconds):
            lines.append(Line('announce', f"Offer {offer_id} is announced once {r.params.minPauseSeconds} s have "
                                          f"passed since the pause at {r.period.to}"))
            return None
        mask = int(offer.templates) & int(held.templates)
        if not mask:
            lines.append(Line('announce', f"Offer {offer_id} is not announced: the node runs no trustedzone of its "
                                          f"templates {offer.templates}; one runs once its integration test passed"))
            return None
        return Step('announce', (offer_id, mask))
    return None


def unpause_step(r, accepting, kept, lines):
    """The announce that ends the node's pause while the record of an
    acceptance of a hand-over stands (`accepting`, Accepting) that can be
    withdrawn no more (withdrawable): the broker places the successor on no
    paused node, and the node's next announce alone ends a pause
    (PoxMatchingNodes.sol). It is made of the AVAILABLE offer `kept` ((id,
    offerOf)) once minPauseSeconds have passed since the pause, before which
    one line says when, whatever reason to take no order or leave stands. It
    names no template (a mask of 0, which announce takes of every offer): no
    request lists the node before the next look ends the listing. None
    elsewhere, and from the window's toBlock on, when no successor is placed
    any more."""
    offer_id, offer = kept
    record = accepting.record
    if (not paused(r) or int(offer.status) != AVAILABLE or withdrawable(r, accepting)
            or int(r.head.number) >= int(record['toBlock'])):
        return None
    ends = int(r.period.to) + int(r.params.minPauseSeconds)
    waits = int(r.head.timestamp) < ends
    lines.append(Line('announce', f"The node is paused in PoxMatching while its acceptance of the hand-over of order "
                                  f"{record['order']} (reservation {record['reservation']}) stands, which can be "
                                  f"withdrawn no more: offer {offer_id} is announced for no template"
                                  + (f" at {utc(ends)}, {r.params.minPauseSeconds} s after the pause" if waits else "")
                                  + ": that announce ends the pause"))
    return None if waits else Step('announce', (offer_id, 0))


def payout_wallet(text, node, pox):
    """(wallet, why) of the <NETWORK>_PAYOUT_ADDRESS `text` of the node `node`
    on the PoX `pox`: the wallet it names, an address with its EIP-55
    checksum (Web3.is_checksum_address) other than the zero address and the
    PoX's, which setPayoutAddress refuses; (None, None) for an empty text and
    for the node's own address, which is no wallet to name; (None, the rule
    it breaks) for any other text."""
    if not text:
        return None, None
    if not Web3.is_checksum_address(text):
        return None, "is no address of 0x and 40 hex digits whose letters' cases are its EIP-55 checksum"
    if text.lower() == ZERO_ADDRESS:
        return None, "is the zero address"
    if text.lower() == str(pox).lower():
        return None, "is the PoX's own address"
    return (None if text.lower() == str(node).lower() else text), None


def left_behind(join, broker):
    """Whether farmJoinOf's answer `join` is a join that another reservation
    broker than the one the PoX names (`broker`, in lower case, the zero
    address for none) reported (Ethernity20Extension2.sol _leftBehind)."""
    return bool(join.joined) and str(join.broker).lower() != broker


def payout_step(r, held, lines):
    """setPayoutAddress of the node's rewards wallet (held.naming, Naming),
    said: of the wallet its setting names, where the PoX names the node
    itself (r.named, payoutAddressOf) and no farm's join is stored (r.join,
    farmJoinOf); and, where a join is left behind (left_behind) whose stored
    wallet is zero or the node, of the setting's wallet, else of the node,
    which undoes the join. None, said: where the PoX names another wallet
    than the setting's, or the join left behind stored a wallet, whose own
    transaction changePayoutAddress is the change; and while the refusal
    standing.json keeps stands on the same address and the same answer of
    payoutAddressOf. None otherwise: a join the PoX's broker reported, whose
    farm is paid until the node leaves it, a wallet named already, and no
    setting."""
    n = held.naming
    if n is None or r.named is None:
        return None
    node, named = str(n.node).lower(), str(r.named).lower()
    if left_behind(r.join, n.broker):
        stored = str(r.join.payout).lower()
        if stored not in (ZERO_ADDRESS, node):
            lines.append(Line('payout', f"The PoX stores a farm's join of the node that a broker it names no more "
                                        f"reported, and pays what the node earns to {r.named}: the change is the "
                                        f"transaction changePayoutAddress({n.node}, {n.wallet or r.join.payout}) of "
                                        f"the wallet {r.join.payout} the join stored, which undoes the join; the "
                                        f"node sends nothing for it"))
            return None
        target = n.wallet or n.node
        said = (f"The PoX stores a farm's join of the node that a broker it names no more reported, and pays what the "
                f"node earns to {r.named}: setPayoutAddress({target}) is sent, which undoes the join")
    elif r.join.joined or n.wallet is None or named == n.wallet.lower():
        return None
    elif named != node:
        lines.append(Line('payout', f"The PoX pays what the node earns to {r.named}, not to the wallet {n.wallet} of "
                                    f"{n.setting}: the change is the transaction changePayoutAddress({n.node}, "
                                    f"{n.wallet}) of {r.named}; the node sends nothing for it"))
        return None
    else:
        target = n.wallet
        said = (f"The PoX pays what the node earns to the node: setPayoutAddress({target}) is sent, the wallet of "
                f"{n.setting}, which alone changes it from then on")
    if n.refused is not None and [str(part).lower() for part in n.refused[1:]] == [target.lower(), named]:
        lines.append(Line('payout', f"setPayoutAddress({target}) ended {shown(str(n.refused[0]))}; it is not asked "
                                    f"again before {n.setting} or the PoX's payoutAddressOf the node changes"))
        return None
    lines.append(Line('payout', said))
    return Step(PAYOUT, (target,))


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


def leave_step(r, lines):
    """The leave's step (--leave) where no record of an acceptance of a
    hand-over stands (standing_step while one does): an AVAILABLE offer
    cancelled; a BOOKED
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
    """The step of the command held.command (Asked), decided on the state
    alone, each send on the state the one before left: --handover's
    (handover_step); of a money command, --withdraw:
    withdrawBond where the amount being unbonded is above 0 and its time
    (withdrawableAt) has come, then withdrawFor of the node's ledger balance
    and of its payout address's (r.payout) where each is above 0, then the
    answer: its sends mined and the amount still being unbonded with its
    time. --unbond: where the bonded amount is 0 the answer (its unbond
    mined, the amount being unbonded and its time); while no send of it is
    mined, a refusal where no --leave was taken in this process, where the
    record of an acceptance of a hand-over stands (accepted_state), whose
    successor the broker places on a bonded node alone, or where recordOf
    lists an offer of the node; else unbond of the whole bonded amount."""
    asked = held.command
    if asked.command == HANDOVER:
        return handover_step(r, held)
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
        if stands(held.accepting):
            return Step('answer', ({'refused': 'acceptance', 'acceptance': accepted_state(r, held.accepting)},))
        if r.offers:
            return Step('answer', ({'refused': 'offer', 'offers': [[int(i), int(o.status)] for i, o in r.offers]},))
    return Step('unbond', (int(r.bond.amount),))


def handover_margin(block_millis):
    """The blocks the agent's count of a hand-over window adds to the head
    for the block that mines its requestHandover: the larger of
    RPC_REPLICA_LAG_BLOCKS (the head a look reads may stand that far behind
    the chain's) and the blocks of HANDOVER_MINED_SECONDS at `block_millis`,
    rounded up."""
    return max(RPC_REPLICA_LAG_BLOCKS, -(-HANDOVER_MINED_SECONDS * 1000 // int(block_millis)))


def project_time(number, head_number, head_time, block_millis):
    """The time block `number` is projected to from the head (number
    `head_number`, time `head_time`) at `block_millis` a block, as the
    broker projects it (ReservationSlots.projectTime): the head's time plus
    the blocks after it, less those before it, each time floored."""
    number, head_number, head_time = int(number), int(head_number), int(head_time)
    if number >= head_number:
        return head_time + (number - head_number) * int(block_millis) // 1000
    return max(0, head_time - (head_number - number) * int(block_millis) // 1000)


def first_slot(at, time_of_day):
    """The first time at or after `at` whose seconds since midnight UTC are
    `time_of_day` (ReservationSlots.containsSlot)."""
    slot = int(at) - int(at) % DAY_SECONDS + int(time_of_day)
    return slot if slot >= int(at) else slot + DAY_SECONDS


def handover_window(number, time, params, time_of_day, bound, order_end):
    """(window, None) of the hand-over window the node announces at the head
    (number `number`, time `time`) under the broker's params() `params`: the
    first slot of the template's `time_of_day` whose window, centred on it
    and handoverWindowBlocks long (ReservationSlots.centredWindow),
    fromBlock = number + (slot - time) x 1000 / blockMillis -
    handoverWindowBlocks / 2 floored, toBlock = fromBlock +
    handoverWindowBlocks, opens at least handoverNoticeSeconds ahead of the
    block that mines it, the head plus handover_margin blocks, as the broker
    counts it; {fromBlock, toBlock, fromTime, toTime (their projected
    times), slot}. (None, why) where the broker's checks of a window
    (_checkWindow) refuse it by the head's projection, `why` {rule, slot,
    ...}: "window span invalid" where handoverWindowBlocks is below
    handoverWindowMinBlocks; "no slot in window" where the window holds no
    slot below `bound` (the order's end slot, or the reservation's end for
    the term's last order); "window past order end" where its toBlock's
    time plus handoverSeconds passes `order_end`. A later slot fits no
    better."""
    millis, span = int(params.blockMillis), int(params.handoverWindowBlocks)
    if span < int(params.handoverWindowMinBlocks):
        return None, {'rule': 'window span invalid', 'span': span, 'least': int(params.handoverWindowMinBlocks)}
    margin = handover_margin(millis)
    slot = first_slot(time, time_of_day)
    while True:
        start = int(number) + (slot - int(time)) * 1000 // millis - span // 2
        if (start - int(number) - margin) * millis // 1000 >= int(params.handoverNoticeSeconds):
            break
        slot += DAY_SECONDS
    end = start + span
    start_time, end_time = project_time(start, number, time, millis), project_time(end, number, time, millis)
    inside = first_slot(start_time, time_of_day)
    if inside > end_time or inside >= int(bound):
        return None, {'rule': 'no slot in window', 'slot': slot, 'bound': int(bound)}
    if end_time + int(params.handoverSeconds) > int(order_end):
        return None, {'rule': 'window past order end', 'slot': slot, 'toTime': end_time, 'end': int(order_end)}
    return {'fromBlock': start, 'toBlock': end, 'fromTime': start_time, 'toTime': end_time, 'slot': inside}, None


def handover_step(r, held):
    """The step of the --handover request held.command (Asked) on the
    reserved order the node runs (r.handover, HandoverReading): its answer,
    the window it announced, once its requestHandover is mined; as its
    answer, why none is announced where no reserved order runs, the broker
    names no reservation of the order, the order is not its reservation's
    current order, a window is recorded on it, the node's
    handoverAllowedAfter is ahead, no slot fits (handover_window) or the
    wallet holds fewer tokens than handoverGasDepositWei, which the broker
    pulls from it; else the token's approve of the data owner for exactly
    the deposit where the allowance is below it, then requestHandover(order,
    fromBlock, toBlock, the appointee or the zero address) of the window
    computed at the reading's head, which carries what the deposit pays
    (deposit_terms) and the data owner. A deposit whose rest stands below
    the credit of the successor's placement is announced all the same."""
    asked, h = held.command, r.handover
    announced = [entry for entry in asked.sent if entry.get('send') == 'requestHandover']
    if announced:
        window = dict(announced[-1]['window'], block=announced[-1].get('block'), by=bool(announced[-1].get('by')))
        return Step('answer', ({'announced': window, 'sent': list(asked.sent)},))
    if h is None:
        return Step('answer', ({'refused': 'none'},))
    if h.id is None:
        return Step('answer', ({'refused': 'reservation', 'order': h.order, 'owner': h.owner},))
    reservation = h.reservation
    if not (reservation.hasOrder and int(reservation.currentOrder) == h.order):
        return Step('answer', ({'refused': 'current', 'order': h.order, 'reservation': h.id},))
    if int(reservation.handoverToBlock):
        return Step('answer', ({'refused': 'recorded', 'order': h.order,
                                'fromBlock': int(reservation.handoverFromBlock),
                                'toBlock': int(reservation.handoverToBlock)},))
    if int(r.head.timestamp) < int(h.commitment.handoverAllowedAfter):
        return Step('answer', ({'refused': 'cooldown', 'after': int(h.commitment.handoverAllowedAfter)},))
    bound = int(h.end_slot) or int(reservation.end)
    window, why = handover_window(r.head.number, r.head.timestamp, h.params, int(h.template.handoverTimeOfDay),
                                  bound, h.end)
    if window is None:
        return Step('answer', (dict(why, refused='slot', order=h.order),))
    deposit = int(h.params.handoverGasDepositWei)
    if int(h.tokens) < deposit:
        return Step('answer', ({'refused': 'tokens', 'tokens': int(h.tokens), 'deposit': deposit},))
    if int(h.allowance) < deposit:
        return Step('handoverApprove', (deposit,))
    appointee = str(asked.request.get('appoint') or ZERO_ADDRESS)
    farmless = str(h.farm).lower() == ZERO_ADDRESS
    return Step('requestHandover', (dict(window, order=h.order, reservation=h.id, appointee=appointee,
                                         deposit=deposit, open=farmless and appointee == ZERO_ADDRESS,
                                         suspension=int(h.params.openHandoverSuspensionSeconds),
                                         owner=str(h.owner).lower(), **deposit_terms(h, deposit)),))


def deposit_terms(h, deposit):
    """What the deposit `deposit` of a hand-over decided on the reading `h`
    (HandoverReading) pays, as the broker counts it (ReservationNodes.sol
    requestHandover; ReservationLibrary.keeperRefund): the result's share
    the announcement reserves from it, resultGasOf x gasPriceCapWei x
    tokenPerPol / 1e18 floored (`share`), which the order's booking moves
    into the reservation's allocation where the window was not dropped and
    the order's result stands at or after fromBlock (0 where the PoX paid
    nothing for the result); the rest, the deposit less the share, 0 where
    the share is the larger (`rest`), from which the broker credits the
    sends of the node's own window, each at most what is left of it; the
    credit of the successor's placement before the broker divides it by
    the gas level of the order's template version, 1e18 or above, its bound
    (`placeCredit`); and the address the rest returns to (`returnsTo`)."""
    share = int(h.result_gas) * int(h.terms.gasPriceCapWei) * int(h.terms.tokenPerPol) // 10**18
    return {'share': share, 'rest': max(0, int(deposit) - share), 'placeCredit': int(h.credit),
            'returnsTo': str(h.returns).lower()}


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
    registers of the node's trustedzones are not the offer's and the tests
    of the node's start have run (held.tests_pending), or where its flag
    of reserved orders is not the node's (held.reserved), its cancel, then
    the add and the announce. Of an acceptance of a hand-over
    (held.accepting): while its record stands every renewal and replacement
    waits for its end; while an announcement waits for it, an AVAILABLE
    offer that states more GFLOPS than it asks is cancelled and added at
    that figure, but not while the node is paused (paused), when nothing is
    accepted; once one ended in the process (Accepting with no GFLOPS),
    an AVAILABLE offer that states fewer GFLOPS than the record's word gives
    is cancelled and added at the word's. None where none stands (said where
    the renewal waits)."""
    offer_id, offer = kept
    available = int(offer.status) == AVAILABLE
    if held.due and not held.free:
        lines.append(Line('renewal', f"The renewal of record version {r.record.version} waits until no order and "
                                     f"no test runs"))
        return None
    if not held.free:
        return None
    accepting, gflops = held.accepting, node_record.fields_of(int(offer.resources))['gflops']
    templates = not held.tests_pending and held.templates and int(offer.templates) != int(held.templates)
    if accepting is not None and accepting.stands:
        if held.due or (available and (templates or bool(offer.acceptsReservedOrders) != bool(held.reserved))):
            lines.append(Line('renewal', f"The renewal or replacement of offer {offer_id} waits for the end of the "
                                         f"node's acceptance of a hand-over"))
        return None
    if (accepting is not None and accepting.gflops is not None and available and gflops > int(accepting.gflops)
            and not paused(r)):
        lines.append(Line('replace', f"Offer {offer_id} states {gflops} GFLOPS, more than the {accepting.gflops} of "
                                     f"the order whose hand-over the node accepts: it is cancelled, added at "
                                     f"{accepting.gflops} and announced again"))
        return Step('cancel', (offer_id,))
    if held.due and held.stated is not None and not node_record.covers_together(held.stated, [offer.resources]):
        if available:
            lines.append(Line('renewal', f"Record version {r.record.version} is renewed: the word the node states "
                                         f"does not cover offer {offer_id}, which is cancelled; the record is set, "
                                         f"the offer added and announced, each in turn"))
            return Step('renew', (offer_id,))
        lines.append(Line('renewal', f"Record version {r.record.version} is renewed after the order of offer "
                                     f"{offer_id}"))
        return None
    if available and templates:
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
    word = node_record.fields_of(int(r.record.word))['gflops']
    if accepting is not None and accepting.gflops is None and available and gflops < word:
        lines.append(Line('replace', f"Offer {offer_id} states {gflops} GFLOPS, fewer than the {word} of the record's "
                                     f"word, for an acceptance of a hand-over that ended: it is cancelled, added and "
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
    computes for the word's GFLOPS (offer_tip), at most the GFLOPS an
    acceptance of a hand-over asks (held.accepting), accepting reserved
    orders where held.reserved, or None (said):
    the record's word with a field of OFFER_FIELDS at 0 carries none; the
    bond of one offer not held, no template of the record's trustedzones
    registered, and a cancel of the validators under the same record and
    templates add none."""
    resources = offer_resources(r.record.word)
    if held.accepting is not None and held.accepting.gflops is not None:
        resources['gflops'] = min(resources['gflops'], int(held.accepting.gflops))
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
    commitRefused, withdrawals, withdrawal, withdrawRefused, payouts,
    naming, payoutRefused}: the id of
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
    queue and not yet ended ([key, payee, balance], None for none), the
    refusal of one, [reason, payee, balance] of the reading it was decided
    on (None for none), how many setPayoutAddress of the node were mined, the
    one asked of the queue and not yet ended, [key, the address it names,
    payoutAddressOf's answer at the reading it was decided on] (None for
    none), and the refusal of one, [reason, the address it named, that
    answer], until payoutAddressOf is read to answer another address (None
    for none). An absent file,
    one that does not read or one of another PoX is a file of none."""

    FIELDS = {'offer': None, 'adds': 0, 'posts': [], 'cancels': [], 'refused': None, 'block': 0, 'renewing': None,
              'settings': None, 'tips': 0, 'tipSlot': None, 'commands': 0, 'commitRefused': None, 'withdrawals': 0,
              'withdrawal': None, 'withdrawRefused': None, 'payouts': 0, 'naming': None, 'payoutRefused': None}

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
    `busy()` whether a task runs (an order or a test), `tests_pending()`
    whether the integration tests of the node's start are still to run and
    `settings()` the settings a record's word is made of; `request_folder`
    the network's
    folder, where the operator's request files stand (request_path; None:
    no request is taken); `broker` the reservation broker the PoX names (a
    web3 contract under the broker's ABI, None for none) and
    `accept_reserved` <NETWORK>_ACCEPT_RESERVED: where both stand the offer
    accepts reserved orders and the node keeps its commitment to them
    (_reserved);
    `withdraw_above` <NETWORK>_WITHDRAW_ABOVE_WEI, above which the node
    withdraws its payout address's ledger balance (withdraw_step);
    `accepting()` what the node's acceptance of a hand-over asks of the
    standing (Accepting, None for none); `handover_file` the records of the
    node's own announced hand-overs (own_handover.HandoverFile, None: none
    is kept), into which each window a --handover announced is written;
    `logs_chunk` the most blocks of one eth_getLogs (logs_chunk_blocks);
    `payout_address` the text of <NETWORK>_PAYOUT_ADDRESS, whose variable is
    `payout_setting`: the rewards wallet the node names (payout_step), where
    it is of its form (payout_wallet), else one line at ERROR and none is
    named.
    `clock` is time.monotonic in the agent."""

    def __init__(self, node, pox, token, client, sender, matching, record_tick, file, names, tip, logger,
                 clock=time.monotonic, post_bond=True, stated=None, busy=lambda: False, settings=tuple,
                 request_folder=None, keep_percent=10, broker=None, accept_reserved=False, withdraw_above=0,
                 accepting=lambda: None, handover_file=None, logs_chunk=9000, tests_pending=lambda: False,
                 payout_address='', payout_setting='PAYOUT_ADDRESS'):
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
        self.tests_pending = tests_pending
        self.settings = settings
        self.request_folder = None if request_folder is None else str(request_folder)
        self.broker = broker
        self.accept_reserved = bool(accept_reserved)
        self.withdraw_above = int(withdraw_above)
        self.accepting = accepting
        self.handover_file = handover_file
        self.logs_chunk = int(logs_chunk)
        self.logger = logger
        self.clock = clock
        self.payout_setting = str(payout_setting)
        self.payout_wallet, why = payout_wallet(payout_address, self.node, pox.address)
        if why is not None:
            self.logger.error(f"{self.payout_setting} {why}: it names no rewards wallet, nothing is sent for it and the "
                              f"node goes on")
        # The broker the PoX names, in lower case, the zero address for none;
        # farmJoinOf the node and payoutAddressOf the node in lower case as
        # the standing last read them (None: to be read), _payout_reads.
        self.broker_named = ZERO_ADDRESS if broker is None else str(broker.address).lower()
        self.join = None
        self.named = None
        self.out = None
        self.look_at = None
        self.said = {}
        self.templates = None
        # The offer the node keeps (matching_node.Offer, None for none) as
        # the last look that read it found, and whether a look has read it.
        self.offer = None
        self.offer_read = False
        # Whether the tick in progress is the idle loop's, whether the wallet
        # holds less than MINIMUM_GAS_AT_START, and the order's run it is
        # made in (RunFacts, None in the idle loop), as its caller told it.
        self.idle = False
        self.wallet_short = False
        self.run = None
        # Whether others place orders on the offer the node keeps
        # (others_place), and its id where it is AVAILABLE and accepts
        # reserved orders (None else), as the last look read it.
        self.others = False
        self.reserved_offer = None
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

    def tick(self, holding=(), idle=False, wallet_short=False, run=None):
        """One call of the idle loop (`idle`), or of an order's run (`run`,
        RunFacts), `holding` the reasons the node takes no order and
        `wallet_short` whether the wallet holds less than
        MINIMUM_GAS_AT_START: the send still out is looked at ('sent' while
        it is waiting or out, but a requestHandover the queue holds waiting
        at the time of a look, which is taken out and asked anew on the
        look's head; a command's send that ended unmined ends the command,
        answered; one the queue holds no more is mined where the chain holds
        what it did, _landed); else, at its time, a look: the node's own
        withdrawal or its setPayoutAddress standing.json names out that this
        process did not ask (_withdrawal_held, _naming_held), the money
        command whose request stands (_asked),
        whose send its file names out the look waits for while the queue
        holds it waiting or out (_out_held, 'sent'), the reading (read), its
        step (decide) and the step's send asked for, a money command's
        written into its request file first, the node's own withdrawal and
        its setPayoutAddress into
        standing.json first, or the command's answer written, or the record
        step's tick, which a record in force whose renewal is due also gets
        with no order and no test running, asked to renew where a setting
        changed or the offer was cancelled for it. Returns the step's kind,
        'sent', 'idle' or 'wait' (a read failed, said)."""
        self.holding = tuple(holding)
        self.idle = bool(idle)
        self.wallet_short = bool(wallet_short)
        self.run = run
        now = self.clock()
        if self.out is not None:
            status = self.sender.status(self.out.key)
            if status is not None and status.state in (sends.WAITING, sends.OUT):
                if not self._asked_anew(status, now):
                    return 'sent'
            else:
                out = self.out
                if out.step.kind in MONEY_SENDS + HANDOVER_SENDS:
                    try:
                        status = self._landed() if status is None else self._moved(status)
                    except ReadEnd as e:
                        self._say('read', f"The standing waits: what its send {out.key} carried was not read ({e})")
                        return 'wait'
                self.out = None
                if status is not None and status.state == sends.MINED:
                    self._mined(out, status)
                else:
                    self._end(out, status)
                    return 'idle'
        elif self.look_at is not None and now < self.look_at:
            return 'idle'
        self.look_at = now + LOOK_SECONDS
        try:
            kept = self._withdrawal_held() or self._naming_held()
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
        self.announcing = (matching_node.Offer(step.args[0], True, 0, step.args[1])
                           if step is not None and step.kind == 'announce' else None)
        self.pause_held = 'hold' in topics
        if step is None:
            return 'idle'
        if step.kind == 'record':
            self.record_tick()
            return 'record'
        if step.kind == 'answer':
            self._answer(step.args[0])
            return 'answer'
        if step.kind in MONEY_SENDS + HANDOVER_SENDS:
            self._put_out(step, reading)
        key, status = self._ask(step, reading)
        self.out = Out(step, key, reading)
        if status.state == sends.MINED:
            try:
                status = self._moved(status)
            except ReadEnd as e:
                self._say('read', f"The standing waits: what its send {key} carried was not read ({e})")
                return 'wait'
            self.out = None
            self._mined(Out(step, key, reading), status)
        return step.kind

    def requests_tick(self, holding, run=None):
        """The standing's tick in an order's run (`run`, RunFacts), so that a
        command asked during an order is taken within its wait: tick, with
        the reasons `holding()` gives, where an operator's request stands
        unanswered in its request file (--leave, --withdraw, --unbond,
        --handover; request_path) or a send of the standing is out; None
        otherwise, nothing read."""
        if self.out is None and (self.request_folder is None
                                 or all(read_request(self._path(command)) is None for command in COMMANDS)):
            return None
        return self.tick(holding(), run=run)

    def _asked_anew(self, status, now):
        """Whether the standing's send, waiting or out (`status`), is a
        requestHandover the queue holds waiting at the time of a look, taken
        out (sends.Sender.drop) and out of its request file, so that the
        look asks it anew on its head: a send the queue holds keeps the call
        of its ask."""
        if self.out.step.kind != 'requestHandover' or status.state != sends.WAITING:
            return False
        if self.look_at is not None and now < self.look_at:
            return False
        if not self.sender.drop(self.out.key):
            return False
        self.out = None
        write_into(self._path(HANDOVER), out=None)
        return True

    def _end(self, out, status):
        """What a send of the standing that ended unmined (`status`, None
        where the queue holds it no more) leaves: the line of an ended send,
        and the next look in LOOK_SECONDS; a command's answered (_ended); a
        refusal of the commitment, of the node's own
        withdrawal or of its setPayoutAddress, refused at its estimate or
        reverted, kept in
        standing.json with what it was decided on; the node's own withdrawal
        or its setPayoutAddress no more out in standing.json; farmJoinOf
        read again after a setPayoutAddress."""
        self.look_at = self.clock() + LOOK_SECONDS
        self._say('send', f"The standing's send {out.key} ended {status.state if status is not None else 'unknown'}"
                          f"{f' ({status.reason})' if status is not None and status.reason else ''}; "
                          f"the state is read again in {LOOK_SECONDS} s")
        refused = status is not None and status.state in (sends.REFUSED, sends.REVERTED)
        if out.step.kind in MONEY_SENDS + HANDOVER_SENDS:
            self._ended(out, status)
        if out.step.kind == 'commit' and refused:
            self.file.update(commitRefused=[status.reason or status.state] + commit_state(out.reading))
        if out.step.kind == WITHDRAWAL:
            payee, balance = out.step.args
            self.file.update(withdrawal=None, withdrawRefused=([status.reason or status.state, payee.lower(), balance]
                                                               if refused else self.file['withdrawRefused']))
        if out.step.kind == PAYOUT:
            self.join = None
            self.file.update(naming=None, payoutRefused=([status.reason or status.state] + self.file['naming'][1:]
                                                         if refused else self.file['payoutRefused']))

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

    def _naming_held(self):
        """The setPayoutAddress standing.json names asked and not ended where
        this process holds no send of the standing (a process started
        again): the queue's send under its key, waiting or out, is the
        standing's send again and followed to its end before anything else
        is asked ('sent'): where it names the setting's wallet or the node
        itself, asked with its call and its test; where it names another,
        the setting having changed or naming none, taken off its nonce
        (sends.Sender.cancel), said at WARNING with both addresses, and
        looked at again at the next pass while the queue holds it waiting.
        Mined, it is counted (_mined) and the look goes on (None); ended, it
        ends (_end, 'idle'); not held, it is taken out of standing.json and
        the look goes on. None where standing.json names none, or names one
        not of its form, which is taken out."""
        kept = self.file['naming']
        if self.out is not None or kept is None:
            return None
        formed = (isinstance(kept, list) and len(kept) == 3 and all(isinstance(part, str) for part in kept)
                  and Web3.is_address(kept[1]))
        status = self.sender.status(kept[0]) if formed else None
        if status is None:
            self.file.update(naming=None)
            return None
        key, wallet = kept[0], Web3.to_checksum_address(kept[1])
        out = Out(Step(PAYOUT, (wallet,)), key, None)
        if status.state == sends.MINED:
            self._mined(out, status)
            return None
        if status.state not in (sends.WAITING, sends.OUT):
            self._end(out, status)
            return 'idle'
        if wallet.lower() in (self.node, str(self.payout_wallet).lower()):
            self._want_naming(key, wallet)
        elif self.sender.cancel(key):
            self.logger.warning(f"setPayoutAddress({wallet}), sent before the agent was started again, is taken back: "
                                f"{self.payout_setting} names {self.payout_wallet or 'no wallet'}. A transfer of 0 "
                                f"from the node to itself is signed at its nonce, and the standing sends nothing else "
                                f"before one of the two is mined")
        else:
            self.look_at = None
            return 'sent'
        self.out = out
        return 'sent'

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
        """The Reading at the head, at or past seen() and the newest header
        of the order's run the look is made in (RunFacts); pox_client.NotYet
        where the RPC's head is below it. The payout address and its ledger
        balance are read where the look found a --withdraw request standing,
        and at a look of the idle loop with WITHDRAW_ABOVE_WEI above 0, with
        farmJoinOf the node, for its own withdrawal; both for its rewards
        wallet as _payout_reads says; a --handover's reads
        where its request stands (_handover_reading); the params() of the
        broker of an acceptance that stands (accepting)."""
        seen = self.seen()
        if self.run is not None and self.run.head is not None:
            seen = max(seen, int(self.run.head.number))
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
        named = self._payout_reads(block, withdrawing or own, own)
        if withdrawing or own:
            other = named.lower() != self.node
            named_ledger = view('balanceOfLedger', named, block=block) if other else ledger
            if withdrawing and other:
                payout, payout_ledger = named, named_ledger
            if own:
                account, account_ledger = named, named_ledger
                joined = bool(self.join.joined)
        commitment = broker = None
        if self._reserved():
            commitment, broker = view('commitmentOf', self.node, block=block), view('params', block=block)
        handover = (self._handover_reading(block) if self.asked is not None and self.asked.command == HANDOVER
                    else None)
        accepting = self.accepting()
        claim = view('params', block=block, at=accepting.record['broker']) if stands(accepting) else None
        return Reading(head, self.matching.params(head.timestamp), record, offers, bond, terms, ledger, allowance,
                       tokens, view('nodeStanding', self.node, block=block), self.matching.own_period(block),
                       orders, paid, payout, payout_ledger, commitment, broker, account, account_ledger, joined,
                       handover, named, self.join, claim)

    def _payout_reads(self, block, asked, join_asked):
        """payoutAddressOf the node at `block`, None where the look needs it
        not, farmJoinOf the node read beside it into `join`. The first is
        read where the look asks it (`asked`), with a wallet to name
        (payout_wallet) and while the join is left behind (left_behind); the
        second where the look asks it (`join_asked`), at the standing's first
        look (each handle binds a standing over the broker the PoX names
        then), after a setPayoutAddress of the node, where payoutAddressOf
        answers another address than at its last read, and, with a wallet to
        name, while it answers the node. standing.json's refusal of a
        setPayoutAddress is taken out where payoutAddressOf answers another
        address than it was decided on."""
        def payout():
            return str(self.client.view('payoutAddressOf', self.node, block=block))

        def behind():
            return self.join is not None and left_behind(self.join, self.broker_named)
        named = payout() if asked or self.payout_wallet is not None or behind() else None
        if (join_asked or self.join is None
                or (named is not None and (named.lower() != self.named
                                           or (self.payout_wallet is not None and named.lower() == self.node)))):
            self.join = self.client.view('farmJoinOf', self.node, block=block)
            if named is None and behind():
                named = payout()
        if named is not None:
            self.named = named.lower()
            refused = self.file['payoutRefused']
            if isinstance(refused, list) and refused[2:] != [self.named]:
                self.file.update(payoutRefused=None)
        return named

    def _reserved_run(self):
        """The order's run the look is made in where it is of a reserved
        order whose windows are read (RunFacts), None otherwise."""
        run = self.run
        if (run is None or run.windows is None or run.windows.reserved is not True or run.windows.owner is None
                or run.end is None):
            return None
        return run

    def _handover_reading(self, block):
        """The HandoverReading at `block` of the reserved order the look's
        run runs, None where no reserved order runs: every read of its data
        owner (orderReservation, reservationOf, templateOf, orderEndSlot,
        commitmentOf, params, farmOf, and farmRewardOf the node's farm where
        it has one), the token's allowance of it and balance, and the PoX's
        resultGasOf, orderTerms and keeperCreditOf(order, 0) of the order."""
        run = self._reserved_run()
        if run is None:
            return None
        owner, order, view = str(run.windows.owner), int(run.order), self.client.view
        found = view('orderReservation', order, block=block, at=owner)
        if not found.found:
            return HandoverReading(order, owner)
        rid = int(found.id)
        farm = view('farmOf', self.node, block=block, at=owner)
        reward = (ZERO_ADDRESS if str(farm).lower() == ZERO_ADDRESS
                  else str(view('farmRewardOf', farm, block=block, at=owner)).lower())
        return HandoverReading(order, owner, rid, view('reservationOf', rid, block=block, at=owner),
                               view('templateOf', rid, block=block, at=owner),
                               view('orderEndSlot', order, block=block, at=owner),
                               view('commitmentOf', self.node, block=block, at=owner),
                               view('params', block=block, at=owner), farm,
                               view('allowance', self.node, owner, block=block),
                               view('balanceOf', self.node, block=block), int(run.end),
                               view('resultGasOf', order, block=block), view('orderTerms', order, block=block),
                               view('keeperCreditOf', order, 0, block=block),
                               self.node if reward == ZERO_ADDRESS else reward)

    def _reserved(self):
        """Whether the node's offers accept reserved orders, where the PoX
        names a broker: its <NETWORK>_ACCEPT_RESERVED, and whatever that is
        while the record of an acceptance of a hand-over stands, whose
        successor the broker places under the node's commitment on an offer
        that accepts them."""
        return self.broker is not None and (self.accept_reserved or stands(self.accepting()))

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
        runs (read again at a new record version, where those it runs are
        others than at the last read, an integration test having passed or a
        pass having ended since, and every TEMPLATES_READ_SECONDS), what the tip is computed from (tip(), None
        while a money command stands, whose step is decided without it), the
        hold reasons, POST_BOND, and
        whether a renewal is due (renewal_due), whether no order and no test
        runs, the word the node states, TIP_KEEP_PERCENT, standing.json's
        slot of the last tip change, the reading's slot
        (matching_rules.slot_of the matching's slot length), the money
        command the look found standing, whether the node's offers accept
        reserved orders (_reserved), standing.json's refusal of its
        commitment, what its own withdrawal is decided on (Withdrawal:
        WITHDRAW_ABOVE_WEI, the caller's facts, standing.json's refusal of
        one where it is of its form), what its acceptance of a hand-over
        asks of it, whether the tests of its start are still to run, and
        what the naming of its rewards wallet is decided on (Naming, with
        standing.json's refusal of one where it is of its form; None while
        the queue holds a joinFarm of the node, whose join sets the payout:
        said at DEBUG)."""
        of, now = (int(r.record.version), sorted(self.names())), self.clock()
        if self.templates is None or self.templates[0] != of or now - self.templates[2] >= TEMPLATES_READ_SECONDS:
            self.templates = (of, self.matching.template_mask(of[1]), now)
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
        kept = self.file['payoutRefused']
        naming = Naming(Web3.to_checksum_address(self.node), self.payout_wallet, self.payout_setting,
                        self.broker_named, kept if isinstance(kept, list) and len(kept) == 3 else None)
        if self.sender.holds(JOIN_KEYS):
            self.logger.debug("No rewards wallet is named while the queue holds the node's joinFarm")
            naming = None
        return Held(self.file['offer'], tuple(refused) if refused is not None else None, self.templates[1], tip,
                    self.holding, self.post_bond, tuple(tuple(post) for post in self.file['posts']), due, free,
                    stated, renewing, self.leaving, self.keep_percent, self.file['tipSlot'], slot, self.asked,
                    self._reserved(), self.file['commitRefused'], withdrawal, self.accepting(),
                    bool(self.tests_pending()), naming)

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
        self.reserved_offer = (kept[0] if kept is not None and int(kept[1].status) == AVAILABLE
                               and bool(kept[1].acceptsReservedOrders) else None)
        self.offer_read = True

    # ------------------------------------------------------------ the sends

    def _ask(self, step, r):
        """(key, sends.Status) of the step's send asked of the queue; a
        money command's under a key of the count of those mined
        (standing.json commands), its test whether the chain shows what the
        send carries: the amount moved to the amount being unbonded, nothing
        being unbonded, the payee's ledger balance below the amount."""
        if step.kind == 'announce':
            return self.matching.announce(matching_node.Offer(step.args[0], True, 0, step.args[1]),
                                          percent=r.params.fullBlockPercent)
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
        if step.kind == 'unlist':
            offer_id, tip, ordinal = step.args
            return self._want(f"unlist:{offer_id}:{ordinal}", self.pox.functions.setOfferTip(offer_id, tip), 'unlist',
                              at(lambda b: not period_open_on(self.matching.own_period(b), offer_id)))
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
        if step.kind == PAYOUT:
            wallet = step.args[0]
            key = f"{PAYOUT_KEYS}{wallet.lower()}:{self.file['payouts']}"
            self.file.update(naming=[key, wallet.lower(), str(r.named).lower()])
            return self._want_naming(key, wallet)
        if step.kind == WITHDRAWAL:
            payee, balance = step.args
            key = f"{WITHDRAWAL}:{payee.lower()}:{self.file['withdrawals']}"
            self.file.update(withdrawal=[key, payee.lower(), int(balance)])
            return self._want(key, self.pox.functions.withdrawFor(payee), WITHDRAWAL, self._withdrawn(payee, balance))
        if step.kind == 'handoverApprove':
            deposit, owner = step.args[0], Web3.to_checksum_address(r.handover.owner)
            return self._want(self._handover_key(step, r), self.token.functions.approve(owner, deposit),
                              'handoverApprove', at(lambda b: int(view('allowance', node, owner, block=b)) >= deposit))
        if step.kind == 'requestHandover':
            window, owner = step.args[0], Web3.to_checksum_address(r.handover.owner)
            broker = self.client.contract_at('broker', owner)
            call = broker.functions.requestHandover(window['order'], window['fromBlock'], window['toBlock'],
                                                    Web3.to_checksum_address(window['appointee']))

            def recorded(block):
                res = view('reservationOf', window['reservation'], block=block, at=owner)
                return (int(res.handoverFromBlock), int(res.handoverToBlock)) == (window['fromBlock'], window['toBlock'])
            return self._want(self._handover_key(step, r), call, 'requestHandover', at(recorded))
        resources, tip, templates, reserved = step.args
        before = {i for i, _ in r.offers}
        return self._want(f"offer:{self.file['adds']}", self.pox.functions.addDPRequestV2(
            tuple(resources[name] for name in RESOURCE_FIELDS), tip, templates, reserved), 'offer',
            at(lambda b: bool({int(i) for i in view('recordOf', node, block=b).offerIds} - before)))

    def _want(self, key, call, kind, test):
        return key, self.sender.want(key, call, kind, test)

    def _want_naming(self, key, wallet):
        """(key, sends.Status) of setPayoutAddress(wallet) asked of the queue
        under `key`, its test that the PoX pays what the node earns to
        `wallet` and no join is left behind at the block (None where either
        is not read)."""
        def named(block):
            view = self.client.view
            try:
                return (str(view('payoutAddressOf', self.node, block=block)).lower() == wallet.lower()
                        and not left_behind(view('farmJoinOf', self.node, block=block), self.broker_named))
            except ReadEnd:
                return None
        return self._want(key, self.pox.functions.setPayoutAddress(wallet), PAYOUT, named)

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
        a setPayoutAddress counted, no more out, its refusal cleared and
        farmJoinOf to be read again, its line said,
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
        elif kind in MONEY_SENDS + HANDOVER_SENDS:
            self._count_out(status)
        elif kind == 'commit':
            self.file.update(block=block, commitRefused=None)
        elif kind == PAYOUT:
            self.file.update(block=block, payouts=int(self.file['payouts']) + 1, naming=None, payoutRefused=None)
            self.join = None
            wallet = out.step.args[0]
            kept = ("" if wallet.lower() == self.node else "; the ledger balance the node itself holds from before "
                                                           "stays the node's, and --withdraw pays it")
            self.logger.info(f"setPayoutAddress({wallet}) is mined (block {status.block}): the PoX pays what the node "
                             f"earns to {'the node' if wallet.lower() == self.node else 'that wallet'}{kept}")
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
        and answered with what stays: the offer and the bond posted; while
        the record of an acceptance of a hand-over stands, its state
        (accepted_state), for which the offer stands; where
        the look is made in the run of a reserved order (_reserved_run), with
        that order served to its end, the deposit of handoverGasDepositWei
        that --handover would have the node's wallet pay the broker, and, for
        a node of no farm, the open hand-over's suspension
        (openHandoverSuspensionSeconds), read of its data owner. The leave
        asks nothing of a broker."""
        if self.request_folder is None or read_request(self._path(LEAVE)) is None:
            return
        answer = {'leaving': True, 'bond': int(r.bond.amount), 'unbonding': int(r.bond.unbonding)}
        run = self._reserved_run()
        if run is not None:
            owner = str(run.windows.owner)
            params = self.client.view('params', block=r.head.number, at=owner)
            farm = str(self.client.view('farmOf', self.node, block=r.head.number, at=owner))
            answer['reserved'] = {'order': int(run.order), 'deposit': int(params.handoverGasDepositWei),
                                  'open': farm.lower() == ZERO_ADDRESS,
                                  'suspension': int(params.openHandoverSuspensionSeconds)}
        with _leaving_lock:
            _leaving.add(self._path(LEAVE))
        kept = kept_offer(r.offers, self.file['offer'])
        answer['offer'] = None if kept is None else {'id': kept[0], 'status': int(kept[1].status)}
        accepting = self.accepting()
        if stands(accepting):
            answer['acceptance'] = accepted_state(r, accepting)
        write_answer(self._path(LEAVE), answer)
        self.logger.info(f"A --leave request is taken: the node leaves this network until the agent ends; its "
                         f"bond of {r.bond.amount} stays posted"
                         + (f"; reserved order {run.order} is served to its end" if run is not None else ""))

    def _asked(self):
        """The Asked of the first command of ASKED_COMMANDS whose request
        stands unanswered in its file, None for none."""
        if self.request_folder is None:
            return None
        for command in ASKED_COMMANDS:
            record = read_request(self._path(command))
            if record is not None:
                request = record.get('request')
                return Asked(command, record.get('out'), list(record.get('sent', [])),
                             request if isinstance(request, dict) else {})
        return None

    def _out_held(self):
        """Whether the send the command's request file names out, which a
        handle or a process started again has not followed, is waiting or
        out in the queue; mined, or held by the queue no more with the chain
        holding what it did (_landed), it is counted
        (_count_out); ended or not
        held, it is taken out of the file and the state decides again. The
        Asked is read again."""
        status = self.sender.status(self.asked.out['key'])
        if status is not None and status.state in (sends.WAITING, sends.OUT):
            return True
        status = self._landed() if status is None else self._moved(status)
        if status is not None and status.state == sends.MINED:
            self._count_out(status)
        else:
            write_into(self._path(self.asked.command), out=None)
        self.asked = self._asked()
        return False

    def _landed(self):
        """The Status MINED of the command's send its request file names out
        where the queue holds it no more and the chain holds what it did:
        of a money command's the PoX's log (_money_landed); with no receipt
        and the newest header's block, of requestHandover the window of its
        blocks recorded on the reservation at that header, of its approve
        the allowance of the data owner. The
        queue keeps a mined send RPC_REPLICA_LAG_BLOCKS blocks, fewer than
        pass between two ticks of an order's run on some chains. None where
        the chain does not hold it, or the file names another send; a read
        that gives no answer raises its ReadEnd."""
        record = read_request(self._path(self.asked.command))
        out = None if record is None else record.get('out')
        if isinstance(out, dict) and out.get('send') in MONEY_LOGS:
            return self._money_landed(out)
        if not isinstance(out, dict) or out.get('send') not in HANDOVER_SENDS:
            return None
        window = out.get('window') or {}
        owner = window.get('owner') or out.get('owner')
        if owner is None:
            return None
        owner = Web3.to_checksum_address(owner)
        seen = self.sender.last_mined(owner if window else self.token.address)
        block = (self.client.at_or_past(seen) if seen else self.client.header()).number
        if window:
            r = self.client.view('reservationOf', window['reservation'], block=block, at=owner)
            holds = (int(r.handoverFromBlock), int(r.handoverToBlock)) == (window['fromBlock'], window['toBlock'])
        else:
            holds = int(self.client.view('allowance', self.node, owner, block=block)) >= int(out['amount'])
        return sends.Status(sends.MINED, None, None, int(block), None, None) if holds else None

    def _money_landed(self, out):
        """_landed of the money command's send `out`: the PoX's logs of what
        it moves (MONEY_LOGS), of the node or of the withdrawFor's payee,
        from the block after the head it was asked on (`head`) to the newest
        header. Where one stands the amount the logs name becomes the send's
        in the request file, whatever was asked (another wallet's withdrawFor
        and the payee's own withdraw pay the payee as well), and the Status
        holds the last one's block.
        None where none stands, or the file names no head."""
        if type(out.get('head')) is not int:
            return None
        seen = self.sender.last_mined(self.pox.address)
        newest = (self.client.at_or_past(seen) if seen else self.client.header()).number
        moved = [found for first, last in block_ranges(out['head'] + 1, newest, self.logs_chunk)
                 for found in self.client.money_moved(MONEY_LOGS[out['send']], out.get('payee') or self.node, first, last)]
        if not moved:
            return None
        write_into(self._path(self.asked.command),
                   out=dict(out, amount=sum(int(args['amount']) for args, _, _ in moved)))
        block = moved[-1][1]
        return sends.Status(sends.MINED, None, None, block, {'blockNumber': block, 'status': 1}, None)

    def _moved(self, status):
        """`status` of the send the command's request file names out; where
        it is a money command's and mined, the amount the PoX's logs name is
        written there as the send's: the sum of its logs (MONEY_LOGS) of the
        node, or of the withdrawFor's payee, in its receipt, 0 where that
        holds none (the payee's balance paid by another send first). With no
        receipt read, or the one of the queue's file, which holds no logs,
        they are read from the chain (_money_landed), whose Status is
        answered, and the amount is None where none stands. A read that gives
        no answer raises its ReadEnd, the file as it stood."""
        record = None if self.asked is None else read_request(self._path(self.asked.command))
        out = None if record is None else record.get('out')
        if status.state != sends.MINED or not isinstance(out, dict) or out.get('send') not in MONEY_LOGS:
            return status
        amount = None
        if status.receipt is None or 'logs' not in status.receipt:
            landed = self._money_landed(out)
            if landed is not None:
                return landed
        else:
            amount = sum(int(args['amount']) for args in self.client.money_moved_by(
                MONEY_LOGS[out['send']], out.get('payee') or self.node, status.receipt))
        write_into(self._path(self.asked.command), out=dict(out, amount=amount))
        return status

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

    def _handover_key(self, step, r):
        """The key of a hand-over's send: its kind and the order, which no
        key of the standing's other sends can be."""
        return f"{step.kind}:{r.handover.order}"

    def _put_out(self, step, r):
        """Writes the command's send of `step` into its request file as out,
        before it is asked of the queue: a money command's with whom it pays,
        the amount and the number of the reading's head (`head`), a
        hand-over's approve with the deposit and the data
        owner it approves, its
        requestHandover with the window; the first of a request is said."""
        if step.kind in HANDOVER_SENDS:
            entry = {'key': self._handover_key(step, r), 'send': step.kind}
            entry.update({'amount': int(step.args[0]), 'owner': str(r.handover.owner).lower()}
                         if step.kind == 'handoverApprove' else {'window': step.args[0]})
        else:
            to = step.args[0] if step.kind == 'withdrawFor' else None
            entry = {'key': self._money_key(step, r), 'send': step.kind, 'to': to,
                     'payee': None if to is None else self._payee(step, r), 'amount': int(step.args[-1]),
                     'head': int(r.head.number)}
        write_into(self._path(self.asked.command), out=entry)
        if not self.asked.sent:
            self.logger.info(f"A --{self.asked.command} request is taken: its sends go one at a time, each on "
                             f"the state the one before left")

    def _count_out(self, status):
        """The command's send out, mined (`status`): a money command's
        counted in standing.json (commands), its block the newest, a
        requestHandover's window kept as a record of the node's own
        hand-over (own_handover.record_of, where handover_file is given),
        and moved to its request file's sends with its block, said as the
        block it is mined by (`by`) where no receipt was read."""
        block = int(status.block or 0)
        record = read_request(self._path(self.asked.command))
        out = None if record is None else record.get('out')
        money = not isinstance(out, dict) or out.get('send') in MONEY_SENDS
        self.file.update(block=max(int(self.file['block']), block),
                         commands=int(self.file['commands']) + (1 if money else 0))
        if not isinstance(out, dict):
            return
        if out.get('send') == 'requestHandover' and self.handover_file is not None:
            kept = own_handover.record_of(out.get('window'), block)
            if kept is not None:
                self.handover_file.add(kept)
        sent = {name: value for name, value in out.items() if name != 'head'}
        sent.update({'block': block} if status.receipt is not None else {'block': block, 'by': True})
        write_into(self._path(self.asked.command), sent=list(record.get('sent', [])) + [sent], out=None)

    def _answer(self, answer):
        """Writes the command's answer into its request file and says it,
        the network named by its folder, and, for a hand-over announced
        whose deposit's rest stands below the credit of the successor's
        placement, says that at WARNING; the next look is made at the next
        tick."""
        command = self.asked.command
        write_answer(self._path(command), answer)
        network = os.path.basename(self.request_folder)
        self.logger.info(f"The --{command} request is answered: {answer_text(command, network, answer)}")
        window = answer.get('announced') if command == HANDOVER else None
        if window is not None and short_deposit(window):
            self.logger.warning(f"The hand-over of order {window['order']} (reservation {window['reservation']}) is "
                                f"announced with a deposit of {window['deposit']} wei of the token: "
                                f"{short_text(window)}")
        self.look_at = None

    def _ended(self, out, status):
        """The answer of the command whose send `out` ended unmined
        (`status`, None where the queue holds it no more): the send, its end
        and its reason (of a requestHandover that reverted, the broker's
        reason of the same send read by eth_call at its block, where it
        gives one), the sends mined before it and the amount being unbonded
        of the reading it was decided on."""
        record = read_request(self._path(self.asked.command)) or {}
        reason = None if status is None else status.reason
        if out.step.kind == 'requestHandover' and status is not None and status.state == sends.REVERTED:
            reason = self._reverted_reason(out.step.args[0], out.reading.handover.owner, status.block)
        self._answer({'sent': list(record.get('sent', [])), 'unbonding': int(out.reading.bond.unbonding),
                      'withdrawableAt': int(out.reading.bond.withdrawableAt),
                      'ended': {'send': out.key, 'state': status.state if status is not None else 'unknown',
                                'reason': reason}})

    def _reverted_reason(self, window, owner, block):
        """The broker's reason of requestHandover of `window` from the node
        read by eth_call at `block` (the block that reverted it), None where
        it answers or the read gives no answer."""
        try:
            self.client.simulate('requestHandover', window['order'], window['fromBlock'], window['toBlock'],
                                 Web3.to_checksum_address(window['appointee']), sender=self.node, block=block,
                                 at=owner)
        except Refused as e:
            return e.reason
        except ReadEnd:
            return None
        return None


# The leave files whose --leave request was taken in this process.
_leaving = set()
_leaving_lock = threading.Lock()


def request_path(base_path, command):
    """node/<network>/<command>.json: the request of the operator's command
    `command` (COMMANDS) and the running agent's answer."""
    return os.path.join(str(base_path), f'{command}.json')


def write_request(path, requested_at, request=None):
    """Writes a request, of what it names (`request`, a mapping: a
    --handover's appointee), replacing any earlier file."""
    write_beside(path, json.dumps({'request': dict(request or {}), 'requested_at': int(requested_at)}))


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
    HANDOVER: ("Asks the running agent to announce a hand-over window of the reserved order it runs: the token's "
               "approve of the deposit where needed, then requestHandover on the order's reservation broker",
               'the network of the reserved order'),
}


def appointee(text):
    """The appointee `text` of --appoint, 0x and 40 hex digits,
    checksummed; argparse.ArgumentTypeError for another text."""
    if not (isinstance(text, str) and len(text) == 42 and text[:2] in ('0x', '0X')
            and all(c in '0123456789abcdefABCDEF' for c in text[2:])):
        raise argparse.ArgumentTypeError(f"{text!r} is no address (0x and 40 hex digits)")
    return Web3.to_checksum_address('0x' + text[2:].lower())


def command_arguments(command, argv):
    """The arguments of `etny-node.py --<command> --network <name>`, the
    command one of COMMANDS, and --handover's `--appoint <node>`: a
    Namespace with network (and appoint, None where not given); SystemExit
    with code 2 on another command line, an appointee that is no address
    among it, as argparse ends."""
    description, network = COMMAND_HELP[command]
    parser = argparse.ArgumentParser(prog=f'etny-node.py --{command}', description=description)
    parser.add_argument(f'--{command}', action='store_true', required=True)
    parser.add_argument('-n', '--network', required=True, help=network)
    if command == HANDOVER:
        parser.add_argument('--appoint', type=appointee, default=None,
                            help='the node appointed the successor (0x and 40 hex digits); none: no appointee')
    return parser.parse_args(argv)


def command_request(command, arguments):
    """What the request of `command` names, of its `arguments`
    (command_arguments): a --handover's appointee, nothing else."""
    if command == HANDOVER and arguments.appoint is not None:
        return {'appoint': arguments.appoint}
    return {}


def utc(t):
    """The unix time `t` as a UTC date and time."""
    return time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(int(t)))


def mined_text(entry):
    """The block a command's send is mined in, or by, where it was read from
    the chain's state with no receipt (`by`: the block of that read)."""
    return f"{'by' if entry.get('by') else 'in'} block {entry['block']}"


def sent_text(entry):
    """What a money command's send mined (Asked's sent entry) did, as the
    PoX's logs of it state (Standing._moved, _money_landed): the amount 0
    where its receipt holds none, None where none was read."""
    amount, block = entry['amount'], f"{'by ' if entry.get('by') else ''}block {entry['block']}"
    if not amount:
        what = f"withdrawFor({entry['payee']})" if entry['send'] == 'withdrawFor' else entry['send']
        return f"{what} is mined ({block}) and {'its amount is not read' if amount is None else 'moved nothing'}"
    if entry['send'] == 'unbond':
        return f"unbond moved {amount} of the bonded amount to the amount being unbonded ({block})"
    if entry['send'] == 'withdrawBond':
        return f"withdrawBond credited the {amount} unbonded to the node's ledger balance ({block})"
    whom = "the node's wallet" if entry['to'] == 'node' else "the payout address"
    return f"the PoX paid {amount} to {whom} {entry['payee']} from its ledger balance ({block})"


def open_text(reservation, suspension):
    """What follows an open hand-over, of a node of no farm that names no
    appointee."""
    return (f"it is an open hand-over: after it the broker suspends the node from reserved orders for {suspension} s "
            f"and excludes it from reservation {reservation} to its end")


def short_deposit(window):
    """Whether the rest of the deposit of the hand-over the window `window`
    announced (handover_step's window) stands below the credit of the
    successor's placement before the broker divides it by the gas level."""
    return 'rest' in window and int(window['rest']) < int(window['placeCredit'])


def short_text(window):
    """What a rest of the deposit below the credit of the successor's
    placement (short_deposit) leaves that placement's sender."""
    paid = "nothing" if int(window['rest']) == 0 else f"at most the rest, {window['rest']} wei"
    return (f"the rest of {window['rest']} wei stands below the {window['placeCredit']} wei of the credit of the "
            f"successor's placement before the broker divides it by the gas level of the order's template version: "
            f"the sender of that placement is credited {paid}")


def deposit_text(window):
    """What the deposit of the hand-over the window `window` announced pays
    (deposit_terms), as the answer states it."""
    paid = f"the node's wallet paid the broker a deposit of {window['deposit']} wei of the token"
    if 'rest' not in window:
        return paid
    text = (f"{paid}: {window['share']} wei of it are the result's share, which the order's booking moves into the "
            f"reservation's allocation where its result lands at or after fromBlock and the PoX paid for it; the "
            f"rest, {window['rest']} wei, pays, each credit at most what is left of it, the broker's credits of the "
            f"sends of the node's own window: the placement of its successor (at most {window['placeCredit']} wei), "
            f"the failure of a node that accepted the hand-over and was not placed on, and a failure of the order "
            f"itself; what is left of it returns to {window['returnsTo']}, and a window that passes its toBlock "
            f"without the order's result in it leaves the node none of the deposit")
    return text + (f"; {short_text(window)}" if short_deposit(window) else "")


def handover_text(network, answer):
    """The line of the running agent's answer `answer` to --handover on
    `network`: the window announced with what its deposit pays, or why
    none is."""
    window = answer.get('announced')
    if window is not None:
        whom = f"appointee {window['appointee']}" if window['appointee'] != ZERO_ADDRESS else "no appointee"
        return (f"the hand-over of order {window['order']} is announced on {network} {mined_text(window)}: "
                f"blocks {window['fromBlock']} to {window['toBlock']}, projected to {utc(window['fromTime'])} and "
                f"{utc(window['toTime'])}, about the slot {utc(window['slot'])}; {whom}; {deposit_text(window)}"
                + (f"; {open_text(window['reservation'], window['suspension'])}" if window['open'] else ""))
    refused = answer.get('refused')
    none = "; no hand-over is announced and the order is served to its end"
    if refused == 'none':
        return (f"no reserved order runs on {network} (none runs, a spot order runs, or the windows of the order that "
                f"runs are not read yet); no hand-over is announced")
    if refused == 'reservation':
        return f"the broker {answer['owner']} names no reservation of order {answer['order']}{none}"
    if refused == 'current':
        return f"order {answer['order']} is not the current order of its reservation {answer['reservation']}{none}"
    if refused == 'recorded':
        return (f"a window is recorded for order {answer['order']}, blocks {answer['fromBlock']} to "
                f"{answer['toBlock']}{none}")
    if refused == 'cooldown':
        return f"the broker admits no hand-over of the node before {utc(answer['after'])}{none}"
    if refused == 'slot':
        if answer['rule'] == 'window span invalid':
            why = (f"the broker's handoverWindowBlocks {answer['span']} is below its handoverWindowMinBlocks "
                   f"{answer['least']}")
        elif answer['rule'] == 'no slot in window':
            why = f"the slot {utc(answer['slot'])} is not below the order's end slot {utc(answer['bound'])}"
        else:
            why = (f"the window of the slot {utc(answer['slot'])} ends at {utc(answer['toTime'])}, and with the "
                   f"broker's handoverSeconds after it past the order's end {utc(answer['end'])}")
        return f"no slot fits order {answer['order']} ({answer['rule']}): {why}{none}"
    if refused == 'tokens':
        return (f"the wallet holds {answer['tokens']} wei of the token, fewer than the deposit of {answer['deposit']} "
                f"the broker pulls from it; nothing is sent")
    ended = answer.get('ended') or {}
    reason = f" ({shown(str(ended['reason']))})" if ended.get('reason') else ""
    return f"--handover on {network} ended: its send {ended.get('send')} ended {ended.get('state')}{reason}{none}"


def acceptance_text(found):
    """The acceptance of a hand-over that stands as an answer names it
    (`found`, accepted_state)."""
    return (f"its acceptance of the hand-over of order {found['order']} (reservation {found['reservation']}) stands, "
            f"the successor due at block {found['dueBlock']} (about {utc(found['dueAt'])}) and the window over after "
            f"block {found['toBlock']} (about {utc(found['toAt'])})")


def leave_offer_text(offer, found):
    """What --leave's answer states of the node's offer (`offer`, {id,
    status}, None for none) and of its acceptance of a hand-over that stands
    (`found`, accepted_state, None for none), for which the offer stays."""
    after = ' after its order' if offer is not None and offer['status'] == BOOKED else ''
    if found is None:
        return "it holds no offer" if offer is None else f"offer {offer['id']} is cancelled{after}"
    if found['kept']:
        what = f"offer {offer['id']} stays{after}" if offer else "the offer added for it, none standing, stays"
        text = (f"it can be withdrawn no more: {what}, unlisted, until the successor is placed or block "
                f"{found['toBlock']} has passed, and a successor placed is served to its end")
    else:
        what = (f"offer {offer['id']} is cancelled{after and after + ' and'} once the withdrawal is mined" if offer
                else "no offer stands and none is added meanwhile")
        text = (f"it is withdrawn while its claim is open: {what}; a withdrawal the broker refuses leaves the "
                f"acceptance standing, and the offer for it")
    return f"{acceptance_text(found)}; {text}; --leave asked again answers what stands then"


def answer_text(command, network, answer):
    """The line of the running agent's answer `answer` to the command
    `command` on `network`, the amounts in token weis: for --withdraw and
    --unbond the sends mined, a send that ended unmined, a refusal, and the
    amount being unbonded with the time --withdraw takes it from; for
    --handover handover_text; for --leave what stays (leave_offer_text), and
    where a reserved
    order runs that it is served to its end and what --handover would
    cost."""
    if command == HANDOVER:
        return handover_text(network, answer)
    if command == LEAVE:
        reserved = answer.get('reserved')
        return (f"the node leaves {network}: it takes no order; "
                f"{leave_offer_text(answer.get('offer'), answer.get('acceptance'))}; "
                + f"its bond of {answer.get('bond')} stays posted on the PoX; the leave holds until the agent ends"
                + (f"; reserved order {reserved['order']} is served to its end, and --handover hands it over "
                   f"sooner: the node's wallet pays the broker a deposit of {reserved['deposit']} wei of the token"
                   + (f", and, the node being of no farm, naming no appointee makes it an open hand-over, after "
                      f"which the broker suspends the node from reserved orders for {reserved['suspension']} s and "
                      f"excludes it from the reservation to its end" if reserved['open'] else "")
                   if reserved else ""))
    if answer.get('refused') == 'leave':
        return (f"--unbond is refused on {network}: the running agent took no --leave there; ask --leave first, "
                f"then --unbond once the node holds no offer")
    if answer.get('refused') == 'acceptance':
        return (f"--unbond is refused on {network}: {acceptance_text(answer['acceptance'])}, and the broker places the "
                f"successor on a bonded node alone; ask --unbond again once --leave answers no acceptance and no offer")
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
