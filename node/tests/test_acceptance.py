"""The node's acceptance of a hand-over (acceptance.Acceptance) on the
standing's stand-in (standing_net.Net: the PoX, PoxMatching, the token, the
node's queue and its standing) with the reservation broker the PoX names
stand-in (broker_net.Broker) and a reader answering reservedOffer and
keysOf: FARM_ACCEPT beside ACCEPT_RESERVED false; an appointment of the
node by an announcing node APPOINT_ACCEPT names, of another farm or of none,
by one it does not name, in another letter case, with the setting not of
its form, beside FARM_ACCEPT false; an announcement of the node's farm, of a
farm the node joined after it, of another farm; a member before and after
the appointee's claim; the first look's ranges back to the claim's
time and a log of the last eight blocks read at a later look; two
announcements at once; an acceptor standing; a reservation not ACTIVE, and
one that leaves ACTIVE inside the claim; the window's version on an RPC
that answers no read at the announcement's block, with and without a
TemplateSet after it; the bond; the place's answers; remainingHours at the
bound; reservedOffer's arguments and a BOOKED offer; an offer that does not
fit; the offer replaced by the announced order's GFLOPS, then accepted; a
hand-over that waits for that offer beside a test that comes due, between
the offer's cancel and its add, beside another reason and past its claim;
the record in force before toBlock; orders of the process before and after
the due moment; a placement held back for its result deadline; the record
written before the send and read back by a process started again; the
listing ended once, no announce, a beat; a renewal that waits; the slot on
another network; a reason inside the claim and past it; an image refused;
a trustedzone whose integration test is due, and has failed; an offer the
standing has not read since the start; a refusal of the broker; the look's minute; the offer replaced back after
the acceptance's end; while an acceptance stands no pause is sent; the
claim closed at the due block, at a placement notice and by a successor
placed; the notice written into the record and said once; the failure
under it at or before toBlock and the void past it; an announced order a
verdict ended; the end past toBlock, with the order current and after a
switch, and with the logs behind the head."""
import importlib.util
import logging
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_abi import decode
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple

import acceptance
import broker
import capability
import keeper_place
import matching_rules
import node_record
import placement
import pox_client
import sends
import standing
import utils
from broker_net import ASSIGNED, RESERVATION, Broker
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
# Why the free disk takes no further image (etny-node.py __disk_short).
SHORT = "the disk holds less than 10 GB free (ESR_MIN_FREE_STORAGE_GB)"
# The window four hours and a bit past the announcement: 3000 blocks of 5 s;
# the successor due 360 blocks before it.
AHEAD = 3000
CLIENT = pox_client.PoxClient(W3, POX, dict(NAMED, broker=BROKER), dict(ABIS, reader=abi_of("reader")))


@pytest.fixture(autouse=True)
def process(monkeypatch):
    """The process's orders and acceptances: none before the test."""
    monkeypatch.setattr(acceptance, "_orders", {})
    monkeypatch.setattr(acceptance, "_accepted", {})
    monkeypatch.setattr(acceptance, "_offer_awaited", {})


def gflops_of(word):
    return node_record.fields_of(int(word))["gflops"]


class Handover:
    """The node's standing with an offer that accepts reserved orders and
    its commitment, the broker the PoX names whose current order ANNOUNCED
    is the announcer's, the reader, and the node's acceptance with
    FARM_ACCEPT true."""

    def __init__(self, folder, gflops=250, farm=FARM, accept_reserved=True, appoint=frozenset(), farm_accept=True,
                 announcer_farm=FARM, **broker):
        self.folder = folder
        self.net = net = Net(folder, broker=True, accept_reserved=accept_reserved)
        net.run(16)
        now = net.chain.time_of(net.chain.head)
        values = dict(pox_answers=False, params=PARAMS, versions={1: STRINGS}, end=now + 30 * DAY,
                      commitment=lambda node, b: net.state(b)["commitment"] if node == NODE.lower() else {},
                      farms={NODE: farm, ANNOUNCER: announcer_farm}, gflops={ANNOUNCED: gflops})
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
        self.content = (placement.HELD, None)
        self.trustedzone = None
        # Why the free disk takes no further image, None where it does.
        self.short = None
        self.holding, self.leaving = (), False
        self.accept_reserved = accept_reserved
        self.appoint, self.farm_accept = appoint, farm_accept
        self.new_acceptance()

    def new_acceptance(self):
        net = self.net
        self.file = acceptance.AcceptanceFile(self.folder / "acceptance.json", POX)
        self.acc = acceptance.Acceptance(NODE, CLIENT, net.sender, self.file, LOG, 9000, network="this network",
                                         farm_accept=self.farm_accept, appoint=self.appoint,
                                         accept_reserved=self.accept_reserved, broker=BROKER,
                                         offer=lambda: net.standing.offer, trustedzone=lambda m1: self.trustedzone,
                                         content=lambda strings: self.content, disk_short=lambda: self.short,
                                         clock=net.clock)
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

    def reasons(self):
        """The reasons the node takes no order: `holding`, and a leave the
        standing took."""
        return tuple(self.holding) + ((matching_rules.LEAVING,) if self.net.standing.leaving else ())

    def tick(self, look=True, take=True):
        """A pass of the idle loop as the agent makes it (the standing, the
        heartbeat, the acceptance's sends and, where `look`, its look made
        at once), a pass of the queue, a block, which takes what was handed
        where `take`."""
        net = self.net
        net.matching.read_sets()
        net.standing.tick(self.reasons(), idle=True)
        net.matching.heartbeat_tick(net.standing.announcing, net.standing.pause_held)
        self.acc.tick()
        found = None
        if look:
            self.acc.look_at = None
            found = self.acc.look(self.reasons, self.leaving or net.standing.leaving)
        net.queue.step()
        net.chain.mine(take=take)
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
    h.announce()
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
    h.announce()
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

SETTING = "THIS NETWORK_APPOINT_ACCEPT"
ZERO = "0x" + "00" * 20


def not_named(caplog):
    return said(caplog, f"The hand-over of order {ANNOUNCED} (reservation {RESERVATION}) announced by "
                        f"{ANNOUNCER.lower()} appoints the node, and {SETTING} does not name {ANNOUNCER.lower()}: it is "
                        f"not accepted; the node accepts that node's appointments once its address stands in "
                        f"{SETTING} and the agent is started again")


@pytest.mark.parametrize("farm", [OTHER_FARM, ZERO], ids=["of another farm", "of no farm"])
def test_an_appointment_by_an_announcing_node_the_setting_names_is_accepted_at_once(tmp_path, farm):
    h = Handover(tmp_path, announcer_farm=farm, appoint={ANNOUNCER.lower()})
    h.announce(farm=farm, appointed=NODE)
    h.run(14)
    (send,) = h.accepted()
    assert send["to"].lower() == BROKER.lower() and send["gas"] == 50_000 + 50_000 // 4
    assert h.broker.state(h.net.chain.head)["windows"][ANNOUNCED]["acceptedBy"] == NODE.lower()


@pytest.mark.parametrize("appoint", [frozenset(), {"0x" + "b4" * 20}], ids=["the set empty", "another node named"])
def test_an_appointment_by_an_announcing_node_the_setting_does_not_name_is_not_accepted_and_said_once(
        tmp_path, caplog, appoint):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, announcer_farm=OTHER_FARM, appoint=appoint)
    h.announce(farm=OTHER_FARM, appointed=NODE)
    h.run(14)
    assert h.asked() == [] and not_named(caplog) == 1


def test_an_entry_of_the_set_in_another_letter_case_than_the_logs_is_accepted(tmp_path):
    h = Handover(tmp_path, announcer_farm=OTHER_FARM, appoint=broker.appointing_nodes("0x" + "A9" * 20))
    h.announce(farm=OTHER_FARM, appointed=NODE)
    h.run(14)
    assert len(h.accepted()) == 1


def test_a_setting_not_of_its_form_is_said_once_at_error_and_names_no_node(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    error = f"{SETTING} is not a list of addresses (0x and 40 hex digits, separated by commas): it names no node"
    (tmp_path / "appointed").mkdir()
    (tmp_path / "farm").mkdir()
    h = Handover(tmp_path / "appointed", announcer_farm=OTHER_FARM, appoint=None)
    h.announce(farm=OTHER_FARM, appointed=NODE)
    h.run(14)
    assert h.asked() == []
    (line,) = [r for r in caplog.records if error in r.getMessage()]
    assert line.levelno == logging.ERROR
    h = Handover(tmp_path / "farm", appoint=None)
    h.announce()
    h.run(14)
    assert len(h.accepted()) == 1


def test_farm_accept_false_with_the_announcing_node_in_the_set_reads_nothing_and_says_so_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, announcer_farm=OTHER_FARM, appoint={ANNOUNCER.lower()}, farm_accept=False)
    h.announce(farm=OTHER_FARM, appointed=NODE)
    h.net.chain.requests.clear()
    h.run(12)
    assert h.asked() == [] and not [p for m, p in h.net.chain.requests if m == "eth_getLogs"]
    assert said(caplog, f"{SETTING} names announcing nodes and FARM_ACCEPT is false: the node accepts no hand-over "
                        f"and nothing is read for it") == 1


def test_an_announcement_of_the_nodes_farm_that_names_nobody_is_accepted_with_the_set_empty(tmp_path):
    h = Handover(tmp_path)
    h.announce()
    h.run(14)
    (send,) = h.accepted()
    assert send["to"].lower() == BROKER.lower() and send["gas"] == 50_000 + 50_000 // 4


def test_an_appointment_recording_a_farm_the_node_joined_after_it_is_accepted_at_once_with_the_set_empty(tmp_path):
    h = Handover(tmp_path, farm=OTHER_FARM)
    h.announce(appointed=NODE)
    h.broker.farms[NODE.lower()] = FARM
    h.run(14)
    assert len(h.accepted()) == 1


def test_an_announcement_of_another_farm_that_names_nobody_is_not_accepted_and_says_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.announce(farm=OTHER_FARM)
    h.run(12)
    assert h.asked() == [] and not_named(caplog) == 0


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
    h.announce(at=head - 3)
    h.run(1)
    assert h.asked() == []
    h.run(12)
    assert len(h.accepted()) == 1


