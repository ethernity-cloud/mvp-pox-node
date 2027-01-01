"""What the node holds of a reservation's template before it accepts a
hand-over and before its own place on a reservation (etny-node.py
__acceptance_content): the image its strings name and their stored challenge,
each asked for whatever the state of the other. A challenge that fails the
envelope's form is refused; one nobody serves is waited for, the image fetched
meanwhile; one whose file is gone withdraws no acceptance that stands, one
refused does. The acceptance (acceptance.Acceptance) is the one the agent
binds, on test_acceptance's net, the look (keeper_place.ReservationLook)
test_reservation_look's; the challenges are fetched and read through the
agent's own hooks over test_placement_challenge's stand-in of
Storage.fetch_file, the images through test_placement_images' Store."""
import logging
import os
from types import SimpleNamespace

import pytest

import placement
import utils
from broker_net import RESERVATION
from placement_net import CODE, COMPOSE, INPUT, TREE
from stored_challenges import line
from test_acceptance import ANNOUNCED, TRUSTEDZONE, Handover, NodeTests, process, said, withdrawals  # noqa: F401
from test_order_run import agent, registry_of  # noqa: F401
from test_placement_challenge import FIELD, lodged  # noqa: F401
from test_placement_images import Store, images_on
from test_reservation_look import TURN, Keeper

STORED = line()
CID = utils.unixfs_cid(STORED)
NO_ENVELOPE = b"AAAA"
NO_FORM = f"its challenge is refused ({FIELD} is no envelope of a suite 2 challenge (form))"
FETCHED = [("compose", COMPOSE), ("tree", TREE)]


def strings_of(stored):
    """A template's strings that name the challenge of the bytes `stored`."""
    return f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{utils.unixfs_cid(stored)}:certificate", f"v3:{CODE}", f"v4:{INPUT}"


class Content:
    """The network's images over a Store and its challenges over `lodged`'s,
    and an image registry that records TREE with COMPOSE."""

    def __init__(self, agent, monkeypatch, lodged):
        self.agent, self.monkeypatch, self.lodged = agent, monkeypatch, lodged
        self.store = Store()
        self.images = images_on(self.store)
        monkeypatch.setattr(placement, "_images", {"this network": self.images})
        monkeypatch.setattr(placement, "_challenges", {"this network": lodged.challenges})
        self.records = {TREE: ("certificate", COMPOSE)}

    def handover(self, folder, stored):
        """A Handover whose template names the challenge `stored`, its
        acceptance bound by the agent's handle `node`."""
        h = Handover(folder, versions={1: strings_of(stored)})
        self.node = NodeTests(self.agent, self.monkeypatch, h, [TRUSTEDZONE], registry_of(self.records)).node
        return h

    def keeper(self, folder, stored):
        """A Keeper whose template names the challenge `stored`, its look's
        content the handle's."""
        self.handover(folder / "handover", stored)
        k = Keeper(folder, versions={1: strings_of(stored)})
        k.look.content = self.node._EtnyPoXNode__acceptance_content
        return k

    def settle(self):
        """Waits until no fetch runs."""
        self.lodged.settle()
        if self.images.thread is not None:
            self.images.thread.join(10)
            assert not self.images.thread.is_alive()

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
    assert content.store.fetched == FETCHED and content.images.state(TREE, COMPOSE)[0] == placement.HELD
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
    content.handover(tmp_path / "handover", STORED)
    content.node._EtnyPoXNode__image_registry = SimpleNamespace(functions=SimpleNamespace(imageDetails=no_answer))
    state = content.node._EtnyPoXNode__acceptance_content
    assert state(strings_of(STORED)) == (placement.WANTED, ("image", "challenge"))
    content.settle()
    assert content.lodged.asked() == [CID] and content.store.fetched == []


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
