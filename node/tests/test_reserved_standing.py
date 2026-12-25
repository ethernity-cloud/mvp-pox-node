"""The node's standing where its offer may accept reserved orders
(standing.Standing with `broker` and `accept_reserved`): the offer is added
accepting reserved orders where <NETWORK>_ACCEPT_RESERVED is true and the
PoX names a broker, and not otherwise; an AVAILABLE offer of the other flag
is cancelled, added and announced, a BOOKED one after its order, and so is
the offer of a node whose PoX names a broker later; the node commits to
reserved orders for twice the broker's commitMinSeconds at its first look
and again where less than one of it is left, nothing while its
recommitAfter is ahead, and a refusal of the broker ("commitment too
short", "window not shortened") is said once and nothing is sent again
before the state it names changes; a reason to take no order pauses a
flagged offer's period. On standing_net's stand-ins."""
import logging

import pytest
from eth_abi import decode
from eth_utils.abi import collapse_if_tuple

import standing
from standing_net import BOND_PER_OFFER, BROKER, COMMIT_MIN, TEMPLATE_BIT, WORD, Net

MASK = 1 << TEMPLATE_BIT


def offer(status=standing.AVAILABLE, reserved=False):
    return {100: dict(status=status, resources=WORD, tip=0, templates=MASK, reserved=reserved)}


def arguments(net, name):
    """The arguments of each transaction of `name` mined, in their order."""
    found = []
    for t in net.chain.mined:
        if t["name"] == name and t["status"] == 1:
            contract = net.chain.contracts[t["to"].lower()]
            data = bytes.fromhex(t["data"][2:])
            entry = contract.functions[data[:4]]
            found.append(decode([collapse_if_tuple(i) for i in entry["inputs"]], data[4:]))
    return found


def said(caplog, text):
    return len([r for r in caplog.records if text in r.getMessage()])


def later(net, seconds, passes):
    """`seconds` pass and a block stands after them, then a look's time, and
    `passes` passes of the idle loop."""
    net.jump(seconds)
    net.run(1)
    net.jump(standing.LOOK_SECONDS)
    net.run(passes)


@pytest.mark.parametrize("broker, accept, flag", [(True, True, True), (True, False, False), (False, True, False)],
                         ids=["a broker and the setting", "the setting false", "no broker"])
def test_the_offer_is_added_with_the_setting_where_the_pox_names_a_broker_and_without_it_elsewhere(tmp_path, broker,
                                                                                                   accept, flag):
    net = Net(tmp_path, broker=broker, accept_reserved=accept)
    net.run(16)
    assert [args[3] for args in arguments(net, "addDPRequestV2")] == [flag]
    assert ("commitReserved" in net.sent()) is flag
    assert net.sent()[-1] == "announce"


def test_an_available_offer_of_the_other_flag_is_cancelled_added_and_announced(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=offer(reserved=False), broker=True, accept_reserved=True)
    net.run(12)
    assert net.sent() == ["_cancelDPRequest", "addDPRequestV2", "commitReserved", "announce"]
    assert [args[3] for args in arguments(net, "addDPRequestV2")] == [True]
    assert said(caplog, "Offer 100 accepts no reserved orders, and the node's offers accept them: it is cancelled, "
                        "added and announced again") == 1


def test_a_booked_offer_of_the_other_flag_is_replaced_after_its_order(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=offer(standing.BOOKED, reserved=False), broker=True,
              accept_reserved=True)
    net.at("book", offer=100)
    net.run(8)
    assert "_cancelDPRequest" not in net.sent() and "addDPRequestV2" not in net.sent()
    net.at("free", offer=100)
    later(net, 0, 10)
    assert net.sent()[-3:] == ["_cancelDPRequest", "addDPRequestV2", "announce"]


def test_the_offer_of_a_node_whose_pox_names_a_broker_later_is_replaced_by_the_standings_own_road(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, accept_reserved=True)
    net.run(8)
    assert [args[3] for args in arguments(net, "addDPRequestV2")] == [False] and net.sent()[-1] == "announce"
    net.broker = True
    net.chain.deploy(BROKER, "broker")
    net._answers()
    net.restart()
    net.jump(standing.LOOK_SECONDS)
    net.run(12)
    assert [args[3] for args in arguments(net, "addDPRequestV2")] == [False, True]
    assert net.sent()[-4:] == ["_cancelDPRequest", "addDPRequestV2", "commitReserved", "announce"]


