"""The node's place on a reservation in which it holds no acceptance
(keeper_place.ReservationLook) on the placement's stand-in
(placement_net.Net) with the reservation broker the PoX names stand-in
(broker_net.Broker): twenty reservations, eight ids a look and every id
reached in three looks, a version's strings read once; the placement due
followed from the first look at its due block, a booking not applied
leaving it found; the assigned broker silent: the place that records the
broker's placement notice one grace after the first sight, the place of
the order at the first head the broker answers one, each four blocks a
place of rankedOffers later, the order placed with the notice's credit and
the place's; another wallet's notice standing at the first sight; the
assigned broker's place between the two; a notice that stands no more and
the bound of the places that record one; the assigned broker's held
rewards empty; a place mined that placed nothing; a placement that names
another node its acceptor, and the grace counted from the first look that
ranks the node's offer after that acceptance ended; the holder's
allowance after a new template version; an offer rankedOffers does not
name; placed by another meanwhile; the strings of the version before the
current one; an answer of no order; the image wanted and refused; a
trustedzone whose integration test has not passed, then has; no look
while an acceptance stands, an order is held or a reason stands; the look
once a minute; a process started again between the notice and the place
and with the place out; a keeper.json following without the notice's
members; the order so placed found and run."""
import json
import logging

import pytest
from eth_utils import keccak

import keeper_place
import placement
import pox_client
import sends
import utils
from broker_net import ASSIGNED, NONE, RESERVATION, ZERO, Broker, table_of
from placement_net import NAMED, NODE, OFFER, POX, Net as PlacementNet
from rows_net import gas_words

BROKER = "0x" + "b0" * 20
OTHER_NODE = "0x" + "a9" * 20
ACCEPTOR = "0x" + "a8" * 20
MEMBER = "0x" + "a7" * 20
ANNOUNCED = 41
FROM, TO = 1100, 1150
DAY = 86400
PARAMS = {"brokerGraceSeconds": 60, "blockMillis": 5000, "handoverPrepSeconds": 100}
TABLE = table_of(gas_words("bloxberg_testnet"))
# The due block FROM - 20; the node's place that records the notice from
# one grace past it by the broker's count (13 blocks of 5 s), mined in the
# next block; the broker answers the node an order once the notice is more
# than a grace old and its 12 blocks past (13 blocks after it).
DUE = FROM - 20
TURN = DUE + 13
NOTICED = TURN + 1
ORDERED = NOTICED + 13
LOG = logging.getLogger("test-reservation-look")
CIDS = [utils.unixfs_cid(b"a template's %s" % name) for name in (b"tree", b"compose", b"challenge", b"code", b"input")]
TEMPLATE = (f"v3:{CIDS[0]}:etny-nodenithy-testnet-pox20:{CIDS[1]}:{CIDS[2]}:certificate", f"v3:{CIDS[3]}",
            f"v4:{CIDS[4]}")


