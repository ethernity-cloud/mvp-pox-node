"""matching_node.MatchingNode (MATCHING-DESIGN.md section 7) on a chain that
FakeChain stands in for: the copy of the roll rebuilt by one paged scan and
fed from the Beat, Announced, Left and Skipped logs, equal to a rebuild at
the later block (D183); the heartbeat once per slot at the node's offset at
43,200 and 3,600 seconds, its two legs, the refresh before it, the announce
as the heartbeat, its retries and its gas limit; the announce after a tip
change and the pause of a hold; the claim on a settled read with the
round's stamp and the steps of every round, sent ahead by a mandated node,
under 7.6's rule by a node that is not mandated, after a heartbeat when the
pending list is full, never while banned, on a request marked at its add or
on one whose parameter set (requestInfo's parameterSet) the copy does not
hold; the corrections of full blocks and the recount; the skip of an
image, a 33 on a paid class counted once PoxMatching's early33 judges it,
the proof of three nodes and the rewards wallet. The cases of
pox-smart-contract-litvm spec/ranking.json and spec/matching-rank.json are
read at SPEC_COMMIT (tests/litvm_spec.py; the tests that read them skip where
no checkout holds the commit)."""
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_utils import to_checksum_address
from web3 import Web3
from web3.providers.base import BaseProvider

import config
import matching
import matching_node
import matching_rules as rules
from litvm_spec import spec_json

LOG = logging.getLogger("test")
WALLET = "0x" + "33" * 20
ZERO = "0x" + "00" * 20
POX = "0x" + "ee" * 20
BROKER = "0x" + "55" * 20
OLD_BROKER = "0x" + "56" * 20
FARM = "0x" + "44" * 20
SETTINGS = matching_node.Settings(claim_ahead_blocks=2, claim_spread_nodes=8, claim_stand_limit=2,
                                  claim_hold_back=False, claim_marked_images=False, tip_keep_percent=10,
                                  minimum_score_hold=True, beat_gas_allowance=690000, page_entries=3, lag_blocks=1)
# The blocks the copy reads below the head.
LAG = SETTINGS.lag_blocks


def params(**overrides):
    base = dict(effectAt=0, claims=True, fitPercent=20, maxSteps=8, maxRounds=5, fullBlockPercent=90, settleMax=1,
                pendingMax=16, correctionMaxEntries=16, stepBlocks=1, leadBlocks=1, banSlots=60, gain=137,
                missUnits=1918, lateUnits=548, bandWidth=1000, minListedSeconds=60, maxRequestAgeSeconds=86400,
                startTimeoutSeconds=900, minPauseSeconds=3600, servingGraceSeconds=3600,
                correctionWindowSeconds=86400, correctionAskSeconds=3600, fullWindowSeconds=120,
                fetchTrySeconds=600, heldMarginSeconds=300, nodeFaultCodes=0, defaultFaultCodes=0,
                ambiguousCodes=0, runBilledCodes=0)
    base.update(overrides)
    return matching.Parameters(**base)


def period_words(p):
    first = (p.start | (p.to << 32) | (p.to_block << 64) | (p.dp_request_id << 112) | (p.gflops << 160)
             | (p.cpu << 176) | (p.mem << 184) | (p.storage << 192) | (p.bandwidth << 200) | (p.tz_mask << 208)
             | (p.end_reason << 224) | (p.ordinal << 232))
    second = p.tip | (p.chain_first << 128) | (p.enclave_memory << 152) | (p.epc_units << 160)
    return first, second


def roll_word(e):
    return (int(e.node, 16) << 96) | (e.score << 80) | (e.beat_time << 40)


class FakeChain:
    """PoxMatching's state as the driver reads it: the rolls, every node's
    periods and skips, the logs written, the node's account and offer, the
    reader's answers of the requests the test sets, and the transactions
    the driver sends, each mined at once with the status `status`."""

    def __init__(self, me, slot_seconds=43200, head=1000, t=1795008231, parameter_sets=None):
        self.me = matching.address_text(me)
        self.slot = slot_seconds
        self.head = head
        self.times = {}
        self.t = t
        self.gas = {}
        self.sets = parameter_sets or [params()]
        self.rolls = {}
        self.periods = {}
        self.skips = {}
        self.logs = []
        self.score, self.age, self.banned_until = 24700, 1, 0
        self.counts = True
        self.pending = 0
        self.minimum = False
        self.requests = {}
        self.rounds = {}
        self.claim_words = {}
        self.claimer_rows = {}
        self.sent = []
        self.status = 1
        self.receipt_logs = []
        self.fills = {}
        self.charges = {}
        self.payout = self.me
        self.times_of_orders = {}
        self.ambiguous_words = {}
        self.result_times = {}
        self.early_orders = set()
        self.judged_at = []
        self.simulate_refusal = set()
        self.estimates = 80000
        self.request_epc = {}
        self.failure_words = {}
        self.charged_in_words = {}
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

    def blocks_in_time(self, t0, t1, head):
        return [self.block(n) for n in range(0, head + 1) if t0 <= self.block(n)['timestamp'] < t1]

    # --- PoxMatching
    def slot_seconds(self):
        return self.slot

    def parameter_set_count(self):
        return len(self.sets)

    def parameter_sets(self):
        return list(self.sets)

    def template(self, key):
        return (0, 1)

    def roll_lengths(self, slot, block):
        roll = self.rolls.get(slot, {})
        return [len(roll.get(b, [])) for b in range(50)]

    def current(self, node):
        periods = self.periods.get(matching.address_text(node), [])
        return periods[-1] if periods else None

    def current_period(self, node, block=None):
        p = self.current(node)
        return period_words(p) if p else (0, 0)

    def roll_periods(self, slot, band, start, count, image, block):
        out = []
        for e in self.rolls.get(slot, {}).get(band, [])[start:start + count]:
            out.extend([roll_word(e), *self.current_period(e.node), self.skip_word(e.node, image)])
        return out

    def period_at(self, node, ordinal, block):
        return period_words(self.periods[matching.address_text(node)][ordinal])

    def skip_word(self, node, image):
        s = self.skips.get((matching.address_text(node), bytes(image)))
        return 0 if s is None else s.at | (s.until << 32) | (s.prev_at << 64) | (s.prev_until << 96)

    def skip_of(self, node, image, block):
        return self.skip_word(node, image)

    def standing(self):
        return self.score, self.age, self.banned_until

    def beat_counts(self):
        return self.counts

    def record(self):
        return (0, 0, 0, 0, 0, self.pending, 0)

    def minimum_on(self):
        return self.minimum

    def request_info(self, request_id, block):
        return self.requests[request_id](block)

    def round_at(self, request_id, number, block):
        return self.rounds[(request_id, number)]

    def request_image(self, request_id):
        return b"\x6f" * 31, 0

    def stamp(self, request_id):
        return 0, 400, self.request_epc.get(request_id, 0)

    def claimers(self, request_id):
        return self.claimer_rows.get(request_id, [])

    def claims_of(self, request_id, nodes):
        return [self.claim_words.get((request_id, matching.address_text(n)), (0, False)) for n in nodes]

    def fill(self, request_id):
        return self.fills.get(request_id, 0)

    def charge(self, request_id, number):
        return self.charges.get((request_id, number), 0)

    def ambiguous(self, order_id):
        return self.ambiguous_words.get(order_id, 0)

    def failure(self, order_id):
        return self.failure_words.get(order_id, 1 << 112)

    def charged_in(self, slot):
        return self.charged_in_words.get(slot, 0)

    def early33(self, order_id, block):
        self.judged_at.append(block)
        return order_id in self.early_orders

    def result_at(self, order_id, block):
        self.judged_at.append(block)
        return self.result_times.get(order_id, 0)

    def payout_of(self):
        return self.payout

    def farm_join(self):
        return self.join

    def farm_approval(self, wallet):
        return self.approvals.get(matching.address_text(wallet), ZERO)

    def broker_address(self):
        return self.broker

    def pox_address(self):
        return POX

    def order_times(self, order_id):
        return self.times_of_orders[order_id]

    def events(self, names, start, stop, own=False):
        return [log for log in self.logs if log.event in names and start <= log.blockNumber <= stop
                and (not own or matching.address_text(log.args.get('node', '0x' + '00' * 20)) == self.me)]

    def receipt_events(self, receipt, names):
        return [log for log in self.receipt_logs if log.event in names]

    # --- sends
    def function(self, name, *args):
        return (name, args)

    def pox_function(self, name, *args):
        return ('pox.' + name, args)

    def estimate(self, fn):
        return self.estimates

    def simulate(self, fn):
        if fn[0] in self.simulate_refusal:
            raise RuntimeError("execution reverted")

    def transact(self, fn, label, gas, streak):
        self.sent.append((fn[0], fn[1], gas, streak))
        if self.status == 'raise':
            raise RuntimeError("the RPC refused the send")
        self.mine()
        return {'status': self.status, 'blockNumber': self.head}

    def names(self):
        return [s[0] for s in self.sent]

    # --- the state a test writes, with its logs
    def log(self, event, **args):
        self.logs.append(SimpleNamespace(event=event, args=args, blockNumber=self.head, logIndex=len(self.logs)))

    def beat(self, node, score):
        node = matching.address_text(node)
        slot = self.t // self.slot
        band = matching.band_of(score, 1000)
        entries = self.rolls.setdefault(slot, {}).setdefault(band, [])
        entries.append(matching.RollEntry(node, score, self.t))
        self.log('Beat', node=node, slot=slot, score=score, band=band, index=len(entries) - 1)

    def announce(self, node, dp, gflops=250, tip=10**17, memory=8, enclave=64, epc=0):
        node = matching.address_text(node)
        periods = self.periods.setdefault(node, [])
        chain_first = len(periods)
        if periods and periods[-1].to == 0:
            self.leave(node, matching.END_REPLACED)
            chain_first = periods[-1].chain_first
        p = matching.Period(len(periods), self.t, 0, 0, 0, dp, 4, memory, 40, 100, gflops, enclave, 1, tip,
                            chain_first, epc)
        periods.append(p)
        self.log('Announced', node=node, dpRequestId=dp, **{'from': self.t}, cpu=4, memGB=memory, storageGB=40,
                 bandwidth=100, gflops=gflops, tipWei=tip, tzMask=1, enclaveMemoryGB=enclave, epcUnits=epc)

    def leave(self, node, reason):
        node = matching.address_text(node)
        p = self.periods[node][-1]
        self.periods[node][-1] = p._replace(to=self.t, to_block=self.head, end_reason=reason)
        self.log('Left', node=node, reason=reason, at=self.t)

    def skip(self, node, image, until):
        node = matching.address_text(node)
        s = matching.Skip(self.t, until, 0, 0)
        self.skips[(node, bytes(image))] = s
        self.log('Skipped', node=node, imageKey=bytes(image), at=s.at, until=s.until, prevAt=0, prevUntil=0)


