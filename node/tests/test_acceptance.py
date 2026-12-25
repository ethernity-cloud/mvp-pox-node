"""The node's acceptance of a hand-over (acceptance.Acceptance) on the
standing's stand-in (standing_net.Net: the PoX, PoxMatching, the token, the
node's queue and its standing) with the reservation broker the PoX names
stand-in (broker_net.Broker) and a reader answering reservedOffer and
keysOf: FARM_ACCEPT beside ACCEPT_RESERVED false; an announcement that
names the node, one of its farm, one of another farm; a member before and
after the appointee's claim; the first look's ranges back to the claim's
time and a log of the last eight blocks read at a later look; two
announcements at once; an acceptor standing; a reservation not ACTIVE, and
one that leaves ACTIVE inside the claim; the window's version on an RPC
that answers no read at the announcement's block, with and without a
TemplateSet after it; the bond; the place's answers; remainingHours at the
bound; reservedOffer's arguments and a BOOKED offer; an offer that does not
fit; the offer replaced by the announced order's GFLOPS, then accepted;
the record in force before toBlock; orders of the process before and after
the due moment; a placement held back for its result deadline; the record
written before the send and read back by a process started again; the
listing ended once, no announce, a beat; a renewal that waits; the slot on
another network; a reason inside the claim and past it; an image refused;
a refusal of the broker; the look's minute; the offer replaced back after
the acceptance's end; while an acceptance stands no pause is sent."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_abi import decode
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple

import acceptance
import matching_rules
import node_record
import placement
import pox_client
import utils
from broker_net import RESERVATION, Broker
from chain_stand_in import Revert, abi_of
from standing_net import ABIS, BROKER, COMMIT_MIN, LOG, NAMED, NODE, POX, W3, WORD, Net

NODE_DIR = Path(__file__).resolve().parents[1]
ANNOUNCER = "0x" + "a9" * 20
APPOINTEE = "0x" + "ab" * 20
FARM = "0x" + "fa" * 20
OTHER_FARM = "0x" + "fb" * 20
READER = NAMED["reader"]
ANNOUNCED = 41
DAY = 86400
TRUSTEDZONE = "etny-nodenithy-testnet-pox20"
CIDS = [utils.unixfs_cid(b"the template's %s" % name) for name in (b"tree", b"compose", b"challenge", b"code",
                                                                     b"input")]
STRINGS = (f"v3:{CIDS[0]}:{TRUSTEDZONE}:{CIDS[1]}:{CIDS[2]}:certificate", f"v3:{CIDS[3]}", f"v4:{CIDS[4]}")
PARAMS = {"farmClaimSeconds": 3600, "appointeeClaimSeconds": 600, "blockMillis": 5000, "handoverPrepSeconds": 1800,
          "brokerGraceSeconds": 300, "commitMinSeconds": COMMIT_MIN}
# The window four hours and a bit past the announcement: 3000 blocks of 5 s;
# the successor due 360 blocks before it.
AHEAD = 3000
CLIENT = pox_client.PoxClient(W3, POX, dict(NAMED, broker=BROKER), dict(ABIS, reader=abi_of("reader")))


@pytest.fixture(autouse=True)
def process(monkeypatch):
    """The process's orders and acceptances: none before the test."""
    monkeypatch.setattr(acceptance, "_orders", {})
    monkeypatch.setattr(acceptance, "_accepted", {})


def gflops_of(word):
    return node_record.fields_of(int(word))["gflops"]


