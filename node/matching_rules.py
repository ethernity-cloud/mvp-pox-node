"""The node agent's decisions of PoX 2.0 matching. Every function
is pure over the values the agent reads from the chain and its settings;
matching_node.py reads, decides with them and sends."""
from eth_utils import keccak

import matching

# The runner's default minimum score, 0.50 (spec/matching.md section 13): a
# node below it is approved by no default runner once minimumOn() holds.
DEFAULT_MIN_SCORE = 5000
# The kinds of a correction entry (spec/matching.md section 16 item 27);
# kind 4 is no kind.
CORRECTION_CLAIM = 1
CORRECTION_START = 2
CORRECTION_RESULT = 3
CORRECTION_BEAT = 5
CORRECTION_RECOUNT = 6
# The kinds of a failure record (PoxMatchingState.sol FAIL_*) and the
# correction kind each of an OrderFailed log asks for: never started 2,
# expired with no result 3.
FAIL_LIVENESS = 1
FAIL_NEVER_STARTED = 2
FAIL_BANNED = 3
FAIL_EXPIRED = 4
FAIL_NODE_FAULT = 5
FAIL_NOT_RUN = 6
FAIL_STRIKE = 7
CORRECTION_OF_FAILURE = {FAIL_NEVER_STARTED: CORRECTION_START, FAIL_EXPIRED: CORRECTION_RESULT}
# The kinds of a charge record (PoxMatchingState.sol CHARGE_*).
CHARGE_LATE = 1
CHARGE_MISS = 2
CHARGE_FALSE = 3

# ---------------------------------------------------------------- slots

def slot_of(t, slot_seconds):
    return int(t) // int(slot_seconds)


