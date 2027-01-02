"""A reservation broker on the chain stand-in (chain_stand_in.Chain) at the
address an order's data owner names, as ReservationBroker's rules give it
(pox-smart-contract-litvm ReservationKeepers.sol place, notice, fail,
_placeHop, _sync, _notServed, _closeWindow, _terminate;
ReservationPlacements.sol placementStep, notServedDeadlineStep, _stands,
_pick, _offerFault, _record, rankedOffers; ReservationNodes.sol
requestHandover, acceptHandover, withdrawAcceptance, _claimOpen;
ReservationHolders.sol handoverOf; libraries/ReservationShared.sol _due;
libraries/ReservationLibrary.sol keeperRefund): one reservation,
RESERVATION, with its current order, the window recorded on it and its
acceptor, its successor placed, the results and the refunding verdicts the
PoX holds of its orders, the nodes' commitments, its template versions and
their strings (TemplateLogged), the offers a place may name, its holder,
its allocation and its exhausted wait, the placement notice, the assigned
broker's held rewards and each window's deposit; the views the agent reads
(orderReservation, reservationOf, handoverOf, params, pricing, templateOf,
templateVersionOf, orderEndSlot, commitmentOf, farmOf, farmRewardOf,
rankedOffers, pendingOrdersOf), the pricing's hasBaseFee and, where a test
asks for them, the PoX's orderTerms, resultGasOf, keeperCreditOf and
settlementOutcome; the estimates, the eth_call answers and the
outcomes of notice, fail, requestHandover, place, acceptHandover and
withdrawAcceptance by the contract's checks in their order and with its
texts, from the chain's sender, a send's own _sync applying first what the
PoX holds of the current order (its result, a verdict that refunded it
while it ran) and a booking left to it. A place: the placement due, "not
due" before its moment and, for a sender other than the holder, within
replicaAllowanceSeconds after the set_template of the version it is posted
from; an exhausted wait refused while the allocation is short and ended
where it covers; the strings; an allocation short of the escrow recorded as
the wait (NONE); a sender other than the assigned broker, the holder and
the placement's acceptor, and any sender that names no offer on a placement
with an acceptor, records the placement notice where none stands for that
placement and is answered NOTED, and under one a third sender is held to a
grace and its blocks; then the first named offer that passes every test,
for a third sender with an eligible-since stamp more than a grace old and
its node free from a block at most the notice's. A mined place: Exhausted,
OrderNoticed, or OrderPlaced with the notice ended and, for a third sender,
BrokerMissed and the notice's sender credited gContest from the assigned
broker's held rewards, then the caller's gPlace from the window's deposit
for the first order placed for its window not dropped, else from the
allocation (KeeperRefunded, each credit the gas table's figure times
`factor`, at most what its source holds, none where it is 0; from a
window's deposit at most what is left of it beside the result's share, the
allocation in its place once the deposit is settled).
fail(id, order, 9): the failure of the acceptor under a notice three graces
and their blocks old at or before the window's toBlock (NodeSwapped, the
notice's sender's gContest and the caller's gFail from the window's
deposit), the void past it (HandoverAcceptanceVoided, no credit). A
window's close at the current order's result (dropped before fromBlock,
left provisional with its acceptance inside it with none placed, its
acceptor cleared otherwise with none placed) and at a refunding verdict;
the broker's termination; an order that leaves its slot pending until it
is booked (pendingOrdersOf). A booking: of each pending order whose
settlement outcome the PoX holds, by a send's _sync, and of an order by
another sender's send (book); the deposit of the window the order announced
settled at the end of the send, after its credits (_settleDeposit): while
the window stands provisional with its acceptor and none placed the
result's share alone into the allocation, with no log, the rest waiting
for the send that ends the acceptance (the placement on the acceptor, the
void); else the whole of what is left into the allocation for a missed
window, the share for a result at or after fromBlock of a window not
dropped, nothing otherwise, and the rest returned to the address the
announcement recorded (HandoverGasSettled). An announcement reserves the
result's share from the deposit (resultGasOf x the order's gasPriceCapWei
x its tokenPerPol / 1e18) and records where the rest returns: the reward
address of the announcing node's farm where it has one (farmRewardOf),
else the node. Its state at a block is the last one written at or below
it."""
import copy

from eth_abi import decode, encode
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple
from web3 import Web3

import pox_client
from chain_stand_in import Revert, abi_of, signature

RESERVATION = 1
ACTIVE = 1
HANDOVER_MISSED = 8
HANDOVER_NOT_SERVED = 9
ZERO = "0x" + "00" * 20
# What a place answers that stands and places nothing, and one that recorded
# the placement notice and placed nothing (ReservationShared.sol NONE,
# NOTED).
NONE = 2**256 - 1
NOTED = 2**256 - 2
# The assigned broker of the reservation.
ASSIGNED = "0x" + "a5" * 20
# The strings of the reservation's template version where a test names none.
STRINGS = ("v3:template-tree:etny-nodenithy-testnet-pox20:template-compose:template-challenge:certificate",
           "v3:template-code", "v4:template-input")
# The fields of reservationOf's struct and of params(), by the ABI.
BROKER_ABI = abi_of("broker")
RESERVATION_FIELDS = [c["name"] for c in next(e for e in BROKER_ABI if e.get("name") == "reservationOf")["outputs"][0]
                      ["components"]]
PARAMS_FIELDS = [c["name"] for c in next(e for e in BROKER_ABI if e.get("name") == "params")["outputs"][0]
                 ["components"]]
# The gas table's constant of each kind of a keeper's send keeperCreditOf
# answers (IEthernityCloudV2.keeperCreditOf: place, notice, fail, contest,
# end).
CREDIT_KINDS = ("gPlace", "gNotice", "gFail", "gContest", "gEnd")


