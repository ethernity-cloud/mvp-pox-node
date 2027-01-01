"""matching_node.MatchingNode (MATCHING-DESIGN.md section 7) on a chain that
FakeChain stands in for: the heartbeat once per slot at the node's offset at
43,200 and 3,600 seconds, its two legs, the announce as the heartbeat, its
pause after an end, a stale heartbeat at once and its gas limit; the
parameter sets read at a changed count and the last one read again while
it is not in force; the pause and the hold list; the ban; and the rewards
wallet and the farm join."""
import logging
from types import SimpleNamespace

import pytest
from eth_utils import to_checksum_address

import matching
import matching_node
import matching_rules as rules
import sends

LOG = logging.getLogger("test")
WALLET = "0x" + "33" * 20
ZERO = "0x" + "00" * 20
POX = "0x" + "ee" * 20
BROKER = "0x" + "55" * 20
OLD_BROKER = "0x" + "56" * 20
FARM = "0x" + "44" * 20
SETTINGS = matching_node.Settings(minimum_score_hold=True, beat_gas_allowance=690000)


def params(**overrides):
    base = dict(effectAt=0, claims=True, fitPercent=20, maxSteps=8, maxRounds=5, fullBlockPercent=90, settleMax=1,
                pendingMax=16, correctionMaxEntries=16, stepBlocks=1, leadBlocks=1, banSlots=60, gain=137,
                missUnits=1918, lateUnits=548, bandWidth=1000, minListedSeconds=60, maxRequestAgeSeconds=86400,
                startTimeoutSeconds=900, minPauseSeconds=3600, servingGraceSeconds=3600,
                correctionWindowSeconds=86400, correctionAskSeconds=3600, fullWindowSeconds=120,
                fetchTrySeconds=600, heldMarginSeconds=300, nodeFaultCodes=0, defaultFaultCodes=0,
                ambiguousCodes=0, runBilledCodes=0, messageMaxBytes=20971520, fileMaxBytes=104857600,
                limitSeconds=60, limitBlocks=12, inputSeconds=60, inputBlocks=12, allowanceSeconds=60,
                allowanceBlocks=12, membersSeconds=120, membersBlocks=24)
    base.update(overrides)
    return matching.Parameters(**base)


def period_words(p):
    first = (p.start | (p.to << 32) | (p.to_block << 64) | (p.dp_request_id << 112) | (p.gflops << 160)
             | (p.cpu << 176) | (p.mem << 184) | (p.storage << 192) | (p.bandwidth << 200) | (p.tz_mask << 208)
             | (p.end_reason << 224) | (p.ordinal << 232))
    second = p.tip | (p.chain_first << 128) | (p.enclave_memory << 152) | (p.epc_units << 160)
    return first, second


