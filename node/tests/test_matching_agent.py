"""etny-node.py on a network with PoX 2.0 matching (MATCHING-DESIGN.md
section 7) and without it. __bind_matching binds a MatchingNode on the
matching contract the PoX names when that contract's reader() names its
PoxMatchReader; a reader() of zero leaves the network without matching.
The tick of matching states no offer; no integration test starts while a
claim can be approved; an order's fetches keep the released sequence,
and one whose content was not found is made again, the validators' nodes
read again first, until fetchTrySeconds after the order's approval by the
chain's time or the order's deadline, whichever comes first, while content
the node refuses, a bound reached, the deadline and a fetch ended for
another cause end it at once (the order run of test_order_run with
stand-ins for the chain's reads); the farm step names no payout and waits for
the rewards wallet's approval."""
import importlib.util
import logging
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3.exceptions import ContractLogicError

import argparse
import os

from web3 import Web3

import config
import matching_node
import utils
from test_order_bucket import failed
from test_order_run import CHALLENGE, CHALLENGE_TEXT, CODE, COMPOSE, INPUT, ORDER, TREE, Chain, order_node, run

NODE = Path(__file__).resolve().parents[1]
ADDRESS = Web3.to_checksum_address("0x" + "11" * 20)
MATCHING = "0x" + "5a" * 20
READER = "0x" + "5b" * 20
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

    def __init__(self, approvable=False, fetch_seconds=600, farm_ready=(True, None)):
        self.farm_ready = farm_ready
        self.approvable = approvable
        self.calls = []
        self.fetch = fetch_seconds

    def follow(self):
        self.calls.append(('follow',))

    def heartbeat_tick(self, offer, holding):
        self.calls.append(('heartbeat', offer, holding))

    def hold_tick(self, offer, reasons):
        self.calls.append(('hold', offer, tuple(reasons)))

    def hold_reasons(self, *args):
        return []

    def correction_tick(self):
        self.calls.append(('correction',))

    def claim_approvable(self):
        return self.approvable

    def params(self):
        return SimpleNamespace(fetchTrySeconds=self.fetch)

    def farm_join_ready(self, farm):
        self.calls.append(('farm', farm))
        return self.farm_ready


# ------------------------------------------------------------ the binding

class View:
    """A contract at `address` whose view `name` answers `answer`, or raises
    it when it is an exception."""

    def __init__(self, name, answer, address=None):
        self.name = name
        self.answer = answer
        self.address = address

    @property
    def functions(self):
        answer = self.answer

        def call():
            if isinstance(answer, Exception):
                raise answer
            return answer
        return SimpleNamespace(**{self.name: lambda: SimpleNamespace(call=call)})


