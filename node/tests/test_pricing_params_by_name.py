"""The pricing's params() is read by its fields' names: etny-node.py
__bind_pox binds the pricing with pox20.bind(..., decode_tuples=True), so
web3 answers the struct as a named tuple whose fields carry the names of
the pricing ABI, gas_ledger.gas_wait_active reads priorityFeeWei and
__expiry_admitted_at reads epochSeconds, at whatever place the struct
holds them.

The pricing is a contract of a Web3 whose provider answers eth_call with
the struct ABI-encoded under the ABI given: node/pricing.abi, and the same
ABI with the struct's fields in the reverse order. Each field holds a value
of its own."""
import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_abi import encode
from eth_utils.abi import collapse_if_tuple
from web3 import Web3
from web3.providers.base import BaseProvider

import config
import gas_ledger
import pox20

NODE = Path(__file__).resolve().parents[1]
PRICING = "0x" + "22" * 20
GWEI = 10**9
PRIORITY = 30 * GWEI
EPOCH = 3600
NOW = 1_800_000_000


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Answering(BaseProvider):
    """A provider that answers each eth_call with `answer` and eth_chainId
    (which web3's validation of a call asks) with 1, and records the calls
    made."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer
        self.methods = []

    def make_request(self, method, params):
        assert method in ("eth_call", "eth_chainId"), method
        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": 0, "result": "0x1"}
        self.methods.append(method)
        return {"jsonrpc": "2.0", "id": 0, "result": "0x" + self.answer.hex()}

    def is_connected(self, show_traceback=False):
        return True


def pricing_abi(reverse=False):
    """node/pricing.abi, with its params() struct's fields in the reverse
    order where `reverse`."""
    abi = json.loads(Path(config.pricing_abi_filepath).read_text())
    if reverse:
        abi = copy.deepcopy(abi)
        params = next(e for e in abi if e.get("type") == "function" and e.get("name") == "params")
        params["outputs"][0]["components"].reverse()
    return abi


def bound_pricing(abi):
    """(pricing, provider): the pricing bound as __bind_pox binds it, whose
    params() answers each field of `abi`'s struct a value of its own (its
    place plus one), priorityFeeWei PRIORITY and epochSeconds EPOCH."""
    entry = next(e for e in abi if e.get("type") == "function" and e.get("name") == "params")
    components = entry["outputs"][0]["components"]
    values = {"priorityFeeWei": PRIORITY, "epochSeconds": EPOCH}
    struct = tuple(values.get(c["name"], place + 1) for place, c in enumerate(components))
    provider = Answering(encode([collapse_if_tuple(o) for o in entry["outputs"]], [struct]))
    return pox20.bind(Web3(provider), PRICING, abi, decode_tuples=True), provider


@pytest.mark.parametrize("reverse", [False, True], ids=["the pricing ABI's order", "the reverse order"])
def test_the_params_fields_are_read_by_their_names(reverse):
    pricing, provider = bound_pricing(pricing_abi(reverse))
    params = pricing.caller().params()
    assert params.priorityFeeWei == PRIORITY and params.epochSeconds == EPOCH
    assert provider.methods == ["eth_call"]


@pytest.mark.parametrize("reverse", [False, True], ids=["the pricing ABI's order", "the reverse order"])
def test_the_gas_wait_reads_the_priority_fee_by_its_name(reverse):
    pricing, _ = bound_pricing(pricing_abi(reverse))
    params = pricing.caller().params()
    # A cap of 100 gwei: a base fee above 70 gwei waits.
    assert gas_ledger.gas_wait_active(71 * GWEI, params, 100 * GWEI, NOW, None)
    assert not gas_ledger.gas_wait_active(70 * GWEI, params, 100 * GWEI, NOW, None)


@pytest.mark.parametrize("reverse", [False, True], ids=["the pricing ABI's order", "the reverse order"])
def test_the_expiry_counts_one_pricing_epoch_by_its_name(agent, reverse):
    pricing, _ = bound_pricing(pricing_abi(reverse))
    node = object.__new__(agent.EtnyPoXNode)
    node._EtnyPoXNode__pricing = pricing
    # Order 9 on DO request 4, of 2 hours.
    node._EtnyPoXNode__etny = SimpleNamespace(caller=lambda: SimpleNamespace(
        _getOrder=lambda order_id: ("0x01", "0x02", 4, 5, 2),
        _getDORequest=lambda request_id: ("0x01", 1, 1, 1, 1, 2, 0, 1)))
    assert node._EtnyPoXNode__expiry_admitted_at(9, NOW, 0) == NOW + 2 * 3600 + EPOCH
    assert node._EtnyPoXNode__expiry_admitted_at(9, NOW, NOW + 600) == NOW + 600 + EPOCH
