"""etny-node.py on a network with PoX 2.0 matching and without it.
__bind_matching binds a MatchingNode on the
matching contract the PoX names. The tick of matching reads the parameter
sets, ticks the standing where the handle holds one, sends the heartbeat
and holds; in an order's run it hands the standing the run's facts; the
farm's join waits for the rewards wallet's approval."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3.exceptions import ContractLogicError

import argparse
import os

from web3 import Web3

import config
import matching_node
import standing

NODE = Path(__file__).resolve().parents[1]
ADDRESS = Web3.to_checksum_address("0x" + "11" * 20)
MATCHING = "0x" + "5a" * 20
NETWORK = "polygon_amoy_pox20"


def network_config(monkeypatch):
    """The NetworkConfig of NETWORK from config.network_table, with no
    variable of the environment."""
    monkeypatch.setattr(os, "environ", {})
    family = NETWORK.split("_")[0].upper()
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", nargs="+")
    config.add_network_override_arguments(parser, [family])
    (network,) = config.parse_networks(parser.parse_args(["--network", NETWORK]), [family])
    return network


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StubMatching:
    """A MatchingNode as etny-node.py drives it: the ticks are recorded."""

    def __init__(self, farm_ready=(True, None), reasons=()):
        self.farm_ready = farm_ready
        self.reasons = list(reasons)
        self.calls = []

    def read_sets(self):
        self.calls.append(('sets',))

    def heartbeat_tick(self, offer, holding):
        self.calls.append(('heartbeat', offer, holding))

    def hold_reasons(self, *args, **kwargs):
        return self.reasons

    def farm_join_ready(self, farm):
        self.calls.append(('farm', farm))
        return self.farm_ready


# ------------------------------------------------------------ the binding

def test_the_poxs_matching_contract_binds_the_standing(agent, monkeypatch):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    contracts = []

    def contract(address, abi, decode_tuples=False):
        contracts.append((address, decode_tuples))
        return SimpleNamespace(address=address)
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(contract=contract), to_checksum_address=lambda a: a)
    node._EtnyPoXNode__etny = SimpleNamespace(address="0x" + "21" * 20)
    node._EtnyPoXNode__address = ADDRESS
    node._EtnyPoXNode__network = "polygon_amoy"
    node._EtnyPoXNode__network_config = network_config(monkeypatch)
    node._EtnyPoXNode__bind_matching(MATCHING)
    m = node._EtnyPoXNode__matching
    assert isinstance(m, matching_node.MatchingNode)
    # PoxMatching's structs are answered by their fields' names.
    assert contracts == [(MATCHING, True)]
    assert m.chain.matching.address == MATCHING and m.chain.pox.address == "0x" + "21" * 20
    assert m.settings == matching_node.Settings(minimum_score_hold=True, beat_gas_allowance=1200000)


# -------------------------------------------------------------- the tick

class StubStanding:
    """A standing.Standing as the tick drives it: its ticks recorded with
    the reasons given, its offer announced and its hold; in an order's run
    its tick answers `requested` (None: no request stands)."""

    def __init__(self, calls, requested=None):
        self.calls = calls
        self.announcing = matching_node.Offer(7, True, 0)
        self.pause_held = True
        self.leaving = False
        self.requested = requested
        # What each tick in an order was handed of the order's run.
        self.runs = []

    def tick(self, reasons, idle=False, wallet_short=False):
        self.calls.append(('standing', tuple(reasons), idle, wallet_short))
        return 'idle'

    def requests_tick(self, holding, run=None):
        self.calls.append(('requests',) if self.requested is None else ('requests', tuple(holding())))
        self.runs.append(run)
        return self.requested


@pytest.mark.parametrize("in_order,requested,balance", [(False, None, 10**18), (False, None, 10**16),
                                                         (True, None, 10**18), (True, 'answer', 10**18)],
                         ids=["the idle tick", "the idle tick with a wallet under its minimum", "in an order",
                              "in an order with a request standing"])
def test_the_tick_reads_the_sets_ticks_the_standing_with_the_holds_and_beats_and_in_an_order_where_a_request_stands(
        agent, in_order, requested, balance):
    """The idle loop's tick tells the standing that it is the idle loop's
    and whether the wallet holds less than MINIMUM_GAS_AT_START."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    node._EtnyPoXNode__network = "polygon_amoy"
    node._EtnyPoXNode__runnable_trustedzones = lambda: set()
    node._EtnyPoXNode__without_tested_las = lambda: None
    node._EtnyPoXNode__tested_las_unanswered = (0, 0.0)
    stub = StubMatching(reasons=["the task slot is taken on another network"])
    node._EtnyPoXNode__matching = stub
    node._EtnyPoXNode__standing = StubStanding(stub.calls, requested)
    node._EtnyPoXNode__network_config = SimpleNamespace(eip1559=False, max_fee_per_gas=0,
                                                        fee_ceiling_pause_percent=80, minimum_gas_at_start=10**17)
    node._EtnyPoXNode__address = ADDRESS
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(get_balance=lambda address: balance))
    node._EtnyPoXNode__matching_tick(in_order=in_order)
    if in_order and requested is None:
        assert stub.calls == [('sets',), ('requests',), ('heartbeat', None, False)]
    elif in_order:
        assert stub.calls == [('sets',), ('requests', ("the task slot is taken on another network",)),
                              ('heartbeat', matching_node.Offer(7, True, 0), True)]
    else:
        assert stub.calls == [('sets',), ('standing', ("the task slot is taken on another network",), True,
                                          balance < 10**17),
                              ('heartbeat', matching_node.Offer(7, True, 0), True)]


