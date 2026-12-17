"""A row of an order's DP request and an ESR commit are never handed to the
chain in a second transaction while the first one can still land or has
landed. A transaction handed to the RPC whose receipt does not come within
RELAY_RECEIPT_SECONDS (or whose call fails after its bytes left, or whose
answer is that its nonce is too low) is kept in the order's ledger
(gas_ledger.KeptSend) and settled at the next ticks before anything it holds
back is sent (EtnyPoXNode.__settle_kept): its receipt with status 1 lands
it, charged once; status 0 forgets it, its rows or commits sent again as
after a revert. Without a receipt it is judged at one block, the head the
RPC gives: a wallet's count there not above its nonce hands the same bytes
again at most once in KEPT_SEND_SECONDS; a count there above its nonce reads
the DP request's rows there (the registry's getState there for a commit)
and lands it where what it carries stands there, or forgets it as lost where
it does not, its rows or commit then sent with a new nonce at once. A commit
whose version there is above its expectedVersion while the state shows
another commit is looked for in the registry's StateCommitted logs, and is
lost once the head stands RPC_REPLICA_LAG_BLOCKS above the block at which
the count was first read above its nonce. A read that raises decides
nothing. A new row or commit takes the nonce after the highest a kept
transaction holds. The rows the DP request holds when the agent takes an
order up are not sent again. A refusal of the RPC that shows the
transaction was not taken (utils.transaction_refused) is no such outcome.

The send of an order's result (add_result_to_order) that the RPC refuses
because a transaction of the wallet holds its nonce (utils.nonce_held)
waits RESULT_NONCE_WAIT_SECONDS, settles the order's kept transactions and
its started row once (an error of either said at WARNING), reads the order
and builds the result again, and such a refusal is not counted among
RESULT_SEND_ATTEMPTS for RESULT_NONCE_HELD_SECONDS from the first of them
and not past RESULT_SEND_GRACE_SECONDS after the order's deadline. A
started row with no receipt is not handed again.

The chain is a stand-in (Chain) in OpenEthereum's texts, the node bloxberg
runs: "Transaction with the same hash was already imported." for a pool
that holds the bytes, "another transaction with same nonce in the queue"
for other bytes at a nonce it holds, "Transaction nonce is too low" for a
nonce below the wallet's count and for bytes it has mined (Hardhat answers
"Nonce too low. Expected nonce to be <count> but got <nonce>." to bytes it
has mined), and "Insufficient funds", raised as web3 7.6.0's Web3RPCError
raises an RPC's error object (its text the object's repr). It mines the pool
in nonce order while it is not halted, one block a transaction, applies a
commit as the registry does (EnclaveStateRegistry.sol commitFor and
_commit, the generation of the
agent's esr.abi: the version and the relay nonce of its (enclave, key)
checked, a StateCommitted log of the version it leads to, its CID and its
nonce), and keeps the state of each block for the reads at a block. Two
replicas answer its calls: the chain's head, and one `lag` blocks behind it.
Each answers a read at a block above its head with geth's error "header not
found", and the logs of blocks above its head with none. Each test counts
the transactions handed over, by nonce and by row or commit. A halt ends at
a set time, read at the stand-in's next call. The times run on the real
clock with the constants set small. Nothing here differs between Windows and
POSIX."""
import importlib.util
import json
import random
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from hexbytes import HexBytes
from web3 import Web3
from web3.datastructures import AttributeDict
from web3.exceptions import ContractLogicError, TimeExhausted, TransactionNotFound, Web3RPCError

import utils

NODE = Path(__file__).resolve().parents[1]
ORDER = 4021
DO_REQ = 4107
DP_REQ = 8213
ADDRESS = "0x000000000000000000000000000000000000A11C"
WALLET = "0x000000000000000000000000000000000000B0B5"
SIGNATURE = "3065023100ab" + "cd" * 46
WALLET_PROOF = f"v1:{ORDER}:{WALLET}:{SIGNATURE}"
STARTED = ("etny-st", f"v1:{ORDER}:5000")
WALLET_ROW = ("etny-sw", WALLET_PROOF)
# The seconds the tests give a send's wait for its receipt
# (RELAY_RECEIPT_SECONDS) and a kept transaction's hand of its bytes
# (KEPT_SEND_SECONDS). The stand-in's receipt wait waits at most the time it
# is given, and at most RECEIPT_WAIT.
RECEIPT_WAIT = 0.05
HAND_AGAIN = 0.02
GAS = 50000
PRICE = 10**9
ROW_COST = GAS * PRICE
COMMIT_GAS = 60000
LAG = 8

ALREADY = "Transaction with the same hash was already imported."
SAME_NONCE = ("Transaction gas price 1000000000wei is too low. There is another transaction with same nonce in the "
              "queue. Try increasing the gas price or incrementing the nonce.")
NONCE_LOW = "Transaction nonce is too low. Try incrementing the nonce."
FUNDS = ("Insufficient funds. The account you tried to send transaction from does not have enough funds. Required "
         "100 and got: 0.")
NO_HEADER = "header not found"
NO_STATE = "missing trie node 7a1c0e00 (path ) state 0x7a1c0e00 is not available"


def rpc_error(message, code=-32010):
    """The error web3 7.6.0 raises for an RPC's error object (manager.py
    _validate_response: Web3RPCError(repr(error)))."""
    return Web3RPCError(repr({"code": code, "message": message}))


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Fn:
    """A bound contract call: its estimate and its transaction, which
    carries `call` (the rows or the commits) for the chain to apply."""

    def __init__(self, chain, call):
        self.chain = chain
        self.call = call

    def estimate_gas(self, options):
        if "commits" in self.call and not self.chain.commits_apply(self.call["commits"], dry=True):
            raise ContractLogicError("execution reverted: VersionMismatch")
        return COMMIT_GAS * len(self.call["commits"]) if "commits" in self.call else GAS

    def build_transaction(self, options):
        return dict(options, **self.call)