class Broker:
    """The broker at `address` on `chain` beside the PoX at `pox` and the
    pricing at `pricing`, whose hasBaseFee is `base_fee`. `orders` maps each
    order of the reservation to its node; `current` the current order,
    `successor` the successor placed (None for none), `window` the window
    (fromBlock, toBlock) recorded on the current order; `params` the
    figures of params() (every other field 0); the PoX's noticeSeconds
    `notice_seconds`, the orders' gas price caps `caps` (0 where not
    named) and their gas table `table` (pox_client.GasTable), whose
    constants times `factor` credit a keeper, at most what the credit's
    source holds: the allocation, each window's deposit (`deposit` at its
    recording) or the assigned broker's held rewards (`held`); where
    `pox_answers`, the PoX's orderTerms and endTerms are answered of them.
    Of a deposit: the orders' result gas constants `result_gas` and the
    token weis per 1e18 weis of the gas token their terms froze `rates` (0
    where not named), the farms' reward addresses `rewards`; where
    `order_terms`, the PoX's orderTerms, resultGasOf and keeperCreditOf
    (the table's constant of the kind times `factor`) are answered of them;
    where `outcomes` is given ({order: outcome} from the start, set_outcome
    later), its settlementOutcome.
    Of a hand-over: the reservation's end `end`, its current template's
    handoverTimeOfDay `time_of_day`, the orders' end slots `end_slots` (0
    where not named) and their ends on the PoX `order_ends`, the nodes'
    farms `farms`, and `pull(node, amount, block)`, the token's
    transferFrom of the deposit: None where it moves it, else its own
    refusal's text. Of a place: the acceptor `acceptor` of the window
    recorded on the current order (None for none); the reservation's
    holder `holder`; its current template version `version`, the strings
    of its versions `versions` ({version: (metadata1, metadata2,
    metadata3)}, STRINGS of `version` where None) logged by TemplateLogged
    in block `logged`; the offers a place may name `offers` ({offer: (node,
    gflops)}), the GFLOPS of the offers the orders were placed on `gflops`
    ({order: gflops}), a node's fault for the reservation `faults` ({node:
    text}); the allocation `allocation` and the escrow of one order
    `escrow`; the assigned broker `assigned`; `placed(offer, node, block)`
    the PoX's placement of a mined place, answering the order's id, and
    `next_order(block)` the id a place read at `block` answers (the highest
    order and one where either is None); with `results`, the PoX's
    orderResultAt answered of the results and the verdicts. `ranked`, where
    a test sets it, is what rankedOffers answers; `since` and `free`
    ({offer: time}, {offer: block}, 0 where not named), where a test sets
    them, an offer's eligible-since stamp and the block from which its node
    is free of another reservation's hand-over; `below` the nodes below the
    farm minimum. Of an acceptance: `commitment(node, block)` a node's
    commitmentOf (the broker's own record where None), the reservation's
    hoursLeft `hours_left`, its versions' orderHours `order_hours`;
    `excluded` ({node: until}) and `bands` ({node: band}), where a test sets
    them, a node's exclusion and the band of its score. Of the reservations
    the broker holds beside RESERVATION, `reservations` in all (ids from 0):
    each with a current order and the current version, its strings logged,
    and the place answering it the refusal `elsewhere` holds for its id,
    "nothing to place" where it holds none. With `succeeded`,
    succeededHandoverOf of an order a place made the successor of a window
    answers that window."""

    def __init__(self, chain, address, pox, pricing, orders, current, window, successor=None, base_fee=False,
                 params=None, notice_seconds=0, caps=None, table=None, factor=10**9, deposit=10**24, held=10**24,
                 pox_answers=True, end=0, time_of_day=0, end_slots=None, order_ends=None, farms=None,
                 pull=lambda node, amount, block: None, acceptor=None, holder=ZERO, version=1, versions=None,
                 logged=1, offers=None, gflops=None, faults=None, allocation=10**30, escrow=0, assigned=ASSIGNED,
                 placed=None, next_order=None, results=False, commitment=None, hours_left=10**6, order_hours=24,
                 reservations=RESERVATION + 1, succeeded=False, result_gas=None, rates=None, rewards=None,
                 order_terms=False, outcomes=None):
        self.chain = chain
        self.address = Web3.to_checksum_address(address)
        self.pox = pox
        self.pricing = Web3.to_checksum_address(pricing)
        self.base_fee = base_fee
        self.params = dict({name: 0 for name in PARAMS_FIELDS}, **(params or {}))
        self.notice_seconds = notice_seconds
        self.caps = dict(caps or {})
        self.table = table
        self.factor = factor
        self.deposit = deposit
        self.end = end
        self.time_of_day = time_of_day
        self.end_slots = dict(end_slots or {})
        self.order_ends = dict(order_ends or {})
        self.farms = {str(n).lower(): f for n, f in (farms or {}).items()}
        self.pull = pull
        self.holder = str(holder).lower()
        self.versions = dict(versions or {version: STRINGS})
        self.logged = {v: logged for v in self.versions}
        # The time from which a sender other than the holder places from a
        # version (TemplateKeys.dueFrom): replicaAllowanceSeconds after its
        # set_template, 0 for a version none made.
        self.due_from = {}
        self.offers = {int(o): (str(n).lower(), int(g)) for o, (n, g) in (offers or {}).items()}
        self.gflops = dict(gflops or {})
        self.faults = {str(n).lower(): t for n, t in (faults or {}).items()}
        self.escrow = escrow
        self.assigned = str(assigned).lower()
        self.placed = placed
        self.next_order = next_order
        self.ranked = None
        self.since = {}
        self.free = {}
        self.below = set()
        self.commitment = commitment
        self.hours_left = hours_left
        self.order_hours = order_hours
        self.excluded = {}
        self.bands = {}
        self.reservations = reservations
        self.elsewhere = {}
        self.result_gas = dict(result_gas or {})
        self.rates = dict(rates or {})
        self.rewards = {str(f).lower(): str(a).lower() for f, a in (rewards or {}).items()}
        if self.address.lower() not in chain.contracts:
            chain.deploy(self.address, "broker")
        if self.pricing.lower() not in chain.contracts:
            chain.deploy(self.pricing, "pricing")
        state = {"orders": {int(o): str(n).lower() for o, n in orders.items()}, "current": current,
                 "successor": successor, "windows": {}, "noticed": {}, "results": {}, "verdicts": {},
                 "commitments": {}, "version": version, "allocation": allocation, "exhausted": False,
                 "dueSince": 0, "switchFrom": None, "pending": 0, "booked": [], "state": ACTIVE, "succeeds": {},
                 "note": None, "held": held, "misses": 0, "pendingOrders": [], "bookedOrders": [],
                 "outcomes": dict(outcomes or {})}
        if window is not None:
            node = state["orders"].get(current, ZERO)
            recorded = self._window(window[0], window[1], version, ZERO if acceptor is None else str(acceptor).lower(),
                                    announcer=node, deposit_to=node)
            if successor is not None:
                recorded.update(successor=successor, successorPlaced=True)
            state["windows"][current] = recorded
        self.states = [(0, state)]
        self.outer_outcome, self.outer_included = chain.outcome, chain.included
        chain.outcome = self.outcome
        chain.included = self.included
        for rid in range(reservations):
            for v, strings in self.versions.items():
                chain.emit(self.address, "TemplateLogged", logged, id=rid, version=v, digest=self.digest(v),
                           metadata1=strings[0], metadata2=strings[1], metadata3=strings[2])
        self._answers(pox_answers, results, succeeded, order_terms, outcomes is not None)

    def _window(self, first, last, version, acceptor=ZERO, announced_at=0, farm=ZERO, appointed=ZERO, announcer=ZERO,
                share=0, deposit_to=ZERO):
        """An announced window's record: its blocks, its template version,
        its acceptor; switched, dropped, left provisional or missed at its
        close; whether a placement notice was recorded while the placement
        named its acceptor (`noted`); the first order placed for it
        (`successor`, 0 for none) and whether one stands placed; its
        deposit, the result's share reserved from it, what the credits drew
        from it, whether it is settled, its announcing node and the address
        the rest returns to."""
        return {"fromBlock": first, "toBlock": last, "switched": False, "version": version, "acceptedBy": acceptor,
                "dropped": False, "provisional": False, "missed": False, "announcedAt": announced_at,
                "farm": str(farm).lower(), "appointed": str(appointed).lower(), "noted": False, "successor": 0,
                "successorPlaced": False, "deposit": self.deposit, "share": share, "drawn": 0, "settled": False,
                "announcer": str(announcer).lower(), "depositTo": str(deposit_to).lower()}

    def _share(self, order):
        """The result's share an announcement of `order` reserves from its
        deposit (ReservationNodes.sol requestHandover): resultGasOf x
        gasPriceCapWei x tokenPerPol / 1e18, floored."""
        return (int(self.result_gas.get(order, 0)) * int(self.caps.get(order, 0)) * int(self.rates.get(order, 0))
                // 10**18)

    def _deposit_to(self, farm, node):
        """Where the rest of an announcement's deposit returns: the reward
        address of the announcing node's farm `farm` where it has one, else
        the node."""
        reward = self.rewards.get(str(farm).lower(), ZERO) if str(farm).lower() != ZERO else ZERO
        return reward if reward != ZERO else str(node).lower()

    def digest(self, version):
        """The stringsDigest of `version`: keccak256 of the ABI encoding of
        its three strings, one given as bytes encoded as those."""
        strings = list(self.versions[version])
        return keccak(encode(["bytes" if isinstance(text, bytes) else "string" for text in strings], strings))

    # ------------------------------------------------------------ the state

    def state(self, block):
        """The state at `block`: the last one written at or below it."""
        return next(s for at, s in reversed(self.states) if at <= block)

    def write(self, block, change):
        """A state written at `block`, `change(state)` applied to a copy of
        the last one."""
        state = copy.deepcopy(self.states[-1][1])
        change(state)
        self.states.append((int(block), state))

    def result(self, order, block):
        """The PoX holds a result of `order` from `block` on, which the
        broker's own state does not show until a send applies it (_sync)."""
        self.write(block, lambda s: s["results"].__setitem__(order, int(block)))

    def verdict(self, order, block):
        """A verdict refunded `order` while it ran, in `block`: from then on
        orderResultAt answers it the time 0 and that block, and the next
        send's _sync closes its window with no result (_outcomeSeen,
        _leave)."""
        self.write(block, lambda s: s["verdicts"].__setitem__(order, int(block)))

    def notice_by(self, block):
        """Another sender's notice of the current order mined in `block`."""
        time = self.chain.time_of(block)
        self.write(block, lambda s: s["noticed"].__setitem__(s["current"], time))

    def fail_by(self, block):
        """Another sender's fail of the current order mined in `block`."""
        self.write(block, lambda s: self._switch(s, block))

    def not_served_by(self, block, order, sender):
        """Another sender's fail(id, `order`, 9) in `block`: its refusal's
        text where the broker refuses it, else None, its effects and logs
        those of a send mined then (included)."""
        why = self.refusal("fail", (RESERVATION, order, HANDOVER_NOT_SERVED), block, sender)
        if why is None:
            self._not_served(order, block, str(sender).lower())
        return why

    def accept(self, node, block):
        """`node` the acceptor of the window recorded on the current order
        from `block` on."""
        self.write(block, lambda s: s["windows"][s["current"]].__setitem__("acceptedBy", str(node).lower()))

    def top_up(self, block, amount):
        """A top-up of the allocation by `amount` in `block`: an exhausted
        wait whose escrow it covers ends, the next placement due from that
        block's time (_endWait)."""
        def change(s):
            s["allocation"] += amount
            if s["exhausted"] and s["allocation"] >= self.escrow:
                s["exhausted"] = False
                s["dueSince"] = self.chain.time_of(block)
        self.write(block, change)

    def booking(self, block):
        """A booking of a settled order left to the next send's _sync from
        `block` on."""
        self.write(block, lambda s: s.__setitem__("pending", s["pending"] + 1))

    def set_outcome(self, order, outcome, block):
        """The PoX holds the settlement outcome `outcome` of `order` from
        `block` on, which a send's _sync books the order by where it is
        pending (_outcomeSeen, _bookHop)."""
        self.write(block, lambda s: s["outcomes"].__setitem__(int(order), int(outcome)))

    def book(self, order, block, paid=True):
        """Another sender's send in `block` books `order` (_book): its _sync
        applied first, the order out of the pending ones, its result's share
        0 from then on where the PoX paid nothing for it (`paid` false), and
        at the send's end the deposits its bookings leave settled
        (_settleHop, _settleDeposit). The logs of the settlements."""
        s = copy.deepcopy(self.state(block))
        self._sync(s, block)
        deferred = s.pop("deferred", [])
        self._book(s, int(order), paid)
        self.states.append((int(block), s))
        return self._settle(deferred + [int(order)], block)

    def end_notice(self, block):
        """The standing placement notice ends in `block` as a write of the
        PoX's epoch words, of the owner's parameters, an assignment of a
        broker or a new gas table ends it (_stands)."""
        self.write(block, lambda s: s.__setitem__("note", None))

    def terminate(self, block):
        """The broker's termination of the current order in `block`
        (_terminate): with no successor placed the slot emptied, the window
        recorded on the order dropped and its acceptor cleared at or before
        its toBlock (_unseat, _closeWindow) and closed as missed past it
        (_windowClosed); with one placed the window dropped at or before its
        toBlock and the order current until a send applies its switch."""
        def change(s):
            order = s["current"]
            window = s["windows"].get(order)
            recorded = window is not None and not window["switched"]
            if s["successor"] is not None:
                if recorded and block <= window["toBlock"]:
                    window["dropped"] = True
                return
            if recorded and block > window["toBlock"]:
                self._switch(s, block)
                return
            if recorded:
                window["dropped"] = True
                window["acceptedBy"] = ZERO
            s["current"], s["switchFrom"], s["dueSince"] = None, None, self.chain.time_of(block)
            s["pendingOrders"].append(order)
        self.write(block, change)

    def place_by(self, block, offer, sender=ASSIGNED):
        """Another sender's place of `offer` (None: of no offer) mined in
        `block`, with the strings of the version due: its effects as a place
        of the node's (included), nothing where it reverts."""
        kind, value, s, info = self._place(RESERVATION, [] if offer is None else [offer], None, block,
                                           str(sender).lower())
        if kind != "revert":
            self._apply(kind, value, s, info, block, str(sender).lower())
        return kind, value

    def announce(self, block, first, last, farm=ZERO, appointed=ZERO):
        """The current order's node announces the window `first` to `last`
        in `block`, of its farm `farm`, naming `appointed`: its record, with
        the result's share reserved from the deposit and where the rest
        returns, and its HandoverRequested. An appointee that is the
        announcing node or of its farm (`farm`, or the node's farm in
        `farms`) is one the broker refuses ("appointee is the node",
        "appointee of own farm"): the helper raises."""
        order = self.state(block)["current"]
        dproc = self.state(block)["orders"][order]
        appointee = str(appointed).lower()
        if appointee != ZERO:
            own = {f for f in (str(farm).lower(), self.farms.get(dproc, ZERO)) if f != ZERO}
            if appointee == dproc or self.farms.get(appointee, ZERO) in own:
                raise ValueError("the broker refuses an appointee that is the announcing node or of its farm")
        self.write(block, lambda s: s["windows"].__setitem__(order, self._window(
            first, last, s["version"], announced_at=self.chain.time_of(block), farm=farm, appointed=appointed,
            announcer=dproc, share=self._share(order), deposit_to=self._deposit_to(farm, dproc))))
        return self.chain.emit(self.address, "HandoverRequested", block, id=RESERVATION, orderId=order, dproc=dproc,
                               fromBlock=first, toBlock=last, farm=farm, appointed=appointed)

    def set_template(self, block, version, strings):
        """The holder's template version `version` of the strings `strings`
        set in `block`: its TemplateLogged and TemplateSet, the reservation's
        current version, others placing from it replicaAllowanceSeconds
        after that block's time."""
        self.versions[version] = tuple(strings)
        self.logged[version] = block
        self.due_from[version] = self.chain.time_of(block) + int(self.params["replicaAllowanceSeconds"])
        self.chain.emit(self.address, "TemplateLogged", block, id=RESERVATION, version=version,
                        digest=self.digest(version), metadata1=strings[0], metadata2=strings[1], metadata3=strings[2])
        self.chain.emit(self.address, "TemplateSet", block, id=RESERVATION, version=version, label=bytes(32),
                        feePercent=0, hourCostWei=0)
        self.write(block, lambda s: s.__setitem__("version", version))

    def set_state(self, block, state):
        """The reservation's state `state` from `block` on; one other than
        ACTIVE ends the standing placement notice, as the holder's pause
        does."""
        def change(s):
            s["state"] = state
            if state != ACTIVE:
                s["note"] = None
        self.write(block, change)

    def _acceptance_refusal(self, name, order, block, sender):
        """Why the broker refuses acceptHandover(order) or
        withdrawAcceptance(order) from `sender` in `block`
        (ReservationNodes.sol), None where it takes it."""
        s, p, now, sender = self.state(block), self.params, self.chain.time_of(block), str(sender).lower()
        window = s["windows"].get(order)
        if name == "withdrawAcceptance":
            if window is None or window["acceptedBy"] != sender:
                return "not the acceptor"
            if not self._claim_open(window, block):
                return "claim closed"
            return None
        if window is None or not window["announcedAt"]:
            return "not announced"
        if window["switched"] or window["dropped"]:
            return "window closed"
        if window["successorPlaced"]:
            return "successor placed"
        if not self._claim_open(window, block):
            return "claim closed"
        if sender == s["orders"].get(order):
            return "announcer cannot accept"
        if sender != window["appointed"]:
            farm = self.farms.get(sender, ZERO)
            if window["farm"] == ZERO or str(farm).lower() != window["farm"]:
                return "not appointee or member"
            if window["appointed"] != ZERO and now < window["announcedAt"] + int(p["appointeeClaimSeconds"]):
                return "appointee's claim"
        if self.faults.get(sender) or self.excluded.get(sender, 0) > now:
            return "not eligible"
        if sender in self.below:
            return "below farm minimum"
        standing = window["acceptedBy"]
        if standing != ZERO:
            member = sender != window["appointed"]
            if not (member and standing != window["appointed"]
                    and self.bands.get(sender, 0) > self.bands.get(standing, 0)):
                return "already accepted"
        return None

    def _claim_open(self, window, block):
        """Whether the claim of `window` is open in `block` (_claimOpen):
        within farmClaimSeconds of its announcement, before the successor's
        due block, no order placed for it and no placement notice recorded
        while the placement named its acceptor."""
        p = self.params
        return (self.chain.time_of(block) <= window["announcedAt"] + int(p["farmClaimSeconds"])
                and block + self._prep_blocks() < window["fromBlock"] and not window["successor"]
                and not window["noted"])

    def _prep_blocks(self):
        return int(self.params["handoverPrepSeconds"]) * 1000 // max(1, int(self.params["blockMillis"]))

    def grace_blocks(self, graces):
        """The blocks `graces` times brokerGraceSeconds last at blockMillis
        (_graceBlocks)."""
        return graces * int(self.params["brokerGraceSeconds"]) * 1000 // max(1, int(self.params["blockMillis"]))

    def _acceptance_mined(self, name, order, block, sender):
        """The effects of acceptHandover or withdrawAcceptance of `sender`
        mined in `block`, and their logs."""
        sender, logs = str(sender).lower(), []
        voided = self.state(block)["windows"][order]["acceptedBy"]
        if voided != ZERO:
            logs.append(self.chain.emit(self.address, "HandoverAcceptanceVoided", block, id=RESERVATION, orderId=order,
                                        successorNode=voided))
        self.write(block, lambda s: s["windows"][order].__setitem__(
            "acceptedBy", sender if name == "acceptHandover" else ZERO))
        if name == "acceptHandover":
            logs.append(self.chain.emit(self.address, "HandoverAccepted", block, id=RESERVATION, orderId=order,
                                        successorNode=sender))
        return logs

    # ------------------------------------------------------------ the views

    def _answers(self, pox_answers, results, succeeded, order_terms, outcomes):
        chain = self.chain
        chain.answer(self.address, "orderReservation", lambda a, b: {
            "found": int(a[0]) in self.state(b)["orders"], "id": RESERVATION if int(a[0]) in self.state(b)["orders"]
            else 0})
        chain.answer(self.address, "reservationOf", lambda a, b: self._reservation(self.state(b), int(a[0])))
        chain.answer(self.address, "reservationCount", lambda a, b: self.reservations)
        chain.answer(self.address, "handoverOf", lambda a, b: self._handover(self.state(b), int(a[0])))
        if succeeded:
            chain.answer(self.address, "succeededHandoverOf", lambda a, b: self._succeeded(self.state(b), int(a[0])))
        chain.answer(self.address, "params", lambda a, b: dict(self.params))
        chain.answer(self.address, "pricing", self.pricing)
        chain.answer(self.pricing, "hasBaseFee", lambda a, b: self.base_fee)
        template = [c["name"] for c in next(e for e in BROKER_ABI if e.get("name") == "templateOf")["outputs"][0]
                    ["components"]]
        resources = [c["name"] for c in next(e for e in BROKER_ABI if e.get("name") == "templateOf")["outputs"][0]
                     ["components"][1]["components"]]
        chain.answer(self.address, "templateOf", lambda a, b: dict(
            {name: 0 for name in template}, label=bytes(32), stringsDigest=bytes(32), preferredNode=ZERO,
            resources={name: 0 for name in resources}, handoverTimeOfDay=self.time_of_day))

        def version_of(a, b):
            if int(a[1]) not in self.versions:
                return Revert("unknown version")
            return dict({name: 0 for name in template}, label=bytes(32), stringsDigest=self.digest(int(a[1])),
                        preferredNode=ZERO, resources={name: 0 for name in resources},
                        handoverTimeOfDay=self.time_of_day, loggedBlock=self.logged[int(a[1])],
                        orderHours=self.order_hours)
        chain.answer(self.address, "templateVersionOf", version_of)
        chain.answer(self.address, "rankedOffers", lambda a, b: self._ranked(self.state(b), b, int(a[2]), int(a[3])))
        chain.answer(self.address, "excludedUntil", lambda a, b: self.excluded.get(str(a[1]).lower(), 0))
        chain.answer(self.address, "remainingHours", lambda a, b: {"hoursLeft": self.hours_left, "hourCostWei": 0})
        if results:
            def result_at(a, b):
                s = self.state(b)
                block = s["results"].get(int(a[0]))
                if block:
                    return {"at": self.chain.time_of(block), "blockNumber": block}
                return {"at": 0, "blockNumber": s["verdicts"].get(int(a[0]), 0)}
            chain.answer(self.pox, "orderResultAt", result_at)
        chain.answer(self.address, "orderEndSlot", lambda a, b: self.end_slots.get(int(a[0]), 0))
        chain.answer(self.address, "farmOf", lambda a, b: self.farms.get(str(a[0]).lower(), ZERO))
        chain.answer(self.address, "farmRewardOf", lambda a, b: self.rewards.get(str(a[0]).lower(), ZERO))
        chain.answer(self.address, "pendingOrdersOf", lambda a, b: list(self.state(b)["pendingOrders"])
                     if int(a[0]) == RESERVATION else [])
        commitment = [c["name"] for c in next(e for e in BROKER_ABI if e.get("name") == "commitmentOf")["outputs"][0]
                      ["components"]]
        chain.answer(self.address, "commitmentOf", lambda a, b: dict(
            {name: 0 for name in commitment}, **(self.state(b)["commitments"].get(str(a[0]).lower(), {})
                                                 if self.commitment is None else self.commitment(str(a[0]).lower(), b))))
        if pox_answers or order_terms:
            def terms(a, b):
                return {"pricePerCuHourWei": 0, "gflops": 0, "chainFeeWei": 0,
                        "gasPriceCapWei": self.caps.get(int(a[0]), 0), "gasAllocated": 0,
                        "tokenPerPol": self.rates.get(int(a[0]), 0)}
            chain.answer(self.pox, "orderTerms", terms)
        if pox_answers:
            chain.answer(self.pox, "endTerms", {"bondPerOffer": 0, "noticeSeconds": self.notice_seconds,
                                                 "judgingSeconds": 0, "unbondSeconds": 0, "graceSeconds": 0})
        if order_terms:
            chain.answer(self.pox, "resultGasOf", lambda a, b: self.result_gas.get(int(a[0]), 0)
                         if int(a[0]) in self.state(b)["orders"] else 0)
            chain.answer(self.pox, "keeperCreditOf", lambda a, b: self.credit_of(int(a[0]), int(a[1]), b))
        if outcomes:
            chain.answer(self.pox, "settlementOutcome", lambda a, b: self.state(b)["outcomes"].get(int(a[0]), 0))
        contract = chain.contracts[self.address.lower()]
        for name in ("notice", "fail", "requestHandover"):
            contract.estimates[name] = lambda args, name=name: self._estimate(name, args)
            contract.answers[name] = lambda args, block, name=name: self._call(name, args, block)
        contract.estimates["place"] = lambda args: self._place_estimate(args)
        contract.answers["place"] = lambda args, block: self._place_call(args, block)
        for name in ("acceptHandover", "withdrawAcceptance"):
            contract.estimates[name] = lambda args, name=name: (
                lambda why: 50_000 if why is None else Revert(why))(
                self._acceptance_refusal(name, int(args[0]), self.chain.rpc_head, self.chain.sender))

    def _handover(self, s, order):
        """handoverOf(order): nothing for an order the broker did not place
        and for a dropped window, its own or its predecessor's; the window
        recorded on it; else, for a successor, its predecessor's window;
        found with every other value 0 for an order with neither. A window's
        successorPlaced and successor are its record's."""
        nothing = {"found": False, "predecessor": 0, "successorPlaced": False, "successor": 0, "fromBlock": 0,
                   "toBlock": 0}
        if order not in s["orders"]:
            return nothing
        of = order if order in s["windows"] else s["succeeds"].get(order)
        window = None if of is None else s["windows"].get(of)
        if window is None:
            return dict(nothing, found=True)
        if window["dropped"]:
            return nothing
        return {"found": True, "predecessor": of, "successorPlaced": window["successorPlaced"],
                "successor": window["successor"], "fromBlock": window["fromBlock"], "toBlock": window["toBlock"]}

    def _succeeded(self, s, order):
        """succeededHandoverOf(order): the window of the order a place made
        it the successor of, found with toBlock 0 for none."""
        predecessor = s["succeeds"].get(order)
        window = None if predecessor is None else s["windows"].get(predecessor)
        if window is None:
            return {"found": True, "predecessor": 0, "successorPlaced": False, "successor": 0, "fromBlock": 0,
                    "toBlock": 0}
        return {"found": True, "predecessor": predecessor, "successorPlaced": True, "successor": order,
                "fromBlock": window["fromBlock"], "toBlock": window["toBlock"]}

    def _reservation(self, s, rid=RESERVATION):
        if rid != RESERVATION:
            values = {name: 0 for name in RESERVATION_FIELDS}
            values.update(holder=ZERO, handoverAcceptedBy=ZERO, broker=self.assigned, state=ACTIVE, end=self.end,
                          hasOrder=True, currentOrder=1000 + rid, templateVersion=s["version"], successorPlaced=False)
            return values
        current = s["current"]
        window = s["windows"].get(current, {}) if current is not None else {}
        if window.get("switched"):
            window = {}
        values = {name: 0 for name in RESERVATION_FIELDS}
        values.update(holder=self.holder, handoverAcceptedBy=window.get("acceptedBy", ZERO), broker=self.assigned,
                      state=s["state"], end=self.end, hasOrder=current is not None, currentOrder=current or 0,
                      handoverFromBlock=window.get("fromBlock", 0), handoverToBlock=window.get("toBlock", 0),
                      successorPlaced=s["successor"] is not None, successorOrder=s["successor"] or 0,
                      templateVersion=s["version"], allocationWei=s["allocation"], brokerMisses=s["misses"])
        return values

    # ------------------------------------------------------------ the checks

    def refusal(self, name, args, block, sender, price=None):
        """Why the broker refuses `name` (notice, fail, requestHandover) with
        `args` from `sender` in `block` at the gas price `price` (None: an
        estimate, which carries none), in the contract's order, after the
        send's _sync; None where it takes it."""
        if name == "requestHandover":
            return self._handover_refusal(args, block, str(sender).lower())
        rid, order, reason = int(args[0]), int(args[1]), int(args[2])
        if name == "notice" and not self.base_fee:
            return "no notice on this chain"
        if name == "notice" and reason == HANDOVER_NOT_SERVED:
            return "not failable"
        if rid != RESERVATION:
            return "unknown reservation"
        s = copy.deepcopy(self.state(block))
        self._sync(s, block)
        if order not in s["orders"]:
            return "unknown order"
        window = s["windows"].get(order)
        if reason == HANDOVER_NOT_SERVED:
            return self._not_served_refusal(s, order, window, block, price)
        if reason != HANDOVER_MISSED or s["current"] != order or window is None or window["switched"]:
            return "not failable"
        if not block > window["toBlock"]:
            return "not due"
        noticed = s["noticed"].get(order, 0)
        if name == "notice" and noticed:
            return "order noticed"
        if name == "fail" and self.base_fee and not (noticed and self.chain.time_of(block) >= noticed
                                                      + self.notice_seconds):
            return "notice required"
        cap = self.caps.get(order, 0)
        if self.base_fee and price is not None and cap and price > cap:
            return "gas above the order's factor"
        return None

    def _not_served_refusal(self, s, order, window, block, price):
        """Why the broker refuses fail(id, order, 9) in `block` on the
        synced state `s` (notServedDeadlineStep, fail): None past the
        window's toBlock where its acceptance stands to void."""
        if window is None or window["acceptedBy"] == ZERO or window["successorPlaced"]:
            return "not failable"
        if window["switched"]:
            if not (s["current"] is None and s["switchFrom"] == order and window["provisional"]):
                return "not failable"
        elif s["current"] != order or window["dropped"]:
            return "not failable"
        if block > window["toBlock"]:
            return None
        now, grace = self.chain.time_of(block), int(self.params["brokerGraceSeconds"])
        why, due = self._due(s, block)
        if why is not None or not now < self.end:
            return "not failable"
        if not due["ready"]:
            return "not due"
        note = s["note"]
        if not self._stands(note, self._note_key(due)):
            return "notice required"
        if not (now > note["at"] + 3 * grace and block >= note["block"] + self.grace_blocks(3)):
            return "not due"
        if self.base_fee:
            if not now >= note["at"] + self.notice_seconds:
                return "notice required"
            cap = self.caps.get(order, 0)
            if price is not None and cap and price > cap:
                return "gas above the order's factor"
        return None

    def project(self, number, block):
        """The time block `number` is projected to from `block` at
        params().blockMillis (ReservationSlots.projectTime)."""
        millis, time = int(self.params["blockMillis"]), self.chain.time_of(block)
        if number >= block:
            return time + (number - block) * millis // 1000
        return max(0, time - (block - number) * millis // 1000)

    def _handover_refusal(self, args, block, sender):
        """Why requestHandover(order, fromBlock, toBlock, appointee) from
        `sender` in `block` is refused (ReservationNodes.sol requestHandover,
        _checkWindow), None where it is taken."""
        order, first, last, appointee = int(args[0]), int(args[1]), int(args[2]), str(args[3]).lower()
        s, p, now = self.state(block), self.params, self.chain.time_of(block)
        if order not in s["orders"]:
            return "unknown order"
        if sender != s["orders"][order]:
            return "not the order's node"
        if s["current"] != order:
            return "order not processing"
        if order in s["windows"]:
            return "window recorded"
        if now < s["commitments"].get(sender, {}).get("handoverAllowedAfter", 0):
            return "handover cooldown"
        first_time = self.project(first, block)
        if first_time < now + int(p["handoverNoticeSeconds"]):
            return "notice too short"
        if last < first or not int(p["handoverWindowMinBlocks"]) <= last - first <= int(p["handoverWindowBlocks"]):
            return "window span invalid"
        last_time = self.project(last, block)
        slot = first_time - first_time % 86400 + self.time_of_day
        if slot < first_time:
            slot += 86400
        if slot > last_time or slot >= (self.end_slots.get(order, 0) or self.end):
            return "no slot in window"
        if last_time + int(p["handoverSeconds"]) > self.order_ends[order]:
            return "window past order end"
        if appointee != ZERO:
            if appointee == sender:
                return "appointee is the node"
            farm = self.farms.get(sender, ZERO)
            if farm != ZERO and self.farms.get(appointee, ZERO) == farm:
                return "appointee of own farm"
            if self.faults.get(appointee) or self.excluded.get(appointee, 0) > now or appointee in self.below:
                return "appointee not eligible"
        return self.pull(sender, int(p["handoverGasDepositWei"]), block)

    def _estimate(self, name, args):
        why = self.refusal(name, args, self.chain.rpc_head, self.chain.sender)
        return 50_000 if why is None else Revert(why)

    def _call(self, name, args, block):
        why = self.refusal(name, args, block, self.chain.sender)
        return () if why is None else Revert(why)

    # ------------------------------------------------------------ a place

    def _place(self, rid, offers, strings, block, sender):
        """(kind, value, state, info) of place(rid, offers, *strings) from
        `sender` in `block` (`strings` None: the version due's), in the
        contract's order: ("revert", the reason, None, None); ("none",
        "exhausted", "waited" or "acted", the state after it, None) for a send
        that stands and places nothing (an allocation short of the order's
        escrow, recorded as the exhausted wait; a wait the allocation covers
        ended by a call that names no offer or comes before the version's
        time for others; a step refused after the send's _sync applied a
        transition); ("noted", the notice, the state after it, the placement
        due) for a send that records the placement notice; ("order", the
        offer placed on, the state before the placement, {due, third,
        note})."""
        if int(rid) != RESERVATION:
            if int(rid) < self.reservations:
                return "revert", self.elsewhere.get(int(rid), "nothing to place"), None, None
            return "revert", "unknown reservation", None, None
        s = copy.deepcopy(self.state(block))
        acted = self._sync(s, block)
        synced = copy.deepcopy(s)
        kind, value, info = self._step(s, [int(o) for o in offers], strings, block, sender)
        if kind != "revert":
            return kind, value, s, info
        if acted:
            return "none", "acted", synced, None
        return "revert", value, None, None

    def _step(self, s, offers, strings, block, sender):
        """(kind, value, info) of the placement step on the synced state `s`
        (placementStep), which it writes."""
        why, due = self._due(s, block)
        if why is not None:
            return "revert", why, None
        if not due["ready"]:
            return "revert", "not due", None
        now = self.chain.time_of(block)
        early = sender != self.holder and now < self.due_from.get(due["version"], 0)
        covered = s["allocation"] >= self.escrow
        if s["exhausted"]:
            if not covered:
                return "revert", "allocation exhausted", None
            s["exhausted"], s["dueSince"] = False, now
            if not offers or early:
                return "none", "waited", None
        if strings is not None and keccak(encode(["string", "string", "string"], list(strings))) != \
                self.digest(due["version"]):
            return "revert", "strings do not match the template", None
        if not covered:
            s["exhausted"], s["note"] = True, None
            return "none", "exhausted", None
        if early:
            return "revert", "not due", None
        grace = int(self.params["brokerGraceSeconds"])
        third = sender not in (self.assigned, self.holder, due["acceptor"])
        note = s["note"]
        if third or (not offers and due["acceptor"] != ZERO):
            key = self._note_key(due)
            if not self._stands(note, key):
                if due["acceptor"] == ZERO:
                    why, _ = self._pick(s, due, offers)
                    if why is not None:
                        return "revert", why, None
                s["note"] = {"by": sender, "at": now, "block": int(block), "key": key}
                if due["acceptor"] != ZERO:
                    s["windows"][due["predecessor"]]["noted"] = True
                return "noted", s["note"], due
            if third and not (now > note["at"] + grace and block >= note["block"] + self.grace_blocks(1)):
                return "revert", "broker's grace", None
        why, offer = self._pick(s, due, offers, now - grace if third else 0, note["block"] if note else 0)
        if why is not None:
            return "revert", why, None
        return "order", offer, {"due": due, "third": third, "note": note}

    def _note_key(self, due):
        """The placement a notice stands for (_noteKey): the version it is
        posted from, its predecessor, its acceptor and the reservation's
        end."""
        return due["version"], due["predecessor"], due["acceptor"], self.end

    @staticmethod
    def _stands(note, key):
        """Whether the notice `note` stands for the placement `key`; every
        other end of it (_stands) is a write that takes it out."""
        return note is not None and note["key"] == key

    def _sync(self, s, block):
        """Applies to `s` what the chain's facts give at `block` (_sync): a
        booking left to it, which ends an exhausted wait; the current order's
        result or a verdict that refunded it, which switches its window
        (dropped for a result before fromBlock; for a result inside it with
        none placed and an acceptor standing left provisional with its
        acceptance; with none placed its acceptor cleared otherwise; missed
        for a result or a verdict past toBlock), the order pending, and makes
        the placed successor current, with none placed the next placement due
        from the block's time; then each pending order whose settlement
        outcome the PoX holds booked, the deposit of the window it announced
        left to the end of the send (`deferred`; _outcomeSeen, _bookHop).
        Whether it applied anything."""
        acted = self._current_facts(s, block)
        for order in [o for o in s["pendingOrders"] if s["outcomes"].get(o, 0)]:
            self._book(s, order)
            s.setdefault("deferred", []).append(order)
            acted = True
        return acted

    def _current_facts(self, s, block):
        """What _sync applies of the booking left to it and of the current
        order's facts; whether it applied anything."""
        acted = False
        now = self.chain.time_of(block)
        if s["pending"]:
            s["pending"] = 0
            if s["exhausted"]:
                s["exhausted"] = False
                s["dueSince"] = now
            acted = True
        current = s["current"]
        if current is None:
            return acted
        landed, verdict = s["results"].get(current), s["verdicts"].get(current)
        by_result = landed is not None and landed <= block
        if not by_result and not (verdict is not None and verdict <= block):
            return acted
        window = s["windows"].get(current)
        if window is not None and not window["switched"]:
            window["switched"] = True
            if by_result:
                window["dropped"] = window["dropped"] or landed < window["fromBlock"]
                window["missed"] = not window["dropped"] and landed > window["toBlock"]
                window["provisional"] = (not window["dropped"] and not window["missed"] and s["successor"] is None
                                         and window["acceptedBy"] != ZERO)
            else:
                window["missed"] = not window["dropped"] and verdict > window["toBlock"]
            if s["successor"] is None and not window["provisional"]:
                window["acceptedBy"] = ZERO
        if s["successor"] is not None:
            s["current"], s["successor"] = s["successor"], None
        else:
            s["current"], s["switchFrom"] = None, current
            s["dueSince"] = now
        s["pendingOrders"].append(current)
        return True

    @staticmethod
    def _book(s, order, paid=True):
        """`order` booked on `s` (_book): out of the pending orders, its
        window's result share 0 where the PoX paid nothing for it."""
        if order in s["pendingOrders"]:
            s["pendingOrders"].remove(order)
        if order not in s["bookedOrders"]:
            s["bookedOrders"].append(order)
        window = s["windows"].get(order)
        if window is not None and not paid:
            window["share"] = 0

    def _settle(self, orders, block):
        """At the end of a send mined in `block`, after its credits, the
        deposit of the window each of `orders` announced, booked and not
        settled, settled once (_settleHop, _settleLate, _settleDeposit). The
        logs."""
        logs = []
        for order in dict.fromkeys(orders):
            s = self.state(block)
            window = s["windows"].get(order)
            if window is None or window["settled"] or order not in s["bookedOrders"]:
                continue
            found = []
            self.write(block, lambda t: found.extend(self._settle_deposit(t, order, block)))
            logs += found
        return logs

    def _settle_deposit(self, s, order, block):
        """The deposit of the window `order` announced settled on `s`
        (ReservationSteps.sol _settleDeposit): of what is left beside the
        credits drawn, while the window stands provisional with its acceptor
        and none placed the result's share alone into the allocation, with no
        log; else the window settled, the whole into the allocation for a
        missed window, the share for a result at or after fromBlock of a
        window not dropped, nothing otherwise, the rest returned, and
        HandoverGasSettled. Its logs."""
        window = s["windows"][order]
        remainder = max(0, window["deposit"] - window["drawn"])
        if window["acceptedBy"] != ZERO and not window["successorPlaced"] and window["provisional"]:
            share = min(window["share"], remainder)
            window["share"], window["drawn"] = 0, window["drawn"] + share
            s["allocation"] += share
            return []
        window["settled"] = True
        landed = s["results"].get(order)
        if window["missed"]:
            to_allocation = remainder
        elif not window["dropped"] and landed is not None and landed >= window["fromBlock"]:
            to_allocation = min(window["share"], remainder)
        else:
            to_allocation = 0
        s["allocation"] += to_allocation
        return [self.chain.emit(self.address, "HandoverGasSettled", block, id=RESERVATION, orderId=order,
                                dproc=window["announcer"], toAllocationWei=to_allocation,
                                returnedWei=remainder - to_allocation)]

    def _due(self, s, block):
        """(why, due) of the placement due on `s` at `block` (_due): `why`
        its reason where none is, else `due` {version, acceptor, due,
        ready, predecessor}."""
        if s["state"] != ACTIVE or self.assigned == ZERO:
            return "nothing to place", None
        current, now = s["current"], self.chain.time_of(block)
        if current is not None:
            if s["successor"] is not None:
                return "nothing to place", None
            window = s["windows"].get(current)
            if window is None:
                slot = self.end_slots.get(current, 0)
                if not slot:
                    return "nothing to place", None
                due = slot - int(self.params.get("slotLead", 0))
                return None, {"version": s["version"], "acceptor": ZERO, "due": due, "ready": now >= due,
                              "predecessor": current}
            if window["switched"] or window["dropped"]:
                return "nothing to place", None
            prep = self._prep_blocks()
            at = window["fromBlock"] - prep if window["fromBlock"] > prep else 0
            return None, {"version": window["version"], "acceptor": window["acceptedBy"],
                          "due": self.project(at, block), "ready": block >= at, "predecessor": current}
        if now >= self.end:
            return "nothing to place", None
        window = s["windows"].get(s["switchFrom"])
        due = {"version": s["version"], "acceptor": ZERO, "due": s["dueSince"], "ready": True,
               "predecessor": None if window is None else s["switchFrom"]}
        if window is not None and window["provisional"] and window["acceptedBy"] != ZERO:
            due.update(acceptor=window["acceptedBy"], version=window["version"])
        return None, due

    def _pick(self, s, due, offers, by=0, by_block=0):
        """(why, offer): the first of `offers` that passes every test of a
        named offer for `due` (_pick, _offerFault) and, with `by` above 0,
        whose eligible-since stamp is before `by` and whose node is free from
        a block at most `by_block` ("broker's grace" for one that passes the
        tests with a later stamp or block), else the last one's reason;
        "offers invalid" for none or more than three."""
        if not offers or len(offers) > 3:
            return "offers invalid", None
        why = None
        for offer in offers:
            why = self._offer_fault(s, due, int(offer))
            if why is None:
                if by == 0 or (self.since.get(int(offer), 0) < by and self.free.get(int(offer), 0) <= by_block):
                    return None, int(offer)
                why = "broker's grace"
        return why, None

    def _offer_fault(self, s, due, offer):
        """The reason the offer `offer` fails a test of a named offer for
        `due`, in the contract's order; None where it passes."""
        entry = self.offers.get(offer)
        if entry is None or offer in s["booked"]:
            return "offer does not fit"
        node, gflops = entry
        if due["acceptor"] != ZERO:
            if node != str(due["acceptor"]).lower():
                return "not the acceptor"
            if due["predecessor"] is not None and gflops > int(self.gflops.get(due["predecessor"], 0)):
                return "above the predecessor's gflops"
        if self.faults.get(node):
            return self.faults[node]
        if due["acceptor"] == ZERO and node in self.below:
            return "below farm minimum"
        return None

    def _ranked(self, s, block, first, count):
        """rankedOffers: the offers that pass every test of a named offer for
        the placement due (before its moment and under a recorded exhausted
        wait too), in their order, none where nothing is due; `ranked` where
        a test sets it."""
        if self.ranked is not None:
            return list(self.ranked)[first:first + count]
        why, due = self._due(copy.deepcopy(s), block)
        if why is not None:
            return []
        return [o for o in self.offers if self._offer_fault(s, due, o) is None][first:first + count]

    def _place_estimate(self, args):
        kind, value, _, _ = self._place(args[0], args[1], args[2:5], self.chain.rpc_head, self.chain.sender)
        return Revert(value) if kind == "revert" else 300_000

    def _place_call(self, args, block):
        kind, value, _, _ = self._place(args[0], args[1], args[2:5], block, self.chain.sender)
        if kind == "revert":
            return Revert(value)
        if kind == "none":
            return NONE
        if kind == "noted":
            return NOTED
        return self.next_order(block) if self.next_order is not None else max(self.state(block)["orders"]) + 1

    def _apply(self, kind, value, s, info, block, sender):
        """The state a place of `sender` mined in `block` leaves (`kind`,
        `value`, `s` and `info` of _place), its logs: Exhausted; the notice
        recorded and OrderNoticed, of the announcing order where the
        placement names an acceptor, else NONE; or the order the PoX places
        on the offer (placed) made the successor or the current order, the
        notice ended, for a third sender BrokerMissed, OrderPlaced, and the
        credits (_record, keeperRefund); at its end the deposits its _sync's
        bookings left, and the one of the window its placement names whose
        order an earlier send booked, settled (_placeHop, _settleHop)."""
        deferred = s.pop("deferred", [])
        logs = []
        if kind == "none" and value == "exhausted":
            logs.append(self.chain.emit(self.address, "Exhausted", block, id=RESERVATION,
                                        allocationWei=s["allocation"], escrowWei=self.escrow, hourCostWei=0))
        if kind == "noted":
            noticed = info["predecessor"] if info["acceptor"] != ZERO else NONE
            logs.append(self.chain.emit(self.address, "OrderNoticed", block, id=RESERVATION, orderId=noticed,
                                        reason=HANDOVER_NOT_SERVED, keeper=sender))
        source = "allocation"
        if kind == "order":
            node, gflops = self.offers[value]
            order = self.placed(value, node, block) if self.placed is not None else max(s["orders"]) + 1
            predecessor = s["current"] if s["current"] is not None else s["switchFrom"]
            s["orders"][order] = node
            s["booked"].append(value)
            s["succeeds"][order] = predecessor
            s["note"] = None
            s["allocation"] -= self.escrow
            window = None if predecessor is None else s["windows"].get(predecessor)
            if window is not None:
                if not window["successor"] and not window["dropped"]:
                    source = predecessor
                window["successor"] = order
                window["successorPlaced"] = True
            if s["current"] is not None:
                s["successor"] = order
            else:
                s["current"], s["switchFrom"] = order, None
            if info["third"]:
                s["misses"] += 1
                logs.append(self.chain.emit(self.address, "BrokerMissed", block, id=RESERVATION,
                                            broker=self.assigned, keeper=sender, misses=s["misses"]))
            logs.append(self.chain.emit(self.address, "OrderPlaced", block, id=RESERVATION, orderId=order, dproc=node,
                                        doRequestId=0, dpRequestId=value, gflops=gflops, durationHours=0, endSlot=0,
                                        escrowWei=self.escrow))
        self.states.append((int(block), s))
        if kind == "order":
            credits = [(info["note"]["by"], "gContest", "held")] if info["third"] else []
            for keeper, constant, held_by in credits + [(sender, "gPlace", source)]:
                credit = self._credit(constant, block, held_by)
                if credit:
                    logs.append(self.chain.emit(self.address, "KeeperRefunded", block, id=RESERVATION, keeper=keeper,
                                                amountWei=credit))
        return logs + self._settle(deferred + ([] if source == "allocation" else [source]), block)

    # ------------------------------------------------------------ a block

    def logs_of(self, tx_hash):
        """(name, args) of each log the receipt of `tx_hash` holds, in its
        order, decoded by the broker's ABI."""
        found = []
        for log in self.chain.receipt_logs.get(tx_hash, []):
            entry = next(e for e in BROKER_ABI if e.get("type") == "event"
                         and "0x" + keccak(text=signature(e)).hex() == log["topics"][0])
            indexed = [i for i in entry["inputs"] if i.get("indexed")]
            plain = [i for i in entry["inputs"] if not i.get("indexed")]
            args = {i["name"]: decode([collapse_if_tuple(i)], bytes.fromhex(topic[2:]))[0]
                    for i, topic in zip(indexed, log["topics"][1:])}
            args.update(zip([i["name"] for i in plain],
                            decode([collapse_if_tuple(i) for i in plain], bytes.fromhex(log["data"][2:]))))
            found.append((entry["name"], args))
        return found

    def _decoded(self, transaction):
        contract = self.chain.contracts[self.address.lower()]
        data = bytes.fromhex(transaction["data"][2:])
        entry = contract.functions[data[:4]]
        return entry["name"], decode([collapse_if_tuple(i) for i in entry["inputs"]], data[4:])

    def _price(self, transaction):
        """tx.gasprice of `transaction` in its block: an EIP-1559 one's the
        lesser of its maxFeePerGas and the base fee plus its priority fee."""
        if transaction.get("priority") is None:
            return transaction["price"]
        return min(transaction["price"], self.chain.base_fee(transaction["block"]) + int(transaction["priority"]))

    def _outer(self, transaction):
        """Whether the stand-in beneath decides `transaction`: one to another
        contract, and a commitReserved, the commitment being what the test's
        `commitment` answers."""
        return (str(transaction["to"]).lower() != self.address.lower()
                or self._decoded(transaction)[0] == "commitReserved")

    def outcome(self, transaction):
        if self._outer(transaction):
            return self.outer_outcome(transaction)
        name, args = self._decoded(transaction)
        if name == "place":
            return 0 if self._place(args[0], args[1], args[2:5], self.chain.head, transaction["from"])[0] == "revert" \
                else 1
        if name in ("acceptHandover", "withdrawAcceptance"):
            return 0 if self._acceptance_refusal(name, int(args[0]), self.chain.head, transaction["from"]) else 1
        transaction = dict(transaction, block=self.chain.head)
        return 0 if self.refusal(name, args, self.chain.head, transaction["from"], self._price(transaction)) else 1

    def included(self, transaction):
        if self._outer(transaction):
            self.outer_included(transaction)
            return
        if transaction["status"] != 1:
            return
        name, args = self._decoded(transaction)
        block = transaction["block"]
        logs = []
        if name == "requestHandover":
            self.chain.receipt_logs[transaction["hash"]] = [self._announce(args, block, transaction["from"])]
            return
        if name == "place":
            kind, value, s, info = self._place(args[0], args[1], args[2:5], block, transaction["from"])
            self.chain.receipt_logs[transaction["hash"]] = self._apply(kind, value, s, info, block,
                                                                       transaction["from"])
            return
        if name in ("acceptHandover", "withdrawAcceptance"):
            self.chain.receipt_logs[transaction["hash"]] = self._acceptance_mined(name, int(args[0]), block,
                                                                                  transaction["from"])
            return
        if name == "fail" and int(args[2]) == HANDOVER_NOT_SERVED:
            self.chain.receipt_logs[transaction["hash"]] = self._not_served(int(args[1]), block,
                                                                            str(transaction["from"]).lower())
            return
        window = self.state(block)["windows"].get(int(args[1]))
        source = int(args[1]) if window is not None and not window["dropped"] else "allocation"
        if name == "notice":
            time = self.chain.time_of(block)
            self.write(block, lambda s: s["noticed"].__setitem__(int(args[1]), time))
            logs.append(self.chain.emit(self.address, "OrderNoticed", block, id=int(args[0]), orderId=int(args[1]),
                                        reason=int(args[2]), keeper=transaction["from"]))
        else:
            self.write(block, lambda s: self._switch(s, block))
        credit = self._credit("gNotice" if name == "notice" else "gFail", block, source)
        if credit:
            logs.append(self.chain.emit(self.address, "KeeperRefunded", block, id=int(args[0]),
                                        keeper=transaction["from"], amountWei=credit))
        self.chain.receipt_logs[transaction["hash"]] = logs

    def _not_served(self, order, block, sender):
        """fail(id, order, 9) of `sender` mined in `block` (_notServed): at
        or before the window's toBlock the acceptor's failure, NodeSwapped,
        and the notice's sender credited gContest, then the caller gFail,
        from the window's deposit; past it the void,
        HandoverAcceptanceVoided, a provisional window provisional no more,
        no credit; either way the acceptor cleared, and at the end of the
        send the deposit of the window, its order booked by this send's
        _sync or an earlier send, settled (_settleLate, _settleHop). Its
        logs."""
        s = copy.deepcopy(self.state(block))
        self._sync(s, block)
        deferred = s.pop("deferred", [])
        window = s["windows"][order]
        acceptor, past, logs = window["acceptedBy"], block > window["toBlock"], []
        if past:
            logs.append(self.chain.emit(self.address, "HandoverAcceptanceVoided", block, id=RESERVATION,
                                        orderId=order, successorNode=acceptor))
            window["provisional"] = False
        else:
            until = self.chain.time_of(block) + int(self.params["excludeSeconds"])
            logs.append(self.chain.emit(self.address, "NodeSwapped", block, id=RESERVATION, orderId=order,
                                        dproc=acceptor, reason=HANDOVER_NOT_SERVED, excludedUntil=until))
        window["acceptedBy"] = ZERO
        note = s["note"]
        self.states.append((int(block), s))
        if not past:
            for keeper, constant in ((note["by"], "gContest"), (sender, "gFail")):
                credit = self._credit(constant, block, order)
                if credit:
                    logs.append(self.chain.emit(self.address, "KeeperRefunded", block, id=RESERVATION,
                                                keeper=keeper, amountWei=credit))
        return logs + self._settle(deferred + [order], block)

    def _announce(self, args, block, sender):
        """The window of requestHandover recorded on its order and on the
        reservation, the result's share reserved from its deposit and where
        the rest returns, the node's handoverAllowedAfter set to its
        toBlock's projected time and handoverCooldownSeconds; its
        HandoverRequested."""
        order, first, last, appointee = int(args[0]), int(args[1]), int(args[2]), str(args[3])
        after = self.project(last, block) + int(self.params["handoverCooldownSeconds"])
        farm = self.farms.get(sender.lower(), ZERO)

        def record(s):
            s["windows"][order] = self._window(first, last, s["version"], announced_at=self.chain.time_of(block),
                                               farm=farm, appointed=appointee, announcer=sender,
                                               share=self._share(order), deposit_to=self._deposit_to(farm, sender))
            s["commitments"].setdefault(sender.lower(), {})["handoverAllowedAfter"] = after
        self.write(block, record)
        return self.chain.emit(self.address, "HandoverRequested", block, id=RESERVATION, orderId=order, dproc=sender,
                               fromBlock=first, toBlock=last, farm=self.farms.get(sender.lower(), ZERO),
                               appointed=appointee)

    def _switch(self, s, block):
        """The current order's window switched by its fail of
        HANDOVER_MISSED or past its toBlock (_windowClosed): missed unless
        dropped, the order pending, the successor placed the current order;
        with none placed its acceptor cleared and the next placement due from
        the block's time."""
        order = s["current"]
        window = s["windows"][order]
        window["switched"] = True
        window["missed"] = not window["dropped"]
        s["pendingOrders"].append(order)
        if s["successor"] is not None:
            s["current"], s["successor"] = s["successor"], None
            return
        window["acceptedBy"] = ZERO
        s["current"], s["switchFrom"], s["dueSince"] = None, order, self.chain.time_of(block)

    def credit_of(self, order, kind, block):
        """keeperCreditOf(order, kind) of the PoX at `block` (the credit
        before the broker divides kinds 0 to 2 by the gas level): the
        table's constant of the kind (CREDIT_KINDS) times the factor; 0 for
        another kind, with no table, and but for kind 4 for an unknown
        order."""
        if self.table is None or not 0 <= kind < len(CREDIT_KINDS):
            return 0
        if kind < len(CREDIT_KINDS) - 1 and order not in self.state(block)["orders"]:
            return 0
        return int(getattr(self.table, CREDIT_KINDS[kind])) * self.factor

    def _credit(self, constant, block, source):
        """The keeper's credit of a send mined in `block`: the constant of
        the table times the factor, at most what its source holds, taken
        from it: the allocation (a credit above 0 ends the standing notice),
        the assigned broker's held rewards ("held"), or the deposit of the
        window of the order `source`, what is left of it beside the result's
        share and the credits drawn, the allocation in its place once it is
        settled (keeperRefund)."""
        if self.table is None:
            return 0
        s = self.state(block)
        if source not in ("allocation", "held") and s["windows"][source]["settled"]:
            source = "allocation"
        if source == "allocation":
            holds = s["allocation"]
        elif source == "held":
            holds = s["held"]
        else:
            window = s["windows"][source]
            holds = max(0, window["deposit"] - window["share"] - window["drawn"])
        credit = max(0, min(int(getattr(self.table, constant)) * self.factor, holds))

        def change(t):
            if source == "allocation":
                t["allocation"] -= credit
                if credit:
                    t["note"] = None
            elif source == "held":
                t["held"] -= credit
            else:
                t["windows"][source]["drawn"] += credit
        self.write(block, change)
        return credit


def table_of(words):
    """The pox_client.GasTable of version 1 of the three words `words`."""
    return pox_client.gas_table_of(1, words["first"], words["second"], words["third"])
