"""An order another party placed on the node's offer (placement.Placement
with `others`, standing.Standing.others): where others place on the offer,
each tick of the placement that holds neither a placement nor an order reads
the node's orders (ordersOfNode, _getOrder of its last order); an order of
the node the reservation broker placed, PROCESSING at its placement, is held
with the task slot and runs at the next look, inside its start time-out, the
node sending no approval and no reject of it; a running integration test
gives way to it (etny-node order_appeared); a slot another network holds
holds it; ordersOfNode not answered is said and read again; an order of
another node is not taken; where others do not place on the offer the look
is not made. A successor whose trustedzone writes no transaction.call for an
hour: its start sent once, its replays staged, nothing closed; a reserved
order's start and result at the gas table's gStartSession and gResultSession.
On placement_net's and rows_net's stand-ins."""
import importlib.util
import logging
from pathlib import Path

import pytest

import order_rows
import pox_client
import rows_net
from chain_stand_in import Revert
from placement_net import NODE, OTHER, POX, Net as PlacementNet

NODE_DIR = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("test-broker-orders")
PREDECESSOR = 6


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE_DIR / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def broker_placed(tmp_path, others=True):
    """A placement net where others place on the node's offer, past its
    first tick, and a reserved request; (net, request)."""
    net = PlacementNet(tmp_path)
    net.others = others
    request = net.add(reserved=True)
    net.tick()
    return net, request