ME = "0x" + "0a" * 20
NODES = ["0x%040x" % (i + 1) for i in range(6)]


def node_on(chain, tmp_path, settings=SETTINGS, address=ME):
    return matching_node.MatchingNode(chain, address, settings, LOG, tmp_path / "image_failures.json")


def copies_equal(a, b):
    assert {s: r for s, r in a.rolls.items()} == {s: r for s, r in b.rolls.items()}
    assert {n: [p._replace(chain_first=0) for p in ps] for n, ps in a.periods.items()} == \
        {n: [p._replace(chain_first=0) for p in ps] for n, ps in b.periods.items()}
    assert {k: v for k, v in a.skips.items() if v is not None} == {k: v for k, v in b.skips.items() if v is not None}


def test_the_adapter_names_every_output_of_request_info_in_the_abis_order():
    abi = json.loads(Path(config.match_reader_abi_filepath).read_text())
    names = [o["name"] for e in abi if e.get("name") == "requestInfo" for o in e["outputs"]]
    answer = tuple(range(len(names)))
    adapter = object.__new__(matching_node.ChainAdapter)
    adapter.reader = SimpleNamespace(functions=SimpleNamespace(
        requestInfo=lambda request_id: SimpleNamespace(call=lambda **kwargs: answer)))
    assert adapter.request_info(1, None) == dict(zip(names, answer))
    assert names[-1] == "parameterSet" and len(names) == 21


# ------------------------------------------------------------- the copy

def test_the_copy_fed_from_the_logs_equals_a_rebuild_at_the_later_block(tmp_path):
    chain = FakeChain(ME, slot_seconds=3600, head=500, t=3600 * 100 + 100)
    for i, node in enumerate(NODES[:4]):
        chain.announce(node, 10 + i, epc=8 * i)
        chain.beat(node, 5000 + 100 * i)
    chain.mine(30, 60)
    node = node_on(chain, tmp_path)
    node.start()
    image = b"\x6f" * 31
    node._know_image(image)
    # Logs after the scan: a replacement, a pause and an announce after it, a
    # new node, a skip, and heartbeats of the next slot; the announces state
    # EPC units, which the copy takes from Announced.epcUnits and the rebuild
    # from the period's second word.
    chain.mine(20, 60)
    chain.announce(NODES[0], 20, tip=2 * 10**17, epc=65535)
    chain.leave(NODES[1], matching.END_PAUSED)
    chain.mine(5, 60)
    chain.announce(NODES[4], 30, epc=16)
    chain.beat(NODES[4], 400)
    chain.skip(NODES[2], image, chain.t + 7 * 86400)
    chain.mine(40, 60)
    for n in NODES[:3]:
        chain.beat(n, 6000)
    chain.mine(LAG + 1, 5)
    node.follow()
    fresh = node_on(chain, tmp_path)
    fresh.start()
    fresh._know_image(image)
    copies_equal(node.copy, fresh.copy)
    assert node.copy.block == fresh.copy.block == chain.head - LAG
    assert node.copy.periods[matching.address_text(NODES[0])][-1].epc_units == 65535
    assert node.copy.periods[matching.address_text(NODES[4])][-1].epc_units == 16


def test_the_rebuild_reads_the_periods_an_open_round_can_find_and_no_older(tmp_path):
    chain = FakeChain(ME, slot_seconds=3600, head=500, t=3600 * 100)
    chain.announce(NODES[0], 1)
    chain.t += 86400
    chain.announce(NODES[0], 2)
    chain.t += 3 * 86400
    chain.announce(NODES[0], 3)
    chain.beat(NODES[0], 1000)
    chain.mine(LAG + 1, 5)
    node = node_on(chain, tmp_path)
    node.start()
    ordinals = [p.ordinal for p in node.copy.periods[matching.address_text(NODES[0])]]
    # Ordinal 1 started three days before the oldest open request: it is the
    # period an open round before ordinal 2 finds, and ordinal 0 is never.
    assert ordinals == [1, 2]