class FakeChain:
    """PoxMatching's and the PoX's state as the standing reads it, at any
    block: the parameter sets, the node's periods, standing and record, its
    wallet and farm join, and the sends the node asks for as the queue
    answers them: each mined at once while `status` is 1, else ending in
    `status` (a state of sends), and the gas limit its rule gives at the
    estimate `estimates`, recorded with its urgency."""

    def __init__(self, me, slot_seconds=43200, head=1000, t=1795008231, parameter_sets=None):
        self.me = matching.address_text(me)
        self.slot = slot_seconds
        self.head = head
        self.times = {}
        self.t = t
        self.gas = {}
        self.sets = parameter_sets or [params()]
        self.set_reads = []
        self.periods = {}
        self.score, self.age, self.banned_until = 24700, 1, 0
        self.counts = True
        self.pending = 0
        self.minimum = False
        self.sent = []
        self.marked = []
        self.statuses = {}
        self.status = 1
        self.seen_block = 0
        self.reads = []
        self.payout = self.me
        self.estimates = 80000
        self.join = (ZERO, ZERO, False)
        self.approvals = {}
        self.broker = BROKER

    # --- the chain
    def head_number(self):
        return self.head

    def block(self, n):
        return {'number': n, 'timestamp': self.times.get(n, self.t - (self.head - n) * 5),
                'gasUsed': self.gas.get(n, 1_000_000), 'gasLimit': 10_000_000}

    def mine(self, blocks=1, seconds=5):
        for _ in range(blocks):
            self.head += 1
            self.t += seconds
            self.times[self.head] = self.t

    # --- PoxMatching
    def slot_seconds(self):
        return self.slot

    def parameter_set_count(self):
        return len(self.sets)

    def parameter_set(self, index):
        self.set_reads.append(index)
        return self.sets[index]

    def template(self, key):
        return (0, 1)

    def current_period(self, node, block='latest'):
        periods = self.periods.get(matching.address_text(node), [])
        return period_words(periods[-1]) if periods else (0, 0)

    def standing(self, block='latest'):
        self.reads.append(('standing', block))
        return self.score, self.age, self.banned_until

    def beat_counts(self, block='latest'):
        return self.counts

    def record(self, block='latest'):
        return (0, 0, 0, 0, 0, self.pending, 0)

    def minimum_on(self):
        return self.minimum

    def payout_of(self, block='latest'):
        return self.payout

    def farm_join(self):
        return self.join

    def farm_approval(self, wallet):
        return self.approvals.get(matching.address_text(wallet), ZERO)

    def broker_address(self):
        return self.broker

    def pox_address(self):
        return POX

    # --- sends
    def function(self, name, *args):
        return (name, args)

    def pox_function(self, name, *args):
        return ('pox.' + name, args)

    def want(self, key, fn, kind, test, gas=None, urgent=False, percent=0):
        held = self.statuses.get(key)
        if held is not None and held.state in sends.HELD:
            if urgent:
                self.marked.append(key)
            return held
        limit = gas(self.estimates) if callable(gas) else None
        self.sent.append((fn[0], fn[1], limit, urgent))
        if self.status == 1:
            self.mine()
            answer = sends.Status(sends.MINED, len(self.sent) - 1, "0x" + "ab" * 32, self.head, {'status': 1}, None)
        else:
            answer = sends.Status(self.status, None, None, None, None, None)
        self.statuses[key] = answer
        return answer

    def status_of(self, key):
        return self.statuses.get(key)

    def seen(self):
        return self.seen_block

    def names(self):
        return [s[0] for s in self.sent]

    # --- the state a test writes
    def announce(self, node, dp, tip=10**17):
        node = matching.address_text(node)
        periods = self.periods.setdefault(node, [])
        if periods and periods[-1].to == 0:
            self.leave(node, matching.END_REPLACED)
        periods.append(matching.Period(len(periods), self.t, 0, 0, 0, dp, 4, 8, 40, 100, 250, 64, 1, tip, 0, 0))

    def leave(self, node, reason):
        node = matching.address_text(node)
        p = self.periods[node][-1]
        self.periods[node][-1] = p._replace(to=self.t, to_block=self.head, end_reason=reason)


ME = "0x" + "0a" * 20


def node_on(chain, settings=SETTINGS, address=ME):
    return matching_node.MatchingNode(chain, address, settings, LOG)


def offer(dp=7, available=True, tip=10**17, mask=1):
    return matching_node.Offer(dp, available, tip, mask)


# -------------------------------------------------------- the heartbeat

@pytest.mark.parametrize("slot_seconds", [43200, 3600])
def test_one_heartbeat_per_slot_from_the_nodes_offset(slot_seconds):
    offset = rules.beat_offset(ME, slot_seconds)
    chain = FakeChain(ME, slot_seconds=slot_seconds, head=900, t=41550 * slot_seconds + offset - 10)
    chain.announce(ME, 7)
    chain.mine(2, 1)
    node = node_on(chain)
    node.start()
    chain.t = 41550 * slot_seconds + offset - 1
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False) == 'idle'
    chain.t += 1
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False) == 'beat'
    assert chain.names() == ['beat']
    assert node.heartbeat_tick(offer(), False) == 'idle'
    # The next slot: once more from the offset.
    chain.t = 41551 * slot_seconds + offset
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False) == 'beat'
    assert chain.names() == ['beat', 'beat']


def beat_node(**chain_state):
    chain = FakeChain(ME, slot_seconds=3600, head=900, t=41550 * 3600 + 1799)
    chain.announce(ME, 7)
    chain.mine(2, 1)
    for k, v in chain_state.items():
        setattr(chain, k, v)
    node = node_on(chain)
    node.start()
    return chain, node


def test_the_template_bits_of_names_are_those_of_the_registered_ones():
    chain, node = beat_node()
    assert node.template_mask(["ecld-nodenithy-matching"]) == 1
    chain.template = lambda key: (3, 1) if key == matching.keccak(b"etny-pynithy-testnet") else None
    assert node.template_mask(["etny-pynithy-testnet", "unregistered"]) == 1 << 3


