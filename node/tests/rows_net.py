"""An order with rows on the suite's stand-ins: the chain stand-in
(chain_stand_in.Chain) with the release's reads (pox_client.PoxClient), a
real queue of the node's sends (sends.Sends) and the order's run
(order_run.Run) with the service of its rows (order_rows.Service). The
PoX's session of the order is Session: its start, the input rows the
requester adds and the output rows the PoX takes, each at its block, its
status and sessionOf as it answers at a block. Net.tick is one tick of the
run, one pass of the queue and, where asked, one block, 5 s of the run's
clock."""
import base64
import hashlib
import logging
from pathlib import Path
from types import SimpleNamespace

from eth_account import Account
from eth_utils import keccak
from web3 import Web3

import order_rows
import order_run
import pox20
import pox_client
import sends
import utils
from chain_stand_in import Chain, abi_of
from test_order_run_tick import Containers, Store, TIME0

ORDER = 7
ACCOUNT = Account.from_key(keccak(b"the rows' node"))
TASK_WALLET = "0x569b7ab463dfef336b1c2e51beccd2a1f0e1f837"
REQUESTER = "0x" + "0e" * 20
POX = "0x5fc8d32690cc91d4c39d9d3abcbd16989f875707"
PRICING = "0x" + "c4" * 20
NAMED = {"matching": "0x" + "c2" * 20, "broker": "0x" + "00" * 20}
ABIS = {"pox": abi_of("pox"), "matching": abi_of("matching"), "broker": abi_of("broker")}
LOG = logging.getLogger("rows-net")
ZERO = bytes(32)
START_HEAD = keccak(b"the start head of order 7")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def pointer_of(data):
    """(kind, digest) of the pointer the bytes `data` give by the pointer
    rule: their CID by utils.unixfs_cid."""
    cid = utils.unixfs_cid(data)
    raw = base64.b32decode(cid[1:].upper() + "=" * (-len(cid[1:]) % 8))
    return (2 if raw[1] == 0x55 else 3), raw[4:36]


def input_row(position, data=None, pointer=None):
    """An input row of version 2 of ORDER naming the file of the bytes
    `data` (its pointer by the pointer rule), or `pointer` (kind, digest)."""
    kind, digest = pointer if pointer is not None else pointer_of(data)
    return (b"\x03" + position.to_bytes(8, "big") + ORDER.to_bytes(8, "big") + hashlib.sha256(b"%d" % position).digest()
            + bytes([kind]) + bytes(digest) + b"\xdd" * 32)


def frame(position, ack=order_rows.NO_ACK, row=None, kind=0, digest=bytes(32), order=ORDER):
    """The frame of the output row at `position`: a row of 119 bytes whose
    ack is `ack` (or `row` itself), a signature, the pointer `kind` and
    `digest`."""
    row = row if row is not None else b"\x02" + ack.to_bytes(8, "big") + b"\x00" * 78 + b"\xee" * 32
    return f"v2:{order}:{position}:{row.hex()}:{'1b' * 65}:{kind}:{bytes(digest).hex()}".encode()


class Node:
    """The agent's side of the rows' service on stand-ins (order_run.Run's
    `rows`): Kubo's files by CID in `kubo`, a CID it does not hold being one
    nobody serves (stat and fetch raise), `stated` the size a root states
    where it is not its bytes', `given` the bytes Kubo gives where they are
    not the file's; the order's bucket `store` (a test_order_run_tick.Store);
    the order's folder `folder`; messageMaxBytes `message_max`. Each fetch
    runs at once, or, where `hold`, once the test runs it (run_held). The
    calls are recorded."""

    def __init__(self, store, folder, message_max=20_971_520):
        self.store = store
        self.folder = str(folder)
        self.message_max = message_max
        self.kubo = {}
        self.stated = {}
        self.given = {}
        self.hold = False
        self.held = []
        self.stats, self.fetches, self.puts, self.removes = [], [], [], []

    def file(self, data):
        """The bytes `data` served by Kubo; their CID."""
        cid = utils.unixfs_cid(data)
        self.kubo[cid] = data
        return cid

    def stat(self, cid):
        self.stats.append(cid)
        if cid not in self.kubo:
            raise Exception(f"files/stat of {cid}: context deadline exceeded")
        return self.stated.get(cid, len(self.kubo[cid]))

    def fetch(self, cid, path, max_bytes, stop):
        self.fetches.append(cid)
        if cid not in self.kubo:
            raise Exception(f"cat of {cid}: context deadline exceeded")
        if stop():
            return None
        data = self.given.get(cid, self.kubo[cid])
        if len(data) > max_bytes:
            raise utils.BoundReached(cid, f"{cid} holds more than {max_bytes} bytes")
        Path(path).write_bytes(data)
        return len(data)

    def has(self, name):
        data = self.store.objects.get(name)
        return None if data is None else len(data)

    def put(self, name, path):
        self.puts.append(name)
        self.store.objects[name] = Path(path).read_bytes()
        return True, ""

    def remove(self, name):
        self.removes.append(name)
        self.store.objects.pop(name, None)
        return True, ""

    def spawn(self, target, name):
        if self.hold:
            self.held.append(target)
        else:
            target()

    def run_held(self):
        """Runs the fetches held, in the order they were started."""
        held, self.held = self.held, []
        for target in held:
            target()


