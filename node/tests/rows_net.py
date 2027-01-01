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
from chain_stand_in import Chain, Revert, abi_of
from litvm_spec import spec_json
from test_order_run_tick import Containers, Store, TIME0

ORDER = 7
ACCOUNT = Account.from_key(keccak(b"the rows' node"))
TASK_WALLET = "0x569b7ab463dfef336b1c2e51beccd2a1f0e1f837"
REQUESTER = "0x" + "0e" * 20
# The data owner of a reserved order: the broker that posted its request.
OWNER = "0x" + "b0" * 20
NO_WINDOW = {"found": True, "predecessor": 0, "successorPlaced": False, "successor": 0, "fromBlock": 0, "toBlock": 0}
POX = "0x5fc8d32690cc91d4c39d9d3abcbd16989f875707"
PRICING = "0x" + "c4" * 20
# The enclave state registry, which logs the states a row commits.
ESR = "0x" + "e5" * 20
NAMED = {"matching": "0x" + "c2" * 20, "broker": "0x" + "00" * 20, "pricing": PRICING}
ABIS = {"pox": abi_of("pox"), "matching": abi_of("matching"), "broker": abi_of("broker"),
        "pricing": abi_of("pricing")}
LOG = logging.getLogger("rows-net")
ZERO = bytes(32)
START_HEAD = keccak(b"the start head of order 7")


def gas_words(network="hardhat"):
    """The three words of gas-table.json's table of `network`, the
    stand-in's PoX's gas table of version 1."""
    found = next(t for t in spec_json("gas-table.json")["tables"] if t["network"] == network)
    return {word: int(found[word], 16) for word in ("first", "second", "third")}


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


def input_row(position, data=None, pointer=None, order=ORDER, seq=None):
    """An input row of version 2 of `order`, its seq `seq` (its position
    where None), naming the file of the bytes `data` (its pointer by the
    pointer rule), or `pointer` (kind, digest)."""
    kind, digest = pointer if pointer is not None else pointer_of(data)
    seq = position if seq is None else seq
    return (b"\x03" + seq.to_bytes(8, "big") + order.to_bytes(8, "big") + hashlib.sha256(b"%d" % position).digest()
            + bytes([kind]) + bytes(digest) + b"\xdd" * 32)


