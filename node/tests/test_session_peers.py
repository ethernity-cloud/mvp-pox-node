"""The validators' IPFS nodes during an order and the settings of the node's
Kubo (utils.Storage.dial_unconnected, connected, _configure; etny-node.py
__maybe_sync_ipfs_peers, __start_peers_look, __look_at_validators): a
validator's node not connected is dialled, the dials of a look bounded in
all, and connected at the next look; none connected is one line naming those
dialled; a look runs on a thread of its own, one at a time, and no tick and
no fetch waits for it; Internal.Bitswap.BroadcastControl.Enable is set false with
Swarm.ConnMgr.LowWater at the Storage's construction and after a restart
that brought the daemon back, a Kubo that does not hold the key logged once
and nothing ended; the flag the construction sets does not hide
Storage.connected. On Storages of the suite's own, built without
__init__."""
import importlib.util
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import cas_resolver
import utils
from test_order_run_tick import run_on, ticks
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


def test_the_dials_of_a_look_are_bounded_in_all_and_the_next_begins_with_those_it_left(monkeypatch):
    """Fourteen peers of two addresses each, none answering within its 10 s:
    twelve dials, the first address of each of twelve; the next look's first
    two are the two left."""
    peers = [f"12D3KooW{chr(ord('A') + n)}" + "x" * 43 for n in range(14)]
    addresses = [f"/ip4/192.0.2.{n + 1}/tcp/{port}/p2p/{peer}" for n, peer in enumerate(peers) for port in (4001, 4002)]
    clock = [1000.0]
    monkeypatch.setattr(utils.time, "monotonic", lambda: clock[0])
    s, asked = storage_of(Kubo()), []

    def connect_peer(address, timeout):
        asked.append((address, timeout))
        clock[0] += timeout
        raise Exception("no answer")
    s.connect_peer = connect_peer
    assert (s.DIAL_SECONDS, s.DIALS_SECONDS) == (10, 120)
    assert s.dial_unconnected(addresses) == (set(), peers[:12])
    assert asked == [(address, 10) for address in addresses[:24:2]] and clock[0] == 1120
    asked.clear()
    connected, dialled = s.dial_unconnected(addresses)
    assert dialled == peers[12:] + peers[:10] and len(asked) == 12 and clock[0] == 1240


def test_a_peers_further_addresses_are_dialled_after_the_first_of_every_other_up_to_the_one_that_answers():
    kubo = Kubo()
    one = [f"/ip4/192.0.2.1/tcp/{port}/p2p/{A}" for port in (4001, 4002, 4003)]
    other = [f"/ip4/192.0.2.2/tcp/{port}/p2p/{B}" for port in (4001, 4002, 4003)]
    kubo.reachable = {one[1]}
    assert storage_of(kubo).dial_unconnected(one + other) == (set(), [A, B])
    assert [c[1] for c in kubo.calls if c[0] == "swarm/connect"] == [one[0], other[0], one[1], other[1], other[2]]


class Stalled(Kubo):
    """A Kubo whose swarm/connect answers nothing until `release` is set;
    `dialling` once one waits; the peering calls answer."""

    def __init__(self):
        super().__init__()
        self.dialling, self.release = threading.Event(), threading.Event()

    def __call__(self, command, params=None, **kwargs):
        if command.startswith("swarm/peering/"):
            self.calls.append((command, None))
            return {"Peers": []}
        if command == "swarm/connect":
            self.dialling.set()
            assert self.release.wait(30), "the dial was not released"
        return super().__call__(command, params, **kwargs)


def looking_node(agent, monkeypatch, kubo, published):
    """node_of whose network names a registry and the endpoints' contract,
    which publish `published`, and whose placement holds the slot."""
    node = node_of(agent, kubo)
    node._EtnyPoXNode__network_config = SimpleNamespace(name="a_net")
    node._EtnyPoXNode__w3 = None
    node._EtnyPoXNode__placement = SimpleNamespace(slot_taken=True)
    node.storage._chain_peers = {}
    node.storage._swarm_addrs = lambda: []
    node.storage.reprovide_recent = lambda: None
    monkeypatch.setattr(agent.config, "ipfs_peer_sync_seconds", 300)
    monkeypatch.setattr(agent.config, "validator_registry_addresses", {"A_NET": "0xregistry"})
    monkeypatch.setattr(agent.config, "ipfs_endpoints_addresses", {"A_NET": "0xendpoints"})
    reads = []
    monkeypatch.setattr(cas_resolver, "validator_ipfs_multiaddrs",
                        lambda w3, registry, endpoints, logger: reads.append(registry) or list(published))
    return node, reads


