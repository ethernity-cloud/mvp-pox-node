"""The place of the acceptor of a hand-over (keeper_place.AcceptorPlace) on
the record of its acceptance (acceptance.AcceptanceFile, written here as
the acceptance's look writes it), on the placement's stand-in
(placement_net.Net: the PoX, the node's queue and its placement, which
finds and runs an order another party placed) with a reservation broker
stand-in at the announced order's data owner (broker_net.Broker): before
the due block no call to the broker; from it the place read by eth_call at
each pass, "broker's grace" sending nothing; at the first head past the
grace the place with the node's one offer and the window's strings, mined,
the order found and run; a place of the assigned broker or of a member
meanwhile; an allocation that does not cover the order: the place that
stands and places nothing, once a record, Exhausted, then "allocation
exhausted", and after a top-up the node's place; the broker's own place at
the due block recording the wait; the strings of the version below; "not
the acceptor"; "node paused"; a place lost in a race; the node holding an
order; a process started again with the place out and after the place
that stands; the announced order's result inside its window with none
placed: the place that applies the switch, once, twice the grace past the
result's block, then the node's own place; that place of the assigned
broker meanwhile, rankedOffers not naming the node's offer, the
reservation's end inside the grace; the record's ends by a voided
acceptance, by HANDOVER_NOT_SERVED and by another acceptor."""
import logging

import pytest
from eth_abi import decode
from eth_utils import keccak

import acceptance
import keeper_place
import sends
from broker_net import ASSIGNED, BROKER_ABI, RESERVATION, STRINGS, Broker, table_of
from chain_stand_in import signature
from placement_net import NAMED, NODE, OFFER, POX, Net as PlacementNet
from rows_net import gas_words

OWNER = "0x" + "b0" * 20
MEMBER = "0x" + "a7" * 20
OTHER_NODE = "0x" + "a9" * 20
ANNOUNCED = 41
FROM, TO = 1100, 1150
GFLOPS = 250
DAY = 86400
TABLE = table_of(gas_words("bloxberg_testnet"))
# The broker's grace of 60 s and its handoverPrepSeconds of 100 s at the
# stand-in's 5 s a block: the due block FROM - 20, the grace past at the
# first block whose time is more than 60 s after the due block's.
PARAMS = {"brokerGraceSeconds": 60, "blockMillis": 5000, "handoverPrepSeconds": 100}
DUE = FROM - 20
PAST_GRACE = DUE + 13
PLACE_KEY = f"acceptorPlace:{RESERVATION}:{ANNOUNCED}"
STAND_KEY = f"acceptorStand:{RESERVATION}:{ANNOUNCED}"
SWITCH_KEY = f"acceptorSwitch:{RESERVATION}:{ANNOUNCED}"
LOG = logging.getLogger("test-acceptor-place")


class Acceptor:
    """The node's placement net with the broker at OWNER whose current
    order ANNOUNCED, of another node, has the window FROM to TO recorded and
    the node its acceptor; the record of the node's acceptance, and the
    node's acceptance and place over it."""

    def __init__(self, folder, params=None, record=None, **broker):
        self.folder = folder
        self.net = net = PlacementNet(folder)
        net.others = True
        self.request = net.add(reserved=True)
        net.tick()
        now = net.chain.time_of(net.chain.head)
        values = dict(pox_answers=False, results=True, params=dict(PARAMS, **(params or {})), acceptor=NODE,
                      offers={OFFER: (NODE, GFLOPS)}, gflops={ANNOUNCED: GFLOPS}, end=now + 30 * DAY, table=TABLE,
                      placed=lambda offer, node, block: net.at("broker", request=self.request, block=block),
                      next_order=lambda block: len(net.state(block)["orders"]))
        values.update(broker)
        self.broker = Broker(net.chain, OWNER, POX, NAMED["pricing"], {ANNOUNCED: OTHER_NODE}, ANNOUNCED,
                             (FROM, TO), **values)
        self.file = acceptance.AcceptanceFile(folder / "acceptance.json", POX)
        self.file.put(dict({"broker": OWNER, "reservation": RESERVATION, "order": ANNOUNCED, "fromBlock": FROM,
                            "toBlock": TO, "version": 1, "announced": 1000, "announcedAt": net.chain.time_of(1000),
                            "dueBlock": DUE, "dueAt": net.chain.time_of(DUE), "gflops": GFLOPS, "offer": OFFER,
                            "accepted": 1001, "sends": {}, "reverts": 0}, **(record or {})))
        self.busy = False
        self.new_place()

    def new_place(self):
        net = self.net
        self.acceptance = acceptance.Acceptance(NODE, net.client, net.sender, self.file, LOG, 9000)
        self.place = keeper_place.AcceptorPlace(NODE, net.client, net.sender, self.acceptance, lambda: net.offer,
                                                lambda: self.busy or net.placement.order is not None
                                                or net.placement.placing is not None, LOG)

    def restart(self):
        """The process ended and started again: the placement net's queue and
        placement anew over their files, the acceptance and the place anew
        over the record."""
        self.net.restart()
        self.file = acceptance.AcceptanceFile(self.folder / "acceptance.json", POX)
        self.new_place()

    def tick(self, mine=True):
        """One pass of the idle loop as the agent makes it (the placement,
        then the acceptor's place), a pass of the queue, a block."""
        net = self.net
        net.placement.tick()
        found = self.place.tick()
        net.queue.step()
        net.chain.mine(take=mine)
        net.clock.t += sends.PASS_SECONDS + 1
        return found

    def to_head(self, head):
        while self.net.chain.head < head:
            self.tick()

    def broker_calls(self):
        """The eth_calls asked of the broker, by name."""
        contract = self.net.chain.contracts[OWNER.lower()]
        return [contract.functions[bytes.fromhex(p[0]["data"][2:10])]["name"] for m, p in self.net.chain.requests
                if m == "eth_call" and str(p[0].get("to", "")).lower() == OWNER.lower()]

    def handed(self, name="place"):
        """The distinct transactions of `name` handed, in their order."""
        found = {}
        for t in self.net.chain.handed:
            if t["name"] == name:
                found.setdefault(t["hash"], t)
        return list(found.values())

    def mined(self, name="place", status=1):
        return [t for t in self.net.chain.mined if t["name"] == name and t["status"] == status]