# -------------------------------------------------------- the heartbeat

def offer(dp=7, available=True, expired=False, tip=10**17, placed_unstarted=False):
    return matching_node.Offer(dp, available, expired, tip, placed_unstarted)


@pytest.mark.parametrize("slot_seconds", [43200, 3600])
def test_one_heartbeat_per_slot_from_the_nodes_offset(slot_seconds, tmp_path):
    offset = rules.beat_offset(ME, slot_seconds)
    chain = FakeChain(ME, slot_seconds=slot_seconds, head=900, t=41550 * slot_seconds + offset - 10)
    chain.announce(ME, 7)
    chain.mine(LAG + 1, 1)
    node = node_on(chain, tmp_path)
    node.start()
    chain.t = 41550 * slot_seconds + offset - 1
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False, lambda: None) == 'idle'
    chain.t += 1
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False, lambda: None) == 'beat'
    assert chain.names() == ['beat']
    assert node.heartbeat_tick(offer(), False, lambda: None) == 'idle'
    # The next slot: once more from the offset.
    chain.t = 41551 * slot_seconds + offset
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False, lambda: None) == 'beat'
    assert chain.names() == ['beat', 'beat']


def beat_node(tmp_path, **chain_state):
    chain = FakeChain(ME, slot_seconds=3600, head=900, t=41550 * 3600 + 1799)
    chain.announce(ME, 7)
    chain.mine(LAG + 1, 1)
    for k, v in chain_state.items():
        setattr(chain, k, v)
    node = node_on(chain, tmp_path)
    node.start(["ecld-nodenithy-matching"])
    return chain, node


def test_the_announce_names_the_template_bits_of_the_nodes_trustedzones(tmp_path):
    chain, node = beat_node(tmp_path)
    assert node.tz_mask == 1
    chain.template = lambda key: (3, 1) if key == matching.keccak(b"etny-pynithy-testnet") else None
    node.set_trustedzones(["etny-pynithy-testnet", "unregistered"])
    assert node.tz_mask == 1 << 3


def test_a_counted_slot_and_a_ban_send_nothing(tmp_path):
    chain, node = beat_node(tmp_path, age=0)
    assert node.heartbeat_tick(offer(), False, lambda: None) == 'done'
    chain, node = beat_node(tmp_path, banned_until=10**10)
    assert node.heartbeat_tick(offer(), False, lambda: None) == 'banned'
    assert chain.sent == []


def test_an_expired_offer_is_refreshed_before_the_heartbeat(tmp_path):
    chain, node = beat_node(tmp_path, counts=False)
    refreshed = []
    assert node.heartbeat_tick(offer(expired=True), False, lambda: refreshed.append(1)) == 'refresh'
    assert refreshed == [1] and chain.sent == []


def test_a_node_with_no_period_announces_and_the_announce_is_the_heartbeat(tmp_path):
    chain, node = beat_node(tmp_path, counts=False)
    chain.leave(ME, matching.END_BUSY)
    assert node.heartbeat_tick(offer(), False, lambda: None) == 'announce'
    assert chain.sent[0][:2] == ('announce', (7, 1))
    assert node.heartbeat_tick(offer(), False, lambda: None) == 'idle'


def test_no_heartbeat_between_a_placement_and_its_start_row_or_while_holding(tmp_path):
    chain, node = beat_node(tmp_path, counts=False)
    assert node.heartbeat_tick(offer(placed_unstarted=True), False, lambda: None) == 'wait'
    chain.leave(ME, matching.END_PAUSED)
    assert node.heartbeat_tick(offer(), True, lambda: None) == 'wait'
    assert chain.sent == []


def test_the_heartbeats_gas_limit_carries_the_settlement_allowance_while_claims_are_pending(tmp_path):
    chain, node = beat_node(tmp_path, pending=3)
    node.heartbeat_tick(offer(), False, lambda: None)
    assert chain.sent[0][2] == 80000 + 690000
    chain, node = beat_node(tmp_path, pending=0)
    node.heartbeat_tick(offer(), False, lambda: None)
    assert chain.sent[0][2] == 80000


def test_a_failed_heartbeat_is_sent_again_at_each_tick_twenty_times_at_most(tmp_path):
    chain, node = beat_node(tmp_path, status='raise')
    for _ in range(25):
        node.heartbeat_tick(offer(), False, lambda: None)
    assert len(chain.sent) == rules.BEAT_ATTEMPTS_PER_SLOT
    # The slot ended unbeaten: its kind 5 entry needs a full window.
    chain.t = 41551 * 3600 + 3000
    chain.times[chain.head] = chain.t
    chain.status = 1
    node.heartbeat_tick(offer(), False, lambda: None)
    assert 41550 in node.unbeaten


def test_a_heartbeat_in_the_last_quarter_takes_the_full_block_price(tmp_path):
    chain, node = beat_node(tmp_path)
    chain.t = 41550 * 3600 + 2800
    chain.times[chain.head] = chain.t
    for n in range(chain.head - 3, chain.head + 1):
        chain.gas[n] = 9_500_000
    node.heartbeat_tick(offer(), False, lambda: None)
    assert chain.sent[0][3] == 4


# ------------------------------------------------- the parameter sets

def test_nothing_is_sent_before_the_first_sets_effect_at(tmp_path, caplog):
    # beat_node's chain time is 41550 x 3600 + 1799, its heartbeat due.
    effect_at = 41550 * 3600 + 3000
    chain, node = beat_node(tmp_path, sets=[params(effectAt=effect_at)], counts=False)
    chain.leave(ME, matching.END_BUSY)
    caplog.set_level(logging.INFO)
    assert node.params() is None
    for _ in range(3):
        assert node.heartbeat_tick(offer(), False, lambda: None) == 'idle'
        assert node.hold_tick(offer(), []) == 'idle'
    node.unbeaten.add(41549)
    assert node.correction_tick() == 'idle'
    assert chain.sent == []
    assert sum("no parameter set of PoxMatching is in force" in m for m in caplog.messages) == 1
    chain.t = effect_at
    chain.times[chain.head] = chain.t
    assert node.heartbeat_tick(offer(), False, lambda: None) == 'announce'
    assert chain.names() == ['announce']


def test_the_set_in_force_is_the_last_whose_effect_at_has_passed(tmp_path):
    first, pending = params(effectAt=0, maxSteps=8), params(effectAt=41550 * 3600 + 3000, maxSteps=3)
    chain, node = beat_node(tmp_path, sets=[first, pending])
    assert node.params() == first
    assert node.params(41550 * 3600 + 3000) == pending


def test_a_replaced_pending_set_is_read_again(tmp_path):
    effect_at = 41550 * 3600 + 3000
    chain, node = beat_node(tmp_path, sets=[params(effectAt=0), params(effectAt=effect_at, maxSteps=3)])
    replaced = params(effectAt=effect_at + 600, maxSteps=5)
    chain.sets = [chain.sets[0], replaced]
    chain.log('ParametersReplaced', index=1, effectAt=effect_at + 600)
    chain.mine(LAG + 1, 1)
    node.follow()
    assert node.copy.params == chain.sets
    assert node.params(effect_at + 600).maxSteps == 5