@pytest.mark.parametrize("mask", [1, 1 << 3, 1 | 1 << 3])
def test_the_heartbeats_announce_names_the_template_bits_the_offer_is_announced_with(mask):
    chain, node = beat_node(counts=False)
    chain.leave(ME, matching.END_BUSY)
    assert node.heartbeat_tick(offer(mask=mask), False) == 'announce'
    assert chain.sent[0][:2] == ('announce', (7, mask))


def test_a_counted_slot_and_a_ban_send_nothing():
    chain, node = beat_node(age=0)
    assert node.heartbeat_tick(offer(), False) == 'done'
    chain, node = beat_node(banned_until=10**10)
    assert node.heartbeat_tick(offer(), False) == 'banned'
    assert node.is_banned()
    assert chain.sent == []


def test_a_node_with_no_period_announces_and_the_announce_is_the_heartbeat():
    chain, node = beat_node(counts=False)
    chain.leave(ME, matching.END_BUSY)
    assert node.heartbeat_tick(offer(), False) == 'announce'
    assert chain.sent[0][:2] == ('announce', (7, 1))
    assert node.heartbeat_tick(offer(), False) == 'idle'


def test_no_heartbeat_while_holding_or_without_an_offer():
    chain, node = beat_node(counts=False)
    chain.leave(ME, matching.END_PAUSED)
    assert node.heartbeat_tick(offer(), True) == 'wait'
    assert node.heartbeat_tick(None, False) == 'wait'
    assert chain.sent == []


def test_the_heartbeats_gas_limit_carries_the_settlement_allowance_while_claims_are_pending():
    chain, node = beat_node(pending=3)
    node.heartbeat_tick(offer(), False)
    assert chain.sent[0][2] == 80000 + 690000
    chain, node = beat_node(pending=0)
    node.heartbeat_tick(offer(), False)
    assert chain.sent[0][2] == 80000


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.mark.parametrize("end", [sends.REVERTED, sends.LOST, sends.REFUSED])
def test_a_heartbeat_whose_send_ended_is_asked_for_again_after_a_pause_that_grows_to_60_s_with_no_count(end):
    chain, node = beat_node(status=end)
    node.clock = clock = Clock()
    assert node.heartbeat_tick(offer(), False) == 'failed'
    pauses = []
    for _ in range(25):
        waited = 0
        while node.heartbeat_tick(offer(), False) == 'paused':
            clock.t += 1
            waited += 1
        pauses.append(waited)
    assert pauses[:6] == [5, 10, 20, 40, 60, 60] and set(pauses[6:]) == {60}
    assert len(chain.sent) == 26
    chain.status = 1
    assert node.heartbeat_tick(offer(), False) == 'paused'
    clock.t += 60
    assert node.heartbeat_tick(offer(), False) == 'beat'
    assert not hasattr(rules, 'BEAT_ATTEMPTS_PER_SLOT')
    # The next slot starts with no pause.
    chain.status = end
    chain.t = 41551 * 3600 + 1799
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False) == 'failed'
    assert node.heartbeat_tick(offer(), False) == 'paused'
    clock.t += 5
    assert node.heartbeat_tick(offer(), False) == 'failed'


def test_a_node_whose_last_heartbeat_is_two_slots_old_sends_at_once_before_its_offset():
    offset = rules.beat_offset(ME, 3600)
    assert offset > 10
    chain, node = beat_node(age=2)
    chain.t = 41550 * 3600 + 1
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False) == 'beat'
    # One slot old: the next slot's heartbeat waits for the offset, its
    # standing read once in the slot.
    chain.age = 1
    chain.t = 41551 * 3600 + 1
    chain.times[chain.head] = chain.t
    reads = len(chain.reads)
    assert node.heartbeat_tick(offer(), False) == 'idle'
    assert node.heartbeat_tick(offer(), False) == 'idle'
    assert len(chain.reads) == reads + 1 and len(chain.sent) == 1


def test_a_heartbeat_waits_for_no_receipt_and_is_looked_at_again_at_the_next_tick():
    chain, node = beat_node(status=sends.WAITING)
    assert node.heartbeat_tick(offer(), False) == 'sent'
    assert node.heartbeat_tick(offer(), False) == 'sent'
    assert len(chain.sent) == 1 and chain.marked == []
    # In the last quarter of its slot the send it waits on becomes urgent.
    chain.t = 41550 * 3600 + 2800
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False) == 'sent'
    assert chain.marked == ["beat:41550"]
    chain.statuses["beat:41550"] = sends.Status(sends.MINED, 0, "0x" + "ab" * 32, chain.head, None, None)
    assert node.heartbeat_tick(offer(), False) == 'beat'
    assert node.heartbeat_tick(offer(), False) == 'idle' and len(chain.sent) == 1