class Handover:
    """The node's standing with an offer that accepts reserved orders and
    its commitment, the broker the PoX names whose current order ANNOUNCED
    is the announcer's, the reader, and the node's acceptance with
    FARM_ACCEPT true."""

    def __init__(self, folder, gflops=250, farm=FARM, accept_reserved=True, **broker):
        self.folder = folder
        self.net = net = Net(folder, broker=True, accept_reserved=accept_reserved)
        net.run(16)
        now = net.chain.time_of(net.chain.head)
        values = dict(pox_answers=False, params=PARAMS, versions={1: STRINGS}, end=now + 30 * DAY,
                      commitment=lambda node, b: net.state(b)["commitment"] if node == NODE.lower() else {},
                      farms={NODE: farm, ANNOUNCER: FARM}, gflops={ANNOUNCED: gflops})
        values.update(broker)
        self.broker = Broker(net.chain, BROKER, POX, NAMED["pricing"], {ANNOUNCED: ANNOUNCER}, ANNOUNCED, None,
                             **values)
        self.gflops = gflops
        self.fits = []
        net.chain.deploy(READER, "reader")
        net.chain.answer(READER, "keysOf", {"trustedZoneKey": keccak(text=TRUSTEDZONE), "imageKey": b"\x01" * 32})
        net.chain.answer(READER, "reservedOffer", self._fit)
        net.chain.answer(POX, "orderTerms", lambda a, b: {"pricePerCuHourWei": 0, "gflops": self.gflops,
                                                          "chainFeeWei": 0, "gasPriceCapWei": 0, "gasAllocated": 0,
                                                          "tokenPerPol": 0})
        self.image = (placement.HELD, None)
        self.trustedzone = None
        self.holding, self.leaving = (), False
        self.accept_reserved = accept_reserved
        self.new_acceptance()

    def new_acceptance(self):
        net = self.net
        self.file = acceptance.AcceptanceFile(self.folder / "acceptance.json", POX)
        self.acc = acceptance.Acceptance(NODE, CLIENT, net.sender, self.file, LOG, 9000, network="this network",
                                         farm_accept=True, accept_reserved=self.accept_reserved, broker=BROKER,
                                         offer=lambda: net.standing.offer, trustedzone=lambda m1: self.trustedzone,
                                         image=lambda strings: self.image, clock=net.clock)
        net.standing.accepting = self.acc.facts

    def restart(self):
        self.net.restart()
        self.new_acceptance()

    def _fit(self, a, b):
        offer = self.net.state(b)["offers"].get(int(a[0]))
        self.fits.append(a)
        if offer is None:
            return {"fits": False, "dproc": "0x" + "00" * 20, "gflops": 0, "status": 2}
        g = gflops_of(offer["resources"])
        return {"fits": int(a[2]) == 0 or g <= int(a[2]), "dproc": NODE, "gflops": g, "status": offer["status"]}

    def announce(self, farm=FARM, appointed="0x" + "00" * 20, at=None):
        """The announcer's window in the next block (or `at`), AHEAD blocks
        on; its first block."""
        block = self.net.chain.head + 1 if at is None else at
        first = block + AHEAD
        self.broker.announce(block, first, first + 116, farm=farm, appointed=appointed)
        return first

    def tick(self, look=True):
        """A pass of the idle loop as the agent makes it (the standing, the
        heartbeat, the acceptance's sends and, where `look`, its look made
        at once), a pass of the queue, a block."""
        net = self.net
        net.matching.read_sets()
        net.standing.tick(self.holding, idle=True)
        net.matching.heartbeat_tick(net.standing.announcing, bool(self.holding))
        self.acc.tick()
        found = None
        if look:
            self.acc.look_at = None
            found = self.acc.look(lambda: self.holding, self.leaving)
        net.queue.step()
        net.chain.mine()
        net.clock.t += 3
        return found

    def run(self, passes, look=True):
        return [self.tick(look) for _ in range(passes)]

    def accepted(self):
        return [t for t in self.net.chain.mined if t["name"] == "acceptHandover" and t["status"] == 1]

    def asked(self):
        return [t for t in self.net.chain.handed if t["name"] == "acceptHandover"]


def said(caplog, text):
    return len([r for r in caplog.records if text in r.getMessage()])


def accepted_net(tmp_path, **values):
    h = Handover(tmp_path, **values)
    h.announce(appointed=NODE)
    for _ in range(40):
        h.tick()
        if h.file.record is not None and h.file.record["accepted"] is not None:
            break
    assert len(h.accepted()) == 1 and h.file.record["accepted"] is not None
    return h


# ------------------------------------------------------------ the setting

