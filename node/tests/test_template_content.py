"""What the node holds of a reservation's template before it accepts a
hand-over and before its own place on a reservation (etny-node.py
__template_content): the image its strings name and their stored challenge,
each asked for whatever the state of the other, a hand-over's image before
every request's and a reservation's the node follows in its turn. A challenge that fails the
envelope's form is refused; one nobody serves is waited for, the image fetched
meanwhile; one whose file is gone withdraws no acceptance that stands, one
refused does. An image tree the node is kept off (placement.Images.kept_off)
holds the acceptance of a hand-over and a place on a reservation back while
it is, withdraws an acceptance that stands inside its claim, and holds the
acceptor's own place not. The acceptance (acceptance.Acceptance) is the one the agent
binds, on test_acceptance's net, the look (keeper_place.ReservationLook)
test_reservation_look's; the challenges are fetched and read through the
agent's own hooks over test_placement_challenge's stand-in of
Storage.fetch_file, the images through test_placement_images' Store."""
import logging
import os
import threading
from types import SimpleNamespace

import pytest

import placement
import standing
import utils
from broker_net import RESERVATION
from placement_net import CODE, COMPOSE, INPUT, TREE
from stored_challenges import line
from test_acceptance import (ANNOUNCED, PARAMS, SHORT, TRUSTEDZONE, Handover, NodeTests, process, said,  # noqa: F401
                             withdrawals)
from test_acceptor_place import DUE, Acceptor
from test_order_run import agent, registry_of  # noqa: F401
from test_placement_challenge import FIELD, lodged  # noqa: F401
from test_placement_images import BUILD, HELD_IMAGE, IMAGE, Clock, Store, images_on
from test_reservation_look import TURN, Keeper

STORED = line()
CID = utils.unixfs_cid(STORED)
NO_ENVELOPE = b"AAAA"
NO_FORM = f"its challenge is refused ({FIELD} is no envelope of a suite 2 challenge (form))"
FETCHED = [("compose", COMPOSE), ("tree", TREE)]


def strings_of(stored, tree=TREE):
    """A template's strings that name the challenge of the bytes `stored` and
    the image tree `tree`."""
    return f"v3:{tree}:{TRUSTEDZONE}:{COMPOSE}:{utils.unixfs_cid(stored)}:certificate", f"v3:{CODE}", f"v4:{INPUT}"


class Content:
    """The network's images over a Store and the clock `clock`, its
    challenges over `lodged`'s, and an image registry that records TREE with
    COMPOSE."""

    def __init__(self, agent, monkeypatch, lodged):
        self.agent, self.monkeypatch, self.lodged = agent, monkeypatch, lodged
        self.store, self.clock = Store(), Clock()
        self.images = images_on(self.store, self.clock)
        monkeypatch.setattr(placement, "_images", {"this network": self.images})
        monkeypatch.setattr(placement, "_challenges", {"this network": lodged.challenges})
        self.records = {TREE: ("certificate", COMPOSE)}

    def handover(self, folder, stored, **options):
        """A Handover of `options` whose template names the challenge
        `stored`, its acceptance bound by the agent's handle `node`; its
        `short` is why the free disk of that handle takes no further
        image."""
        self.h = h = Handover(folder, versions={1: strings_of(stored)}, **options)
        self.node = NodeTests(self.agent, self.monkeypatch, h, [TRUSTEDZONE], registry_of(self.records)).node
        return h

    def keeper(self, folder, stored):
        """A Keeper whose template names the challenge `stored`, its look's
        content the handle's."""
        self.handover(folder / "handover", stored)
        k = Keeper(folder, versions={1: strings_of(stored)})
        k.look.content = self.node._EtnyPoXNode__reservation_look.content
        return k

    def settle(self):
        """Waits until no fetch runs."""
        self.lodged.settle()
        thread = self.images.thread
        if thread is not None:
            thread.join(10)
            assert not thread.is_alive()

    def run(self, net, ticks):
        """`ticks` of `net`, the fetches each began ended before the next."""
        for _ in range(ticks):
            net.tick()
            self.settle()

    def served_again(self):
        """STORED served, and the time at which it is asked for again."""
        self.lodged.serve(STORED)
        self.lodged.clock.t += placement.IMAGE_AGAIN_SECONDS


