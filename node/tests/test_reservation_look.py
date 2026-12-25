"""The node's place on a reservation in which it holds no acceptance
(keeper_place.ReservationLook) on the placement's stand-in
(placement_net.Net) with the reservation broker the PoX names stand-in
(broker_net.Broker): twenty reservations, eight ids a look and every id
reached in three looks, a version's strings read once; a placement past the
grace with a booking not applied found; inside the grace nothing; nothing
sent before one grace past the first sight, at place 0 the send at that
head, at place 2 eight blocks later; an offer rankedOffers does not name;
placed by another meanwhile; the strings of the version before the
current one; an answer of no order; the image wanted and refused; no look
while an acceptance stands, an order is held or a reason stands; the look
once a minute; a process started again with the place out; the order so
placed found and run."""
import logging

import pytest
from eth_utils import keccak

import keeper_place
import placement
import sends
import utils
from broker_net import RESERVATION, Broker, table_of
from placement_net import NAMED, NODE, OFFER, POX, Net as PlacementNet
from rows_net import gas_words

BROKER = "0x" + "b0" * 20
OTHER_NODE = "0x" + "a9" * 20
ANNOUNCED = 41
FROM, TO = 1100, 1150
DAY = 86400
PARAMS = {"brokerGraceSeconds": 60, "blockMillis": 5000, "handoverPrepSeconds": 100}
# The due block FROM - 20, its grace past at block 1093; a first sight's
# grace 13 blocks after it.
PAST_GRACE = 1093
LOG = logging.getLogger("test-reservation-look")
CIDS = [utils.unixfs_cid(b"a template's %s" % name) for name in (b"tree", b"compose", b"challenge", b"code", b"input")]
TEMPLATE = (f"v3:{CIDS[0]}:etny-nodenithy-testnet-pox20:{CIDS[1]}:{CIDS[2]}:certificate", f"v3:{CIDS[3]}",
            f"v4:{CIDS[4]}")


class Keeper:
    """The node's placement net, the broker the PoX names whose current
    order ANNOUNCED of another node has the window FROM to TO recorded and
    no acceptor, and the node's reservation look over keeper.json."""

    def __init__(self, folder, **broker):
        self.folder = folder
        self.net = net = PlacementNet(folder)
        net.others = True
        self.request = net.add(reserved=True)
        net.tick()
        now = net.chain.time_of(net.chain.head)
        values = dict(pox_answers=False, results=True, params=PARAMS, versions={1: TEMPLATE},
                      offers={OFFER: (NODE, 250), 201: (OTHER_NODE, 250)},
                      gflops={ANNOUNCED: 250}, end=now + 30 * DAY, table=table_of(gas_words("bloxberg_testnet")),
                      placed=lambda offer, node, block: net.at("broker", request=self.request, block=block),
                      next_order=lambda block: len(net.state(block)["orders"]))
        values.update(broker)
        self.broker = Broker(net.chain, BROKER, POX, NAMED["pricing"], {ANNOUNCED: OTHER_NODE}, ANNOUNCED,
                             (FROM, TO), **values)
        self.accepting = False
        self.holding = ()
        self.image = (placement.HELD, None)
        self.force = True
        self.new_look()

    def new_look(self):
        net = self.net
        self.look = keeper_place.ReservationLook(
            NODE, net.client, net.sender, keeper_place.KeeperFile(self.folder / "keeper.json", POX), LOG, BROKER, True,
            lambda: OFFER, lambda: net.placement.order is not None or net.placement.placing is not None,
            lambda: self.accepting, lambda m1: None, lambda strings: self.image, net.clock)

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


def said(caplog, text):
    return len([r for r in caplog.records if text in r.getMessage()])


def test_twenty_reservations_are_read_eight_ids_a_look_every_id_in_three_looks_a_versions_strings_once(tmp_path):
    k = Keeper(tmp_path, reservations=20)
    looks = [k.tick() for _ in range(3)]
    assert looks == [list(range(8)), list(range(8, 16)), [16, 17, 18, 19, 0, 1, 2, 3]]
    assert sorted(set(k.place_calls())) == list(range(20))
    logged = "0x" + keccak(text="TemplateLogged(uint256,uint16,bytes32,string,string,string)").hex()
    ids = [int(p[0]["topics"][1], 16) for m, p in k.net.chain.requests
           if m == "eth_getLogs" and p[0]["topics"][0] == logged]
    assert sorted(ids) == list(range(20))


