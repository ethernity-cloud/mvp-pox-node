"""A reservation broker on the chain stand-in (chain_stand_in.Chain) at the
address an order's data owner names, as ReservationBroker's rules give it
(pox-smart-contract-litvm ReservationKeepers.sol notice, fail;
ReservationHolders.sol): one reservation, RESERVATION, with its current
order, the window recorded on it, the notice of an order, its successor
placed, the results the PoX holds of its orders; the views the agent reads
(orderReservation, reservationOf, params, pricing) and the pricing's
hasBaseFee; the estimates, the eth_call answers and the outcomes of notice
and fail by the contract's checks in their order and with its texts, from
the chain's sender; a mined send's effects, the credit's KeeperRefunded (the
keeper's gas table figure times `factor`, at most what the source holds)
and the notice's OrderNoticed in its receipt. Its state at a block is the
last one written at or below it."""
import copy

from eth_abi import decode
from eth_utils.abi import collapse_if_tuple
from web3 import Web3

import pox_client
from chain_stand_in import Revert, abi_of

RESERVATION = 1
ACTIVE = 1
HANDOVER_MISSED = 8
ZERO = "0x" + "00" * 20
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
    and gFail times `factor` credit a keeper, at most `source`."""

    def __init__(self, chain, address, pox, pricing, orders, current, window, successor=None, base_fee=False,
                 params=None, notice_seconds=0, caps=None, table=None, factor=10**9, source=10**24):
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
        if self.address.lower() not in chain.contracts:
            chain.deploy(self.address, "broker")
        if self.pricing.lower() not in chain.contracts:
            chain.deploy(self.pricing, "pricing")
        state = {"orders": {int(o): str(n).lower() for o, n in orders.items()}, "current": current,
                 "successor": successor, "windows": {}, "noticed": {}, "results": {}, "source": source}
        if window is not None:
            state["windows"][current] = {"fromBlock": window[0], "toBlock": window[1], "switched": False}
        self.states = [(0, state)]
        self.outer_outcome, self.outer_included = chain.outcome, chain.included
        chain.outcome = self.outcome
        chain.included = self.included
        self._answers()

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

    # ------------------------------------------------------------ the views

    def _answers(self):
        chain = self.chain
        chain.answer(self.address, "orderReservation", lambda a, b: {
            "found": int(a[0]) in self.state(b)["orders"], "id": RESERVATION if int(a[0]) in self.state(b)["orders"]
            else 0})
        chain.answer(self.address, "reservationOf", lambda a, b: self._reservation(self.state(b)))
        chain.answer(self.address, "params", lambda a, b: dict(self.params))
        chain.answer(self.address, "pricing", self.pricing)
        chain.answer(self.pricing, "hasBaseFee", lambda a, b: self.base_fee)

        def terms(a, b):
            return {"pricePerCuHourWei": 0, "gflops": 0, "chainFeeWei": 0,
                    "gasPriceCapWei": self.caps.get(int(a[0]), 0), "gasAllocated": 0, "tokenPerPol": 0}
        chain.answer(self.pox, "orderTerms", terms)
        chain.answer(self.pox, "endTerms", {"bondPerOffer": 0, "noticeSeconds": self.notice_seconds,
                                             "judgingSeconds": 0, "unbondSeconds": 0, "graceSeconds": 0})
        contract = chain.contracts[self.address.lower()]
        for name in ("notice", "fail"):
            contract.estimates[name] = lambda args, name=name: self._estimate(name, args)
            contract.answers[name] = lambda args, block, name=name: self._call(name, args, block)

    def _reservation(self, s):
        current = s["current"]
        window = s["windows"].get(current, {}) if current is not None else {}
        values = {name: 0 for name in RESERVATION_FIELDS}
        values.update(holder=ZERO, handoverAcceptedBy=ZERO, broker=self.address, state=ACTIVE,
                      hasOrder=current is not None, currentOrder=current or 0,
                      handoverFromBlock=window.get("fromBlock", 0), handoverToBlock=window.get("toBlock", 0),
                      successorPlaced=s["successor"] is not None, successorOrder=s["successor"] or 0)
        return values

    # ------------------------------------------------------------ the checks

    def refusal(self, name, args, block, sender, price=None):
        """Why the broker refuses `name` (notice, fail) with `args` from
        `sender` in `block` at the gas price `price` (None: an estimate,
        which carries none), in the contract's order; None where it takes
        it."""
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

    def _switch(self, s):
        """The current order's window switched by its fail: the successor
        placed is the current order, none where none is."""
        s["windows"][s["current"]]["switched"] = True
        s["current"], s["successor"] = s["successor"], None

    def _credit(self, constant, block):
        """The keeper's credit of a send mined in `block`: the constant of
        the table times the factor, at most what the source holds, taken
        from it."""
        credit = min(int(getattr(self.table, constant)) * self.factor, self.state(block)["source"])
        self.write(block, lambda s: s.__setitem__("source", s["source"] - credit))
        return credit


def table_of(words):
    """The pox_client.GasTable of version 1 of the three words `words`."""
    return pox_client.gas_table_of(1, words["first"], words["second"], words["third"])
