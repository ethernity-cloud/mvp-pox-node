"""The place of the acceptor of a hand-over (keeper_place.AcceptorPlace) on
the record of its acceptance (acceptance.AcceptanceFile, written here as
the acceptance's look writes it), on the placement's stand-in
(placement_net.Net: the PoX, the node's queue and its placement, which
finds and runs an order another party placed) with a reservation broker
stand-in at the announced order's data owner (broker_net.Broker): before
the due block no call to the broker; from it the place read by eth_call at
each pass and sent at the due block's pass with the node's one offer and
the window's strings, mined, the order found and run; a place of the
assigned broker or of a member under a placement notice meanwhile; an
allocation that does not cover the order: nothing asked, "allocation
exhausted" once the broker's place records the wait, and after a top-up
the node's place; the strings of the version below; "not the acceptor"
under another wallet's notice a grace old; "node paused"; a place lost in
a race; the node holding an order; a process started again with the place
out; a record that names a placement notice: the place read before its due
block and handed again after three reverted sends; a place mined that
placed no order; a record that names a send of a kind no more asked; the announced order ended by a verdict in its window;
the announced order's result inside its window with none placed: one place
applies the switch and places the order, after a top-up where the
allocation was short; that place of the assigned broker meanwhile; the
record's ends by a voided acceptance, by HANDOVER_NOT_SERVED and by another
acceptor."""
import logging

import pytest
from eth_abi import decode

import acceptance
import keeper_place
import sends
from broker_net import ASSIGNED, RESERVATION, STRINGS, Broker, table_of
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
# stand-in's 5 s a block: the due block FROM - 20; a notice of another
# wallet is a grace and its 12 blocks old 13 blocks after it.
PARAMS = {"brokerGraceSeconds": 60, "blockMillis": 5000, "handoverPrepSeconds": 100}
DUE = FROM - 20
PLACE_KEY = f"acceptorPlace:{RESERVATION}:{ANNOUNCED}"
STAND_KEY = f"acceptorStand:{RESERVATION}:{ANNOUNCED}"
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


