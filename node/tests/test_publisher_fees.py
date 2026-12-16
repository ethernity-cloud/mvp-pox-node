"""process_dp_request keeps a DO request's recorded terms and its publishers'
fees together or not at all: a publisherFees read that raises leaves nothing
that makes a later pass take the request as read, so no pass raises and the
next pass reads the terms and the fees again and judges the request. Driven
on an EtnyPoXNode built without __init__, on a stand-in PoX and reader."""
import importlib.util
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from models import RequestStatus
from utils import ListCache, ResourceRefusals

NODE = Path(__file__).resolve().parents[1]
TRUSTEDZONE = "etny-pynithy-testnet"
CLIENT = "0x" + "22" * 20
NODE_ADDRESS = "0x" + "11" * 20
TREE = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
COMPOSE, CHALLENGE, CODE, INPUT = (utils.unixfs_cid(text) for text in (b"compose", b"challenge", b"code", b"input"))
METADATA = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:cert", f"v3:{CODE}", f"v3:{INPUT}",
            "0x" + "00" * 20)


class Placed(BaseException):
    """Raised by the placement stand-in: the loop placed an order."""


class Stuck(BaseException):
    """Raised at the 500th sleep of the request loop."""


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Chain:
    """A PoX of one legacy DO request, AVAILABLE, of price 3, pinned to no
    node, and this node's AVAILABLE DP request."""

    def caller(self):
        return self

    def _getDPRequest(self, request):
        return (NODE_ADDRESS, 1, 1, 1, 1, 60, 3, RequestStatus.AVAILABLE)

    def getNodesCount(self):
        return 1

    def _getDORequestsCount(self):
        return 1

    def _getDORequest(self, request):
        return (CLIENT, 1, 1, 1, 1, 60, 3, RequestStatus.AVAILABLE)

    def _getDORequestMetadata(self, request):
        return METADATA


class Reader:
    """A 1.2 reader whose DO request 0 records no terms (a legacy request),
    whose publisherFees raises at its first `failures` reads; each read is
    appended to `reads`."""

    def __init__(self, failures):
        self.failures = failures
        self.reads = []

    def caller(self):
        return self

    def _getDORequestV2(self, request):
        self.reads.append("_getDORequestV2")
        return (CLIENT, 1, 1, 1, 1, 60, 1, 0, 0, 0, 60, 0, 0, 0, RequestStatus.AVAILABLE)

    def publisherFees(self, metadata1):
        self.reads.append("publisherFees")
        assert metadata1 == METADATA[1]
        if self.reads.count("publisherFees") <= self.failures:
            raise ValueError("execution reverted")
        return (1, 1)


def test_a_publisher_fees_read_that_raises_once_is_read_again_at_the_next_pass_and_the_request_judged(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 500:
            raise Stuck()

    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=sleep, time=time.time, monotonic=time.monotonic))
    monkeypatch.setattr(agent, "stop_event", threading.Event())
    monkeypatch.setattr(agent, "acquire_task_slot", lambda name: None)
    monkeypatch.setattr(agent, "release_task_slot", lambda name: None)
    monkeypatch.setattr(agent, "collect_garbage", lambda storage, logger: None)
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    monkeypatch.setattr(agent, "held_registry_image", lambda: "sha256:" + "a" * 64)
    chain, reader = Chain(), Reader(failures=1)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("publisher-fees")
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", block_time=5, rpc_delay=0,
                                                        network_type="TESTNET")
    node._EtnyPoXNode__etny = chain
    node._EtnyPoXNode__heart_beat = chain
    node._EtnyPoXNode__reader = reader
    node._EtnyPoXNode__dprequest = 7
    node._EtnyPoXNode__order_id = 41
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__trustedzones = {TRUSTEDZONE: "dcap"}
    node._EtnyPoXNode__fee_percents = (5, 2)
    node._EtnyPoXNode__do_request_boundary = 0
    node._EtnyPoXNode__do_requests_build_pending = False
    for duty in ("call_heart_beat", "maybe_clear_ipfs_cache", "maybe_sync_ipfs_peers", "maybe_retry_integration_tests",
                 "broker_tick"):
        setattr(node, f"_EtnyPoXNode__{duty}", lambda: None)
    for check in ("scan_dp_request_cancellations", "take_up_approved_order", "broker_placed_order",
                  "spot_placement_held"):
        setattr(node, f"_EtnyPoXNode__{check}", lambda: False)
    node._EtnyPoXNode__dp_request_terms_tick = lambda: (False, SimpleNamespace(tip=10**15, gflops=100))
    node._EtnyPoXNode__quote = lambda: (10**16,)
    node._EtnyPoXNode__wallet_covers_transactions = lambda: True
    node._EtnyPoXNode__do_request_age_boundary = lambda count: 0
    node._EtnyPoXNode__can_place_order = lambda dp_request, do_request: True
    node._getOrder = lambda: None
    node._check_installed_drivers = lambda: False
    node.storage = SimpleNamespace(connect=lambda attempts: True)
    node.doreq_cache = ListCache(1000, tmp_path / "doreq_cache.txt")
    node.resource_refusals = ResourceRefusals(1000, tmp_path / "doreq_resources.json")
    node.merged_orders_cache = SimpleNamespace(add=lambda **record: None, rem=lambda **record: None)
    placements = []

    def place_order(request):
        placements.append(request)
        raise Placed

    node.place_order = place_order
    with pytest.raises(Placed):
        node.process_dp_request()
    assert placements == [0]
    assert reader.reads == ["_getDORequestV2", "publisherFees", "_getDORequestV2", "publisherFees"]
    assert [record.getMessage() for record in caplog.records if "its terms were not read" in record.getMessage()] == [
        "DO request 0: its terms were not read (execution reverted); next pass"]