class Chain:
    """The chain, its RPC and the node wallet's pool (the module text)."""

    def __init__(self):
        self.count = 0
        self.top = 100
        self.states = {}
        self.pool = {}
        self.mined = {}
        self.request_rows = [STARTED]
        self.versions = {}
        self.cids = {}
        self.relay_nonces = {}
        self.logs = []
        self.log_reads = 0
        self.handed = []
        self.answers = []
        self.timeouts = []
        self.halted = False
        self.refuse = None
        self.take_then_fail = False
        self.answer_lost = False
        self.revert_rows = set()
        self.receipts_hidden = False
        self.results = []
        self.order_status = 1
        # The time.monotonic() at which a halt ends (None for none), and
        # [(time.monotonic(), function)] run at the first call after their
        # time.
        self.resume_at = None
        self.events = []
        # The base fee of an EIP-1559 chain in wei (None on a legacy-priced
        # one): a transaction whose maxFeePerGas is below it is not mined.
        self.base_fee = None
        # The replica `lag` blocks behind the head answers a call of a kind
        # where pick(kind) answers True ('head', 'count', 'receipt', 'rows',
        # 'state', 'logs'); the one at the head answers every other.
        self.lag = 0
        self.pick = None
        # An RPC that refuses every read at a named block (a node that keeps
        # no state of it).
        self.blocks_refused = False
        self.do_request_reads = 0
        self.account = SimpleNamespace(sign_transaction=self.sign_transaction)

    # The wallet's signature: the bytes are the transaction's JSON.
    def sign_transaction(self, transaction, private_key):
        return SimpleNamespace(raw_transaction=json.dumps(transaction, sort_keys=True).encode())

    @property
    def head(self):
        return self.top

    @head.setter
    def head(self, block):
        """Moves the head to `block`; the state of each block it leaves is
        kept as it stands, for the reads at that block."""
        while self.top < block:
            self.states[self.top] = self.state()
            self.top += 1

    def state(self):
        return self.count, len(self.request_rows), dict(self.versions), dict(self.cids)

    def clock(self):
        """Ends the halt once its set time has come, and runs the events
        whose time has come."""
        if self.resume_at is not None and time.monotonic() >= self.resume_at:
            self.resume_at = None
            self.resume()
        due = [event for event in self.events if time.monotonic() >= event[0]]
        self.events = [event for event in self.events if event not in due]
        for _, run in due:
            run()

    def get_block(self, identifier):
        self.clock()
        return AttributeDict({"number": self.top, "baseFeePerGas": self.base_fee or 0})

    def replica_head(self, kind):
        """The head of the replica that answers a call of `kind`."""
        self.clock()
        behind = self.pick is not None and self.pick(kind)
        return self.top - self.lag if behind else self.top

    def at(self, kind, block):
        """(count, rows, versions, CIDs) at `block` ('latest' or None for the
        answering replica's head) as the replica that answers a call of
        `kind` gives them; a block above its head raises."""
        top = self.replica_head(kind)
        if block is None or block == "latest":
            block = top
        elif self.blocks_refused:
            raise rpc_error(NO_STATE, -32000)
        block = int(block)
        if block > top:
            raise rpc_error(NO_HEADER, -32000)
        held = [b for b in self.states if b <= block]
        if block == self.top or not held:
            return self.state()
        return self.states[max(held)]

    @property
    def block_number(self):
        return self.replica_head("head")

    def get_transaction_count(self, address, block_identifier="latest"):
        return self.at("count", block_identifier)[0]

    def send_raw_transaction(self, raw):
        self.clock()
        transaction = json.loads(raw)
        self.handed.append(transaction)
        tx_hash = Web3.to_hex(Web3.keccak(raw))
        if self.refuse is not None:
            self.answers.append(self.refuse)
            raise rpc_error(self.refuse)
        if tx_hash in self.mined or transaction["nonce"] < self.count:
            self.answers.append(NONCE_LOW)
            raise rpc_error(NONCE_LOW)
        if self.pool.get(transaction["nonce"]) == raw:
            self.answers.append(ALREADY)
            raise rpc_error(ALREADY)
        if transaction["nonce"] in self.pool:
            self.answers.append(SAME_NONCE)
            raise rpc_error(SAME_NONCE)
        self.pool[transaction["nonce"]] = raw
        self.answers.append(None)
        if not self.halted:
            self.mine()
        if self.take_then_fail:
            raise requests.exceptions.ConnectionError("Connection aborted: the RPC closed the connection")
        if self.answer_lost:
            # The answer is lost on its way; web3's provider hands the same
            # bytes again, and the agent reads the answer to that.
            self.answer_lost = False
            answer = NONCE_LOW if tx_hash in self.mined else ALREADY
            self.answers.append(answer)
            raise rpc_error(answer)
        return HexBytes(tx_hash)

    def mine(self):
        """Mines the pool from the wallet's count on, one block a
        transaction, while the next nonce is in the pool."""
        while self.count in self.pool:
            raw = self.pool[self.count]
            transaction = json.loads(raw)
            if self.base_fee is not None and int(transaction.get("maxFeePerGas", self.base_fee)) < self.base_fee:
                return
            self.pool.pop(self.count)
            self.head += 1
            status = 1
            if "rows" in transaction:
                rows = [tuple(row) for row in transaction["rows"]]
                if self.revert_rows & set(rows):
                    self.revert_rows -= set(rows)
                    status = 0
                else:
                    self.request_rows.extend(rows)
            elif "result" in transaction:
                self.results.append(tuple(transaction["result"]))
            elif not self.commits_apply(transaction["commits"]):
                status = 0
            used = COMMIT_GAS * len(transaction["commits"]) if "commits" in transaction else GAS
            self.mined[Web3.to_hex(Web3.keccak(raw))] = AttributeDict(
                {"status": status, "blockNumber": self.head, "gasUsed": used - 1000, "effectiveGasPrice": PRICE})
            self.count += 1

    def resume(self):
        self.halted = False
        self.mine()

    def other_send(self):
        """Another transaction of this wallet (a heartbeat) at the wallet's
        count, mined at once."""
        self.pool[self.count] = json.dumps({"nonce": self.count, "rows": []}).encode()
        self.mine()

    def commits_apply(self, commits, dry=False):
        """Applies `commits` ([enclave, key hex, cid, expected version, relay
        nonce, nonce]) all or none as the registry does; with `dry` only
        answers whether they would apply."""
        versions, relays, cids = dict(self.versions), dict(self.relay_nonces), dict(self.cids)
        logs = []
        for enclave, key, cid, expected, relay_nonce, nonce in commits:
            pair = (enclave.lower(), key)
            if versions.get(pair, 0) != expected or relays.get(pair, 0) != relay_nonce:
                return False
            versions[pair] = expected + 1
            relays[pair] = relay_nonce + 1
            cids[pair] = cid
            logs.append({"args": {"enclave": Web3.to_checksum_address(enclave), "key": bytes.fromhex(key),
                                  "cid": cid, "version": expected + 1, "seq": len(self.logs) + len(logs) + 1,
                                  "nonce": nonce or expected + 1},
                         "blockNumber": self.head})
        if not dry:
            self.versions, self.relay_nonces, self.cids = versions, relays, cids
            self.logs.extend(logs)
        return True

    def get_transaction_receipt(self, tx_hash):
        self.clock()
        tx_hash = "0x" + bytes(HexBytes(tx_hash)).hex()
        if (self.receipts_hidden or tx_hash not in self.mined
                or self.mined[tx_hash]["blockNumber"] > self.replica_head("receipt")):
            raise TransactionNotFound(f"Transaction with hash {tx_hash!r} not found.")
        return self.mined[tx_hash]

    def wait_for_transaction_receipt(self, tx_hash, timeout):
        self.timeouts.append(timeout)
        end = time.monotonic() + min(timeout, RECEIPT_WAIT)
        while True:
            try:
                return self.get_transaction_receipt(tx_hash)
            except TransactionNotFound:
                if time.monotonic() >= end:
                    raise TimeExhausted(f"Transaction {tx_hash} is not in the chain after {timeout} seconds")
                time.sleep(0.005)

    # The PoX's rows and the registry's calls and logs.
    def pox(self):
        chain = self

        def caller(block_identifier="latest", **kwargs):
            def count_for_request(request):
                chain.do_request_reads += 1
                return 0

            def value(request, index):
                if index >= chain.at("rows", block_identifier)[1]:
                    raise ContractLogicError("execution reverted")
                return chain.request_rows[index]
            return SimpleNamespace(
                _getOrder=lambda order_id: ("0x" + "11" * 20, ADDRESS, DO_REQ, DP_REQ, chain.order_status),
                _getDORequestMetadata=lambda request: ("", "", "", "v3s:1", ""),
                _getMetadataCountForDPRequest=lambda request: chain.at("rows", block_identifier)[1],
                _getMetadataValueForDPRequest=value,
                _getMetadataCountForRequest=count_for_request)
        functions = SimpleNamespace(
            _addMetadataToDPRequest=lambda request, key, value: Fn(chain, {"rows": [[key, value]]}),
            _addMetadataToDPRequestBatch=lambda request, keys, values: Fn(
                chain, {"rows": [list(row) for row in zip(keys, values)]}),
            _addResultToOrder=lambda order_id, result: Fn(chain, {"result": [order_id, result]}))
        return SimpleNamespace(caller=caller, functions=functions)

    def esr(self):
        chain = self

        def entry(enclave, key, cid, expected, relay_nonce, nonce, signature):
            return [enclave, bytes(key).hex(), cid, expected, relay_nonce, nonce]

        def caller(block_identifier="latest", **kwargs):
            def get_state(enclave, key):
                _count, _rows, versions, cids = chain.at("state", block_identifier)
                pair = (enclave.lower(), bytes(key).hex())
                return cids.get(pair, ""), versions.get(pair, 0), 0
            return SimpleNamespace(getState=get_state)

        def get_logs(argument_filters, from_block, to_block):
            chain.log_reads += 1
            top = min(to_block, chain.replica_head("logs"))
            return [log for log in chain.logs if from_block <= log["blockNumber"] <= top
                    and log["args"]["enclave"] == argument_filters["enclave"]
                    and log["args"]["key"] == bytes(argument_filters["key"])]
        functions = SimpleNamespace(
            commitFor=lambda enclave, *fields: Fn(chain, {"commits": [entry(enclave, *fields)]}),
            commitForBatch=lambda enclave, entries: Fn(chain, {"commits": [entry(enclave, *e) for e in entries]}))
        events = SimpleNamespace(StateCommitted=lambda: SimpleNamespace(get_logs=get_logs))
        return SimpleNamespace(caller=caller, functions=functions, events=events)