class Session:
    """The session of ORDER: started at `start_block` (None: not yet), its
    input rows and output rows as (block, row), closed from `closed_at`
    (None: running); `admitted` rows each way."""

    def __init__(self, start_block=900):
        self.start_block = start_block
        self.inputs = []
        self.outputs = []
        self.closed_at = None
        self.admitted = 4096

    def rows_at(self, rows, block):
        return [row for at, row in rows if at <= block]

    def view(self, args, block):
        """sessionOf(ORDER) at `block`."""
        started = self.start_block is not None and block >= self.start_block
        if not started:
            return {"taskWallet": "0x" + "00" * 20, "startedAt": 0, "startBlock": 0, "status": 0, "outputs": 0,
                    "inputs": 0, "lastOutputBlock": 0, "lastInputBlock": 0, "lastOutputAt": 0, "admitted": 0,
                    "outputHead": ZERO, "inputHead": ZERO, "node": ACCOUNT.address, "requester": REQUESTER}
        inputs = [(at, row) for at, row in self.inputs if at <= block]
        outputs = [(at, row) for at, row in self.outputs if at <= block]
        input_head, output_head = ZERO, START_HEAD
        for _, row in inputs:
            input_head = order_rows.fold(input_head, row)
        for _, row in outputs:
            output_head = order_rows.fold(output_head, row)
        closed = self.closed_at is not None and block >= self.closed_at
        return {"taskWallet": TASK_WALLET, "startedAt": TIME0, "startBlock": self.start_block,
                "status": 3 if closed else 1, "outputs": len(outputs), "inputs": len(inputs),
                "lastOutputBlock": outputs[-1][0] if outputs else 0,
                "lastInputBlock": inputs[-1][0] if inputs else 0, "lastOutputAt": 0, "admitted": self.admitted,
                "outputHead": output_head, "inputHead": input_head, "node": ACCOUNT.address, "requester": REQUESTER}


class Net:
    """ORDER on the chain stand-in at block `head`, its session Session, the
    node's queue, and the run of the order with the agent's side of its
    rows' service a Node over the run's bucket and the order's folder
    `folder`; `session` whether the order's request is a session's."""

    def __init__(self, folder, head=1000, session=True, state=None):
        self.chain = Chain(chain_id=31337, head=head, block_seconds=5, start_time=TIME0 - 5000)
        self.pox = self.chain.deploy(POX, "pox")
        self.pricing = self.chain.deploy(PRICING, "pricing")
        self.w3 = Web3(self.chain)
        self.client = pox_client.PoxClient(self.w3, POX, NAMED, ABIS)
        self.clock = Clock()
        self.network = SimpleNamespace(name="local", eip1559=False, gas_price=1_000_000, gas_price_measure="wei",
                                       max_fee_per_gas=0, max_priority_fee_per_gas=0, rpc_delay=0,
                                       contract_address=POX, chain_id=31337)
        self.queue = sends.Sends(31337, ACCOUNT.address, LOG, self.clock)
        self.queue.attach(self.w3, ACCOUNT, self.network)
        self.session = Session()
        self.is_session = session
        self.answer()
        self.store = Store()
        self.node = Node(self.store, folder)
        self.order_end = self.chain.time_of(head) + 7200
        self.run = self.run_of(state)

    def run_of(self, state=None):
        """A run of ORDER on the net, from the run file's `state` where
        given."""
        chain = order_run.OrderChain(self.client, pox20.bind(self.w3, POX, ABIS["pox"]),
                                     pox20.bind(self.w3, PRICING, abi_of("pricing"), decode_tuples=True),
                                     self.network, ORDER, 3)
        return order_run.Run(ORDER, "bucket", 0, self.order_end, chain, self.store, Containers(),
                             sends.Sender(self.queue, self.network), lambda t: None, LOG, clock=self.clock,
                             state=state, rows=self.node)

    def answer(self):
        pox, chain = self.pox.address, self.chain
        chain.answer(pox, "_getOrder", {"downer": REQUESTER, "dproc": ACCOUNT.address, "doRequest": 3,
                                        "dpRequest": 0, "status": 1})
        chain.answer(pox, "orderTerminatedAt", 0)
        chain.answer(pox, "sessionOf", self.session.view)
        chain.answer(pox, "orderTerms", {"pricePerCuHourWei": 0, "gflops": 0, "chainFeeWei": 0, "gasPriceCapWei": 0,
                                         "gasAllocated": 0, "tokenPerPol": 0})
        chain.answer(pox, "getDORequestImages", lambda args, block: {
            "trustedZoneIndex": 0, "secureLockIndex": 0, "trustedZoneKey": bytes(32), "session": self.is_session,
            "pinnedNode": REQUESTER})
        chain.answer(pox, "orderResultAt", {"at": 0, "blockNumber": 0})
        chain.answer(pox, "settlementOutcome", 0)
        params = {e["name"]: 0 for e in next(f for f in abi_of("pricing") if f.get("name") == "params")["outputs"][0][
            "components"]}
        chain.answer(self.pricing.address, "params", dict(params, epochSeconds=3600))

    def add_input(self, row, block=None):
        """The requester's input row `row` landed in `block` (the head where
        None): its InputRow log and its place in the session."""
        block = self.chain.head if block is None else block
        rows = self.session.inputs
        previous = rows[-1][0] if rows else self.session.start_block
        head = ZERO
        for _, earlier in rows:
            head = order_rows.fold(head, earlier)
        self.chain.emit(POX, "InputRow", block, orderId=ORDER, position=len(rows), previousBlock=previous,
                        previousHead=head, row=bytes(row))
        rows.append((block, bytes(row)))

    def tick(self, mine=False):
        """A tick of the run, a pass of the queue, a block where `mine`, 5 s
        of the clock; the run's end."""
        end = self.run.tick()
        self.queue.step()
        if mine:
            self.chain.mine()
        self.clock.t += order_run.TICK_SECONDS
        return end

    def log_reads(self):
        """The blocks of each eth_getLogs the RPC was asked, in their order."""
        return [int(params[0]["fromBlock"], 16) for method, params in self.chain.requests
                if method == "eth_getLogs"]
