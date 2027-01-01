"""A chain as its RPC answers web3: Chain, a provider over the contracts at
their addresses, each under its ABI (the release's files under node/),
whose views answer what a test sets, ABI-encoded by the view's outputs, and
whose events are logs of blocks, ABI-encoded by the event. An answer is set
by the outputs' names, a struct by its fields' names; a callable answers
per call, of the call's arguments and its block. Revert(reason) and
CustomError(name, *arguments) answer a refusal as geth does.

The RPC can stand behind the chain: `lag` blocks behind its head, where an
eth_call or a header of a block above the RPC's head is answered "header
not found", and a query of logs past it answers none or, with
`logs_past_head` "error", "block cannot be found"; the logs alone can stand
`log_lag` blocks further behind, as a replica answering them apart from the
calls; with `silent` every request ends in a time-out and nothing is
answered; a query of logs over more than `log_range` blocks is refused; an
eth_call of a block of `pruned` is answered "missing trie node".
Every request is recorded in `requests` as (method, params).

The wallets' side, as OpenEthereum answers it: a signed transaction handed
with eth_sendRawTransaction enters the pool under its sender and nonce,
and bytes of a higher price replace the pool's at that nonce; with
`replace_step`, as geth's and Bor's pools answer it, only bytes whose every
fee field (gasPrice, or maxFeePerGas and maxPriorityFeePerGas) stands at
least a tenth above the pool's, else "replacement transaction
underpriced"; `mine` makes
blocks, each taking from the pool every sender's transactions from its
count on, in order of nonce, with the status `outcome(transaction)` gives
(1 unless a test sets it); a wallet's count at a block is the number of its
transactions mined at or below it; a receipt is answered once its block is
at or below the RPC's head, with the logs a test gives it, and a test can
follow each transaction included (`included`); with `fee_floor` a block takes
no transaction whose price (maxFeePerGas, or gasPrice) is below the block's
baseFeePerGas, nor the sender's later ones. `estimates` of a contract answer
eth_estimateGas by the function's name: a figure, Revert, CustomError or a
callable of the arguments giving one. While a callable of an eth_call's
answer or of an estimate runs, `sender` is the request's `from` in lower
case (None for none)."""
import json
from pathlib import Path

import requests
from eth_abi import decode, encode
from eth_account import Account
from eth_account._utils.legacy_transactions import Transaction
from eth_account.typed_transactions import TypedTransaction
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple
from hexbytes import HexBytes
from web3 import Web3
from web3.providers.base import BaseProvider

import config

ZERO_HASH = "0x" + "00" * 32
# The ABI files of the release by what they are.
ABIS = {"pox": config.abi_filepath, "matching": config.matching_abi_filepath, "broker": config.broker_abi_filepath,
        "reader": config.reader_abi_filepath, "pricing": config.pricing_abi_filepath,
        "approvals": config.approvals_abi_filepath, "registry": config.image_registry_abi_filepath,
        "esr": config.esr_abi_filepath}


def abi_of(kind):
    """The parsed ABI file of `kind` (ABIS)."""
    return json.loads(Path(ABIS[kind]).read_text())


class Revert:
    """A refusal with the reason string `reason` (None: no data)."""

    def __init__(self, reason=None):
        self.reason = reason


class CustomError:
    """A refusal with the custom error `name` of the contract's ABI and its
    arguments."""

    def __init__(self, name, *arguments):
        self.name = name
        self.arguments = arguments


def signature(entry):
    return f"{entry['name']}({','.join(collapse_if_tuple(i) for i in entry.get('inputs', []))})"


def _value(output, value):
    """`value` in the form eth_abi encodes for `output`: a struct given by
    its fields' names as the tuple of its components, each in turn."""
    kind = output["type"]
    if kind.startswith("tuple"):
        if kind.endswith("[]"):
            return [_value(dict(output, type=kind[:-2]), v) for v in value]
        if isinstance(value, dict):
            return tuple(_value(c, value[c["name"]]) for c in output["components"])
        return tuple(_value(c, v) for c, v in zip(output["components"], value))
    if kind == "address":
        return Web3.to_checksum_address(value)
    return value


