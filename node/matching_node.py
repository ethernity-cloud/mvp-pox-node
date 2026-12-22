"""The node agent's standing on the matching contract a network's PoX names
(MATCHING-DESIGN.md section 7): the slot and the node's offset in it, the
parameter sets, the template bits of its trustedzones, its period, its
standing (nodeStanding) and its ban, the heartbeat once per slot, the
announce and the pause, the rewards wallet and the farm join. ChainAdapter
binds PoxMatching and the PoX through web3; MatchingNode decides with
matching.py and matching_rules.py and sends through the agent's transaction
callback."""
from collections import namedtuple

from eth_utils import to_checksum_address

import matching
import matching_rules as rules

# The node's offer as the agent's tick passes it: its DP request id, whether
# it is AVAILABLE, and its tip in the PoX.
Offer = namedtuple('Offer', 'dp_request_id available tip')
# The matching settings of one network (config.NetworkConfig) the standing
# reads.
Settings = namedtuple('Settings', 'minimum_score_hold beat_gas_allowance')


def mined(receipt):
    return receipt is not None and int(receipt.get('status', 0)) == 1


class ChainAdapter:
    """PoxMatching (`matching_contract`) and the PoX (`pox`, under the
    agent's PoX ABI) as the standing reads them, at the latest block. The
    node's transactions go through `transact(fn, label, gas, full_streak)`,
    the agent's sender, which answers the receipt."""

    def __init__(self, w3, matching_contract, pox, address, transact):
        self.w3 = w3
        self.matching = matching_contract
        self.pox = pox
        self.address = address
        self.transact = transact
        self.headers = {}

    def head_number(self):
        return int(self.w3.eth.block_number)

    def block(self, number):
        number = int(number)
        if number not in self.headers:
            b = self.w3.eth.get_block(number)
            self.headers[number] = {'number': int(b['number']), 'timestamp': int(b['timestamp']),
                                    'gasUsed': int(b['gasUsed']), 'gasLimit': int(b['gasLimit'])}
            if len(self.headers) > 4096:
                self.headers.pop(next(iter(self.headers)))
        return self.headers[number]

    def slot_seconds(self):
        return int(self.matching.functions.slotSeconds().call())

    def parameter_set_count(self):
        return int(self.matching.functions.parameterSetCount().call())

    def parameter_set(self, index):
        return matching.parameters_of(self.matching.functions.parameterSet(int(index)).call())

    def template(self, key):
        """(bit, registeredAt) of template `key`, None for one not registered."""
        word, _ = self.matching.functions.templateOf(bytes(key)).call()
        word = int(word)
        if (word >> 48) & 255 == 0:
            return None
        return word & 255, (word >> 8) & matching.UINT32_MAX

    def current_period(self, node):
        words = self.matching.functions.periodsOf([self.w3.to_checksum_address(node)]).call()
        return int(words[0]), int(words[1])

    def standing(self):
        score, age, until = self.matching.functions.nodeStanding(self.address).call()
        return int(score), int(age), int(until)

    def beat_counts(self):
        return bool(self.matching.functions.beatCounts(self.address).call())

    def record(self):
        """recordOf's (beats, claims, lates, misses, failures, pending,
        lastFailureSlot)."""
        return tuple(int(v) for v in self.matching.functions.recordOf(self.address).call())

    def minimum_on(self):
        return bool(self.matching.functions.minimumOn().call())

    def payout_of(self):
        return self.pox.functions.payoutAddressOf(self.address).call()

    def farm_join(self):
        """farmJoinOf(node): (the payout stored at its join, the broker that
        reported it, whether a join is stored)."""
        payout, broker, joined = self.pox.functions.farmJoinOf(self.address).call()
        return payout, broker, bool(joined)

    def farm_approval(self, wallet):
        """The farm `wallet` last approved the node joining (farmApprovalOf),
        the zero address for none."""
        return self.pox.functions.farmApprovalOf(self.address, self.w3.to_checksum_address(wallet)).call()

    def broker_address(self):
        """The reservation broker the PoX names (reservationBrokerAddress)."""
        return self.pox.functions.reservationBrokerAddress().call()

    def pox_address(self):
        return self.pox.address

    def function(self, name, *args):
        return getattr(self.matching.functions, name)(*args)

    def pox_function(self, name, *args):
        return getattr(self.pox.functions, name)(*args)

    def estimate(self, fn):
        return int(fn.estimate_gas({'from': self.address}))

    def simulate(self, fn):
        fn.call({'from': self.address})


