"""The placement and the approval (placement.Placement.tick) on the chain
stand-in with the wallet's real queue of sends: an order approved at
second 899 of its start time-out runs and no reject is sent; one never
approved is rejected at its start time-out, its request out for good, and
the next request placed; an approval and the node's reject in one block,
in both orders; a lost race; the process ended between the send and its
receipt and while the order is OPEN; the slot held by another network; a
request pinned to this node approved by its placement; a session request
and one that buys rows placed and run as any other; an order another party
placed on a request whose strings are no text; the order's id from
the node's last order where the receipt names none; and the agent's run of
an approved order."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import placement
import sends
from placement_net import OTHER, STRINGS, Net
from test_placement import kind_of

NODE_DIR = Path(__file__).resolve().parents[1]


def handed(net, name):
    """The distinct transactions of `name` handed to the RPC."""
    return {t["hash"] for t in net.chain.handed if t["name"] == name}


def mined(net, name):
    return [t for t in net.chain.mined if t["name"] == name and t["status"] == 1]


def placed(net, ticks=8):
    """Ticks until the placement holds an order; its id."""
    for _ in range(ticks):
        net.tick()
        if net.placement.order is not None:
            return net.placement.order["id"]
    raise AssertionError(f"no order after {ticks} ticks: {net.placement.placing}")


def to_time(net, t):
    """The next block stands at time `t`."""
    net.chain.jumps.append((net.chain.head, t - net.chain.time_of(net.chain.head + 1)))


def placed_at(net, order_id):
    return net.state(net.chain.head)["orders"][order_id]["placed"]


def test_an_order_approved_at_second_899_runs_and_no_reject_is_sent(tmp_path):
    net = Net(tmp_path)
    request_id = net.add()
    net.chain.mine()
    order_id = placed(net)
    assert net.slot.holder == "this network" and net.state(net.chain.head)["orders"][order_id]["status"] == 0
    to_time(net, placed_at(net, order_id) + 899)
    net.at("approve", order=order_id)
    net.ticks(3)
    assert net.runs and net.runs[0][0] == order_id and net.runs[0][1].doRequestId == request_id
    assert handed(net, "rejectOrder") == set() and net.slot.holder is None
    assert net.placement.order is None and placement.PlacementFile(tmp_path / "placement.json", "x").order is None


def test_an_order_never_approved_is_rejected_at_its_start_time_out_and_the_next_request_is_placed(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    second = net.add()
    first = net.add()
    net.chain.mine()
    order_id = placed(net)
    assert net.state(net.chain.head)["orders"][order_id]["request"] == first
    to_time(net, placed_at(net, order_id) + 895)
    net.ticks(1)
    assert handed(net, "rejectOrder") == set()
    net.ticks(3)
    assert len(mined(net, "rejectOrder")) == 1
    net.ticks(3)
    assert kind_of(net, first) == placement.OUT
    assert net.placement.file.out[first][1] == f"its order {order_id} with this node is CANCELED (rejected)"
    following = placed(net)
    assert net.state(net.chain.head)["orders"][following]["request"] == second
    assert len(handed(net, "rejectOrder")) == 1 and net.runs == []


def at_the_reject(net):
    """Ticks to the one in which the node's reject is handed, the block that
    mines it not yet made."""
    for _ in range(10):
        net.placement.tick(())
        net.queue.step()
        if any(t["name"] == "rejectOrder" for t in net.chain.pool.values()):
            return
        net.chain.mine()
        net.clock.t += sends.PASS_SECONDS + 1
    raise AssertionError("no reject handed")


@pytest.mark.parametrize("approval_first", [True, False], ids=["approval first", "reject first"])
def test_an_approval_and_the_reject_in_one_block(tmp_path, approval_first):
    net = Net(tmp_path)
    request_id = net.add()
    net.chain.mine()
    order_id = placed(net)
    to_time(net, placed_at(net, order_id) + 900)
    at_the_reject(net)
    net.at("approve", before=approval_first, order=order_id)
    net.chain.mine()
    net.ticks(6)
    status = net.state(net.chain.head)["orders"][order_id]["status"]
    if approval_first:
        assert [t["status"] for t in net.chain.mined if t["name"] == "rejectOrder"] == [0]
        assert net.runs and net.runs[0][0] == order_id and kind_of(net, request_id) != placement.OUT
    else:
        assert status == placement.ORDER_CANCELED and net.runs == []
        assert kind_of(net, request_id) == placement.OUT
    assert net.slot.holder is None


def test_a_lost_race_frees_the_slot_and_the_request_is_placed_once_the_other_order_is_rejected(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    request_id = net.add()
    net.chain.mine()
    for _ in range(3):
        net.placement.tick(())
        net.queue.step()
        if any(t["name"] == "_placeOrder" for t in net.chain.pool.values()):
            break
        net.chain.mine()
    other = net.at("place", before=True, request=request_id, node=OTHER)
    net.chain.mine()
    net.ticks(4)
    assert [t["status"] for t in net.chain.mined if t["name"] == "_placeOrder"] == [0]
    assert net.placement.placing is None and net.placement.order is None and net.slot.holder is None
    assert kind_of(net, request_id) == placement.BOOKED
    assert any(f"DO request {request_id}: its placement ended reverted" in m for m in caplog.messages)
    net.at("reject", order=other)
    for _ in range(15):
        net.tick()
        if net.placement.order is not None:
            break
    assert net.placement.order is not None and net.placement.order["request"] == request_id


def test_the_process_ended_between_the_send_and_its_receipt_places_once(tmp_path):
    net = Net(tmp_path)
    net.add()
    net.chain.mine()
    for _ in range(3):
        net.placement.tick(())
        net.queue.step()
        if any(t["name"] == "_placeOrder" for t in net.chain.pool.values()):
            break
        net.chain.mine()
    assert net.queue.status(net.placement.placing["key"]).state == sends.OUT
    net.restart()
    assert placed(net) == 0
    assert len(handed(net, "_placeOrder")) == 1 and len(mined(net, "_placeOrder")) == 1


@pytest.mark.parametrize("file_kept", [True, False], ids=["placement.json", "the chain alone"])
def test_the_process_ended_while_the_order_is_open_takes_the_slot_by_the_same_clock(tmp_path, file_kept):
    net = Net(tmp_path)
    request_id = net.add()
    net.chain.mine()
    order_id = placed(net)
    net.restart()
    if not file_kept:
        (tmp_path / "placement.json").unlink()
        net.placement = net.new_placement()
    to_time(net, placed_at(net, order_id) + 600)
    net.ticks(2)
    assert net.slot.holder == "this network" and net.placement.order["id"] == order_id
    assert handed(net, "rejectOrder") == set()
    to_time(net, placed_at(net, order_id) + 900)
    net.ticks(6)
    assert len(mined(net, "rejectOrder")) == 1 and kind_of(net, request_id) == placement.OUT
    assert net.slot.holder is None


def test_a_short_disk_places_nothing_takes_no_slot_writes_no_file_and_is_said_once_until_it_is_not(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    net.held.short = short = "the disk holds less than 10 GB free (ESR_MIN_FREE_STORAGE_GB)"
    takes, take = [], net.placement.slot.take
    net.placement.slot.take = lambda: takes.append(1) or take()
    net.add()
    net.chain.mine()
    held, before = placement.PlacementFile.hold, (tmp_path / "placement.json").exists()
    written = []
    net.placement.file.hold = lambda **kept: written.append(kept) or held(net.placement.file, **kept)
    for request in range(3):
        net.ticks(3)
        net.add()
        assert takes == written == [] and net.slot.holder is None and net.placement.placing is None
    assert handed(net, "_placeOrder") == set() and (tmp_path / "placement.json").exists() is before is False
    line = f"The placement waits: {short}"
    assert caplog.messages.count(line) == 1
    net.held.short = None
    placed(net)
    assert takes and written[0]["placing"] is not None and caplog.messages.count(line) == 1


def test_a_disk_short_again_is_said_again(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    for count in (1, 2):
        net.held.short = "the disk is short"
        net.add()
        net.chain.mine()
        net.ticks(4)
        assert net.placement.placing is None and net.slot.holder is None
        assert caplog.messages.count("The placement waits: the disk is short") == count
        net.held.short = None
        net.at("reject", order=placed(net))
        net.ticks(4)
        assert net.placement.order is None and net.slot.holder is None


def test_a_slot_another_network_holds_places_nothing_until_it_is_free(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    other_network = net.slot.of("another network")
    assert other_network.take()
    net.add()
    net.chain.mine()
    net.ticks(3)
    assert handed(net, "_placeOrder") == set() and net.placement.placing is None
    assert "The task slot is held: the placement waits for it" in caplog.messages
    other_network.free()
    order_id = placed(net)
    # While the order holds the slot, the other network takes none.
    assert not other_network.take() and order_id == 0


def test_a_request_pinned_to_this_node_is_approved_by_its_placement(tmp_path):
    from placement_net import NODE
    net = Net(tmp_path)
    net.add(pinned=NODE)
    net.chain.mine()
    order_id = placed(net)
    net.ticks(2)
    assert net.runs and net.runs[0][0] == order_id and handed(net, "rejectOrder") == set()


@pytest.mark.parametrize("fields", [dict(session=True), dict(relays=2)], ids=["a session", "rows bought"])
def test_a_request_that_buys_rows_is_placed_and_its_approved_order_runs(tmp_path, fields):
    net = Net(tmp_path)
    request_id = net.add(**fields)
    net.chain.mine()
    order_id = placed(net)
    to_time(net, placed_at(net, order_id) + 10)
    net.at("approve", order=order_id)
    net.ticks(3)
    assert net.runs and net.runs[0][0] == order_id and net.runs[0][1].doRequestId == request_id
    assert len(mined(net, "_placeOrder")) == 1


@pytest.mark.parametrize("at", range(4), ids=["metadata1", "metadata2", "metadata3", "metadata4"])
def test_an_order_another_party_placed_on_a_request_whose_strings_are_no_text_is_run_at_once_with_none(tmp_path, at):
    """Held as any order placed on the node's offer, no image tree of it in
    use; its run, handed no strings, reads them and refuses the order
    (test_order_run)."""
    net = Net(tmp_path)
    net.others = True
    request_id = net.add(reserved=True, strings=STRINGS[:at] + (STRINGS[at].encode() + b"\xff",) + STRINGS[at + 1:])
    net.tick()
    order_id = net.at("broker", request=request_id)
    net.chain.mine()
    net.tick()
    assert net.placement.order["id"] == order_id and net.runs == []
    assert net.placement.trees() == set()
    net.tick()
    assert net.runs == [(order_id, None)] and net.placement.order is None and net.slot.holder is None


def test_the_orders_id_comes_from_the_nodes_last_order_where_the_receipt_names_none(tmp_path):
    net = Net(tmp_path)
    net.receipt_events = False
    request_id = net.add()
    net.chain.mine()
    order_id = placed(net)
    assert order_id == 0 and net.placement.order["request"] == request_id


def test_no_placement_while_a_reason_to_take_no_order_stands(tmp_path):
    net = Net(tmp_path)
    net.add()
    net.chain.mine()
    net.ticks(3, holding=("the wallet holds less than MINIMUM_GAS_AT_START",))
    assert handed(net, "_placeOrder") == set() and net.slot.holder is None
    assert placed(net) == 0


# ------------------------------------------------------------- the agent

@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE_DIR / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_agent_runs_an_approved_order_with_its_strings_and_a_run_that_raises_removes_its_environment(
        agent, caplog):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test-placement-orders")
    runs, downs = [], []

    def run(order_id, metadata=None):
        runs.append((order_id, metadata))
        if order_id == 2:
            raise RuntimeError("the store did not answer")
    node.process_order = run
    node._EtnyPoXNode__enclave_environment_down = lambda: downs.append(True)
    node._EtnyPoXNode__placement_run(1, "strings")
    assert runs == [(1, "strings")] and downs == []
    caplog.set_level(logging.ERROR)
    node._EtnyPoXNode__placement_run(2, "strings")
    assert downs == [True] and "Order 2: its run raised (the store did not answer)" in caplog.messages


def test_the_agents_slot_is_the_networks_task_slot(agent, tmp_path, monkeypatch):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test-placement-orders")
    node._EtnyPoXNode__network = "bloxberg_testnet_pox20"
    node._EtnyPoXNode__address = "0x" + "11" * 20
    node._EtnyPoXNode__pox_client = node._EtnyPoXNode__sender = None
    node._EtnyPoXNode__etny = SimpleNamespace(address="0x" + "b1" * 20)
    node._EtnyPoXNode__network_config = SimpleNamespace(contract_address="0x" + "b1" * 20,
                                                        do_request_max_age_seconds=86400, logs_chunk_blocks=3000)
    node._EtnyPoXNode__matching = SimpleNamespace(params=lambda t: None)
    node._EtnyPoXNode__image_registry = None
    node._EtnyPoXNode__trustedzones = {}
    node.cache_config = SimpleNamespace(placement_filepath=tmp_path / "placement.json", base_path=tmp_path)
    bound = node._EtnyPoXNode__bind_placement()
    monkeypatch.setattr(agent, "task_running_on", None)
    assert bound.slot.take() and agent.get_task_running_on() == "bloxberg_testnet_pox20"
    assert not agent.try_acquire_task_slot("polygon_amoy_pox20")
    bound.slot.free()
    assert agent.get_task_running_on() is None
