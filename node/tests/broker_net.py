"""A reservation broker on the chain stand-in (chain_stand_in.Chain) at the
address an order's data owner names, as ReservationBroker's rules give it
(pox-smart-contract-litvm ReservationKeepers.sol notice, fail, place,
_placeHop, _sync; ReservationPlacements.sol placementStep, _due, _pick,
_offerFault, rankedOffers; ReservationNodes.sol requestHandover,
_checkWindow; ReservationHolders.sol; libraries/ReservationSlots.sol): one
reservation, RESERVATION, with its current order, the window recorded on it
and its acceptor, the notice of an order, its successor placed, the results
the PoX holds of its orders, the nodes' commitments, its template versions
and their strings (TemplateLogged), the offers a place may name, its
allocation and its exhausted wait; the views the agent reads
(orderReservation, reservationOf, handoverOf, params, pricing, templateOf,
templateVersionOf, orderEndSlot, commitmentOf, farmOf, rankedOffers) and the
pricing's hasBaseFee; the estimates, the eth_call answers and the outcomes
of notice, fail, requestHandover and place by the contract's checks in
their order and with its texts, from the chain's sender, a window checked
on the projection of the block that mines it, a place's own _sync applying
a result the PoX holds of the current order (the switch, with none placed
the next placement due from its block) and a booking left to it; a mined
send's effects, the credit's KeeperRefunded (the keeper's gas table figure
times `factor`, at most what the source holds), the notice's OrderNoticed,
the announcement's HandoverRequested, a place's OrderPlaced or Exhausted in
its receipt. Its state at a block is the last one written at or below it."""
import copy

from eth_abi import decode, encode
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple
from web3 import Web3

import pox_client
from chain_stand_in import Revert, abi_of

RESERVATION = 1
ACTIVE = 1
HANDOVER_MISSED = 8
ZERO = "0x" + "00" * 20
# What a place answers that stands and places nothing.
NONE = 2**256 - 1
# The assigned broker of the reservation, whose place meets no grace.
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