class Store:
    """The object store's stand-in over `objects` ({name: bytes})."""

    def __init__(self, objects):
        self.objects = objects

    def read_object(self, bucket, name, most, path=None):
        if name not in self.objects:
            return False, "not in the bucket"
        return True, self.objects[name]

    def list_object_names(self, bucket):
        return list(self.objects)


def proof(seq):
    return f"v1:{seq}:{ORDER}:{seq}:ok:0:bafkreioutput{seq}:{'00' * 32}:0x{seq:02x}"


def row(seq):
    return ("etny-so", proof(seq))


def output(seq, names=()):
    """A staged output row as __session_staged_outputs gives it."""
    return (seq, proof(seq), "ok", list(names))


def node_on(agent, monkeypatch, chain, objects=None, outputs=None, log_seconds=60):
    """(node, ledger): an EtnyPoXNode running ORDER, a session of DP request
    DP_REQ on `chain`, over a legacy-priced network (bloxberg's), whose
    bucket holds `objects` (the task wallet's attestation where None) and
    whose staged output rows are `outputs` (a list the test extends; the
    rows from st['proof_next'] on are staged)."""
    import gas_ledger
    monkeypatch.setattr(agent, "RELAY_RECEIPT_SECONDS", RECEIPT_WAIT, raising=False)
    monkeypatch.setattr(agent, "KEPT_SEND_SECONDS", HAND_AGAIN, raising=False)
    monkeypatch.setattr(agent, "KEPT_LOG_SECONDS", log_seconds, raising=False)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = agent.logger
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=chain, keccak=Web3.keccak, to_hex=Web3.to_hex, to_wei=Web3.to_wei,
                                            from_wei=Web3.from_wei, to_checksum_address=Web3.to_checksum_address)
    node._EtnyPoXNode__address = ADDRESS
    node._EtnyPoXNode__acct = SimpleNamespace(key=b"\x01" * 32, address=ADDRESS)
    node._EtnyPoXNode__network_config = SimpleNamespace(chain_id=8995, gas_price=1, gas_price_measure="gwei",
                                                        eip1559=False, logs_chunk_blocks=1000, rpc_delay=0,
                                                        gas_limit=GAS + 30000, block_time=0.01)
    node._EtnyPoXNode__etny = chain.pox()
    node._EtnyPoXNode__esr = chain.esr()
    node._EtnyPoXNode__pox_is_20 = True
    node.swift_stream_service = Store({"session.wallet.proof": WALLET_PROOF.encode()} if objects is None
                                      else objects)
    ledger = gas_ledger.OrderGasLedger(ORDER, None, None, 10**20)
    node._EtnyPoXNode__order_ledger = lambda order_id: ledger
    staged = outputs if outputs is not None else []
    node._EtnyPoXNode__session_staged_outputs = lambda bucket, order_id, st: [
        entry for entry in staged if entry[0] >= st["proof_next"]]
    return node, ledger


def tick(node, times=1, pause=0.0):
    for _ in range(times):
        node._EtnyPoXNode__serve_session("bucket", ORDER)
        if pause:
            time.sleep(pause)


def nonces_of(chain, carried):
    """The nonces of the transactions handed over that carry the row
    `carried`, in the order they were first handed."""
    seen = []
    for transaction in chain.handed:
        if [list(carried)] == transaction.get("rows") or list(carried) in transaction.get("rows", []):
            if transaction["nonce"] not in seen:
                seen.append(transaction["nonce"])
    return seen


def halted_on_row_1(agent, monkeypatch, **kwargs):
    """(chain, node, ledger, outputs, nonce): the task wallet's row and
    output row 0 landed, then the chain halted and output row 1 handed
    over, its receipt not come within the wait; `nonce` its nonce."""
    chain = Chain()
    outputs = [output(0)]
    node, ledger = node_on(agent, monkeypatch, chain, outputs=outputs, **kwargs)
    tick(node)
    assert chain.request_rows == [STARTED, WALLET_ROW, row(0)]
    chain.halted = True
    outputs.append(output(1))
    tick(node)
    return chain, node, ledger, outputs, chain.handed[-1]["nonce"]


def test_a_row_whose_receipt_does_not_come_is_handed_again_as_the_same_bytes_and_lands_once(agent, monkeypatch):
    """A halt of the chain: row 1's receipt does not come for many ticks,
    the pool answers "already imported", then it lands: one row on the
    request, one nonce used, charged once."""
    chain, node, ledger, outputs, nonce = halted_on_row_1(agent, monkeypatch)
    first = len(chain.handed) - 1
    labels = [kept.label for kept in ledger.kept]
    tick(node, 40, pause=0.005)
    during = chain.handed[first:]
    assert len(during) >= 3
    assert all(transaction == chain.handed[first] for transaction in during)
    assert chain.answers[first + 1:] == [ALREADY] * (len(during) - 1)
    chain.resume()
    tick(node)
    assert chain.request_rows.count(row(1)) == 1
    assert nonces_of(chain, row(1)) == [nonce]
    assert ledger.rows_landed == [0, 1] and node._session_state["proof_next"] == 2
    assert ledger.spent == 3 * ROW_COST
    tick(node, 3)
    assert chain.request_rows.count(row(1)) == 1 and len(set(t["nonce"] for t in chain.handed)) == 3
    assert labels == ["output row 1 (ok)"] and ledger.kept == []
    assert chain.timeouts[-1] == RECEIPT_WAIT


def test_a_send_whose_answer_is_lost_after_its_bytes_were_mined_is_kept_and_lands_once(agent, monkeypatch):
    """The RPC mines row 1's bytes and its answer is lost; web3's provider
    hands them again, and the answer the agent reads is that their nonce is
    too low: the transaction is kept, its receipt lands it, and the row is
    sent once."""
    chain = Chain()
    outputs = [output(0)]
    node, ledger = node_on(agent, monkeypatch, chain, outputs=outputs)
    tick(node)
    chain.answer_lost = True
    outputs.append(output(1))
    tick(node)
    assert chain.answers[-1] == NONCE_LOW
    assert [kept.label for kept in ledger.kept] == ["output row 1 (ok)"]
    tick(node, 3)
    assert chain.request_rows == [STARTED, WALLET_ROW, row(0), row(1)]
    assert nonces_of(chain, row(1)) == [2]
    assert ledger.kept == [] and ledger.rows_landed == [0, 1] and ledger.spent == 3 * ROW_COST