def bound(agent, monkeypatch, reader=READER):
    """The MatchingNode __bind_matching binds on the matching contract
    MATCHING the PoX names, whose reader() answers `reader`."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")

    def contract(address, abi):
        if address == MATCHING:
            return View("reader", reader, address)
        return SimpleNamespace(address=address, functions=None)
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(contract=contract), to_checksum_address=lambda a: a)
    node._EtnyPoXNode__etny = SimpleNamespace(address="0x" + "21" * 20)
    node._EtnyPoXNode__address = ADDRESS
    node._EtnyPoXNode__network = "polygon_amoy"
    node._EtnyPoXNode__network_config = network_config(monkeypatch)
    monkeypatch.setattr(agent, "retry", lambda fn, *args, **kwargs: (True, fn(*args)))
    node._EtnyPoXNode__bind_matching(MATCHING)
    return node._EtnyPoXNode__matching


def test_a_matching_contract_whose_reader_is_not_written_is_logged_and_unbound(agent, monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    assert bound(agent, monkeypatch, reader="0x" + "00" * 20) is None
    assert any("whose reader() names no reader" in m for m in caplog.messages)


def test_the_poxs_matching_contract_and_its_reader_bind_matching(agent, monkeypatch):
    m = bound(agent, monkeypatch)
    assert isinstance(m, matching_node.MatchingNode)
    assert m.chain.matching.address == MATCHING and m.chain.reader.address == READER
    assert "match_reader_address" not in agent.config.NetworkConfig.__dataclass_fields__
    assert m.settings.claim_spread_nodes == 8 and m.settings.claim_stand_limit == 2


# ------------------------------------------------- the integration test

def test_no_integration_test_starts_while_a_claim_can_be_approved(agent, monkeypatch):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    node._EtnyPoXNode__last_registry_check_at = agent.time.monotonic()
    node._EtnyPoXNode__integration_images = ["img"]
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__network_config = SimpleNamespace(name="network", probe_image="")
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    taken = []
    monkeypatch.setattr(agent, "integration_tests_due", lambda *args: ["img"])
    monkeypatch.setattr(agent, "try_acquire_task_slot", lambda name: taken.append(name) or True)
    node._EtnyPoXNode__matching = StubMatching(approvable=True)
    node._EtnyPoXNode__maybe_retry_integration_tests()
    assert taken == []


# ------------------------------------------------------------ fetching

class Clock:
    """The time module as etny-node.py reads it, each sleep of more than
    0 s recorded in `waits` and none slept (the order's reads sleep the
    network's rpc_delay, 0 here)."""

    def __init__(self, waits):
        self.waits = waits

    def sleep(self, seconds):
        if seconds > 0:
            self.waits.append(seconds)

    def __getattr__(self, name):
        return getattr(time, name)


def matching_fetch(agent, monkeypatch, tmp_path, tree_answers, matching=True, fetch_seconds=600,
                   heads=(100, 300, 599, 600)):
    """(node, events, results, tree_fetches, synced, waits): test_order_run's
    order on a PoX 2.0 network, with matching (StubMatching of
    `fetch_seconds`) where `matching`, its approval now by the chain's clock
    and the latest block's times `heads` seconds after it. The tree's
    fetches answer `tree_answers` in turn, the last one again: True fetches
    it, False finds no content, 'ended' notes the tree on its FetchLimit as a
    fetch ended for another cause and answers False, an exception is raised.
    Each fetch of the tree, each read of the validators' IPFS nodes (with
    the count of the tree's fetches before it) and each wait is recorded."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    approved = int(time.time())
    monkeypatch.setattr(Chain, "orderApprovedAt", lambda self, order_id: approved, raising=False)
    times = iter(approved + t for t in heads)
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(
        get_block=lambda tag: SimpleNamespace(timestamp=next(times))))
    node._EtnyPoXNode__matching = StubMatching(fetch_seconds=fetch_seconds) if matching else None
    tree_fetches, synced, waits = [], [], []
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__maybe_sync_ipfs_peers",
                        lambda self: synced.append(len(tree_fetches)))
    monkeypatch.setattr(agent, "time", Clock(waits))
    fetch = node.storage.download_many

    def answering(hashes, kind, attempts, delay, artefacts=False, deadline=None, limit=None):
        if list(hashes) != [TREE]:
            return fetch(hashes, kind, attempts, delay, artefacts, deadline, limit)
        answer = tree_answers[min(len(tree_fetches), len(tree_answers) - 1)]
        tree_fetches.append(kind)
        if isinstance(answer, BaseException):
            raise answer
        if answer == 'ended':
            limit.ended.add(TREE)
            return False
        return fetch(hashes, kind, attempts, delay, artefacts, deadline, limit) if answer else False

    node.storage.download_many = answering
    return node, events, results, tree_fetches, synced, waits


NOT_FETCHED = "Error: cannot download files from IPFS"


def test_a_tree_found_at_the_second_try_after_the_peers_are_read_again_runs_the_order(agent, monkeypatch, tmp_path):
    node, events, results, tree_fetches, synced, waits = matching_fetch(agent, monkeypatch, tmp_path,
                                                                        [False, True])
    run(node)
    assert results == [] and events[-1][0] == "start"
    assert tree_fetches == [utils.DIRECTORY_KIND] * 2 and synced == [1] and waits == [agent.FETCH_AGAIN_SECONDS]
    # The released sequence: the challenge, the compose, the tree (its second
    # try fetched it), then the code and the input.
    assert [event[1] for event in events if event[0] == "download_many"] == [(CHALLENGE,), (COMPOSE,), (TREE,),
                                                                              (CODE, INPUT)]


def test_a_fetch_is_given_up_fetch_try_seconds_after_the_approval(agent, monkeypatch, tmp_path, caplog):
    node, events, results, tree_fetches, synced, waits = matching_fetch(agent, monkeypatch, tmp_path, [False])
    caplog.set_level(logging.INFO)
    run(node)
    assert results == [(ORDER, NOT_FETCHED)]
    # The heads 100, 300 and 599 s after the approval let a try more each;
    # the head at 600 s ends the fetch.
    assert len(tree_fetches) == 4 and synced == [1, 2, 3] and len(waits) == 3
    assert f"Order {ORDER}: its files were not fetched 600 s after its approval" in caplog.text


def test_a_fetch_is_given_up_at_the_orders_deadline_where_that_is_earlier(agent, monkeypatch, tmp_path):
    node, events, results, tree_fetches, synced, waits = matching_fetch(
        agent, monkeypatch, tmp_path, [False], fetch_seconds=10**6, heads=range(0, 10**6, 100))
    # The order's one deadline half a second from the run's begin; the wait
    # before the next try sleeps what is left of it.
    deadline = agent.EtnyPoXNode._EtnyPoXNode__fetch_deadline
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__fetch_deadline",
                        lambda self, begun: deadline(self, begun - agent.ORDER_START_SECONDS + 0.5))
    monkeypatch.setattr(agent, "time", time)
    run(node)
    assert results == [(ORDER, failed(f"the enclave environment did not start within {agent.ORDER_START_SECONDS} s"))]
    assert len(tree_fetches) == 1 and synced == []


@pytest.mark.parametrize("answer, result", [
    (utils.ArchiveRefused(TREE, "the member 'x/link' of the tree is no regular file or directory"),
     "[Warn] Order refused by the node: its image tree (metadata1 field 1) names content the node refuses"),
    (utils.BoundReached(TREE, "its image tree (metadata1 field 1) holds more than 2147483648 bytes"),
     "[Warn] Order refused by the node: its image tree (metadata1 field 1) holds more than 2147483648 bytes"),
    (utils.DeadlinePassed(f"the fetch of {TREE}: the deadline passed"),
     failed("the enclave environment did not start within 900 s")),
    ('ended', NOT_FETCHED)],
    ids=["content the node refuses", "a bound reached", "the deadline", "a fetch ended for another cause"])
def test_a_refusal_a_bound_the_deadline_and_another_end_stop_the_fetch_at_once(agent, monkeypatch, tmp_path, answer,
                                                                                result):
    node, events, results, tree_fetches, synced, waits = matching_fetch(agent, monkeypatch, tmp_path, [answer])
    run(node)
    assert results == [(ORDER, result)]
    assert len(tree_fetches) == 1 and synced == [] and waits == []


def test_without_matching_a_fetch_that_finds_no_content_closes_the_order_at_once(agent, monkeypatch, tmp_path):
    node, events, results, tree_fetches, synced, waits = matching_fetch(agent, monkeypatch, tmp_path, [False],
                                                                        matching=False)
    run(node)
    assert results == [(ORDER, NOT_FETCHED)]
    assert len(tree_fetches) == 1 and synced == [] and waits == []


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
    node._EtnyPoXNode__broker_tx = lambda label, fn: sent.append(label)
    return node, sent


def test_a_node_with_a_named_wallet_waits_for_its_approval_before_joining(agent, monkeypatch, tmp_path):
    # MatchingNode.farm_join_ready reads the wallet and its approval
    # (farmJoinOf, payoutAddressOf, farmApprovalOf); the join waits for it.
    wallet = "0x" + "33" * 20
    stub = StubMatching(farm_ready=(False, wallet))
    node, sent = farm_node(agent, monkeypatch, tmp_path, stub, wallet, refuse=False)
    node._EtnyPoXNode__join_farm_if_invited()
    assert sent == [] and not (tmp_path / "farm.json").exists()
    assert ('farm', FARM) in stub.calls
    node, sent = farm_node(agent, monkeypatch, tmp_path, StubMatching(farm_ready=(True, wallet)), wallet,
                           refuse=False)
    node._EtnyPoXNode__join_farm_if_invited()
    assert sent == ["joinFarm"]


def test_a_node_without_a_wallet_joins_on_its_own_key(agent, monkeypatch, tmp_path):
    node, sent = farm_node(agent, monkeypatch, tmp_path, StubMatching(farm_ready=(True, ADDRESS)), ADDRESS,
                           refuse=False)
    node._EtnyPoXNode__join_farm_if_invited()
    assert sent == ["joinFarm"]


def test_the_farm_step_names_no_payout_on_a_matching_network(agent, monkeypatch, tmp_path):
    node, sent = farm_node(agent, monkeypatch, tmp_path, StubMatching(), ADDRESS, refuse=False)
    node._EtnyPoXNode__set_farm_payout()
    assert sent == []
