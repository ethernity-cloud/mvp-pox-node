"""The 24-hour rule of a DO request (etny-node.py __do_request_within_age):
a request is within its network's do_request_max_age_seconds
(DO_REQUEST_MAX_AGE_SECONDS, 86400 by default; <NETWORK>_DO_REQUEST_MAX_AGE_SECONDS
sets a network's) when its createdAt, as getDORequestStamp answers it at the
newest block, is at least that block's timestamp less that many seconds.

The node is an EtnyPoXNode built without __init__ on polygon_amoy_pox20's
configuration from networks.ini; its PoX is read through a
pox_client.PoxClient on the chain stand-in, whose newest block 1000 has the
timestamp NOW and whose reads sleep the network's rpc_delay, recorded and
not slept."""
import argparse
import importlib.util
import os
from pathlib import Path

import pytest
from web3 import Web3

import config
import pox_client
from chain_stand_in import Chain, abi_of

NODE = Path(__file__).resolve().parents[1]
NETWORK = "polygon_amoy_pox20"
DAY = 86400
# The newest block's timestamp: 2026-11-20T12:40:00Z.
NOW = 1795178400
POX = "0x" + "a1" * 20
NAMED = {"matching": "0x" + "a2" * 20, "pricing": "0x" + "a4" * 20, "reader": "0x" + "a5" * 20,
         "broker": "0x" + "a3" * 20, "token": "0x" + "a6" * 20, "approvals": "0x" + "a7" * 20}
REQUEST = 41
CLIENT = pox_client.PoxClient(Web3(Chain()), POX, NAMED,
                              {"pox": abi_of("pox"), "matching": abi_of("matching"), "broker": abi_of("broker")})


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def network_config(monkeypatch, environment):
    """The NetworkConfig of NETWORK from config.network_table, the process
    environment `environment`."""
    monkeypatch.setattr(os, "environ", dict(environment))
    family = NETWORK.split("_")[0].upper()
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", nargs="+")
    config.add_network_override_arguments(parser, [family])
    (network,) = config.parse_networks(parser.parse_args(["--network", NETWORK]), [family])
    return network


def age_node(agent, monkeypatch, created_at, environment=()):
    """(node, chain, sleeps): a node on NETWORK whose request REQUEST was
    created at `created_at`, its chain's newest block 1000 at NOW; `sleeps`
    records each sleep of the client."""
    chain = Chain(head=1000)
    chain.times[1000] = NOW
    chain.deploy(POX, "pox")
    chain.answer(POX, "getDORequestStamp", lambda args, block: {
        "cpuCores": 4, "ramMemoryGB": 8, "storageGB": 40, "bandwidthMbps": 10, "durationSec": 3600, "instances": 1,
        "createdAt": created_at, "createdBlock": 900, "seedStamp": b"\x01" * 22, "status": 0})
    sleeps = []
    monkeypatch.setattr(pox_client.time, "sleep", sleeps.append)
    node = agent.EtnyPoXNode.__new__(agent.EtnyPoXNode)
    node._EtnyPoXNode__network_config = network_config(monkeypatch, environment)
    CLIENT.w3.provider = chain
    CLIENT.delay_seconds = node._EtnyPoXNode__network_config.rpc_delay / 1000
    node._EtnyPoXNode__pox_client = CLIENT
    return node, chain, sleeps


def within(node):
    return node._EtnyPoXNode__do_request_within_age(REQUEST)


@pytest.mark.parametrize("created_at, holds", [
    (NOW, True),
    (NOW - DAY + 60, True),
    (NOW - DAY + 1, True),
    (NOW - DAY, True),
    (NOW - DAY - 1, False),
    (NOW - DAY - 60, False),
    (0, False)],
    ids=["at the head", "23 h 59 before", "a second inside", "at the boundary", "a second outside",
         "24 h 01 before", "at zero"])
def test_a_request_is_within_age_from_the_heads_timestamp_less_86400_s(agent, monkeypatch, created_at, holds):
    node, chain, sleeps = age_node(agent, monkeypatch, created_at)
    assert node._EtnyPoXNode__network_config.do_request_max_age_seconds == DAY
    assert within(node) is holds


def test_the_stamp_is_read_at_the_newest_block_after_the_networks_rpc_delay(agent, monkeypatch):
    node, chain, sleeps = age_node(agent, monkeypatch, NOW)
    within(node)
    calls = [params for method, params in chain.requests if method == "eth_call"]
    assert [params[1] for params in calls] == [hex(1000)]
    assert [method for method, _ in chain.requests if method != "eth_chainId"] == ["eth_getBlockByNumber",
                                                                                  "eth_call"]
    assert sleeps == [node._EtnyPoXNode__network_config.rpc_delay / 1000] * 2


def test_the_networks_maximum_age_moves_the_boundary(agent, monkeypatch):
    environment = {f"{NETWORK.upper()}_DO_REQUEST_MAX_AGE_SECONDS": "3600"}
    node, chain, sleeps = age_node(agent, monkeypatch, NOW - 3600, environment)
    assert node._EtnyPoXNode__network_config.do_request_max_age_seconds == 3600
    assert within(node) is True
    node, chain, sleeps = age_node(agent, monkeypatch, NOW - 3601, environment)
    assert within(node) is False


def test_a_stamp_the_rpc_does_not_answer_raises_its_end(agent, monkeypatch):
    node, chain, sleeps = age_node(agent, monkeypatch, NOW)
    chain.silent = True
    with pytest.raises(pox_client.NoAnswer):
        within(node)