def test_two_announcements_at_once_take_one_acceptance(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.announce()
    h.net.chain.emit(BROKER, "HandoverRequested", h.net.chain.head + 1, id=RESERVATION, orderId=77, dproc=ANNOUNCER,
                     fromBlock=h.net.chain.head + AHEAD, toBlock=h.net.chain.head + AHEAD + 116, farm=FARM,
                     appointed="0x" + "00" * 20)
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
    h.announce()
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
    h.announce()
    if set_after:
        h.broker.set_template(h.net.chain.head + 2, 2, other)
    h.run(3)
    h.net.chain.pruned.add(announced)
    h.run(12)
    assert h.file.record["version"] == 1
    road = "the one below the lowest a TemplateSet log sets" if set_after else "the current one, no TemplateSet log"
    assert said(caplog, "is of template version 1 (the RPC answers no read at the announcement's block") == 1
    assert said(caplog, road) == 1


@pytest.mark.parametrize("before, behind", [(0, 1), (0, 4), (1, 0), (1, 2)],
                         ids=["one version set behind the announcement", "four set behind it", "one set ahead of it",
                              "one ahead and two behind"])
def test_the_versions_set_in_the_announcements_block_behind_it_are_not_the_windows(tmp_path, caplog, before, behind):
    """The holder sets template versions in the block of the announcement:
    the window is of the version that stood at the announcement."""
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    block = h.net.chain.head + 1

    def set_version(version):
        h.broker.set_template(block, version, (STRINGS[0].replace("certificate", f"certificate{version}"),) + STRINGS[1:])
    for version in range(2, 2 + before):
        set_version(version)
    h.announce(at=block)
    for version in range(2 + before, 2 + before + behind):
        set_version(version)
    h.run(14)
    window = h.broker.state(h.net.chain.head)["windows"][ANNOUNCED]
    assert h.broker.state(block)["version"] == 1 + before + behind and window["version"] == 1 + before
    assert len(h.accepted()) == 1 and h.file.record["version"] == window["version"]
    road = f"read at the announcement's block {block}" + (
        f", less the {behind} TemplateSet log(s) of that block after the announcement" if behind else "")
    assert said(caplog, f"is of template version {1 + before} ({road})") == 1


def test_the_acceptance_waits_for_the_image_of_the_windows_version_and_is_asked_once_it_is_held(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    asked = []
    h.content = (placement.WANTED, ("image",))
    h.acc.content = lambda strings: asked.append(tuple(strings)) or h.content
    h.announce()
    h.run(16)
    assert h.asked() == [] and h.file.record is None and len(asked) > 1 and set(asked) == {STRINGS}
    (announcement,) = h.acc.found.values()
    until = standing.utc(announcement["time"] + PARAMS["farmClaimSeconds"])
    assert said(caplog, f"its image is not held yet; it is fetched, and the hand-over is accepted once the node holds "
                        f"it, until its claim ends at {until}") == 1
    h.content = (placement.HELD, None)
    h.run(3)
    assert len(h.accepted()) == 1
    h.net.jump(PARAMS["farmClaimSeconds"])
    h.run(3)
    assert said(caplog, "its claim ended at") == 0


def test_an_announcement_whose_claim_ends_while_its_image_is_awaited_is_said_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.content = (placement.WANTED, ("image",))
    h.announce()
    h.run(12)
    (announcement,) = h.acc.found.values()
    h.net.jump(PARAMS["farmClaimSeconds"])
    h.run(4)
    assert said(caplog, f"The hand-over of order {ANNOUNCED} (reservation {RESERVATION}) is not accepted: its claim "
                        f"ended at {standing.utc(announcement['time'] + PARAMS['farmClaimSeconds'])}") == 1
    assert h.acc.found == {} and h.asked() == []


@pytest.mark.parametrize("ends", [False, True], ids=["until it is not", "past the claim's end"])
def test_no_hand_over_is_accepted_while_the_free_disk_is_short_which_one_line_says(tmp_path, caplog, ends):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    asked = []
    h.short = SHORT
    h.acc.content = lambda strings: asked.append(tuple(strings)) or h.content
    h.announce()
    h.run(16)
    assert h.asked() == asked == [] and h.file.record is None
    (announcement,) = h.acc.found.values()
    until = standing.utc(announcement["time"] + PARAMS["farmClaimSeconds"])
    assert said(caplog, f"The hand-over of order {ANNOUNCED} (reservation {RESERVATION}) is not accepted at block "
                        ) == said(caplog, f": {SHORT}; it is accepted once the disk holds that much, until its claim "
                                          f"ends at {until}") == 1
    if ends:
        h.net.jump(PARAMS["farmClaimSeconds"])
    else:
        h.short = None
    h.run(3)
    assert len(h.accepted()) == (0 if ends else 1) and said(caplog, f"its claim ended at {until}") == ends


def test_an_acceptance_that_stands_is_not_withdrawn_while_the_free_disk_is_short(tmp_path):
    h = accepted_net(tmp_path)
    h.short = SHORT
    h.run(6)
    assert "withdrawAcceptance" not in h.net.sent() and h.file.record["accepted"] is not None
    h.net.jump(PARAMS["farmClaimSeconds"])
    h.run(3)
    assert "withdrawAcceptance" not in h.net.sent() and h.file.record["accepted"] is not None


def test_the_image_is_asked_while_the_appointees_time_runs_and_the_acceptance_at_the_first_look_after_it(tmp_path):
    h = Handover(tmp_path)
    asked = []
    h.content = (placement.WANTED, ("image",))
    h.acc.content = lambda strings: asked.append(tuple(strings)) or h.content
    h.announce(appointed=APPOINTEE)
    h.run(12)
    assert len(asked) >= 2 and set(asked) == {STRINGS}
    assert h.acc.awaited == {(RESERVATION, ANNOUNCED): CIDS[0]}
    h.content = (placement.HELD, None)
    h.run(4)
    assert h.asked() == [] and h.acc.awaited == {(RESERVATION, ANNOUNCED): CIDS[0]}
    h.net.jump(600)
    h.run(1)
    assert h.tick() == "asked" and h.acc.awaited == {}
    h.run(3)
    assert len(h.accepted()) == 1


@pytest.mark.parametrize("end", ["its claim has passed", "its reads fail", "its image is refused"])
def test_the_tree_of_an_announcement_is_in_use_until_its_claim_passes_its_reads_fail_or_its_image_is_refused(tmp_path,
                                                                                                             end):
    h = Handover(tmp_path)
    h.content = (placement.WANTED, ("image",))
    h.announce()
    h.run(12)
    assert list(h.acc.awaited.values()) == [CIDS[0]]
    if end == "its claim has passed":
        h.net.jump(PARAMS["farmClaimSeconds"])
    elif end == "its reads fail":
        h.broker.set_state(h.net.chain.head + 1, 2)
    else:
        h.content = (placement.REFUSED, "its image is refused (its compose is outside the form)")
    h.run(2)
    assert h.acc.awaited == {} and h.asked() == []


def test_the_offer_is_narrowed_for_an_announcement_only_once_the_appointees_time_is_over(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, gflops=180)
    h.announce(appointed=APPOINTEE)
    h.run(14)
    offer = h.net.standing.offer.dp_request_id
    assert h.acc.bound is None and h.acc.awaited == {(RESERVATION, ANNOUNCED): CIDS[0]} and said(
        caplog, f"offer {offer} states more than the 180 GFLOPS of order {ANNOUNCED}: it is replaced by one that "
                f"states them once the appointee's time is over") == 1
    h.net.jump(600)
    h.run(30)
    assert len(h.accepted()) == 1 and h.net.standing.offer.dp_request_id != offer


@pytest.mark.parametrize("appointed", [APPOINTEE, ZERO], ids=["another appointee's time", "the node's own"])
def test_the_image_is_asked_at_the_first_look_while_the_offer_states_more_gflops_than_the_order(tmp_path, appointed):
    h = Handover(tmp_path, gflops=180)
    asked = []
    h.content = (placement.WANTED, ("image",))
    h.acc.content = lambda strings: asked.append(tuple(strings)) or h.content
    offer = h.net.standing.offer.dp_request_id
    h.announce(appointed=appointed)
    for _ in range(14):
        h.tick()
        if h.acc.found:
            break
    assert asked == [STRINGS] and h.acc.awaited == {(RESERVATION, ANNOUNCED): CIDS[0]}
    narrowed = appointed == ZERO
    assert h.acc.bound == ((RESERVATION, ANNOUNCED, 180) if narrowed else None)
    # Asked at each look while the offer is replaced, and its tree kept.
    for _ in range(30):
        h.tick()
        assert h.acc.awaited == {(RESERVATION, ANNOUNCED): CIDS[0]}
    assert (h.net.standing.offer.dp_request_id != offer) is narrowed and h.asked() == []
    h.net.jump(600)
    h.content = (placement.HELD, None)
    h.run(30)
    assert len(h.accepted()) == 1 and h.acc.awaited == {}


def test_the_offer_is_not_narrowed_for_a_hand_over_whose_image_is_refused(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, gflops=180)
    h.content = (placement.REFUSED, "its image is refused (its compose is outside the form)")
    offer = h.net.standing.offer.dp_request_id
    h.announce()
    h.run(30)
    assert h.acc.found == {} and h.acc.bound is None and h.net.standing.offer.dp_request_id == offer
    assert said(caplog, "is not accepted: its image is refused (its compose is outside the form)") == 1


def test_a_hand_over_whose_image_is_refused_is_dropped(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.content = (placement.REFUSED, "its image is refused (its compose is outside the form)")
    h.announce()
    h.run(14)
    assert h.acc.found == {} and said(caplog, f"The hand-over of order {ANNOUNCED} (reservation {RESERVATION}) is not "
                                              f"accepted: its image is refused (its compose is outside the form)") == 1
    h.content = (placement.HELD, None)
    h.run(6)
    assert h.asked() == []


@pytest.mark.parametrize("at", range(3), ids=["metadata1", "metadata2", "metadata3"])
def test_an_announcement_whose_templates_strings_are_no_text_is_dropped_and_the_one_beside_it_accepted(
        tmp_path, caplog, at):
    """Another reservation, announced first, whose window's version holds a
    byte of no encoding in the log of its strings."""
    caplog.set_level(logging.INFO)
    other, order = RESERVATION + 1, 77
    no_text = STRINGS[:at] + (STRINGS[at].encode() + b"\xff",) + STRINGS[at + 1:]
    h = Handover(tmp_path, versions={1: STRINGS, 2: no_text}, reservations=other + 1)
    chain = h.net.chain
    reservation_of = chain.contracts[BROKER.lower()].answers["reservationOf"]
    chain.answer(BROKER, "reservationOf", lambda a, b: reservation_of(a, b) if int(a[0]) != other else dict(
        reservation_of([RESERVATION], b), currentOrder=order, hasOrder=True, templateVersion=2,
        handoverAcceptedBy="0x" + "00" * 20, handoverToBlock=chain.head + AHEAD + 116))
    first = chain.head + 1 + AHEAD
    chain.emit(BROKER, "HandoverRequested", chain.head + 1, id=other, orderId=order, dproc=ANNOUNCER, fromBlock=first,
               toBlock=first + 116, farm=FARM, appointed="0x" + "00" * 20)
    h.announce()
    h.run(20)
    assert len(h.accepted()) == 1 and h.file.record["order"] == ANNOUNCED
    assert (other, order) not in h.acc.found
    assert said(caplog, f"The hand-over of order {order} (reservation {other}) is not accepted at block") == 1
    assert said(caplog, f"the strings of template version 2 are refused: its metadata{at + 1} is no UTF-8 text") == 1
    assert said(caplog, "a read gave no answer") == 0


def test_an_acceptance_of_a_version_whose_strings_are_no_text_is_withdrawn_inside_the_claim(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path, versions={1: STRINGS, 2: (STRINGS[0], STRINGS[1].encode() + b"\xff", STRINGS[2])})
    h.file.update(version=2)
    h.run(8)
    assert "withdrawAcceptance" in h.net.sent() and h.file.record is None
    assert said(caplog, "inside the claim: the strings of template version 2 are refused: its metadata2 is no UTF-8 "
                        "text; withdrawAcceptance is asked") == 1
    assert said(caplog, "a read gave no answer") == 0


@pytest.mark.parametrize("version, named", [(1, {CIDS[0]}), (2, set())], ids=["text", "no text"])
def test_the_trees_in_use_name_none_of_a_version_whose_strings_are_no_text(agent, tmp_path, version, named):
    """Of the node's acceptance and of a reservation it follows, the
    clean-up's pass judging the pins all the same."""
    h = accepted_net(tmp_path, versions={1: STRINGS, 2: (STRINGS[0], STRINGS[1].encode() + b"\xff", STRINGS[2])})
    h.file.update(version=version)
    node = object.__new__(agent.EtnyPoXNode)
    follows = {RESERVATION: {"version": version}}
    for name, value in (("placement", SimpleNamespace(trees=set)), ("acceptance", h.acc), ("trustedzones", {}),
                        ("test_tree", None), ("pox_client", CLIENT),
                        ("reservation_look", SimpleNamespace(strings=h.acc.strings, broker=BROKER,
                                                             file=SimpleNamespace(follows=follows)))):
        setattr(node, f"_EtnyPoXNode__{name}", value)
    assert node._EtnyPoXNode__trees_in_use() - {None} == named


def test_a_bond_below_one_offers_is_not_asked(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.net.at("draw", amount=10**18)
    h.net.post_bond = False
    h.net.standing.post_bond = False
    h.announce()
    h.run(14)
    assert h.asked() == [] and said(caplog, "the node's bond is below one offer's") == 1


@pytest.mark.parametrize("answer", [Revert("allocation exhausted"), Revert("nothing to place"), 2**256 - 2, 77],
                         ids=["allocation exhausted", "nothing to place", "a placement notice", "an order"])
def test_the_place_answering_other_than_not_due_is_no_acceptance(tmp_path, answer):
    h = Handover(tmp_path, results=True, outcomes={})
    h.announce()
    h.net.chain.answer(BROKER, "place", answer)
    h.run(14)
    assert h.asked() == []


NO_ORDER = 2**256 - 1
PENDING = 40


def a_pending_orders_outcome(h, node=APPOINTEE, outcome=1):
    """An order pending on the reservation, run on `node`, whose settlement
    outcome `outcome` the PoX holds from the next block on (0: none yet),
    which no send has booked."""
    block = h.net.chain.head + 1
    h.broker.write(block, lambda s: (s["orders"].__setitem__(PENDING, node), s["pendingOrders"].append(PENDING)))
    h.net.chain.answer(POX, "_getOrder", lambda a, b: {"downer": BROKER, "doRequest": 0, "dpRequest": 0, "status": 2,
                                                       "dproc": node if int(a[0]) == PENDING else ANNOUNCER})
    if outcome:
        h.broker.set_outcome(PENDING, outcome, block)


def another_transition(h):
    """A transition with no pending order that the next send's _sync
    applies."""
    h.broker.booking(h.net.chain.head + 1)


def place_answer(h):
    return CLIENT.simulate("place", RESERVATION, [h.net.standing.offer.dp_request_id], *STRINGS, sender=NODE,
                           block=h.net.chain.head, at=BROKER)


@pytest.mark.parametrize("unbooked", [a_pending_orders_outcome, another_transition])
def test_an_answer_of_no_order_below_the_due_block_is_no_failure_while_the_announced_order_has_no_end(tmp_path, caplog,
                                                                                                    unbooked):
    """The place read by eth_call answers 2^256 - 1 while the broker has a
    transition to book: the hand-over is accepted, and an acceptance that
    stands is not withdrawn inside its claim."""
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, results=True, outcomes={})
    unbooked(h)
    h.announce()
    h.run(2)
    assert place_answer(h) == NO_ORDER
    h.run(12)
    assert len(h.accepted()) == 1 and place_answer(h) == NO_ORDER
    h.run(8)
    assert acceptance.WITHDRAW not in h.file.record["sends"] and h.net.queue.status(WITHDRAW_KEY) is None
    assert said(caplog, "the place answers no order") == 0


FAILING = [2, 3, 4, 6]


@pytest.mark.parametrize("outcome", FAILING)
def test_no_hand_over_is_accepted_while_a_pending_order_of_the_node_holds_an_outcome_the_broker_fails_it_for(
        tmp_path, caplog, outcome):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, results=True, outcomes={})
    a_pending_orders_outcome(h, NODE, outcome)
    h.announce()
    h.run(2)
    assert place_answer(h) == NO_ORDER
    h.run(12)
    assert h.asked() == [] and h.file.record is None and h.acc.awaited == {}
    assert said(caplog, f"order {PENDING} of the reservation ran on the node and holds outcome {outcome}, for which the "
                        f"broker excludes the node from it at its booking") == 1


@pytest.mark.parametrize("outcome", FAILING)
def test_a_standing_acceptance_is_withdrawn_inside_its_claim_once_a_pending_order_of_the_node_holds_such_an_outcome(
        tmp_path, caplog, outcome):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path, results=True, outcomes={})
    a_pending_orders_outcome(h, NODE, outcome)
    h.run(8)
    assert "withdrawAcceptance" in h.net.sent() and h.file.record is None
    assert said(caplog, f"inside the claim: order {PENDING} of the reservation ran on the node and holds outcome "
                        f"{outcome}") == 1


@pytest.mark.parametrize("node, outcome", [(NODE, 1), (NODE, 5), (APPOINTEE, 2), (APPOINTEE, 3), (NODE, 0)],
                         ids=["validated", "reclaimed", "another node's refunded", "another node's expired",
                              "none yet"])
def test_a_pending_order_the_broker_books_with_no_failure_of_the_node_leaves_the_answer_not_due(tmp_path, node,
                                                                                                outcome):
    h = Handover(tmp_path, results=True, outcomes={})
    a_pending_orders_outcome(h, node, outcome)
    if not outcome:
        another_transition(h)
    h.announce()
    h.run(2)
    assert place_answer(h) == NO_ORDER
    h.run(20)
    assert len(h.accepted()) == 1 and h.net.queue.status(WITHDRAW_KEY) is None


@pytest.mark.parametrize("ended", ["its result", "its outcome"])
def test_an_answer_of_no_order_is_a_failure_once_the_announced_order_has_its_result_or_its_outcome(tmp_path, caplog,
                                                                                                 ended):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, results=True, outcomes={})
    h.announce()
    if ended == "its result":
        h.broker.result(ANNOUNCED, h.net.chain.head + 1)
    else:
        another_transition(h)
        h.broker.set_outcome(ANNOUNCED, 2, h.net.chain.head + 1)
    h.run(2)
    assert place_answer(h) == NO_ORDER
    h.run(12)
    assert h.asked() == [] and said(caplog, "the place answers no order") == 1