def two_replicas_on_row_1(agent, monkeypatch, lag):
    """(chain, node, ledger, nonce): halted_on_row_1 with the head moved
    `lag` + 5 blocks before the halt, the replica `lag` blocks behind, and
    row 1 landed in the block after the halt."""
    chain = Chain()
    outputs = [output(0)]
    node, ledger = node_on(agent, monkeypatch, chain, outputs=outputs)
    tick(node)
    chain.head += lag + 5
    chain.halted = True
    outputs.append(output(1))
    tick(node)
    assert [kept.label for kept in ledger.kept] == ["output row 1 (ok)"]
    nonce = chain.handed[-1]["nonce"]
    chain.lag = lag
    chain.resume()
    assert chain.count == nonce + 1
    return chain, node, ledger, nonce


def test_a_replica_behind_the_chain_decides_nothing_and_the_row_lands_once(agent, monkeypatch):
    """Two replicas, one 12 blocks behind, row 1 landed 10 blocks ago: the
    lagging one answers the receipt, the rows and the first read of the
    head, the other the count and every later head. The first judgement
    reads the count at the lagging head (not above the nonce: the same bytes
    again), the later ones read the rows at the chain's head from the
    replica that does not hold it (an error: nothing decided); once the rows
    come from the replica that holds that block, the row is landed. One row,
    one nonce."""
    chain, node, ledger, nonce = two_replicas_on_row_1(agent, monkeypatch, 12)
    chain.head += 10
    heads = []

    def pick(kind):
        if kind == "head":
            heads.append(kind)
            return len(heads) == 1
        return kind in ("receipt", "rows")
    chain.pick = pick
    tick(node, 12, pause=0.005)
    assert nonces_of(chain, row(1)) == [nonce] and len(ledger.kept) == 1
    assert chain.request_rows.count(row(1)) == 1
    chain.pick = lambda kind: kind == "receipt"
    tick(node)
    assert ledger.kept == [] and ledger.rows_landed == [0, 1] and node._session_state["proof_next"] == 2
    tick(node, 3)
    assert chain.request_rows.count(row(1)) == 1 and nonces_of(chain, row(1)) == [nonce]
    assert ledger.spent == 3 * ROW_COST


@pytest.mark.parametrize("lag", [12, 54])
def test_two_replicas_answering_each_call_at_random_land_the_row_once(agent, monkeypatch, lag):
    """Each call answered by either replica at random (seeds 0 to 149), a
    block every five ticks: in every run row 1 stands once on the request,
    and once every call comes from the chain's head the row is settled."""
    import logging
    logging.disable(logging.CRITICAL)
    copies = Counter()
    try:
        for seed in range(150):
            rng = random.Random(seed)
            chain, node, ledger, nonce = two_replicas_on_row_1(agent, monkeypatch, lag)
            chain.pick = lambda kind: rng.random() < 0.5
            for n in range(60):
                tick(node)
                if n % 5 == 4:
                    chain.head += 1
            copies[chain.request_rows.count(row(1))] += 1
            chain.pick = None
            tick(node)
            assert ledger.kept == [] and chain.request_rows.count(row(1)) == 1, seed
    finally:
        logging.disable(logging.NOTSET)
    assert copies == {1: 150}


def test_a_nonce_another_send_took_sends_the_row_again_with_a_new_nonce_at_the_next_tick(agent, monkeypatch):
    """Row 1's transaction leaves the pool and another transaction of the
    wallet takes its nonce: at the next tick the count at the head is above
    the nonce and the rows there hold no row 1, and the row is sent once
    more, with the next nonce."""
    chain, node, ledger, outputs, nonce = halted_on_row_1(agent, monkeypatch)
    del chain.pool[nonce]
    chain.halted = False
    chain.other_send()
    tick(node)
    assert nonces_of(chain, row(1)) == [nonce, nonce + 1]
    assert chain.request_rows.count(row(1)) == 1
    assert ledger.kept == [] and ledger.rows_landed == [0, 1]
    assert ledger.spent == 3 * ROW_COST


def test_an_rpc_that_refuses_every_read_at_a_block_keeps_the_row_and_judges_nothing(agent, monkeypatch, caplog):
    """The nonce of row 1 taken by another send, and an RPC that answers no
    read at a named block: nothing is judged from the latest block, the row
    stays kept through blocks and ticks, and the minute's line names the
    failed read; once the RPC answers the reads at a block, it is lost and
    sent again once."""
    chain, node, ledger, outputs, nonce = halted_on_row_1(agent, monkeypatch, log_seconds=0.02)
    chain.blocks_refused = True
    del chain.pool[nonce]
    chain.halted = False
    chain.other_send()
    for _ in range(3 * LAG):
        tick(node, pause=0.005)
        chain.head += 1
    assert nonces_of(chain, row(1)) == [nonce] and len(ledger.kept) == 1
    assert any("is kept" in r.getMessage() and "a read failed" in r.getMessage() and "missing trie node" in
               r.getMessage() for r in caplog.records)
    chain.blocks_refused = False
    tick(node)
    assert nonces_of(chain, row(1)) == [nonce, nonce + 1] and chain.request_rows.count(row(1)) == 1


def test_a_reverted_row_is_sent_again_with_a_new_nonce(agent, monkeypatch):
    """A row whose transaction reverts within the wait is sent again at the
    next tick with a new nonce; a kept row whose receipt has status 0 is
    forgotten and sent again with a new nonce at the tick that reads it."""
    chain = Chain()
    outputs = [output(0)]
    node, ledger = node_on(agent, monkeypatch, chain, outputs=outputs)
    chain.revert_rows = {row(0)}
    tick(node)
    assert chain.request_rows == [STARTED, WALLET_ROW] and ledger.kept == []
    tick(node)
    assert chain.request_rows == [STARTED, WALLET_ROW, row(0)]
    assert nonces_of(chain, row(0)) == [1, 2]
    chain.halted = True
    outputs.append(output(1))
    tick(node)
    assert len(ledger.kept) == 1
    chain.revert_rows = {row(1)}
    chain.resume()
    tick(node)
    assert ledger.kept == [] and chain.request_rows.count(row(1)) == 1
    assert nonces_of(chain, row(1)) == [3, 4]
    assert ledger.spent == 3 * ROW_COST


def test_a_row_refused_for_want_of_funds_is_held_and_not_kept(agent, monkeypatch, caplog):
    """The RPC's refusal for the wallet's balance holds the row: nothing is
    kept, one ERROR line, the row sent once the wallet pays."""
    chain = Chain()
    node, ledger = node_on(agent, monkeypatch, chain, outputs=[output(0)])
    chain.refuse = FUNDS
    tick(node, 3)
    assert ledger.kept == [] and chain.request_rows == [STARTED]
    assert len([r for r in caplog.records if r.levelname == "ERROR" and "cannot pay" in r.getMessage()]) == 1
    chain.refuse = None
    tick(node)
    assert chain.request_rows == [STARTED, WALLET_ROW, row(0)]


def test_rows_staged_while_one_is_kept_wait_and_then_go_as_one_batch_without_it(agent, monkeypatch):
    chain, node, ledger, outputs, nonce = halted_on_row_1(agent, monkeypatch)
    outputs.extend([output(2), output(3)])
    handed = len(chain.handed)
    tick(node, 10, pause=0.005)
    assert all(transaction["rows"] == [list(row(1))] for transaction in chain.handed[handed:])
    chain.resume()
    tick(node)
    assert chain.handed[-1]["rows"] == [list(row(2)), list(row(3))]
    assert chain.handed[-1]["nonce"] == nonce + 1
    assert chain.request_rows == [STARTED, WALLET_ROW, row(0), row(1), row(2), row(3)]
    assert ledger.rows_landed == [0, 1, 2, 3] and node._session_state["proof_next"] == 4


