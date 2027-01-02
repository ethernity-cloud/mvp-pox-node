"""A hand-over announced while the node is paused in PoxMatching
(acceptance.Acceptance._checks: nodeTermsOf, or a pause the queue holds), on
the acceptance's stand-in (test_acceptance.Handover): nothing is accepted and
no offer replaced before the announce that ends the pause, one line says so,
and the hand-over is accepted after it inside its claim; one whose claim ends
first is not accepted; a pause read inside the claim of an acceptance that
stands withdraws it."""
import logging

import pytest

import matching
import matching_node
import sends
import standing
from standing_net import NODE
from test_acceptance import ANNOUNCED, CLIENT, REASON, Handover, accepted_net, process, said  # noqa: F401
from test_standing import HELD, leaves, reading  # noqa: F401

PAUSED = "the node is paused in PoxMatching until its next announce"
# minPauseSeconds of the parameter set in force.
PAUSE_SECONDS = 3600


def looks(h, passes):
    """Passes, each of them a look of the standing."""
    for _ in range(passes):
        h.net.clock.t += standing.LOOK_SECONDS
        h.tick()


def is_paused(h):
    return CLIENT.view("nodeTermsOf", NODE, block=h.net.chain.head).paused


def paused_net(tmp_path, before=lambda h: None, **values):
    """The node paused by a reason that ended, its offer added again and not
    announced; `before` called once the reason arose."""
    h = Handover(tmp_path, **values)
    h.holding = REASON
    before(h)
    looks(h, 8)
    assert h.net.sent()[-2:] == ["pause", "_cancelDPRequest"] and is_paused(h)
    h.holding = ()
    looks(h, 4)
    assert h.net.sent()[-1] == "addDPRequestV2" and is_paused(h)
    return h


def paused_at(h):
    return h.net.state(h.net.chain.head)["period"]["to"]


def names(h, since):
    return h.net.sent()[since:]


def test_a_hand_over_announced_while_the_node_is_paused_is_accepted_after_the_announce_that_ends_the_pause(tmp_path,
                                                                                                          caplog):
    caplog.set_level(logging.INFO)
    h = paused_net(tmp_path)
    before = len(h.net.sent())
    h.announce()
    looks(h, 12)
    assert names(h, before) == [] and h.asked() == []
    assert said(caplog, f"The hand-over of order {ANNOUNCED} (reservation ") == 1 and said(caplog, PAUSED) == 1
    h.net.jump(paused_at(h) + PAUSE_SECONDS - h.net.chain.time_of(h.net.chain.head))
    looks(h, 8)
    assert names(h, before)[:2] == ["announce", "acceptHandover"] and len(h.accepted()) == 1 and not is_paused(h)
    assert h.file.record["accepted"] is not None and said(caplog, PAUSED) == 1


def test_a_hand_over_whose_claim_ends_before_the_announce_is_not_accepted(tmp_path):
    # Announced in the block of the pause at the latest: its claim of
    # farmClaimSeconds, as long as minPauseSeconds, ends before the announce.
    h = paused_net(tmp_path, before=lambda h: h.announce())
    before = len(h.net.sent())
    looks(h, 4)
    assert h.asked() == []
    h.net.jump(paused_at(h) + PAUSE_SECONDS - h.net.chain.time_of(h.net.chain.head))
    looks(h, 8)
    assert names(h, before) == ["announce"] and h.asked() == [] and h.file.record is None


def test_an_offer_above_the_announced_orders_gflops_is_replaced_only_after_the_announce(tmp_path):
    h = paused_net(tmp_path, gflops=180)
    before = len(h.net.sent())
    offer = h.net.standing.offer.dp_request_id
    h.announce()
    looks(h, 12)
    assert names(h, before) == [] and h.net.standing.offer.dp_request_id == offer
    h.net.jump(paused_at(h) + PAUSE_SECONDS - h.net.chain.time_of(h.net.chain.head))
    looks(h, 16)
    assert names(h, before)[:3] == ["announce", "_cancelDPRequest", "addDPRequestV2"]
    assert len(h.accepted()) == 1 and h.file.record["gflops"] == 180


@pytest.mark.parametrize("reason, step", [
    (matching.END_PAUSED, "announce"),
    (matching.END_REMOVED, "cancel"),
], ids=["paused", "its listing ended otherwise"])
def test_the_offer_is_not_replaced_for_an_announcement_while_the_node_is_paused(reason, step):
    period = matching.Period(4, 1_800_000_000, 1_800_001_000, 0, reason, 7, 8, 32, 37, 255, 250, 2, 8, 0, 0, 0)
    held = HELD._replace(accepting=standing.Accepting(180, False))
    assert standing.decide(reading(period=period), held)[0].kind == step


def test_a_pause_the_queue_holds_keeps_a_hand_over_from_being_accepted(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = Handover(tmp_path)
    h.holding = REASON
    h.net.clock.t += standing.LOOK_SECONDS
    h.tick(take=False)
    assert h.net.sender.holds(matching_node.PAUSE_KEYS) and h.net.standing.out.step.kind == "pause"
    h.holding = ()
    h.announce()
    for _ in range(12):
        h.tick(take=False)
    assert h.net.queue.status(h.net.standing.out.key).state == sends.OUT and not is_paused(h)
    assert h.asked() == [] and h.file.record is None and said(caplog, PAUSED) == 1
    looks(h, 6)
    assert is_paused(h) and h.asked() == [] and said(caplog, PAUSED) == 1


def test_a_pause_read_inside_the_claim_withdraws_the_acceptance_that_stands(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    h = accepted_net(tmp_path)
    assert h.net.state(h.net.chain.head)["period"]["to"] == 0
    h.net.at("pause")
    h.run(6)
    assert is_paused(h) and h.net.sent()[-1] == "withdrawAcceptance" and h.file.record is None
    assert said(caplog, f"inside the claim: {PAUSED}; withdrawAcceptance is asked of the queue") == 1
    # The pause does not end in an acceptance of the same hand-over.
    h.net.jump(PAUSE_SECONDS)
    looks(h, 6)
    assert len(h.accepted()) == 1