def test_farm_accept_beside_accept_reserved_false_is_said_once_and_reads_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, accept_reserved=False)
    h.announce(appointed=NODE)
    h.net.chain.requests.clear()
    h.run(12)
    assert h.asked() == [] and said(caplog, "FARM_ACCEPT is true, and the node accepts hand-overs only") == 1
    assert not [p for m, p in h.net.chain.requests if m == "eth_getLogs"]


def test_the_look_is_made_at_most_once_a_minute(tmp_path):
    h = Handover(tmp_path)
    h.acc.look(lambda: ())
    h.net.chain.requests.clear()
    for _ in range(10):
        h.net.clock.t += 5
        h.net.chain.mine()
        h.acc.look(lambda: ())
    assert not [p for m, p in h.net.chain.requests if m == "eth_getLogs"]
    h.net.clock.t += 20
    h.acc.look(lambda: ())
    assert [p for m, p in h.net.chain.requests if m == "eth_getLogs"]


# -------------------------------------------------------- whose announcement

@pytest.mark.parametrize("farm, appointed, taken", [
    (FARM, NODE, True), (FARM, "0x" + "00" * 20, True), (OTHER_FARM, "0x" + "00" * 20, False)],
    ids=["names the node", "of its farm", "of another farm"])
def test_an_announcement_of_the_node_or_its_farm_is_accepted_and_one_of_another_farm_is_not(tmp_path, farm, appointed,
                                                                                            taken):
    h = Handover(tmp_path)
    h.announce(farm=farm, appointed=appointed)
    h.run(12)
    assert bool(h.accepted()) is taken
    if taken:
        (send,) = h.accepted()
        assert send["to"].lower() == BROKER.lower() and send["gas"] == 50_000 + 50_000 // 4
        assert h.broker.state(h.net.chain.head)["windows"][ANNOUNCED]["acceptedBy"] == NODE.lower()


def test_a_member_waits_for_the_appointees_claim_then_accepts(tmp_path):
    h = Handover(tmp_path)
    h.announce(appointed=APPOINTEE)
    h.run(30)
    assert h.asked() == []
    h.net.jump(600)
    h.run(12)
    assert len(h.accepted()) == 1


def test_the_first_look_reads_back_to_the_claims_time_and_a_later_look_the_last_eight_blocks(tmp_path):
    h = Handover(tmp_path)
    head = h.net.chain.head
    h.acc.look(lambda: ())
    ranges = [(int(p[0]["fromBlock"], 16), int(p[0]["toBlock"], 16)) for m, p in h.net.chain.requests
              if m == "eth_getLogs"]
    assert ranges[0][1] == head - 8 and ranges[-1][0] == 0
    h.announce(appointed=NODE, at=head - 3)
    h.run(1)
    assert h.asked() == []
    h.run(12)
    assert len(h.accepted()) == 1