def test_a_batch_whose_receipt_does_not_come_is_kept_whole_and_never_sent_as_single_rows(agent, monkeypatch):
    chain = Chain()
    outputs = [output(0)]
    node, ledger = node_on(agent, monkeypatch, chain, outputs=outputs)
    tick(node)
    chain.halted = True
    outputs.extend([output(1), output(2)])
    handed = len(chain.handed)
    tick(node, 20, pause=0.005)
    assert all(transaction["rows"] == [list(row(1)), list(row(2))] for transaction in chain.handed[handed:])
    assert [kept.label for kept in ledger.kept] == ["output rows 1 to 2"]
    chain.resume()
    tick(node, 3)
    assert chain.request_rows == [STARTED, WALLET_ROW, row(0), row(1), row(2)]
    assert ledger.rows_landed == [0, 1, 2] and ledger.kept == []
    assert ledger.spent == 3 * ROW_COST


def test_the_task_wallet_row_is_kept_and_lands_once_and_holds_the_session_meanwhile(agent, monkeypatch):
    chain = Chain()
    node, ledger = node_on(agent, monkeypatch, chain, outputs=[output(0)])
    chain.halted = True
    tick(node)
    reads = chain.do_request_reads
    tick(node, 20, pause=0.005)
    labels = [kept.label for kept in ledger.kept]
    assert {tuple(t["rows"][0]) for t in chain.handed} == {WALLET_ROW}
    assert len({t["nonce"] for t in chain.handed}) == 1
    assert chain.do_request_reads == reads == 0
    chain.resume()
    tick(node)
    assert chain.request_rows == [STARTED, WALLET_ROW, row(0)]
    assert node._session_state["wallet_sent"] is True
    assert chain.do_request_reads == 1
    assert labels == ["the task wallet attestation"]


def test_the_rows_the_dp_request_holds_when_the_order_is_taken_up_are_not_sent_again(agent, monkeypatch, caplog):
    """A run of the order after a restart of the agent: its DP request holds
    the task wallet's row and output row 0, read at the session state's
    first tick; neither is sent, row 0's commit names are recorded, and row
    1 goes."""
    chain = Chain()
    chain.request_rows = [STARTED, WALLET_ROW, row(0)]
    chain.count = 2
    node, ledger = node_on(agent, monkeypatch, chain, outputs=[output(0, ["session.commit.0.k.0.json"]), output(1)])
    tick(node)
    assert chain.request_rows == [STARTED, WALLET_ROW, row(0), row(1)]
    assert [t["rows"] for t in chain.handed] == [[list(row(1))]]
    assert ledger.rows_landed == [0, 1] and ledger.commits_by_row[0] == ["session.commit.0.k.0.json"]
    assert node._session_state["wallet_sent"] is True and node._session_state["proof_next"] == 2


def test_a_send_that_fails_after_its_bytes_left_is_kept_and_lands_once(agent, monkeypatch):
    """The RPC takes the transaction and the connection ends before its
    answer: the outcome is not known, the transaction is kept and lands
    once."""
    chain = Chain()
    node, ledger = node_on(agent, monkeypatch, chain, outputs=[output(0)])
    chain.halted = True
    chain.take_then_fail = True
    tick(node)
    chain.take_then_fail = False
    kept = len(ledger.kept)
    tick(node, 10, pause=0.005)
    chain.resume()
    tick(node, 2)
    assert chain.request_rows == [STARTED, WALLET_ROW, row(0)]
    assert nonces_of(chain, WALLET_ROW) == [0]
    assert kept == 1 and chain.timeouts == [RECEIPT_WAIT]


ENCLAVE = "0x" + "ab" * 20
KEY_K = bytes.fromhex("2c0e8db8fb1343f0" + "00" * 24)
KEY_L = bytes.fromhex("aaaaaaaaaaaaaaaa" + "11" * 24)


def commit(key, relay_nonce, version):
    """(name, the staged authorization) of a commit of ENCLAVE's `key` at
    relay nonce `relay_nonce` from version `version`."""
    name = f"esr.commit.{key.hex()[:16]}.{relay_nonce}.json"
    record = {"enclave": ENCLAVE, "keyHash": "0x" + key.hex(), "cid": f"bafkreistate{key.hex()[:4]}{relay_nonce}",
              "expectedVersion": version, "relayNonce": relay_nonce, "nonce": 0, "signature": "0x" + "11" * 65}
    return name, json.dumps(record).encode()


def test_a_commit_whose_receipt_does_not_come_is_kept_its_key_waits_and_another_key_goes_on(agent, monkeypatch):
    """A commit of key K is kept through a halt: K's later commit is
    neither skipped nor sent while it is kept, key L's goes on with the next
    nonce, no commit is sent twice, and once they land the ledger's charge
    is each receipt's, once."""
    chain = Chain()
    objects = {}
    node, ledger = node_on(agent, monkeypatch, chain, objects=objects)
    chain.halted = True
    k0, k1, l0 = commit(KEY_K, 0, 0), commit(KEY_K, 1, 1), commit(KEY_L, 0, 0)
    objects[k0[0]] = k0[1]
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    assert ledger.relayed == []
    assert [kept.names for kept in ledger.kept] == [[k0[0]]]
    objects[k1[0]], objects[l0[0]] = k1[1], l0[1]
    for _ in range(10):
        node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
        time.sleep(0.005)
    assert ledger.relayed == []
    assert not any(c[1] == KEY_K.hex() and c[4] == 1 for t in chain.handed for c in t["commits"])
    assert [kept.names for kept in ledger.kept] == [[k0[0]], [l0[0]]]
    assert [kept.nonce for kept in ledger.kept] == [0, 1]
    chain.resume()
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    assert ledger.relayed == [k0[0], l0[0], k1[0]] and ledger.kept == []
    assert chain.versions == {(ENCLAVE, KEY_K.hex()): 2, (ENCLAVE, KEY_L.hex()): 1}
    sent = Counter((c[1], c[4], t["nonce"]) for t in chain.handed for c in t["commits"])
    assert sorted({(key, relay_nonce) for key, relay_nonce, _ in sent}) == sorted(
        [(KEY_K.hex(), 0), (KEY_K.hex(), 1), (KEY_L.hex(), 0)])
    assert len({nonce for _, _, nonce in sent}) == 3
    assert ledger.spent == 3 * (COMMIT_GAS - 1000) * PRICE and ledger.estimates == {}


def test_a_kept_commit_whose_count_moved_lands_by_the_registrys_state_at_the_block(agent, monkeypatch):
    """An RPC that gives no receipt: the registry's state at the head shows
    the commit's version and CID, and the commit lands with no log read;
    its estimate stands in the counter, charged once."""
    chain = Chain()
    name, body = commit(KEY_K, 0, 0)
    node, ledger = node_on(agent, monkeypatch, chain, objects={name: body})
    chain.halted = True
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    chain.receipts_hidden = True
    chain.resume()
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    assert ledger.relayed == [name] and ledger.kept == [] and chain.log_reads == 0
    assert ledger.spent == COMMIT_GAS * PRICE and ledger.estimates == {name: COMMIT_GAS * PRICE}
    assert len({t["nonce"] for t in chain.handed}) == 1