def said(caplog, text):
    return len([r for r in caplog.records if text in r.getMessage()])


def test_before_the_due_block_nothing_is_read_of_the_broker_then_the_place_goes_at_the_first_head_past_the_grace(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    a.to_head(DUE)
    assert a.broker_calls() == []
    while a.net.chain.head < PAST_GRACE:
        assert a.tick() in ("broker's grace", None)
        assert a.net.queue.status(PLACE_KEY) is None
    assert a.broker_calls().count("place") == PAST_GRACE - DUE
    assert a.tick() == "asked"
    assert a.file.record["sends"] == {keeper_place.PLACE: PLACE_KEY}
    a.to_head(a.net.chain.head + 2)
    (place,) = a.mined()
    assert place["block"] == PAST_GRACE + 1 and place["to"].lower() == OWNER.lower()
    contract = a.net.chain.contracts[OWNER.lower()]
    entry = contract.functions[bytes.fromhex(place["data"][2:10])]
    args = decode(["uint256", "uint256[]", "string", "string", "string"], bytes.fromhex(place["data"][10:]))
    assert entry["name"] == "place" and args == (RESERVATION, (OFFER,)) + STRINGS
    order = a.broker.state(a.net.chain.head)["successor"]
    assert said(caplog, f"The node's place on reservation {RESERVATION} is mined in block {PAST_GRACE + 1}: order "
                        f"{order} is placed on its offer; the broker credited") == 1
    a.to_head(a.net.chain.head + 4)
    assert [run[0] for run in a.net.runs] == [order]
    assert a.file.record is None
    assert said(caplog, f"is served: order {order} of the reservation is placed on the node's offer") == 1


@pytest.mark.parametrize("sender", [ASSIGNED, MEMBER], ids=["the assigned broker", "a member past the grace"])
def test_a_place_of_another_sender_meanwhile_sends_nothing_and_the_nodes_order_is_found(tmp_path, sender):
    a = Acceptor(tmp_path)
    a.to_head(DUE + 2)
    at = DUE + 3 if sender == ASSIGNED else PAST_GRACE
    a.to_head(at - 1)
    assert a.broker.place_by(at, OFFER, sender)[0] == "order"
    a.to_head(at + 6)
    assert a.handed() == [] and a.net.queue.status(PLACE_KEY) is None
    assert [run[0] for run in a.net.runs] == [a.broker.state(at)["successor"]]
    assert a.file.record is None


def test_an_allocation_that_does_not_cover_the_order_gets_the_place_that_stands_once_then_the_place_after_a_top_up(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path, allocation=10**18, escrow=5 * 10**18)
    a.to_head(PAST_GRACE)
    assert a.handed() == []
    assert a.tick() == "asked"
    a.to_head(a.net.chain.head + 2)
    (stand,) = a.mined()
    assert a.net.chain.receipt_logs[stand["hash"]][0]["topics"][0] == "0x" + topic("Exhausted")
    assert a.broker.state(a.net.chain.head)["exhausted"] and a.broker.state(a.net.chain.head)["successor"] is None
    assert a.net.runs == [] and a.file.record["sends"] == {keeper_place.STAND: STAND_KEY}
    for _ in range(5):
        assert a.tick() == "allocation exhausted"
    assert len(a.handed()) == 1
    assert said(caplog, f"answers the node's place on reservation {RESERVATION} 'allocation exhausted'") == 1
    a.broker.top_up(a.net.chain.head + 1, 10 * 10**18)
    a.tick()
    assert a.tick() == "asked"
    a.to_head(a.net.chain.head + 6)
    assert len(a.mined()) == 2 and a.file.record is None
    assert [run[0] for run in a.net.runs] == [a.broker.state(a.net.chain.head)["successor"]]


def topic(name):
    """The topic0 of the broker's event `name`, as hex text without 0x."""
    entry = next(e for e in BROKER_ABI if e.get("name") == name)
    return keccak(text=signature(entry)).hex()


def test_the_brokers_place_at_the_due_block_records_the_wait_and_the_acceptor_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path, allocation=10**18, escrow=5 * 10**18)
    a.to_head(DUE - 1)
    assert a.broker.place_by(DUE, OFFER, ASSIGNED)[:2] == ("none", "exhausted")
    a.to_head(PAST_GRACE + 10)
    assert a.handed() == [] and a.file.record["sends"] == {}
    assert said(caplog, "'allocation exhausted'") == 1


