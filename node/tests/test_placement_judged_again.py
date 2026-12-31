"""The request of a placement whose send is not signed, judged again at each
tick (placement.Placement._look_placing, _judge_placing, _stops): a reason to
take no order, the request's age by the head's time, and what holds back an
order of its hours. Where one stops it, no _placeOrder is signed, the send
that waits is taken out of the queue, placement.json names no placement, the
slot is free and the request is judged by the next pass. With no send of the
key in the queue the node's last order is read first, and one on the
placement's request and offer is held whatever the reasons; a send signed is
left to its end; a read that gives no answer changes nothing at its tick. On
placement_net's chain with the wallet's real queue."""
import json
import logging

import pytest

import placement
import sends
from placement_net import DAY, POX, Net
from test_placement import kind_of
from test_placement_orders import handed, placed

SHORT = "the wallet holds less than MINIMUM_GAS_AT_START"
DUE = "the node holds an acceptance of a hand-over whose successor falls due before the order's result deadline"


def a_reason_to_take_no_order(net):
    return (SHORT,), SHORT


def the_requests_age(net):
    net.jump(DAY + 60)
    net.chain.mine()
    return (), f"it was created more than {DAY} s before the newest block"


def an_acceptance_that_falls_due(net):
    net.held_back = lambda seconds, now: DUE if seconds == 3600 and now >= net.chain.time_of(1000) else None
    return (), DUE


def words(f):
    return f.__name__.replace("_", " ")


def waiting(net):
    """A placement whose send waits in the queue; its request and key."""
    request_id = net.add()
    net.chain.mine()
    net.placement.tick(())
    key = net.placement.placing["key"]
    assert net.queue.status(key).state == sends.WAITING
    return request_id, key


@pytest.mark.parametrize("restarted", [False, True], ids=["its send waiting", "no send of it after a restart"])
@pytest.mark.parametrize("stop", [a_reason_to_take_no_order, the_requests_age, an_acceptance_that_falls_due],
                         ids=words)
def test_a_placement_not_signed_is_forgotten_where_its_request_is_not_placed_on_any_more(tmp_path, caplog, stop,
                                                                                         restarted):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    request_id, key = waiting(net)
    if restarted:
        net.restart()
        assert net.queue.status(key) is None
    holding, why = stop(net)
    net.tick(holding)
    assert net.placement.placing is None and net.queue.status(key) is None and net.slot.holder is None
    assert placement.PlacementFile(tmp_path / "placement.json", POX).placing is None
    assert f"DO request {request_id}: no order is placed on it: {why}" in caplog.messages
    net.ticks(2, holding)
    assert handed(net, "_placeOrder") == set() and kind_of(net, request_id) is None
    if stop is not the_requests_age:
        net.held_back = lambda seconds, now: None
        placed(net)
        assert net.placement.order["request"] == request_id and len(handed(net, "_placeOrder")) == 1


@pytest.mark.parametrize("restarted", [False, True], ids=["in the process", "after a restart"])
def test_an_order_whose_placement_left_the_queue_is_held_whatever_reason_stands(tmp_path, restarted):
    net = Net(tmp_path)
    request_id, key = waiting(net)
    net.queue.step()
    net.chain.mine(10)
    if restarted:
        net.restart()
    net.queue.step()
    net.queue.step()
    assert net.queue.status(key) is None and net.placement.file.placing["key"] == key
    net.placement.tick((SHORT,))
    held = net.placement.order
    assert held["request"] == request_id and net.state(net.chain.head)["orders"][held["id"]]["request"] == request_id
    assert net.placement.placing is None and net.slot.holder == "this network"
    assert len(handed(net, "_placeOrder")) == 1


def test_a_placement_signed_is_left_to_its_end(tmp_path):
    net = Net(tmp_path)
    request_id, key = waiting(net)
    net.queue.step()
    assert net.queue.status(key).state == sends.OUT
    net.placement.tick((SHORT,))
    assert net.placement.placing["key"] == key and net.queue.status(key).state == sends.OUT
    net.chain.mine()
    net.queue.step()
    net.placement.tick((SHORT,))
    assert net.placement.order["request"] == request_id


def test_a_placement_signed_while_it_is_taken_out_is_left_to_its_end(tmp_path, monkeypatch):
    net = Net(tmp_path)
    request_id, key = waiting(net)
    drop = net.sender.drop

    def signed_meanwhile(name):
        net.queue.step()
        return drop(name)
    monkeypatch.setattr(net.sender, "drop", signed_meanwhile)
    net.placement.tick((SHORT,))
    assert net.queue.status(key).state == sends.OUT and net.placement.placing["key"] == key
    assert net.slot.holder == "this network"


@pytest.mark.parametrize("restarted", [False, True], ids=["its send waiting", "no send of it after a restart"])
def test_a_read_that_gives_no_answer_changes_nothing_at_its_tick(tmp_path, restarted):
    net = Net(tmp_path)
    request_id, key = waiting(net)
    if restarted:
        net.restart()
    before = net.queue.status(key)
    net.chain.silent = True
    net.placement.tick((SHORT,))
    net.chain.silent = False
    assert net.placement.placing["key"] == key and net.queue.status(key) == before
    assert net.slot.holder == "this network"
    net.placement.tick((SHORT,))
    assert net.placement.placing is None and net.slot.holder is None


def test_a_placement_of_a_file_without_its_requests_seconds_is_judged_by_the_reasons_and_the_age_alone(tmp_path):
    net = Net(tmp_path)
    request_id, key = waiting(net)
    path = tmp_path / "placement.json"
    held = json.loads(path.read_text())
    assert held["placing"].pop("seconds") == 3600
    path.write_text(json.dumps(held))
    net.restart()
    net.held_back = lambda seconds, now: DUE
    net.placement.tick(())
    assert net.queue.status(key).state == sends.WAITING
    net.placement.tick((SHORT,))
    assert net.placement.placing is None
