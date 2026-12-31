"""The node's upkeep around an order (etny-node.py __bind_placement,
__maybe_sync_ipfs_peers; utils.CollectionHold; order_run.Run's peers): from
the task slot's taking for a placement to its release at the order's end,
or to the handle's end (close), Kubo's garbage collection is held off for
every network of the process, a collection another network's pass asks
meanwhile making no call; the
validators' IPFS nodes are looked at every 60 s through the order's run and
while the placement holds the slot. The chain, Kubo and the slot's holders
are stand-ins."""
import logging
import time
from types import SimpleNamespace

import pytest

import utils
from test_order_run import agent
from test_order_run_tick import run_on, ticks


def placement_node(agent, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("order-upkeep")
    node._EtnyPoXNode__network = "bloxberg_testnet_pox20"
    node._EtnyPoXNode__address = "0x" + "11" * 20
    node._EtnyPoXNode__pox_client = node._EtnyPoXNode__sender = None
    node._EtnyPoXNode__etny = SimpleNamespace(address="0x" + "b1" * 20)
    node._EtnyPoXNode__network_config = SimpleNamespace(contract_address="0x" + "b1" * 20,
                                                        do_request_max_age_seconds=86400, logs_chunk_blocks=3000)
    node._EtnyPoXNode__matching = SimpleNamespace(params=lambda t: None)
    node._EtnyPoXNode__image_registry = None
    node.cache_config = SimpleNamespace(placement_filepath=tmp_path / "placement.json", base_path=tmp_path)
    return node


def test_the_placements_slot_holds_every_networks_collection_until_it_is_released(agent, tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "task_running_on", None)
    bound = placement_node(agent, tmp_path)._EtnyPoXNode__bind_placement()
    other = utils.Storage.__new__(utils.Storage)
    other.api_up, other.logger, asked = True, logging.getLogger("other-network"), []
    other._api_call = lambda *args, **kwargs: asked.append(args)
    assert not utils.collection_held()
    assert bound.slot.take() and utils.collection_held()
    assert bound.slot.take() is False and utils.collection_held()
    assert other.collect_garbage() is False and asked == []
    bound.slot.free()
    assert not utils.collection_held() and agent.get_task_running_on() is None
    bound.slot.free()
    assert not utils.collection_held()


def test_a_slot_another_network_holds_takes_no_hold(agent, tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "task_running_on", "polygon_amoy_pox20")
    bound = placement_node(agent, tmp_path)._EtnyPoXNode__bind_placement()
    assert bound.slot.take() is False and not utils.collection_held()


@pytest.mark.parametrize("raises", [False, True], ids=["its loop ends", "its loop raises"])
def test_a_handle_that_ends_while_its_placement_holds_the_slot_leaves_no_hold_and_the_next_ones_is_the_one(
        agent, tmp_path, monkeypatch, raises):
    """Two handles of a network one after the other, each ended by the
    network's thread (process_network, TaskManager.resilient_process) while
    its placement holds the task slot: the process holds the collection off
    once at a time, and not at all after them."""
    name = "bloxberg_testnet_pox20"
    monkeypatch.setattr(agent, "task_running_on", None)
    monkeypatch.setattr(agent, "start_esr_replication_for_network", lambda network: None)
    monkeypatch.setattr(agent.time, "sleep", lambda seconds: None)
    stop, counts = agent.stop_of(name), []
    handles = [placement_node(agent, tmp_path) for _ in range(2)]

    def loop_of(node):
        def loop():
            assert node._EtnyPoXNode__placement.slot.take()
            counts.append(utils._collection_holds[0])
            if len(counts) == len(handles):
                stop.set()
            if raises:
                raise RuntimeError("the loop's end")
        return loop
    for node in handles:
        node._EtnyPoXNode__placement = node._EtnyPoXNode__bind_placement()
        node.resume_processing = loop_of(node)
    built = iter(handles)
    monkeypatch.setattr(agent, "EtnyPoXNode", lambda network: next(built))
    try:
        agent.TaskManager().resilient_process(SimpleNamespace(name=name, contract_address="0x" + "b1" * 20))
    finally:
        stop.clear()
        agent.acceptance.free_order(name)
    assert counts == [1, 1] and not utils.collection_held() and agent.get_task_running_on() is None


def test_the_runs_look_at_the_validators_ipfs_nodes_is_every_60_s():
    looked = []
    run, chain, store, sender, clock = run_on()
    run.peers = lambda: looked.append(clock[0])
    ticks(run, clock, 185)
    assert looked == [0, 60, 120, 180]


def test_the_idle_loop_looks_at_the_validators_every_60_s_while_the_placement_holds_the_slot(agent, monkeypatch):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("order-upkeep")
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet_pox20")
    synced = []
    node.storage = SimpleNamespace(reprovide_recent=lambda: None, sync_chain_peers=synced.append)
    monkeypatch.setattr(agent.config, "ipfs_peer_sync_seconds", 300)
    monkeypatch.setattr(agent.config, "validator_registry_addresses", {})
    node._EtnyPoXNode__placement = SimpleNamespace(slot_taken=False)
    node._EtnyPoXNode__last_ipfs_peer_sync_at = time.time() - 61
    node._EtnyPoXNode__maybe_sync_ipfs_peers()
    assert synced == []
    node._EtnyPoXNode__placement.slot_taken = True
    node._EtnyPoXNode__maybe_sync_ipfs_peers()
    assert synced == [[]]
    node._EtnyPoXNode__maybe_sync_ipfs_peers()
    assert synced == [[]]