class Contract:
    """A contract of the stand-in: its address, its ABI, its views'
    answers by name."""

    def __init__(self, address, abi):
        self.address = Web3.to_checksum_address(address)
        self.abi = abi
        self.answers = {}
        self.estimates = {}
        self.functions = {keccak(text=signature(e))[:4]: e for e in abi if e.get("type") == "function"}
        self.errors = {e["name"]: e for e in abi if e.get("type") == "error"}
        self.events = {e["name"]: e for e in abi if e.get("type") == "event"}


class Chain(BaseProvider):
    """The chain and its RPC; `head` the chain's newest block, block n's time
    `start_time + n * block_seconds` unless `times` names it."""

    def __init__(self, chain_id=8995, head=1000, block_seconds=5, start_time=1_800_000_000):
        super().__init__()
        self.chain_id = chain_id
        self.head = head
        self.block_seconds = block_seconds
        self.start_time = start_time
        self.times = {}
        self.header_fields = {}
        self.contracts = {}
        self.logs = []
        self.lag = 0
        self.log_lag = 0
        self.silent = False
        self.log_range = None
        self.logs_past_head = "none"
        self.requests = []
        self.pool = {}
        self.mined = []
        self.receipts = {}
        self.handed = []
        self.outcome = lambda transaction: 1
        self.refuse_sends = None
        # A transaction included in a block is given to `included`; a
        # receipt carries the logs `receipt_logs` holds by its hash, each as
        # emit gives it.
        self.included = lambda transaction: None
        self.receipt_logs = {}
        self.fee_floor = False
        self.replace_step = False
        self.sender = None
        # The blocks whose state the RPC holds no more: an eth_call of one
        # is answered "missing trie node".
        self.pruned = set()

    # ------------------------------------------------------- what a test sets

    def deploy(self, address, kind):
        """The Contract at `address` under the release's ABI of `kind`."""
        contract = Contract(address, abi_of(kind))
        self.contracts[contract.address.lower()] = contract
        return contract

    def answer(self, address, name, value):
        """View `name` of the contract at `address` answers `value`: by its
        outputs' names (a mapping) or in their order (a tuple or a list)
        where it has several, the value where it has one, a callable of
        (arguments, block) giving either, Revert or CustomError."""
        self.contracts[address.lower()].answers[name] = value

    def emit(self, address, event, block, transaction=None, **arguments):
        """A log of `event` of the contract at `address` in `block`, of the
        arguments by name, in the transaction of the hash `transaction`
        (None: one of its own); returns it. A string given as bytes is
        encoded as those bytes, whether they are UTF-8 or not."""
        contract = self.contracts[address.lower()]
        entry = contract.events[event]
        topics = ["0x" + keccak(text=signature(entry)).hex()]
        data_types, data_values = [], []
        for item in entry["inputs"]:
            value = _value(item, arguments[item["name"]])
            if item.get("indexed"):
                topics.append("0x" + encode([collapse_if_tuple(item)], [value]).hex())
            else:
                data_types.append("bytes" if isinstance(value, bytes) and item["type"] == "string"
                                  else collapse_if_tuple(item))
                data_values.append(value)
        self.logs.append({"address": contract.address, "topics": topics,
                          "data": "0x" + encode(data_types, data_values).hex(), "blockNumber": int(block),
                          "logIndex": len(self.logs),
                          "transactionHash": transaction or "0x" + keccak(len(self.logs).to_bytes(32, "big")).hex()})
        return self.logs[-1]

    def time_of(self, number):
        return self.times.get(number, self.start_time + number * self.block_seconds)

    def base_fee(self, number):
        """The baseFeePerGas of block `number`'s header, 0 for none."""
        fee = self._header(number).get("baseFeePerGas")
        return 0 if fee is None else int(fee, 16)

    def count(self, address, block=None):
        """The count of `address` at `block` (the chain's head when None)."""
        block = self.head if block is None else block
        return sum(1 for t in self.mined if t["from"] == address.lower() and t["block"] <= block)

    def mine(self, blocks=1, take=True, gas_used=None):
        """`blocks` new blocks; where `take`, each takes the pool's
        transactions every sender can run from its count on; `gas_used`
        sets each new block's gasUsed."""
        for _ in range(blocks):
            self.head += 1
            if gas_used is not None:
                self.header_fields[self.head] = dict(self.header_fields.get(self.head, {}), gasUsed=hex(gas_used))
            if not take:
                continue
            while True:
                runnable = [t for (sender, nonce), t in self.pool.items() if nonce == self.count(sender)
                            and not (self.fee_floor and t["price"] < self.base_fee(self.head))]
                if not runnable:
                    break
                for transaction in runnable:
                    self._include(transaction, self.outcome(transaction))

    def outside(self, address):
        """A transaction of `address` at its count, sent from elsewhere and
        mined in a new block."""
        self.head += 1
        nonce = self.count(address)
        self.pool.pop((address.lower(), nonce), None)
        self._include({"hash": "0x" + keccak(text=f"outside {address} {nonce}").hex(), "from": address.lower(),
                       "nonce": nonce, "to": None, "name": None, "data": "0x", "gas": 21000, "price": 0}, 1)

    def unmine(self, tx_hash):
        """Takes the mined transaction `tx_hash` and its receipt out of the
        chain (and of the pool)."""
        transaction = next(t for t in self.mined if t["hash"] == tx_hash)
        self.mined.remove(transaction)
        del self.receipts[tx_hash]

    def _include(self, transaction, status):
        transaction = dict(transaction, block=self.head, status=status)
        self.pool.pop((transaction["from"], transaction["nonce"]), None)
        self.mined.append(transaction)
        self.receipts[transaction["hash"]] = transaction
        self.included(transaction)

    @property
    def rpc_head(self):
        return self.head - self.lag

    # ------------------------------------------------------------ the RPC

    def make_request(self, method, params):
        self.requests.append((method, params))
        if self.silent:
            raise requests.exceptions.ReadTimeout("the RPC did not answer in time")
        if method == "eth_chainId":
            return self._result(hex(self.chain_id))
        if method == "eth_blockNumber":
            return self._result(hex(self.rpc_head))
        if method == "eth_getBlockByNumber":
            number = self._block(params[0])
            if number > self.rpc_head:
                return self._result(None)
            return self._result(self._header(number))
        if method == "eth_getCode":
            return self._result("0x6080" if str(params[0]).lower() in self.contracts else "0x")
        if method in ("eth_call", "eth_estimateGas"):
            self.sender = str(params[0]["from"]).lower() if params[0].get("from") else None
        if method == "eth_call":
            return self._call(params[0], self._block(params[1] if len(params) > 1 else "latest"))
        if method == "eth_getLogs":
            return self._get_logs(params[0])
        if method == "eth_getTransactionCount":
            number = self._block(params[1] if len(params) > 1 else "latest")
            if number > self.rpc_head:
                return self._error(-32000, "header not found")
            return self._result(hex(self.count(params[0], number)))
        if method == "eth_getTransactionReceipt":
            return self._result(self._receipt(params[0]))
        if method == "eth_sendRawTransaction":
            return self._send(params[0])
        if method == "eth_estimateGas":
            return self._estimate(params[0])
        raise AssertionError(f"the stand-in answers no {method}")

    def is_connected(self, show_traceback=False):
        return True

    # ------------------------------------------------------------- inside

    @staticmethod
    def _result(value):
        return {"jsonrpc": "2.0", "id": 1, "result": value}

    @staticmethod
    def _error(code, message, data=None):
        error = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        return {"jsonrpc": "2.0", "id": 1, "error": error}

    def _block(self, tag):
        if tag in ("latest", "safe", "finalized", "pending", None):
            return self.rpc_head
        if tag == "earliest":
            return 0
        return int(tag, 16) if isinstance(tag, str) else int(tag)

    def _header(self, number):
        header = {"number": hex(number), "hash": "0x" + keccak(number.to_bytes(32, "big")).hex(),
                  "parentHash": ZERO_HASH, "timestamp": hex(self.time_of(number)), "gasUsed": hex(1_000_000),
                  "gasLimit": hex(10_000_000), "miner": "0x" + "00" * 20, "extraData": "0x", "transactions": [],
                  "uncles": [], "difficulty": "0x0", "logsBloom": "0x" + "00" * 256}
        header.update(self.header_fields.get(number, self.header_fields.get("all", {})))
        return header

    def _call(self, transaction, block):
        if block > self.rpc_head:
            return self._error(-32000, "header not found")
        if block in self.pruned:
            return self._error(-32000, f"missing trie node (block {block} is pruned)")
        contract = self.contracts.get(str(transaction.get("to", "")).lower())
        if contract is None:
            return self._result("0x")
        data = bytes.fromhex(transaction["data"][2:])
        entry = contract.functions.get(data[:4])
        if entry is None or entry["name"] not in contract.answers:
            return self._error(3, "execution reverted", "0x")
        arguments = decode([collapse_if_tuple(i) for i in entry["inputs"]], data[4:])
        answer = contract.answers[entry["name"]]
        if callable(answer):
            answer = answer(arguments, block)
        if isinstance(answer, Revert):
            if answer.reason is None:
                return self._error(3, "execution reverted", "0x")
            reason = "0x08c379a0" + encode(["string"], [answer.reason]).hex()
            return self._error(3, f"execution reverted: {answer.reason}", reason)
        if isinstance(answer, CustomError):
            error = contract.errors[answer.name]
            data = keccak(text=signature(error))[:4] + encode([collapse_if_tuple(i) for i in error["inputs"]],
                                                               list(answer.arguments))
            return self._error(3, "execution reverted", "0x" + data.hex())
        outputs = entry["outputs"]
        if len(outputs) == 1:
            values = [answer]
        elif isinstance(answer, (tuple, list)):
            values = list(answer)
        else:
            values = [answer[o["name"]] for o in outputs]
        encoded = encode([collapse_if_tuple(o) for o in outputs], [_value(o, v) for o, v in zip(outputs, values)])
        return self._result("0x" + encoded.hex())

    def _get_logs(self, query):
        first, last = self._block(query.get("fromBlock", "latest")), self._block(query.get("toBlock", "latest"))
        if self.log_range is not None and last - first + 1 > self.log_range:
            return self._error(-32005, f"eth_getLogs range exceeds {self.log_range} blocks; split the range")
        logs_head = self.rpc_head - self.log_lag
        if last > logs_head and self.logs_past_head == "error":
            return self._error(-32000, "block cannot be found")
        address = query.get("address")
        addresses = None if address is None else {str(a).lower() for a in
                                                  (address if isinstance(address, list) else [address])}
        topics = query.get("topics") or []
        found = []
        for log in self.logs:
            if not first <= log["blockNumber"] <= min(last, logs_head):
                continue
            if addresses is not None and log["address"].lower() not in addresses:
                continue
            if any(want is not None and (i >= len(log["topics"]) or log["topics"][i] != want)
                   for i, want in enumerate(topics)):
                continue
            found.append(self._log_answer(log))
        return self._result(found)

    @staticmethod
    def _log_answer(log):
        return {"address": log["address"], "topics": log["topics"], "data": log["data"],
                "blockNumber": hex(log["blockNumber"]),
                "blockHash": "0x" + keccak(log["blockNumber"].to_bytes(32, "big")).hex(),
                "transactionHash": log["transactionHash"],
                "transactionIndex": "0x0", "logIndex": hex(log["logIndex"]), "removed": False}

    def _receipt(self, tx_hash):
        transaction = self.receipts.get(str(tx_hash).lower())
        emitted = [log for log in self.logs if log["transactionHash"] == str(tx_hash).lower()]
        if transaction is None and emitted:
            transaction = {"hash": emitted[0]["transactionHash"], "block": emitted[0]["blockNumber"],
                           "from": "0x" + "00" * 20, "to": emitted[0]["address"], "gas": 0, "price": 0, "status": 1}
        if transaction is None or transaction["block"] > self.rpc_head:
            return None
        return {"transactionHash": transaction["hash"], "transactionIndex": "0x0",
                "blockHash": "0x" + keccak(transaction["block"].to_bytes(32, "big")).hex(),
                "blockNumber": hex(transaction["block"]), "from": transaction["from"], "to": transaction["to"],
                "cumulativeGasUsed": hex(transaction["gas"]), "gasUsed": hex(transaction["gas"]),
                "effectiveGasPrice": hex(transaction["price"]), "contractAddress": None,
                "logs": [self._log_answer(log) for log in emitted or self.receipt_logs.get(transaction["hash"], [])],
                "logsBloom": "0x" + "00" * 256, "status": hex(transaction["status"]), "type": "0x0"}

    def _send(self, raw_text):
        raw = bytes.fromhex(raw_text[2:])
        sender = Account.recover_transaction(raw).lower()
        fields = (TypedTransaction.from_bytes(HexBytes(raw)) if raw[0] == 2 else Transaction.from_bytes(raw)).as_dict()
        tx_hash = "0x" + keccak(raw).hex()
        to = fields.get("to")
        to = Web3.to_checksum_address(to) if to else None
        contract = self.contracts.get(str(to).lower())
        data = bytes(fields.get("data") or b"")
        entry = contract.functions.get(data[:4]) if contract is not None else None
        transaction = {"hash": tx_hash, "from": sender, "nonce": int(fields["nonce"]), "to": to,
                       "name": entry["name"] if entry else None, "data": "0x" + data.hex(), "gas": int(fields["gas"]),
                       "price": int(fields.get("maxFeePerGas", fields.get("gasPrice", 0))),
                       "priority": fields.get("maxPriorityFeePerGas")}
        self.handed.append(transaction)
        if self.refuse_sends is not None:
            return self._error(-32010, self.refuse_sends)
        if tx_hash in self.receipts or transaction["nonce"] < self.count(sender):
            return self._error(-32010, "Transaction nonce is too low. Try incrementing the nonce.")
        held = self.pool.get((sender, transaction["nonce"]))
        if held is not None and held["hash"] == tx_hash:
            return self._error(-32010, "Transaction with the same hash was already imported.")
        if held is not None and self.replace_step and any(
                new is not None and old is not None and int(new) * 10 < int(old) * 11
                for new, old in ((transaction["price"], held["price"]), (transaction["priority"], held["priority"]))):
            return self._error(-32000, "replacement transaction underpriced")
        if held is not None and held["price"] >= transaction["price"]:
            return self._error(-32010, f"Transaction gas price {transaction['price']}wei is too low. There is "
                                       f"another transaction with same nonce in the queue. Try increasing the gas "
                                       f"price or incrementing the nonce.")
        self.pool[(sender, transaction["nonce"])] = transaction
        return self._result(tx_hash)

    def _estimate(self, transaction):
        contract = self.contracts.get(str(transaction.get("to", "")).lower())
        data = bytes.fromhex(transaction["data"][2:])
        entry = contract.functions.get(data[:4]) if contract is not None else None
        answer = contract.estimates.get(entry["name"], 50_000) if entry is not None else 21_000
        if callable(answer):
            answer = answer(decode([collapse_if_tuple(i) for i in entry["inputs"]], data[4:]))
        if isinstance(answer, Revert):
            if answer.reason is None:
                return self._error(3, "execution reverted", "0x")
            return self._error(3, f"execution reverted: {answer.reason}",
                               "0x08c379a0" + encode(["string"], [answer.reason]).hex())
        return self._result(hex(int(answer)))