def test_a_members_node_that_answers_no_dial_holds_no_tick_of_an_orders_run(agent, monkeypatch):
    """Thirteen minutes of a run's ticks, each at once, while one dial
    waits: the one look runs on, and no second is started beside it; once it
    ended, the next asks a look again."""
    kubo = Stalled()
    node, reads = looking_node(agent, monkeypatch, kubo, VALIDATORS)
    run, chain, store, sender, clock = run_on()
    run.peers = node._EtnyPoXNode__dial_validators
    begun = time.monotonic()
    try:
        assert ticks(run, clock, 60) is None and kubo.dialling.wait(10)
        look = node._EtnyPoXNode__peers_looking
        assert look.is_alive() and look is not threading.current_thread()
        ticks(run, clock, 720)
        assert time.monotonic() - begun < 10 and clock[0] == 780
        assert node._EtnyPoXNode__peers_looking is look and look.is_alive() and reads == ["0xregistry"]
    finally:
        kubo.release.set()
    look.join(10)
    assert not look.is_alive()
    ticks(run, clock, 60)
    node._EtnyPoXNode__peers_looking.join(10)
    assert node._EtnyPoXNode__peers_looking is not look and reads == ["0xregistry"] * 2


def test_the_windows_upkeep_is_made_on_the_ticks_thread_with_what_the_last_look_read(agent, monkeypatch):
    kubo = Stalled()
    node, reads = looking_node(agent, monkeypatch, kubo, VALIDATORS)
    node._EtnyPoXNode__file_windows = [SimpleNamespace()]
    upkept = []
    node._EtnyPoXNode__file_windows_upkeep = lambda addrs: upkept.append((addrs, threading.current_thread()))
    try:
        node._EtnyPoXNode__dial_validators()
        assert kubo.dialling.wait(10) and upkept[0][1] is threading.current_thread()
        # The look's reads are done and its dials run on.
        node._EtnyPoXNode__dial_validators()
        assert upkept[1:] == [(VALIDATORS, threading.current_thread())]
    finally:
        kubo.release.set()
    node._EtnyPoXNode__peers_looking.join(10)


def test_a_fetchs_call_between_two_tries_starts_a_look_waits_for_none_and_leaves_the_upkeep_to_the_runs_thread(
        agent, monkeypatch):
    kubo = Stalled()
    node, reads = looking_node(agent, monkeypatch, kubo, VALIDATORS)
    node._EtnyPoXNode__placement = None
    node._EtnyPoXNode__file_windows = [SimpleNamespace()]
    node._EtnyPoXNode__file_windows_upkeep = lambda addrs: pytest.fail("no upkeep on the thread of Kubo's tries")
    try:
        for _ in range(3):
            node._EtnyPoXNode__look_between_tries()
        assert kubo.dialling.wait(10) and reads == ["0xregistry"]
    finally:
        kubo.release.set()
    node._EtnyPoXNode__peers_looking.join(10)
    monkeypatch.setattr(agent.config, "ipfs_peer_sync_seconds", 0)
    node._EtnyPoXNode__look_between_tries()
    assert reads == ["0xregistry"]


def test_a_look_whose_chain_read_fails_keeps_the_peers_and_what_the_last_one_read(agent, monkeypatch, caplog):
    kubo = Kubo()
    node, reads = looking_node(agent, monkeypatch, kubo, VALIDATORS)
    node._EtnyPoXNode__validators_read = VALIDATORS[:1]

    def failing(*args):
        raise ConnectionError("no answer")
    monkeypatch.setattr(cas_resolver, "validator_ipfs_multiaddrs", failing)
    with caplog.at_level(logging.WARNING):
        node._EtnyPoXNode__maybe_sync_ipfs_peers()
        node._EtnyPoXNode__peers_looking.join(10)
    assert kubo.calls == [] and node._EtnyPoXNode__validators_read == VALIDATORS[:1]
    assert caplog.messages == ["IPFS peer sync skipped: no answer"]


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