@pytest.mark.parametrize("left, taken", [(47, False), (48, True)], ids=["an hour below the bound", "at the bound"])
def test_remaining_hours_at_the_successors_bound(tmp_path, left, taken):
    h = Handover(tmp_path, hours_left=left)
    h.announce()
    h.run(14)
    assert bool(h.asked()) is taken


def test_reserved_offer_is_read_with_the_versions_resources_the_announced_orders_gflops_and_its_keys(tmp_path):
    h = Handover(tmp_path)
    h.announce()
    h.run(14)
    offer, ask, most, tz, image = h.fits[0]
    assert (offer, tuple(ask), most) == (h.net.standing.offer.dp_request_id, (0,) * 7, 250)
    assert (bytes(tz), bytes(image)) == (keccak(text=TRUSTEDZONE), b"\x01" * 32)


def test_a_booked_offer_that_fits_is_accepted(tmp_path):
    h = Handover(tmp_path)
    offer = h.net.standing.offer.dp_request_id
    h.net.at("book", offer=offer)
    h.announce()
    h.run(14)
    assert len(h.accepted()) == 1


def test_an_offer_that_does_not_fit_gets_no_acceptance(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.net.chain.answer(READER, "reservedOffer", {"fits": False, "dproc": NODE, "gflops": 250, "status": 0})
    h.announce()
    h.run(14)
    assert h.asked() == [] and said(caplog, "does not fit the reservation's template version 1") == 1


def test_an_offer_above_the_announced_orders_gflops_is_replaced_by_one_that_states_them_then_accepted(tmp_path,
                                                                                                      caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, gflops=200)
    h.announce()
    h.run(40)
    adds = [decode([collapse_if_tuple(i) for i in add_entry()["inputs"]], bytes.fromhex(t["data"][10:]))
            for t in h.net.chain.mined if t["name"] == "addDPRequestV2" and t["status"] == 1]
    assert [args[0][6] for args in adds] == [250, 200]
    assert len(h.accepted()) == 1 and h.file.record["gflops"] == 200
    assert said(caplog, "states 250 GFLOPS, more than the 200 of the order whose hand-over the node accepts") == 1


def add_entry():
    return next(e for e in ABIS["pox"] if e.get("name") == "addDPRequestV2")


def added_gflops(h):
    """The GFLOPS of each offer the node added."""
    return [decode([collapse_if_tuple(i) for i in add_entry()["inputs"]], bytes.fromhex(t["data"][10:]))[0][6]
            for t in h.net.chain.mined if t["name"] == "addDPRequestV2" and t["status"] == 1]


def test_a_record_that_ends_before_to_block_is_not_asked(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.net.at("record", expiresAt=h.net.chain.time_of(h.net.chain.head) + 3600)
    h.announce()
    h.run(14)
    assert h.asked() == [] and said(caplog, "before the window's toBlock") == 1


@pytest.mark.parametrize("network, ends_after", [("this network", False), ("this network", True),
                                                 ("another network", False), ("another network", True)],
                         ids=["this network before", "this network after", "another before", "another after"])
def test_an_order_of_the_process_ending_after_the_due_moment_holds_the_acceptance_back(tmp_path, network, ends_after):
    h = Handover(tmp_path)
    first = h.announce()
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
    h.announce()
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


@pytest.mark.parametrize("kind", [acceptance.ACCEPT, acceptance.WITHDRAW])
def test_a_send_of_the_record_out_at_a_restart_is_asked_once_and_settled_by_its_own_test(tmp_path, kind):
    """The process ends with the acceptance, or the withdrawal, handed and
    not mined: the next one's first look gives the send its call and its
    test and hands no second transaction. Mined with no receipt answered,
    it is settled by that test."""
    key = f"{kind}:{ANNOUNCED}"
    if kind == acceptance.ACCEPT:
        h = Handover(tmp_path)
        h.announce()
        for _ in range(12):
            h.acc.look_at = None
            if h.acc.look(lambda: ()) == "asked":
                break
            h.net.chain.mine()
    else:
        h = accepted_net(tmp_path)
        h.acc.look_at = None
        assert h.acc.look(lambda: REASON) == "withdrawn"
    h.net.queue.step()
    h.net.chain.mine(take=False)
    h.restart()
    taken_up = h.net.queue.sends[key]
    assert taken_up.state == sends.OUT and (taken_up.call, taken_up.test) == (None, None)
    for _ in range(2):
        h.acc.look_at = None
        assert h.acc.look(lambda: ()) == "held"
        h.net.queue.step()
        assert taken_up.call is not None and taken_up.test is not None
    h.net.chain.mine()
    h.net.chain.receipts.clear()
    h.net.queue.step()
    assert h.net.queue.status(key).state == sends.MINED
    assert len({t["hash"] for t in h.net.chain.handed if t["name"] == kind}) == 1
    h.acc.tick()
    assert (h.file.record is None) if kind == acceptance.WITHDRAW else (h.file.record["accepted"] is not None)


def unmined(tmp_path, gone):
    """The node's acceptance asked and its send gone unmined: `gone` "lost",
    its nonce another transaction's, or "no more in the queue", the process
    ended before the queue kept it."""
    h = Handover(tmp_path)
    h.announce()
    for _ in range(12):
        h.acc.look_at = None
        if h.acc.look(lambda: ()) == "asked":
            break
        h.net.chain.mine()
    if gone == "lost":
        h.net.queue.step()
        h.net.chain.outside(NODE)
        h.net.queue.step()
        assert h.net.queue.status(f"acceptHandover:{ANNOUNCED}").state == sends.LOST
    else:
        h.restart()
        h.net.matching.read_sets()
        h.net.standing.tick((), idle=True)
        assert h.net.queue.status(f"acceptHandover:{ANNOUNCED}") is None
    assert h.file.record["accepted"] is None and h.accepted() == [] and h.net.standing.offer is not None
    return h


def look(h):
    h.acc.look_at = None
    return h.acc.look(lambda: h.holding, h.leaving)


GONE = ["lost", "no more in the queue"]


@pytest.mark.parametrize("gone", GONE)
@pytest.mark.parametrize("fails, why", [
    ("a reason to take no order", "the wallet holds less than MINIMUM_GAS_AT_START"),
    ("a leave", "it leaves this network"),
    ("the content", "its challenge is refused (larger than the bound)"),
    ("the reservation", f"reservation {RESERVATION} is not ACTIVE with a broker"),
    ("the claim", "its claim is over")], ids=lambda value: value if value.startswith(("a ", "the ")) else "")
def test_an_acceptance_not_mined_is_not_asked_again_where_a_read_before_a_first_one_fails(tmp_path, caplog, gone, fails,
                                                                                          why):
    caplog.set_level(logging.INFO)
    h = unmined(tmp_path, gone)
    handed = len(h.asked())
    if fails == "a reason to take no order":
        h.holding = REASON
    elif fails == "a leave":
        h.leaving = True
    elif fails == "the content":
        h.content = (placement.REFUSED, why)
    elif fails == "the reservation":
        h.broker.set_state(h.net.chain.head + 1, 2)
    else:
        h.net.jump(PARAMS["farmClaimSeconds"] + 100)
    h.net.chain.mine()
    assert look(h) == "ended" and h.file.record is None and acceptance._accepted == {}
    assert said(caplog, f"The node's acceptance of the hand-over of order {ANNOUNCED} (reservation {RESERVATION}) was "
                        f"not mined and is not asked again: {why}; the node holds nothing for it") == 1
    h.run(4)
    assert len(h.asked()) == handed and h.accepted() == []


@pytest.mark.parametrize("gone", GONE)
@pytest.mark.parametrize("waits", ["the image", "the free disk", "the offer not read", "its trustedzone's test"])
def test_an_acceptance_not_mined_waits_for_what_a_first_one_waits_for_and_is_then_asked_and_mined_once(
        tmp_path, caplog, gone, waits):
    """The wait for the free disk is said once, with the disk's text and the
    claim's end."""
    caplog.set_level(logging.INFO)
    h = unmined(tmp_path, gone)
    handed, offer = len(h.asked()), h.acc.offer
    if waits == "the image":
        h.content = (placement.WANTED, ("image",))
    elif waits == "the free disk":
        h.short = SHORT
    elif waits == "the offer not read":
        h.acc.offer, h.acc.offer_read = (lambda: None), (lambda: False)
    else:
        h.trustedzone, h.acc.untested = "its integration test is due", lambda metadata1: (False, 0.0)
    for _ in range(3):
        assert look(h) == "held"
        h.net.queue.step()
        h.net.chain.mine()
    assert len(h.asked()) == handed and h.file.record["accepted"] is None
    until = acceptance.standing.utc(h.file.record["announcedAt"] + PARAMS["farmClaimSeconds"])
    assert said(caplog, f"The node's acceptance of the hand-over of order {ANNOUNCED} (reservation {RESERVATION}) was "
                        f"not mined and waits to be asked again: {SHORT}; it is asked once the disk holds that much, "
                        f"until the claim ends at {until}") == (1 if waits == "the free disk" else 0)
    h.content, h.trustedzone, h.short = (placement.HELD, None), None, None
    h.acc.offer, h.acc.offer_read, h.acc.untested = offer, (lambda: True), (lambda metadata1: None)
    h.run(4)
    assert len(h.accepted()) == 1 and h.file.record["accepted"] == h.accepted()[0]["block"]


def test_an_acceptance_mined_under_another_transaction_of_the_wallet_stands_whatever_reason_stands(tmp_path):
    """The send lost its nonce to the wallet's acceptance made elsewhere:
    the chain names the node the acceptor."""
    h = unmined(tmp_path, "lost")
    h.broker.write(h.net.chain.head + 1, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", NODE.lower()))
    h.net.chain.mine()
    h.holding = REASON
    assert look(h) == "held" and h.file.record["accepted"] == h.net.chain.head
    assert look(h) == "withdrawn"


# --------------------------------- the head a look is made at, and a record
# that is missing

def mined_acceptance(tmp_path):
    """The node's acceptance mined in the chain's newest block, which the
    queue has seen."""
    h = Handover(tmp_path)
    h.announce()
    for _ in range(12):
        if look(h) == "asked":
            break
        h.net.chain.mine()
    h.net.queue.step()
    h.net.chain.mine()
    h.net.queue.step()
    assert [t["block"] for t in h.accepted()] == [h.net.chain.head]
    return h


def started_again(h):
    """The next process, 20 blocks on: its queue has let the sends mined
    before it go, its standing has read the node's offer."""
    h.net.chain.mine(20)
    h.net.queue.step()
    h.restart()
    h.net.matching.read_sets()
    h.net.standing.tick((), idle=True)
    assert h.net.sender.last_mined(BROKER) is None and h.net.standing.offer is not None


@pytest.mark.parametrize("looked_by", ["the process that asked it", "the next process"])
def test_a_look_at_a_head_below_the_acceptances_block_waits_and_the_record_stands(tmp_path, caplog, looked_by):
    caplog.set_level(logging.INFO)
    h = mined_acceptance(tmp_path)
    block = h.net.chain.head
    if looked_by == "the next process":
        assert look(h) == "held"
        started_again(h)
    h.net.chain.lag = h.net.chain.head - block + 1
    for _ in range(2):
        assert look(h) == "wait" and h.file.record["accepted"] == block
    assert acceptance.accepted_on("this network")
    assert said(caplog, f"The acceptance's look waits: the RPC's newest block is below the block the acceptance or the "
                        f"node's last send to the broker stands in (the head {block - 1} is below block {block})") == 1
    h.net.chain.lag = 0
    assert look(h) == "held" and h.file.record["accepted"] == block
    assert said(caplog, "The acceptance's look waits") == 1


@pytest.mark.parametrize("waits", ["a read without an answer", "a head below the node's last send"])
def test_a_look_that_waits_says_so_once_until_a_look_is_made_and_again_after_it(tmp_path, caplog, waits):
    caplog.set_level(logging.INFO)
    h = mined_acceptance(tmp_path)
    assert look(h) == "held"
    chain, params, silent = h.net.chain, h.net.chain.contracts[BROKER.lower()].answers["params"], []

    def answer(arguments, block):
        if silent:
            raise ConnectionError("no answer")
        return params(arguments, block)
    chain.answer(BROKER, "params", answer)
    text = {"a read without an answer": "a read gave no answer (params at block ",
            "a head below the node's last send": "the RPC's newest block is below the block the acceptance or the node's "
                                                 "last send to the broker stands in (the head "}[waits]
    for outages in (1, 2):
        if waits == "a read without an answer":
            silent.append(True)
        else:
            chain.lag = chain.head - h.file.record["accepted"] + 1
        for _ in range(2):
            assert look(h) == "wait"
        assert said(caplog, f"The acceptance's look waits: {text}") == outages
        silent.clear()
        chain.lag = 0
        assert look(h) == "held"
    assert said(caplog, "The acceptance's look waits") == 2


def test_a_look_at_a_head_below_the_withdrawals_block_records_no_acceptance(tmp_path):
    h = mined_acceptance(tmp_path)
    assert look(h) == "held"
    h.holding = REASON
    assert look(h) == "withdrawn"
    h.net.queue.step()
    h.net.chain.mine()
    h.net.queue.step()
    assert [t["block"] for t in h.net.chain.mined if t["name"] == "withdrawAcceptance"] == [h.net.chain.head]
    h.holding = ()
    h.net.chain.lag = 1
    assert look(h) == "wait" and h.file.record is None and h.file.refused == [[RESERVATION, ANNOUNCED]]
    h.net.chain.lag = 0
    assert look(h) == "none" and h.file.record is None and len(h.accepted()) == 1


def test_the_acceptance_of_a_lost_file_is_recorded_from_the_chain_and_stands_as_the_one_asked_for(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    record = h.file.record
    (tmp_path / "acceptance.json").unlink()
    acceptance._accepted.clear()
    started_again(h)
    h.holding = REASON
    assert h.file.record is None and look(h) == "taken up"
    head = h.net.chain.head
    assert h.file.record == dict(record, accepted=head) == acceptance.AcceptanceFile(tmp_path / "acceptance.json",
                                                                                     POX).record
    assert acceptance.accepted_on("this network") and acceptance.earliest_due() == record["dueAt"]
    assert said(caplog, f"The chain names the node the acceptor of the hand-over of order {ANNOUNCED} (reservation "
                        f"{RESERVATION}, blocks {record['fromBlock']} to {record['toBlock']}) at block {head} and no "
                        f"record named it: it is recorded as the node's acceptance, the successor due at block "
                        f"{record['dueBlock']}") == 1
    # The reasons that withdraw an acceptance withdraw this one.
    assert look(h) == "withdrawn"
    h.run(4)
    assert len(withdrawals(h)) == 1 and h.file.record is None and len(h.accepted()) == 1


def test_an_acceptance_mined_after_its_record_ended_is_recorded(tmp_path):
    h = unmined(tmp_path, "lost")
    h.leaving = True
    assert look(h) == "ended" and h.file.record is None
    h.leaving = False
    h.broker.write(h.net.chain.head + 1, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", NODE.lower()))
    h.net.chain.mine()
    assert look(h) == "taken up" and h.file.record["accepted"] == h.net.chain.head
    assert look(h) == "held" and not h.acc.found


@pytest.mark.parametrize("case", ["the broker refused it", "its claim is over"])
def test_the_chain_naming_the_node_is_no_acceptance_of_one_refused_or_past_its_claim(tmp_path, case):
    h = accepted_net(tmp_path)
    h.net.chain.mine(acceptance.RPC_REPLICA_LAG_BLOCKS)
    h.acc.end("the record is taken out")
    if case == "the broker refused it":
        h.file.refuse(RESERVATION, ANNOUNCED)
    else:
        h.net.jump(PARAMS["farmClaimSeconds"] + 100)
        h.net.chain.mine()
    assert look(h) == "none" and h.file.record is None


def test_a_refusal_of_the_broker_ends_the_record_and_is_not_asked_again(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.announce()
    estimates = h.net.chain.contracts[BROKER.lower()].estimates
    kept = estimates["acceptHandover"]
    estimates["acceptHandover"] = Revert("below farm minimum")
    h.run(16)
    assert h.file.record is None and h.file.refused == [[RESERVATION, ANNOUNCED]]
    assert said(caplog, "('below farm minimum'); it is not asked again") == 1
    estimates["acceptHandover"] = kept
    h.restart()
    h.run(16)
    assert h.accepted() == []


ALREADY = (f"The broker refused the node's acceptance of the hand-over of order {ANNOUNCED} (reservation {RESERVATION}) "
           f"('already accepted'); it is not asked again, and is recorded as the node's at the first look inside its "
           f"claim that reads the node the acceptor")


def test_the_acceptance_of_a_lost_file_asked_again_at_a_head_below_its_block_is_recorded_at_the_first_look_past_it(
        tmp_path, caplog):
    """The file is lost after the acceptance was mined and the next process's
    first looks are answered by a replica below its block: the send is
    refused at its estimate by a broker that holds the node the acceptor."""
    caplog.set_level(logging.INFO)
    h = mined_acceptance(tmp_path)
    block = h.net.chain.head
    (tmp_path / "acceptance.json").unlink()
    acceptance._accepted.clear()
    started_again(h)
    handed = len(h.asked())
    h.net.chain.lag = h.net.chain.head - block + 1
    assert look(h) == "asked" and h.file.record["accepted"] is None
    h.net.chain.lag = 0
    h.net.queue.step()
    assert h.net.queue.status(f"acceptHandover:{ANNOUNCED}").state == sends.REFUSED
    h.net.chain.lag = h.net.chain.head - block + 1
    for _ in range(3):
        assert look(h) == "none" and h.file.record is None and h.file.refused == []
    assert said(caplog, ALREADY) == 1 and not h.acc.found
    h.net.chain.lag = 0
    assert look(h) == "taken up" and h.file.record["accepted"] == h.net.chain.head
    assert acceptance.accepted_on("this network") and look(h) == "held"
    h.run(4)
    assert len(h.asked()) == handed and len(h.accepted()) == 1 and h.file.record is not None


@pytest.mark.parametrize("acceptor", [NODE, APPOINTEE], ids=["the node", "another node"])
def test_a_hand_over_refused_for_an_acceptor_that_stands_is_asked_for_no_more_and_recorded_where_it_is_the_nodes(
        tmp_path, caplog, acceptor):
    """The record is another process's: this one reads the announcement at
    its first look beside the record."""
    caplog.set_level(logging.INFO)
    h = unmined(tmp_path, "no more in the queue")
    key = (RESERVATION, ANNOUNCED)
    estimates = h.net.chain.contracts[BROKER.lower()].estimates
    kept, estimates["acceptHandover"] = estimates["acceptHandover"], Revert("already accepted")
    h.net.chain.mine(acceptance.RPC_REPLICA_LAG_BLOCKS)
    assert look(h) == "held"
    # The offer's listing is ended first, in a block of its own.
    h.net.queue.step()
    h.net.chain.mine()
    h.net.queue.step()
    assert h.net.queue.status(f"acceptHandover:{ANNOUNCED}").state == sends.REFUSED
    handed = len(h.asked())
    assert look(h) == "none" and h.file.record is None and h.file.refused == [] and said(caplog, ALREADY) == 1
    assert not h.acc.found and set(h.acc.recorded) == {key}
    estimates["acceptHandover"] = kept
    h.run(3)
    assert len(h.asked()) == handed and h.file.record is None
    h.broker.write(h.net.chain.head + 1, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", acceptor.lower()))
    h.net.chain.mine()
    if acceptor == NODE:
        assert look(h) == "taken up" and h.file.record["accepted"] == h.net.chain.head
        return
    assert look(h) == "none" and h.file.record is None
    h.net.jump(PARAMS["farmClaimSeconds"] + 100)
    h.net.chain.mine()
    assert look(h) == "none" and not h.acc.recorded and not h.acc.unasked and len(h.asked()) == handed


def reverted(h, acceptor):
    """The node's acceptance asked of the queue and out as the broker holds
    `acceptor` the acceptor: mined, it reverts. Its block."""
    for _ in range(12):
        if look(h) == "asked":
            break
        h.net.chain.mine()
    key = f"acceptHandover:{ANNOUNCED}"
    h.net.queue.step()
    assert h.net.queue.status(key).state == sends.OUT and len(h.asked()) == 1
    h.broker.write(h.net.chain.head, lambda s: s["windows"][ANNOUNCED].__setitem__("acceptedBy", acceptor.lower()))
    h.net.chain.mine()
    h.net.queue.step()
    assert h.net.queue.status(key).state == sends.REVERTED and h.accepted() == []
    return h.net.queue.status(key).block


def reverted_line(block):
    return (f"The node's acceptance of the hand-over of order {ANNOUNCED} (reservation {RESERVATION}) reverted in block "
            f"{block}; it is not asked again, and is recorded as the node's at the first look inside its claim that "
            f"reads the node the acceptor")


def test_an_acceptance_that_reverted_while_the_node_is_the_acceptor_is_recorded_and_its_successor_placed(tmp_path,
                                                                                                         caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, params=dict(PARAMS, **NEAR), results=True)
    offer = int(h.net.standing.offer.dp_request_id)
    h.broker.offers[offer] = (NODE.lower(), 250)
    h.net.chain.answer(POX, "_getOrder", lambda a, b: {"downer": BROKER, "dproc": NODE, "doRequest": 0,
                                                       "dpRequest": offer, "status": 1})
    block = h.net.chain.head + 1
    h.broker.announce(block, block + 60, block + 80, farm=FARM)
    mined = reverted(h, NODE)
    assert look(h) == "taken up" and said(caplog, reverted_line(mined)) == 1
    record = h.file.record
    assert record["accepted"] == h.net.chain.head and record["dueBlock"] == block + 40 and h.file.refused == []
    assert acceptance.accepted_on("this network") and h.acc.facts() == standing_accepting(250, True, record)
    place = keeper_place.AcceptorPlace(NODE, CLIENT, h.net.sender, h.acc, lambda: h.net.standing.offer, lambda: False,
                                       LOG)
    for _ in range(80):
        if h.broker.state(h.net.chain.head)["successor"] is not None:
            break
        place.tick()
        h.tick()
    assert h.broker.state(h.net.chain.head)["successor"] == 42
    assert [t["status"] for t in h.net.chain.mined if t["name"] == "place"] == [1] and len(h.asked()) == 1
    h.run(3)
    assert h.file.record is None
    assert said(caplog, "is served: order 42 of the reservation is placed on the node's offer") == 1


def test_an_acceptance_that_reverted_for_another_acceptor_is_asked_no_more_and_nothing_is_recorded(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.announce()
    mined = reverted(h, APPOINTEE)
    for _ in range(3):
        assert look(h) == "none" and h.file.record is None and h.file.refused == []
        assert not h.acc.found and set(h.acc.recorded) == {(RESERVATION, ANNOUNCED)}
        h.net.queue.step()
        h.net.chain.mine()
    assert said(caplog, reverted_line(mined)) == 1 and not acceptance.accepted_on("this network")
    h.net.jump(PARAMS["farmClaimSeconds"] + 100)
    h.net.chain.mine()
    assert look(h) == "none" and not h.acc.recorded and not h.acc.unasked
    h.run(3)
    assert len(h.asked()) == 1 and h.file.record is None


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


# ------------------------------------------ a withdrawal the record names

def withdrawing(h):
    """The withdrawal asked at a look, nothing of it signed."""
    h.holding = REASON
    h.acc.look_at = None
    assert h.acc.look(lambda: REASON) == "withdrawn"
    assert h.net.queue.status(WITHDRAW_KEY).state == sends.WAITING


def withdrawals(h, status=1):
    return [t for t in h.net.chain.mined if t["name"] == "withdrawAcceptance" and t["status"] == status]


def test_a_withdrawal_asked_and_not_signed_at_the_processs_end_is_asked_by_the_next_and_mined_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    withdrawing(h)
    h.restart()
    assert h.net.queue.status(WITHDRAW_KEY) is None and h.file.record["sends"][acceptance.WITHDRAW] == WITHDRAW_KEY
    h.run(8)
    assert len(withdrawals(h)) == 1 and h.file.record is None and [RESERVATION, ANNOUNCED] in h.file.refused
    assert said(caplog, f"asked of the queue as {WITHDRAW_KEY} again, the one asked before not mined and no more in "
                        f"the queue") == 1


def test_a_withdrawal_whose_nonce_another_transaction_took_is_asked_again(tmp_path):
    h = accepted_net(tmp_path)
    withdrawing(h)
    h.net.queue.step()
    h.net.chain.outside(NODE)
    h.net.queue.step()
    assert h.net.queue.status(WITHDRAW_KEY).state == sends.LOST
    h.run(8)
    assert len(withdrawals(h)) == 1 and h.file.record is None


@pytest.mark.parametrize("logs", ["the void's log is read", "the logs stand behind the head"])
def test_a_withdrawal_mined_and_gone_from_the_queue_ends_the_record_and_is_not_accepted_by_the_next_process(
        tmp_path, caplog, logs):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    withdrawing(h)
    h.net.queue.step()
    h.net.chain.mine(20)
    assert len(withdrawals(h)) == 1
    if logs == "the logs stand behind the head":
        h.net.chain.log_lag = 40
    h.restart()
    h.net.queue.step()
    h.net.queue.step()
    assert h.net.queue.status(WITHDRAW_KEY) is None and h.file.record is not None
    h.acc.look_at = None
    assert h.acc.look(lambda: REASON) == "ended"
    assert h.file.record is None and h.file.refused == [[RESERVATION, ANNOUNCED]]
    assert said(caplog, f"The node's acceptance of the hand-over of order {ANNOUNCED} (reservation {RESERVATION}) is "
                        f"withdrawn: the node holds nothing for it") == 1
    h.net.chain.log_lag = 0
    h.holding = ()
    h.restart()
    h.run(12)
    assert len(h.accepted()) == 1 and h.file.record is None


def test_after_the_claim_closed_no_withdrawal_is_asked_again(tmp_path):
    h = accepted_net(tmp_path)
    withdrawing(h)
    h.net.jump(PARAMS["farmClaimSeconds"] + 100)
    h.net.chain.mine()
    h.restart()
    h.run(6)
    assert withdrawals(h) == [] and h.file.record is not None and h.net.queue.status(WITHDRAW_KEY) is None


@pytest.mark.parametrize("end", ["refused", "reverted"])
def test_a_withdrawal_the_broker_refused_or_reverted_is_not_asked_again_by_the_next_process(tmp_path, caplog, end):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    h.holding = REASON
    estimates, outcome = h.net.chain.contracts[BROKER.lower()].estimates, h.net.chain.outcome
    kept = estimates["withdrawAcceptance"]
    if end == "refused":
        estimates["withdrawAcceptance"] = Revert("claim closed")
    else:
        h.net.chain.outcome = lambda t: 0 if t["name"] == "withdrawAcceptance" else outcome(t)
    h.run(6)
    assert h.file.record[acceptance.WITHDRAW_REFUSED] is True and withdrawals(h) == []
    handed = len([t for t in h.net.chain.handed if t["name"] == "withdrawAcceptance"])
    estimates["withdrawAcceptance"], h.net.chain.outcome = kept, outcome
    h.restart()
    h.run(8)
    assert h.file.record is not None and withdrawals(h) == [] and h.net.queue.status(WITHDRAW_KEY) is None
    assert len([t for t in h.net.chain.handed if t["name"] == "withdrawAcceptance"]) == handed
    assert said(caplog, "The broker refused the node's withdrawal of its acceptance") == 1


@pytest.mark.parametrize("setting", ["FARM_ACCEPT false", "ACCEPT_RESERVED false", "a PoX that names no broker"])
def test_a_record_that_stands_is_looked_after_with_the_settings_turned_off_since(tmp_path, setting):
    h = accepted_net(tmp_path)
    h.farm_accept = setting != "FARM_ACCEPT false"
    h.accept_reserved = setting != "ACCEPT_RESERVED false"
    h.restart()
    if setting == "a PoX that names no broker":
        h.acc.broker = None
    h.run(3)
    assert h.file.record is not None and withdrawals(h) == [] and h.acc.found == {}
    h.holding = REASON
    h.run(8)
    assert len(withdrawals(h)) == 1 and h.file.record is None
    requests = len(h.net.chain.requests)
    h.acc.look_at = None
    assert h.acc.look(lambda: ()) is None and len(h.net.chain.requests) == requests


def test_a_reason_past_the_claim_keeps_the_offer_unlisted_and_is_said_at_warning(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    h.run(6)
    h.net.jump(3700)
    h.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    h.run(30)
    after = h.net.sent()[h.net.sent().index("acceptHandover"):]
    assert after == ["acceptHandover", "setOfferTip"]
    (offer,) = h.net.state(h.net.chain.head)["offers"].values()
    assert offer["status"] == standing.AVAILABLE
    (line,) = [r for r in caplog.records if "past the claim" in r.getMessage()]
    assert line.levelno == logging.WARNING and h.file.record is not None
    assert line.getMessage() == (
        f"The node holds its offer past the claim of the hand-over of order {ANNOUNCED} (reservation "
        f"{RESERVATION}): the wallet holds less than MINIMUM_GAS_AT_START; the broker fails the node "
        f"HANDOVER_NOT_SERVED, a failure and a breach of its commitment, at or before the window's toBlock "
        f"{h.file.record['toBlock']} where it is not placed on more than three times the broker's grace and their "
        f"blocks after a placement notice of the placement on it, whatever its own tests answer")


# ------------------------------------------- the claim's ends, the notice, the end past toBlock

# A window 40 blocks after the announcement, 20 blocks long, the successor
# due 20 blocks before it, a grace of 10 s (two blocks of 5 s).
NEAR = {"handoverPrepSeconds": 100, "brokerGraceSeconds": 10}
MEMBER = "0x" + "a7" * 20
REASON = ("the wallet holds less than MINIMUM_GAS_AT_START",)
WITHDRAW_KEY = f"withdrawAcceptance:{ANNOUNCED}"


def near_net(tmp_path, ahead=40, **params):
    """The node's acceptance, mined, of its farm's announcement of a window
    `ahead` blocks on, 20 blocks long (NEAR, `params` over them)."""
    h = Handover(tmp_path, params=dict(PARAMS, **NEAR, **params), results=True)
    block = h.net.chain.head + 1
    h.broker.announce(block, block + ahead, block + ahead + 20, farm=FARM)
    for _ in range(12):
        h.tick()
        if h.file.record is not None and h.file.record["accepted"] is not None:
            break
    assert h.file.record["accepted"] is not None and h.file.record["dueBlock"] == block + ahead - 20
    return h


def run_to(h, head):
    while h.net.chain.head < head:
        h.tick()


def test_an_announced_order_a_verdict_ended_in_its_window_ends_the_record_closed_once_a_send_closes_it(tmp_path,
                                                                                                       caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path)
    record = h.file.record
    run_to(h, record["fromBlock"] + 2)
    h.broker.verdict(ANNOUNCED, record["fromBlock"] + 3)
    run_to(h, record["fromBlock"] + 6)
    assert h.file.record is not None
    assert h.broker.place_by(h.net.chain.head + 1, 999, ASSIGNED) == ("none", "acted")
    run_to(h, h.net.chain.head + 3)
    assert h.file.record is None and h.acc.facts() == standing_accepting(None, False)
    assert said(caplog, f"The window of order {ANNOUNCED} (reservation {RESERVATION}) closed with no hand-over to the "
                        f"node") == 1


def standing_accepting(gflops, stands, record=None):
    return acceptance.standing.Accepting(gflops, stands, record)


def test_a_result_inside_the_window_with_none_placed_leaves_the_record_standing(tmp_path):
    h = near_net(tmp_path)
    record = h.file.record
    run_to(h, record["fromBlock"] + 2)
    h.broker.result(ANNOUNCED, record["fromBlock"] + 3)
    run_to(h, record["fromBlock"] + 4)
    assert h.broker.place_by(h.net.chain.head + 1, 999, ASSIGNED) == ("none", "acted")
    run_to(h, record["toBlock"])
    assert h.file.record is not None and h.broker.state(h.net.chain.head)["windows"][ANNOUNCED]["provisional"]


def test_a_reason_at_or_past_the_due_block_inside_the_claims_seconds_asks_no_withdrawal(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path)
    run_to(h, h.file.record["dueBlock"])
    h.holding = REASON
    h.run(4)
    assert h.net.queue.status(WITHDRAW_KEY) is None and acceptance.WITHDRAW not in h.file.record["sends"]
    assert said(caplog, "The node holds its offer past the claim of") == 1


def test_a_reason_below_the_due_block_after_a_notice_was_read_asks_no_withdrawal(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path, ahead=60)
    due = h.file.record["dueBlock"]
    # The broker counts the placement due 10 blocks before the record's due
    # block: another wallet's place that names no offer records the notice.
    h.broker.params["handoverPrepSeconds"] = 150
    run_to(h, due - 11)
    noticed = h.net.chain.head + 1
    assert noticed == due - 10
    assert h.broker.place_by(noticed, None, MEMBER)[0] == "noted"
    # No look until the one that reads the notice at its depth, a minute of
    # blocks later.
    while h.net.chain.head < noticed + acceptance.RPC_REPLICA_LAG_BLOCKS:
        h.tick(look=False)
    h.holding = REASON
    h.run(1)
    assert h.file.record["noticed"] == noticed and h.net.chain.head < due
    h.run(2)
    assert h.net.queue.status(WITHDRAW_KEY) is None and acceptance.WITHDRAW not in h.file.record["sends"]
    assert said(caplog, "The node holds its offer past the claim of") == 1


def test_a_successor_placed_on_the_node_inside_the_claim_ends_the_record_served_and_asks_no_withdrawal(tmp_path,
                                                                                                       caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path)
    offer = int(h.net.standing.offer.dp_request_id)
    h.broker.offers[offer] = (NODE.lower(), 250)
    h.net.chain.answer(POX, "_getOrder", lambda a, b: {"downer": BROKER, "dproc": NODE, "doRequest": 0,
                                                       "dpRequest": offer, "status": 1})
    run_to(h, h.file.record["dueBlock"])
    assert h.broker.place_by(h.net.chain.head + 1, offer, ASSIGNED)[0] == "order"
    h.tick()
    h.holding = REASON
    h.run(3)
    assert h.file.record is None and h.net.queue.status(WITHDRAW_KEY) is None
    assert said(caplog, "is served: order 42 of the reservation is placed on the node's offer") == 1


def notice_line(caplog, block):
    return [r for r in caplog.records if r.getMessage().startswith(
        f"A placement notice of the placement on the node's acceptance of the hand-over of order {ANNOUNCED} "
        f"(reservation {RESERVATION}) was recorded in block {block} by {MEMBER.lower()}: the broker may fail the "
        f"node HANDOVER_NOT_SERVED, a failure of the node and a breach of its commitment, from block {block + 6} "
        f"on (6 blocks, three times the broker's grace of 10 s at 5000 ms a block")]


def test_a_placement_notice_on_the_nodes_placement_is_written_into_the_record_and_said_once_at_warning(tmp_path,
                                                                                                       caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path)
    run_to(h, h.file.record["dueBlock"])
    noticed = h.net.chain.head + 1
    assert h.broker.place_by(noticed, None, MEMBER)[0] == "noted"
    run_to(h, noticed + 9)
    assert h.file.record["noticed"] == noticed
    (line,) = notice_line(caplog, noticed)
    assert line.levelno == logging.WARNING
    h.run(3)
    assert len(notice_line(caplog, noticed)) == 1
    h.broker.end_notice(h.net.chain.head + 1)
    second = h.net.chain.head + 2
    run_to(h, second - 1)
    assert h.broker.place_by(second, None, MEMBER)[0] == "noted"
    run_to(h, second + 9)
    assert h.file.record["noticed"] == second and len(notice_line(caplog, second)) == 1


def test_the_failure_of_the_node_under_the_notice_at_or_before_to_block_ends_the_record_failed_at_error(tmp_path,
                                                                                                         caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path)
    run_to(h, h.file.record["dueBlock"])
    noticed = h.net.chain.head + 1
    assert h.broker.place_by(noticed, None, MEMBER)[0] == "noted"
    run_to(h, noticed + 6)
    assert h.broker.not_served_by(noticed + 6, ANNOUNCED, MEMBER) == "not due"
    assert h.broker.not_served_by(noticed + 7, ANNOUNCED, MEMBER) is None
    run_to(h, noticed + 10)
    assert h.file.record is None
    (line,) = [r for r in caplog.records if "as HANDOVER_NOT_SERVED" in r.getMessage()]
    assert line.levelno == logging.ERROR


def test_the_same_send_past_to_block_voids_the_acceptance_and_the_record_ends_voided(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path)
    to = h.file.record["toBlock"]
    run_to(h, to)
    assert h.broker.not_served_by(to + 1, ANNOUNCED, MEMBER) is None
    run_to(h, to + 3)
    assert h.file.record is None and h.acc.facts() == standing_accepting(None, False)
    assert said(caplog, "is voided (HandoverAcceptanceVoided)") == 1
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_the_announced_order_current_past_to_block_ends_the_record_at_the_first_head_past_the_replicas_lag(tmp_path,
                                                                                                         caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path)
    to = h.file.record["toBlock"]
    while h.net.chain.head <= to + acceptance.RPC_REPLICA_LAG_BLOCKS:
        h.tick()
        assert h.file.record is not None
    h.tick()
    assert h.file.record is None
    assert said(caplog, f"The window of order {ANNOUNCED} (reservation {RESERVATION}) passed its toBlock {to} with no "
                        f"order of the reservation placed on the node") == 1


def test_a_window_left_with_its_acceptance_after_a_switch_ends_the_record_past_to_block(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path)
    record = h.file.record
    run_to(h, record["fromBlock"] + 2)
    h.broker.result(ANNOUNCED, record["fromBlock"] + 3)
    run_to(h, record["fromBlock"] + 4)
    assert h.broker.place_by(h.net.chain.head + 1, 999, ASSIGNED) == ("none", "acted")
    while h.net.chain.head <= record["toBlock"] + acceptance.RPC_REPLICA_LAG_BLOCKS:
        h.tick()
        assert h.file.record is not None
    h.tick()
    assert h.file.record is None and said(caplog, "passed its toBlock") == 1


def test_a_node_swapped_at_to_block_on_logs_behind_the_head_ends_the_record_failed_and_never_closed(tmp_path,
                                                                                                    caplog):
    caplog.set_level(logging.INFO)
    h = near_net(tmp_path)
    to = h.file.record["toBlock"]
    h.net.chain.log_lag = acceptance.RPC_REPLICA_LAG_BLOCKS
    run_to(h, to - 1)
    h.net.chain.emit(BROKER, "NodeSwapped", to, id=RESERVATION, orderId=ANNOUNCED, dproc=NODE,
                     reason=acceptance.HANDOVER_NOT_SERVED, excludedUntil=0)
    run_to(h, to + 20)
    assert h.file.record is None
    (line,) = [r for r in caplog.records if "as HANDOVER_NOT_SERVED" in r.getMessage()]
    assert line.levelno == logging.ERROR and said(caplog, "passed its toBlock") == 0


def test_an_offer_added_past_the_claim_while_a_reason_stands_states_the_announced_orders_gflops(tmp_path):
    h = accepted_net(tmp_path, gflops=250)
    h.file.update(gflops=200)
    h.run(4)
    h.net.jump(3700)
    h.holding = ("the wallet holds less than MINIMUM_GAS_AT_START",)
    offer = int(h.net.standing.offer.dp_request_id)
    h.net.standing.file.update(cancels=[offer])
    h.net.at("cancel", offer=offer)
    h.run(30)
    adds = [decode([collapse_if_tuple(i) for i in add_entry()["inputs"]], bytes.fromhex(t["data"][10:]))
            for t in h.net.chain.mined if t["name"] == "addDPRequestV2" and t["status"] == 1]
    assert [args[0][6] for args in adds] == [250, 200]


def test_an_image_refused_inside_the_claim_withdraws_the_acceptance(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    h.content = (placement.REFUSED, "its image is refused (its compose is outside the form)")
    h.run(8)
    assert "withdrawAcceptance" in h.net.sent() and said(caplog, "its image is refused") == 1


# --------------------------------- a trustedzone whose test is due or runs

CERTIFIED = [utils.unixfs_cid(b"the trustedzone image %d" % n) for n in range(2)]
PROOF = "another-trustedzone-that-needs-dcap"


class NodeTests:
    """The agent's handle beside the net of `h`: the acceptance as the agent
    binds it (__bind_acceptance), its integration tests those of `images`,
    each passed on CERTIFIED[0] and kept in the record store's file, and the
    image registry certifying `latest`; the content of a template's strings
    `h`'s, or the handle's own where a `registry` is given, over that image
    registry."""

    def __init__(self, agent, monkeypatch, h, images, registry=None):
        self.registry = registry
        self.agent, self.h, self.images, self.latest = agent, h, images, CERTIFIED[0]
        for name, value in (("integration_test_passed", {}), ("integration_test_retry", {}),
                            ("integration_test_judged", {}), ("integration_test_remeasure", set()),
                            ("held_registry_image", lambda pull_seconds=None: "sha256:" + "a" * 64)):
            monkeypatch.setattr(agent, name, value)
        self.store = capability.RecordStore(h.folder / "capability.json")
        for image in images:
            self.store.put_pass(image, CERTIFIED[0], time.time())
        self.bind()

    def bind(self):
        h, node = self.h, object.__new__(self.agent.EtnyPoXNode)
        node.logger = LOG
        node.cache_config = SimpleNamespace(acceptance_filepath=h.folder / "acceptance.json",
                                            keeper_filepath=h.folder / "keeper.json")
        for name, value in (
                ("address", NODE), ("pox_client", CLIENT), ("sender", h.net.sender), ("network", "this network"),
                ("network_config", SimpleNamespace(contract_address=POX, logs_chunk_blocks=9000, farm_accept=True,
                                                   appoint_accept="", accept_reserved=True)),
                ("broker", SimpleNamespace(address=BROKER)), ("standing", h.net.standing), ("matching", None),
                ("placement", SimpleNamespace(placing=None, order=None)), ("file_windows", []),
                ("image_registry", self.registry), ("replication_only", False),
                ("trustedzones", {TRUSTEDZONE: "dcap", PROOF: "dcap"}), ("integration_images", self.images),
                ("record_store", self.store), ("latest_trustedzone_image", lambda image: (self.latest, "compose")),
                ("run_integration_test", lambda image, deadline: None), ("disk_short", lambda: h.short)):
            setattr(node, f"_EtnyPoXNode__{name}", value)
        if self.registry is None:
            node._EtnyPoXNode__template_content = lambda strings, ahead=False: h.content
        self.node = node
        h.acc, _ = node._EtnyPoXNode__bind_acceptance()
        h.file = h.acc.file
        h.net.standing.accepting = h.acc.facts
        node._EtnyPoXNode__load_passed_integration_tests()

    def started_again(self):
        """The process started again: its tests read from the store's file."""
        for state in (self.agent.integration_test_passed, self.agent.integration_test_retry,
                      self.agent.integration_test_judged, self.agent.integration_test_remeasure):
            state.clear()
        self.h.net.restart()
        self.store = capability.RecordStore(self.h.folder / "capability.json")
        self.bind()

    def read_registry(self):
        self.node._EtnyPoXNode__mark_stale_integration_tests(self.images)

    def fail_test(self, failures=1, judges=True, again=None):
        """One run of the first image's test, which does not pass, its
        `failures`-th failure: its enclaves started, or, where not `judges`,
        it ended before; its next try `again` seconds on where given."""
        image, retry = self.images[0], self.agent.integration_test_retry

        def run(name, deadline):
            self.node._EtnyPoXNode__test_judged = (self.latest, "compose") if judges else None
        self.node._EtnyPoXNode__run_integration_test = run
        retry[image] = (retry.get(image, (0, 0.0))[0], 0.0)
        self.node._EtnyPoXNode__run_integration_test_if_due(image)
        assert retry[image][0] == failures
        if again is not None:
            retry[image] = (failures, time.monotonic() + again)


@pytest.mark.parametrize("images", [[TRUSTEDZONE], [PROOF]], ids=["its own test", "a test of what it needs"])
@pytest.mark.parametrize("drop", ["a new image read while it stands", "a stored pass stale at a start"])
def test_an_acceptance_that_stands_waits_for_its_trustedzones_test_and_is_withdrawn_once_the_test_failed(
        agent, monkeypatch, tmp_path, caplog, images, drop):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    tested = NodeTests(agent, monkeypatch, h, images)
    h.announce()
    h.run(14)
    assert len(h.accepted()) == 1 and h.file.record["accepted"] is not None
    tested.latest = CERTIFIED[1]
    if drop == "a new image read while it stands":
        tested.read_registry()
    else:
        tested.started_again()
    assert agent.integration_test_passed == {}
    h.run(6)
    assert "withdrawAcceptance" not in h.net.sent() and h.file.record is not None
    tested.fail_test()
    h.run(6)
    assert len(withdrawals(h)) == 1 and h.file.record is None
    assert said(caplog, "inside the claim: the node does not run its trustedzone (") == 1


def due_net(agent, monkeypatch, tmp_path):
    """(h, tested): the node's acceptance, mined, whose trustedzone's test is
    due on the image the registry certified since."""
    h = Handover(tmp_path)
    tested = NodeTests(agent, monkeypatch, h, [TRUSTEDZONE])
    h.announce()
    h.run(14)
    assert len(h.accepted()) == 1 and h.file.record["accepted"] is not None
    tested.latest = CERTIFIED[1]
    tested.read_registry()
    return h, tested


def claim_left(h):
    """The seconds of the claim left at the chain's head."""
    return h.file.record["announcedAt"] + PARAMS["farmClaimSeconds"] - h.net.chain.time_of(h.net.chain.head)


def test_failures_of_its_trustedzones_test_that_judged_nothing_leave_the_acceptance_and_a_pass_inside_the_claim_too(
        agent, monkeypatch, tmp_path):
    h, tested = due_net(agent, monkeypatch, tmp_path)
    for failures in (1, 2, 3):
        tested.fail_test(failures, judges=False, again=600)
        h.run(4)
        assert withdrawals(h) == [] and h.file.record is not None and agent.integration_test_judged == {}
    agent.integration_test_passed[TRUSTEDZONE] = CERTIFIED[1]
    agent.integration_test_retry.clear()
    h.run(4)
    assert "withdrawAcceptance" not in h.net.sent() and h.file.record is not None
    assert h.net.chain.time_of(h.net.chain.head) < h.file.record["announcedAt"] + PARAMS["farmClaimSeconds"]


@pytest.mark.parametrize("late", ["the next try falls too late", "the claim runs on to it"])
def test_an_acceptance_is_withdrawn_inside_the_claim_where_the_next_try_of_such_a_test_falls_too_late(
        agent, monkeypatch, tmp_path, caplog, late):
    caplog.set_level(logging.INFO)
    h, tested = due_net(agent, monkeypatch, tmp_path)
    last = acceptance.TEST_BEFORE_CLAIM_END_SECONDS
    tested.fail_test(1, judges=False, again=600)
    h.run(4)
    assert withdrawals(h) == [] and h.file.record is not None
    if late == "the next try falls too late":
        tested.fail_test(2, judges=False, again=claim_left(h) - last - 200)
        h.run(4)
        assert withdrawals(h) == [] and h.file.record is not None
        tested.fail_test(3, judges=False, again=claim_left(h) - last + 20)
    else:
        tested.fail_test(2, judges=False, again=0)
        h.net.jump(claim_left(h) - last - 200)
        h.run(2)
        assert withdrawals(h) == [] and h.file.record is not None
        h.net.jump(claim_left(h) - last + 20)
    h.run(4)
    (send,) = withdrawals(h)
    assert h.file.record is None and said(caplog, "inside the claim: the node does not run its trustedzone (") == 1


@pytest.mark.parametrize("ends", ["the try ends inside the wait", "the try runs on"])
def test_an_acceptance_waits_for_such_a_try_that_runs_until_the_blocks_of_a_withdrawal_before_the_claims_end(
        agent, monkeypatch, tmp_path, caplog, ends):
    """The looks are those of the ticks beside the try."""
    caplog.set_level(logging.INFO)
    h, tested = due_net(agent, monkeypatch, tmp_path)
    tested.fail_test(1, judges=False, again=0)
    due, running = acceptance.TEST_BEFORE_CLAIM_END_SECONDS, acceptance.RUNNING_TEST_BEFORE_CLAIM_END_SECONDS
    assert (due, running) == (600, 240)

    def run(name, deadline):
        for left in (due - 20, running + 60):
            h.net.jump(claim_left(h) - left)
            h.run(2)
            assert claim_left(h) < due and withdrawals(h) == [] and h.file.record is not None
        if ends == "the try runs on":
            h.net.jump(claim_left(h) - running + 5)
            h.run(4)
            assert len(withdrawals(h)) == 1 and h.file.record is None
    tested.node._EtnyPoXNode__run_integration_test = run
    assert tested.node._EtnyPoXNode__run_integration_test_if_due(TRUSTEDZONE) is True
    if ends == "the try ends inside the wait":
        assert agent.integration_test_retry[TRUSTEDZONE][0] == 2
        # Its next try begins after the claim's end.
        h.run(4)
    assert len(withdrawals(h)) == 1 and h.file.record is None
    assert said(caplog, "inside the claim: the node does not run its trustedzone (") == 1


@pytest.mark.parametrize("stands, said_as", [
    ("its challenge refused", "its challenge is refused (larger than the bound)"),
    ("its trustedzone's test failed", "the node does not run its trustedzone ("),
    ("its trustedzone's test failed before it judged anything", "the node does not run its trustedzone ("),
    ("its trustedzone's test due", None), ("the image not held", None)])
def test_past_the_claim_a_content_refused_and_a_trustedzone_whose_test_failed_are_said_once_at_warning(
        agent, monkeypatch, tmp_path, caplog, stands, said_as):
    h, tested = due_net(agent, monkeypatch, tmp_path)
    if "test" not in stands:
        agent.integration_test_passed[TRUSTEDZONE] = CERTIFIED[1]
    h.net.jump(PARAMS["farmClaimSeconds"] + 100)
    if stands == "its challenge refused":
        h.content = (placement.REFUSED, said_as)
    elif stands == "the image not held":
        h.content = (placement.WANTED, ("image",))
    elif "failed" in stands:
        tested.fail_test(judges=stands == "its trustedzone's test failed")
    h.run(5)
    lines = [r.getMessage() for r in caplog.records
             if r.levelno == logging.WARNING and "The node holds its offer past the claim of" in r.getMessage()]
    assert len(lines) == (0 if said_as is None else 1) and all(said_as in line for line in lines)
    assert withdrawals(h) == [] and h.file.record is not None


def test_no_hand_over_is_accepted_while_its_trustedzones_test_is_due(agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    tested = NodeTests(agent, monkeypatch, h, [TRUSTEDZONE])
    tested.latest = CERTIFIED[1]
    tested.read_registry()
    h.announce()
    h.run(14)
    assert h.asked() == [] and said(caplog, "the node does not run its trustedzone (") == 1


# ------------------------- a hand-over that waits for the offer beside a test

def beside_a_test(agent, monkeypatch, tested, images, steps, answer=None):
    """The images whose integration tests ran: the handle of `tested`, its
    tests those of `images`, runs each on the net's clock, the task slot
    taken and then `steps()` steps of 11 s, each a pass of the queue, a block
    and what the waits of a test ask (__give_way, and with it the tick beside
    the test over the node's own acceptance); a test that ran to its end
    answers `answer`."""
    node, h, net, runs = tested.node, tested.h, tested.h.net, []
    net.standing.busy = lambda: agent.get_task_running_on() is not None
    h.acc.clock = net.clock
    monkeypatch.setattr(agent, "time", SimpleNamespace(
        monotonic=net.clock, time=lambda: net.chain.time_of(net.chain.head)))
    for name in ("_order_looks", "_slot_taken_up", "integration_tests_settled"):
        monkeypatch.setattr(agent, name, {})

    def run_test(image, deadline):
        node._EtnyPoXNode__take_slot_for_run()
        node._EtnyPoXNode__test_judged = (tested.latest, "compose")
        runs.append(image)
        for _ in range(steps()):
            net.queue.step()
            net.chain.mine()
            net.clock.t += 11
            node._EtnyPoXNode__give_way()
        return answer
    for name, value in (("integration_images", images), ("passes_loaded", True),
                        ("matching", net.matching), ("acceptance", h.acc), ("own_handover", None),
                        ("matching_hold_reasons", lambda: []), ("verdicts_tick", lambda: None),
                        ("stopped_on_unsafe_only_platform", lambda: False), ("run_integration_test", run_test),
                        ("clean_up_integration_test", lambda: None), ("log_runnable_trustedzones", lambda: None)):
        setattr(node, f"_EtnyPoXNode__{name}", value)
    return runs


@pytest.mark.parametrize("passes", [True, False], ids=["the test passes", "the test fails"])
def test_the_ticks_beside_the_test_of_its_trustedzone_withdraw_no_acceptance_and_a_failed_test_does(
        agent, monkeypatch, tmp_path, passes):
    """The registry certifies a new image of the trustedzone while an
    acceptance stands inside its claim: the looks of the ticks beside that
    image's test leave it, and the look after the test's end judges it by
    the test."""
    h = Handover(tmp_path)
    tested = NodeTests(agent, monkeypatch, h, [TRUSTEDZONE])
    h.announce()
    h.run(14)
    assert len(h.accepted()) == 1 and h.file.record["accepted"] is not None
    looks, look = [], h.acc.look
    h.acc.look = lambda reasons, leaving: looks.append(agent.get_task_running_on()) or look(reasons, leaving)
    runs = beside_a_test(agent, monkeypatch, tested, [TRUSTEDZONE], lambda: 18,
                         (CERTIFIED[1], None, None) if passes else None)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__admit_capability_record", lambda *args, **kwargs: None)
    tested.node._EtnyPoXNode__validator_registry_address = lambda: ""
    tested.latest = CERTIFIED[1]
    tested.read_registry()
    assert tested.node._EtnyPoXNode__run_integration_test_if_due(TRUSTEDZONE, own_slot=True) is True
    # The look before the slot is taken, then one a minute.
    assert runs == [TRUSTEDZONE] and looks == [None] + ["this network"] * 3
    assert agent.integration_test_passed == ({TRUSTEDZONE: CERTIFIED[1]} if passes else {})
    assert "withdrawAcceptance" not in h.net.sent() and h.file.record is not None
    h.run(6)
    assert len(withdrawals(h)) == (0 if passes else 1) and (h.file.record is not None) is passes


def test_a_test_gives_way_to_a_hand_over_that_waits_for_the_offer_and_the_starts_tests_wait_for_it(
        agent, monkeypatch, tmp_path, caplog):
    """An integration test that took the task slot runs, and the tick beside
    it finds an announced hand-over of an order of fewer GFLOPS than the
    node's offer states. The standing replaces no offer while a task runs:
    the test gives way, no test of the start runs until the offer states the
    order's GFLOPS, and the hand-over is accepted."""
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path, gflops=200)
    other = "another trustedzone"
    tested = NodeTests(agent, monkeypatch, h, [TRUSTEDZONE])
    node, net = tested.node, h.net
    runs = beside_a_test(agent, monkeypatch, tested, [TRUSTEDZONE, other],
                         lambda: 3 if h.file.record is not None else 60)
    # The trustedzone's own test passed and its record stands.
    agent.integration_test_remeasure.clear()
    offer = net.standing.offer.dp_request_id
    h.announce()
    assert node._EtnyPoXNode__run_integration_test_if_due(other, own_slot=True) is None
    assert runs == [other] and agent.get_task_running_on() is None and other not in agent.integration_test_retry
    assert (f"Integration test of {other} gives way: the hand-over of order {ANNOUNCED} on this network waits for the "
            f"node's offer to state the order's GFLOPS; it runs again once what held it back has ended, counted as no "
            f"failure") in caplog.messages
    assert added_gflops(h) == [250] and net.standing.offer.dp_request_id == offer and h.asked() == []
    # The start's tests wait for the offer, and run once it states them.
    for _ in range(60):
        assert node._EtnyPoXNode__run_start_integration_tests() is (acceptance.offer_awaited() is None)
        if acceptance.offer_awaited() is None:
            break
        assert runs == [other]
        h.tick()
    assert added_gflops(h) == [250, 200] and runs == [other, other]
    h.run(14)
    assert len(h.accepted()) == 1


@pytest.mark.parametrize("end", ["the offer states them, its image not held", "its claim is over",
                                 "a handle built anew"])
def test_a_hand_over_waits_for_the_offer_until_the_offer_states_its_gflops_or_its_claim_is_over(tmp_path, end):
    h = Handover(tmp_path, gflops=200)
    h.content = (placement.WANTED, ("image",))
    if end != "the offer states them, its image not held":
        h.net.busy = True
    h.announce()
    for _ in range(20):
        h.tick()
        if acceptance.offer_awaited() is not None:
            break
    assert acceptance.offer_awaited() == ("this network", ANNOUNCED) and h.acc.bound[:2] == (RESERVATION, ANNOUNCED)
    if end == "its claim is over":
        h.net.jump(3600)
    elif end == "a handle built anew":
        h.new_acceptance()
        assert acceptance.offer_awaited() is None
        return
    h.run(20)
    assert acceptance.offer_awaited() is None and h.asked() == []
    assert (h.acc.bound is None) is (end == "its claim is over")


def awaited_net(tmp_path):
    """The farm's announcement of an order of fewer GFLOPS than the node's
    offer states, which waits for the offer."""
    h = Handover(tmp_path, gflops=200)
    h.announce()
    for _ in range(20):
        h.tick()
        if acceptance.offer_awaited() is not None:
            break
    assert acceptance.offer_awaited() == ("this network", ANNOUNCED) and h.acc.bound[:2] == (RESERVATION, ANNOUNCED)
    return h


def test_the_test_of_its_trustedzone_due_while_it_waits_for_the_offer_runs_and_the_hand_over_is_then_accepted(
        agent, monkeypatch, tmp_path):
    """The image registry certifies a new image of the trustedzone while the
    hand-over waits for the offer: the next look leaves the test to run, no
    offer is replaced and nothing accepted before it passed."""
    h = Handover(tmp_path, gflops=200)
    tested = NodeTests(agent, monkeypatch, h, [TRUSTEDZONE])
    node = tested.node
    runs = beside_a_test(agent, monkeypatch, tested, [TRUSTEDZONE], lambda: 18, (CERTIFIED[1], None, None))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__admit_capability_record", lambda *args, **kwargs: None)
    node._EtnyPoXNode__validator_registry_address = lambda: ""
    h.net.busy = True
    h.net.standing.busy = lambda: h.net.busy or agent.get_task_running_on() is not None
    h.announce()
    h.run(12)
    assert acceptance.offer_awaited() == ("this network", ANNOUNCED) and node._EtnyPoXNode__own_runs_wait() is True
    tested.latest = CERTIFIED[1]
    tested.read_registry()
    assert agent.integration_test_passed == {}
    h.tick()
    assert acceptance.offer_awaited() is None and node._EtnyPoXNode__own_runs_wait() is False
    h.net.busy = False
    assert node._EtnyPoXNode__run_integration_test_if_due(TRUSTEDZONE, own_slot=True) is True
    assert runs == [TRUSTEDZONE] and agent.integration_test_passed == {TRUSTEDZONE: CERTIFIED[1]}
    assert h.asked() == []
    h.run(40)
    assert added_gflops(h) == [250, 200] and len(h.accepted()) == 1


@pytest.mark.parametrize("due", [False, True], ids=["nothing else against it", "its trustedzone's test due"])
def test_between_the_offers_cancel_and_its_add_the_hand_over_waits_for_the_offer_where_nothing_else_stands(tmp_path,
                                                                                                          due):
    h = awaited_net(tmp_path)
    if due:
        h.trustedzone, h.acc.untested = "its integration test is due", lambda metadata1: (False, 0.0)
    between = 0
    for _ in range(60):
        h.tick()
        if h.net.standing.offer is None:
            between += 1
            assert acceptance.offer_awaited() == (None if due else ("this network", ANNOUNCED))
        elif between:
            break
    assert between > 0 and added_gflops(h) == [250, 200]


@pytest.mark.parametrize("due", [False, True], ids=["nothing else against it", "its trustedzone's test due"])
def test_a_reason_that_passes_between_the_offers_cancel_and_its_add_leaves_the_hand_over_waiting_for_the_offer(
        tmp_path, monkeypatch, due):
    clock = SimpleNamespace(now=5000.0)
    monkeypatch.setattr(acceptance, "time", SimpleNamespace(monotonic=lambda: clock.now))
    h = awaited_net(tmp_path)
    for _ in range(60):
        h.tick()
        if h.net.standing.offer is None:
            break
    assert h.net.standing.offer is None
    h.holding = REASON
    look(h)
    assert acceptance.offer_awaited() is None and h.acc.bound[:2] == (RESERVATION, ANNOUNCED)
    h.holding = ()
    if due:
        h.trustedzone, h.acc.untested = "its integration test is due", lambda metadata1: (False, 0.0)
    look(h)
    assert h.net.standing.offer is None
    assert acceptance.offer_awaited() == (None if due else ("this network", ANNOUNCED))
    if not due:
        # No longer than what is left of the claim.
        left = (h.acc.found[(RESERVATION, ANNOUNCED)]["time"] + PARAMS["farmClaimSeconds"]
                - h.net.chain.time_of(h.net.chain.head))
        clock.now += left - 1
        assert acceptance.offer_awaited() == ("this network", ANNOUNCED)
        clock.now += 1
        assert acceptance.offer_awaited() is None


@pytest.mark.parametrize("stands", ["a reason to take no order", "a leave", "an exclusion"])
def test_a_hand_over_waits_for_the_offer_at_no_look_that_finds_another_thing_against_it(tmp_path, stands):
    h = Handover(tmp_path, gflops=200)
    h.net.busy = True
    h.announce()
    h.run(12)
    assert acceptance.offer_awaited() == ("this network", ANNOUNCED)
    if stands == "an exclusion":
        h.broker.excluded[NODE.lower()] = 2 ** 40
    else:
        h.holding, h.leaving = (REASON, False) if stands == "a reason to take no order" else ((), True)
    look(h)
    assert acceptance.offer_awaited() is None and h.acc.bound[:2] == (RESERVATION, ANNOUNCED)
    h.holding, h.leaving = (), False
    h.broker.excluded.clear()
    look(h)
    assert acceptance.offer_awaited() == ("this network", ANNOUNCED)


def test_a_hand_over_waits_for_the_offer_no_longer_than_its_claim_whatever_handle_looks_at_it(tmp_path, monkeypatch):
    clock = SimpleNamespace(now=5000.0)
    monkeypatch.setattr(acceptance, "time", SimpleNamespace(monotonic=lambda: clock.now))
    h = Handover(tmp_path, gflops=200)
    h.net.busy = True
    h.announce()
    h.run(12)
    assert acceptance.offer_awaited() == ("this network", ANNOUNCED)
    look(h)
    left = (h.acc.found[(RESERVATION, ANNOUNCED)]["time"] + PARAMS["farmClaimSeconds"]
            - h.net.chain.time_of(h.net.chain.head))
    assert 0 < left < PARAMS["farmClaimSeconds"]
    clock.now += left - 1
    assert acceptance.offer_awaited() == ("this network", ANNOUNCED)
    clock.now += 1
    assert acceptance.offer_awaited() is None


@pytest.mark.parametrize("waits", [(False, 0.0), (True, 0.0), None],
                         ids=["due", "failed before it judged anything", "failed"])
def test_the_image_and_the_challenge_are_asked_for_while_its_trustedzones_test_is_due(tmp_path, caplog, waits):
    caplog.set_level(logging.INFO)
    h, due = Handover(tmp_path), waits == (False, 0.0)
    asked = []
    h.acc.content = lambda strings: asked.append(tuple(strings)) or h.content
    h.content = (placement.WANTED, ("image", "challenge"))
    h.trustedzone, h.acc.untested = (placement.NOT_NOW, "its test has not passed"), lambda metadata1: waits
    h.announce()
    h.run(14)
    assert set(asked) == ({STRINGS} if due else set()) and h.asked() == []
    assert h.acc.awaited == ({(RESERVATION, ANNOUNCED): CIDS[0]} if due else {})
    assert said(caplog, "the node does not run its trustedzone (its test has not passed)") == 1
    h.content, h.trustedzone = (placement.HELD, None), None
    h.run(4)
    assert len(h.accepted()) == 1


# ------------------------------------------- an offer no look has read yet

def read_ends():
    raise pox_client.ReadEnd("the RPC gives no answer")


@pytest.mark.parametrize("held", ["its first read gives no answer", "its own withdrawal is still out"])
def test_an_acceptance_is_not_withdrawn_for_an_offer_the_standing_has_not_read_since_the_start(
        agent, monkeypatch, tmp_path, caplog, held):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    tested = NodeTests(agent, monkeypatch, h, [TRUSTEDZONE])
    h.announce()
    h.run(14)
    assert len(h.accepted()) == 1 and h.file.record["accepted"] is not None
    tested.started_again()
    standing_ = h.net.standing
    if held == "its first read gives no answer":
        standing_.read = read_ends
    else:
        standing_._withdrawal_held = lambda: "sent"
    h.run(4)
    assert standing_.offer is None and h.acc.look_at is not None
    assert "withdrawAcceptance" not in h.net.sent() and h.file.record is not None
    del standing_.__dict__["read" if held == "its first read gives no answer" else "_withdrawal_held"]
    h.net.clock.t += standing.LOOK_SECONDS
    h.run(4)
    assert standing_.offer is not None and "withdrawAcceptance" not in h.net.sent() and h.file.record is not None


def test_an_acceptance_is_withdrawn_once_the_standing_read_that_the_node_keeps_no_offer(agent, monkeypatch, tmp_path,
                                                                                       caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    NodeTests(agent, monkeypatch, h, [TRUSTEDZONE])
    h.announce()
    h.run(14)
    assert h.file.record["accepted"] is not None and h.net.standing.offer_read
    h.net.standing.offer = None
    h.net.standing.tick = lambda *args, **kwargs: "idle"
    h.run(6)
    assert len(withdrawals(h)) == 1 and said(caplog, "inside the claim: the node keeps no offer") == 1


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
