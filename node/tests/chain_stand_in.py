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
answered; a query of logs over more than `log_range` blocks is refused.
Every request is recorded in `requests` as (method, params)."""
import json
from pathlib import Path

import requests
from eth_abi import decode, encode
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple
from web3 import Web3
from web3.providers.base import BaseProvider

import config

ZERO_HASH = "0x" + "00" * 32
# The ABI files of the release by what they are.
ABIS = {"pox": config.abi_filepath, "matching": config.matching_abi_filepath, "broker": config.broker_abi_filepath,
        "reader": config.reader_abi_filepath, "pricing": config.pricing_abi_filepath,
        "approvals": config.approvals_abi_filepath, "registry": config.image_registry_abi_filepath}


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

    # ------------------------------------------------------- what a test sets

    def deploy(self, address, kind):
        """The Contract at `address` under the release's ABI of `kind`."""
        contract = Contract(address, abi_of(kind))
        self.contracts[contract.address.lower()] = contract
        return contract

    def answer(self, address, name, value):
        """View `name` of the contract at `address` answers `value`: by its
        outputs' names (a mapping) where it has several, the value where it
        has one, a callable of (arguments, block) giving either, Revert or
        CustomError."""
        self.contracts[address.lower()].answers[name] = value

    def emit(self, address, event, block, **arguments):
        """A log of `event` of the contract at `address` in `block`, of the
        arguments by name."""
        contract = self.contracts[address.lower()]
        entry = contract.events[event]
        topics = ["0x" + keccak(text=signature(entry)).hex()]
        data_types, data_values = [], []
        for item in entry["inputs"]:
            value = _value(item, arguments[item["name"]])
            if item.get("indexed"):
                topics.append("0x" + encode([collapse_if_tuple(item)], [value]).hex())
            else:
                data_types.append(collapse_if_tuple(item))
                data_values.append(value)
        self.logs.append({"address": contract.address, "topics": topics,
                          "data": "0x" + encode(data_types, data_values).hex(), "blockNumber": int(block),
                          "logIndex": len(self.logs)})

    def time_of(self, number):
        return self.times.get(number, self.start_time + number * self.block_seconds)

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
        if method == "eth_call":
            return self._call(params[0], self._block(params[1] if len(params) > 1 else "latest"))
        if method == "eth_getLogs":
            return self._get_logs(params[0])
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
        values = [answer[o["name"]] for o in outputs] if len(outputs) > 1 else [answer]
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
            found.append({"address": log["address"], "topics": log["topics"], "data": log["data"],
                          "blockNumber": hex(log["blockNumber"]),
                          "blockHash": "0x" + keccak(log["blockNumber"].to_bytes(32, "big")).hex(),
                          "transactionHash": "0x" + keccak(log["logIndex"].to_bytes(32, "big")).hex(),
                          "transactionIndex": "0x0", "logIndex": hex(log["logIndex"]), "removed": False})
        return self._result(found)