def test_a_process_started_again_after_the_place_that_stands_does_not_send_it_again(tmp_path):
    a = Acceptor(tmp_path, allocation=10**18, escrow=5 * 10**18)
    a.to_head(PAST_GRACE + 3)
    assert len(a.mined()) == 1
    # A top-up ends the wait; the escrow rose meanwhile, so the place stands
    # and places nothing again.
    a.broker.top_up(a.net.chain.head + 1, 6 * 10**18)
    a.broker.escrow = 50 * 10**18
    a.tick()
    a.restart()
    for _ in range(6):
        assert a.tick() == keeper_place.NONE
    assert len(a.handed()) == 1


def test_the_strings_of_the_version_below_are_tried_when_the_broker_refuses_the_records(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    other = ("v3:another:etny-nodenithy-testnet-pox20:x:y:certificate", "v3:other-code", "v4:other-input")
    a = Acceptor(tmp_path, record={"version": 2}, versions={1: STRINGS, 2: other})
    a.to_head(PAST_GRACE)
    assert a.tick() == keeper_place.STRINGS
    assert a.tick() == "asked"
    a.to_head(a.net.chain.head + 2)
    (place,) = a.mined()
    assert decode(["uint256", "uint256[]", "string", "string", "string"], bytes.fromhex(place["data"][10:]))[2:] \
        == STRINGS


def test_not_the_acceptor_ends_the_record_and_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path, record={"accepted": None}, acceptor=OTHER_NODE)
    a.to_head(PAST_GRACE)
    assert a.tick() == "ended"
    assert a.file.record is None and a.handed() == []
    assert said(caplog, "'not the acceptor': its acceptance of the hand-over of order 41 was taken") == 1
    calls = len(a.broker_calls())
    a.to_head(a.net.chain.head + 3)
    assert len(a.broker_calls()) == calls


def test_node_paused_is_said_once_and_read_again_at_each_pass(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path, faults={NODE: "node paused"})
    a.to_head(PAST_GRACE)
    for _ in range(4):
        assert a.tick() == "node paused"
    assert a.handed() == [] and said(caplog, "'node paused'; it is read again at the next pass") == 1
    a.broker.faults = {}
    assert a.tick() == "asked"