def test_a_heartbeat_in_the_last_quarter_is_urgent():
    chain, node = beat_node()
    node.heartbeat_tick(offer(), False)
    assert chain.sent[0][3] is False
    chain, node = beat_node()
    chain.t = 41550 * 3600 + 2800
    chain.times[chain.head] = chain.t
    node.heartbeat_tick(offer(), False)
    assert chain.sent[0][3] is True


def test_the_heartbeat_reads_nothing_below_the_block_of_its_last_send_mined():
    chain, node = beat_node()
    chain.seen_block = chain.head + 1
    assert node.heartbeat_tick(offer(), False) == 'wait'
    assert chain.reads == [] and chain.sent == []
    chain.seen_block = chain.head
    assert node.heartbeat_tick(offer(), False) == 'beat'
    assert chain.reads[0] == ('standing', chain.head - 1)


def test_the_adapter_names_the_block_of_the_last_send_to_poxmatching_mined():
    seen = {"0x" + "5a" * 20: 1203}
    sender = SimpleNamespace(last_mined=lambda to: seen.get(to))
    adapter = matching_node.ChainAdapter(None, SimpleNamespace(address="0x" + "5a" * 20), None, ME, sender)
    assert adapter.seen() == 1203
    seen.clear()
    assert adapter.seen() == 0


# ------------------------------------------------- the parameter sets

def test_nothing_is_sent_before_the_first_sets_effect_at(caplog):
    # beat_node's chain time is 41550 x 3600 + 1799, its heartbeat due.
    effect_at = 41550 * 3600 + 3000
    chain, node = beat_node(sets=[params(effectAt=effect_at)], counts=False)
    chain.leave(ME, matching.END_BUSY)
    caplog.set_level(logging.INFO)
    assert node.params() is None
    for _ in range(3):
        assert node.heartbeat_tick(offer(), False) == 'idle'
    assert chain.sent == []
    assert sum("no parameter set of PoxMatching is in force" in m for m in caplog.messages) == 1
    chain.t = effect_at
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False) == 'announce'
    assert chain.names() == ['announce']


def test_the_set_in_force_is_the_last_whose_effect_at_has_passed():
    first, pending = params(effectAt=0, maxSteps=8), params(effectAt=41550 * 3600 + 3000, maxSteps=3)
    chain, node = beat_node(sets=[first, pending])
    assert node.params() == first
    assert node.params(41550 * 3600 + 3000) == pending


def test_a_replaced_pending_set_is_read_again_and_a_set_in_force_is_not():
    effect_at = 41550 * 3600 + 3000
    chain, node = beat_node(sets=[params(effectAt=0), params(effectAt=effect_at, maxSteps=3)])
    assert chain.set_reads == [0, 1]
    replaced = params(effectAt=effect_at + 600, maxSteps=5)
    chain.sets = [chain.sets[0], replaced]
    node.read_sets()
    assert node.sets == chain.sets and chain.set_reads == [0, 1, 1]
    assert node.params(effect_at + 600).maxSteps == 5
    # Once the last set is in force it is read no more.
    chain.t = effect_at + 600
    chain.times[chain.head] = chain.t
    node.read_sets()
    assert chain.set_reads == [0, 1, 1]


def test_a_set_is_read_by_its_fields_names_and_a_set_of_other_fields_is_refused():
    from collections import namedtuple
    p = params(maxSteps=3, membersBlocks=7)
    # The struct of the release answers its 40 fields; their order is not read.
    answer = namedtuple("ParameterSet", list(reversed(matching.PARAMETER_FIELDS)))(*reversed(p))
    assert len(matching.PARAMETER_FIELDS) == 40 and matching.parameters_of(answer) == p
    assert matching.parameters_of(p._asdict()) == p
    unknown = namedtuple("ParameterSet", matching.PARAMETER_FIELDS + ("newField",))(*p, 1)
    lacking = namedtuple("ParameterSet", matching.PARAMETER_FIELDS[:-1])(*p[:-1])
    for refused in (unknown, lacking, tuple(p)):
        with pytest.raises(matching.UnknownParameters):
            matching.parameters_of(refused)
    with pytest.raises(matching.UnknownParameters) as named:
        matching.parameters_of(unknown)
    assert "newField" in str(named.value)
    # A set of other fields read from PoxMatching ends the read; nothing is
    # sent.
    chain, node = beat_node()
    chain.parameter_set = lambda index: matching.parameters_of(unknown)
    chain.sets = chain.sets + [params(effectAt=1)]
    with pytest.raises(matching.UnknownParameters):
        node.read_sets()
    assert chain.sent == []


