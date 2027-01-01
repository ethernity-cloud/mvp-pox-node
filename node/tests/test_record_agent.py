"""etny-node.py and the node's record (record_step.RecordStep): a handle
binds the step on the approvals contract its PoX names, under
node/approvals.abi, with record.json in the network's folder; the idle
loop's matching tick ticks the standing, which ticks it, and a tick that
raises is logged; what the node
holds is its runnable trustedzones, its Kubo peer id, its geography, its
readings and its proofs; a proof measured again is dropped, the
trustedzone record's test marked to run again at once."""
import importlib.util
import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import bench_record
import capability
import config
import node_record
import offer_shape
import record_request
import record_step

NODE = Path(__file__).resolve().parents[1]
ADDRESS = "0x" + "11" * 20
APPROVALS = "0x" + "a1" * 20
POX = "0x" + "b2" * 20


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bare(agent, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test-record-agent")
    node._EtnyPoXNode__network = "polygon_amoy_pox20"
    node._EtnyPoXNode__address = ADDRESS
    node.cache_config = SimpleNamespace(record_filepath=tmp_path / "record.json", base_path=tmp_path)
    return node


def test_a_handle_binds_the_step_on_the_approvals_contract_its_pox_names(agent, tmp_path):
    node = bare(agent, tmp_path)
    bound = []

    def contract(address, abi, decode_tuples=False):
        bound.append((address, abi))
        return SimpleNamespace(address=address)
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(contract=contract), to_checksum_address=lambda a: a)
    node._EtnyPoXNode__approvals_address = APPROVALS
    node._EtnyPoXNode__etny = SimpleNamespace(address=POX)
    node._EtnyPoXNode__network_config = SimpleNamespace(chain_id=80002, contract_address=POX)
    node._EtnyPoXNode__pox_client = "client"
    node._EtnyPoXNode__sender = "sender"
    node._EtnyPoXNode__acct = SimpleNamespace(key=b"\x01" * 32)
    step = node._EtnyPoXNode__bind_record()
    assert isinstance(step, record_step.RecordStep)
    assert [address for address, _ in bound] == [APPROVALS]
    assert bound[0][1] == Path(config.approvals_abi_filepath).read_text()
    assert isinstance(step.members, record_request.Members) and step.members.approvals.address == APPROVALS
    assert step.members.admit_private is config.members_private_addresses is False
    assert step.approvals == APPROVALS and step.pox.address == POX and step.chain_id == 80002
    assert step.client == "client" and step.sender == "sender" and step.key == b"\x01" * 32
    assert step.file.path == str(tmp_path / "record.json") and step.file.pox == POX
    assert step.node == ADDRESS and step.ask is record_request.exchange


class OnePass(threading.Event):
    def wait(self, timeout=None):
        self.set()
        return True


def test_the_idle_loop_ticks_the_standing_which_ticks_the_record_and_a_tick_that_raises_is_logged(
        agent, tmp_path, monkeypatch, caplog):
    node = bare(agent, tmp_path)
    events = []

    class Step:
        def tick(self, renew=False):
            events.append("record")
            raise RuntimeError("no answer")

    class Standing:
        announcing = None
        pause_held = False

        def tick(self, holding, idle=False, wallet_short=False):
            events.append("standing")
            node._EtnyPoXNode__record_tick()

    node._EtnyPoXNode__record_step = Step()
    node._EtnyPoXNode__standing = Standing()
    node._EtnyPoXNode__matching = SimpleNamespace(read_sets=lambda: events.append("sets"),
                                                  heartbeat_tick=lambda offer, holding: events.append("heartbeat"))
    node._EtnyPoXNode__matching_hold_state = lambda: ([], False)
    node._EtnyPoXNode__network_config = SimpleNamespace(block_time=5)
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__trustedzones = {}
    node._EtnyPoXNode__unsafe_only_stop_logged = False
    node._EtnyPoXNode__maybe_clear_ipfs_cache = lambda: events.append("cleanup")
    node._EtnyPoXNode__maybe_sync_ipfs_peers = lambda: None
    node._EtnyPoXNode__look_at_builds = lambda: None
    node._EtnyPoXNode__start_tests_pending = False
    node._EtnyPoXNode__maybe_retry_integration_tests = lambda: None
    node.storage = SimpleNamespace(connect=lambda attempts: True, api_up=False)
    monkeypatch.setattr(agent, "stop_of", lambda name: OnePass())
    caplog.set_level(logging.WARNING)
    node.resume_processing()
    assert events == ["sets", "standing", "record", "heartbeat", "cleanup"]
    assert "The record step failed (no answer); next tick" in caplog.messages