def test_two_announcements_at_once_take_one_acceptance(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.announce(appointed=NODE)
    h.net.chain.emit(BROKER, "HandoverRequested", h.net.chain.head + 1, id=RESERVATION, orderId=77, dproc=ANNOUNCER,
                     fromBlock=h.net.chain.head + AHEAD, toBlock=h.net.chain.head + AHEAD + 116, farm=FARM,
                     appointed=NODE)
    h.run(20)
    assert len(h.asked()) == 1 and h.file.record["order"] == ANNOUNCED


def test_an_acceptor_standing_is_not_asked_for(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.announce()
    h.broker.write(h.net.chain.head + 1, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", APPOINTEE))
    h.run(14)
    assert h.asked() == [] and said(caplog, f"names {APPOINTEE.lower()} the acceptor") + said(
        caplog, "the acceptor") >= 1


# ------------------------------------------------------- the reads before it

def test_a_reservation_not_active_is_not_asked_for(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.announce(appointed=NODE)
    h.broker.set_state(h.net.chain.head + 1, 2)
    h.run(14)
    assert h.asked() == [] and said(caplog, f"reservation {RESERVATION} is not ACTIVE with a broker") == 1


def test_a_reservation_that_leaves_active_inside_the_claim_gets_the_acceptance_withdrawn(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    h.broker.set_state(h.net.chain.head + 1, 2)
    h.run(6)
    assert [t["name"] for t in h.net.chain.mined if t["name"] == "withdrawAcceptance" and t["status"] == 1] == [
        "withdrawAcceptance"]
    assert h.file.record is None and said(caplog, "is not ACTIVE with a broker; withdrawAcceptance is asked") == 1


@pytest.mark.parametrize("set_after", [False, True], ids=["no TemplateSet after it", "a TemplateSet after it"])
def test_the_windows_version_where_the_rpc_answers_no_read_at_the_announcements_block(tmp_path, caplog, set_after):
    caplog.set_level(logging.INFO)
    other = (STRINGS[0].replace("certificate", "certificate2"), STRINGS[1], STRINGS[2])
    h = Handover(tmp_path, versions={1: STRINGS})
    announced = h.net.chain.head + 1
    h.announce(appointed=NODE)
    if set_after:
        h.broker.set_template(h.net.chain.head + 2, 2, other)
    h.run(3)
    h.net.chain.pruned.add(announced)
    h.run(12)
    assert h.file.record["version"] == 1
    road = "the one below the lowest a TemplateSet log sets" if set_after else "the current one, no TemplateSet log"
    assert said(caplog, "is of template version 1 (the RPC answers no read at the announcement's block") == 1
    assert said(caplog, road) == 1


def test_a_bond_below_one_offers_is_not_asked(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.net.at("draw", amount=10**18)
    h.net.post_bond = False
    h.net.standing.post_bond = False
    h.announce(appointed=NODE)
    h.run(14)
    assert h.asked() == [] and said(caplog, "the node's bond is below one offer's") == 1


@pytest.mark.parametrize("answer", [Revert("allocation exhausted"), Revert("nothing to place"), 2**256 - 1],
                         ids=["allocation exhausted", "nothing to place", "no order"])
def test_the_place_answering_other_than_not_due_is_no_acceptance(tmp_path, answer):
    h = Handover(tmp_path)
    h.announce(appointed=NODE)
    h.net.chain.answer(BROKER, "place", answer)
    h.run(14)
    assert h.asked() == []


@pytest.mark.parametrize("left, taken", [(47, False), (48, True)], ids=["an hour below the bound", "at the bound"])
def test_remaining_hours_at_the_successors_bound(tmp_path, left, taken):
    h = Handover(tmp_path, hours_left=left)
    h.announce(appointed=NODE)
    h.run(14)
    assert bool(h.asked()) is taken


def test_reserved_offer_is_read_with_the_versions_resources_the_announced_orders_gflops_and_its_keys(tmp_path):
    h = Handover(tmp_path)
    h.announce(appointed=NODE)
    h.run(14)
    offer, ask, most, tz, image = h.fits[0]
    assert (offer, tuple(ask), most) == (h.net.standing.offer.dp_request_id, (0,) * 7, 250)
    assert (bytes(tz), bytes(image)) == (keccak(text=TRUSTEDZONE), b"\x01" * 32)


def test_a_booked_offer_that_fits_is_accepted(tmp_path):
    h = Handover(tmp_path)
    offer = h.net.standing.offer.dp_request_id
    h.net.at("book", offer=offer)
    h.announce(appointed=NODE)
    h.run(14)
    assert len(h.accepted()) == 1


def test_an_offer_that_does_not_fit_gets_no_acceptance(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.net.chain.answer(READER, "reservedOffer", {"fits": False, "dproc": NODE, "gflops": 250, "status": 0})
    h.announce(appointed=NODE)
    h.run(14)
    assert h.asked() == [] and said(caplog, "does not fit the reservation's template version 1") == 1


def test_an_offer_above_the_announced_orders_gflops_is_replaced_by_one_that_states_them_then_accepted(tmp_path,
                                                                                                      caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, gflops=200)
    h.announce(appointed=NODE)
    h.run(40)
    adds = [decode([collapse_if_tuple(i) for i in add_entry()["inputs"]], bytes.fromhex(t["data"][10:]))
            for t in h.net.chain.mined if t["name"] == "addDPRequestV2" and t["status"] == 1]
    assert [args[0][6] for args in adds] == [250, 200]
    assert len(h.accepted()) == 1 and h.file.record["gflops"] == 200
    assert said(caplog, "states 250 GFLOPS, more than the 200 of the order whose hand-over the node accepts") == 1


def add_entry():
    return next(e for e in ABIS["pox"] if e.get("name") == "addDPRequestV2")


def test_a_record_that_ends_before_to_block_is_not_asked(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.net.at("record", expiresAt=h.net.chain.time_of(h.net.chain.head) + 3600)
    h.announce(appointed=NODE)
    h.run(14)
    assert h.asked() == [] and said(caplog, "before the window's toBlock") == 1


@pytest.mark.parametrize("network, ends_after", [("this network", False), ("this network", True),
                                                 ("another network", False), ("another network", True)],
                         ids=["this network before", "this network after", "another before", "another after"])
def test_an_order_of_the_process_ending_after_the_due_moment_holds_the_acceptance_back(tmp_path, network, ends_after):
    h = Handover(tmp_path)
    first = h.announce(appointed=NODE)
    due = h.net.chain.time_of(h.net.chain.head) + (first - 360 - h.net.chain.head) * 5
    acceptance.state_deadline(network, due + (3600 if ends_after else -3600))
    h.run(14)
    assert bool(h.asked()) is not ends_after


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE_DIR / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("network", ["this network", "another network"])
def test_a_placement_is_held_back_for_its_result_deadline_after_an_acceptances_due_moment(agent, network):
    node = object.__new__(agent.EtnyPoXNode)
    params = SimpleNamespace(epochSeconds=3600)
    node._EtnyPoXNode__pricing = SimpleNamespace(functions=SimpleNamespace(
        params=lambda: SimpleNamespace(call=lambda: params)))
    acceptance._accepted[network] = 1_800_100_000
    held = node._EtnyPoXNode__held_back
    assert held(3600, 1_800_100_000 - 7200) is None
    assert "the node holds an acceptance of a hand-over whose successor falls due" in held(3600, 1_800_100_000 - 7199)
    acceptance._accepted.clear()
    assert held(10**6, 1_800_000_000) is None


def test_the_acceptance_on_another_network_is_a_reason_where_others_place_on_the_offer(tmp_path):
    acceptance._accepted["another network"] = 1
    assert acceptance.accepted_elsewhere("this network") and not acceptance.accepted_elsewhere("another network")


# ------------------------------------------------------------- the record

def test_the_record_is_written_before_the_send_and_read_back_with_the_acceptance_out_and_mined(tmp_path):
    h = Handover(tmp_path)
    h.announce(appointed=NODE)
    for _ in range(12):
        h.net.matching.read_sets()
        h.acc.tick()
        h.acc.look_at = None
        if h.acc.look(lambda: ()) == "asked":
            break
        h.net.chain.mine()
    record = acceptance.AcceptanceFile(tmp_path / "acceptance.json", POX).record
    assert record["sends"] == {acceptance.ACCEPT: f"acceptHandover:{ANNOUNCED}"} and record["accepted"] is None
    assert h.asked() == []
    h.net.queue.step()
    h.net.chain.mine(take=False)
    h.restart()
    h.run(6)
    assert len({t["hash"] for t in h.asked()}) == 1 and len(h.accepted()) == 1
    assert h.file.record["accepted"] == h.accepted()[0]["block"]
    h.restart()
    h.run(3)
    assert h.file.record["accepted"] == h.accepted()[0]["block"] and len({t["hash"] for t in h.asked()}) == 1


def test_a_refusal_of_the_broker_ends_the_record_and_is_not_asked_again(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.announce(appointed=NODE)
    estimates = h.net.chain.contracts[BROKER.lower()].estimates
    kept = estimates["acceptHandover"]
    estimates["acceptHandover"] = Revert("already accepted")
    h.run(16)
    assert h.file.record is None and h.file.refused == [[RESERVATION, ANNOUNCED]]
    assert said(caplog, "('already accepted'); it is not asked again") == 1
    estimates["acceptHandover"] = kept
    h.restart()
    h.run(16)
    assert h.accepted() == []


# ----------------------------------------------------- while it stands

def test_while_it_stands_the_listing_is_ended_once_no_announce_is_sent_and_a_beat_goes(tmp_path):
    h = accepted_net(tmp_path)
    h.run(10)
    names = [t["name"] for t in h.net.chain.mined if t["status"] == 1]
    after = names[names.index("acceptHandover"):]
    assert after.count("setOfferTip") == 1 and "announce" not in after
    state = h.net.state(h.net.chain.head)
    assert state["period"]["to"] != 0
    h.net.jump(3600)
    h.run(6)
    assert h.net.beat_slots()[-1] == h.net.slot_of(h.net.chain.head)


def test_a_renewal_waits_for_the_end_of_the_acceptance(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    h.net.settings = (300, 0, 0)
    h.run(8)
    assert "setRecord" not in h.net.sent() and said(caplog, "waits for the end of the node's acceptance") >= 1


def test_the_slot_taken_on_another_network_neither_pauses_nor_cancels_the_accepted_offer(tmp_path):
    h = accepted_net(tmp_path)
    h.holding = (matching_rules.SLOT_ELSEWHERE,)
    h.run(10)
    after = h.net.sent()[h.net.sent().index("acceptHandover"):]
    assert "pause" not in after and "_cancelDPRequest" not in after
    assert h.file.record is not None and "withdrawAcceptance" not in after


def test_a_reason_inside_the_claim_withdraws_the_acceptance(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    h.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    h.run(8)
    sent = h.net.sent()
    assert "withdrawAcceptance" in sent and h.file.record is None
    # No pause while the acceptance stood.
    assert "pause" not in sent[sent.index("acceptHandover"):sent.index("withdrawAcceptance")]
    assert said(caplog, "inside the claim: the wallet holds less than MINIMUM_GAS_AT_START") == 1


def test_a_reason_past_the_claim_cancels_the_offer_and_says_so_at_warning(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    h.run(6)
    h.net.jump(3700)
    h.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    h.run(10)
    after = h.net.sent()[h.net.sent().index("acceptHandover"):]
    assert "withdrawAcceptance" not in after and "_cancelDPRequest" in after and "pause" not in after
    (line,) = [r for r in caplog.records if "past the claim" in r.getMessage()]
    assert line.levelno == logging.WARNING and h.file.record is not None


def test_a_hold_and_the_add_after_it_while_the_record_stands_state_the_announced_orders_gflops(tmp_path):
    h = accepted_net(tmp_path, gflops=250)
    h.file.update(gflops=200)
    h.run(4)
    h.net.jump(3700)
    h.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    h.run(8)
    h.holding = ()
    h.net.jump(60)
    h.run(12)
    adds = [decode([collapse_if_tuple(i) for i in add_entry()["inputs"]], bytes.fromhex(t["data"][10:]))
            for t in h.net.chain.mined if t["name"] == "addDPRequestV2" and t["status"] == 1]
    assert [args[0][6] for args in adds] == [250, 200]


def test_an_image_refused_inside_the_claim_withdraws_the_acceptance(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    h.image = (placement.REFUSED, "its compose is outside the form")
    h.run(8)
    assert "withdrawAcceptance" in h.net.sent() and said(caplog, "its image is refused") == 1


def test_after_the_acceptance_ended_with_no_order_the_offer_is_replaced_at_the_records_word(tmp_path):
    h = accepted_net(tmp_path, gflops=200)
    h.run(4)
    h.broker.write(h.net.chain.head + 1, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", APPOINTEE))
    h.net.chain.emit(BROKER, "HandoverAcceptanceVoided", h.net.chain.head + 1, id=RESERVATION, orderId=ANNOUNCED,
                     successorNode=NODE)
    h.run(30)
    adds = [decode([collapse_if_tuple(i) for i in add_entry()["inputs"]], bytes.fromhex(t["data"][10:]))[0][6]
            for t in h.net.chain.mined if t["name"] == "addDPRequestV2" and t["status"] == 1]
    assert h.file.record is None and adds[-1] == gflops_of(WORD) and 200 in adds