def test_before_the_due_block_nothing_is_read_of_the_broker_then_the_place_goes_at_the_due_blocks_pass(tmp_path,
                                                                                                      caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    a.to_head(DUE)
    assert a.broker_calls() == []
    assert a.tick() == "asked"
    assert a.file.record["sends"] == {keeper_place.PLACE: PLACE_KEY}
    assert a.broker_calls().count("place") == 1
    a.to_head(a.net.chain.head + 2)
    (place,) = a.mined()
    assert place["block"] == DUE + 1 and place["to"].lower() == OWNER.lower()
    contract = a.net.chain.contracts[OWNER.lower()]
    entry = contract.functions[bytes.fromhex(place["data"][2:10])]
    args = decode(["uint256", "uint256[]", "string", "string", "string"], bytes.fromhex(place["data"][10:]))
    assert entry["name"] == "place" and args == (RESERVATION, (OFFER,)) + STRINGS
    order = a.broker.state(a.net.chain.head)["successor"]
    assert [name for name, _ in a.broker.logs_of(place["hash"])] == ["OrderPlaced", "KeeperRefunded"]
    assert said(caplog, f"The node's place on reservation {RESERVATION} is mined in block {DUE + 1}: order "
                        f"{order} is placed on its offer; the broker credited {TABLE.gPlace * 10**9} wei") == 1
    a.to_head(a.net.chain.head + 4)
    assert [run[0] for run in a.net.runs] == [order]
    assert a.file.record is None
    assert said(caplog, f"is served: order {order} of the reservation is placed on the node's offer") == 1


@pytest.mark.parametrize("sender", [ASSIGNED, MEMBER], ids=["the assigned broker", "a member under a notice"])
def test_a_place_of_another_sender_meanwhile_sends_nothing_and_the_nodes_order_is_found(tmp_path, sender):
    a = Acceptor(tmp_path)
    a.busy = True
    a.to_head(DUE - 1)
    at = DUE
    if sender == MEMBER:
        assert a.broker.place_by(DUE, None, MEMBER)[0] == "noted"
        at = DUE + 13
        a.to_head(at - 1)
        assert a.broker.place_by(at - 1, OFFER, MEMBER) == ("revert", "broker's grace")
    assert a.broker.place_by(at, OFFER, sender)[0] == "order"
    a.to_head(at)
    a.busy = False
    a.to_head(at + 6)
    assert a.handed() == [] and a.net.queue.status(PLACE_KEY) is None
    assert [run[0] for run in a.net.runs] == [a.broker.state(at)["successor"]]
    assert a.file.record is None


def test_an_allocation_short_of_the_order_at_the_due_block_asks_nothing_until_a_top_up(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path, allocation=10**18, escrow=5 * 10**18)
    a.to_head(DUE)
    for _ in range(6):
        assert a.tick() == keeper_place.NONE
    assert a.handed() == [] and a.file.record["sends"] == {}
    assert said(caplog, f"The broker answers the node's place on reservation {RESERVATION} with no order: nothing is "
                        f"asked, and the place is read again at each pass") == 1
    a.broker.top_up(a.net.chain.head + 1, 10 * 10**18)
    a.tick()
    assert a.tick() == "asked"
    a.to_head(a.net.chain.head + 6)
    assert len(a.mined()) == 1 and a.file.record is None
    assert [run[0] for run in a.net.runs] == [a.broker.state(a.net.chain.head)["successor"]]


def test_the_brokers_place_at_the_due_block_records_the_wait_and_the_acceptor_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path, allocation=10**18, escrow=5 * 10**18)
    a.to_head(DUE - 1)
    assert a.broker.place_by(DUE, OFFER, ASSIGNED)[:2] == ("none", "exhausted")
    a.to_head(DUE + 20)
    assert a.handed() == [] and a.file.record["sends"] == {}
    assert said(caplog, "'allocation exhausted'") == 1


def test_a_place_mined_after_the_allocation_fell_short_placed_no_order_and_the_place_is_read_again(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path, allocation=10**18)
    a.to_head(DUE)
    assert a.tick(mine=False) == "asked"
    a.broker.escrow = 5 * 10**18
    a.net.chain.mine()
    a.to_head(a.net.chain.head + 3)
    (place,) = a.mined()
    assert [name for name, _ in a.broker.logs_of(place["hash"])] == ["Exhausted"]
    assert a.file.record is not None
    assert said(caplog, f"is mined in block {place['block']}: it placed no order (its receipt names no credit); the "
                        f"acceptance stands and the place is read again at the next pass") == 1
    assert said(caplog, "is placed on its offer") == 0
    assert said(caplog, "'allocation exhausted'; it is read again at the next pass") == 1


def test_a_record_that_names_the_place_that_stands_among_its_sends_is_a_record_and_nothing_is_asked_under_it(tmp_path):
    a = Acceptor(tmp_path, record={"sends": {"acceptorStand": STAND_KEY}}, allocation=10**18, escrow=5 * 10**18)
    assert a.file.record["sends"] == {"acceptorStand": STAND_KEY}
    a.to_head(DUE + 10)
    assert a.handed() == [] and a.net.queue.status(STAND_KEY) is None
    assert a.file.record["sends"] == {"acceptorStand": STAND_KEY}


def test_the_announced_order_ended_by_a_verdict_in_its_window_asks_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    a.busy = True
    a.to_head(FROM + 4)
    a.broker.verdict(ANNOUNCED, FROM + 5)
    a.to_head(FROM + 6)
    a.busy = False
    for _ in range(8):
        assert a.tick() == keeper_place.NOTED
    assert a.handed() == [] and a.net.queue.status(PLACE_KEY) is None
    assert said(caplog, f"The broker answers the node's place on reservation {RESERVATION} with its placement notice: "
                        f"the placement due names the node its acceptor no more") == 1


