"""The 24-hour rule of a DO request (etny-node.py __do_request_within_age):
a request is within its network's do_request_max_age_seconds
(DO_REQUEST_MAX_AGE_SECONDS, 86400 by default; <NETWORK>_DO_REQUEST_MAX_AGE_SECONDS
sets a network's) when its createdAt is at least the latest block's
timestamp less that many seconds; the latest block is read once, after the
network's rpc_delay.

The node is an EtnyPoXNode built without __init__ on polygon_amoy_pox20's
configuration from networks.ini; the latest block is a stand-in whose reads
are recorded, and every sleep is recorded, not slept."""
import argparse
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import config

NODE = Path(__file__).resolve().parents[1]
NETWORK = "polygon_amoy_pox20"
DAY = 86400
# The latest block's timestamp: 2026-11-20T12:40:00Z.
NOW = 1795178400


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


def age_node(agent, monkeypatch, environment=()):
    """(node, events): a node on NETWORK whose latest block has the
    timestamp NOW; `events` records each read of the latest block and each
    sleep."""
    events = []
    node = agent.EtnyPoXNode.__new__(agent.EtnyPoXNode)
    node._EtnyPoXNode__network_config = network_config(monkeypatch, environment)
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(
        get_block=lambda tag: events.append(("get_block", tag)) or SimpleNamespace(number=1, timestamp=NOW)))
    monkeypatch.setattr(agent.time, "sleep", lambda seconds: events.append(("sleep", seconds)))
    return node, events


def within(node, created_at):
    return node._EtnyPoXNode__do_request_within_age(created_at)


@pytest.mark.parametrize("created_at, holds", [
    (NOW, True),
    (NOW + 60, True),
    (NOW - DAY + 1, True),
    (NOW - DAY, True),
    (NOW - DAY - 1, False),
    (0, False)],
    ids=["at the head", "after the head", "a second inside", "at the boundary", "a second outside", "at zero"])
def test_a_request_is_within_age_from_the_heads_timestamp_less_86400_s(agent, monkeypatch, created_at, holds):
    node, events = age_node(agent, monkeypatch)
    assert node._EtnyPoXNode__network_config.do_request_max_age_seconds == DAY
    assert within(node, created_at) is holds


def test_the_latest_block_is_read_once_after_the_networks_rpc_delay(agent, monkeypatch):
    node, events = age_node(agent, monkeypatch)
    within(node, NOW)
    assert events == [("sleep", node._EtnyPoXNode__network_config.rpc_delay / 1000), ("get_block", "latest")]


def test_the_networks_maximum_age_moves_the_boundary(agent, monkeypatch):
    node, events = age_node(agent, monkeypatch, {f"{NETWORK.upper()}_DO_REQUEST_MAX_AGE_SECONDS": "3600"})
    assert node._EtnyPoXNode__network_config.do_request_max_age_seconds == 3600
    assert within(node, NOW - 3600) is True
    assert within(node, NOW - 3601) is False


def test_a_created_at_given_as_text_or_a_large_integer_is_compared_as_an_integer(agent, monkeypatch):
    node, events = age_node(agent, monkeypatch)
    assert within(node, str(NOW - DAY)) is True
    assert within(node, 2**32 - 1) is True