class Keeper:
    """The node's placement net, the broker the PoX names whose current
    order ANNOUNCED of another node has the window FROM to TO recorded and
    no acceptor (or `current` and `window`), and the node's reservation look
    over keeper.json."""

    def __init__(self, folder, current=ANNOUNCED, window=(FROM, TO), **broker):
        self.folder = folder
        self.net = net = PlacementNet(folder)
        net.others = True
        self.request = net.add(reserved=True)
        net.tick()
        now = net.chain.time_of(net.chain.head)
        values = dict(pox_answers=False, results=True, params=PARAMS, versions={1: TEMPLATE},
                      offers={OFFER: (NODE, 250), 201: (OTHER_NODE, 250)},
                      gflops={ANNOUNCED: 250}, end=now + 30 * DAY, table=TABLE,
                      placed=lambda offer, node, block: net.at("broker", request=self.request, block=block),
                      next_order=lambda block: len(net.state(block)["orders"]))
        values.update(broker)
        self.broker = Broker(net.chain, BROKER, POX, NAMED["pricing"], {ANNOUNCED: OTHER_NODE}, current, window,
                             **values)
        self.accepting = False
        self.holding = ()
        self.content = (placement.HELD, None)
        self.trustedzone = None
        self.force = True
        self.new_look()

    def new_look(self):
        net = self.net
        self.look = keeper_place.ReservationLook(
            NODE, net.client, net.sender, keeper_place.KeeperFile(self.folder / "keeper.json", POX), LOG, BROKER, True,
            lambda: OFFER, lambda: net.placement.order is not None or net.placement.placing is not None,
            lambda: self.accepting, lambda m1: self.trustedzone, lambda strings: self.content, net.clock)

    def restart(self):
        self.net.restart()
        self.new_look()

    def tick(self, mine=True):
        net = self.net
        net.placement.tick()
        if self.force:
            self.look.look_at = None
        found = self.look.tick(lambda: self.holding)
        net.queue.step()
        net.chain.mine(take=mine)
        net.clock.t += sends.PASS_SECONDS + 1
        return found

    def to_head(self, head):
        while self.net.chain.head < head:
            self.tick()

    def place_calls(self):
        """The ids of the place eth_calls asked of the broker, in order."""
        contract = self.net.chain.contracts[BROKER.lower()]
        found = []
        for method, p in self.net.chain.requests:
            if method == "eth_call" and str(p[0].get("to", "")).lower() == BROKER.lower():
                data = bytes.fromhex(p[0]["data"][2:])
                if contract.functions[data[:4]]["name"] == "place":
                    found.append(int.from_bytes(data[4:36], "big"))
        return found

    def handed(self):
        return list({t["hash"]: t for t in self.net.chain.handed if t["name"] == "place"}.values())

    def mined(self, status=1):
        return [t for t in self.net.chain.mined if t["name"] == "place" and t["status"] == status]

    def follow(self):
        return self.look.file.follows.get(RESERVATION)


def said(caplog, text):
    return len([r for r in caplog.records if text in r.getMessage()])


# The line of a following that ends on the broker's "nothing to place", up to
# the block it was read at.
NOTHING = f"The broker answers the node's place on reservation {RESERVATION} 'nothing to place' at block"


def notice_key(n, head=DUE):
    return f"keeperNotice:{RESERVATION}:{head}:{n}"


def test_twenty_reservations_are_read_eight_ids_a_look_every_id_in_three_looks_a_versions_strings_once(tmp_path):
    k = Keeper(tmp_path, reservations=20)
    looks = [k.tick() for _ in range(3)]
    assert looks == [list(range(8)), list(range(8, 16)), [16, 17, 18, 19, 0, 1, 2, 3]]
    assert sorted(set(k.place_calls())) == list(range(20))
    logged = "0x" + keccak(text="TemplateLogged(uint256,uint16,bytes32,string,string,string)").hex()
    ids = [int(p[0]["topics"][1], 16) for m, p in k.net.chain.requests
           if m == "eth_getLogs" and p[0]["topics"][0] == logged]
    assert sorted(ids) == list(range(20))


def test_the_placement_due_is_followed_from_the_first_look_at_its_due_block(tmp_path):
    k = Keeper(tmp_path)
    k.to_head(DUE)
    assert k.look.file.follows == {}
    k.tick()
    assert k.follow() == {"head": DUE, "version": 1, "current": [True, ANNOUNCED], "reverts": 0, "ordered": None,
                          "notices": 0, "noticed": None}


def test_a_booking_not_applied_leaves_the_placement_found(tmp_path):
    k = Keeper(tmp_path)
    k.broker.booking(k.net.chain.head + 1)
    k.to_head(DUE + 1)
    assert RESERVATION in k.look.file.follows


