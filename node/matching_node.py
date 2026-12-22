"""The node agent's standing on the matching contract a network's PoX names
(MATCHING-DESIGN.md section 7): the slot and the node's offset in it, the
parameter sets, the template bits of its trustedzones, its period, its
standing (nodeStanding) and its ban, the heartbeat once per slot, the
announce and the pause, the rewards wallet and the farm join. ChainAdapter
binds PoxMatching and the PoX through web3; MatchingNode decides with
matching.py and matching_rules.py and asks the handle's sends
(sends.Sender) for its transactions, whose receipts it never waits for: it
looks at each send again at its next tick."""
import time
from collections import namedtuple

from eth_utils import to_checksum_address

import matching
import matching_rules as rules
import sends

# The node's offer as the agent's tick passes it: its DP request id, whether
# it is AVAILABLE, and its tip in the PoX.
Offer = namedtuple('Offer', 'dp_request_id available tip')
# The matching settings of one network (config.NetworkConfig) the standing
# reads.
Settings = namedtuple('Settings', 'minimum_score_hold beat_gas_allowance')


class ChainAdapter:
    """PoxMatching (`matching_contract`) and the PoX (`pox`, under the
    agent's PoX ABI) as the standing reads them, at the latest block or at
    the block a read names. The node's transactions are asked of `sender`
    (sends.Sender): want answers a send's sends.Status at once, status_of
    looks at it."""

    def __init__(self, w3, matching_contract, pox, address, sender):
        self.w3 = w3
        self.matching = matching_contract
        self.pox = pox
        self.address = address
        self.sender = sender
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

    def current_period(self, node, block='latest'):
        words = self.matching.functions.periodsOf([self.w3.to_checksum_address(node)]).call(block_identifier=block)
        return int(words[0]), int(words[1])

    def standing(self, block='latest'):
        score, age, until = self.matching.functions.nodeStanding(self.address).call(block_identifier=block)
        return int(score), int(age), int(until)

    def beat_counts(self, block='latest'):
        return bool(self.matching.functions.beatCounts(self.address).call(block_identifier=block))

    def record(self, block='latest'):
        """recordOf's (beats, claims, lates, misses, failures, pending,
        lastFailureSlot)."""
        return tuple(int(v) for v in self.matching.functions.recordOf(self.address).call(block_identifier=block))

    def minimum_on(self):
        return bool(self.matching.functions.minimumOn().call())

    def payout_of(self, block='latest'):
        return self.pox.functions.payoutAddressOf(self.address).call(block_identifier=block)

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

    def want(self, key, fn, kind, test, gas=None, urgent=False, percent=0):
        return self.sender.want(key, fn, kind, test, gas=gas, urgent=urgent, percent=percent)

    def status_of(self, key):
        return self.sender.status(key)

    def seen(self):
        """The block of the node's last send to PoxMatching mined, 0 for
        none (sends.Sends.last_mined)."""
        return self.sender.last_mined(self.matching.address) or 0


