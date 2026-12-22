"""A broker call (etny-node.py __broker_tx) is simulated from the node's
wallet and built with the node's build (get_transaction_build), with no gas
limit of its own."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

NODE = Path(__file__).resolve().parents[1]
ADDRESS = "0x" + "0a" * 20


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Call:
    """A bound contract call: its pre-flight answers True, and its built
    transactions are kept."""

    def __init__(self):
        self.built = []
        self.simulated = []

    def call(self, fields):
        self.simulated.append(dict(fields))
        return True

    def build_transaction(self, opts):
        self.built.append(dict(opts))
        return opts


def broker_node(agent):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    node._EtnyPoXNode__address = ADDRESS
    node._EtnyPoXNode__network_config = SimpleNamespace(rpc_delay=0)
    node.get_transaction_build = lambda: {'from': ADDRESS, 'nonce': 3}
    node.send_transaction = lambda txn: "0x" + "ab" * 32
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(
        wait_for_transaction_receipt=lambda h, timeout: SimpleNamespace(status=1)))
    return node


def test_a_broker_call_is_simulated_and_takes_the_nodes_build(agent):
    fn = Call()
    node = broker_node(agent)
    assert node._EtnyPoXNode__broker_tx("joinFarm", fn).status == 1
    assert fn.simulated == [{'from': ADDRESS}]
    assert fn.built == [{'from': ADDRESS, 'nonce': 3}]