# ------------------------------------------------- announce and holds

def test_a_hold_pauses_and_the_announce_waits_out_min_pause(tmp_path):
    chain, node = beat_node(tmp_path)
    assert node.hold_tick(offer(), ['the task slot is taken on another network']) == 'paused'
    chain.leave(ME, matching.END_PAUSED)
    assert node.hold_tick(offer(), []) == 'idle'
    chain.t += 3600
    chain.times[chain.head] = chain.t
    assert node.hold_tick(offer(), []) == 'announced'
    assert chain.names() == ['pause', 'announce']


def test_a_changed_tip_is_announced_again(tmp_path):
    chain, node = beat_node(tmp_path)
    assert node.hold_tick(offer(), []) == 'idle'
    assert node.hold_tick(offer(tip=2 * 10**17), []) == 'announced'


def test_the_hold_below_the_runners_default_minimum(tmp_path):
    chain, node = beat_node(tmp_path, score=4999, minimum=True)
    assert node.hold_reasons(False, False, 0, 0, 80) == ["its score is below the runner's default minimum"]
    chain.score = 5000
    assert node.hold_reasons(False, False, 0, 0, 80) == []
    off = node_on(chain, tmp_path, SETTINGS._replace(minimum_score_hold=False))
    chain.score = 0
    assert off.hold_reasons(False, False, 0, 0, 80) == []
    chain.score = 5000
    assert node.hold_reasons(False, False, 80, 100, 80) == ['the fee it would offer is near its fee ceiling']
    assert node.hold_reasons(True, True, 0, 0, 80) == ['the task slot is taken on another network',
                                                        'its acceptance of a hand-over stands']


# ------------------------------------------------------------- claims

def example_one(tmp_path, me, settings=SETTINGS, read_block=1000, rounds=None):
    """The chain of ranking.json's example-1 (3.8 Example 1) with the node
    `me` one of its five, read at `read_block`."""
    case = next(c for c in spec_json("ranking.json")["cases"] if c["name"] == "example-1")
    p = params(**{k: (int(v) if isinstance(v, str) else v) for k, v in case["parameterSet"].items()})
    chain = FakeChain(me, slot_seconds=43200, head=read_block + LAG, t=case["readTime"],
                      parameter_sets=[p])
    slot = case["roll"]["slot"]
    for b in case["roll"]["bands"]:
        chain.rolls.setdefault(slot, {})[b["band"]] = [matching.RollEntry(e["node"], e["score"], e["beatTime"])
                                                       for e in b["entries"]]
    for n, ps in case["periods"].items():
        chain.periods[n] = [matching.Period(q["ordinal"], q["from"], q["to"], q["toBlock"], q["endReason"],
                                            q["dpRequestId"], q["cpu"], q["memGB"], q["storageGB"], q["bandwidth"],
                                            q["gflops"], q["enclaveMemoryGB"], q["tzMask"], int(q["tipWei"]),
                                            q["ordinal"], q["epcUnits"]) for q in ps]
    q = case["request"]
    rnds = rounds or [{"block": 1000, "time": q["createdAt"], "bid": int(case["rounds"][0]["bidWei"]),
                       "base": int(case["rounds"][0]["baseWei"])}]

    def info(block):
        r = rnds[-1]
        return {'claims': True, 'ranked': True, 'imageMarked': False, 'settled': True, 'isFinal': False,
                'round': len(rnds) - 1, 'roundStamp': b"\x5a" * 32, 'seed': bytes.fromhex(q["seed"][2:]),
                'roundBlock': r["block"], 'roundTime': r["time"], 'createdAt': q["createdAt"],
                'rollSlot': slot, 'bidWei': r["bid"], 'baseWei': r["base"],
                'stepNow': matching.step_at(block, r["block"], p), 'closedStep': 0, 'lastOpenStep': 0,
                'filledStep': 0, 'claimCount': 0, 'claimedInRound': False, 'parameterSet': 0}
    chain.requests[301] = info
    for i, r in enumerate(rnds[:-1]):
        chain.rounds[(301, i)] = {'roundStamp': b"\x01" * 32, 'roundBlock': r["block"], 'roundTime': r["time"],
                                  'bidWei': r["bid"], 'baseWei': r["base"], 'lastOpenStep': 0, 'closed': True,
                                  'judged': False}
    node = node_on(chain, tmp_path, settings, address=me)
    node.slot_seconds = 43200
    node.offset = rules.beat_offset(me, 43200)
    node.copy.params = [p]
    node.copy.templates = {}
    node.oldest_time = q["createdAt"] - 86400
    node.rebuild()
    node.copy.block = read_block
    own = chain.current(me)
    terms = {'cpu': q["cpu"], 'memory': q["memGB"], 'storage': q["storageGB"], 'bandwidth': q["bandwidth"],
             'duration': q["hours"] * 3600, 'max_gflops': (q["needGflops"] << 16) | q["ceilGflops"],
             'metadata1': "v3:QmImage:ecld-nodenithy-matching:1.0.0", 'with_terms': True, 'available': True}
    return chain, node, terms, offer(own.dp_request_id, tip=own.tip)


N1 = "0x8fd495ceeb1bc3345e6729c491b70ea3679ca429"   # mandated for step 1
N3 = "0x98e201ed54a8584f302ab37558743e64d194c6c4"   # mandated for step 4


def test_the_node_mandated_for_step_one_claims_on_reading_the_rounds_block(tmp_path):
    chain, node, terms, own = example_one(tmp_path, N1)
    assert node.serve(301, terms, own) == 'claimed'
    name, args, _, _ = chain.sent[0]
    assert name == 'claim' and args == (301, 501, b"\x5a" * 32, 1)
    assert node.serve(301, terms, own) == 'done'
    assert node.standing_claim_or_mandate() is False


@pytest.mark.parametrize("read_block, sends", [(1001, False), (1002, True)])
def test_a_node_mandated_for_step_four_sends_claim_ahead_blocks_plus_one_before_it(tmp_path, read_block, sends):
    # leadBlocks 1: step 4 is block 1005; with claimAheadBlocks 2 the claim
    # goes at the read of block 1002.
    chain, node, terms, own = example_one(tmp_path, N3, read_block=read_block)
    assert node.serve(301, terms, own) == ('claimed' if sends else 'wait')
    if sends:
        assert chain.sent[0][1][3] == 4
    else:
        assert node.mandates and node.standing_claim_or_mandate()


def test_no_claim_on_a_read_that_is_not_settled(tmp_path):
    chain, node, terms, own = example_one(tmp_path, N1)
    base = chain.requests[301]
    chain.requests[301] = lambda block: {**base(block), 'settled': False}
    assert node.serve(301, terms, own) == 'wait'
    assert chain.sent == []


def test_the_request_takes_the_parameter_set_request_info_names(tmp_path):
    # A second set in effect before the request's createdAt: requestInfo's
    # parameterSet, not the createdAt rule, chooses the set.
    chain, node, terms, own = example_one(tmp_path, N1)
    info = chain.requests[301](node.copy.block)
    later = node.copy.params[0]._replace(effectAt=info['createdAt'] - 1, maxSteps=3)
    node.copy.params = node.copy.params + [later]
    assert node.request_of(301, info, terms).params == node.copy.params[0]
    assert node.request_of(301, {**info, 'parameterSet': 1}, terms).params == later