def test_a_landed_commit_read_through_two_replicas_is_neither_sent_again_nor_skipped(agent, monkeypatch):
    """K0 lands while a replica 12 blocks behind answers its receipt, the
    registry's state and logs, and the first read of the head: no read
    decides it until the state comes from the replica that holds the block.
    K0 is handed once, and K1 goes after it."""
    chain = Chain()
    objects = {}
    node, ledger = node_on(agent, monkeypatch, chain, objects=objects)
    chain.head += 20
    k0, k1 = commit(KEY_K, 0, 0), commit(KEY_K, 1, 1)
    chain.halted = True
    objects[k0[0]] = k0[1]
    relay = node._EtnyPoXNode__relay_esr_commits
    relay("bucket", ORDER)
    assert [kept.names for kept in ledger.kept] == [[k0[0]]]
    chain.resume()
    chain.head += 10
    chain.lag = 12
    objects[k1[0]] = k1[1]
    heads = []

    def pick(kind):
        if kind == "head":
            heads.append(kind)
            return len(heads) == 1
        return kind in ("receipt", "state", "logs")
    chain.pick = pick
    for _ in range(6):
        relay("bucket", ORDER)
        time.sleep(0.005)
    assert ledger.relayed == [] and [kept.names for kept in ledger.kept] == [[k0[0]]]
    chain.pick = lambda kind: kind in ("receipt", "logs")
    relay("bucket", ORDER)
    relay("bucket", ORDER)
    assert ledger.relayed == [k0[0], k1[0]] and ledger.kept == []
    assert chain.versions == {(ENCLAVE, KEY_K.hex()): 2}
    assert {t["nonce"] for t in chain.handed if any(c[4] == 0 for c in t.get("commits", []))} == {0}
    assert [c[4] for t in chain.handed for c in t.get("commits", []) if c[4] == 1] == [1]


def kept_commit_whose_nonce_another_send_took(agent, monkeypatch, foreign=False):
    """(chain, node, ledger, name): a commit of key K handed through a halt
    and kept at nonce 0, dropped from the pool, and the nonce taken by
    another transaction of the wallet; where `foreign`, another order's
    commit of K took version 1 with another CID first."""
    chain = Chain()
    name, body = commit(KEY_K, 0, 0)
    node, ledger = node_on(agent, monkeypatch, chain, objects={name: body})
    chain.halted = True
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    del chain.pool[0]
    if foreign:
        assert chain.commits_apply([[ENCLAVE, KEY_K.hex(), "bafkreiother", 0, 0, 0]])
    chain.halted = False
    chain.other_send()
    return chain, node, ledger, name


def test_a_kept_commit_whose_nonce_another_send_took_is_relayed_again_at_the_next_tick(agent, monkeypatch):
    """The registry's version of K at the head is not above the commit's
    expectedVersion: it is lost, and relayed again with the next nonce at
    the same tick."""
    chain, node, ledger, name = kept_commit_whose_nonce_another_send_took(agent, monkeypatch)
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    assert ledger.relayed == [name] and ledger.kept == []
    assert sorted({t["nonce"] for t in chain.handed if "commits" in t}) == [0, 1]
    assert chain.versions == {(ENCLAVE, KEY_K.hex()): 1}


def test_another_orders_commit_of_the_key_at_its_version_is_no_landing_of_the_kept_commit(agent, monkeypatch):
    """The registry's version 1 of K names another CID: the kept commit is
    looked for in the logs, and is lost once the head stands
    RPC_REPLICA_LAG_BLOCKS above the block at which the count was first read
    above its nonce, not relayed; its estimate then fails and it is tried
    again at the next tick, never skipped."""
    chain, node, ledger, name = kept_commit_whose_nonce_another_send_took(agent, monkeypatch, foreign=True)
    assert agent.RPC_REPLICA_LAG_BLOCKS == LAG
    for _ in range(LAG):
        node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
        assert ledger.relayed == [] and {t["nonce"] for t in chain.handed if "commits" in t} == {0}
        assert len(ledger.kept) == 1
        chain.head += 1
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    assert ledger.relayed == [] and ledger.kept == [] and chain.log_reads >= LAG
    assert {t["nonce"] for t in chain.handed if "commits" in t} == {0}


def test_the_log_of_a_halt_of_30_minutes_is_one_warning_a_line_a_minute_and_one_settled_line(agent, monkeypatch,
                                                                                             caplog):
    """KEPT_LOG_SECONDS set to 0.05 s, the halt 30 of them: the row is logged
    once at WARNING when its receipt does not come, at most once each
    interval while it is waited for, and once when it lands; no ERROR line
    and no line a tick."""
    interval = 0.05
    chain, node, ledger, outputs, nonce = halted_on_row_1(agent, monkeypatch, log_seconds=interval)
    end = time.monotonic() + 30 * interval
    ticks = 0
    while time.monotonic() < end:
        tick(node)
        ticks += 1
        time.sleep(0.005)
    chain.resume()
    tick(node)
    lines = [(r.levelname, r.getMessage()) for r in caplog.records if "output row 1" in r.getMessage()]
    assert [level for level, _ in lines].count("ERROR") == 0
    assert [level for level, _ in lines].count("WARNING") == 1
    waits = [text for level, text in lines if level == "INFO" and "is kept" in text]
    landed = [text for level, text in lines if level == "INFO" and "landed" in text]
    assert 15 <= len(waits) <= 30 and len(landed) == 1
    assert len(lines) <= 32 < ticks


def test_a_first_read_of_the_requests_rows_that_fails_is_said_at_warning_at_most_once_an_interval(agent, monkeypatch,
                                                                                                    caplog):
    """The DP request's count reverts at every read, 0.4 s of ticks with
    KEPT_LOG_SECONDS 0.1 s: nothing is sent, the failure is said at WARNING
    at the first tick and at most once each interval after it."""
    chain = Chain()
    node, ledger = node_on(agent, monkeypatch, chain, outputs=[output(0)], log_seconds=0.1)
    pox = chain.pox()

    def reverts(request):
        raise ContractLogicError("execution reverted")

    def caller(**kwargs):
        inner = pox.caller(**kwargs)
        inner._getMetadataCountForDPRequest = reverts
        return inner
    node._EtnyPoXNode__etny = SimpleNamespace(caller=caller, functions=pox.functions)
    end = time.monotonic() + 0.4
    ticks = 0
    while time.monotonic() < end:
        tick(node, pause=0.005)
        ticks += 1
    lines = [r for r in caplog.records if "were not read" in r.getMessage() and r.levelno >= 30]
    assert chain.handed == [] and ticks > 10
    assert lines and lines[0].levelname == "WARNING" and len(lines) <= 5


def test_a_row_refused_while_another_transaction_holds_the_nonce_is_said_once_a_label_and_interval(agent, monkeypatch,
                                                                                                     caplog):
    """A halt with another transaction of the wallet in the pool at its
    nonce: the task wallet's row is refused ("another transaction with same
    nonce") at each of 20 ticks and said at ERROR once."""
    chain = Chain()
    node, ledger = node_on(agent, monkeypatch, chain, outputs=[output(0)])
    chain.halted = True
    chain.pool[0] = json.dumps({"nonce": 0, "rows": [list(STARTED)]}).encode()
    tick(node, 20)
    assert chain.answers == [SAME_NONCE] * 20 and ledger.kept == []
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1 and "the task wallet attestation" in errors[0].getMessage()


# The wait of the result's send while another transaction of the wallet holds
# its nonce (RESULT_NONCE_WAIT_SECONDS), and how long the chain makes no
# block in the tests of it: more than RESULT_SEND_ATTEMPTS refusals fit in it.
NONCE_WAIT = 0.01
HALT = 0.6