class MatchingNode:
    """The node's standing on one network, in memory only: the parameter
    sets PoxMatching holds, the slot of the last counted heartbeat and its
    attempts, and what was logged once."""

    def __init__(self, chain, address, settings, logger):
        self.chain = chain
        self.address = matching.address_text(address)
        self.settings = settings
        self.logger = logger
        self.sets = []
        self.slot_seconds = None
        self.offset = None
        self.tz_mask = 0
        self.beat_slot = None
        self.attempts = {}
        self.ban_logged = None
        self.hold_logged = None
        self.payout_logged = None
        self.no_set_logged = False

    def params(self, t=None):
        """The parameter set in force at time `t` (the latest block's time
        when None) of the sets read (matching.parameters_in_force), None
        before the first set's effectAt."""
        return matching.parameters_in_force(self.sets, self.now() if t is None else t)

    def read_sets(self):
        """Reads PoxMatching's parameter sets: every one where their count
        is not the count held, else the last one again while its effectAt is
        above the latest block's time, the one set the owner can replace
        (spec/matching.md section 2)."""
        count = self.chain.parameter_set_count()
        if count != len(self.sets):
            self.sets = [self.chain.parameter_set(index) for index in range(count)]
        elif self.sets and int(self.sets[-1].effectAt) > self.now():
            self.sets[-1] = self.chain.parameter_set(count - 1)

    def set_in_force(self, t=None):
        """params(t); while no set is in force PoxMatching refuses a heartbeat
        and an announce, so the node sends neither, logged once until a set
        is in force."""
        params = self.params(t)
        if params is None:
            if not self.no_set_logged:
                self.no_set_logged = True
                first = min((int(p.effectAt) for p in self.sets), default=None)
                self.logger.info(f"Matching: no parameter set of PoxMatching is in force "
                                 f"({'none added' if first is None else f'the first takes effect at {first}'}); "
                                 f"no heartbeat or announce is sent until one is")
        else:
            self.no_set_logged = False
        return params

    def now(self):
        return self.chain.block(self.chain.head_number())['timestamp']

    def start(self, trustedzones=()):
        """Reads the deployment's slot length, the node's offset in it, the
        template bits of the node's trustedzones (its announce's tzMask) and
        the parameter sets."""
        self.slot_seconds = self.chain.slot_seconds()
        self.offset = rules.beat_offset(self.address, self.slot_seconds)
        self.set_trustedzones(trustedzones)
        self.read_sets()

    def set_trustedzones(self, names):
        """tzMask (7.3): the bits of the registered templates among the
        trustedzones the node runs."""
        mask = 0
        for name in names:
            found = self.chain.template(matching.keccak(str(name).encode()))
            if found is not None:
                mask |= 1 << found[0]
        self.tz_mask = mask

    # ------------------------------------------------------- the heartbeat

    def heartbeat_tick(self, offer, holding):
        """The slot's heartbeat (7.2): once the latest block's time has
        passed the node's offset, unless nodeStanding shows it counted or the
        node is banned; the leg beatCounts shows; the announce as the
        heartbeat when the node has no open period, does not hold and its
        offer is AVAILABLE; nothing while no parameter set is in force
        (set_in_force). A send that fails is tried at the next tick, at most
        BEAT_ATTEMPTS_PER_SLOT times in the slot. Returns what it did."""
        t = self.now()
        slot = rules.slot_of(t, self.slot_seconds)
        for s in [s for s in self.attempts if s < slot]:
            del self.attempts[s]
        if self.beat_slot == slot or not rules.beat_due(t, self.slot_seconds, self.offset):
            return 'idle'
        if self.set_in_force(t) is None:
            return 'idle'
        score, age, banned_until = self.chain.standing()
        if rules.banned(t, banned_until):
            self._log_ban(banned_until)
            return 'banned'
        if self.attempts.get(slot, 0) >= rules.BEAT_ATTEMPTS_PER_SLOT:
            return 'idle'
        period = self.own_period()
        action = rules.beat_action(self.chain.beat_counts(), age, False, period is not None and period.to == 0,
                                   holding)
        if action == 'done':
            self.beat_slot = slot
            return action
        if action == 'wait' or (action == 'announce' and (offer is None or not offer.available)):
            return 'wait'
        self.attempts[slot] = self.attempts.get(slot, 0) + 1
        try:
            if action == 'announce':
                receipt = self.announce(offer, "the slot's heartbeat")
            else:
                fn = self.chain.function('beat')
                gas = rules.beat_gas_limit(self.chain.estimate(fn), self.chain.record()[5],
                                           self.settings.beat_gas_allowance)
                streak = self.full_streak() if rules.in_last_quarter(t, self.slot_seconds) else 0
                receipt = self.chain.transact(fn, 'beat', gas, streak)
        except Exception as e:
            self.logger.warning(f"Matching: the heartbeat of slot {slot} was not sent ({e}); attempt "
                                f"{self.attempts[slot]}/{rules.BEAT_ATTEMPTS_PER_SLOT}")
            return 'failed'
        if not mined(receipt):
            self.logger.warning(f"Matching: the heartbeat of slot {slot} reverted; tried again next tick")
            return 'failed'
        self.beat_slot = slot
        self.logger.info(f"Matching: heartbeat of slot {slot} ({action}), score {score}")
        return action

    def _log_ban(self, banned_until):
        if self.ban_logged != banned_until:
            self.ban_logged = banned_until
            self.logger.warning(f"Matching: this node is banned until {banned_until}; it sends no heartbeat or "
                                f"announce until then and places no order on a request pinned to it")

    def is_banned(self):
        """Whether the node is banned (7.12); the ban's end is logged once."""
        _, _, until = self.chain.standing()
        if rules.banned(self.now(), until):
            self._log_ban(until)
            return True
        return False

    def own_period(self):
        """The node's current period as PoxMatching holds it, None for none."""
        first, second = self.chain.current_period(self.address)
        if int(first) & matching.UINT32_MAX == 0:
            return None
        return matching.decode_period(matching.period_ordinal(first), first, second)

    # ------------------------------------------------- announce and pause

    def announce(self, offer, why):
        receipt = self.chain.transact(self.chain.function('announce', int(offer.dp_request_id), int(self.tz_mask)),
                                      'announce', None, 0)
        if mined(receipt):
            self.logger.info(f"Matching: announced DP request {offer.dp_request_id} ({why})")
        return receipt

    def hold_tick(self, offer, reasons):
        """Pauses while a hold reason stands (7.8, 7.19) and announces when
        none does, the offer is AVAILABLE and unexpired and the node has no
        open period, or one at another tip than the offer's (7.3); after a
        pause the announce waits minPauseSeconds. Nothing while banned, and
        no announce while no parameter set is in force (set_in_force).
        Returns 'paused', 'announced' or 'idle'."""
        if self.is_banned():
            return 'idle'
        period = self.own_period()
        open_period = period is not None and period.to == 0
        if reasons:
            if self.hold_logged != tuple(reasons):
                self.hold_logged = tuple(reasons)
                self.logger.info(f"Matching: the offer is held: {'; '.join(reasons)}")
            if open_period and mined(self.chain.transact(self.chain.function('pause'), 'pause', None, 0)):
                return 'paused'
            return 'idle'
        self.hold_logged = None
        if offer is None:
            return 'idle'
        now = self.now()
        params = self.set_in_force(now)
        if params is None:
            return 'idle'
        paused_at = period.to if period is not None and period.end_reason == matching.END_PAUSED else None
        tip_changed = open_period and int(period.tip) != int(offer.tip)
        if rules.announce_due(offer.available, open_period, False, paused_at, params.minPauseSeconds,
                              now, tip_changed):
            if mined(self.announce(offer, 'its tip changed' if tip_changed else 'no open period')):
                return 'announced'
        return 'idle'

    def hold_reasons(self, slot_elsewhere, fee, ceiling, fee_percent):
        """The hold reasons of 7.8 and 7.19 as the node's state shows them."""
        below = False
        if self.settings.minimum_score_hold:
            score, _, _ = self.chain.standing()
            below = rules.below_default_minimum(self.chain.minimum_on(), score, True)
        return rules.hold_reasons(slot_elsewhere, rules.fee_near_ceiling(fee, ceiling, fee_percent), below)

    def full_streak(self):
        """How many of the last 8 blocks, the newest last, used at least the
        parameter set's fullBlockPercent of their gas limit without a break
        (7.18): the sender doubles its price per block of it."""
        params = self.params()
        percent = params.fullBlockPercent if params else 0
        if not percent:
            return 0
        head = self.chain.head_number()
        return rules.full_streak([self.chain.block(n) for n in range(max(0, head - 7), head + 1)], percent)

    # --------------------------------------------------- the rewards wallet

    def farm_join_ready(self, farm):
        """(ready, wallet) of a join of `farm` (7.13, D89): the node's wallet
        as onFarmJoin reads it (rules.farm_wallet over farmJoinOf and
        payoutAddressOf), and whether onFarmJoin admits the node into the
        farm: on its own key when that wallet is zero or the node, else once
        the wallet's approveFarm names the farm (farmApprovalOf)."""
        wallet = rules.farm_wallet(self.chain.farm_join(), self.chain.payout_of())
        if rules.farm_join_ready(wallet, self.address, None, farm):
            return True, wallet
        return rules.farm_join_ready(wallet, self.address, self.chain.farm_approval(wallet), farm), wallet

    def payout_tick(self, setting):
        """Names the rewards wallet of the setting once (7.13, D34): sent when
        the PoX answers the node's own address for payoutAddressOf; logged
        once when another wallet is named. A setting the PoX refuses, zero or
        its own address, is logged once and sends nothing ('refused'). A farm
        join another broker than the one the PoX names reported
        (rules.join_left_behind) is undone first by the route
        rules.left_behind_route names: the node's setPayoutAddress
        ('recovered'), or, for a wallet stored at the join, that wallet's
        change, logged once ('left')."""
        if setting and rules.payout_setting_refused(setting, self.chain.pox_address()):
            if self.payout_logged != ('refused', setting):
                self.payout_logged = ('refused', setting)
                self.logger.error(f"Matching: the rewards wallet setting {setting} is the zero address or the PoX's "
                                  f"own; the PoX refuses it and nothing is sent")
            return 'refused'
        join = self.chain.farm_join()
        broker = self.chain.broker_address()
        if rules.join_left_behind(join, broker):
            route, wallet = rules.left_behind_route(join, self.address, setting)
            if route == 'set':
                fn = self.chain.pox_function('setPayoutAddress', to_checksum_address(wallet))
                self.chain.simulate(fn)
                if mined(self.chain.transact(fn, 'setPayoutAddress', None, 0)):
                    self.logger.info(f"Matching: the farm join broker {join[1]} reported, which the PoX no longer "
                                     f"names, is undone; the rewards wallet is {wallet}")
                    return 'recovered'
                return 'failed'
            if self.payout_logged != ('left', join[1]):
                self.payout_logged = ('left', join[1])
                self.logger.warning(f"Matching: the farm join broker {join[1]} reported, which the PoX no longer "
                                    f"names, stored the rewards wallet {wallet}: that wallet undoes it with "
                                    f"changePayoutAddress({self.address}, <payout>), or a join reported by broker "
                                    f"{broker} carries it over")
            return 'left'
        if not setting:
            return 'none'
        action = rules.payout_action(setting, self.address, self.chain.payout_of())
        if action == 'set':
            fn = self.chain.pox_function('setPayoutAddress', setting)
            self.chain.simulate(fn)
            if mined(self.chain.transact(fn, 'setPayoutAddress', None, 0)):
                self.logger.info(f"Matching: the rewards wallet {setting} is named")
                return 'set'
            return 'failed'
        if action == 'differs' and self.payout_logged != ('differs', setting):
            self.payout_logged = ('differs', setting)
            self.logger.warning(f"Matching: another rewards wallet than {setting} is named; a change is the named "
                                f"wallet's own transaction, changePayoutAddress")
        return action