@pytest.mark.parametrize("index", [256, 1])
def test_no_claim_on_a_parameter_set_the_copy_does_not_hold(tmp_path, index):
    # 256: no set is in force for the request; 1: a set the copy has not read.
    chain, node, terms, own = example_one(tmp_path, N1)
    base = chain.requests[301]
    chain.requests[301] = lambda block: {**base(block), 'parameterSet': index}
    assert node.request_of(301, chain.requests[301](node.copy.block), terms) is None
    assert node.serve(301, terms, own) == 'wait'
    assert chain.sent == []


def test_claims_off_is_served_by_the_agents_own_placement(tmp_path):
    chain, node, terms, own = example_one(tmp_path, N1)
    base = chain.requests[301]
    chain.requests[301] = lambda block: {**base(block), 'claims': False}
    assert node.serve(301, terms, own) == 'placement'
    assert chain.sent == []


@pytest.mark.parametrize("change", ["required", "ceiling", "enclave", "epc", "no-period"])
def test_a_request_not_served_by_claims_is_placed_only_when_the_offer_covers_it(tmp_path, change):
    # OD30: the claim's cover, on the period of the node's standing offer.
    chain, node, terms, own = example_one(tmp_path, N1)
    base = chain.requests[301]
    chain.requests[301] = lambda block: {**base(block), 'claims': False}
    me = matching.address_text(N1)
    period = chain.periods[me][-1]
    if change == "required":
        terms = {**terms, 'max_gflops': ((period.gflops + 1) << 16)}
    elif change == "ceiling":
        terms = {**terms, 'max_gflops': period.gflops - 1}
    elif change == "enclave":
        chain.periods[me][-1] = period._replace(enclave_memory=terms['memory'] - 1)
    elif change == "epc":
        chain.request_epc[301] = period.epc_units + 1
    else:
        own = offer(own.dp_request_id + 1, tip=own.tip)
    assert node.serve(301, terms, own) == 'uncovered'
    assert chain.sent == []


def test_a_request_of_several_instances_is_served_after_another_nodes_approval(tmp_path):
    # Another node's approval writes filledStep; the request stays open
    # while the PoX holds it AVAILABLE and it is not final.
    chain, node, terms, own = example_one(tmp_path, N1)
    base = chain.requests[301]
    chain.requests[301] = lambda block: {**base(block), 'filledStep': 2, 'claimCount': 1}
    assert node.serve(301, terms, own) == 'claimed'
    chain, node, terms, own = example_one(tmp_path, N1)
    assert node.serve(301, {**terms, 'available': False}, own) == 'done'
    base = chain.requests[301]
    chain.requests[301] = lambda block: {**base(block), 'isFinal': True}
    assert node.serve(301, terms, own) == 'done'
    assert chain.sent == []


def test_no_claim_while_banned_or_on_an_image_marked_at_its_add(tmp_path):
    chain, node, terms, own = example_one(tmp_path, N1)
    chain.banned_until = 10**10
    assert node.serve(301, terms, own) == 'done'
    chain.banned_until = 0
    base = chain.requests[301]
    chain.requests[301] = lambda block: {**base(block), 'imageMarked': True}
    assert node.serve(301, terms, own) == 'done'
    marked = node_on(chain, tmp_path, SETTINGS._replace(claim_marked_images=True), address=N1)
    marked.slot_seconds, marked.copy, marked.synced = 43200, node.copy, True
    assert marked.serve(301, terms, own) == 'claimed'


def test_a_bid_above_two_to_the_128_is_clamped_as_the_round_stamp_stores_it(tmp_path):
    # MATCHING-SYNC-PLAN.md A17: matching-rank.json's
    # bid-above-u128-and-65535-gflops, a maxPrice above 2^128 - 1 (the PoX
    # of 52e36e0 refuses one at the add; a request the deployed sets hold
    # can carry it): the round the node reads takes the bid 2^128 - 1 and
    # its stamp is the reference's.
    case = next(c for c in spec_json("matching-rank.json")["ranking"] if c["name"] == "bid-above-u128-and-65535-gflops")
    r, e, q = case["rounds"][0], case["expected"], case["request"]
    chain, node, _, _ = example_one(tmp_path, N1)
    info = {'round': 0, 'roundBlock': r["block"], 'roundTime': r["time"], 'bidWei': int(r["bidWei"]),
            'baseWei': int(r["baseWei"])}
    (rnd,) = node.rounds_of(q["id"], info)
    assert int(r["bidWei"]) > matching.UINT128_MAX and rnd.bid == matching.UINT128_MAX == int(e["bidWei"])
    stamp = matching.round_stamp(q["id"], bytes.fromhex(q["seedStamp"][2:]), rnd.number, rnd.block, rnd.time,
                                 rnd.bid, rnd.base)
    assert "0x" + stamp.hex() == e["roundStamp"]


def test_a_claim_states_the_nodes_step_in_every_round(tmp_path):
    # Round 0 at the bid of 1.2, then a raise in block 1010: N3 is mandated
    # for step 4 in both rounds and states 4 for each.
    case = next(c for c in spec_json("ranking.json")["cases"] if c["name"] == "example-1")
    created = case["request"]["createdAt"]
    rounds = [{"block": 1000, "time": created, "bid": 12 * 10**17, "base": 6 * 10**17},
              {"block": 1010, "time": created + 300, "bid": 13 * 10**17, "base": 6 * 10**17}]
    chain, node, terms, own = example_one(tmp_path, N3, read_block=1012, rounds=rounds)
    assert node.serve(301, terms, own) == 'claimed'
    assert chain.sent[0][1][3] == rules.encode_steps([4, 4])


def test_a_claim_that_reverts_is_built_again_from_the_next_read(tmp_path):
    chain, node, terms, own = example_one(tmp_path, N1)
    chain.status = 0
    assert node.serve(301, terms, own) == 'wait'
    assert node.stated == {}
    chain.status = 1
    assert node.serve(301, terms, own) == 'claimed'


def test_no_claim_into_a_full_pending_list_without_a_heartbeat_first(tmp_path):
    chain, node, terms, own = example_one(tmp_path, N1, read_block=1006)
    chain.pending = 16
    chain.counts = False
    assert node.serve(301, terms, own) == 'wait'
    assert chain.sent == []
    chain.counts = True
    beat_then = []
    original = chain.transact

    def transact(fn, label, gas, streak):
        beat_then.append(fn[0])
        if fn[0] == 'beat':
            chain.pending = 15
        return original(fn, label, gas, streak)
    chain.transact = transact
    assert node.serve(301, terms, own) == 'claimed'
    assert beat_then == ['beat', 'claim']


def test_an_offer_without_enclave_memory_covers_no_request(tmp_path):
    chain, node, terms, own = example_one(tmp_path, N1)
    me = matching.address_text(N1)
    chain.periods[me][-1] = chain.periods[me][-1]._replace(enclave_memory=0)
    assert node.serve(301, terms, own) == 'wait'


def test_the_request_takes_the_minimum_epc_the_stamp_answers(tmp_path):
    chain, node, terms, own = example_one(tmp_path, N1)
    chain.request_epc[301] = 2
    assert node.request_of(301, chain.requests[301](node.copy.block), terms).epc == 2