def result_node(agent, monkeypatch, chain, tmp_path, **kwargs):
    """node_on with what add_result_to_order reads: the order's ledger, no
    started row pending or held, a DP request cache, the order's folder under
    `tmp_path`; RESULT_NONCE_WAIT_SECONDS NONCE_WAIT and
    RESULT_SEND_RETRY_SECONDS 1 ms."""
    node, ledger = node_on(agent, monkeypatch, chain, **kwargs)
    node._order_ledger = ledger
    node._EtnyPoXNode__started_row_pending = None
    node._EtnyPoXNode__started_row_held = None
    node._EtnyPoXNode__dprequest = DP_REQ
    node.dpreq_cache = SimpleNamespace(add=lambda request: None)
    node.order_path = lambda order_id, name: str(tmp_path / str(order_id) / name)
    node._EtnyPoXNode__record_gas = lambda *args: None
    node._EtnyPoXNode__order_handover = None
    node._result_ceiling_logged = 0
    monkeypatch.setattr(agent, "RESULT_NONCE_WAIT_SECONDS", NONCE_WAIT)
    monkeypatch.setattr(agent, "RESULT_SEND_RETRY_SECONDS", 0.001)
    return node, ledger


def on_eip1559(node, chain):
    """The node on an EIP-1559 chain of base fee 30 gwei, its fee 1.1 x the
    base fee and a tip of 32 gwei, at most 500 gwei (the fee
    get_transaction_build and __esr_fee give)."""
    chain.base_fee = Web3.to_wei(30, "gwei")
    config = node._EtnyPoXNode__network_config
    config.eip1559, config.max_priority_fee_per_gas, config.max_fee_per_gas = True, 32, 500


def test_the_result_waits_while_a_kept_row_holds_its_nonce_and_is_sent_once_blocks_come(agent, monkeypatch, tmp_path,
                                                                                         caplog):
    """The task wallet's row is kept through a halt and holds the wallet's
    next nonce; the result's sends are refused ("another transaction with
    same nonce") more times than RESULT_SEND_ATTEMPTS, none counted, the kept
    row settled at each wait. Once the chain makes blocks the row lands, the
    result is built with the next nonce and stands once. The wait is said at
    WARNING once, and at most once each KEPT_LOG_SECONDS after it."""
    chain = Chain()
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path, log_seconds=0.2)
    chain.halted = True
    tick(node)
    assert [kept.label for kept in ledger.kept] == ["the task wallet attestation"]
    chain.resume_at = time.monotonic() + HALT
    begun = time.monotonic()
    assert node.add_result_to_order(ORDER, "the result", until=time.time() + 60) is True
    assert time.monotonic() - begun >= HALT
    assert chain.results == [(ORDER, "the result")] and chain.request_rows == [STARTED, WALLET_ROW]
    assert ledger.kept == [] and node._session_state["wallet_sent"] is True
    assert chain.answers.count(SAME_NONCE) > agent.RESULT_SEND_ATTEMPTS
    assert {t["nonce"] for t in chain.handed if "result" in t} == {0, 1}
    lines = [r.levelname for r in caplog.records if "holds its nonce, an earlier send" in r.getMessage()]
    assert lines[0] == "WARNING" and set(lines[1:]) <= {"INFO"} and len(lines) <= 1 + HALT / 0.2 + 1


def test_the_started_row_that_holds_the_results_nonce_is_settled_and_the_result_sent_once(agent, monkeypatch,
                                                                                          tmp_path):
    """A plain order: its started row is handed during a halt and not
    confirmed within its wait, the three sends of it again find the pool
    holding it, and it holds the result's nonce. Once blocks come, the
    result's wait reads its receipt and records the row
    (orders/<id>/started_row), and the result is sent once with the next
    nonce."""
    chain = Chain()
    chain.request_rows = []
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path, objects={})
    node._EtnyPoXNode__pox_is_20 = False
    chain.halted = True
    node._EtnyPoXNode__send_order_started(ORDER)
    chain.resume_at = time.monotonic() + HALT
    assert node.add_result_to_order(ORDER, "the result", until=time.time() + 60) is True
    started = [value for key, value in chain.request_rows if key == "etny-st"]
    assert len(started) == 1 and (tmp_path / str(ORDER) / "started_row").read_text() == started[0]
    assert chain.results == [(ORDER, "the result")]
    assert {t["nonce"] for t in chain.handed if "rows" in t} == {0}
    assert {t["nonce"] for t in chain.handed if "result" in t} == {0, 1} and chain.answers.count(SAME_NONCE) > \
        agent.RESULT_SEND_ATTEMPTS
    assert node._EtnyPoXNode__started_row_held is None


def test_a_refusal_for_a_held_nonce_past_the_grace_counts_as_a_failed_send(agent, monkeypatch, tmp_path):
    """RESULT_SEND_GRACE_SECONDS set to 0.3 s past the deadline: the
    refusals for a held nonce are not counted for 0.3 s, then counted, and
    the send ends with RESULT_SEND_ATTEMPTS failed sends, the last refusal
    raised."""
    chain = Chain()
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path)
    monkeypatch.setattr(agent, "RESULT_SEND_GRACE_SECONDS", 0.3)
    chain.halted = True
    tick(node)
    begun = time.monotonic()
    with pytest.raises(Web3RPCError, match="same nonce"):
        node.add_result_to_order(ORDER, "the result", until=time.time())
    assert 0.3 <= time.monotonic() - begun < 5
    assert chain.results == []


@pytest.mark.parametrize("until", ["an hour away", None])
def test_a_held_nonce_is_waited_for_at_most_result_nonce_held_seconds_from_its_first_refusal(agent, monkeypatch,
                                                                                            tmp_path, until):
    """RESULT_NONCE_HELD_SECONDS set to 0.3 s, the order's deadline an hour
    away or no deadline given, the halt 3 s: the refusals for a held nonce
    are not counted for 0.3 s from the first, then counted, the last
    raised before the halt ends."""
    chain = Chain()
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path)
    monkeypatch.setattr(agent, "RESULT_NONCE_HELD_SECONDS", 0.3, raising=False)
    chain.halted = True
    tick(node)
    chain.resume_at = time.monotonic() + 3
    begun = time.monotonic()
    with pytest.raises(Web3RPCError, match="same nonce"):
        node.add_result_to_order(ORDER, "the result", **({} if until is None else dict(until=time.time() + 3600)))
    assert 0.3 <= time.monotonic() - begun < 2 and chain.results == []


def test_a_holder_whose_fee_cap_falls_below_the_base_fee_is_waited_for_at_most_result_nonce_held_seconds(
        agent, monkeypatch, tmp_path, caplog):
    """EIP-1559: the started row is handed at a base fee of 30 gwei (its cap
    65 gwei); the base fee rises to 90 gwei and the row is not mined. The
    result is refused ("another transaction with same nonce") and waited
    for RESULT_NONCE_HELD_SECONDS (0.3 s), then the refusals count and the
    last is raised; the deadline would have let the wait go on for 3 s. The
    wait is said at WARNING once; each refused send at INFO."""
    chain = Chain()
    chain.request_rows = []
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path, objects={})
    node._EtnyPoXNode__pox_is_20 = False
    on_eip1559(node, chain)
    monkeypatch.setattr(agent, "RESULT_NONCE_HELD_SECONDS", 0.3, raising=False)
    chain.halted = True
    node._EtnyPoXNode__send_order_started(ORDER)
    chain.base_fee = Web3.to_wei(90, "gwei")
    chain.resume()
    begun = time.monotonic()
    with pytest.raises(Web3RPCError, match="same nonce"):
        node.add_result_to_order(ORDER, "the result", until=time.time() - 3600 + 3)
    assert 0.3 <= time.monotonic() - begun < 2
    assert chain.results == [] and chain.request_rows == [] and 0 in chain.pool
    waits = [r.levelname for r in caplog.records if "holds its nonce, an earlier send" in r.getMessage()]
    assert waits[:1] == ["WARNING"] and "WARNING" not in waits[1:]
    assert not [r for r in caplog.records if r.levelname == "ERROR" and "Error sending Transaction" in r.getMessage()]