def test_an_added_set_is_read_at_the_next_read():
    chain, node = beat_node(sets=[params(effectAt=0)])
    added = params(effectAt=41550 * 3600 + 3000, maxSteps=2)
    chain.sets = chain.sets + [added]
    node.read_sets()
    assert node.sets == chain.sets and chain.set_reads == [0, 0, 1]


# ------------------------------------------------- the pause and holds

def test_the_pause_of_an_open_period_is_asked_under_its_ordinal():
    chain, node = beat_node()
    key, status = node.pause(0)
    assert key == "pause:0" and status.state == sends.MINED and chain.names() == ['pause']


def test_the_hold_below_the_runners_default_minimum_stands_under_claims_alone():
    chain, node = beat_node(score=4999, minimum=True)
    assert node.hold_reasons(False, 0, 0, 80) == ["its score is below the runner's default minimum"]
    chain.score = 5000
    assert node.hold_reasons(False, 0, 0, 80) == []
    off = node_on(chain, SETTINGS._replace(minimum_score_hold=False))
    off.read_sets()
    chain.score = 0
    assert off.hold_reasons(False, 0, 0, 80) == []
    chain.score = 5000
    assert node.hold_reasons(False, 80, 100, 80) == ['the fee it would offer is near its fee ceiling']
    assert node.hold_reasons(True, 0, 0, 80) == ['the task slot is taken on another network']
    # With claims off the score holds nothing.
    chain, node = beat_node(score=0, minimum=True, sets=[params(claims=False)])
    assert node.hold_reasons(False, 0, 0, 80) == []


def test_the_hold_list_names_every_reason_in_its_order():
    chain, node = beat_node(score=0, minimum=True)
    assert node.hold_reasons(True, 80, 100, 80, wallet_short=True, no_registry_image=True, store_unprepared=True,
                             environment_unprepared=True, leaving=True, no_tested_las=True,
                             store_users_unmade=True) == [
        'the task slot is taken on another network', 'docker holds no registry image',
        'docker holds no tested LAS of a trustedzone it runs', "the object store's bucket is not prepared",
        "the object store's users of the enclaves are not made", 'the enclave environment is not prepared',
        'the wallet holds less than MINIMUM_GAS_AT_START', 'the fee it would offer is near its fee ceiling',
        'the node leaves this network', "its score is below the runner's default minimum"]


def test_the_hold_of_a_node_without_a_tested_las_names_the_setting_that_runs_no_test():
    chain, node = beat_node()
    assert node.hold_reasons(False, 0, 0, 80, no_tested_las=True, tests_skipped=True) == [
        'docker holds no tested LAS of a trustedzone it runs; SKIP_INTEGRATION_TEST runs no test that would keep one']
    assert node.hold_reasons(False, 0, 0, 80, tests_skipped=True) == []


# ------------------------------------------------------------ the wallet

def standing_node():
    chain = FakeChain(ME, slot_seconds=3600, head=2000, t=3600 * 500)
    chain.announce(ME, 7)
    chain.mine(2, 5)
    node = node_on(chain)
    node.start()
    return chain, node


def test_the_rewards_wallet_is_named_once_and_never_changed():
    chain, node = standing_node()
    assert node.payout_tick('') == 'none'
    assert node.payout_tick(WALLET) == 'set'
    assert chain.sent[-1][:2] == ('pox.setPayoutAddress', (WALLET,))
    chain.payout = WALLET
    assert node.payout_tick(WALLET) == 'none'
    chain.payout = "0x" + "44" * 20
    assert node.payout_tick(WALLET) == 'differs'
    assert len(chain.sent) == 1


@pytest.mark.parametrize("setting", [ZERO, POX])
def test_a_rewards_wallet_setting_the_pox_refuses_sends_nothing(caplog, setting):
    chain, node = standing_node()
    caplog.set_level(logging.ERROR)
    assert node.payout_tick(setting) == 'refused'
    assert node.payout_tick(setting) == 'refused'
    assert chain.sent == []
    assert sum("the PoX refuses it" in m for m in caplog.messages) == 1