def test_no_claim_on_a_request_whose_minimum_epc_the_period_does_not_cover(tmp_path):
    # A minimum of 2 units: N1's period states 1, so nothing is sent; at 2
    # units it covers the request and is the only node of the list that
    # does, mandated for step 1.
    chain, node, terms, own = example_one(tmp_path, N1)
    chain.request_epc[301] = 2
    me = matching.address_text(N1)
    chain.periods[me][-1] = chain.periods[me][-1]._replace(epc_units=1)
    assert node.serve(301, terms, own) == 'wait'
    assert chain.sent == []
    chain.periods[me][-1] = chain.periods[me][-1]._replace(epc_units=2)
    node.copy.periods[me][-1] = node.copy.periods[me][-1]._replace(epc_units=2)
    assert node.serve(301, terms, own) == 'claimed'
    assert chain.sent[0][1][3] == 1


class AnswerProvider(BaseProvider):
    """A provider whose every eth_call answers the bytes `answer`."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def make_request(self, method, params):
        if method == 'eth_call':
            return {'jsonrpc': '2.0', 'id': 1, 'result': '0x' + self.answer.hex()}
        if method == 'eth_chainId':
            return {'jsonrpc': '2.0', 'id': 1, 'result': '0x1'}
        raise ValueError(method)

    def is_connected(self, show_traceback=False):
        return True


@pytest.mark.parametrize("epc_forms, answer, stamp", [
    (True, (5, 400, 2), (5, 400, 2)),
    (False, (5, 400), (5, 400, 0)),
])
def test_the_stamp_is_decoded_by_the_poxs_version(epc_forms, answer, stamp):
    # A PoX whose VERSION() is "2.0" answers three values, one whose
    # VERSION() is "1.2" two. A decode of the three under two outputs drops
    # the third without an error, so the "2.0" answer is read through the
    # union ABI's three-output doStamp.
    types = ['uint128', 'uint16', 'uint16'][:len(answer)]
    w3 = Web3(AnswerProvider(Web3().codec.encode(types, list(answer))))
    pox = w3.eth.contract(address="0x" + "11" * 20, abi=Path(config.abi_filepath).read_text())
    adapter = matching_node.ChainAdapter(w3, None, None, pox, ME, None, 1000, epc_forms)
    assert adapter.stamp(9) == stamp
    if not epc_forms:
        three = Web3(AnswerProvider(Web3().codec.encode(['uint128', 'uint16', 'uint16'], [5, 400, 2])))
        dropped = three.eth.contract(address=pox.address, abi=matching_node.STAMP_ABI_TWO_VALUES)
        assert dropped.functions.doStamp(9).call() == [5, 400]


def unmandated_chain(tmp_path, count, me_index, settings=SETTINGS):
    """28 matching nodes in one band, the node `me_index`-th by address."""
    nodes = ["0x%040x" % (i + 1) for i in range(count)]
    me = nodes[me_index]
    p = params(leadBlocks=1)
    chain = FakeChain(me, slot_seconds=3600, head=1000 + LAG, t=3600 * 10 + 100,
                      parameter_sets=[p])
    slot = 9
    chain.rolls[slot] = {24: [matching.RollEntry(n, 24010, 3600 * 9) for n in nodes]}
    for i, n in enumerate(nodes):
        chain.periods[n] = [matching.Period(0, 3600 * 9, 0, 0, 0, 500 + i, 16, 64, 48, 100, 400, 64, 1, 10**17, 0)]
    seed = matching.keccak(b"seed")

    def info(block):
        return {'claims': True, 'ranked': True, 'imageMarked': False, 'settled': True, 'isFinal': False,
                'round': 0, 'roundStamp': b"\x5a" * 32, 'seed': seed, 'roundBlock': 1000, 'roundTime': 3600 * 10,
                'createdAt': 3600 * 10, 'rollSlot': slot, 'bidWei': 10**18, 'baseWei': 5 * 10**17,
                'stepNow': matching.step_at(block, 1000, p), 'closedStep': 0, 'lastOpenStep': 0, 'filledStep': 0,
                'claimCount': 0, 'claimedInRound': False, 'parameterSet': 0}
    chain.requests[5] = info
    node = node_on(chain, tmp_path, settings, address=me)
    node.slot_seconds = 3600
    node.copy.params = [p]
    node.oldest_time = 3600 * 10 - 86400
    node.rebuild()
    terms = {'cpu': 4, 'memory': 8, 'storage': 40, 'bandwidth': 10, 'duration': 3600, 'max_gflops': (250 << 16) | 400,
             'metadata1': "v3:QmImage:ecld-nodenithy-matching", 'with_terms': True, 'available': True}
    return chain, node, terms, offer(500 + me_index), nodes


def first_claim_step(tmp_path, me_index, **kwargs):
    chain, node, terms, own, nodes = unmandated_chain(tmp_path, 28, me_index, **kwargs)
    for step in range(1, 30):
        node.copy.block = 1000 + 1 + step
        if node.serve(5, terms, own) == 'claimed':
            return step
    return None


def test_a_node_that_is_not_mandated_claims_at_its_place_after_the_mandates():
    import tempfile
    steps = []
    for i in range(28):
        with tempfile.TemporaryDirectory() as d:
            steps.append(first_claim_step(Path(d), i))
    unmandated = [s for s in steps if s is None or s > 8]
    assert sorted(unmandated) == [9] * 8 + [10] * 8 + [11] * 4


def test_two_standing_claims_ahead_hold_an_unmandated_node(tmp_path):
    chain, node, terms, own, nodes = unmandated_chain(tmp_path, 12, 0)
    block = 1000 + 1 + 9
    info = chain.requests[5](block)
    request = node.request_of(5, info, terms)
    rnd = node.rounds_of(5, info)[-1]
    sequence = matching.mandated(request, matching.candidates(node.copy, request, rnd, 3600).eligible)
    index = next(i for i, n in enumerate(nodes) if matching.address_text(n) not in {m.node for m in sequence})
    chain, node, terms, own, nodes = unmandated_chain(tmp_path, 12, index)
    node.copy.block = block
    # Two approvable claims of mandated nodes stand: they are ahead of it.
    chain.claimer_rows[5] = [(m.node, 0, True) for m in sequence[:2]]
    assert node.serve(5, terms, own) == 'wait'
    off = node_on(chain, tmp_path, SETTINGS._replace(claim_stand_limit=0), address=nodes[index])
    off.slot_seconds, off.copy, off.synced = 3600, node.copy, True
    assert off.serve(5, terms, own) == 'claimed'
    chain.claimer_rows[5] = [(m.node, 0, False) for m in sequence[:2]]
    one = node_on(chain, tmp_path, address=nodes[index])
    one.slot_seconds, one.copy, one.synced = 3600, node.copy, True
    assert one.serve(5, terms, own) == 'claimed'


# --------------------------------------------------------- corrections

def correction_node(tmp_path):
    chain = FakeChain(ME, slot_seconds=3600, head=2000, t=3600 * 500)
    chain.announce(ME, 7)
    chain.mine(LAG + 1, 5)
    node = node_on(chain, tmp_path)
    node.start()
    return chain, node


def test_a_late_charge_whose_step_was_full_is_asked_back_once_an_hour(tmp_path):
    chain, node = correction_node(tmp_path)
    chain.rounds[(9, 0)] = {'roundBlock': 1900}
    # leadBlocks 1: block 1901 is the lead, step 2 is block 1903, step 3
    # block 1904; only step 2's block was full.
    chain.gas[1903] = 9_500_000
    chain.log('Charged', doRequestId=9, round=0, node=ME, kind=1, mandateStep=2, passed=2, units=1096, taken=1096,
              scoreAfter=1000)
    chain.mine(LAG + 1, 5)
    node.follow()
    assert node.correction_tick() == 'sent'
    entry = rules.correction_entry(1, request_id=9, rnd=0, step=2)
    assert chain.sent[-1][:2] == ('askCorrection', ([entry],))
    assert node.correction_tick() == 'idle'
    chain.t += 3600
    chain.times[chain.head] = chain.t
    assert node.correction_tick() == 'sent'
    chain.log('Corrected', node=ME, entry=entry, unitsBack=548, scoreAfter=1548)
    chain.mine(LAG + 1, 5)
    node.follow()
    chain.t += 3600
    chain.times[chain.head] = chain.t
    assert node.correction_tick() == 'idle'


def test_a_never_started_order_whose_last_two_minutes_were_full_is_asked_back(tmp_path):
    chain, node = correction_node(tmp_path)
    approved = chain.t - 2000
    chain.times_of_orders[77] = (approved, approved - 10, 0)
    end = approved + 900
    for n in range(0, chain.head + 1):
        if end - 120 <= chain.block(n)['timestamp'] < end:
            chain.gas[n] = 9_900_000
    chain.log('OrderFailed', orderId=77, node=ME, kind=rules.FAIL_NEVER_STARTED, units=1918, scoreAfter=0)
    chain.mine(LAG + 1, 5)
    node.follow()
    assert node.correction_tick() == 'sent'
    assert chain.sent[-1][1] == ([rules.correction_entry(2, order_id=77)],)


def full_start_window(chain, order_id):
    """Order `order_id` approved 2,000 s ago, its last two minutes before
    the start timeout full."""
    approved = chain.t - 2000
    chain.times_of_orders[order_id] = (approved, approved - 10, 0)
    end = approved + 900
    for n in range(0, chain.head + 1):
        if end - 120 <= chain.block(n)['timestamp'] < end:
            chain.gas[n] = 9_900_000


def test_a_charged_failure_that_took_nothing_is_asked_back_and_an_uncharged_one_is_not(tmp_path):
    # Order 77's failure was charged (its charge is in its slot's sum) but
    # the cap let it take 0 units; order 78's is the never-started record of
    # expireUnstarted, not charged until the not-run ballot.
    chain, node = correction_node(tmp_path)
    full_start_window(chain, 77)
    full_start_window(chain, 78)
    chain.failure_words[77] = rules.FAIL_NEVER_STARTED | (1 << 112)
    chain.failure_words[78] = rules.FAIL_NEVER_STARTED | (1 << 104)
    chain.log('OrderFailed', orderId=77, node=ME, kind=rules.FAIL_NEVER_STARTED, units=0, scoreAfter=0)
    chain.log('OrderFailed', orderId=78, node=ME, kind=rules.FAIL_NEVER_STARTED, units=0, scoreAfter=0)
    chain.mine(LAG + 1, 5)
    node.follow()
    assert node.correction_tick() == 'sent'
    assert chain.sent[-1][1] == ([rules.correction_entry(2, order_id=77)],)


def test_a_late_charge_that_took_nothing_is_asked_while_its_slot_holds_units_taken(tmp_path):
    chain, node = correction_node(tmp_path)
    chain.rounds[(9, 0)] = {'roundBlock': 1900}
    chain.gas[1903] = 9_500_000
    created = 3600 * 499 + 10
    chain.requests[9] = lambda block: {'createdAt': created}
    chain.log('Charged', doRequestId=9, round=0, node=ME, kind=1, mandateStep=2, passed=1, units=548, taken=0,
              scoreAfter=0)
    chain.mine(LAG + 1, 5)
    node.follow()
    assert node.correction_tick() == 'idle'
    chain.charged_in_words[created // 3600] = 1918 | (1918 << 32)
    chain.log('Charged', doRequestId=9, round=0, node=ME, kind=1, mandateStep=2, passed=1, units=548, taken=0,
              scoreAfter=0)
    chain.mine(LAG + 1, 5)
    node.follow()
    assert node.correction_tick() == 'sent'
    assert chain.sent[-1][1] == ([rules.correction_entry(1, request_id=9, rnd=0, step=2)],)


def test_no_heartbeat_correction_for_a_slot_a_ban_covers(tmp_path):
    chain, node = correction_node(tmp_path)
    slot = chain.t // 3600 - 2
    end = (slot + 1) * 3600
    for n in range(0, chain.head + 1):
        if end - 120 <= chain.block(n)['timestamp'] < end:
            chain.gas[n] = 9_900_000
    node.unbeaten.add(slot)
    chain.banned_until = end
    assert node.correction_tick() == 'idle'
    assert node.corrections.entries == {}
    # A ban recorded after the entry was booked drops it.
    chain.banned_until = 0
    node.unbeaten.add(slot)
    node.corrections.last_ask = chain.t
    assert node.correction_tick() == 'idle'
    assert list(node.corrections.entries) == [rules.correction_entry(5, slot=slot)]
    chain.banned_until = end + 7200
    chain.t += 3600
    chain.times[chain.head] = chain.t
    assert node.correction_tick() == 'idle'
    assert node.corrections.entries == {} and chain.sent == []


def test_an_entry_poxmatching_refuses_leaves_the_book(tmp_path):
    chain, node = correction_node(tmp_path)
    full_start_window(chain, 77)
    chain.log('OrderFailed', orderId=77, node=ME, kind=rules.FAIL_NEVER_STARTED, units=1918, scoreAfter=0)
    chain.mine(LAG + 1, 5)
    node.follow()
    assert node.correction_tick() == 'sent'
    entry = rules.correction_entry(2, order_id=77)
    # The vote skipped it (ChargeSkipped with the entry's word); a ballot's
    # ChargeSkipped of a request leaves the book as it is.
    chain.log('ChargeSkipped', doRequestId=entry, round=0, node=ME, reason=4)
    chain.log('ChargeSkipped', doRequestId=9, round=0, node=ME, reason=4)
    chain.mine(LAG + 1, 5)
    node.follow()
    assert node.corrections.entries == {}
    chain.t += 3600
    chain.times[chain.head] = chain.t
    assert node.correction_tick() == 'idle'


def test_a_failure_whose_window_was_not_full_is_not_asked(tmp_path):
    chain, node = correction_node(tmp_path)
    chain.times_of_orders[77] = (chain.t - 2000, chain.t - 2010, 0)
    chain.log('OrderFailed', orderId=77, node=ME, kind=rules.FAIL_NEVER_STARTED, units=1918, scoreAfter=0)
    chain.mine(LAG + 1, 5)
    node.follow()
    assert node.correction_tick() == 'idle'


def test_a_ballot_that_writes_a_lower_count_adds_a_recount(tmp_path):
    chain, node = correction_node(tmp_path)
    chain.rounds[(9, 0)] = {'roundBlock': 1900}
    chain.log('Charged', doRequestId=9, round=0, node=ME, kind=1, mandateStep=3, passed=3, units=1644, taken=1644,
              scoreAfter=0)
    chain.mine(LAG + 1, 5)
    node.follow()
    # The claim was mined in step 5 (block 1906); the ballot writes the
    # approved node's step 1, its claim in block 1902 of step 1: the count
    # stops at step 2, below the stated step 3, so nothing is late.
    chain.charges[(9, 0)] = 1 | (3 << 8) | (3 << 16) | (1644 << 24) | (chain.t << 40)
    chain.fills[9] = int(NODES[0], 16) | (1902 << 160) | (0 << 208) | (1 << 216)
    chain.claim_words[(9, ME)] = ((1906 << 48) | (0 << 128), False)
    chain.log('ListJudged', doRequestId=9, round=0, listHash=b"\x00" * 32)
    chain.mine(LAG + 1, 5)
    node.follow()
    chain.t += 3600
    chain.times[chain.head] = chain.t
    node.correction_tick()
    assert rules.correction_entry(6, request_id=9, rnd=0, step=0) in chain.sent[-1][1][0]


# ------------------------------------------- skip, proof, the wallet

def test_three_counted_ends_send_the_skip_of_the_image(tmp_path):
    chain, node = correction_node(tmp_path)
    image = b"\x6f" * 31
    for order_id, code in ((1, 59), (2, 63), (3, 59)):
        node.note_order_end(order_id, 9, image, code, False)
    now = node.now()
    assert node.skip_tick() == 1
    name, args, _, _ = chain.sent[-1]
    assert name == 'skipImage' and args[0] == image and args[2] == [1, 2, 3]
    assert args[1] == now + 7 * 86400
    assert node.skip_tick() == 0


def test_a_skip_the_contract_refuses_is_not_sent(tmp_path):
    chain, node = correction_node(tmp_path)
    chain.simulate_refusal.add('skipImage')
    for order_id in (1, 2, 3):
        node.note_order_end(order_id, 9, b"\x6f" * 31, 59, False)
    assert node.skip_tick() == 0 and chain.sent == []


def test_a_33_on_a_paid_class_counts_once_early33_judges_it_a_timeout_before_its_time(tmp_path):
    chain, node = correction_node(tmp_path)
    image = b"\x6f" * 31
    noted = node.now()
    for order_id in (1, 2):
        node.note_order_end(order_id, 9, image, 33, True)
    node.note_order_end(3, 9, image, 33, False)
    assert node.failures.ends == {} and set(node.early_pending) == {1, 2}
    # Order 2's result is early; order 1's result the PoX does not answer
    # yet, so it is read again at the next tick.
    chain.result_times[2] = noted
    chain.early_orders.add(2)
    node.skip_tick()
    assert set(node.early_pending) == {1}
    assert node.failures.ends == {image.hex(): [[2, noted]]}
    # Both reads are answered at the block the copy has read the logs to.
    assert set(chain.judged_at) == {node.copy.block}
    # Answered and not early: dropped, not counted.
    chain.result_times[1] = noted
    node.skip_tick()
    assert node.early_pending == {} and node.failures.ends == {image.hex(): [[2, noted]]}
    # Two more early 33s make three counted ends: the skip is sent.
    for order_id in (4, 5):
        chain.result_times[order_id] = chain.t
        chain.early_orders.add(order_id)
        node.note_order_end(order_id, 9, image, 33, True)
    assert node.skip_tick() == 1
    assert chain.sent[-1][0] == 'skipImage' and chain.sent[-1][1][2] == [2, 4, 5]
    # Every 33 is queued for its proof of three nodes.
    assert {1, 2, 3, 4, 5} <= set(node.wide_pending)


def test_a_33_whose_result_is_not_answered_in_seven_days_is_dropped(tmp_path):
    chain, node = correction_node(tmp_path)
    node.note_order_end(1, 9, b"\x6f" * 31, 33, True)
    chain.t += 7 * 86400
    chain.times[chain.head] = chain.t
    node.skip_tick()
    assert node.early_pending == {} and node.failures.ends == {}


def test_the_rewards_wallet_is_named_once_and_never_changed(tmp_path):
    chain, node = correction_node(tmp_path)
    assert node.payout_tick('') == 'none'
    assert node.payout_tick(WALLET) == 'set'
    assert chain.sent[-1][:2] == ('pox.setPayoutAddress', (WALLET,))
    chain.payout = WALLET
    assert node.payout_tick(WALLET) == 'none'
    chain.payout = "0x" + "44" * 20
    assert node.payout_tick(WALLET) == 'differs'
    assert len(chain.sent) == 1


@pytest.mark.parametrize("setting", [ZERO, POX])
def test_a_rewards_wallet_setting_the_pox_refuses_sends_nothing(tmp_path, caplog, setting):
    chain, node = correction_node(tmp_path)
    caplog.set_level(logging.ERROR)
    assert node.payout_tick(setting) == 'refused'
    assert node.payout_tick(setting) == 'refused'
    assert chain.sent == []
    assert sum("the PoX refuses it" in m for m in caplog.messages) == 1


@pytest.mark.parametrize("stored, setting, named", [
    (ZERO, WALLET, WALLET), (ME, WALLET, WALLET), (ZERO, '', ME), (ME, '', ME)])
def test_a_join_left_behind_by_a_broker_replacement_is_undone_by_the_node(tmp_path, stored, setting, named):
    # The join stored zero or the node itself and was reported by a broker
    # the PoX no longer names: the node's setPayoutAddress undoes it, naming
    # the setting, else the node (OD31 A).
    chain, node = correction_node(tmp_path)
    chain.join = (stored, OLD_BROKER, True)
    chain.payout = "0x" + "77" * 20
    assert node.payout_tick(setting) == 'recovered'
    # web3 encodes an address argument only in its checksum form.
    assert chain.sent[-1][:2] == ('pox.setPayoutAddress', (to_checksum_address(named),))


def test_a_join_left_behind_that_stored_another_wallet_is_named_not_sent(tmp_path, caplog):
    chain, node = correction_node(tmp_path)
    caplog.set_level(logging.WARNING)
    chain.join = (WALLET, OLD_BROKER, True)
    chain.payout = "0x" + "77" * 20
    assert node.payout_tick(WALLET) == 'left'
    assert node.payout_tick(WALLET) == 'left'
    assert chain.sent == []
    assert sum("changePayoutAddress" in m and f"broker {BROKER}" in m for m in caplog.messages) == 1


def test_a_join_the_named_broker_reported_is_left_to_the_farm(tmp_path):
    chain, node = correction_node(tmp_path)
    chain.join = (ZERO, BROKER, True)
    chain.payout = "0x" + "77" * 20
    assert node.payout_tick(WALLET) == 'differs'
    assert chain.sent == []


def test_the_farm_join_reads_the_wallet_and_its_approval(tmp_path):
    chain, node = correction_node(tmp_path)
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


def test_an_order_end_of_the_image_health_is_proven_wide_once_its_record_admits_it(tmp_path):
    chain, node, terms, own = example_one(tmp_path, N1)
    node.terms_of = lambda request_id: terms
    chain.fills[301] = int(N1, 16)
    node.note_order_end(55, 301, b"\x6f" * 31, 62, True)
    chain.simulate_refusal.add('proveWide')
    node.wide_tick()
    assert chain.sent == []
    chain.simulate_refusal.clear()
    node.wide_tick()
    name, args, _, _ = chain.sent[-1]
    assert name == 'proveWide' and args[0] == 55 and len(args[1]) == 3
    assert node.wide_pending == {}