def test_an_order_the_broker_places_while_the_node_idles_is_held_at_the_next_tick_and_runs_in_its_start_time_out(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, request = broker_placed(tmp_path)
    order = net.at("broker", request=request)
    placed_at = net.chain.time_of(net.chain.head + 1)
    net.tick()
    assert net.runs == [] and net.placement.order is None
    net.tick()
    assert net.placement.order["id"] == order and net.slot.holder == "this network"
    net.tick()
    assert [run[0] for run in net.runs] == [order]
    assert net.chain.time_of(net.chain.head) - placed_at < net.timeout()
    assert not [t for t in net.chain.mined if t["name"] in ("_placeOrder", "rejectOrder")]
    assert f"Order {order} of DO request {request} is placed on the node's offer by another party: it holds the task " \
           f"slot, and its status decides what follows" in [r.getMessage() for r in caplog.records]


def test_a_running_integration_test_gives_way_to_the_order_the_broker_places(agent, tmp_path):
    net, request = broker_placed(tmp_path)
    node = object.__new__(agent.EtnyPoXNode)
    node._EtnyPoXNode__pox_client = net.client
    node._EtnyPoXNode__address = NODE
    agent.set_order_look("bloxberg_testnet_pox20", node._EtnyPoXNode__live_order)
    try:
        assert agent.order_appeared(LOG) is None
        order = net.at("broker", request=request)
        net.tick()
        assert agent.order_appeared(LOG) == ("bloxberg_testnet_pox20", order)
    finally:
        agent.set_order_look("bloxberg_testnet_pox20", lambda: None)
    net.tick()
    net.tick()
    assert [run[0] for run in net.runs] == [order]


def test_an_order_the_broker_places_waits_for_the_slot_another_network_holds(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, request = broker_placed(tmp_path)
    net.slot.holder = "another network"
    order = net.at("broker", request=request)
    for _ in range(4):
        net.tick()
    assert net.runs == [] and net.placement.order["id"] == order
    assert "The task slot is held: the placement waits for it" in [r.getMessage() for r in caplog.records]
    net.slot.holder = None
    net.tick()
    assert [run[0] for run in net.runs] == [order]


def test_the_nodes_orders_not_answered_are_said_once_and_read_again_at_the_next_tick(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, request = broker_placed(tmp_path)
    order = net.at("broker", request=request)
    answers = net.chain.contracts[POX.lower()].answers
    kept = answers["ordersOfNode"]
    answers["ordersOfNode"] = Revert("the replica's state is gone")
    for _ in range(3):
        net.tick()
    assert net.placement.order is None
    assert len([r for r in caplog.records if "The node's orders were not read" in r.getMessage()]) == 1
    answers["ordersOfNode"] = kept
    net.tick()
    net.tick()
    assert [run[0] for run in net.runs] == [order]


def test_an_order_of_another_node_on_the_pox_is_not_taken(tmp_path):
    net, request = broker_placed(tmp_path)
    order = net.at("place", request=request, node=OTHER)
    net.tick()
    net.chain.answer(POX, "ordersOfNode", {"liveOrders": 1, "found": True, "lastOrderId": order})
    for _ in range(3):
        net.tick()
    assert net.runs == [] and net.placement.order is None and net.slot.holder is None


def test_where_others_do_not_place_on_the_offer_no_order_of_the_node_is_looked_for(tmp_path):
    net, request = broker_placed(tmp_path, others=False)
    net.at("broker", request=request)
    net.chain.requests.clear()
    for _ in range(3):
        net.tick()
    assert net.runs == [] and net.placement.order is None
    data = [params[0]["data"][:10] for method, params in net.chain.requests if method == "eth_call"]
    selector = "0x" + pox_client.keccak(text="ordersOfNode(address)")[:4].hex()
    assert selector not in data


# ------------------------------------------------------------ its run

ATTESTATION = "ab" * 32


def successor(tmp_path):
    """rows_net's ORDER reserved, succeeding PREDECESSOR whose inputs 0 and
    1 have no answer, its own session not started yet and its start object
    in the bucket."""
    net = rows_net.Net(tmp_path, windows=True)
    net.reserve(succeeded=lambda block: dict(rows_net.NO_WINDOW, predecessor=PREDECESSOR, successorPlaced=True,
                                             successor=rows_net.ORDER, fromBlock=5000, toBlock=5100))
    net.session.start_block = None
    net.predecessor(PREDECESSOR, 800)
    for position in range(2):
        data = b"a message of the predecessor %d" % position
        net.node.file(data)
        net.add_input(rows_net.input_row(position, data, order=PREDECESSOR), block=900 + position,
                      order=PREDECESSOR)
    net.store.objects["session.wallet.proof"] = (f"v1:{rows_net.ORDER}:{rows_net.TASK_WALLET}:"
                                                 f"{ATTESTATION}").encode()
    return net


def test_a_successor_whose_trustedzone_writes_no_call_for_an_hour_sends_its_start_once_and_closes_nothing(tmp_path):
    net = successor(tmp_path)
    end = None
    for _ in range(3600 // 5):
        end = net.tick(mine=True)
        assert end is None
    assert len(net.sent("start")) == 1
    assert [net.store.objects.get(f"session.replay.{p}") for p in range(2)] == [
        b"a message of the predecessor %d" % p for p in range(2)]
    assert net.run.state["closing"] is None and net.queue.status(f"close:{rows_net.ORDER}") is None
    assert len([t for t in net.chain.handed if t["name"] == "start"]) == 1


def test_a_reserved_orders_start_and_result_go_at_the_tables_session_figures(tmp_path):
    net = successor(tmp_path)
    words = rows_net.gas_words("bloxberg_testnet")
    net.chain.answer(rows_net.POX, "gasTableOf", words)
    table = pox_client.gas_table_of(1, *(words[w] for w in ("first", "second", "third")))
    for _ in range(3):
        net.tick(mine=True)
    net.finish(0)
    for _ in range(4):
        net.tick(mine=True)
    starts = [t["gas"] for t in net.chain.handed if t["name"] == "start"]
    results = [t["gas"] for t in net.chain.handed if t["name"] == "_addResultToOrderV2"]
    assert starts[:1] == [table.gStartSession] and results[:1] == [table.gResultSession]
    # The table holds gStartSession equal to gStart; gResultSession tells the
    # session's result apart.
    assert table.gResultSession != table.gResult
    assert order_rows.REPLAY_OBJECT.format(seq=0) in net.store.objects