def beat_offset(address, slot_seconds):
    """The node's offset inside a slot: uint256(keccak256(its 20
    address bytes)) mod (slotSeconds / 2), spreading the nodes over the first
    half of the slot."""
    return int.from_bytes(keccak(matching.address_bytes(address)), 'big') % (int(slot_seconds) // 2)


def beat_due(t, slot_seconds, offset):
    """Whether the heartbeat of the slot of the latest block's time `t` is
    due: `t` at or above slot x slotSeconds + offset."""
    return int(t) >= slot_of(t, slot_seconds) * int(slot_seconds) + int(offset)


def in_last_quarter(t, slot_seconds):
    """Whether `t` lies in the last quarter of its slot."""
    return int(t) - slot_of(t, slot_seconds) * int(slot_seconds) >= 3 * int(slot_seconds) // 4


def beat_action(counts, beat_age_slots, banned, period_open, holding):
    """What the heartbeat of a due slot does: 'banned' while
    the node is banned (nothing is sent); 'done' once the slot's heartbeat is
    counted (nodeStanding's age 0); 'beat' when beatCounts holds; 'announce'
    when the node has no open period and does not hold, the announce being
    the slot's heartbeat; 'wait' otherwise."""
    if banned:
        return 'banned'
    if int(beat_age_slots) == 0:
        return 'done'
    if counts:
        return 'beat'
    if not period_open and not holding:
        return 'announce'
    return 'wait'


# The pause before a heartbeat whose send ended is asked for again: the
# first, doubled at each end in the slot, at most the last, in seconds.
BEAT_PAUSE_FIRST_SECONDS = 5
BEAT_PAUSE_MAX_SECONDS = 60
# A node whose last counted heartbeat is this many slots old or more sends
# the slot's heartbeat at once, not at its offset: from two slots on
# anybody may drop it (dropNode).
BEAT_STALE_SLOTS = 2


def beat_pause(ends):
    """The pause after the `ends`-th end of a heartbeat's send in a slot."""
    return min(BEAT_PAUSE_MAX_SECONDS, BEAT_PAUSE_FIRST_SECONDS * 2 ** (max(1, int(ends)) - 1))


def beat_gas_limit(estimate, pending, allowance):
    """The gas limit of a heartbeat: its estimate, plus `allowance` (the
    network's beat_gas_allowance), for the worst-case settlement of pending
    late claims, while the node has any."""
    return int(estimate) + (int(allowance) if int(pending) > 0 else 0)


def banned(now, banned_until):
    return int(now) < int(banned_until)


# ------------------------------------------------------------- holding

def fee_near_ceiling(fee, ceiling, percent):
    """Whether the fee the node would offer has reached `percent` of its fee
    ceiling; never without a ceiling."""
    return int(ceiling) > 0 and int(fee) * 100 >= int(ceiling) * int(percent)


def below_default_minimum(minimum_on, score, hold_on):
    """Whether the node holds while default runners approve none of its
    claims: the default minimum on and its score below 5,000, unless
    the operator switched the hold off."""
    return bool(hold_on) and bool(minimum_on) and int(score) < DEFAULT_MIN_SCORE


# The reasons of hold_reasons that the task slot is taken on another network
# and that the node leaves the network.
SLOT_ELSEWHERE = 'the task slot is taken on another network'
LEAVING = 'the node leaves this network'


def hold_reasons(slot_elsewhere, near_ceiling, below_minimum, wallet_short=False, no_registry_image=False,
                 store_unprepared=False, environment_unprepared=False, leaving=False, no_tested_las=False,
                 store_users_unmade=False, tests_skipped=False, tested_las_unanswered=False):
    """The reasons the node takes no order, in one list: the
    task slot taken on another network, docker holding no registry image or
    no tested LAS of a trustedzone the node runs, which names the setting
    where the node runs no integration test (`tests_skipped`), docker giving
    no answer whether it holds them, the object store's bucket not prepared, its users of the enclaves not
    made, the enclave environment not prepared, the
    wallet under MINIMUM_GAS_AT_START, the fee it would offer near its
    ceiling, a leave, and its score below the runners' default minimum;
    empty where none stands."""
    reasons = []
    if slot_elsewhere:
        reasons.append(SLOT_ELSEWHERE)
    if no_registry_image:
        reasons.append('docker holds no registry image')
    if no_tested_las:
        reasons.append('docker holds no tested LAS of a trustedzone it runs'
                       + ('; SKIP_INTEGRATION_TEST runs no test that would keep one' if tests_skipped else ''))
    if tested_las_unanswered:
        reasons.append('docker gives no answer whether it holds the tested LASes of the trustedzones it runs')
    if store_unprepared:
        reasons.append("the object store's bucket is not prepared")
    if store_users_unmade:
        reasons.append("the object store's users of the enclaves are not made")
    if environment_unprepared:
        reasons.append('the enclave environment is not prepared')
    if wallet_short:
        reasons.append('the wallet holds less than MINIMUM_GAS_AT_START')
    if near_ceiling:
        reasons.append('the fee it would offer is near its fee ceiling')
    if leaving:
        reasons.append(LEAVING)
    if below_minimum:
        reasons.append("its score is below the runner's default minimum")
    return reasons


# -------------------------------------------------------------- claims

def encode_steps(steps):
    """A claim's `steps` (spec/matching.md section 3): the step stated for
    round r in bits 4r to 4r + 3, `steps` the list of rounds 0 to the
    current one."""
    word = 0
    for r, s in enumerate(steps):
        if not 0 <= int(s) <= 15:
            raise ValueError(f"a stated step of round {r} is {s}")
        word |= int(s) << (4 * r)
    return word


def stated_step(turn):
    """The step a claim states for a round from the node's turn in it:
    its mandate step, 0 when it holds none or the period in
    force at it ended in it or before it other than by replacement."""
    if turn is None or not turn.eligible or not turn.matches or turn.excused:
        return 0
    return turn.mandate_step


def mandated_send_ready(read_block, step, round_block, params, claim_ahead_blocks):
    """Whether a node mandated for `step` sends its claim at a read of block
    `read_block`: once it has read the block claimAheadBlocks + 1
    blocks before the first block of its step, or any later block."""
    first = matching.first_block_of_step(step, round_block, params)
    return int(read_block) >= first - (int(claim_ahead_blocks) + 1)


def nodes_ahead(turn, max_steps, mandates, in_list, matching_entries):
    """The matching nodes that hold no mandate in the round and stand
    before the node (`ahead` of unmandated_claim_ready): for a node of the
    list, from the counts of its
    turn over its whole band; for a node not in the list, every matching
    entry of the roll less the M mandates."""
    if not in_list:
        return max(0, int(matching_entries) - int(mandates))
    above = turn.match_above
    ahead = above + turn.fit_before + turn.rest_before
    if above < max_steps:
        left = max_steps - above
        in_band = min(turn.fit_before, left) + min(turn.rest_before, max(0, left - turn.fit_in_band))
    else:
        in_band = 0
    return ahead - min(max_steps, above) - in_band


def unmandated_claim_ready(step_now, mandates, ahead, spread_nodes, stand_limit, standing_ahead):
    """Whether a node that matches, has no claim and holds no mandate in the
    current round claims: the mandates are exhausted (stepNow > M); its
    place has come (stepNow >= M + 1 + ahead / claimSpreadNodes, off at 0);
    fewer than claimStandLimit approvable claims of nodes ahead of it stand
    (off at 0)."""
    if int(step_now) <= int(mandates):
        return False
    if int(spread_nodes) > 0 and int(step_now) < int(mandates) + 1 + int(ahead) // int(spread_nodes):
        return False
    if int(stand_limit) > 0 and int(standing_ahead) >= int(stand_limit):
        return False
    return True


def adds_pending(stated, step_of_block):
    """Whether a claim stating `stated` (one step per round, the last the
    current round's) mined at step `step_of_block` of the current round
    enters the node's pending list: it is mined after the step it
    states for the current round, or states a step in an earlier round."""
    current = int(stated[-1]) if stated else 0
    return (current != 0 and int(step_of_block) > current) or any(int(s) != 0 for s in stated[:-1])


def late_passed(stated, end_step, fill_cut):
    """The steps a late claim stated at `stated` lets pass
    (spec/matching.md section 11): E - s with
    E = min(the end step, the fill's cut) when the cut applies (`fill_cut`,
    step(fill.claimBlock) + 1, None otherwise)."""
    end = int(end_step) if fill_cut is None else min(int(end_step), int(fill_cut))
    return end - int(stated) if int(stated) and end > int(stated) else 0


def late_units(passed, params):
    return min(params.missUnits, params.lateUnits * int(passed))


def fill_cut(fill_node, fill_step, fill_round, fill_claim_block, node, stated, rnd, round_block, params):
    """The fill's cut of a late count: step(fill.claimBlock) + 1 when
    the request was filled in round `rnd` by another node whose step there
    is above 0 and below `stated`; None otherwise."""
    if fill_node is None or int(fill_round) != int(rnd):
        return None
    if matching.address_text(fill_node) == matching.address_text(node):
        return None
    if not 0 < int(fill_step) < int(stated):
        return None
    return matching.step_at(int(fill_claim_block), round_block, params) + 1


def recount_due(recorded_units, units_on_fill):
    """Whether a kind 6 entry asks the recount of a late charge: the
    charge counted again on the fill record's step is lower."""
    return int(units_on_fill) < int(recorded_units)


# ------------------------------------------------------ the full blocks

def block_full(gas_used, gas_limit, percent):
    return int(percent) != 0 and int(gas_used) * 100 >= int(gas_limit) * int(percent)


def window_full(blocks, percent):
    """The members' test of a window (spec/matching.md section 12):
    full when it holds no block, or when every block used at least
    fullBlockPercent of its gas limit (never with fullBlockPercent 0)."""
    if not blocks:
        return True
    return int(percent) != 0 and all(block_full(b['gasUsed'], b['gasLimit'], percent) for b in blocks)


def time_window(blocks, end, window_seconds):
    """The blocks of a window of kinds 2, 3 and 5 that ends at `end`:
    end - fullWindowSeconds <= timestamp < end."""
    return [b for b in blocks if int(end) - int(window_seconds) <= int(b['timestamp']) < int(end)]


def full_streak(blocks, percent):
    """How many of the last blocks read, newest last, used at least
    `percent` of their gas limit without a break."""
    streak = 0
    for b in reversed(blocks):
        if not block_full(b['gasUsed'], b['gasLimit'], percent):
            break
        streak += 1
    return streak


def full_block_price(price, streak, ceiling):
    """The gas price of a transaction with a deadline while blocks are full:
    from the first full block read the price doubles at each block
    that stays full, up to the fee ceiling; the price itself without a full
    block or without a ceiling above it."""
    if int(streak) <= 0 or int(ceiling) <= int(price):
        return int(price)
    return min(int(ceiling), int(price) * 2 ** int(streak))


def failure_charged(word):
    """Whether a failure record (failureOf's word, PoxMatchingState.Failure:
    `charged` in bits 112 to 119) holds a charge added to its slot's sum,
    the admission of a correction of kinds 2 and 3 whatever the cap let it
    take (spec/matching.md section 16 item 13)."""
    return (int(word) >> 112) & 255 != 0


def charged_in_taken(word):
    """The units a node's charges of one slot took from its score
    (chargedInOf's word, PoxMatchingState.ChargedIn: sum in bits 0 to 31,
    taken in bits 32 to 47, failures in bits 48 to 79)."""
    return (int(word) >> 32) & 0xFFFF


def beat_correction_admitted(slot, slot_seconds, banned_until):
    """Whether a kind 5 entry for heartbeat slot `slot` can be admitted: the
    slot ended after the end of the node's ban (`banned_until`), as
    PoxMatching tests at the ask and at the vote (spec/matching.md section
    16 item 26: a ban in force through the slot, or recorded since it, set
    the score to 0)."""
    return int(banned_until) < (int(slot) + 1) * int(slot_seconds)


def correction_entry(kind, request_id=0, rnd=0, step=0, order_id=0, slot=0):
    """A correction entry word (spec/matching.md section 16 item 27): kind <<
    248; kinds 1 and 6 | uint48(doRequestId) << 16 | uint8(round) << 8 |
    uint8(step); kinds 2 and 3 | uint48(orderId); kind 5 | uint32(slot).
    Any other kind raises ValueError."""
    word = int(kind) << 248
    if kind in (CORRECTION_CLAIM, CORRECTION_RECOUNT):
        return word | (int(request_id) & (2**48 - 1)) << 16 | (int(rnd) & 255) << 8 | (int(step) & 255)
    if kind in (CORRECTION_START, CORRECTION_RESULT):
        return word | (int(order_id) & (2**48 - 1))
    if kind == CORRECTION_BEAT:
        return word | (int(slot) & matching.UINT32_MAX)
    raise ValueError(f"no correction kind {kind}")


class CorrectionBook:
    """The entries the node asks to have corrected: each with the time from
    which the contract admits it no more (its
    record's time plus correctionWindowSeconds). due() gives at most
    correctionMaxEntries of them once correctionAskSeconds have passed since
    the last list, at most once an hour; an entry stays until the window
    closes, a Corrected log names it or PoxMatching refuses it (a
    ChargeSkipped log naming it, at the ask or at the vote), so a list that
    failed, an entry found late and one the validators did not vote on go in
    a later list."""

    def __init__(self):
        self.entries = {}
        self.last_ask = None

    def add(self, entry, until):
        self.entries[int(entry)] = max(int(until), self.entries.get(int(entry), 0))

    def corrected(self, entry):
        self.entries.pop(int(entry), None)

    def drop(self, entry):
        """Removes an entry PoxMatching refused; True when the book held it."""
        return self.entries.pop(int(entry), None) is not None

    def beat_entries(self):
        """The book's kind 5 entries."""
        return [e for e in self.entries if e >> 248 == CORRECTION_BEAT]

    def due(self, now, ask_seconds, max_entries):
        for entry in [e for e, until in self.entries.items() if until < int(now)]:
            del self.entries[entry]
        if not self.entries:
            return []
        if self.last_ask is not None and int(now) < self.last_ask + int(ask_seconds):
            return []
        return sorted(self.entries, key=lambda e: self.entries[e])[:int(max_entries)]

    def asked(self, now, entries):
        """Records a list sent at `now`; a kind 6 entry, recounted at the ask,
        leaves the book."""
        self.last_ask = int(now)
        for entry in entries:
            if int(entry) >> 248 == CORRECTION_RECOUNT:
                self.entries.pop(int(entry), None)


# ----------------------------------------------------- the farm join

def farm_wallet(join, payout_of):
    """The node's wallet as onFarmJoin and approveFarm read it: the payout
    stored at its farm join while one is stored (`join`, farmJoinOf's
    (payout, broker, joined)), its stored payout (payoutAddressOf, the node
    itself while none is) otherwise."""
    payout, _, joined = join
    return payout if joined else payout_of


def farm_join_ready(wallet, node, approved_farm, farm):
    """Whether the node joins a farm: a node whose wallet
    (farm_wallet) is zero or its own address joins on its own key; any
    other only once that wallet's approveFarm names the farm
    (farmApprovalOf)."""
    wallet = matching.address_text(wallet)
    if int(wallet, 16) == 0 or wallet == matching.address_text(node):
        return True
    return approved_farm is not None and matching.address_text(approved_farm) == matching.address_text(farm)
