"""A PoX 2.0 network on the chain stand-in (chain_stand_in.Chain) for the
node's placement: the PoX, whose views answer the state its DO requests,
the node's offer and the orders stand in at a block, and whose placement by
eth_call answers as _checkPlacement and _matchPrice decide, in their order;
the test's events (a request added, cancelled or its bid raised, another
node's placement, the data owner's approval and reject, an order's close)
and the node's own transactions mined (_placeOrder, rejectOrder, each
taken or reverted as the PoX would, with its _orderPlacedEV in its receipt
and its OrderRejected log) make that state, each in its block. The reads
are the release's (pox_client.PoxClient) and the node's sends go through a
real queue (sends.Sends)."""
import copy
import json
import logging
from pathlib import Path
from types import SimpleNamespace

from eth_abi import decode
from eth_account import Account
from eth_utils import keccak
from web3 import Web3

import config
import matching_node
import node_record
import placement
import pox_client
import sends
import utils
from chain_stand_in import Chain, CustomError, Revert, abi_of

CHAIN_ID = 8995
NODE_KEY = keccak(b"the placement's node")
ACCOUNT = Account.from_key(NODE_KEY)
NODE = ACCOUNT.address
OTHER = "0x" + "0e" * 20
OWNER = "0x" + "d0" * 20
POX = "0x" + "b1" * 20
REGISTRY = "0x" + "e1" * 20
ZERO = "0x" + "00" * 20
NAMED = {"matching": "0x" + "c2" * 20, "pricing": "0x" + "c4" * 20, "reader": "0x" + "c5" * 20, "broker": ZERO,
         "token": "0x" + "c6" * 20, "approvals": "0x" + "a1" * 20}
OFFER = 100
OTHER_OFFER = 200
# settlementOutcome of an order expired and of one rejected (EthernityState20.sol).
EXPIRED = 3
REJECTED = 4
BLOCK_SECONDS = 5
START = 1_800_000_000
DAY = 86400
WORD = node_record.word_of({"cpu": 8, "memGB": 32, "storageGB": 37, "bandwidthMbps": 255, "enclaveGiB": 16,
                            "epcUnits": 16, "gflops": 250})
