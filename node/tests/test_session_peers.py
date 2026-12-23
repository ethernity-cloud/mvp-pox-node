"""The validators' IPFS nodes during an order and the settings of the node's
Kubo (utils.Storage.dial_unconnected, connected, _configure; etny-node.py
__look_at_validators): a validator's node not connected is dialled, and
connected at the next look; none connected is one line naming those
dialled; Internal.Bitswap.BroadcastControl.Enable is set false with
Swarm.ConnMgr.LowWater at the Storage's construction and after a restart
that brought the daemon back, a Kubo that does not hold the key logged once
and nothing ended; the flag the construction sets does not hide
Storage.connected. On Storages of the suite's own, built without
__init__."""
import importlib.util
import logging
from pathlib import Path

import pytest

import utils
from utils import Storage

NODE = Path(__file__).resolve().parents[1]
A = "12D3KooW" + "A" * 44
B = "12D3KooW" + "B" * 44
VALIDATORS = [f"/ip4/192.0.2.1/tcp/4001/p2p/{A}", f"/ip4/192.0.2.2/tcp/4001/p2p/{B}",
              f"/dns4/b.example/tcp/4001/p2p/{B}"]


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Kubo:
    """Kubo's API: swarm/peers answers the peers of `peers`; swarm/connect
    of an address in `reachable` connects its peer, any other fails; config
    answers, or raises for a key of `unknown`. Each call is recorded."""

    def __init__(self):
        self.peers = set()
        self.reachable = set()
        self.unknown = set()
        self.calls = []

    def __call__(self, command, params=None, **kwargs):
        self.calls.append((command, (params or {}).get("arg")))
        if command == "swarm/peers":
            return {"Peers": [{"Peer": p, "Addr": "/ip4/192.0.2.9/tcp/4001"} for p in sorted(self.peers)]}
        if command == "swarm/connect":
            address = params["arg"]
            if address not in self.reachable:
                raise Exception(f"IPFS API error: swarm/connect 500 - failure: dial {address}")
            self.peers.add(address.rsplit("/", 1)[1])
            return {"Strings": ["connect success"]}
        if command == "config":
            if params["arg"][0] in self.unknown:
                raise Exception(f"IPFS API error: config 500 - failed to set config value: no key {params['arg'][0]}")
            return {"Key": params["arg"][0], "Value": params["arg"][1]}
        raise AssertionError(command)


def storage_of(kubo):
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("session-peers")
    s.api_up = True
    s.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    s._api_call = kubo
    return s


def test_a_validators_node_not_connected_is_dialled_and_connected_at_the_next_look():
    kubo = Kubo()
    kubo.peers = {A}
    kubo.reachable = {VALIDATORS[2]}
    s = storage_of(kubo)
    assert s.dial_unconnected(VALIDATORS) == ({A}, [B])
    assert [c for c in kubo.calls if c[0] == "swarm/connect"] == [("swarm/connect", VALIDATORS[1]),
                                                                  ("swarm/connect", VALIDATORS[2])]
    kubo.calls.clear()
    assert s.dial_unconnected(VALIDATORS) == ({A, B}, [])
    assert kubo.calls == [("swarm/peers", None)]


def test_the_flag_of_the_construction_leaves_storage_connected_a_method():
    kubo = Kubo()
    kubo.peers = {B}
    s = storage_of(kubo)
    assert s.api_up is True and s.connected({A, B}) == {B}


def node_of(agent, kubo):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("session-peers-node")
    node.storage = storage_of(kubo)
    return node


def test_none_connected_is_one_line_naming_those_dialled_said_again_once_one_was_connected(agent, caplog):
    kubo = Kubo()
    node = node_of(agent, kubo)
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            node._EtnyPoXNode__look_at_validators(VALIDATORS)
        kubo.peers = {A}
        node._EtnyPoXNode__look_at_validators(VALIDATORS)
        kubo.peers = set()
        node._EtnyPoXNode__look_at_validators(VALIDATORS)
    lines = [r.getMessage() for r in caplog.records if "No validator's IPFS node is connected" in r.getMessage()]
    assert lines == [f"No validator's IPFS node is connected; dialled again: {A}, {B}"] * 2
    assert sum(1 for c in kubo.calls if c[0] == "swarm/connect") == 3 * 3 + 2 + 3


def test_the_broadcast_setting_is_asked_with_the_low_water_at_each_construction_and_logged_once(caplog):
    kubo = Kubo()
    s = storage_of(kubo)
    s.connect = lambda: True
    s._ensure_storage_max = lambda: None
    s._connect_and_configure()
    assert [c for c in kubo.calls if c[0] == "config"] == [
        ("config", ["Swarm.ConnMgr.LowWater", "25"]), ("config", ["Internal.Bitswap.BroadcastControl.Enable", "false"])]
    kubo.unknown = {Storage.BITSWAP_BROADCAST_KEY}
    other = storage_of(kubo)
    other.connect = lambda: True
    other._ensure_storage_max = lambda: None
    with caplog.at_level(logging.WARNING):
        other._connect_and_configure()
        other._configure()
    lines = [r.getMessage() for r in caplog.records if Storage.BITSWAP_BROADCAST_KEY in r.getMessage()]
    assert len(lines) == 1 and lines[0].startswith(f"Kubo did not take {Storage.BITSWAP_BROADCAST_KEY} false")
    assert other.api_up is True
    assert sum(1 for c in kubo.calls if c == ("config", [Storage.BITSWAP_BROADCAST_KEY, "false"])) == 3


def test_a_remote_kubo_is_not_configured():
    kubo = Kubo()
    s = storage_of(kubo)
    s.client_connect_url = "/ip4/10.0.0.5/tcp/5001/http"
    s.connect = lambda: True
    s._connect_and_configure()
    assert kubo.calls == []
    assert utils.Storage.BITSWAP_BROADCAST_KEY == "Internal.Bitswap.BroadcastControl.Enable"