def test_a_started_row_the_pool_drops_during_the_wait_leaves_the_nonce_to_the_result(agent, monkeypatch, tmp_path):
    """As above, the deadline 2 s away: 0.2 s into the wait the pool drops
    the started row. It is not handed again; the result takes the nonce at
    the next build and lands once."""
    chain = Chain()
    chain.request_rows = []
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path, objects={})
    node._EtnyPoXNode__pox_is_20 = False
    on_eip1559(node, chain)
    chain.halted = True
    node._EtnyPoXNode__send_order_started(ORDER)
    chain.base_fee = Web3.to_wei(90, "gwei")
    chain.resume()
    rows_handed = []

    def drop():
        chain.pool.pop(0, None)
        rows_handed.append(len([t for t in chain.handed if "rows" in t]))
    chain.events = [(time.monotonic() + 0.2, drop)]
    assert node.add_result_to_order(ORDER, "the result", until=time.time() - 3600 + 2) is True
    assert chain.results == [(ORDER, "the result")] and chain.request_rows == []
    assert rows_handed == [len([t for t in chain.handed if "rows" in t])]


def test_an_error_while_the_wait_settles_is_said_and_the_result_is_sent(agent, monkeypatch, tmp_path, caplog):
    """The task wallet's row is kept through a halt and lands during the
    result's wait, and the ledger's file cannot be written: the error is
    said at WARNING, and the result is built again and lands."""
    chain = Chain()
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path)
    chain.halted = True
    tick(node)

    def full():
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(ledger, "_write", full)
    chain.resume_at = time.monotonic() + 0.2
    assert node.add_result_to_order(ORDER, "the result", until=time.time() + 60) is True
    assert chain.results == [(ORDER, "the result")]
    assert [r.levelname for r in caplog.records if "was not settled during the result's wait" in r.getMessage()] \
        == ["WARNING"]


def held_by_a_kept_row(agent, monkeypatch, tmp_path):
    """(chain, node, ledger): the task wallet's row kept through a halt that
    ends 0.2 s later, holding nonce 0."""
    chain = Chain()
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path)
    chain.halted = True
    tick(node)
    chain.resume_at = time.monotonic() + 0.2
    return chain, node, ledger


@pytest.mark.parametrize("held, status", [("another order's", 1), ("this order's", 0)])
def test_a_started_row_of_another_order_or_one_that_reverted_is_not_recorded(agent, monkeypatch, tmp_path, held,
                                                                             status):
    """The started row held is another order's (mined with status 1) or this
    order's (mined with status 0): the wait records no started row for
    this order; a reverted one is forgotten, another order's stays held."""
    chain, node, ledger = held_by_a_kept_row(agent, monkeypatch, tmp_path)
    owner = ORDER + 1 if held == "another order's" else ORDER
    raw = json.dumps({"nonce": 99, "rows": [["etny-st", f"v1:{owner}:5000"]]}).encode()
    chain.mined[Web3.to_hex(Web3.keccak(raw))] = AttributeDict(
        {"status": status, "blockNumber": 90, "gasUsed": GAS, "effectiveGasPrice": PRICE})
    node._EtnyPoXNode__started_row_held = (owner, raw, f"v1:{owner}:5000")
    assert node.add_result_to_order(ORDER, "the result", until=time.time() + 60) is True
    assert not (tmp_path / str(ORDER) / "started_row").exists()
    assert node._EtnyPoXNode__started_row_held == (None if owner == ORDER else (owner, raw, f"v1:{owner}:5000"))


def test_a_started_row_sent_by_its_second_road_is_held_and_recorded_once_it_lands(agent, monkeypatch, tmp_path):
    """The first send of the started row fails before its bytes leave
    (__send_order_started); __broadcast_order_started sends it during a
    halt and its receipt does not come. It holds the result's nonce; once
    the halt ends the wait reads its receipt and records the row, and the
    result lands with the next nonce."""
    chain = Chain()
    chain.request_rows = []
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path, objects={})
    node._EtnyPoXNode__pox_is_20 = False
    real = node._EtnyPoXNode__started_row_transaction
    calls = []

    def first_fails(order_id):
        calls.append(order_id)
        if len(calls) == 1:
            raise ContractLogicError("execution reverted")
        return real(order_id)
    node._EtnyPoXNode__started_row_transaction = first_fails
    chain.halted = True
    node._EtnyPoXNode__send_order_started(ORDER)
    chain.resume_at = time.monotonic() + 0.3
    assert node.add_result_to_order(ORDER, "the result", until=time.time() + 60) is True
    started = [value for key, value in chain.request_rows if key == "etny-st"]
    assert len(started) == 1 and (tmp_path / str(ORDER) / "started_row").read_text() == started[0]
    assert chain.results == [(ORDER, "the result")]


def test_a_kept_commit_that_holds_the_results_nonce_is_settled_in_the_wait(agent, monkeypatch, tmp_path):
    """A commit kept through a halt holds nonce 0; once the halt ends the
    wait settles it (marked relayed, charged once) and the result lands
    with the next nonce."""
    chain = Chain()
    name, body = commit(KEY_K, 0, 0)
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path, objects={name: body})
    chain.halted = True
    node._EtnyPoXNode__relay_esr_commits("bucket", ORDER)
    assert [kept.names for kept in ledger.kept] == [[name]]
    chain.resume_at = time.monotonic() + 0.2
    assert node.add_result_to_order(ORDER, "the result", until=time.time() + 60) is True
    assert ledger.relayed == [name] and ledger.kept == [] and chain.results == [(ORDER, "the result")]


def test_an_order_read_closed_after_a_wait_for_a_held_nonce_ends_the_send(agent, monkeypatch, tmp_path):
    chain = Chain()
    node, ledger = result_node(agent, monkeypatch, chain, tmp_path)
    chain.halted = True
    tick(node)
    chain.order_status = 2
    assert node.add_result_to_order(ORDER, "the result", until=time.time() + 60) is False
    assert len([t for t in chain.handed if "result" in t]) == 1


@pytest.mark.parametrize("message, held", [
    (SAME_NONCE, True), ("replacement transaction underpriced", True),
    ("Replacement transaction underpriced. A gasPrice/maxFeePerGas of at least 44000000000 is necessary to replace "
     "the existing transaction with nonce 0.", True),
    (ALREADY, False), (NONCE_LOW, False), (FUNDS, False), ("transaction underpriced", False)])
def test_a_refusal_for_another_transaction_at_the_nonce_is_told(message, held):
    assert utils.nonce_held(rpc_error(message)) is held


@pytest.mark.parametrize("message", [
    FUNDS, "insufficient funds for gas * price + value",
    "Transaction gas price is too low. It does not satisfy your node's minimal gas price (minimal: 2, got: 1). "
    "Try increasing the gas price.",
    SAME_NONCE, "transaction underpriced", "replacement transaction underpriced",
    "max fee per gas less than block base fee: address 0x1, maxFeePerGas: 1 baseFee: 2"])
def test_a_refusal_that_shows_the_transaction_was_not_taken_is_told(message):
    assert utils.transaction_refused(rpc_error(message))


@pytest.mark.parametrize("error", [
    rpc_error(ALREADY), rpc_error("already known"), rpc_error("request timed out"),
    rpc_error(NONCE_LOW), rpc_error("nonce too low: address 0x1, tx: 3 state: 4", -32000),
    rpc_error("Nonce too low. Expected nonce to be 3 but got 2.", -32000),
    requests.exceptions.ConnectionError("Connection aborted"), requests.exceptions.ReadTimeout("read timed out"),
    rpc_error("There are too many transactions in the queue. Your transaction was dropped due to limit."),
    TimeExhausted("Transaction 0x1 is not in the chain after 180 seconds")])
def test_an_answer_that_does_not_tell_is_no_refusal(error):
    assert not utils.transaction_refused(error)
