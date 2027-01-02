"""A PoX 2.0 network on the chain stand-in (chain_stand_in.Chain) for the
node's standing: the PoX, PoxMatching and the token, whose views answer the
state the node's mined transactions (bond, addDPRequestV2, _cancelDPRequest,
setOfferTip, unbond, withdrawBond, withdrawFor, setPayoutAddress, which the
PoX's own rules refuse or take at its estimate and again at the block it is
mined in, the token's approve of the
PoX or of a broker, a broker's requestHandover, which pulls `deposit` of the
node's tokens, its joinFarm, announce, pause, beat) and the test's events (a draw of the bond, a drop,
the validators' cancel, a ban, a new record, an order, a credit or a debit
of a ledger balance, a farm joined or left, a change of the payout by its
wallet) leave at a block, a mined withdrawFor's receipt
holding the PoX's log of what it moved; with the wallet's real
queue of sends (sends.Sends), the release's PoX reads (pox_client.PoxClient),
the node's matching standing (matching_node.MatchingNode on a
ChainAdapter) and a standing.Standing over standing.json and
own_handover.json in a folder, ticked as the idle loop ticks it. `lag` holds the RPC that many blocks behind."""
import json
import logging
from pathlib import Path
from types import SimpleNamespace

from eth_abi import decode
from eth_account import Account
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple
from web3 import Web3

import config
import matching
import matching_node
import node_record
import own_handover
import pox20
import pox_client
import sends
import standing
from chain_stand_in import Chain, Contract, Revert, abi_of
from test_matching_node import params, period_words

CHAIN_ID = 8995
NODE_KEY = keccak(b"the standing's node")
ACCOUNT = Account.from_key(NODE_KEY)
NODE = ACCOUNT.address
POX = "0x" + "b1" * 20
MATCHING = "0x" + "c2" * 20
TOKEN = "0x" + "c6" * 20
ZERO = "0x" + "00" * 20
NAMED = {"matching": MATCHING, "pricing": "0x" + "c4" * 20, "reader": "0x" + "c5" * 20, "broker": ZERO,
         "token": TOKEN, "approvals": "0x" + "a1" * 20}
BOND_PER_OFFER = 20 * 10**18
SLOT = 3600
BLOCK_SECONDS = 5
START = 1_800_000_000
NAMES = ("etny-nodenithy-testnet-pox20",)
# The template bit PoxMatching registers for NAMES[0].
TEMPLATE_BIT = 3
WORD = node_record.word_of({"cpu": 8, "memGB": 32, "storageGB": 37, "bandwidthMbps": 255, "enclaveGiB": 2,
                            "epcUnits": 16, "gflops": 250})
DIGEST = keccak(b"the record's bytes")
LOG = logging.getLogger("test-standing")
NETWORK_PRICE = SimpleNamespace(name="local", eip1559=False, gas_price=1_000_000, gas_price_measure="wei",
                                max_fee_per_gas=0, max_priority_fee_per_gas=0, rpc_delay=0)
NEVER = 2**32 - 1
W3 = Web3(Chain(chain_id=CHAIN_ID))
ABIS = {"pox": abi_of("pox"), "matching": abi_of("matching"), "broker": abi_of("broker"),
        "token": json.loads(Path(config.erc20_abi_filepath).read_text())}
CLIENT = pox_client.PoxClient(W3, POX, NAMED, ABIS)
# A PoX that names a reservation broker, its client and the broker's
# commitment send; the broker's commitMinSeconds of the bloxberg testnet.
BROKER = "0x" + "b7" * 20
CLIENT_BROKER = pox_client.PoxClient(W3, POX, dict(NAMED, broker=BROKER), ABIS)
BROKER_SENDS = W3.eth.contract(address=Web3.to_checksum_address(BROKER),
                               abi=[e for e in ABIS["broker"] if e.get("name") == "commitReserved"])
COMMIT_MIN = 604800
SENT = [e for e in ABIS["pox"] if (e.get("type") == "function"
                                   and e["name"] in ("bond", "addDPRequestV2", "_cancelDPRequest", "setOfferTip",
                                                     "unbond", "withdrawBond", "withdrawFor", "setPayoutAddress"))
        or (e.get("type") == "event" and e["name"] == "Withdrawn")]