def test_inside_the_grace_nothing_is_followed_and_past_it_the_placement_is_found(tmp_path):
    k = Keeper(tmp_path)
    k.to_head(PAST_GRACE)
    assert k.look.file.follows == {}
    k.tick()
    assert k.look.file.follows[RESERVATION]["head"] == PAST_GRACE


def test_a_booking_not_applied_leaves_the_placement_found(tmp_path):
    k = Keeper(tmp_path)
    k.broker.booking(k.net.chain.head + 1)
    k.to_head(PAST_GRACE + 1)
    assert RESERVATION in k.look.file.follows


@pytest.mark.parametrize("ranked, place", [([OFFER], 0), ([201, 202, OFFER], 2)], ids=["place 0", "place 2"])
def test_the_place_goes_one_grace_after_the_first_sight_and_four_blocks_a_place_later(tmp_path, caplog, ranked,
                                                                                         place):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.broker.ranked = ranked
    k.to_head(PAST_GRACE + 1)
    first = k.look.file.follows[RESERVATION]["head"]
    start = first + 13 + 4 * place
    while k.net.chain.head < start:
        k.tick()
        assert k.handed() == []
    k.tick()
    k.to_head(k.net.chain.head + 2)
    (sent,) = k.handed()
    assert k.mined() and k.mined()[0]["block"] == start + 1
    assert said(caplog, f"is asked of the queue as keeperPlace:{RESERVATION}:{first} at block {start}") == 1


def test_an_offer_ranked_offers_does_not_name_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.broker.ranked = [201]
    k.to_head(PAST_GRACE + 30)
    assert k.handed() == [] and said(caplog, "does not name the node's offer") == 1


def test_placed_by_another_meanwhile_ends_the_following_and_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.to_head(PAST_GRACE + 3)
    k.broker.place_by(k.net.chain.head + 1, 201)
    k.to_head(PAST_GRACE + 30)
    assert k.handed() == [] and k.look.file.follows == {}
    assert said(caplog, f"Another sender placed the order of reservation {RESERVATION}") == 1


def test_the_strings_of_the_version_before_the_current_one_are_tried(tmp_path):
    other = ("v3:a:etny-nodenithy-testnet-pox20:b:c:certificate", "v3:d", "v4:e")
    k = Keeper(tmp_path, versions={1: TEMPLATE, 2: other}, version=1)
    k.broker.write(k.net.chain.head, lambda s: s.__setitem__("version", 2))
    k.to_head(PAST_GRACE + 1)
    assert k.look.file.follows[RESERVATION]["version"] == 1


def test_an_answer_of_no_order_is_not_followed(tmp_path):
    k = Keeper(tmp_path, allocation=1, escrow=10)
    k.to_head(PAST_GRACE + 20)
    assert k.look.file.follows == {} and k.handed() == []


def test_the_image_wanted_holds_the_place_and_refused_ends_the_following(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    k = Keeper(tmp_path)
    k.image = (placement.WANTED, None)
    k.to_head(PAST_GRACE + 25)
    assert k.handed() == [] and RESERVATION in k.look.file.follows
    k.image = (placement.REFUSED, "its compose is outside the form")
    k.tick()
    assert k.look.file.follows == {} and said(caplog, "its image is refused (its compose is outside the form)") == 1


@pytest.mark.parametrize("hold", ["accepting", "holding", "order"])
def test_no_look_while_an_acceptance_stands_an_order_is_held_or_a_reason_stands(tmp_path, hold):
    k = Keeper(tmp_path)
    if hold == "accepting":
        k.accepting = True
    elif hold == "holding":
        k.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    else:
        k.net.placement.order = {"id": 99, "request": 0, "created": 0}
    k.to_head(PAST_GRACE + 20)
    assert k.place_calls() == []


def test_the_look_is_made_once_a_minute(tmp_path):
    k = Keeper(tmp_path)
    k.force = False
    looks = [k.tick() for _ in range(25)]
    assert len([look for look in looks if look is not None]) == 2


def test_a_process_started_again_with_the_place_out_hands_it_once_and_the_order_runs(tmp_path):
    k = Keeper(tmp_path)
    k.to_head(PAST_GRACE + 1)
    first = k.look.file.follows[RESERVATION]["head"]
    k.to_head(first + 13)
    k.tick(mine=False)
    assert len(k.handed()) == 1
    k.restart()
    k.to_head(k.net.chain.head + 6)
    assert len(k.handed()) == 1 and len(k.mined()) == 1 and k.look.file.follows == {}
    assert [run[0] for run in k.net.runs] == [k.broker.state(k.net.chain.head)["successor"]]