def test_the_assigned_broker_silent_the_node_records_the_notice_then_places_the_order_a_grace_and_its_blocks_later(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.to_head(DUE + 1)
    assert said(caplog, f"The placement of reservation {RESERVATION} is due at block {DUE} and the broker takes the "
                        f"node's place under a placement notice alone: the node's place that records the notice goes "
                        f"from block {TURN} plus 4 blocks") == 1
    while k.net.chain.head < TURN:
        k.tick()
        assert k.handed() == []
    k.tick()
    assert said(caplog, f"that records the broker's placement notice is asked of the queue as {notice_key(0)} at block "
                        f"{TURN}, the node at place 0 of rankedOffers") == 1
    k.to_head(NOTICED + 2)
    (notice,) = k.mined()
    assert notice["block"] == NOTICED
    assert k.broker.logs_of(notice["hash"]) == [
        ("OrderNoticed", {"id": RESERVATION, "orderId": NONE, "reason": 9, "keeper": NODE.lower()})]
    assert k.follow()["notices"] == 1 and k.follow()["noticed"] == NOTICED
    assert said(caplog, f"is mined in block {NOTICED}: it recorded the broker's placement notice and placed no order; "
                        f"its receipt names no credit") == 1
    while k.net.chain.head < ORDERED:
        assert k.tick() is not None
        assert len(k.handed()) == 1
    k.tick()
    assert k.follow()["ordered"] == ORDERED
    k.to_head(ORDERED + 4)
    (_, place) = k.mined()
    assert place["block"] == ORDERED + 1
    logs = k.broker.logs_of(place["hash"])
    assert [name for name, _ in logs] == ["BrokerMissed", "OrderPlaced", "KeeperRefunded", "KeeperRefunded"]
    assert logs[0][1]["keeper"].lower() == NODE.lower() and logs[0][1]["broker"].lower() == ASSIGNED
    credits = [args["amountWei"] for name, args in logs if name == "KeeperRefunded"
               and args["keeper"].lower() == NODE.lower()]
    assert credits == [TABLE.gContest * 10**9, TABLE.gPlace * 10**9]
    order = logs[1][1]["orderId"]
    assert k.look.file.follows == {}
    assert said(caplog, f"is mined in block {ORDERED + 1}: order {order} is placed on its offer; the broker credited "
                        f"{credits[0]} wei, then {credits[1]} wei of the token to the node's wallet") == 1
    k.to_head(k.net.chain.head + 4)
    assert [run[0] for run in k.net.runs] == [order]


@pytest.mark.parametrize("ranked, place", [([OFFER], 0), ([201, 202, OFFER], 2)], ids=["place 0", "place 2"])
def test_each_of_the_two_places_goes_four_blocks_a_place_of_ranked_offers_later(tmp_path, ranked, place):
    k = Keeper(tmp_path)
    k.broker.ranked = ranked
    while k.net.chain.head < TURN + 4 * place:
        k.tick()
        assert k.handed() == []
    k.tick()
    k.to_head(TURN + 4 * place + 3)
    (notice,) = k.mined()
    assert notice["block"] == TURN + 4 * place + 1
    ordered = notice["block"] + 13
    while k.net.chain.head < ordered + 4 * place:
        k.tick()
        assert len(k.handed()) == 1
    k.to_head(ordered + 4 * place + 3)
    (_, sent) = k.mined()
    assert sent["block"] == ordered + 4 * place + 1


def test_another_wallets_notice_standing_at_the_first_sight_leaves_the_node_the_place_of_the_order(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.to_head(DUE - 1)
    assert k.broker.place_by(DUE, 201, MEMBER)[0] == "noted"
    k.to_head(DUE + 13)
    assert k.look.file.follows == {}
    k.tick()
    assert k.follow()["ordered"] == DUE + 13
    k.to_head(DUE + 18)
    (place,) = k.mined()
    assert place["block"] == DUE + 14 and len(k.handed()) == 1
    assert said(caplog, f"The placement of reservation {RESERVATION} is due at block {DUE + 13} and the broker answers "
                        f"the node's place an order") == 1
    assert said(caplog, "that records the broker's placement notice is asked") == 0


def test_the_assigned_brokers_place_after_the_nodes_notice_ends_the_following(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.to_head(NOTICED + 2)
    assert len(k.mined()) == 1
    assert k.broker.place_by(k.net.chain.head + 1, 201, ASSIGNED)[0] == "order"
    k.to_head(ORDERED + 10)
    assert len(k.handed()) == 1 and k.look.file.follows == {}
    assert said(caplog, "it recorded the broker's placement notice and placed no order") == 1
    assert said(caplog, NOTHING) == 1


def test_a_notice_that_stands_no_more_is_recorded_again_up_to_the_bound(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    for n in range(sends.SENDS_OF_ONE_MAX):
        for _ in range(200):
            if k.net.queue.status(notice_key(n)) is not None:
                break
            k.tick()
        k.to_head(k.net.chain.head + 3)
        assert k.follow()["notices"] == n + 1
        k.broker.end_notice(k.net.chain.head + 1)
    bound = (f"that record the broker's placement notice were sent {sends.SENDS_OF_ONE_MAX} times; the node follows "
             f"it no more")
    for _ in range(4):
        if said(caplog, bound):
            break
        k.tick()
    assert len(k.mined()) == sends.SENDS_OF_ONE_MAX and said(caplog, bound) == 1
    k.tick()
    # The reservation is followed again from a later first sight, its own
    # grace before the next place.
    head = k.follow()["head"]
    while k.net.chain.head < head + 13:
        k.tick()
        assert len(k.handed()) == sends.SENDS_OF_ONE_MAX


def test_the_assigned_brokers_held_rewards_empty_credit_the_place_alone(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path, held=0)
    k.to_head(ORDERED + 4)
    (_, place) = k.mined()
    credits = [args["amountWei"] for name, args in k.broker.logs_of(place["hash"]) if name == "KeeperRefunded"]
    assert credits == [TABLE.gPlace * 10**9]
    assert said(caplog, f"is placed on its offer; the broker credited {TABLE.gPlace * 10**9} wei of the token to the "
                        f"node's wallet") == 1


def test_a_place_mined_that_placed_no_order_keeps_the_following_and_the_next_call_decides(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.to_head(ORDERED)
    k.tick(mine=False)
    assert k.net.queue.status(f"keeperPlace:{RESERVATION}:{DUE}") is not None
    k.broker.escrow = 10**31
    k.net.chain.mine()
    k.net.queue.step()
    k.force = False
    k.look.look_at = k.net.clock() + 10**6
    k.tick()
    assert k.follow() is not None
    (_, place) = k.mined()
    assert [name for name, _ in k.broker.logs_of(place["hash"])] == ["Exhausted"]
    assert said(caplog, "it placed no order and recorded no placement notice (its receipt names no credit); the "
                        "broker's answer at the next look decides") == 1
    k.force = True
    k.tick()
    assert k.look.file.follows == {}
    assert said(caplog, "'allocation exhausted': the node follows it no more") == 1
    assert said(caplog, "is placed on its offer") == 0


def test_a_placement_that_names_another_node_its_acceptor_is_not_followed(tmp_path):
    k = Keeper(tmp_path, acceptor=ACCEPTOR, offers={OFFER: (NODE, 250), 202: (ACCEPTOR, 250)})
    k.to_head(DUE + 30)
    assert k.look.file.follows == {} and k.handed() == []
    assert k.net.client.view("rankedOffers", RESERVATION, False, 0, 256, block=k.net.chain.head, at=BROKER) == [202]


def test_the_nodes_grace_counts_from_the_first_look_that_ranks_its_offer(tmp_path):
    k = Keeper(tmp_path, acceptor=ACCEPTOR, offers={OFFER: (NODE, 250), 202: (ACCEPTOR, 250)})
    k.to_head(DUE + 20)
    assert k.look.file.follows == {}
    first = k.net.chain.head + 1
    k.broker.write(first, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", ZERO))
    k.to_head(first + 1)
    assert k.follow()["head"] == first
    while k.net.chain.head < first + 13:
        k.tick()
        assert k.handed() == []
    k.to_head(first + 15)
    (notice,) = k.mined()
    assert notice["block"] == first + 14


def test_the_holders_allowance_after_a_new_template_version_holds_the_place_and_a_notice_of_the_old_one_stands_no_more(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path, current=None, window=None, params=dict(PARAMS, replicaAllowanceSeconds=100))
    first = k.net.chain.head
    k.tick()
    assert k.follow()["head"] == first and k.follow()["current"] == [False, 0]
    k.to_head(first + 16)
    (notice,) = k.mined()
    assert notice["block"] == first + 14 and k.follow()["notices"] == 1
    # The new version set in the next block; others place from it 100 s,
    # 20 blocks, later.
    allowed = k.net.chain.head + 1 + 20
    k.broker.set_template(k.net.chain.head + 1, 2, TEMPLATE)
    while k.net.chain.head < allowed:
        k.tick()
        assert len(k.handed()) == 1 and k.follow() is not None
    assert said(caplog, f"The broker answers the node's place on reservation {RESERVATION} 'not due' at block") == 1
    k.to_head(allowed + 3)
    assert [t["block"] for t in k.mined()] == [first + 14, allowed + 1]
    assert k.net.queue.status(notice_key(1, first)) is not None and k.follow()["notices"] == 2


def test_an_offer_ranked_offers_does_not_name_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.broker.ranked = [201]
    k.to_head(DUE + 30)
    assert k.handed() == [] and k.look.file.follows == {}
    k.broker.ranked = None
    k.tick()
    k.broker.ranked = [201]
    k.to_head(TURN + 30)
    assert k.handed() == [] and RESERVATION in k.look.file.follows and said(caplog, "does not name the node's offer") == 1


def test_placed_by_another_meanwhile_ends_the_following_and_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.to_head(DUE + 3)
    k.broker.place_by(k.net.chain.head + 1, 201)
    k.to_head(DUE + 30)
    assert k.handed() == [] and k.look.file.follows == {}
    assert said(caplog, NOTHING) == 1


def test_a_reservation_paused_while_followed_ends_the_following_with_the_brokers_answer(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.to_head(DUE + 3)
    assert RESERVATION in k.look.file.follows
    k.broker.set_state(k.net.chain.head + 1, 2)
    k.to_head(DUE + 30)
    assert k.handed() == [] and k.look.file.follows == {}
    assert said(caplog, NOTHING) == 1 and said(caplog, "nother sender") == 0


def test_the_strings_of_the_version_before_the_current_one_are_tried(tmp_path):
    other = ("v3:a:etny-nodenithy-testnet-pox20:b:c:certificate", "v3:d", "v4:e")
    k = Keeper(tmp_path, versions={1: TEMPLATE, 2: other}, version=1)
    k.broker.write(k.net.chain.head, lambda s: s.__setitem__("version", 2))
    k.to_head(DUE + 1)
    assert k.follow()["version"] == 1


@pytest.mark.parametrize("at", range(3), ids=["metadata1", "metadata2", "metadata3"])
def test_a_version_whose_strings_are_no_text_is_passed_over_as_one_the_broker_refuses(tmp_path, caplog, at):
    """The current version's strings hold a byte of no encoding, the
    placement due is posted from the version before it: that one is
    followed; a reservation with no other version is not."""
    caplog.set_level(logging.INFO)
    no_text = TEMPLATE[:at] + (TEMPLATE[at].encode() + b"\xff",) + TEMPLATE[at + 1:]
    k = Keeper(tmp_path, versions={1: TEMPLATE, 2: no_text}, version=1)
    k.broker.write(k.net.chain.head, lambda s: s.__setitem__("version", 2))
    k.to_head(DUE + 1)
    assert k.follow()["version"] == 1
    line = (f"Reservation {RESERVATION}: the strings of its template version 2 are refused: its metadata{at + 1} is no "
            f"UTF-8 text")
    assert said(caplog, line) == 1 and said(caplog, "a read gave no answer") == 0
    (tmp_path / "alone").mkdir()
    alone = Keeper(tmp_path / "alone", versions={1: no_text}, version=1)
    alone.to_head(DUE + 3)
    assert alone.follow() is None and alone.handed() == []


@pytest.mark.parametrize("current", [0, 1, 2, 5])
def test_no_version_below_the_first_and_none_below_the_three_under_the_current_one_is_asked(
        tmp_path, caplog, monkeypatch, current):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path, versions={v: TEMPLATE for v in range(1, current + 1)} or None, version=current)
    asked = []
    strings = k.net.client.template_strings

    def noted(rid, version, *args, **named):
        asked.append(version)
        return strings(rid, version, *args, **named)

    def refused(*args, **named):
        raise pox_client.Refused("place", keeper_place.STRINGS)

    monkeypatch.setattr(k.net.client, "template_strings", noted)
    monkeypatch.setattr(k.net.client, "simulate", refused)
    k.to_head(DUE + 2)
    assert sorted(set(asked)) == list(range(max(1, current - 3), current + 1))
    assert k.look.file.follows == {} and k.handed() == []
    assert said(caplog, "a read gave no answer") == 0


def test_an_answer_of_no_order_is_not_followed(tmp_path):
    k = Keeper(tmp_path, allocation=1, escrow=10)
    k.to_head(DUE + 20)
    assert k.look.file.follows == {} and k.handed() == []


@pytest.mark.parametrize("lacking, waits", [(("image",), "its image is fetched"),
                                            (("challenge",), "its challenge is fetched"),
                                            (("image", "challenge"), "its image and its challenge are fetched")])
def test_the_image_or_the_challenge_wanted_holds_the_place_and_refused_ends_the_following(tmp_path, caplog, lacking,
                                                                                          waits):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.content = (placement.WANTED, lacking)
    k.to_head(TURN + 12)
    assert k.handed() == [] and RESERVATION in k.look.file.follows
    assert said(caplog, f"Reservation {RESERVATION}: {waits} before the node's place") == 1
    refused = f"its {lacking[-1]} is refused (it is outside the form)"
    k.content = (placement.REFUSED, refused)
    k.tick()
    assert k.look.file.follows == {} and said(
        caplog, f"Reservation {RESERVATION}: {refused}; the node follows it no more") == 1


@pytest.mark.parametrize("kind", [placement.NOT_NOW, placement.OUT])
def test_a_trustedzone_whose_test_has_not_passed_holds_the_place_and_one_that_is_none_ends_the_following(
        tmp_path, caplog, kind):
    caplog.set_level(logging.INFO)
    k, why = Keeper(tmp_path), "the integration test of its trustedzone has not passed on this platform"
    k.trustedzone = (kind, why)
    k.to_head(TURN + 12)
    waits, ends = said(caplog, f"Reservation {RESERVATION}: {why}; the node's place waits for it"), said(
        caplog, f"Reservation {RESERVATION}: its template's strings are not taken ({why})")
    assert k.handed() == [] and (waits, ends) == ((1, 0) if kind == placement.NOT_NOW else (0, 1))
    k.trustedzone = None
    k.to_head(TURN + 15)
    assert len(k.handed()) == (1 if kind == placement.NOT_NOW else 0)
    assert (RESERVATION in k.look.file.follows) is (kind == placement.NOT_NOW)


@pytest.mark.parametrize("hold", ["accepting", "holding", "order"])
def test_no_look_while_an_acceptance_stands_an_order_is_held_or_a_reason_stands(tmp_path, hold):
    k = Keeper(tmp_path)
    if hold == "accepting":
        k.accepting = True
    elif hold == "holding":
        k.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    else:
        k.net.placement.order = {"id": 99, "request": 0, "created": 0}
    k.to_head(DUE + 20)
    assert k.place_calls() == []


def test_the_look_is_made_once_a_minute(tmp_path):
    k = Keeper(tmp_path)
    k.force = False
    looks = [k.tick() for _ in range(25)]
    assert len([look for look in looks if look is not None]) == 2


def test_a_process_started_again_between_the_notice_and_the_place_asks_the_place_once(tmp_path):
    k = Keeper(tmp_path)
    k.to_head(NOTICED + 2)
    assert k.follow()["notices"] == 1
    k.restart()
    k.to_head(ORDERED + 4)
    assert len(k.handed()) == 2 and len(k.mined()) == 2 and k.look.file.follows == {}
    assert k.net.queue.status(notice_key(1)) is None


def test_a_following_without_the_notices_members_is_read_as_one_with_no_notice(tmp_path):
    path = tmp_path / "keeper.json"
    path.write_text(json.dumps({"pox": POX, "follows": {str(RESERVATION): {"head": DUE, "version": 1,
                                                                           "current": [True, ANNOUNCED],
                                                                           "reverts": 1}}}))
    assert keeper_place.KeeperFile(path, POX).follows == {RESERVATION: {
        "head": DUE, "version": 1, "current": [True, ANNOUNCED], "reverts": 1, "ordered": None, "notices": 0,
        "noticed": None}}


def test_a_process_started_again_with_the_place_out_hands_it_once_and_the_order_runs(tmp_path):
    k = Keeper(tmp_path)
    k.to_head(ORDERED)
    k.tick(mine=False)
    assert len(k.handed()) == 2
    k.restart()
    k.to_head(k.net.chain.head + 6)
    assert len(k.handed()) == 2 and len(k.mined()) == 2 and k.look.file.follows == {}
    assert [run[0] for run in k.net.runs] == [k.broker.state(k.net.chain.head)["successor"]]