def output_row(ack):
    """An output row of 119 bytes whose ack is `ack`."""
    return b"\x02" + ack.to_bytes(8, "big") + b"\x00" * 78 + b"\xee" * 32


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
        self.file_max = 104_857_600
        self.validator_count = 3
        # The pins asked, (CID, name) by utils.unixfs_file_cid of the file,
        # and the CIDs the pin cache records: each pin at its ask where
        # `record`. No ask's attempts wait or run after it.
        self.pins = []
        self.recorded = set()
        self.record = True
        # The spool of pending pins as Storage.spooled_files answers it.
        self.spool = []
        # The names of the bucket's objects whose size the store gives no
        # answer for.
        self.unanswered = set()
        self.kubo = {}
        self.stated = {}
        self.given = {}
        self.hold = False
        self.held = []
        self.stats, self.fetches, self.puts, self.removes, self.listings = [], [], [], [], []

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
        if name in self.unanswered:
            raise ConnectionError(f"the object store gave no answer for {name}")
        data = self.store.objects.get(name)
        return None if data is None else len(data)

    def names(self, prefix, limit):
        self.listings.append(prefix)
        return sorted(name for name in self.store.objects if name.startswith(prefix))[:limit]

    def put(self, name, path):
        self.puts.append(name)
        self.store.objects[name] = Path(path).read_bytes()
        return True, ""

    def remove(self, name):
        self.removes.append(name)
        self.store.objects.pop(name, None)
        return True, ""

    def pin(self, path, name):
        cid = utils.unixfs_file_cid(path)
        self.pins.append((cid, name))
        if self.record:
            self.recorded.add(cid)
        return cid

    def pinning(self, cid):
        return False

    def pinned(self, cid):
        return cid in self.recorded

    def spooled(self):
        return self.spool

    def validators(self):
        return self.validator_count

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
    """The session of `order` (ORDER by default): started at `start_block`
    (None: not yet), its input rows and output rows as (block, row), closed
    from `closed_at` (None: running); `admitted` rows each way; its start
    head, START_HEAD for ORDER."""

    def __init__(self, start_block=900, order=ORDER):
        self.order = order
        self.start_head = START_HEAD if order == ORDER else keccak(b"the start head of order %d" % order)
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
        input_head, output_head = ZERO, self.start_head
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
    `folder`; `session` whether the order's request is a session's,
    `windows` whether the run reads the order's windows (no reserved order
    unless reserve makes it one)."""

    def __init__(self, folder, head=1000, session=True, state=None, windows=False):
        self.windows = windows
        # The agent's side of the pin of result.txt (order_rows.FilePin's
        # `node`, None: none asked) and the file result.txt is read into.
        self.pins = None
        self.result_path = None
        self.chain = Chain(chain_id=31337, head=head, block_seconds=5, start_time=TIME0 - 5000)
        self.pox = self.chain.deploy(POX, "pox")
        self.pricing = self.chain.deploy(PRICING, "pricing")
        self.chain.deploy(ESR, "esr")
        self.w3 = Web3(self.chain)
        self.client = pox_client.PoxClient(self.w3, POX, NAMED, ABIS)
        self.clock = Clock()
        self.network = SimpleNamespace(name="local", eip1559=False, gas_price=1_000_000, gas_price_measure="wei",
                                       max_fee_per_gas=0, max_priority_fee_per_gas=0, rpc_delay=0,
                                       contract_address=POX, chain_id=31337)
        self.queue = sends.Sends(31337, ACCOUNT.address, LOG, self.clock)
        self.queue.attach(self.w3, ACCOUNT, self.network)
        self.session = Session()
        self.sessions = {ORDER: self.session}
        self.is_session = session
        self.signed = {}
        # The block the order's result was mined in and its text; the block
        # from which the order is CLOSED or CANCELED with no result of it,
        # and which of the two (end).
        self.result_block = None
        self.result_text = None
        self.ended = None
        self.answer()
        self.chain.outcome = self.outcome
        self.chain.included = self.included
        for name in ("addOutput", "addOutputWithCommits", "_addResultToOrderV2"):
            self.pox.estimates[name] = lambda args, name=name: self.estimate(name, args)
        self.store = Store()
        self.node = Node(self.store, folder)
        self.order_end = self.chain.time_of(head) + 7200
        self.run_file = Path(folder) / order_run.RUN_FILE
        self.run = self.run_of(state)

    def keep(self, text):
        """The write of the run's file, run.json in the order's folder."""
        self.run_file.parent.mkdir(parents=True, exist_ok=True)
        utils.write_beside(str(self.run_file), text)

    def restart(self, queue_file):
        """The agent's process ended and started again: the queue taken up
        from its file `queue_file`, the fetches the process ran gone, and
        the run taken up from the run's file as the process's start reads it
        (order_run.read_run); the state read."""
        state = order_run.read_run(str(self.run_file), ORDER, POX)
        assert state is not None, "the run's file reads back"
        queue = sends.Sends(31337, ACCOUNT.address, LOG, self.clock)
        queue.take_up(queue_file)
        queue.attach(self.w3, ACCOUNT, self.network)
        self.queue = queue
        self.node.held = []
        self.run = self.run_of(state)
        return state

    # ----------------------------------------------------------- the PoX

    def taken(self, name, args, block):
        """Why the PoX refuses `name` with `args` at `block`, None where it
        takes it: a row signed for another position than the session's
        count, or a closed session's; a result whose cover is not the
        session's, or of an order that has ended."""
        session = self.session.view(None, block)
        if name == "_addResultToOrderV2":
            if self.status(block) != 1:
                return "order must be processing"
            cover = tuple(args[2].values()) if isinstance(args[2], dict) else tuple(args[2])
            return None if (cover[0], cover[2]) == (session["outputs"], session["outputHead"]) else \
                "result does not cover the outputs"
        if session["status"] not in (1, 2):
            return "session not running"
        return None if self.signed.get(bytes(args[1])) == session["outputs"] else "row signature invalid"

    def estimate(self, name, args):
        why = self.taken(name, args, self.chain.rpc_head)
        return 50_000 if why is None else Revert(why)

    def decoded(self, transaction):
        contract = self.w3.eth.contract(abi=ABIS["pox"])
        return contract.decode_function_input(transaction["data"])[1]

    def outcome(self, transaction):
        if transaction["name"] not in ("addOutput", "addOutputWithCommits", "_addResultToOrderV2"):
            return 1
        args = list(self.decoded(transaction).values())
        return 0 if self.taken(transaction["name"], args, self.chain.head) else 1

    def included(self, transaction):
        if transaction["status"] != 1:
            return
        if transaction["name"] == "start" and self.session.start_block is None:
            self.session.start_block = transaction["block"]
        if transaction["name"] in ("addOutput", "addOutputWithCommits"):
            args = list(self.decoded(transaction).values())
            self.add_output(args[1], transaction["block"], signature=args[2], transaction=transaction["hash"])
            for version, commit in enumerate(args[3] if len(args) > 3 else []):
                enclave, key, kind, digest = (list(commit.values()) if isinstance(commit, dict) else list(commit))[:4]
                self.chain.emit(ESR, "StateCommitted", transaction["block"], transaction=transaction["hash"],
                                enclave=enclave, key=key, kind=kind, digest=digest, version=version, sequence=0,
                                previousKeyBlock=0, previousCommitBlock=0)
        if transaction["name"] == "_addResultToOrderV2" and self.result_block is None:
            self.result_block = transaction["block"]
            self.result_text = list(self.decoded(transaction).values())[1]
            self.session.closed_at = transaction["block"]

    def status(self, block):
        """The order's status at `block`: what end set from its block on,
        CLOSED from its result's block on, PROCESSING before."""
        if self.ended is not None and block >= self.ended[0]:
            return self.ended[1]
        return 2 if self.result_block is not None and block >= self.result_block else 1

    def end(self, status=order_run.CANCELED):
        """The order ended by another's send in a new block that takes none
        of the node's, CANCELED or `status`, its session closed with it."""
        self.chain.mine(take=False)
        self.ended, self.session.closed_at = (self.chain.head, status), self.chain.head

    def sent(self, name):
        """The transactions of `name` mined with status 1, in their order."""
        return [t for t in self.chain.mined if t["name"] == name and t["status"] == 1]

    def stage(self, position, ack=order_rows.NO_ACK, data=None, commits=None):
        """The trustedzone's objects of the output row at `position`: its
        row (of 119 bytes, of its own for the position), signed for the
        position; its .bin of the bytes `data` where given, its frame and
        its row naming their pointer; its .commits object `commits` where
        given. The row."""
        kind, digest = (0, bytes(32)) if data is None else pointer_of(data)
        row = (b"\x02" + ack.to_bytes(8, "big") + b"\x00" * 5 + bytes([kind]) + digest + b"\x00" * 32
               + position.to_bytes(8, "big") + keccak(b"row %d" % position))
        self.signed[row] = position
        if data is not None:
            self.store.objects[order_rows.OUTPUT_BIN.format(position=position)] = data
        if commits is not None:
            self.store.objects[f"session.output.{position}.commits"] = commits
        self.store.objects[order_rows.OUTPUT_FRAME.format(position=position)] = frame(position, row=row, kind=kind,
                                                                                      digest=digest)
        return row

    def finish(self, outputs, result=None):
        """The enclave's end in the bucket: transaction.txt of the vectors'
        plain result and transaction.call covering the first `outputs` rows
        staged, the start head folded over them, no input, and result.txt of
        the bytes `result`, the call naming their pointer, none where
        None."""
        head = START_HEAD
        kind, digest = (0, bytes(32)) if result is None else pointer_of(result)
        if result is not None:
            self.store.objects[order_run.RESULT_OBJECT] = result
        for row in sorted(self.signed, key=self.signed.get)[:outputs]:
            head = order_rows.fold(head, row)
        plain = spec_json("agent-objects.json")["vectors"]["result"]["plain"]
        self.store.objects[order_run.TRANSACTION_OBJECT] = plain["transactionTxt"].encode()
        self.store.objects[order_run.CALL_OBJECT] = (f"v3:{ORDER}:{outputs}:0:0x{head.hex()}:0x{'00' * 32}:{kind}:"
                                                     f"{digest.hex()}").encode()

    def run_of(self, state=None):
        """A run of ORDER on the net, from the run file's `state` where
        given."""
        chain = order_run.OrderChain(self.client, pox20.bind(self.w3, POX, ABIS["pox"]),
                                     pox20.bind(self.w3, PRICING, abi_of("pricing"), decode_tuples=True),
                                     self.network, ORDER, 3)
        return order_run.Run(ORDER, "bucket", 0, self.order_end, chain, self.store, Containers(),
                             sends.Sender(self.queue, self.network), lambda t: None, LOG, clock=self.clock,
                             state=state if state is not None else order_run.run_state(ORDER, "bucket", POX),
                             keep=self.keep, rows=self.node, windows=self.windows, pins=self.pins,
                             result_path=self.result_path, file_max_bytes=104_857_600)

    def reserve(self, owner=OWNER, succeeded=None, own=None):
        """ORDER a reserved order whose data owner is a broker at `owner`:
        orderReport answers it reserved, _getOrder names `owner` its data
        owner, and the broker there answers succeededHandoverOf and
        handoverOf of the order by `succeeded` and `own`, each a callable of
        the block giving the six values by name (NO_WINDOW where None)."""
        self.succeeded = succeeded or (lambda block: dict(NO_WINDOW))
        self.own = own or (lambda block: dict(NO_WINDOW))
        if owner.lower() not in self.chain.contracts:
            self.chain.deploy(owner, "broker")
        self.chain.answer(POX, "orderReport", {"reserved": True, "recorded": True, "commits": 0, "newKeys": 0})
        self.downer = owner
        self.chain.answer(owner, "succeededHandoverOf", lambda args, block: self.succeeded(block))
        self.chain.answer(owner, "handoverOf", lambda args, block: self.own(block))

    def calls_to(self, address):
        """The names of the eth_calls the RPC was asked of the contract at
        `address`, in their order."""
        contract = self.chain.contracts.get(address.lower())
        found = []
        for method, params in self.chain.requests:
            if method == "eth_call" and str(params[0].get("to", "")).lower() == address.lower():
                entry = contract.functions.get(bytes.fromhex(params[0]["data"][2:10])) if contract else None
                found.append(entry["name"] if entry else None)
        return found

    def answer(self):
        pox, chain = self.pox.address, self.chain
        posted = lambda block: self.result_block is not None and block >= self.result_block
        self.downer = REQUESTER
        chain.answer(pox, "_getOrder", lambda args, block: {"downer": self.downer, "dproc": ACCOUNT.address,
                                                            "doRequest": 3, "dpRequest": 0,
                                                            "status": self.status(block)})
        chain.answer(pox, "orderReport", {"reserved": False, "recorded": True, "commits": 0, "newKeys": 0})
        chain.answer(pox, "gasTableCount", 1)
        chain.answer(pox, "gasTableOf", gas_words())
        chain.answer(pox, "orderTerminatedAt", 0)
        chain.answer(pox, "sessionOf", lambda args, block: (self.sessions[args[0]] if args[0] in self.sessions
                                                             else Session(None, args[0])).view(args, block))
        chain.answer(pox, "orderTerms", {"pricePerCuHourWei": 0, "gflops": 0, "chainFeeWei": 0, "gasPriceCapWei": 0,
                                         "gasAllocated": 0, "tokenPerPol": 0})
        chain.answer(pox, "getDORequestImages", lambda args, block: {
            "trustedZoneIndex": 0, "secureLockIndex": 0, "trustedZoneKey": bytes(32), "session": self.is_session,
            "pinnedNode": REQUESTER})
        chain.answer(pox, "orderResultAt", lambda args, block: {
            "at": chain.time_of(self.result_block) if posted(block) else 0,
            "blockNumber": self.result_block if posted(block) else 0})
        chain.answer(pox, "orderResultDigest",
                     lambda args, block: keccak(text=self.result_text) if posted(block) else ZERO)
        chain.answer(pox, "settlementOutcome", 0)
        params = {e["name"]: 0 for e in next(f for f in abi_of("pricing") if f.get("name") == "params")["outputs"][0][
            "components"]}
        chain.answer(self.pricing.address, "params", dict(params, epochSeconds=3600))

    def add_input(self, row, block=None, order=ORDER):
        """The requester's input row `row` of `order` landed in `block` (the
        head where None): its InputRow log and its place in the session."""
        block = self.chain.head if block is None else block
        session = self.sessions[order]
        rows = session.inputs
        previous = rows[-1][0] if rows else session.start_block
        head = ZERO
        for _, earlier in rows:
            head = order_rows.fold(head, earlier)
        self.chain.emit(POX, "InputRow", block, orderId=order, position=len(rows), previousBlock=previous,
                        previousHead=head, row=bytes(row))
        rows.append((block, bytes(row)))

    def add_output(self, row, block, order=ORDER, signature=b"\x1b" * 65, transaction=None):
        """The output row `row` of `order` landed in `block`: its OutputRow
        log, in the transaction of the hash `transaction` (None: one of its
        own), and its place in the session."""
        session = self.sessions[order]
        rows = session.outputs
        previous = rows[-1][0] if rows else session.start_block
        head = session.start_head
        for _, earlier in rows:
            head = order_rows.fold(head, earlier)
        self.chain.emit(POX, "OutputRow", block, transaction=transaction, orderId=order, position=len(rows),
                        previousBlock=previous, previousHead=head, row=bytes(row), signature=bytes(signature))
        rows.append((block, bytes(row)))

    def predecessor(self, order, start_block=800):
        """The session of the order `order` that ORDER succeeds, started at
        `start_block` (None: never)."""
        self.sessions[order] = Session(start_block, order)
        return self.sessions[order]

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
