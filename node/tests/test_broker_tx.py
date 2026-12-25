"""The farm's join (etny-node.py __farm_tick) goes through the handle's sends
(sends.Sender) under the key joinFarm:<farm>, its estimate and a quarter
its gas limit, and is looked at at the next call: mined, the join is said
and nothing more is sent; refused at its estimate or reverted, the refusal
is recorded in farm.json and the invitation never sent again; out for 20
minutes, nothing is recorded and no call waits for it. On the chain
stand-in, through the real queue."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_account import Account
from web3 import Web3

import broker
import sends
from chain_stand_in import Chain, Revert, abi_of

NODE = Path(__file__).resolve().parents[1]
# A key of the tests alone.
ACCOUNT = Account.from_key("0x" + "02" * 32)
BROKER = "0x" + "55" * 20
FARM = "0x" + "44" * 20
INVITE = f"{FARM}:1900000000:0x" + "ab" * 65
LOG = logging.getLogger("test-broker-tx")


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def farm_node(agent, monkeypatch, tmp_path, outcome=1):
    """(node, chain, queue): a handle built without __init__ on a network
    whose PoX names the broker BROKER, with the invitation INVITE, its sends
    a queue of ACCOUNT on the stand-in, farmOf answering FARM from the block
    of a joinFarm mined; no call of the handle sleeps, and each looks again
    at once."""
    chain = Chain(chain_id=8995)
    chain.deploy(BROKER, "broker")
    chain.outcome = lambda transaction: outcome
    chain.answer(BROKER, "farmOf", lambda args, block: FARM if any(
        t["name"] == "joinFarm" and t["status"] == 1 and t["block"] <= block for t in chain.mined) else "0x" + "00" * 20)
    w3 = Web3(chain)
    network = SimpleNamespace(eip1559=False, gas_price=2_000_000, gas_price_measure="wei", max_fee_per_gas=0,
                              max_priority_fee_per_gas=0, rpc_delay=0, farm_invite=INVITE)
    queue = sends.Sends(8995, ACCOUNT.address, LOG)
    queue.attach(w3, ACCOUNT, network)

    def no_sleep(seconds):
        raise AssertionError(f"the farm's join slept {seconds} s")
    monkeypatch.setattr(agent.time, "sleep", no_sleep)
    monkeypatch.setattr(agent, "FARM_LOOK_SECONDS", 0)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOG
    node._EtnyPoXNode__network = "bloxberg_testnet_pox20"
    node._EtnyPoXNode__network_config = network
    node._EtnyPoXNode__sender = sends.Sender(queue, network)
    node._EtnyPoXNode__matching = None
    node._EtnyPoXNode__address = ACCOUNT.address
    node._EtnyPoXNode__w3 = w3
    node._EtnyPoXNode__broker = w3.eth.contract(address=Web3.to_checksum_address(BROKER),
                                                abi=[e for e in abi_of("broker") if e.get("name") in ("joinFarm",
                                                                                                    "farmOf")])
    node.cache_config = SimpleNamespace(farm_refusal_filepath=tmp_path / "farm.json")
    return node, chain, queue


def looks(node, chain, queue, count, mine=True):
    for _ in range(count):
        node._EtnyPoXNode__farm_tick()
        queue.step()
        if mine:
            chain.mine()


def test_the_join_goes_through_the_queue_and_is_said_once_mined(agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    node, chain, queue = farm_node(agent, monkeypatch, tmp_path)
    looks(node, chain, queue, 4)
    assert [t["name"] for t in chain.mined] == ["joinFarm"]
    assert [r.getMessage() for r in caplog.records if "Joined farm" in r.getMessage()] == [
        f"Joined farm {FARM} on bloxberg_testnet_pox20"]
    assert not (tmp_path / "farm.json").exists()
    handed = next(t for t in chain.handed if t["name"] == "joinFarm")
    assert handed["gas"] == 50_000 + 50_000 // 4 and handed["price"] == 2_000_000


def test_a_join_refused_at_its_estimate_is_recorded_and_never_sent_again(agent, monkeypatch, tmp_path, caplog):
    node, chain, queue = farm_node(agent, monkeypatch, tmp_path)
    chain.contracts[BROKER.lower()].estimates["joinFarm"] = Revert("farm not approved")
    looks(node, chain, queue, 4)
    assert chain.handed == []
    assert broker.farm_join_refused(tmp_path / "farm.json", INVITE, BROKER)
    assert "farm not approved" in (tmp_path / "farm.json").read_text()
    assert len([r for r in caplog.records if "was refused by the broker ('farm not approved')" in r.getMessage()]) == 1


def test_a_join_that_reverts_is_recorded(agent, monkeypatch, tmp_path):
    node, chain, queue = farm_node(agent, monkeypatch, tmp_path, outcome=0)
    looks(node, chain, queue, 4)
    assert [t["status"] for t in chain.mined if t["name"] == "joinFarm"] == [0]
    assert broker.farm_join_refused(tmp_path / "farm.json", INVITE, BROKER)


def test_a_join_out_for_20_minutes_is_not_recorded_and_holds_no_call(agent, monkeypatch, tmp_path):
    node, chain, queue = farm_node(agent, monkeypatch, tmp_path)
    clock = [0.0]
    queue.clock = lambda: clock[0]
    for _ in range(20):
        looks(node, chain, queue, 1, mine=False)
        clock[0] += 60
    assert queue.status(f"joinFarm:{FARM}").state == sends.OUT
    assert not (tmp_path / "farm.json").exists()
    assert len({t["hash"] for t in chain.handed}) == 1
    looks(node, chain, queue, 2)
    assert [t["name"] for t in chain.mined] == ["joinFarm"] and not (tmp_path / "farm.json").exists()