@pytest.mark.parametrize("stored, setting, named", [
    (ZERO, WALLET, WALLET), (ME, WALLET, WALLET), (ZERO, '', ME), (ME, '', ME)])
def test_a_join_left_behind_by_a_broker_replacement_is_undone_by_the_node(stored, setting, named):
    # The join stored zero or the node itself and was reported by a broker
    # the PoX no longer names: the node's setPayoutAddress undoes it, naming
    # the setting, else the node (OD31 A).
    chain, node = standing_node()
    chain.join = (stored, OLD_BROKER, True)
    chain.payout = "0x" + "77" * 20
    assert node.payout_tick(setting) == 'recovered'
    # web3 encodes an address argument only in its checksum form.
    assert chain.sent[-1][:2] == ('pox.setPayoutAddress', (to_checksum_address(named),))


def test_a_join_left_behind_that_stored_another_wallet_is_named_not_sent(caplog):
    chain, node = standing_node()
    caplog.set_level(logging.WARNING)
    chain.join = (WALLET, OLD_BROKER, True)
    chain.payout = "0x" + "77" * 20
    assert node.payout_tick(WALLET) == 'left'
    assert node.payout_tick(WALLET) == 'left'
    assert chain.sent == []
    assert sum("changePayoutAddress" in m and f"broker {BROKER}" in m for m in caplog.messages) == 1


def test_a_join_the_named_broker_reported_is_left_to_the_farm():
    chain, node = standing_node()
    chain.join = (ZERO, BROKER, True)
    chain.payout = "0x" + "77" * 20
    assert node.payout_tick(WALLET) == 'differs'
    assert chain.sent == []


def test_the_farm_join_reads_the_wallet_and_its_approval():
    chain, node = standing_node()
    assert node.farm_join_ready(FARM) == (True, matching.address_text(ME))
    chain.payout = WALLET
    assert node.farm_join_ready(FARM) == (False, WALLET)
    chain.approvals[WALLET] = FARM
    assert node.farm_join_ready(FARM) == (True, WALLET)
    # While a join is stored its wallet is the one stored there, not the
    # farm's reward address the payout points at.
    other = "0x" + "88" * 20
    chain.join, chain.payout = (other, BROKER, True), "0x" + "77" * 20
    assert node.farm_join_ready(FARM) == (False, other)
    chain.join = (ZERO, BROKER, True)
    assert node.farm_join_ready(FARM) == (True, ZERO)


def test_the_adapter_reads_the_standing_of_poxmatching_and_the_pox():
    # ChainAdapter over contracts whose calls answer what the test sets.
    def contract(answers, address=None):
        def fn(name):
            return lambda *args: SimpleNamespace(call=lambda *a, **k: answers[name](*args))
        return SimpleNamespace(address=address, functions=SimpleNamespace(**{n: fn(n) for n in answers}))
    matching_contract = contract({
        'slotSeconds': lambda: 3600, 'parameterSetCount': lambda: 1,
        'parameterSet': lambda i: params(), 'nodeStanding': lambda node: (24700, 1, 0),
        'beatCounts': lambda node: True, 'minimumOn': lambda: False,
        'recordOf': lambda node: (1, 2, 3, 4, 5, 6, 7), 'periodsOf': lambda nodes: [5, 6],
        'templateOf': lambda key: ((1 << 48) | (7 << 8) | 3, "provider")})
    pox = contract({'payoutAddressOf': lambda node: WALLET, 'farmJoinOf': lambda node: (ZERO, BROKER, 1),
                    'reservationBrokerAddress': lambda: BROKER}, address=POX)
    w3 = SimpleNamespace(to_checksum_address=lambda a: a)
    adapter = matching_node.ChainAdapter(w3, matching_contract, pox, ME, None)
    assert adapter.slot_seconds() == 3600 and adapter.parameter_set_count() == 1
    assert adapter.parameter_set(0) == params()
    assert adapter.standing() == (24700, 1, 0) and adapter.beat_counts() is True
    assert adapter.record()[5] == 6 and adapter.current_period(ME) == (5, 6)
    assert adapter.template(b"k") == (3, 7)
    assert adapter.payout_of() == WALLET and adapter.farm_join() == (ZERO, BROKER, True)
    assert adapter.broker_address() == BROKER and adapter.pox_address() == POX