@pytest.fixture
def content(agent, monkeypatch, tmp_path, lodged):
    (tmp_path / "handover").mkdir()
    return Content(agent, monkeypatch, lodged)


# ------------------------------------------------------------ the acceptance

@pytest.mark.parametrize("stored, why", [(NO_ENVELOPE, NO_FORM),
                                         (STORED + b"\n", f"its challenge is refused ({FIELD} is not standard base64)")],
                         ids=["no envelope", "a line feed after it"])
def test_a_hand_over_whose_challenge_is_outside_its_form_is_not_accepted_and_is_dropped(tmp_path, content, caplog,
                                                                                         stored, why):
    caplog.set_level(logging.INFO)
    h = content.handover(tmp_path / "handover", stored)
    content.lodged.serve(stored)
    h.announce()
    content.run(h, 14)
    assert h.asked() == [] and h.acc.found == {} and h.file.record is None
    assert said(caplog, f"The hand-over of order {ANNOUNCED} (reservation {RESERVATION}) is not accepted: {why}") == 1


def test_a_hand_over_whose_challenge_nobody_serves_is_accepted_once_it_comes_its_image_fetched_meanwhile(
        tmp_path, content, caplog):
    caplog.set_level(logging.INFO)
    h = content.handover(tmp_path / "handover", STORED)
    h.announce()
    content.run(h, 14)
    assert h.asked() == [] and h.file.record is None and content.lodged.asked() == [CID]
    assert content.store.fetched == FETCHED and content.images.state(*IMAGE)[0] == placement.HELD
    assert said(caplog, "its image and its challenge are not held yet; they are fetched, and the hand-over is accepted "
                        "once the node holds them, until its claim ends at ") == 1
    assert said(caplog, "its challenge is not held yet; it is fetched, and the hand-over is accepted once the node "
                        "holds it, until its claim ends at ") == 1
    content.served_again()
    content.run(h, 4)
    assert len(h.accepted()) == 1


def test_the_challenge_is_asked_for_while_the_image_registry_gives_no_answer(tmp_path, content):
    def no_answer(tree):
        raise ConnectionError("the RPC gives no answer")
    h = content.handover(tmp_path / "handover", STORED)
    content.node._EtnyPoXNode__image_registry = SimpleNamespace(functions=SimpleNamespace(imageDetails=no_answer))
    assert h.acc.content(strings_of(STORED)) == (placement.WANTED, ("image", "challenge"))
    content.settle()
    assert content.lodged.asked() == [CID] and content.store.fetched == []


def test_a_hand_overs_image_is_fetched_before_a_followed_reservations_and_that_one_in_its_turn(tmp_path, content):
    """While a request's image is fetched and another's waits, a pass asks
    the hand-over's image and then the reservation's, twice: the hand-over's
    is fetched next, the other request's after it, the reservation's last;
    and with five trees standing for requests the last pass named, the
    hand-over's alone is fetched."""
    h = content.handover(tmp_path / "handover", STORED)
    acceptance_of, look_of = h.acc.content, content.node._EtnyPoXNode__reservation_look.content
    store, images = content.store, content.images
    trees = [utils.unixfs_cid(b"image tree %d" % n) for n in range(6)]
    running, waiting, handed_over, followed, sixth, seventh = trees
    content.records.update({tree: ("certificate", COMPOSE) for tree in trees})
    store.hold[running] = threading.Event()
    images.state(running, COMPOSE, TRUSTEDZONE)
    images.state(waiting, COMPOSE, TRUSTEDZONE)
    for _ in range(2):
        assert acceptance_of(strings_of(STORED, handed_over))[1] == ("image", "challenge")
        assert look_of(strings_of(STORED, followed))[1] == ("image", "challenge")
    store.hold[running].set()
    content.settle()
    assert [cid for what, cid in store.fetched if what == "tree"] == [running, handed_over, waiting, followed]
    store.standing.append("a fifth request's")
    images.passed(store.standing)
    look_of(strings_of(STORED, seventh))
    acceptance_of(strings_of(STORED, sixth))
    content.settle()
    assert [cid for what, cid in store.fetched if what == "tree"][4:] == [sixth] and store.removed == []