class MatchingNode:
    """The node's standing on one network, in memory only: the parameter
    sets PoxMatching holds, the slot of the last counted heartbeat, the
    slot and key of the heartbeat asked for, the ends of its sends in the
    slot and when it is asked for again, and what was logged once. `clock`
    is time.monotonic in the agent."""

    def __init__(self, chain, address, settings, logger, clock=time.monotonic):
        self.chain = chain
        self.address = matching.address_text(address)
        self.settings = settings
        self.logger = logger
        self.clock = clock
        self.sets = []
        self.slot_seconds = None
        self.offset = None
        self.tz_mask = 0
        self.beat_slot = None
        self.beat_key = None
        # (slot, ends) of the heartbeat's sends that ended, and the clock's
        # time before which it is not asked for again.
        self.beat_ends = (None, 0)
        self.beat_again_at = None
        # The slot whose standing was read for a heartbeat before the
        # node's offset, and whether its last counted one was stale then.
        self.stale_read = (None, False)
        self.end_logged = None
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
        self.tz_mask = self.template_mask(names)

    def template_mask(self, names):
        """The bits of the templates PoxMatching registers (templateOf)
        among the trustedzones `names`."""
        mask = 0
        for name in names:
            found = self.chain.template(matching.keccak(str(name).encode()))
            if found is not None:
                mask |= 1 << found[0]
        return mask

    # ------------------------------------------------------- the heartbeat

    def heartbeat_tick(self, offer, holding):
        """The slot's heartbeat (7.2): once the latest block's time has
        passed the node's offset, unless nodeStanding shows it counted or the
        node is banned; the announce of `offer` as the heartbeat when the
        node has no open period, does not hold and `offer` is AVAILABLE (the
        offer the standing announces, standing.Standing.announcing), else
        the leg beatCounts shows; nothing while no parameter set is in force
        (set_in_force). Before the offset, once a slot, the node's standing
        is read: a last counted heartbeat BEAT_STALE_SLOTS old or more makes
        the slot's due at once. The send is asked of the queue, under
        `beat:<slot>` (an announce under its own key), urgent in the last
        quarter of the slot, and no receipt is waited for: a send waiting or
        out is looked at again at the next tick ('sent'), a mined one counts
        the slot, and after one that ended the tick asks anew after a pause
        (rules.beat_pause: 5 s, doubled at each end in the slot, at most
        60 s; 'paused' meanwhile), with no count of tries, until the slot
        ends. The reads stand at the head, and only once it is at or past
        the block of the node's last send to PoxMatching mined
        (ChainAdapter.seen); below it nothing is read or sent ('wait').
        Returns what it did."""
        head = self.chain.head_number()
        t = self.chain.block(head)['timestamp']
        slot = rules.slot_of(t, self.slot_seconds)
        if self.beat_slot == slot:
            return 'idle'
        if not rules.beat_due(t, self.slot_seconds, self.offset) and not self._stale(slot, head):
            return 'idle'
        params = self.set_in_force(t)
        if params is None:
            return 'idle'
        urgent = rules.in_last_quarter(t, self.slot_seconds)
        key = self.beat_key[1] if self.beat_key is not None and self.beat_key[0] == slot else f"beat:{slot}"
        sent = self.chain.status_of(key)
        if sent is not None and sent.state in sends.HELD:
            if urgent and sent.state == sends.WAITING:
                self.chain.want(key, None, None, None, urgent=True)
            return self._beat_answer(slot, 'sent', sent)
        if sent is not None and self.end_logged != (key, sent):
            self.end_logged = (key, sent)
            ends = self.beat_ends[1] + 1 if self.beat_ends[0] == slot else 1
            self.beat_ends = (slot, ends)
            pause = rules.beat_pause(ends)
            self.beat_again_at = self.clock() + pause
            self.logger.warning(f"Matching: the heartbeat of slot {slot} ended {sent.state}"
                                f"{f' ({sent.reason})' if sent.reason else ''}; it is asked for again in {pause} s")
        if sent is not None and self.beat_again_at is not None and self.clock() < self.beat_again_at:
            return 'paused'
        if head < self.chain.seen():
            return 'wait'
        score, age, banned_until = self.chain.standing(head)
        if rules.banned(t, banned_until):
            self._log_ban(banned_until)
            return 'banned'
        period = self.own_period(head)
        period_open = period is not None and period.to == 0
        announcing = offer is not None and offer.available and not period_open and not holding
        action = rules.beat_action(self.chain.beat_counts(head) and not announcing, age, False, period_open,
                                   holding)
        if action == 'done':
            self.beat_slot = slot
            return action
        if action == 'wait' or (action == 'announce' and (offer is None or not offer.available)):
            return 'wait'
        if action == 'announce':
            key, status = self.announce(offer, urgent=urgent, percent=params.fullBlockPercent)
        else:
            pending = self.chain.record(head)[5]
            key = f"beat:{slot}"
            status = self.chain.want(
                key, self.chain.function('beat'), 'beat', self._counted(slot),
                gas=lambda estimate: rules.beat_gas_limit(estimate, pending, self.settings.beat_gas_allowance),
                urgent=urgent, percent=params.fullBlockPercent)
        # An end seen after this ask is the end of this send.
        self.end_logged = None
        self.beat_key = (slot, key)
        return self._beat_answer(slot, action, status)

    def _stale(self, slot, head):
        """Whether the node's last counted heartbeat is BEAT_STALE_SLOTS old
        or more (nodeStanding's age), read once a slot at `head`."""
        if self.stale_read[0] != slot:
            _, age, _ = self.chain.standing(head)
            self.stale_read = (slot, int(age) >= rules.BEAT_STALE_SLOTS)
        return self.stale_read[1]

    def _beat_answer(self, slot, action, status):
        """'sent' for a send waiting or out; `action` once it is mined, the
        slot then counted; 'failed' for one that ended."""
        if status.state == sends.MINED:
            self.beat_slot = slot
            self.logger.info(f"Matching: heartbeat of slot {slot} mined in block {status.block}")
            return 'beat' if action == 'sent' else action
        if status.state in sends.ENDS:
            return 'failed'
        return 'sent'

    def _counted(self, slot):
        """The test of the heartbeat of `slot`: at a block, nodeStanding's
        age names that slot as the one of the node's last counted beat."""
        def counted(block):
            _, age, _ = self.chain.standing(block)
            return rules.slot_of(self.chain.block(block)['timestamp'], self.slot_seconds) - int(age) == int(slot)
        return counted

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

    def own_period(self, block='latest'):
        """The node's current period as PoxMatching holds it at `block`,
        None for none."""
        first, second = self.chain.current_period(self.address, block)
        if int(first) & matching.UINT32_MAX == 0:
            return None
        return matching.decode_period(matching.period_ordinal(first), first, second)

    # ------------------------------------------------- announce and pause

    def announce(self, offer, urgent=False, percent=0, mask=None):
        """(key, sends.Status) of the announce of the offer's DP request
        with the tzMask `mask` (tz_mask where None), under
        `announce:<dp request>`: its test, an open period of that request at
        the block."""
        dp = int(offer.dp_request_id)

        def opened(block):
            period = self.own_period(block)
            return period is not None and period.to == 0 and int(period.dp_request_id) == dp
        key = f"announce:{dp}"
        mask = self.tz_mask if mask is None else mask
        return key, self.chain.want(key, self.chain.function('announce', dp, int(mask)), 'announce', opened,
                                    urgent=urgent, percent=percent)

    def hold_tick(self, offer, reasons):
        """Pauses while a hold reason stands (7.8, 7.19) and announces when
        none does, the offer is AVAILABLE and unexpired and the node has no
        open period, or one at another tip than the offer's (7.3); after a
        pause the announce waits minPauseSeconds. Nothing while banned, and
        no announce while no parameter set is in force (set_in_force). The
        pause is asked of the queue under `pause:<period ordinal>`, the
        announce as announce gives it. Returns 'paused' or 'announced' once
        its send is mined, 'sent' while it is waiting or out, else
        'idle'."""
        if self.is_banned():
            return 'idle'
        period = self.own_period()
        open_period = period is not None and period.to == 0
        if reasons:
            if self.hold_logged != tuple(reasons):
                self.hold_logged = tuple(reasons)
                self.logger.info(f"Matching: the offer is held: {'; '.join(reasons)}")
            if not open_period:
                return 'idle'
            ordinal = int(period.ordinal)

            def closed(block):
                now = self.own_period(block)
                return now is None or int(now.ordinal) != ordinal or now.to != 0
            return _answer('paused', self.chain.want(f"pause:{ordinal}", self.chain.function('pause'), 'pause',
                                                     closed))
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
            _, status = self.announce(offer, percent=params.fullBlockPercent)
            return _answer('announced', status)
        return 'idle'

    def hold_reasons(self, slot_elsewhere, fee, ceiling, fee_percent, wallet_short=False):
        """The hold reasons of 7.8 and 7.19 as the node's state shows them."""
        below = False
        if self.settings.minimum_score_hold:
            score, _, _ = self.chain.standing()
            below = rules.below_default_minimum(self.chain.minimum_on(), score, True)
        return rules.hold_reasons(slot_elsewhere, rules.fee_near_ceiling(fee, ceiling, fee_percent), below,
                                  wallet_short)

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
        change, logged once ('left'). A setPayoutAddress is asked of the
        queue under `payout:<wallet>`, its test payoutAddressOf naming the
        wallet at the block; while it is waiting or out the tick answers
        'sent', after its end 'failed'."""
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
                answer = self._name_payout(to_checksum_address(wallet), 'recovered')
                if answer == 'recovered':
                    self.logger.info(f"Matching: the farm join broker {join[1]} reported, which the PoX no longer "
                                     f"names, is undone; the rewards wallet is {wallet}")
                return answer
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
            answer = self._name_payout(setting, 'set')
            if answer == 'set':
                self.logger.info(f"Matching: the rewards wallet {setting} is named")
            return answer
        if action == 'differs' and self.payout_logged != ('differs', setting):
            self.payout_logged = ('differs', setting)
            self.logger.warning(f"Matching: another rewards wallet than {setting} is named; a change is the named "
                                f"wallet's own transaction, changePayoutAddress")
        return action

    def _name_payout(self, wallet, done):
        """`done` once the setPayoutAddress of `wallet` is mined, 'sent'
        while it is waiting or out, 'failed' after its end."""
        def named(block):
            return matching.address_text(self.chain.payout_of(block)) == matching.address_text(wallet)
        return _answer(done, self.chain.want(f"payout:{matching.address_text(wallet)}",
                                             self.chain.pox_function('setPayoutAddress', wallet), 'setPayoutAddress',
                                             named))


def _answer(done, status):
    """`done` for a send mined, 'sent' for one waiting or out, 'failed' for
    one that ended."""
    if status.state == sends.MINED:
        return done
    return 'failed' if status.state in sends.ENDS else 'sent'