def test_what_the_node_holds_for_its_record(agent, tmp_path, monkeypatch):
    node = bare(agent, tmp_path)
    names = {"ecld-pynithy-amoy-pox20-unsafe", "ecld-nodenithy-amoy-pox20-unsafe"}
    node._EtnyPoXNode__runnable_trustedzones = lambda: names
    node.storage = SimpleNamespace(peer_id=lambda: "12D3Koo")
    node._EtnyPoXNode__offer_figures = lambda: offer_shape.Shape(8, 40)
    node._EtnyPoXNode__bandwidth = 100
    node._EtnyPoXNode__node_geo = "44.4268,26.1025"
    node._EtnyPoXNode__network_config = SimpleNamespace(enclave_memory_gib=2, epc_mib=512)
    node._EtnyPoXNode__advertised_record = lambda: None
    node._EtnyPoXNode__bench_store = SimpleNamespace(record=lambda now: None)
    claims = []
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: claims.append(setting) or (93, "sysfs"))
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_number_of_cpus", staticmethod(lambda: 4))
    held = node._EtnyPoXNode__record_held()
    assert held == record_step.Held(names, "12D3Koo", "44.4268,26.1025",
                                    node_record.Readings(4, 8, 40, 100, 2, 512, 93), None, None)
    assert claims == [512]
    # No EPC claim is read beside a trustedzone that can carry a record; no
    # peer id where Kubo does not answer.
    node._EtnyPoXNode__runnable_trustedzones = lambda: {"ecld-pynithy-amoy-pox20"}

    def unanswered():
        raise OSError("Kubo does not answer")
    node.storage = SimpleNamespace(peer_id=unanswered)
    held = node._EtnyPoXNode__record_held()
    assert held.peer_id is None and held.readings.epc_claim is None and claims == [512]


def test_a_proof_measured_again_is_dropped_and_its_test_or_probe_runs_again(agent, tmp_path):
    node = bare(agent, tmp_path)
    store = capability.RecordStore(tmp_path / "capability.json")
    store.put("a-tz", "QmA", 1_762_000_000, {"gflops": 250, "cuv": 4, "t1": 1_762_000_000})
    node._EtnyPoXNode__record_store = store
    bench = bench_record.BenchStore(tmp_path / "bench.json")
    bench.put({"t1": 1_762_000_000, "size": 2}, "QmP", 1_762_000_000)
    node._EtnyPoXNode__bench_store = bench
    node._EtnyPoXNode__probe_retry = (3, 1e12)
    agent.integration_test_retry["a-tz"] = (2, 1e12)
    try:
        node._EtnyPoXNode__measure_again("trustedzone", "a-tz")
        assert store.get("a-tz")["record"] is None and capability.RecordStore(store.filepath).retest_pending("a-tz")
        assert "a-tz" in agent.integration_test_remeasure and agent.integration_test_retry["a-tz"] == (0, 0.0)
        node._EtnyPoXNode__measure_again("bench", None)
        assert bench.entry is None and bench_record.BenchStore(bench.filepath).entry is None
        assert node._EtnyPoXNode__probe_retry == (0, 0.0)
    finally:
        agent.integration_test_remeasure.discard("a-tz")
        agent.integration_test_retry.pop("a-tz", None)