def accepted(tmp_path, content):
    """The Handover of STORED's template whose acceptance is mined, image
    and challenge held."""
    content.lodged.serve(STORED)
    h = content.handover(tmp_path / "handover", STORED)
    h.announce()
    content.run(h, 16)
    assert len(h.accepted()) == 1 and h.file.record["accepted"] is not None
    return h


def test_an_acceptance_that_stands_is_not_withdrawn_for_a_challenge_whose_file_is_gone(tmp_path, content):
    h = accepted(tmp_path, content)
    os.remove(content.lodged.folder / CID)
    content.lodged.served.clear()
    content.run(h, 6)
    assert content.lodged.asked() == [CID] * 2 and not (content.lodged.folder / CID).exists()
    assert "withdrawAcceptance" not in h.net.sent() and h.file.record is not None


def test_an_acceptance_that_stands_is_withdrawn_for_a_challenge_that_is_refused(tmp_path, content, caplog):
    caplog.set_level(logging.INFO)
    h = accepted(tmp_path, content)
    os.remove(content.lodged.folder / CID)
    content.lodged.raises[CID] = utils.OtherBytes(CID, "other bytes")
    content.run(h, 6)
    assert len(withdrawals(h)) == 1 and h.file.record is None
    assert said(caplog, f"inside the claim: its challenge is refused (no bytes of {FIELD} give its CID)") == 1


# ----------------------------------- an image tree the node is kept off

MARKED = (f"the CAS of every member asked refused the trustedzone of the certified build {BUILD.tree} its image tree "
          f"holds, for order 7")
NO_SECURELOCK = "the securelock's container of its image tree did not start on this node for order 7"


def keep_off(images, why):
    if why == MARKED:
        images.refused_by_members(BUILD, 7)
    else:
        images.ran_without_securelock(TREE, 7)


kept_offs = pytest.mark.parametrize("why", [MARKED, NO_SECURELOCK],
                                    ids=["a build the members refused", "no securelock started"])


@kept_offs
def test_a_hand_over_of_a_tree_the_node_is_kept_off_is_kept_to_its_claims_end_said_once_and_nothing_of_it_is_fetched(
        tmp_path, content, caplog, why):
    caplog.set_level(logging.INFO)
    content.lodged.serve(STORED)
    h = content.handover(tmp_path / "handover", STORED)
    keep_off(content.images, why)
    h.announce()
    content.run(h, 14)
    key = (RESERVATION, ANNOUNCED)
    assert h.asked() == [] and list(h.acc.found) == [key] and h.file.record is None and content.store.fetched == []
    claim_end = standing.utc(h.acc.found[key]["time"] + PARAMS["farmClaimSeconds"])
    assert said(caplog, f"{why}; it is accepted once nothing keeps the node off its image, until its claim ends at "
                        f"{claim_end}") == 1
    h.net.jump(PARAMS["farmClaimSeconds"] + 100)
    h.net.chain.mine()
    content.run(h, 4)
    assert h.asked() == [] and h.acc.found == {} and content.store.fetched == []
    assert said(caplog, f"The hand-over of order {ANNOUNCED} (reservation {RESERVATION}) is not accepted: its claim "
                        f"ended at {claim_end}") == 1


