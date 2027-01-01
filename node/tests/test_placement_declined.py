"""A data owner's declined orders (placement.Placement._look_order, _check;
placement.PlacementFile.declined): an order of the node the node rejects at
its start time-out, counted at the time of its ask, and one its data owner
rejects, counted at the time the node reads it CANCELED, each once and in
placement.json; one that expired is not counted. With two of them within 24 h no further request of that data
owner is placed on, nor its image asked for; another data owner's is; once
24 h have passed since the first of the two one more is taken up. An order
approved before the node's reject is mined runs and is not counted. On
placement_net's chain with the wallet's real queue."""
import json
import logging
import re

import pytest

import placement
import utils
from constants import OUTCOMES
from litvm_spec import litvm_checkout, not_held, shown_at
from placement_net import DAY, EXPIRED, OWNER, POX, REJECTED, STRINGS, TREE, Held, Net
from test_placement_orders import at_the_reject, mined, placed, placed_at, to_time

ANOTHER_OWNER = "0x" + "d1" * 20
OTHER_TREE = utils.unixfs_cid(b"the image tree of the third request")
NOT_NOW = "not now: 2 orders of the node on requests of its data owner were rejected within 24 h"


class Asked(Held):
    """Images that are all held, each tree asked for recorded."""

    def __init__(self):
        self.asked = []

    def state(self, tree, compose, trustedzone):
        self.asked.append(tree)
        return super().state(tree, compose, trustedzone)


def net_on(tmp_path):
    net = Net(tmp_path)
    net.held = Asked()
    net.images[OTHER_TREE] = dict(net.images[TREE])
    net.placement = net.new_placement()
    return net


def the_node(net, order_id):
    """The node's own reject at the start time-out; the time of its ask."""
    to_time(net, placed_at(net, order_id) + 900)
    net.chain.mine()
    at = net.chain.time_of(net.chain.head)
    net.ticks(3)
    assert len(mined(net, "rejectOrder")) >= 1
    return at


def its_data_owner(net, order_id):
    """The data owner's reject; the time of the tick that reads it."""
    net.at("reject", order=order_id)
    net.chain.mine()
    at = net.chain.time_of(net.chain.head)
    net.tick()
    return at


def ended_declined(net, by):
    """The next request the node places on, its order declined; its time."""
    net.add()
    net.chain.mine()
    at = by(net, placed(net))
    assert net.placement.order is None and net.slot.holder is None
    return at


def third(net):
    fields = STRINGS[0].split(":")
    fields[1] = OTHER_TREE
    request_id = net.add(strings=(":".join(fields),) + STRINGS[1:])
    net.chain.mine()
    return request_id


def said(caplog, request_id):
    return [m for m in caplog.messages if m.startswith(f"DO request {request_id}: ")]


@pytest.mark.parametrize("second", [the_node, its_data_owner], ids=["the node twice", "the node, then its data owner"])
def test_two_declined_orders_of_a_data_owner_keep_its_next_request_from_being_placed_on_for_24_h_after_the_first(
        tmp_path, caplog, second):
    caplog.set_level(logging.INFO)
    net = net_on(tmp_path)
    times = [ended_declined(net, the_node), ended_declined(net, second)]
    kept = placement.PlacementFile(tmp_path / "placement.json", POX)
    assert kept.declined == {OWNER.lower(): times} and kept.order is None
    request_id = third(net)
    net.ticks(4)
    assert net.placement.order is None and OTHER_TREE not in net.held.asked
    assert said(caplog, request_id) == [f"DO request {request_id}: {NOT_NOW}"]
    # The file is read back by the next process.
    net.restart()
    net.ticks(3)
    assert net.placement.order is None and net.placement.file.declined == kept.declined
    to_time(net, times[0] + placement.LAPSED_SECONDS)
    net.chain.mine()
    placed(net)
    assert net.placement.order["request"] == request_id and OTHER_TREE in net.held.asked
    assert net.placement.file.declined == {OWNER.lower(): times[1:]}