def test_the_strings_of_the_version_below_are_tried_when_the_broker_refuses_the_records(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    other = ("v3:another:etny-nodenithy-testnet-pox20:x:y:certificate", "v3:other-code", "v4:other-input")
    a = Acceptor(tmp_path, record={"version": 2}, versions={1: STRINGS, 2: other})
    a.to_head(DUE)
    assert a.tick() == keeper_place.STRINGS
    assert a.tick() == "asked"
    a.to_head(a.net.chain.head + 2)
    (place,) = a.mined()
    assert decode(["uint256", "uint256[]", "string", "string", "string"], bytes.fromhex(place["data"][10:]))[2:] \
        == STRINGS


def test_a_version_below_whose_strings_are_no_text_is_passed_over_with_no_call(tmp_path, caplog):
    """The broker refuses the strings of the record's version 3, version 2
    holds a byte of no encoding, and the placement is posted from version
    1."""
    caplog.set_level(logging.INFO)
    other = ("v3:another:etny-nodenithy-testnet-pox20:x:y:certificate", "v3:other-code", "v4:other-input")
    no_text = (STRINGS[0], STRINGS[1].encode() + b"\xff", STRINGS[2])
    a = Acceptor(tmp_path, record={"version": 3}, versions={1: STRINGS, 2: no_text, 3: other})
    a.to_head(DUE)
    assert [a.tick() for _ in range(3)] == [keeper_place.STRINGS, keeper_place.STRINGS, "asked"]
    a.to_head(a.net.chain.head + 2)
    (place,) = a.mined()
    assert decode(["uint256", "uint256[]", "string", "string", "string"], bytes.fromhex(place["data"][10:]))[2:] \
        == STRINGS
    assert said(caplog, "a read gave no answer") == 0


def test_the_versions_are_tried_down_to_the_first_and_then_from_the_records_again(tmp_path, caplog):
    """The broker posts the placement from a version above the record's: the
    record's version 2 and version 1 are refused, and version 2 comes
    again."""
    caplog.set_level(logging.INFO)
    others = {v: (f"v3:a{v}:etny-nodenithy-testnet-pox20:x:y:certificate", f"v3:c{v}", f"v4:i{v}") for v in (1, 2)}
    a = Acceptor(tmp_path, record={"version": 2}, versions={**others, 3: STRINGS}, version=3)
    a.to_head(DUE)
    contract = a.net.chain.contracts[OWNER.lower()]
    a.net.chain.requests.clear()
    for _ in range(5):
        assert a.tick() == keeper_place.STRINGS
    placed = []
    for method, params in a.net.chain.requests:
        entry = contract.functions.get(bytes.fromhex(params[0]["data"][2:10])) if method == "eth_call" and str(
            params[0].get("to", "")).lower() == OWNER.lower() else None
        if entry is not None and entry["name"] == "place":
            placed.append(decode(["uint256", "uint256[]", "string", "string", "string"],
                                 bytes.fromhex(params[0]["data"][10:]))[2:])
    assert placed == [others[2], others[1], others[2], others[1], others[2]]
    assert said(caplog, f"The broker refuses the strings of template versions 2 down to 1 of reservation "
                        f"{RESERVATION} for the node's place; they are tried again from version 2") == 1
    assert said(caplog, "a read gave no answer") == 0 and a.handed() == []


def test_not_the_acceptor_ends_the_record_and_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path, record={"accepted": None}, acceptor=OTHER_NODE)
    a.to_head(DUE - 1)
    assert a.broker.place_by(DUE, None, MEMBER)[0] == "noted"
    a.to_head(DUE + 13)
    assert a.tick() == "ended"
    assert a.file.record is None and a.handed() == []
    assert said(caplog, "'not the acceptor': its acceptance of the hand-over of order 41 was taken") == 1
    calls = len(a.broker_calls())
    a.to_head(a.net.chain.head + 3)
    assert len(a.broker_calls()) == calls