def test_a_hand_over_announced_while_the_node_is_kept_off_its_tree_asks_for_no_other_offer(tmp_path, content):
    """An offer of more GFLOPS than the announced order's stands: the
    standing is asked to replace it once nothing keeps the node off the
    tree."""
    content.lodged.serve(STORED)
    h = content.handover(tmp_path / "handover", STORED, gflops=200)
    keep_off(content.images, NO_SECURELOCK)
    h.announce()
    content.run(h, 14)
    assert h.acc.facts() is None and list(h.acc.found) == [(RESERVATION, ANNOUNCED)]
    content.images.securelock_started(TREE)
    content.run(h, 1)
    assert h.acc.facts() == standing.Accepting(200, False)


@kept_offs
def test_an_acceptance_that_stands_is_withdrawn_inside_its_claim_once_the_node_is_kept_off_its_tree(
        tmp_path, content, caplog, why):
    caplog.set_level(logging.INFO)
    h = accepted(tmp_path, content)
    keep_off(content.images, why)
    content.run(h, 6)
    assert len(withdrawals(h)) == 1 and h.file.record is None
    assert said(caplog, f"inside the claim: its image is refused ({why})") == 1


@kept_offs
def test_the_acceptors_place_is_sent_though_the_node_is_kept_off_the_tree(tmp_path, content, why):
    acceptance_of = content.handover(tmp_path / "handover", STORED).acc.content
    keep_off(content.images, why)
    a = Acceptor(tmp_path)
    a.acceptance.content = acceptance_of
    assert a.acceptance.content(strings_of(STORED)) == (placement.NOT_NOW, why)
    a.to_head(DUE + 2)
    assert len(a.handed()) == 1


def a_day_later(content):
    content.clock.t += placement.REFUSED_BUILD_SECONDS


@pytest.mark.parametrize("end", [a_day_later, lambda content: content.images.securelock_started(TREE)],
                         ids=["a day later", "a run of the tree started its securelock"])
def test_a_hand_over_announced_under_the_mark_of_a_tree_run_without_its_securelock_is_accepted_after_the_marks_end(
        tmp_path, content, end):
    content.lodged.serve(STORED)
    h = content.handover(tmp_path / "handover", STORED)
    keep_off(content.images, NO_SECURELOCK)
    h.announce()
    content.run(h, 14)
    assert h.acc.content(strings_of(STORED)) == (placement.NOT_NOW, NO_SECURELOCK) and h.asked() == []
    end(content)
    content.run(h, 6)
    assert len(h.accepted()) == 1 and h.file.record["accepted"] is not None and content.store.fetched == FETCHED


@pytest.mark.parametrize("why, end", [
    (MARKED, lambda content: content.images.admitted(BUILD.tree)), (MARKED, a_day_later),
    (NO_SECURELOCK, lambda content: content.images.securelock_started(TREE)), (NO_SECURELOCK, a_day_later)],
    ids=["the build admitted", "the members' refusal a day old", "its securelock started", "the failed start a day old"])
def test_a_place_on_a_reservation_waits_while_the_node_is_kept_off_its_tree_said_once(tmp_path, content, caplog, why,
                                                                                      end):
    caplog.set_level(logging.INFO)
    content.lodged.serve(STORED)
    k = content.keeper(tmp_path, STORED)
    keep_off(content.images, why)
    while k.net.chain.head < TURN + 12:
        content.run(k, 1)
    assert k.handed() == [] and RESERVATION in k.look.file.follows and content.store.fetched == []
    assert said(caplog, f"Reservation {RESERVATION}: {why}; the node's place waits") == 1
    end(content)
    content.run(k, 6)
    assert k.handed() and content.store.fetched == FETCHED