class Broker:
    """The broker at `address` on `chain` beside the PoX at `pox` and the
    pricing at `pricing`, whose hasBaseFee is `base_fee`. `orders` maps each
    order of the reservation to its node; `current` the current order,
    `successor` the successor placed (None for none), `window` the window
    (fromBlock, toBlock) recorded on the current order; `params` the
    figures of params() (every other field 0); the PoX's noticeSeconds
    `notice_seconds`, the orders' gas price caps `caps` (0 where not
    named) and their gas table `table` (pox_client.GasTable), whose gNotice
    and gFail times `factor` credit a keeper, at most `source`; where
    `pox_answers`, the PoX's orderTerms and endTerms are answered of them.
    Of a hand-over: the reservation's end `end`, its current template's
    handoverTimeOfDay `time_of_day`, the orders' end slots `end_slots` (0
    where not named) and their ends on the PoX `order_ends`, the nodes'
    farms `farms`, and `pull(node, amount, block)`, the token's
    transferFrom of the deposit: None where it moves it, else its own
    refusal's text. Of a place: the acceptor `acceptor` of the window
    recorded on the current order (None for none); the reservation's
    current template version `version`, the strings of its versions
    `versions` ({version: (metadata1, metadata2, metadata3)}, STRINGS of
    `version` where None) logged by TemplateLogged in block `logged`; the
    offers a place may name `offers` ({offer: (node, gflops)}), the GFLOPS of
    the offers the orders were placed on `gflops` ({order: gflops}), a
    node's fault for the reservation `faults` ({node: text}); the
    allocation `allocation` and the escrow of one order `escrow`; the
    assigned broker `assigned`; `placed(offer, node, block)` the PoX's
    placement of a mined place, answering the order's id, and
    `next_order(block)` the id a place read at `block` answers (the
    highest order and one where either is None); with `results`, the PoX's
    orderResultAt answered of the results. `ranked`, where a test sets it,
    is what rankedOffers answers. Of an acceptance: `commitment(node,
    block)` a node's commitmentOf (the broker's own record where None), the
    reservation's hoursLeft `hours_left`, its versions' orderHours
    `order_hours`; `excluded` ({node: until}) and `bands` ({node: band}),
    where a test sets them, a node's exclusion and the band of its score.
    Of the reservations the broker holds beside RESERVATION, `reservations`
    in all (ids from 0): each with a current order and the current version,
    its strings logged, and the place answering it the refusal `elsewhere`
    holds for its id, "nothing to place" where it holds none. With
    `succeeded`, succeededHandoverOf of an order a place made the successor
    of a window answers that window."""

    def __init__(self, chain, address, pox, pricing, orders, current, window, successor=None, base_fee=False,
                 params=None, notice_seconds=0, caps=None, table=None, factor=10**9, source=10**24,
                 pox_answers=True, end=0, time_of_day=0, end_slots=None, order_ends=None, farms=None,
                 pull=lambda node, amount, block: None, acceptor=None, version=1, versions=None, logged=1,
                 offers=None, gflops=None, faults=None, allocation=10**30, escrow=0, assigned=ASSIGNED,
                 placed=None, next_order=None, results=False, commitment=None, hours_left=10**6, order_hours=24,
                 reservations=RESERVATION + 1, succeeded=False):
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
        self.end = end
        self.time_of_day = time_of_day
        self.end_slots = dict(end_slots or {})
        self.order_ends = dict(order_ends or {})
        self.farms = {str(n).lower(): f for n, f in (farms or {}).items()}
        self.pull = pull
        self.versions = dict(versions or {version: STRINGS})
        self.logged = {v: logged for v in self.versions}
        self.offers = {int(o): (str(n).lower(), int(g)) for o, (n, g) in (offers or {}).items()}
        self.gflops = dict(gflops or {})
        self.faults = {str(n).lower(): t for n, t in (faults or {}).items()}
        self.escrow = escrow
        self.assigned = str(assigned).lower()
        self.placed = placed
        self.next_order = next_order
        self.ranked = None
        self.commitment = commitment
        self.hours_left = hours_left
        self.order_hours = order_hours
        self.excluded = {}
        self.bands = {}
        self.reservations = reservations
        self.elsewhere = {}
        if self.address.lower() not in chain.contracts:
            chain.deploy(self.address, "broker")
        if self.pricing.lower() not in chain.contracts:
            chain.deploy(self.pricing, "pricing")
        state = {"orders": {int(o): str(n).lower() for o, n in orders.items()}, "current": current,
                 "successor": successor, "windows": {}, "noticed": {}, "results": {}, "source": source,
                 "commitments": {}, "version": version, "allocation": allocation, "exhausted": False,
                 "dueSince": 0, "switchFrom": None, "pending": 0, "booked": [], "state": ACTIVE, "succeeds": {}}
        if window is not None:
            state["windows"][current] = self._window(window[0], window[1], version,
                                                     ZERO if acceptor is None else str(acceptor).lower())
        self.states = [(0, state)]
        self.outer_outcome, self.outer_included = chain.outcome, chain.included
        chain.outcome = self.outcome
        chain.included = self.included
        for rid in range(reservations):
            for v, strings in self.versions.items():
                chain.emit(self.address, "TemplateLogged", logged, id=rid, version=v, digest=self.digest(v),
                           metadata1=strings[0], metadata2=strings[1], metadata3=strings[2])
        self._answers(pox_answers, results, succeeded)

    @staticmethod
    def _window(first, last, version, acceptor=ZERO, announced_at=0, farm=ZERO, appointed=ZERO):
        return {"fromBlock": first, "toBlock": last, "switched": False, "version": version, "acceptedBy": acceptor,
                "dropped": False, "provisional": False, "announcedAt": announced_at, "farm": str(farm).lower(),
                "appointed": str(appointed).lower()}

    def digest(self, version):
        """The stringsDigest of `version`: keccak256 of the ABI encoding of
        its three strings."""
        return keccak(encode(["string", "string", "string"], list(self.versions[version])))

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

    def notice_by(self, block):
        """Another sender's notice of the current order mined in `block`."""
        time = self.chain.time_of(block)
        self.write(block, lambda s: s["noticed"].__setitem__(s["current"], time))

    def fail_by(self, block):
        """Another sender's fail of the current order mined in `block`."""
        self.write(block, self._switch)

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

    def place_by(self, block, offer, sender=ASSIGNED):
        """Another sender's place of `offer` mined in `block`, with the
        strings of the version due: its effects as a place of the node's
        (included), nothing where it reverts."""
        kind, value, s = self._place(RESERVATION, [offer], None, block, str(sender).lower())
        if kind != "revert":
            self._apply(kind, value, s, block, str(sender).lower())
        return kind, value

    def announce(self, block, first, last, farm=ZERO, appointed=ZERO):
        """The current order's node announces the window `first` to `last`
        in `block`, of its farm `farm`, naming `appointed`: its record and
        its HandoverRequested."""
        order = self.state(block)["current"]
        self.write(block, lambda s: s["windows"].__setitem__(order, self._window(
            first, last, s["version"], announced_at=self.chain.time_of(block), farm=farm, appointed=appointed)))
        return self.chain.emit(self.address, "HandoverRequested", block, id=RESERVATION, orderId=order,
                               dproc=self.state(block)["orders"][order], fromBlock=first, toBlock=last, farm=farm,
                               appointed=appointed)

    def set_template(self, block, version, strings):
        """The holder's template version `version` of the strings `strings`
        set in `block`: its TemplateLogged and TemplateSet, the reservation's
        current version."""
        self.versions[version] = tuple(strings)
        self.logged[version] = block
        self.chain.emit(self.address, "TemplateLogged", block, id=RESERVATION, version=version,
                        digest=self.digest(version), metadata1=strings[0], metadata2=strings[1], metadata3=strings[2])
        self.chain.emit(self.address, "TemplateSet", block, id=RESERVATION, version=version, label=bytes(32),
                        feePercent=0, hourCostWei=0)
        self.write(block, lambda s: s.__setitem__("version", version))

    def set_state(self, block, state):
        """The reservation's state `state` from `block` on."""
        self.write(block, lambda s: s.__setitem__("state", state))

    def _acceptance_refusal(self, name, order, block, sender):
        """Why the broker refuses acceptHandover(order) or
        withdrawAcceptance(order) from `sender` in `block`
        (ReservationNodes.sol), None where it takes it."""
        s, p, now, sender = self.state(block), self.params, self.chain.time_of(block), str(sender).lower()
        window = s["windows"].get(order)
        if name == "withdrawAcceptance":
            if window is None or window["acceptedBy"] != sender:
                return "not the acceptor"
            if now > window["announcedAt"] + int(p["farmClaimSeconds"]):
                return "claim closed"
            return None
        if window is None or not window["announcedAt"]:
            return "not announced"
        if window["switched"] or window["dropped"]:
            return "window closed"
        if s["successor"] is not None:
            return "successor placed"
        if now > window["announcedAt"] + int(p["farmClaimSeconds"]):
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
        standing = window["acceptedBy"]
        if standing != ZERO:
            member = sender != window["appointed"]
            if not (member and standing != window["appointed"]
                    and self.bands.get(sender, 0) > self.bands.get(standing, 0)):
                return "already accepted"
        return None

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

    def _answers(self, pox_answers, results, succeeded):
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
                block = self.state(b)["results"].get(int(a[0]))
                return {"at": self.chain.time_of(block) if block else 0, "blockNumber": block or 0}
            chain.answer(self.pox, "orderResultAt", result_at)
        chain.answer(self.address, "orderEndSlot", lambda a, b: self.end_slots.get(int(a[0]), 0))
        chain.answer(self.address, "farmOf", lambda a, b: self.farms.get(str(a[0]).lower(), ZERO))
        commitment = [c["name"] for c in next(e for e in BROKER_ABI if e.get("name") == "commitmentOf")["outputs"][0]
                      ["components"]]
        chain.answer(self.address, "commitmentOf", lambda a, b: dict(
            {name: 0 for name in commitment}, **(self.state(b)["commitments"].get(str(a[0]).lower(), {})
                                                 if self.commitment is None else self.commitment(str(a[0]).lower(), b))))
        if pox_answers:
            def terms(a, b):
                return {"pricePerCuHourWei": 0, "gflops": 0, "chainFeeWei": 0,
                        "gasPriceCapWei": self.caps.get(int(a[0]), 0), "gasAllocated": 0, "tokenPerPol": 0}
            chain.answer(self.pox, "orderTerms", terms)
            chain.answer(self.pox, "endTerms", {"bondPerOffer": 0, "noticeSeconds": self.notice_seconds,
                                                 "judgingSeconds": 0, "unbondSeconds": 0, "graceSeconds": 0})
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
        """handoverOf(order): the window recorded on it, found false for
        none and for a window dropped."""
        window = s["windows"].get(order)
        if window is None or window["dropped"]:
            return {"found": False, "predecessor": 0, "successorPlaced": False, "successor": 0, "fromBlock": 0,
                    "toBlock": 0}
        return {"found": True, "predecessor": order, "successorPlaced": s["successor"] is not None,
                "successor": s["successor"] or 0, "fromBlock": window["fromBlock"], "toBlock": window["toBlock"]}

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
        values.update(holder=ZERO, handoverAcceptedBy=window.get("acceptedBy", ZERO), broker=self.assigned,
                      state=s["state"], end=self.end, hasOrder=current is not None, currentOrder=current or 0,
                      handoverFromBlock=window.get("fromBlock", 0), handoverToBlock=window.get("toBlock", 0),
                      successorPlaced=s["successor"] is not None, successorOrder=s["successor"] or 0,
                      templateVersion=s["version"], allocationWei=s["allocation"])
        return values

    # ------------------------------------------------------------ the checks

    def refusal(self, name, args, block, sender, price=None):
        """Why the broker refuses `name` (notice, fail, requestHandover) with
        `args` from `sender` in `block` at the gas price `price` (None: an
        estimate, which carries none), in the contract's order; None where
        it takes it."""
        if name == "requestHandover":
            return self._handover_refusal(args, block, str(sender).lower())
        rid, order, reason = int(args[0]), int(args[1]), int(args[2])
        s = self.state(block)
        if name == "notice" and not self.base_fee:
            return "no notice on this chain"
        if rid != RESERVATION:
            return "unknown reservation"
        current = self._synced(s, block)
        if order not in s["orders"]:
            return "unknown order"
        window = s["windows"].get(order)
        if reason != HANDOVER_MISSED or current != order or window is None or window["switched"]:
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
        return self.pull(sender, int(p["handoverGasDepositWei"]), block)

    def _synced(self, s, block):
        """The current order once the PoX's facts are applied (_sync): a
        current order whose result the PoX holds at `block` leaves its slot
        to its successor."""
        current = s["current"]
        if current is not None and s["results"].get(current, block + 1) <= block:
            return s["successor"]
        return current

    def _estimate(self, name, args):
        why = self.refusal(name, args, self.chain.rpc_head, self.chain.sender)
        return 50_000 if why is None else Revert(why)

    def _call(self, name, args, block):
        why = self.refusal(name, args, block, self.chain.sender)
        return () if why is None else Revert(why)

    # ------------------------------------------------------------ a place

    def _place(self, rid, offers, strings, block, sender):
        """(kind, value, state) of place(rid, offers, *strings) from `sender`
        in `block` (`strings` None: the version due's): ("revert", the
        reason, None); ("none", "exhausted" or "acted", the state after it)
        for a send that stands and places nothing (an allocation that does
        not cover the order's escrow, recorded as the exhausted wait; a step
        refused after the send's _sync applied a transition); ("order", the
        offer placed on, the state before the placement), in the contract's
        order."""
        if int(rid) != RESERVATION:
            if int(rid) < self.reservations:
                return "revert", self.elsewhere.get(int(rid), "nothing to place"), None
            return "revert", "unknown reservation", None
        s = copy.deepcopy(self.state(block))
        acted = self._sync(s, block)
        why, due = self._due(s, block)
        if why is None and not due["ready"]:
            why = "not due"
        if why is None and sender != self.assigned and self.chain.time_of(block) <= due["due"] + int(
                self.params["brokerGraceSeconds"]):
            why = "broker's grace"
        if why is None and strings is not None and keccak(encode(["string", "string", "string"], list(strings))) != \
                self.digest(due["version"]):
            why = "strings do not match the template"
        if why is None and s["allocation"] < self.escrow:
            s["exhausted"] = True
            return "none", "exhausted", s
        if why is None:
            why, offer = self._pick(s, due, offers)
            if why is None:
                return "order", offer, s
        if acted:
            return "none", "acted", s
        return "revert", why, None

    def _sync(self, s, block):
        """Applies to `s` what the chain's facts give at `block` (_sync): a
        booking left to it, which ends an exhausted wait; the current order's
        result, which switches its window (dropped for a result before
        fromBlock, the acceptor's provisional placement still due for one
        inside it with none placed) and makes the placed successor current,
        with none placed the next placement due from the block's time.
        Whether it applied anything."""
        acted = False
        if s["pending"]:
            s["pending"] = 0
            if s["exhausted"]:
                s["exhausted"] = False
                s["dueSince"] = self.chain.time_of(block)
            acted = True
        current = s["current"]
        if current is not None and s["results"].get(current, block + 1) <= block:
            landed, window = s["results"][current], s["windows"].get(current)
            if window is not None and not window["switched"]:
                window["switched"] = True
                window["dropped"] = landed < window["fromBlock"]
                window["provisional"] = (window["fromBlock"] <= landed <= window["toBlock"] and s["successor"] is None
                                         and window["acceptedBy"] != ZERO)
            if s["successor"] is not None:
                s["current"], s["successor"] = s["successor"], None
            else:
                s["current"], s["switchFrom"] = None, current
                s["dueSince"] = self.chain.time_of(block)
            acted = True
        return acted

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
            if s["exhausted"]:
                return "allocation exhausted", None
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
            prep = int(self.params["handoverPrepSeconds"]) * 1000 // max(1, int(self.params["blockMillis"]))
            at = window["fromBlock"] - prep if window["fromBlock"] > prep else 0
            return None, {"version": window["version"], "acceptor": window["acceptedBy"],
                          "due": self.project(at, block), "ready": block >= at, "predecessor": current}
        if now >= self.end:
            return "nothing to place", None
        if s["exhausted"]:
            return "allocation exhausted", None
        due = {"version": s["version"], "acceptor": ZERO, "due": s["dueSince"], "ready": True,
               "predecessor": s["switchFrom"]}
        window = s["windows"].get(s["switchFrom"])
        if window is not None and window["provisional"] and window["acceptedBy"] != ZERO:
            due.update(acceptor=window["acceptedBy"], version=window["version"])
        return None, due

    def _pick(self, s, due, offers):
        """(why, offer): the first of `offers` that passes every test of a
        named offer for `due` (_pick, _offerFault), else the last one's
        reason; "offers invalid" for none or more than three."""
        if not offers or len(offers) > 3:
            return "offers invalid", None
        why = None
        for offer in offers:
            why = self._offer_fault(s, due, int(offer))
            if why is None:
                return None, int(offer)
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
        return self.faults.get(node)

    def _ranked(self, s, block, first, count):
        """rankedOffers: the offers that pass every test of a named offer for
        the placement due (before its moment too), in their order, none
        where nothing is due; `ranked` where a test sets it."""
        if self.ranked is not None:
            return list(self.ranked)[first:first + count]
        why, due = self._due(copy.deepcopy(s), block)
        if why is not None:
            return []
        return [o for o in self.offers if self._offer_fault(s, due, o) is None][first:first + count]

    def _place_estimate(self, args):
        kind, value, _ = self._place(args[0], args[1], args[2:5], self.chain.rpc_head, self.chain.sender)
        return Revert(value) if kind == "revert" else 300_000

    def _place_call(self, args, block):
        kind, value, _ = self._place(args[0], args[1], args[2:5], block, self.chain.sender)
        if kind == "revert":
            return Revert(value)
        if kind == "none":
            return NONE
        return self.next_order(block) if self.next_order is not None else max(self.state(block)["orders"]) + 1

    def _apply(self, kind, value, s, block, sender):
        """The state a place of `sender` mined in `block` leaves (`kind`,
        `value`, `s` of _place), its logs: Exhausted, or the order the PoX
        places on the offer (placed) made the successor or the current
        order, OrderPlaced and the keeper's credit (gPlace)."""
        logs = []
        if kind == "none" and value == "exhausted":
            logs.append(self.chain.emit(self.address, "Exhausted", block, id=RESERVATION,
                                        allocationWei=s["allocation"], escrowWei=self.escrow, hourCostWei=0))
        if kind == "order":
            node, gflops = self.offers[value]
            order = self.placed(value, node, block) if self.placed is not None else max(s["orders"]) + 1
            s["orders"][order] = node
            s["booked"].append(value)
            s["succeeds"][order] = s["current"] if s["current"] is not None else s["switchFrom"]
            if s["current"] is not None:
                s["successor"] = order
            else:
                s["current"], s["switchFrom"] = order, None
            logs.append(self.chain.emit(self.address, "OrderPlaced", block, id=RESERVATION, orderId=order, dproc=node,
                                        doRequestId=0, dpRequestId=value, gflops=gflops, durationHours=0, endSlot=0,
                                        escrowWei=self.escrow))
        self.states.append((int(block), s))
        if kind == "order":
            credit = self._credit("gPlace", block)
            if credit:
                logs.append(self.chain.emit(self.address, "KeeperRefunded", block, id=RESERVATION, keeper=sender,
                                            amountWei=credit))
        return logs

    # ------------------------------------------------------------ a block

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

    def outcome(self, transaction):
        if str(transaction["to"]).lower() != self.address.lower():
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
        if str(transaction["to"]).lower() != self.address.lower():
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
            kind, value, s = self._place(args[0], args[1], args[2:5], block, transaction["from"])
            self.chain.receipt_logs[transaction["hash"]] = self._apply(kind, value, s, block, transaction["from"])
            return
        if name in ("acceptHandover", "withdrawAcceptance"):
            self.chain.receipt_logs[transaction["hash"]] = self._acceptance_mined(name, int(args[0]), block,
                                                                                  transaction["from"])
            return
        if name == "notice":
            time = self.chain.time_of(block)
            self.write(block, lambda s: s["noticed"].__setitem__(int(args[1]), time))
            logs.append(self.chain.emit(self.address, "OrderNoticed", block, id=int(args[0]), orderId=int(args[1]),
                                        reason=int(args[2]), keeper=transaction["from"]))
        else:
            self.write(block, self._switch)
        credit = self._credit("gNotice" if name == "notice" else "gFail", block)
        if credit:
            logs.append(self.chain.emit(self.address, "KeeperRefunded", block, id=int(args[0]),
                                        keeper=transaction["from"], amountWei=credit))
        self.chain.receipt_logs[transaction["hash"]] = logs

    def _announce(self, args, block, sender):
        """The window of requestHandover recorded on its order and on the
        reservation, the node's handoverAllowedAfter set to its toBlock's
        projected time and handoverCooldownSeconds; its HandoverRequested."""
        order, first, last, appointee = int(args[0]), int(args[1]), int(args[2]), str(args[3])
        after = self.project(last, block) + int(self.params["handoverCooldownSeconds"])

        def record(s):
            s["windows"][order] = self._window(first, last, s["version"], announced_at=self.chain.time_of(block),
                                               farm=self.farms.get(sender.lower(), ZERO), appointed=appointee)
            s["commitments"].setdefault(sender.lower(), {})["handoverAllowedAfter"] = after
        self.write(block, record)
        return self.chain.emit(self.address, "HandoverRequested", block, id=RESERVATION, orderId=order, dproc=sender,
                               fromBlock=first, toBlock=last, farm=self.farms.get(sender.lower(), ZERO),
                               appointed=appointee)

    def _switch(self, s):
        """The current order's window switched by its fail: the successor
        placed is the current order, none where none is."""
        s["windows"][s["current"]]["switched"] = True
        s["current"], s["successor"] = s["successor"], None

    def _credit(self, constant, block):
        """The keeper's credit of a send mined in `block`: the constant of
        the table times the factor, at most what the source holds, taken
        from it."""
        if self.table is None:
            return 0
        credit = min(int(getattr(self.table, constant)) * self.factor, self.state(block)["source"])
        self.write(block, lambda s: s.__setitem__("source", s["source"] - credit))
        return credit


def table_of(words):
    """The pox_client.GasTable of version 1 of the three words `words`."""
    return pox_client.gas_table_of(1, words["first"], words["second"], words["third"])