def test_the_commitment_is_made_at_the_first_look_and_again_once_less_than_commit_min_seconds_is_left(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=offer(reserved=True), broker=True, accept_reserved=True)
    net.run(6)
    (first,), = arguments(net, "commitReserved")
    mined = next(t for t in net.chain.mined if t["name"] == "commitReserved")
    assert 2 * COMMIT_MIN - 60 <= first - net.chain.time_of(mined["block"]) <= 2 * COMMIT_MIN
    later(net, COMMIT_MIN // 2, 4)
    assert len(arguments(net, "commitReserved")) == 1
    later(net, COMMIT_MIN // 2 + 3600, 6)
    assert len(arguments(net, "commitReserved")) == 2 and arguments(net, "commitReserved")[1][0] > first


@pytest.mark.parametrize("reason", ["commitment too short", "window not shortened"])
def test_a_refusal_of_the_commitment_is_said_once_and_nothing_is_sent_again_before_its_state_changes(tmp_path, caplog,
                                                                                                     reason):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=offer(reserved=True), broker=True, accept_reserved=True)
    net.commit_refusal = reason
    for _ in range(4):
        net.run(3)
        net.jump(standing.LOOK_SECONDS)
    assert not [t for t in net.chain.handed if t["name"] == "commitReserved"]
    assert said(caplog, f"The broker refused the node's commitment ('{reason}'); it is not sent again") == 1
    net.commit_refusal = None
    if reason == "commitment too short":
        net.commit_min = COMMIT_MIN // 2
    else:
        net.at("commitment", until=net.chain.time_of(net.chain.head) + 60)
    later(net, 0, 4)
    assert len(arguments(net, "commitReserved")) == 1


def test_no_commitment_is_sent_while_the_recommit_delay_runs(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=offer(reserved=True), broker=True, accept_reserved=True)
    after = net.chain.time_of(net.chain.head) + 7200
    net.start["commitment"]["recommitAfter"] = after
    for _ in range(4):
        net.run(3)
        net.jump(standing.LOOK_SECONDS)
    assert "commitReserved" not in net.sent()
    assert said(caplog, f"The node commits to reserved orders again from {after}: the broker's recommit delay "
                        f"runs") == 1
    later(net, 7200, 4)
    assert len(arguments(net, "commitReserved")) == 1


def test_a_flagged_offer_under_a_reason_to_take_no_order_has_its_period_paused(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=offer(reserved=True), broker=True, accept_reserved=True)
    net.run(8)
    assert net.sent()[-1] == "announce"
    net.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    sent = len(net.sent())
    later(net, 0, 2)
    assert net.sent()[sent] == "pause" and net.standing.others is True


def test_under_a_reason_no_flagged_offer_is_added_until_the_reason_ends(tmp_path, caplog):
    """The flagged offer's period paused, then the offer cancelled, no
    listing being open; no offer is added at ten further looks, said; once
    the reason ends an offer with the flag is added and announced."""
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=offer(reserved=True), broker=True, accept_reserved=True)
    net.run(8)
    assert net.sent()[-1] == "announce"
    sent = len(net.sent())
    net.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    later(net, 0, 4)
    later(net, 0, 4)
    assert net.sent()[sent:] == ["pause", "_cancelDPRequest"]
    for _ in range(10):
        later(net, 0, 2)
    assert net.sent()[sent:] == ["pause", "_cancelDPRequest"] and len(arguments(net, "addDPRequestV2")) == 0
    assert said(caplog, "No offer is added while the node holds it: the wallet holds less than "
                        "MINIMUM_GAS_AT_START") == 1
    net.holding = ()
    later(net, 0, 4)
    later(net, 3600, 10)
    assert net.sent()[sent:] == ["pause", "_cancelDPRequest", "addDPRequestV2", "announce"]
    assert [args[3] for args in arguments(net, "addDPRequestV2")] == [True]


@pytest.mark.parametrize("broker", [True, False], ids=["a broker and the setting false", "no broker"])
def test_with_the_flag_and_the_claims_off_a_reason_pauses_nothing_and_the_offer_is_announced(tmp_path, broker):
    net = Net(tmp_path, bond=BOND_PER_OFFER, broker=broker, accept_reserved=not broker)
    net.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    net.run(8)
    later(net, 0, 10)
    assert net.sent() == ["addDPRequestV2", "announce"] and net.sent("pause") == []
    assert [args[3] for args in arguments(net, "addDPRequestV2")] == [False]