def test_node_paused_is_said_once_and_read_again_at_each_pass(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path, faults={NODE: "node paused"})
    a.to_head(DUE)
    for _ in range(4):
        assert a.tick() == "node paused"
    assert a.handed() == [] and said(caplog, "'node paused'; it is read again at the next pass") == 1
    a.broker.faults = {}
    assert a.tick() == "asked"


def test_a_place_lost_to_another_senders_place_reverts_once_and_is_not_asked_again(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    a.to_head(DUE)
    assert a.tick(mine=False) == "asked"
    assert len(a.handed()) == 1
    a.broker.place_by(a.net.chain.head + 1, OFFER, ASSIGNED)
    a.net.chain.mine()
    a.to_head(a.net.chain.head + 6)
    assert len(a.handed()) == 1 and len(a.mined(status=0)) == 1 and a.mined() == []
    assert a.file.record is None
    assert said(caplog, f"The node's place of reservation {RESERVATION} had reverted; an order of the reservation is "
                        f"placed on the node's offer, and the place is not asked again") == 1
    assert [run[0] for run in a.net.runs] == [a.broker.state(a.net.chain.head)["successor"]]


def test_nothing_to_place_after_a_reverted_place_is_said_as_the_brokers_answer_and_names_no_sender(tmp_path, caplog):
    """The node's place reverts, and the holder pauses the reservation: the
    broker answers "nothing to place" with no order placed."""
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    outcome = a.net.chain.outcome
    a.net.chain.outcome = lambda t: 0 if t["name"] == "place" else outcome(t)
    a.to_head(DUE)
    assert a.tick() == "asked"
    a.broker.set_state(a.net.chain.head + 1, 2)
    a.to_head(a.net.chain.head + 6)
    assert a.file.record["reverts"] == 1 and len(a.handed()) == 1
    assert said(caplog, f"The broker answers the node's place on reservation {RESERVATION} 'nothing to place' after the "
                        f"node's place reverted: it is not asked while the broker answers so") == 1
    assert said(caplog, "nother sender") == 0


def test_the_node_holding_an_order_of_its_own_makes_no_call(tmp_path):
    a = Acceptor(tmp_path)
    a.busy = True
    a.to_head(DUE + 10)
    assert a.broker_calls() == [] and a.handed() == []


def test_a_process_started_again_with_the_place_out_hands_it_once(tmp_path):
    a = Acceptor(tmp_path)
    a.to_head(DUE)
    assert a.tick(mine=False) == "asked"
    a.restart()
    a.to_head(a.net.chain.head + 4)
    assert len(a.handed()) == 1 and len(a.mined()) == 1


# ------------------------------------------------------------- under a notice

def test_a_record_that_names_a_placement_notice_reads_the_place_before_its_due_block(tmp_path):
    a = Acceptor(tmp_path, record={"dueBlock": DUE + 30, "noticed": DUE - 2})
    a.to_head(DUE)
    assert a.tick() == "asked"
    a.to_head(DUE + 4)
    (place,) = a.mined()
    assert place["block"] == DUE + 1 and a.file.record is None


def test_a_record_that_names_no_placement_notice_reads_nothing_before_its_due_block(tmp_path):
    a = Acceptor(tmp_path, record={"dueBlock": DUE + 30})
    a.to_head(DUE + 30)
    assert a.broker_calls() == [] and a.handed() == []


@pytest.mark.parametrize("record, handed", [({"reverts": 3, "noticed": DUE - 2}, 1), ({"reverts": 3}, 0)],
                         ids=["a notice named", "no notice named"])
def test_three_reverted_places_stop_the_place_only_while_the_record_names_no_notice(tmp_path, record, handed):
    a = Acceptor(tmp_path, record=record)
    a.to_head(DUE + 4)
    assert len(a.handed()) == handed


# ------------------------------------------------------- a switch with none placed

# The announced order's result in block 1105, inside its window.
LANDED = 1105


def switched(folder, **broker):
    """The node held back from its place by an order of its own until the
    announced order's result landed in block LANDED with none placed."""
    a = Acceptor(folder, **broker)
    a.busy = True
    a.to_head(LANDED - 1)
    a.broker.result(ANNOUNCED, LANDED)
    a.to_head(LANDED + 1)
    a.busy = False
    return a


def test_a_result_inside_the_window_with_none_placed_gets_one_place_that_applies_the_switch_and_places_the_order(
        tmp_path):
    a = switched(tmp_path)
    assert a.tick() == "asked"
    a.to_head(a.net.chain.head + 2)
    (place,) = a.mined()
    s = a.broker.state(place["block"])
    assert s["windows"][ANNOUNCED]["switched"] and s["current"] not in (None, ANNOUNCED)
    a.to_head(a.net.chain.head + 6)
    assert len(a.handed()) == 1 and a.file.record is None
    assert a.broker.state(a.net.chain.head)["current"] == a.net.runs[0][0]


def test_a_result_inside_the_window_with_none_placed_and_the_allocation_short_asks_nothing_until_a_top_up(tmp_path):
    a = switched(tmp_path, allocation=10**18, escrow=5 * 10**18)
    # More than twice the broker's grace of 60 s past the result's block.
    for _ in range(30):
        assert a.tick() == keeper_place.NONE
    assert a.handed() == []
    a.broker.top_up(a.net.chain.head + 1, 10 * 10**18)
    a.tick()
    assert a.tick() == "asked"
    a.to_head(a.net.chain.head + 6)
    (place,) = a.mined()
    s = a.broker.state(place["block"])
    assert s["windows"][ANNOUNCED]["switched"] and s["current"] not in (None, ANNOUNCED)
    assert a.file.record is None and [run[0] for run in a.net.runs] == [s["current"]]


def test_the_assigned_brokers_place_that_applies_the_switch_meanwhile_leaves_the_node_nothing_to_send(tmp_path):
    a = Acceptor(tmp_path)
    a.busy = True
    a.to_head(LANDED - 1)
    a.broker.result(ANNOUNCED, LANDED)
    a.to_head(LANDED + 20)
    assert a.broker.place_by(LANDED + 21, OFFER, ASSIGNED)[0] == "order"
    a.to_head(LANDED + 21)
    a.busy = False
    a.to_head(LANDED + 30)
    assert a.handed() == [] and a.file.record is None
    assert [run[0] for run in a.net.runs] == [a.broker.state(a.net.chain.head)["current"]]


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
    a.to_head(DUE - 1)
    a.broker.write(a.net.chain.head, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", "0x" + "00" * 20))
    a.net.chain.emit(OWNER, "NodeSwapped", a.net.chain.head, id=RESERVATION, orderId=ANNOUNCED, dproc=NODE,
                     reason=acceptance.HANDOVER_NOT_SERVED, excludedUntil=0)
    a.to_head(DUE + 2)
    assert a.file.record is None and a.handed() == []
    (line,) = [r for r in caplog.records if "as HANDOVER_NOT_SERVED" in r.getMessage()]
    assert line.levelno == logging.ERROR


def test_another_acceptor_with_no_log_ends_the_record_as_a_window_closed_with_no_hand_over(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    a = Acceptor(tmp_path)
    a.to_head(DUE - 1)
    a.broker.write(a.net.chain.head, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", MEMBER))
    a.to_head(DUE + 2)
    assert a.file.record is None and a.handed() == []
    assert said(caplog, "closed with no hand-over to the node") == 1


def test_a_record_not_of_its_form_is_none(tmp_path):
    path = tmp_path / "acceptance.json"
    path.write_text('{"pox": "%s", "record": {"broker": "nobody", "reservation": 1}}' % POX)
    assert acceptance.AcceptanceFile(path, POX).record is None
    path.write_text('{"pox": "0x%s", "record": null}' % ("ab" * 20))
    assert acceptance.AcceptanceFile(path, POX).record is None