@pytest.mark.parametrize("ahead", [True, False], ids=["an acceptance", "a place"])
def test_an_image_held_since_it_was_asked_for_whose_build_the_members_refused_is_no_content_held(
        tmp_path, content, monkeypatch, ahead):
    """The image's fetch ends between the two reads of what keeps the node
    off its tree."""
    h = content.handover(tmp_path / "handover", STORED)
    content_of = h.acc.content if ahead else content.node._EtnyPoXNode__reservation_look.content
    keep_off(content.images, MARKED)
    content.store.builds.unknown.add(TREE)
    monkeypatch.setattr(content.images, "state", lambda *args, **rest: (
        content.store.builds.unknown.clear() or (placement.HELD, HELD_IMAGE)))
    assert content_of(strings_of(STORED)) == (placement.NOT_NOW, MARKED)


# ------------------------------------------------------- a short disk

def test_while_the_disk_is_short_nothing_is_accepted_and_nothing_of_the_hand_over_fetched(tmp_path, content, caplog):
    caplog.set_level(logging.INFO)
    content.lodged.serve(STORED)
    h = content.handover(tmp_path / "handover", STORED)
    h.short = SHORT
    h.announce()
    content.run(h, 14)
    assert h.asked() == [] and content.store.fetched == [] and content.lodged.asked() == []
    assert said(caplog, f": {SHORT}; it is accepted once the disk holds that much, until its claim ends at ") == 1
    h.short = None
    content.run(h, 4)
    assert len(h.accepted()) == 1 and content.store.fetched == FETCHED


def test_an_acceptance_that_stands_is_not_withdrawn_while_the_disk_is_short_and_its_place_goes(tmp_path, content):
    h = accepted(tmp_path, content)
    h.short = SHORT
    content.run(h, 6)
    assert "withdrawAcceptance" not in h.net.sent() and h.file.record["accepted"] is not None
    assert h.acc.content(strings_of(STORED)) == (placement.HELD, None)
    a = Acceptor(tmp_path)
    a.acceptance.content, a.acceptance.disk_short = h.acc.content, h.acc.disk_short
    a.to_head(DUE + 2)
    assert len(a.handed()) == 1


def test_a_place_on_a_reservation_waits_while_the_disk_is_short_said_once(tmp_path, content, caplog):
    caplog.set_level(logging.INFO)
    content.lodged.serve(STORED)
    k = content.keeper(tmp_path, STORED)
    content.h.short = SHORT
    while k.net.chain.head < TURN + 12:
        content.run(k, 1)
    assert k.handed() == [] and RESERVATION in k.look.file.follows
    assert content.store.fetched == [] and content.lodged.asked() == []
    assert said(caplog, f"Reservation {RESERVATION}: {SHORT}; the node's place waits") == 1
    content.h.short = None
    content.run(k, 6)
    assert k.handed() and content.store.fetched == FETCHED


# ------------------------------------------- the place on a reservation

def test_a_reservation_whose_challenge_is_outside_its_form_is_not_placed_on_and_followed_no_more(tmp_path, content,
                                                                                                 caplog):
    caplog.set_level(logging.INFO)
    k = content.keeper(tmp_path, NO_ENVELOPE)
    content.lodged.serve(NO_ENVELOPE)
    while k.net.chain.head < TURN + 12:
        content.run(k, 1)
    assert k.handed() == [] and k.look.file.follows == {}
    assert said(caplog, f"Reservation {RESERVATION}: {NO_FORM}; the node follows it no more") == 1


def test_a_reservation_whose_challenge_nobody_serves_is_placed_on_once_it_comes_its_image_fetched_meanwhile(
        tmp_path, content, caplog):
    caplog.set_level(logging.INFO)
    k = content.keeper(tmp_path, STORED)
    while k.net.chain.head < TURN + 12:
        content.run(k, 1)
    assert k.handed() == [] and RESERVATION in k.look.file.follows and content.store.fetched == FETCHED
    assert said(caplog, f"Reservation {RESERVATION}: its challenge is fetched before the node's place") == 1
    content.served_again()
    content.run(k, 4)
    assert k.handed()