def test_another_data_owners_request_is_judged_as_before(tmp_path):
    net = net_on(tmp_path)
    for by in (its_data_owner, its_data_owner):
        ended_declined(net, by)
    third(net)
    another = net.add(owner=ANOTHER_OWNER)
    net.chain.mine()
    placed(net)
    assert net.placement.order["request"] == another


def test_one_declined_order_keeps_nothing_back(tmp_path):
    net = net_on(tmp_path)
    ended_declined(net, its_data_owner)
    request_id = third(net)
    placed(net)
    assert net.placement.order["request"] == request_id


def test_an_order_approved_before_the_nodes_reject_is_mined_runs_and_is_not_counted(tmp_path):
    net = net_on(tmp_path)
    net.add()
    net.chain.mine()
    order_id = placed(net)
    to_time(net, placed_at(net, order_id) + 900)
    at_the_reject(net)
    assert "rejectAt" in placement.PlacementFile(tmp_path / "placement.json", POX).order
    net.at("approve", before=True, order=order_id)
    net.chain.mine()
    net.ticks(6)
    assert net.runs and net.runs[0][0] == order_id and net.placement.file.declined == {}


def test_a_process_ended_between_the_ask_and_the_reject_counts_the_order_once_at_its_ask(tmp_path):
    net = net_on(tmp_path)
    net.add()
    net.chain.mine()
    order_id = placed(net)
    to_time(net, placed_at(net, order_id) + 900)
    at_the_reject(net)
    at = placement.PlacementFile(tmp_path / "placement.json", POX).order["rejectAt"]
    net.restart()
    net.chain.mine()
    net.ticks(3)
    assert net.placement.file.declined == {OWNER.lower(): [at]} and len(mined(net, "rejectOrder")) == 1


@pytest.mark.parametrize("asked", [True, False], ids=["its reject asked", "no reject asked"])
def test_an_order_that_expired_is_not_counted(tmp_path, caplog, asked):
    """An order approved and expired while no process ran: it is read
    CANCELED at the next start, with the time of the node's ask in
    placement.json or without."""
    caplog.set_level(logging.INFO)
    net = net_on(tmp_path)
    request_id = net.add()
    net.chain.mine()
    order_id = placed(net)
    if asked:
        to_time(net, placed_at(net, order_id) + 900)
        at_the_reject(net)
    net.at("approve", before=True, order=order_id)
    net.chain.mine()
    net.at("expire", order=order_id)
    net.chain.mine()
    assert ("rejectAt" in placement.PlacementFile(tmp_path / "placement.json", POX).order) == asked
    net.restart()
    net.ticks(1)
    assert net.placement.order is None and net.slot.holder is None and net.runs == []
    assert net.placement.file.declined == {}
    assert net.placement.file.out[request_id][1] == f"its order {order_id} with this node is CANCELED (expired)"
    assert f"Order {order_id} is CANCELED (expired): the task slot is free" in caplog.messages


def test_a_placement_json_without_declined_orders_reads_as_one_with_none(tmp_path):
    path = tmp_path / "placement.json"
    path.write_text(json.dumps({"pox": POX.lower(), "out": {"4": [1_800_000_000, "it is cancelled"]}, "placing": None,
                                "order": {"id": 9, "request": 3, "created": 1}}))
    held = placement.PlacementFile(path, POX)
    assert held.declined == {} and held.out == {4: (1_800_000_000, "it is cancelled")} and held.order["id"] == 9


def test_the_outcome_of_a_rejected_order_is_the_contracts():
    checkout = litvm_checkout()
    state = None if checkout is None else shown_at(checkout, "EthernityState20.sol")
    if state is None:
        pytest.skip(not_held())
    named = dict(re.findall(r"OUTCOME_(\w+) = (\d+);", state.decode()))
    assert named["REJECTED"] == str(placement.OUTCOME_REJECTED) == str(REJECTED) and named["EXPIRED"] == str(EXPIRED)
    assert (OUTCOMES[REJECTED], OUTCOMES[EXPIRED]) == ("rejected", "expired")
    assert placement.LAPSED_SECONDS == DAY and placement.DECLINED_MAX == 2