TRUSTEDZONE = "etny-nodenithy-testnet-pox20"
TREE = utils.unixfs_cid(b"the image tree")
COMPOSE = utils.unixfs_cid(b"the compose")
CHALLENGE = utils.unixfs_cid(b"the challenge")
CODE = utils.unixfs_cid(b"the code")
INPUT = utils.unixfs_cid(b"the input")
STRINGS = (f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:certificate", f"v3:{CODE}", f"v4:{INPUT}", "")
LOG = logging.getLogger("test-placement")
NETWORK_PRICE = SimpleNamespace(name="local", eip1559=False, gas_price=1_000_000, gas_price_measure="wei",
                                max_fee_per_gas=0, max_priority_fee_per_gas=0, rpc_delay=0)
W3 = Web3(Chain(chain_id=CHAIN_ID))
ABIS = {"pox": abi_of("pox"), "matching": abi_of("matching"), "broker": abi_of("broker"),
        "token": json.loads(Path(config.erc20_abi_filepath).read_text())}
# The release's reads, one client for every net: a net empties the strings
# it keeps, as a process that starts holds none.
CLIENT = pox_client.PoxClient(W3, POX, NAMED, ABIS)
REGISTRY_CONTRACT = W3.eth.contract(address=Web3.to_checksum_address(REGISTRY), abi=abi_of("registry"))
POX_CONTRACT = W3.eth.contract(address=Web3.to_checksum_address(POX), abi=ABIS["pox"])
# The texts of _checkPlacement's and _matchPrice's refusals, in their order.
RESOURCES = ("cpu core number exceeded", "memory size exceeded", "storage size exceeded", "bandwidth size exceeded")


class Clock:
    def __init__(self):
        self.t = 10_000.0

    def __call__(self):
        return self.t


class TimedChain(Chain):
    """The stand-in whose blocks after a jump stand that many seconds later."""

    def __init__(self):
        super().__init__(chain_id=CHAIN_ID, head=1000, block_seconds=BLOCK_SECONDS, start_time=START)
        self.jumps = []

    def time_of(self, number):
        return START + number * BLOCK_SECONDS + sum(s for after, s in self.jumps if number > after)


class Held:
    """Images that are all held, their compose's values None, docker holding
    an image of each reference; the trees each pass named in `named`, why
    the free disk takes no further image in `short`, None where it does."""

    named = None
    short = None

    def disk_short(self):
        return self.short

    def state(self, tree, compose, trustedzone):
        return placement.HELD, None

    def pull(self, tree, compose, trustedzone):
        return placement.HELD, False

    def kept_off(self, tree, trustedzone):
        return None

    def judging(self, block):
        pass

    def passed(self, named):
        self.named = set(named)


class HeldChallenges:
    """Challenges that are all held; those asked for in `asked`."""

    def __init__(self):
        self.asked = []

    def state(self, cid):
        self.asked.append(cid)
        return placement.HELD, None


class Slot:
    """The task slot of the process: its holder, None while it is free."""

    def __init__(self):
        self.holder = None

    def of(self, name):
        def take():
            if self.holder is not None and self.holder != name:
                return False
            self.holder = name
            return True

        def free():
            if self.holder == name:
                self.holder = None
        return SimpleNamespace(take=take, free=free)


def request(**values):
    """A DO request's fields: its resources, hours, GFLOPS (maxGflops'
    word), rows bought, EPC units, the node it is pinned to, its strings,
    whether it is reserved or a session, its bid and whether its escrow
    covers an order."""
    base = dict(cpu=1, mem=1, storage=1, bandwidth=1, hours=1, max_gflops=0, relays=0, epc=0, pinned=ZERO,
                strings=STRINGS, reserved=False, session=False, bid=10**12, covered=True, owner=OWNER)
    base.update(values)
    return base


class Net:
    """The network and the node's placement over placement.json in
    `folder`; `events` are the test's ({block, kind, before, ...}), applied
    in the order of their blocks, an event `before` ahead of the node's
    transactions of its block, any other after them."""

    def __init__(self, folder, params=None, offer_status=placement.AVAILABLE, record=True):
        self.folder = Path(folder)
        self.chain = TimedChain()
        W3.provider = self.chain
        # The PoX's eth_call carries PoxMatching's custom errors of its hook.
        self.chain.deploy(POX, "pox").errors.update(
            {e["name"]: e for e in ABIS["matching"] if e.get("type") == "error"})
        self.chain.deploy(REGISTRY, "registry")
        self.client = CLIENT
        CLIENT.strings.clear()
        self.events = []
        self.start = dict(offer_status=offer_status, record=record)
        self.base_price = 10**11
        self.tip = 0
        self.params = params
        self.forced = None
        # The image registry's records by tree ({tree: {certPublicKey,
        # dockerComposeHash}}) and what the node answers of a request's
        # trustedzone (None: it runs it).
        self.images = {TREE: dict(certPublicKey="certificate", dockerComposeHash=COMPOSE)}
        self.trustedzone = lambda metadata1: None
        # The node's images and the requests' challenges: each held unless a
        # test gives its own.
        self.held = Held()
        self.challenges = HeldChallenges()
        # The task slot, the runs of the orders approved ((order, strings)),
        # whether a receipt carries its _orderPlacedEV.
        self.slot = Slot()
        self.runs = []
        self.receipt_events = True
        # Whether others place orders on the node's offer (a reservation
        # broker's placements among them), and what holds back an order of a
        # request's seconds placed at a time (None: nothing).
        self.others = False
        self.held_back = lambda seconds, now: None
        self.chain.outcome = self._outcome
        self.chain.included = self._included
        self._answers()
        self.clock = Clock()
        self.queue = sends.Sends(CHAIN_ID, NODE, LOG, self.clock)
        self.queue.take_up(str(self.folder / "sends.json"))
        self.queue.attach(W3, ACCOUNT, NETWORK_PRICE)
        self.sender = sends.Sender(self.queue, NETWORK_PRICE)
        self.offer = matching_node.Offer(OFFER, True, 0)
        self.placement = self.new_placement()

    def new_placement(self):
        return placement.Placement(NODE, self.client, self.sender, POX_CONTRACT,
                                   placement.PlacementFile(self.folder / "placement.json", POX), LOG, DAY, 9000,
                                   lambda: self.offer, lambda t: self.params,
                                   lambda metadata1: self.trustedzone(metadata1), REGISTRY_CONTRACT, self.held,
                                   self.challenges, self.slot.of("this network"), self.run, others=lambda: self.others,
                                   held_back=lambda seconds, now: self.held_back(seconds, now))

    def run(self, order_id, strings):
        """The run of an approved order: recorded, and the order CLOSED in
        the next block."""
        self.runs.append((order_id, strings))
        self.at("close", order=order_id)

    def restart(self):
        """The process ended and started again: a new queue taking up its
        file, the client's strings emptied and a new placement over the same
        files."""
        self.queue._keep_file()
        CLIENT.strings.clear()
        self.slot = Slot()
        self.queue = sends.Sends(CHAIN_ID, NODE, LOG, self.clock)
        self.queue.take_up(str(self.folder / "sends.json"))
        self.queue.attach(W3, ACCOUNT, NETWORK_PRICE)
        self.sender = sends.Sender(self.queue, NETWORK_PRICE)
        self.placement = self.new_placement()

    # ------------------------------------------------------------- passes

    def tick(self, holding=()):
        """One pass of the placement and of the queue, then a block."""
        found = self.placement.tick(holding)
        self.queue.step()
        self.chain.mine()
        self.clock.t += sends.PASS_SECONDS + 1
        return found

    def ticks(self, count, holding=()):
        return [self.tick(holding) for _ in range(count)]

    def passes(self, count, holding=()):
        """`count` passes alone (Placement.pass_, which places nothing), each
        followed by the queue's step and a block."""
        found = []
        for _ in range(count):
            found.append(self.placement.pass_(placing=not holding))
            self.queue.step()
            self.chain.mine()
            self.clock.t += sends.PASS_SECONDS + 1
        return found

    def jump(self, seconds):
        self.chain.jumps.append((self.chain.head, seconds))
        self.clock.t += seconds

    def at(self, kind, before=False, block=None, **values):
        """A test's event in `block` (the next block where None); a request
        added emits its DORequestData there. Returns the id a request or a
        placement takes."""
        block = self.chain.head + 1 if block is None else block
        event = dict(values, block=block, kind=kind, before=before)
        if kind == "request":
            event["id"] = sum(1 for e in self.events if e["kind"] == "request")
            fields = event["fields"]
            self.chain.emit(POX, "DORequestData", block, doRequestId=event["id"], metadata1=fields["strings"][0],
                            metadata2=fields["strings"][1], metadata3=fields["strings"][2],
                            metadata4=fields["strings"][3])
        if kind in ("place", "broker"):
            event["order"] = len(self.state(block)["orders"])
        if kind == "reject":
            request_id = self.state(self.chain.head)["orders"][values["order"]]["request"]
            self.chain.emit(POX, "OrderRejected", block, orderId=values["order"], doRequestId=request_id)
        self.events.append(event)
        return event.get("id", event.get("order"))

    def add(self, block=None, **values):
        """A DO request added in `block` (the next where None); its id."""
        return self.at("request", block=block, fields=request(**values))

    # ----------------------------------------------------------- the state

    def state(self, block, ranks=3):
        """The state at `block`: the requests, the node's offer (status and
        live orders), the orders and the node's record. In a block the
        events `before` come first (0), then the node's transactions mined
        (1), then the other events (2); `ranks` leaves out those of `block`
        from that rank on."""
        s = dict(requests={}, orders={}, offer=dict(status=self.start["offer_status"], live=0),
                 record=self.start["record"])
        happenings = [(e["block"], 0 if e["before"] else 2, i, e) for i, e in enumerate(self.events)]
        happenings += [(t["block"], 1, i, t) for i, t in enumerate(self.chain.mined)
                       if t["status"] == 1 and str(t["to"]).lower() == POX.lower()]
        for at, rank, _, h in sorted(happenings, key=lambda x: x[:3]):
            if at > block or (at == block and rank >= ranks):
                break
            if "kind" in h:
                self._event(s, h, at)
            else:
                self._mined(s, h, at)
        return s

    def _mined(self, s, t, at):
        name, args = self._call_of(t)
        if name == "_placeOrder":
            self._placed(s, len(s["orders"]), args[0], NODE, args[1], self.chain.time_of(at))
        elif name == "rejectOrder":
            self._reject(s, args[0])

    @staticmethod
    def _call_of(t):
        data = bytes.fromhex(t["data"][2:])
        fn = POX_CONTRACT.get_function_by_selector(data[:4])
        return fn.fn_name, decode([i["type"] for i in fn.abi["inputs"]], data[4:])

    def _outcome(self, t):
        """The status of the node's transaction `t` mined in the head block,
        on the state before it."""
        if str(t["to"]).lower() != POX.lower():
            return 1
        refused = self._refused(t["name"], self._call_of(t)[1], self.state(self.chain.head, ranks=2),
                                self.chain.time_of(self.chain.head))
        return 0 if refused is not None else 1

    def _refused(self, name, args, s, when):
        """The refusal of the node's send `name` with `args` on the state `s`
        at time `when`; None where the PoX takes it."""
        if name == "_placeOrder":
            return self.refusal(s, args[0], NODE, when)
        if name == "rejectOrder":
            o = s["orders"].get(args[0])
            if o is None:
                return Revert(None)
            if when < o["placed"] + o["timeout"]:
                return Revert("order not yet rejectable")
            if o["status"] != placement.ORDER_OPEN:
                return Revert("order must be open")
        return None

    def _included(self, t):
        """The logs of the node's transaction `t` included: its
        _orderPlacedEV in its receipt, its OrderRejected."""
        if t["status"] != 1 or str(t["to"]).lower() != POX.lower():
            return
        name, args = self._call_of(t)
        if name == "_placeOrder" and self.receipt_events:
            order_id = len(self.state(t["block"])["orders"]) - 1
            log = self.chain.emit(POX, "_orderPlacedEV", t["block"], _orderNumber=order_id, _doRequestId=args[0],
                                  _dpRequestId=args[1])
            self.chain.receipt_logs[t["hash"]] = [log]
        if name == "rejectOrder":
            request_id = self.state(t["block"])["orders"][args[0]]["request"]
            self.chain.emit(POX, "OrderRejected", t["block"], orderId=args[0], doRequestId=request_id)

    def _event(self, s, e, at):
        kind, when = e["kind"], self.chain.time_of(at)
        if kind == "request":
            s["requests"][e["id"]] = dict(copy.deepcopy(e["fields"]), status=placement.AVAILABLE, created=when,
                                          created_block=at, escrow=True)
        elif kind == "cancel":
            s["requests"][e["request"]].update(status=placement.CANCELED, escrow=False)
        elif kind == "bid":
            s["requests"][e["request"]]["bid"] = e["bid"]
        elif kind == "place":
            self._placed(s, e["order"], e["request"], e.get("node", OTHER), e.get("offer", OTHER_OFFER), when)
        elif kind == "broker":
            # The reservation broker's placement on the node's offer (or the
            # node `node`'s): approved at its placement.
            self._placed(s, e["order"], e["request"], e.get("node", NODE), e.get("offer", OFFER), when)
            s["orders"][e["order"]].update(status=placement.ORDER_PROCESSING, approved=when)
        elif kind == "approve":
            o = s["orders"][e["order"]]
            r = s["requests"][o["request"]]
            if o["status"] == placement.ORDER_OPEN and when < o["placed"] + r["hours"] * 3600:
                o.update(status=placement.ORDER_PROCESSING, approved=when)
        elif kind == "reject":
            self._reject(s, e["order"])
        elif kind == "expire":
            # An approved order of the node past its due time
            # (Ethernity20Extension.sol expire): its request stays BOOKED.
            o = s["orders"][e["order"]]
            o.update(status=placement.ORDER_CANCELED, outcome=EXPIRED)
            s["offer"].update(status=placement.AVAILABLE, live=0)
        elif kind == "close":
            o = s["orders"][e["order"]]
            o["status"] = placement.ORDER_CLOSED
            if o["node"].lower() == NODE.lower():
                s["offer"].update(status=placement.AVAILABLE, live=0)

    def _placed(self, s, order_id, request_id, node, offer, when):
        r = s["requests"][request_id]
        pinned = r["pinned"].lower() == node.lower()
        s["orders"][order_id] = dict(request=request_id, node=node, offer=offer, placed=when, approved=0,
                                     status=placement.ORDER_PROCESSING if pinned else placement.ORDER_OPEN,
                                     timeout=self.timeout())
        r["status"] = placement.BOOKED
        if node.lower() == NODE.lower():
            s["offer"].update(status=placement.BOOKED, live=1)

    def _reject(self, s, order_id):
        o = s["orders"][order_id]
        if o["status"] != placement.ORDER_OPEN:
            return False
        o.update(status=placement.ORDER_CANCELED, outcome=REJECTED)
        s["requests"][o["request"]]["status"] = placement.AVAILABLE
        if o["node"].lower() == NODE.lower():
            s["offer"].update(status=placement.AVAILABLE, live=0)
        return True

    def timeout(self):
        return 900 if self.params is None else int(self.params.startTimeoutSeconds)

    def refusal(self, s, request_id, sender, when):
        """The refusal of a placement of `request_id` on the node's offer by
        `sender` on the state `s` at time `when`, in _checkPlacement's and
        _matchPrice's order; None where the PoX takes it."""
        if self.forced is not None:
            return self.forced
        r = s["requests"].get(request_id)
        if r is None:
            return Revert(None)
        if not r["escrow"]:
            return Revert("request escrowed by another implementation")
        if r["status"] != placement.AVAILABLE or s["offer"]["status"] != placement.AVAILABLE:
            return Revert("status must be available")
        if not s["record"]:
            return Revert("record not admitted")
        pinned = r["pinned"].lower() != ZERO
        if pinned and r["pinned"].lower() != sender.lower():
            return Revert("node address invalid")
        if not r["reserved"] and s["offer"]["live"]:
            return Revert("node has a live order")
        by_owner = r["reserved"] or (not pinned and sender.lower() == r["owner"].lower())
        if sender.lower() != (r["owner"] if by_owner else NODE).lower():
            return Revert("invalid downer or dproc")
        fields = node_record.fields_of(WORD)
        for text, name, have in zip(RESOURCES, ("cpu", "mem", "storage", "bandwidth"),
                                    ("cpu", "memGB", "storageGB", "bandwidthMbps")):
            if r[name] > fields[have]:
                return Revert(text)
        if r["reserved"]:
            return Revert("offer does not accept reserved orders")
        ceiling = r["max_gflops"] & 0xFFFF
        if ceiling and fields["gflops"] > ceiling:
            return Revert("node above maxGflops")
        if self.params is not None and self.params.claims:
            return CustomError("PlacementRefused", self.orders_count(s), 2)
        if self.base_price + self.tip > r["bid"]:
            return Revert("bid price too low")
        if not r["covered"]:
            return Revert("escrow does not cover the order")
        return None

    def orders_count(self, s):
        return len(s["orders"])

    def _answers(self):
        chain = self.chain

        def at(fn):
            return lambda args, block: fn(self.state(block), args, block)

        def known(fn):
            def answer(s, a, b):
                if a[0] not in s["requests"]:
                    return Revert(None)
                return fn(s["requests"][a[0]], s, a, b)
            return at(answer)

        chain.answer(POX, "_getDORequestsCount", at(lambda s, a, b: len(s["requests"])))
        chain.answer(POX, "getDORequestStamp", known(lambda r, s, a, b: {
            "cpuCores": r["cpu"], "ramMemoryGB": r["mem"], "storageGB": r["storage"],
            "bandwidthMbps": r["bandwidth"], "durationSec": r["hours"] * 3600, "instances": 1,
            "createdAt": r["created"], "createdBlock": r["created_block"], "seedStamp": b"\x00" * 22,
            "status": r["status"]}))
        chain.answer(POX, "getDORequestImages", known(lambda r, s, a, b: {
            "trustedZoneIndex": 0, "secureLockIndex": 0, "trustedZoneKey": keccak(text=TRUSTEDZONE),
            "session": r["session"], "pinnedNode": r["pinned"]}))
        chain.answer(POX, "doTerms", known(lambda r, s, a, b: {
            "maxPricePerCuHourWei": r["bid"], "reservedPricePerCuHourWei": r["bid"] if r["reserved"] else 0,
            "maxGflops": r["max_gflops"], "relaysPerHour": r["relays"], "gasLevel": 0, "chainFeeWei": 0,
            "instances": 1, "reserved": r["reserved"], "recorded": True}))
        chain.answer(POX, "doStamp", known(lambda r, s, a, b: {"basePriceWei": self.base_price, "escrowGflops": 0,
                                                               "epcUnits": r["epc"]}))
        chain.answer(POX, "_getDORequest", known(lambda r, s, a, b: {
            "downer": r["owner"], "cpuRequest": r["cpu"], "memoryRequest": r["mem"], "storageRequest": r["storage"],
            "bandwidthRequest": r["bandwidth"], "duration": r["hours"], "maxPrice": 0, "status": r["status"]}))
        chain.answer(POX, "offerOf", at(lambda s, a, b: {
            "node": NODE, "resources": WORD, "tipPerCuHourWei": self.tip, "acceptsReservedOrders": False,
            "status": s["offer"]["status"], "templates": 8}))
        chain.answer(REGISTRY, "imageDetails", lambda a, b: dict(
            {"owner": ZERO, "ipfsHash": "", "version": "", "session": "", "fee": 0, "rewardAddress": ZERO,
             "validated": False, "published": False, "certPublicKey": "", "dockerComposeHash": "", "name": ""},
            **({} if a[0] not in self.images else dict(self.images[a[0]], owner=OWNER, ipfsHash=a[0]))))

        def place(s, a, b):
            refused = self.refusal(s, a[0], NODE, self.chain.time_of(b))
            return refused if refused is not None else self.orders_count(s)
        chain.answer(POX, "_placeOrder", at(place))

        def order(s, a, b):
            if a[0] not in s["orders"]:
                return Revert(None)
            o = s["orders"][a[0]]
            return {"downer": s["requests"][o["request"]]["owner"], "dproc": o["node"], "doRequest": o["request"],
                    "dpRequest": o["offer"], "status": o["status"]}
        chain.answer(POX, "_getOrder", at(order))

        def own(s):
            return [i for i, o in sorted(s["orders"].items()) if o["node"].lower() == NODE.lower()]

        chain.answer(POX, "ordersOfNode", at(lambda s, a, b: {
            "liveOrders": sum(1 for i in own(s) if s["orders"][i]["status"] in (placement.ORDER_OPEN,
                                                                                placement.ORDER_PROCESSING)),
            "found": bool(own(s)), "lastOrderId": own(s)[-1] if own(s) else 0}))
        chain.answer(POX, "settlementOutcome", at(lambda s, a, b: s["orders"][a[0]].get("outcome", 0)))
        chain.answer(POX, "orderPlacedAt", at(lambda s, a, b: s["orders"][a[0]]["placed"]))
        chain.answer(POX, "orderDeclared", at(lambda s, a, b: {"commits": 0, "newKeys": 0,
                                                              "startTimeoutSeconds": s["orders"][a[0]]["timeout"]}))
        pox = chain.contracts[POX.lower()]
        for name in ("_placeOrder", "rejectOrder"):
            pox.estimates[name] = (lambda args, name=name: self._refused(
                name, args, self.state(chain.rpc_head), chain.time_of(chain.rpc_head)) or 300_000)