def test_a_place_lost_to_another_senders_place_reverts_once_and_is_not_asked_again(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    a.to_head(PAST_GRACE)
    assert a.tick(mine=False) == "asked"
    assert len(a.handed()) == 1
    a.broker.place_by(a.net.chain.head + 1, OFFER, ASSIGNED)
    a.net.chain.mine()
    a.to_head(a.net.chain.head + 6)
    assert len(a.handed()) == 1 and len(a.mined(status=0)) == 1 and a.mined() == []
    assert a.file.record is None
    assert said(caplog, f"Another sender placed first on reservation {RESERVATION}") == 1
    assert [run[0] for run in a.net.runs] == [a.broker.state(a.net.chain.head)["successor"]]


def test_the_node_holding_an_order_of_its_own_makes_no_call(tmp_path):
    a = Acceptor(tmp_path)
    a.busy = True
    a.to_head(PAST_GRACE + 10)
    assert a.broker_calls() == [] and a.handed() == []


def test_a_process_started_again_with_the_place_out_hands_it_once(tmp_path):
    a = Acceptor(tmp_path)
    a.to_head(PAST_GRACE)
    assert a.tick(mine=False) == "asked"
    a.restart()
    a.to_head(a.net.chain.head + 4)
    assert len(a.handed()) == 1 and len(a.mined()) == 1


# ------------------------------------------------------- a switch with none placed

# A grace of 200 s (40 blocks): the due moment's grace ends at block 1120,
# after the announced order's result in block 1105, inside its window.
SWITCH_PARAMS = {"brokerGraceSeconds": 200}
LANDED = 1105
# The first head more than twice the grace past block 1105: 81 blocks of 5 s.
TURN = LANDED + 81


def switched(folder, **broker):
    a = Acceptor(folder, params=SWITCH_PARAMS, **broker)
    a.to_head(LANDED - 1)
    a.broker.result(ANNOUNCED, LANDED)
    return a


def test_a_result_inside_the_window_with_none_placed_gets_the_place_that_applies_the_switch_then_the_nodes_place(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = switched(tmp_path)
    while a.net.chain.head < TURN:
        assert a.tick() in ("broker's grace", keeper_place.NONE, None)
    assert a.handed() == [] and STAND_KEY not in a.file.record["sends"].values()
    assert a.tick() == "asked"
    a.to_head(a.net.chain.head + 2)
    (switch,) = a.mined()
    assert switch["block"] == TURN + 1
    s = a.broker.state(a.net.chain.head)
    assert s["current"] is None and s["switchFrom"] == ANNOUNCED and a.file.record is not None
    assert said(caplog, "that places no order is mined in block") == 1
    # The node's own place, a grace after the switch's block.
    while a.net.queue.status(PLACE_KEY) is None:
        assert a.tick() in ("broker's grace", "asked")
    assert a.net.chain.time_of(a.net.chain.head - 1) > a.net.chain.time_of(TURN + 1) + 200
    a.to_head(a.net.chain.head + 6)
    assert len(a.mined()) == 2 and a.file.record is None
    assert a.broker.state(a.net.chain.head)["current"] == a.net.runs[0][0]
    assert a.net.queue.status(STAND_KEY) is None and a.handed("place")[0]["hash"] == switch["hash"]


def test_the_assigned_brokers_place_that_applies_the_switch_meanwhile_leaves_the_node_nothing_to_send(tmp_path):
    a = switched(tmp_path)
    a.to_head(LANDED + 20)
    assert a.broker.place_by(LANDED + 21, OFFER, ASSIGNED)[0] == "order"
    a.to_head(TURN + 10)
    assert a.handed() == [] and a.file.record is None
    assert [run[0] for run in a.net.runs] == [a.broker.state(a.net.chain.head)["current"]]


def test_rankedoffers_not_naming_the_nodes_offer_sends_no_place_that_applies_the_switch(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = switched(tmp_path)
    a.broker.ranked = []
    a.to_head(TURN + 10)
    assert a.handed() == [] and said(caplog, "does not name the node's offer") == 1


def test_the_reservations_end_inside_the_grace_sends_no_place_that_applies_the_switch(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = switched(tmp_path)
    a.broker.end = a.net.chain.time_of(TURN) + 100
    a.to_head(TURN + 10)
    assert a.handed() == [] and said(caplog, "within the broker's grace of 200 s") == 1


# ----------------------------------------------------------------- the ends

def test_a_voided_acceptance_ends_the_record(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    a.to_head(DUE - 5)
    a.broker.write(a.net.chain.head, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", MEMBER))
    a.net.chain.emit(OWNER, "HandoverAcceptanceVoided", a.net.chain.head, id=RESERVATION, orderId=ANNOUNCED,
                     successorNode=NODE)
    a.to_head(DUE + 2)
    assert a.file.record is None and a.handed() == []
    assert said(caplog, "is voided (HandoverAcceptanceVoided): the node holds nothing for it") == 1


def test_handover_not_served_ends_the_record_at_error(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    a.to_head(DUE + 1)
    a.broker.write(a.net.chain.head, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", "0x" + "00" * 20))
    a.net.chain.emit(OWNER, "NodeSwapped", a.net.chain.head, id=RESERVATION, orderId=ANNOUNCED, dproc=NODE,
                     reason=acceptance.HANDOVER_NOT_SERVED, excludedUntil=0)
    a.to_head(DUE + 4)
    assert a.file.record is None
    (line,) = [r for r in caplog.records if "as HANDOVER_NOT_SERVED" in r.getMessage()]
    assert line.levelno == logging.ERROR


def test_another_acceptor_with_no_log_ends_the_record_as_a_window_closed_with_no_hand_over(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    a.to_head(DUE + 1)
    a.broker.write(a.net.chain.head, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", MEMBER))
    a.to_head(DUE + 3)
    assert a.file.record is None
    assert said(caplog, "closed with no hand-over to the node") == 1


def test_a_record_not_of_its_form_is_none(tmp_path):
    path = tmp_path / "acceptance.json"
    path.write_text('{"pox": "%s", "record": {"broker": "nobody", "reservation": 1}}' % POX)
    assert acceptance.AcceptanceFile(path, POX).record is None
    path.write_text('{"pox": "0x%s", "record": null}' % ("ab" * 20))
    assert acceptance.AcceptanceFile(path, POX).record is None