POX_SENDS = W3.eth.contract(address=Web3.to_checksum_address(POX), abi=SENT)
TOKEN_SENDS = W3.eth.contract(address=Web3.to_checksum_address(TOKEN), abi=ABIS["token"])
MATCHING_CONTRACT = pox20.bind(W3, MATCHING, ABIS["matching"], decode_tuples=True)


class Clock:
    def __init__(self):
        self.t = 10_000.0

    def __call__(self):
        return self.t


class TimedChain(Chain):
    """The stand-in whose blocks after a jump stand that many seconds
    later."""

    def __init__(self):
        super().__init__(chain_id=CHAIN_ID, head=1000, block_seconds=BLOCK_SECONDS, start_time=START)
        self.jumps = []

    def time_of(self, number):
        return START + number * BLOCK_SECONDS + sum(s for after, s in self.jumps if number > after)


class Net:
    """The network, its node and the node's standing; `events` are the
    test's ({block, kind, ...}), applied in the order of their blocks."""

    def __init__(self, folder, bond=0, ledger=0, tokens=10**21, allowance=0, sets=None, record=True,
                 offers=(), post_bond=True, network=NETWORK_PRICE, unbonding=0, withdrawable_at=0, payout=None,
                 payout_ledger=0, unbond_seconds=0, broker=False, accept_reserved=False, withdraw_above=0,
                 join=None, payout_address=''):
        """`unbonding` and `withdrawable_at` the node's amount being unbonded
        and its time, `payout` the address payoutAddressOf names (None: the
        node) and `payout_ledger` its ledger balance, `unbond_seconds` the
        end terms' unbonding delay; `broker` whether the PoX names the
        reservation broker BROKER, whose commitmentOf answers the node's
        commitment (its until the last commitReserved mined, the test's
        events beside) and whose params() commitMinSeconds is
        `commit_min`, its estimate of commitReserved the reason
        `commit_refusal` refuses it by (None: taken); `accept_reserved` the
        node's <NETWORK>_ACCEPT_RESERVED, `withdraw_above` its
        <NETWORK>_WITHDRAW_ABOVE_WEI; `join` the farm's join stored for the
        node (farmJoinOf), (the payout it stored, the broker that reported
        it), None for none; `payout_address` the node's
        <NETWORK>_PAYOUT_ADDRESS. The estimate of setPayoutAddress is
        refused by the PoX's own rules at the head (_naming_refused), or by
        the reason `naming_refusal`; one mined reverts by the same rules at
        the block before its own (_outcome). `outcomes` holds the status the
        transactions of a name are mined with, which goes before them. The
        idle loop's tick tells the standing whether the wallet holds less
        than MINIMUM_GAS_AT_START by `short`."""
        self.folder = folder
        self.post_bond = post_bond
        self.network = network
        self.unbond_seconds = unbond_seconds
        self.broker = broker
        self.accept_reserved = accept_reserved
        self.withdraw_above = withdraw_above
        self.payout_address = payout_address
        self.naming_refusal = None
        self.short = False
        self.commit_min = COMMIT_MIN
        self.commit_refusal = None
        self.chain = TimedChain()
        W3.provider = self.chain
        self.chain.deploy(POX, "pox")
        self.chain.deploy(MATCHING, "matching")
        if broker:
            self.chain.deploy(BROKER, "broker")
        self.chain.contracts[TOKEN.lower()] = Contract(TOKEN, ABIS["token"])
        # The deposit a mined requestHandover pulls from the node's tokens, and
        # the reward address of the farm a mined joinFarm joins.
        self.deposit = 0
        self.farm_reward = None
        self.start = dict(bond=bond, ledger=ledger, tokens=tokens, allowance=allowance, broker_allowance=0,
                          offers=dict(offers), unbonding=unbonding, withdrawableAt=withdrawable_at,
                          payout=payout or NODE, payout_ledger=payout_ledger, join=join,
                          commitment=dict(until=0, breachedAt=0, recommitAfter=0, lastHandoverAt=0,
                                          handoverAllowedAfter=0, suspendedUntil=0, since=0))
        self.events = []
        self.sets = [params(effectAt=0, claims=False)] if sets is None else sets
        self.record = dict(word=WORD, expiresAt=START + 10**7, version=1, admitted=record, reason=0, digest=DIGEST)
        self.outcomes = {}
        self.chain.outcome = self._outcome
        self.chain.included = self._included
        self._answers()
        self.clock = Clock()
        self.queue = sends.Sends(CHAIN_ID, NODE, LOG, self.clock)
        self.queue.take_up(str(folder / "sends.json"))
        self.queue.attach(W3, ACCOUNT, self.network)
        self.sender = sends.Sender(self.queue, self.network)
        self.record_ticks = 0
        self.renews = []
        self.holding = ()
        # The word the node states, whether a task runs, whether the tests of
        # the node's start are still to run, the settings a record's word is
        # made of.
        self.stated = WORD
        self.busy = False
        self.tests_pending = False
        self.settings = (255, 0, 0)
        # What the offer's tip is computed from (standing.TipFacts).
        self.tip_facts = standing.TipFacts(0, 0, 0, 0)
        self.matching = matching_node.MatchingNode(
            matching_node.ChainAdapter(W3, MATCHING_CONTRACT, POX_SENDS, NODE, self.sender), NODE,
            matching_node.Settings(True, 690000), LOG)
        self.matching.start()
        self.standing = self.new_standing()

    def new_standing(self):
        """The standing over the folder's files, the records of the node's
        own hand-overs (own_handover.json, `handover_file`) among them."""
        self.handover_file = own_handover.HandoverFile(self.folder / "own_handover.json", POX)
        return standing.Standing(NODE, POX_SENDS, TOKEN_SENDS, CLIENT_BROKER if self.broker else CLIENT, self.sender,
                                 self.matching, self.record_tick,
                                 standing.StandingFile(self.folder / "standing.json", POX), lambda: set(NAMES),
                                 lambda: self.tip_facts, LOG, self.clock, post_bond=self.post_bond,
                                 stated=lambda t: self.stated,
                                 busy=lambda: self.busy, tests_pending=lambda: self.tests_pending,
                                 settings=lambda: self.settings,
                                 request_folder=self.folder, broker=BROKER_SENDS if self.broker else None,
                                 accept_reserved=self.accept_reserved, withdraw_above=self.withdraw_above,
                                 handover_file=self.handover_file, payout_address=self.payout_address,
                                 payout_setting="LOCAL_PAYOUT_ADDRESS")

    def restart(self):
        """The process ended and started again: a new queue taking up its
        file, a new matching standing and a new standing over the same
        files."""
        self.queue._keep_file()
        self.clock.t += 30
        self.queue = sends.Sends(CHAIN_ID, NODE, LOG, self.clock)
        self.queue.take_up(str(self.folder / "sends.json"))
        self.queue.attach(W3, ACCOUNT, self.network)
        self.sender = sends.Sender(self.queue, self.network)
        self.matching = matching_node.MatchingNode(
            matching_node.ChainAdapter(W3, MATCHING_CONTRACT, POX_SENDS, NODE, self.sender), NODE,
            matching_node.Settings(True, 690000), LOG)
        self.matching.start()
        self.standing = self.new_standing()

    def record_tick(self, renew=False):
        self.record_ticks += 1
        self.renews.append(renew)

    # ------------------------------------------------------------- passes

    def tick(self):
        """One pass of the idle loop and of the queue, then a block."""
        self.matching.read_sets()
        self.standing.tick(self.holding, idle=True, wallet_short=self.short)
        self.matching.heartbeat_tick(self.standing.announcing, bool(self.holding))
        self.queue.step()
        self.chain.mine()
        self.clock.t += sends.PASS_SECONDS + 1

    def run(self, passes):
        for _ in range(passes):
            self.tick()

    def jump(self, seconds):
        """The blocks after the head stand `seconds` later; the look's time
        passes too."""
        self.chain.jumps.append((self.chain.head, seconds))
        self.clock.t += seconds

    def at(self, kind, **values):
        """A test's event in the next block."""
        self.events.append(dict(values, block=self.chain.head + 1, kind=kind))

    # ----------------------------------------------------------- the state

    def sent(self, name=None):
        """The names of the transactions mined, in order, but the beats (of
        `name` alone where given): the heartbeat waits for no step of the
        standing, so a beat may stand between them."""
        return [t["name"] for t in self.chain.mined if t["status"] == 1
                and (t["name"] == name if name is not None else t["name"] != "beat")]

    def beat_slots(self):
        """The slots of the beats mined, in order."""
        return [self.slot_of(t["block"]) for t in self.chain.mined if t["status"] == 1 and t["name"] == "beat"]

    def handed(self, name):
        """The distinct transactions of `name` handed to the RPC."""
        return {t["hash"] for t in self.chain.handed if t["name"] == name}

    def slot_of(self, block):
        return self.chain.time_of(block) // SLOT

    def state(self, block):
        """The state at `block`: the node's bond, amount being unbonded and
        its time, ledger balance, tokens, allowance, offers, period, last
        heartbeat's slot, ban's end, record and live orders; the payout
        address's ledger balance and what withdrawFor paid each address."""
        s = dict(self.start, offers={i: dict(o) for i, o in self.start["offers"].items()}, period=None, beat=None,
                 banned=0, record=dict(self.record), live=0, next=100, orders=[], paid={},
                 commitment=dict(self.start["commitment"]))
        # A transfer of the wallet to itself, which takes a send off its nonce,
        # changes nothing of it.
        happenings = [(t["block"], 0, t) for t in self.chain.mined
                      if t["status"] == 1 and str(t["to"]).lower() in self.chain.contracts]
        happenings += [(e["block"], 1, e) for e in self.events]
        for at, _, h in sorted(happenings, key=lambda x: (x[0], x[1])):
            if at > block:
                break
            if "kind" in h:
                self._event(s, h, at)
            else:
                self._mined(s, h, at)
        return s

    def _mined(self, s, t, at):
        contract = self.chain.contracts[t["to"].lower()]
        data = bytes.fromhex(t["data"][2:])
        entry = contract.functions[data[:4]]
        args = decode([collapse_if_tuple(i) for i in entry["inputs"]], data[4:])
        name, when = t["name"], self.chain.time_of(at)
        if name == "approve":
            # The PoX's allowance, or another spender's (a broker's).
            s["allowance" if str(args[0]).lower() == POX.lower() else "broker_allowance"] = args[1]
        elif name == "requestHandover":
            # The broker pulls the hand-over's deposit from the node's tokens.
            s["tokens"] -= self.deposit
            s["broker_allowance"] -= self.deposit
        elif name == "bond":
            from_ledger = min(s["ledger"], args[0])
            s["ledger"] -= from_ledger
            s["tokens"] -= args[0] - from_ledger
            s["allowance"] -= args[0] - from_ledger
            s["bond"] += args[0]
        elif name == "addDPRequestV2":
            resources, tip, templates, reserved = args
            fields = dict(zip(standing.RESOURCE_FIELDS, resources))
            s["offers"][s["next"]] = dict(status=standing.AVAILABLE, resources=node_record.word_of(fields), tip=tip,
                                          templates=templates, reserved=reserved)
            s["next"] += 1
        elif name == "commitReserved":
            s["commitment"]["until"] = args[0]
        elif name == "_cancelDPRequest":
            self._cancel(s, args[0], at)
        elif name == "setOfferTip":
            # The tip set; the listing open on the offer ends REMOVED
            # (onOfferTipSet).
            s["offers"][args[0]]["tip"] = args[1]
            p = s["period"]
            if p is not None and p["to"] == 0 and p["offer"] == args[0]:
                p.update(to=when, reason=matching.END_REMOVED)
        elif name == "unbond":
            # The time of the whole amount being unbonded is the block's time
            # and the unbonding delay (Ethernity20Extension2.sol unbond).
            s["bond"] -= args[0]
            s["unbonding"] += args[0]
            s["withdrawableAt"] = when + self.unbond_seconds
        elif name == "withdrawBond":
            s["ledger"] += s["unbonding"]
            s["unbonding"] = s["withdrawableAt"] = 0
        elif name == "withdrawFor":
            payee = args[0].lower()
            key = "ledger" if payee == NODE.lower() else "payout_ledger"
            s["paid"][payee] = s["paid"].get(payee, 0) + s[key]
            if payee == NODE.lower():
                s["tokens"] += s[key]
            s[key] = 0
        elif name == "setPayoutAddress":
            self._name_payout(s, args[0])
        elif name == "joinFarm":
            # The PoX's broker reports the join (onFarmJoin).
            s["join"], s["payout"] = (s["payout"], BROKER), self.farm_reward
        elif name == "announce":
            s["period"] = dict(offer=args[0], start=when, to=0, reason=0, mask=args[1],
                               ordinal=(s["period"]["ordinal"] + 1) if s["period"] else 0)
            s["beat"] = when // SLOT
        elif name == "pause":
            s["period"].update(to=when, reason=matching.END_PAUSED)
        elif name == "beat":
            s["beat"] = when // SLOT

    def _name_payout(self, s, payout):
        """The PoX pays what the node earns to `payout` (_setPayout): a join
        left behind is undone, and the ledger balance of a payout address
        named before, another than the node, stays that address's."""
        if s["join"] is not None and s["join"][1].lower() != self._broker_named().lower():
            s["join"] = None
        if payout.lower() != s["payout"].lower():
            s["payout_ledger"] = 0
        s["payout"] = Web3.to_checksum_address(payout)

    def _broker_named(self):
        """reservationBrokerAddress of the PoX, the zero address for none."""
        return BROKER if self.broker else ZERO

    def _outcome(self, transaction):
        """The status a transaction is mined with in the block at the head:
        what `outcomes` holds of its name; else 0 for a setPayoutAddress the
        PoX's rules refuse at the block before, 1 for any other."""
        name = transaction["name"]
        if name in self.outcomes:
            return self.outcomes[name]
        if name != "setPayoutAddress":
            return 1
        (payout,) = decode(["address"], bytes.fromhex(transaction["data"][2:])[4:])
        return 1 if self._naming_refused(payout, self.state(self.chain.head - 1)) is None else 0

    def _naming_refused(self, payout, s):
        """The reason setPayoutAddress(`payout`) of the node is refused by in
        the state `s`, None where it is taken (Ethernity20Extension2.sol
        setPayoutAddress, _leftBehind, _setPayout)."""
        own = (ZERO.lower(), NODE.lower())
        behind = s["join"] is not None and s["join"][1].lower() != self._broker_named().lower()
        if not (behind and s["join"][0].lower() in own) and s["payout"].lower() not in own:
            return "rewards wallet named"
        return "payout invalid" if payout.lower() in (ZERO.lower(), POX.lower()) else None

    def _naming_estimate(self, args):
        reason = self.naming_refusal or self._naming_refused(args[0], self.state(self.chain.head))
        return 50_000 if reason is None else Revert(reason)

    def _cancel(self, s, offer_id, at):
        """An offer cancelled: the period open on it ends REMOVED."""
        s["offers"][offer_id]["status"] = standing.CANCELED
        p = s["period"]
        if p is not None and p["to"] == 0 and p["offer"] == offer_id:
            p.update(to=self.chain.time_of(at), reason=matching.END_REMOVED)

    def _event(self, s, e, at):
        kind = e["kind"]
        if kind == "draw":
            s["bond"] -= e["amount"]
        elif kind == "draw unbonding":
            # A fault's draw on the amount being unbonded.
            s["unbonding"] -= e["amount"]
        elif kind == "drop":
            for offer_id, o in list(s["offers"].items()):
                if o["status"] == standing.AVAILABLE:
                    self._cancel(s, offer_id, at)
            s["bond"] -= e.get("amount", 0)
        elif kind == "cancel":
            self._cancel(s, e["offer"], at)
        elif kind == "pause":
            # A pause of the node's open period this process did not ask.
            s["period"].update(to=self.chain.time_of(at), reason=matching.END_PAUSED)
        elif kind == "ban":
            s["banned"] = e["until"]
        elif kind == "record":
            s["record"].update({k: v for k, v in e.items() if k not in ("kind", "block")})
        elif kind == "book":
            s["offers"][e["offer"]]["status"] = standing.BOOKED
            s["live"] = 1
        elif kind == "free":
            s["offers"][e["offer"]]["status"] = standing.AVAILABLE
            s["live"] = 0
        elif kind == "tokens":
            s["tokens"] = e["amount"]
        elif kind == "credit":
            # A verdict's credit of `amount` to the ledger balance of the node
            # (`to` "node") or of its payout address ("payout").
            key = "ledger" if e["to"] == "node" else "payout_ledger"
            s[key] += e["amount"]
        elif kind == "debit":
            # The ledger balance of the node or of its payout address taken
            # whole by a send of another wallet.
            s["ledger" if e["to"] == "node" else "payout_ledger"] = 0
        elif kind == "payout":
            # The named wallet's changePayoutAddress of the node to `payout`.
            self._name_payout(s, e["payout"])
        elif kind == "join":
            # The PoX's broker reports the node's join of a farm whose reward
            # address is `reward` (onFarmJoin).
            s["join"], s["payout"] = (s["payout"], BROKER), e["reward"]
        elif kind == "left":
            # The PoX's broker reports that the node left it (onFarmLeave).
            s["payout"], s["join"] = s["join"][0] if s["join"][0] != ZERO else NODE, None
        elif kind == "commitment":
            s["commitment"].update({k: v for k, v in e.items() if k not in ("kind", "block")})
        elif kind == "order":
            # An order of the node placed at the event's block, ended with
            # settlementOutcome `outcome`.
            s["orders"].append(dict(id=e["id"], placedAt=self.chain.time_of(at), outcome=e["outcome"]))

    def _included(self, transaction):
        """A money send mined with status 1: the PoX's log of what it moved in
        its receipt (Ethernity20Extension2.sol): BondUnbonding of an unbond,
        BondWithdrawn of a withdrawBond, and Withdrawn of a withdrawFor's
        payee and the balance it moved, none for a balance of 0."""
        name, at = transaction["name"], transaction["block"]
        if transaction["status"] != 1 or name not in ("unbond", "withdrawBond", "withdrawFor"):
            return
        data = bytes.fromhex(transaction["data"][2:])
        before = self.state(at - 1)
        if name == "unbond":
            (amount,) = decode(["uint256"], data[4:])
            log = self.chain.emit(POX, "BondUnbonding", at, node=NODE, amount=amount,
                                  unbonding=before["unbonding"] + amount,
                                  withdrawableAt=self.chain.time_of(at) + self.unbond_seconds)
        elif name == "withdrawBond":
            log = self.chain.emit(POX, "BondWithdrawn", at, node=NODE, amount=before["unbonding"])
        else:
            (payee,) = decode(["address"], data[4:])
            amount = (before["ledger"] if payee.lower() == NODE.lower()
                      else before["payout_ledger"] if payee.lower() == before["payout"].lower() else 0)
            if not amount:
                return
            log = self.chain.emit(POX, "Withdrawn", at, account=payee, amount=amount)
        self.chain.receipt_logs[transaction["hash"]] = [log]

    def _answers(self):
        chain = self.chain

        def at(fn):
            return lambda args, block: fn(self.state(block), args, block)

        def standing_offers(s):
            return [i for i, o in sorted(s["offers"].items()) if o["status"] != standing.CANCELED]

        chain.answer(POX, "recordOf", at(lambda s, a, b: dict(s["record"], eventBlock=0, offerIds=standing_offers(s))))
        chain.answer(POX, "offerOf", at(lambda s, a, b: {
            "node": NODE, "resources": s["offers"][a[0]]["resources"], "tipPerCuHourWei": s["offers"][a[0]]["tip"],
            "acceptsReservedOrders": s["offers"][a[0]].get("reserved", False), "status": s["offers"][a[0]]["status"],
            "templates": s["offers"][a[0]]["templates"]}))
        chain.answer(POX, "bondOf", at(lambda s, a, b: {"amount": s["bond"], "unbonding": s["unbonding"],
                                                        "withdrawableAt": s["withdrawableAt"]}))
        chain.answer(POX, "endTerms", {"bondPerOffer": BOND_PER_OFFER, "noticeSeconds": 0, "judgingSeconds": 0,
                                       "unbondSeconds": self.unbond_seconds, "graceSeconds": 0})
        chain.answer(POX, "balanceOfLedger", at(lambda s, a, b: s["ledger"] if a[0].lower() == NODE.lower()
                                                else s["payout_ledger"] if a[0].lower() == s["payout"].lower() else 0))
        # The node's record, bond, live orders and pause; of its past orders
        # none is stated.
        chain.answer(POX, "nodeTermsOf", at(lambda s, a, b: {
            "recordInForce": s["record"]["admitted"] and s["record"]["expiresAt"] > self.chain.time_of(b),
            "bonded_": s["bond"] >= BOND_PER_OFFER, "since": 0, "live": s["live"], "found": False, "lastOrderId": 0,
            "freedAt": 0, "paused": s["period"] is not None and s["period"]["reason"] == matching.END_PAUSED}))
        chain.answer(POX, "payoutAddressOf", at(lambda s, a, b: s["payout"]))
        chain.answer(POX, "farmJoinOf", at(lambda s, a, b: dict(zip(("payout", "broker"), s["join"] or (ZERO, ZERO)),
                                                                joined=s["join"] is not None)))
        chain.contracts[POX.lower()].estimates["setPayoutAddress"] = self._naming_estimate
        chain.answer(POX, "ordersOfNode", at(lambda s, a, b: {
            "liveOrders": s["live"], "found": bool(s["orders"]),
            "lastOrderId": s["orders"][-1]["id"] if s["orders"] else 0}))

        def link(s, a, b):
            ids = [o["id"] for o in s["orders"]]
            place = ids.index(a[0])
            return {"node": NODE, "dpRequestId": 100, "placedAt": s["orders"][place]["placedAt"], "placedBlock": 0,
                    "hasPrevious": place > 0, "previousOrderId": ids[place - 1] if place > 0 else 0, "freedAt": 0}
        chain.answer(POX, "orderLinkOf", at(link))
        chain.answer(POX, "settlementOutcome", at(lambda s, a, b: next(o["outcome"] for o in s["orders"]
                                                                       if o["id"] == a[0])))
        chain.answer(TOKEN, "allowance", at(lambda s, a, b: s["allowance"] if str(a[1]).lower() == POX.lower()
                                            else s["broker_allowance"]))
        chain.answer(TOKEN, "balanceOf", at(lambda s, a, b: s["tokens"]))
        chain.answer(MATCHING, "slotSeconds", SLOT)
        chain.answer(MATCHING, "parameterSetCount", lambda a, b: len(self.sets))
        chain.answer(MATCHING, "parameterSet", lambda a, b: self.sets[a[0]]._asdict())
        # The template bit PoxMatching registers for each name (a test may
        # register another).
        self.template_bits = {name: TEMPLATE_BIT for name in NAMES}

        def template(a, b):
            bits = {keccak(text=n): bit for n, bit in self.template_bits.items()}
            return {"word": (bits[a[0]] | (1 << 8) | (1 << 48)) if a[0] in bits else 0, "provider": ""}
        chain.answer(MATCHING, "templateOf", template)

        def period(s, a, b):
            p = s["period"]
            if p is None:
                return [0, 0]
            offer = s["offers"].get(p["offer"], {})
            fields = node_record.fields_of(offer.get("resources", 0))
            words = period_words(matching.Period(p["ordinal"], p["start"], p["to"], 0, p["reason"], p["offer"],
                                                 fields["cpu"], fields["memGB"], fields["storageGB"],
                                                 fields["bandwidthMbps"], fields["gflops"], 2, p["mask"], 0, 0, 0))
            return list(words)
        chain.answer(MATCHING, "periodsOf", at(period))

        def node_standing(s, a, b):
            slot = self.chain.time_of(b) // SLOT
            return {"score": 5000, "beatAgeSlots": NEVER if s["beat"] is None else slot - s["beat"],
                    "bannedUntil": s["banned"]}
        chain.answer(MATCHING, "nodeStanding", at(node_standing))
        chain.answer(MATCHING, "beatCounts", at(lambda s, a, b: bool(standing_offers(s))
                                                 and self.chain.time_of(b) >= s["banned"]))
        chain.answer(MATCHING, "recordOf", {"beats": 0, "claims": 0, "lates": 0, "misses": 0, "failures": 0,
                                            "pending": 0, "lastFailureSlot": 0})
        chain.answer(MATCHING, "minimumOn", False)
        if self.broker:
            chain.answer(BROKER, "commitmentOf", at(lambda s, a, b: dict(s["commitment"])))
            fields = next(e for e in ABIS["broker"] if e.get("name") == "params")["outputs"][0]["components"]
            chain.answer(BROKER, "params", lambda a, b: dict({f["name"]: 0 for f in fields},
                                                             commitMinSeconds=self.commit_min))
            chain.contracts[BROKER.lower()].estimates["commitReserved"] = (
                lambda args: 50_000 if self.commit_refusal is None else Revert(self.commit_refusal))