def test_an_orders_heartbeat_hands_the_standing_its_order_windows_end_and_newest_header(agent):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    stub = StubMatching(reasons=[])
    node._EtnyPoXNode__matching = stub
    standing_stub = StubStanding(stub.calls)
    node._EtnyPoXNode__standing = standing_stub
    node._EtnyPoXNode__verdicts = None
    run = SimpleNamespace(order_id=7, windows="the windows", order_end=1_800_007_200, newest="the newest header")
    node._EtnyPoXNode__in_order_tick(run)
    assert standing_stub.runs == [standing.RunFacts(7, "the windows", 1_800_007_200, "the newest header")]
    node._EtnyPoXNode__in_order_tick()
    assert standing_stub.runs[-1] is None


# -------------------------------------------------------------- the farm

class Farms:
    def __init__(self, refuse):
        self.refuse = refuse
        self.joined = []

    def caller(self):
        return SimpleNamespace(farmOf=lambda node: "0x" + "00" * 20)

    @property
    def functions(self):
        farms = self

        def join(farm, expires_at, signature):
            def call(fields):
                if farms.refuse:
                    raise ContractLogicError("execution reverted: farm not approved")
            return SimpleNamespace(call=call, name='joinFarm')
        return SimpleNamespace(joinFarm=join)


FARM = "0x" + "44" * 20
INVITE = f"{FARM}:1900000000:0x" + "ab" * 65


def farm_node(agent, monkeypatch, tmp_path, stub, payout, refuse):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    network = network_config(monkeypatch)
    node._EtnyPoXNode__network_config = network.__class__(**{**network.__dict__, "farm_invite": INVITE})
    node._EtnyPoXNode__network = "polygon_amoy"
    node._EtnyPoXNode__matching = stub
    node._EtnyPoXNode__address = ADDRESS
    farms = Farms(refuse)
    node._EtnyPoXNode__broker = farms
    node._EtnyPoXNode__broker.address = "0x" + "55" * 20
    node._EtnyPoXNode__etny = SimpleNamespace(caller=lambda: SimpleNamespace(payoutAddressOf=lambda n: payout))
    node._EtnyPoXNode__w3 = SimpleNamespace(to_checksum_address=lambda a: a)
    node.cache_config = SimpleNamespace(farm_refusal_filepath=tmp_path / "farm.json")
    sent = []
    node._EtnyPoXNode__sender = SimpleNamespace(want=lambda key, call, kind, test, **fields: sent.append(key),
                                                status=lambda key: None, holds=lambda prefix: False)
    return node, sent


def test_a_node_with_a_named_wallet_waits_for_its_approval_before_joining(agent, monkeypatch, tmp_path):
    # MatchingNode.farm_join_ready reads the wallet and its approval
    # (farmJoinOf, payoutAddressOf, farmApprovalOf); the join waits for it.
    wallet = "0x" + "33" * 20
    stub = StubMatching(farm_ready=(False, wallet))
    node, sent = farm_node(agent, monkeypatch, tmp_path, stub, wallet, refuse=False)
    node._EtnyPoXNode__farm_tick()
    assert sent == [] and not (tmp_path / "farm.json").exists()
    assert ('farm', FARM) in stub.calls
    node, sent = farm_node(agent, monkeypatch, tmp_path, StubMatching(farm_ready=(True, wallet)), wallet,
                           refuse=False)
    node._EtnyPoXNode__farm_tick()
    assert sent == [f"joinFarm:{FARM}"]


def test_a_node_without_a_wallet_joins_on_its_own_key(agent, monkeypatch, tmp_path):
    node, sent = farm_node(agent, monkeypatch, tmp_path, StubMatching(farm_ready=(True, ADDRESS)), ADDRESS,
                           refuse=False)
    node._EtnyPoXNode__farm_tick()
    assert sent == [f"joinFarm:{FARM}"]
