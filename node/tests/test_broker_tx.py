"""A broker call (etny-node.py __broker_tx) is asked of the handle's sends
(sends.Sender) under its key, of the kind its key names, and looked at in a
loop of its own every BROKER_LOOK_SECONDS: the receipt once it is mined,
an exception naming the end of a send refused, reverted or lost, and one
once BROKER_SEND_SECONDS have passed, the send left out. On the chain
stand-in, through the real queue."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_account import Account
from web3 import Web3

import sends
from chain_stand_in import Chain, Revert, abi_of

NODE = Path(__file__).resolve().parents[1]
# A key of the tests alone.
ACCOUNT = Account.from_key("0x" + "02" * 32)
BROKER = "0x" + "55" * 20
FARM = "0x" + "44" * 20
LOG = logging.getLogger("test-broker-tx")


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Clock:
    """The time module as __broker_tx reads it: each sleep moves the clock,
    runs `between` (a pass of the queue, a block) and is not slept."""

    def __init__(self, between):
        self.t = 0.0
        self.between = between
        self.sleeps = []

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds
        self.between()


def broker_node(agent, monkeypatch, mine=True, outcome=1):
    """(node, chain, join): a handle built without __init__ whose sends are
    a queue of ACCOUNT on the stand-in, and the bound joinFarm; each look
    runs a pass of the queue and, where `mine`, a block."""
    chain = Chain(chain_id=8995)
    chain.deploy(BROKER, "broker")
    chain.outcome = lambda transaction: outcome
    w3 = Web3(chain)
    network = SimpleNamespace(eip1559=False, gas_price=2_000_000, gas_price_measure="wei", max_fee_per_gas=0,
                              max_priority_fee_per_gas=0, rpc_delay=0)
    queue = sends.Sends(8995, ACCOUNT.address, LOG)
    queue.attach(w3, ACCOUNT, network)

    def between():
        queue.step()
        if mine:
            chain.mine()
    monkeypatch.setattr(agent, "time", Clock(between))
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOG
    node._EtnyPoXNode__sender = sends.Sender(queue, network)
    abi = [e for e in abi_of("broker") if e.get("name") == "joinFarm"]
    join = w3.eth.contract(address=Web3.to_checksum_address(BROKER), abi=abi).functions.joinFarm(
        Web3.to_checksum_address(FARM), 1900000000, b"\xab" * 65)
    return node, chain, join


def joined(chain):
    return lambda block: any(t["name"] == "joinFarm" and t["status"] == 1 and t["block"] <= block
                             for t in chain.mined)


def test_a_broker_call_goes_through_the_queue_and_answers_its_receipt(agent, monkeypatch):
    node, chain, join = broker_node(agent, monkeypatch)
    receipt = node._EtnyPoXNode__broker_tx(f"joinFarm:{FARM}", join, joined(chain))
    assert receipt["status"] == 1
    assert [t["name"] for t in chain.mined] == ["joinFarm"]
    assert node._EtnyPoXNode__sender.status(f"joinFarm:{FARM}").state == sends.MINED
    assert set(agent.time.sleeps) == {agent.BROKER_LOOK_SECONDS}


def test_a_broker_call_refused_at_its_estimate_raises_its_reason_and_sends_nothing(agent, monkeypatch):
    node, chain, join = broker_node(agent, monkeypatch)
    chain.contracts[BROKER.lower()].estimates["joinFarm"] = Revert("farm not approved")
    with pytest.raises(Exception, match="refused: farm not approved"):
        node._EtnyPoXNode__broker_tx(f"joinFarm:{FARM}", join, joined(chain))
    assert chain.handed == []


def test_a_broker_call_that_reverts_raises(agent, monkeypatch):
    node, chain, join = broker_node(agent, monkeypatch, outcome=0)
    with pytest.raises(Exception, match="reverted"):
        node._EtnyPoXNode__broker_tx(f"joinFarm:{FARM}", join, joined(chain))


def test_a_broker_call_not_mined_in_its_time_raises_and_its_send_stays_out(agent, monkeypatch):
    node, chain, join = broker_node(agent, monkeypatch, mine=False)
    with pytest.raises(Exception, match=f"not mined within {agent.BROKER_SEND_SECONDS} s"):
        node._EtnyPoXNode__broker_tx(f"joinFarm:{FARM}", join, joined(chain))
    assert node._EtnyPoXNode__sender.status(f"joinFarm:{FARM}").state == sends.OUT
    assert agent.time.t >= agent.BROKER_SEND_SECONDS
