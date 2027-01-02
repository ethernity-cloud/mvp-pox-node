"""The node's offer while its acceptance of a hand-over stands
(standing.standing_step, standing.withdrawable, acceptance.Acceptance), on
the acceptance's stand-in (test_acceptance.Handover) whose broker takes for
the successor the offer the PoX holds of the node: AVAILABLE, of a node that
is bonded and not paused; with the acceptor's place
(keeper_place.AcceptorPlace) at each pass and the wallet's real queue. A
reason to take no order past the claim that ends before the due block, and
one that stands through it; one that arises while an earlier order runs on
the offer; the reason after the record ended; a leave while the acceptance
is out, inside its claim and past it, under a withdrawal the broker refuses,
with the successor served and with none placed, over the daily restart; no
offer standing while the acceptance can be withdrawn and once it can not;
ACCEPT_RESERVED turned to false since; a pause that only an announce ends;
the answers of --leave and of --unbond in each state; the steps of a node
that stays which a leave keeps, and the rewards wallet it does not name; the
decision's table."""
import logging
from types import SimpleNamespace

import pytest
from eth_abi import decode
from web3 import Web3

import acceptance
import keeper_place
import matching
import matching_rules
import sends
import standing
from broker_net import RESERVATION
from chain_stand_in import Revert
from standing_net import BOND_PER_OFFER, LOG, NODE, POX
from test_acceptance import ANNOUNCED, ANNOUNCER, CLIENT, PARAMS, REASON, Handover, process, said  # noqa: F401
from test_money_commands import ask, answer_of
from test_standing import HELD, MASK, leaves, reading  # noqa: F401

# The window WINDOW blocks long, AHEAD blocks after the announcement, the
# successor due PREP blocks before it, the claim over CLAIM blocks after the
# announcement, 5 s a block.
AHEAD, WINDOW, PREP, CLAIM = 46, 12, 10, 22
NEAR = dict(PARAMS, farmClaimSeconds=CLAIM * 5, handoverPrepSeconds=PREP * 5, brokerGraceSeconds=10)
SUCCESSOR = ANNOUNCED + 1
WALLET = Web3.to_checksum_address("0x" + "d7" * 20)


class Accepted(Handover):
    """The node's acceptance, asked at its announcement's first look, over a
    broker that reads the node's offer from the PoX's state at each pass and
    whose place books it there. Each pass is a look of the standing and of
    the acceptance and, with `places`, a pass of the acceptor's place."""

    def __init__(self, folder):
        self.booked_by, self.places = [], True
        super().__init__(folder, params=NEAR, results=True, placed=self._placed)
        self.net.chain.answer(POX, "_getOrder", lambda a, b: {
            "downer": "0x" + "b7" * 20, "dproc": NODE if a[0] == SUCCESSOR else ANNOUNCER, "doRequest": 0,
            "dpRequest": 0, "status": 1})
        self.offer = int(self.net.standing.offer.dp_request_id)
        first = self.net.chain.head + 1
        self.broker.announce(first, first + AHEAD, first + AHEAD + WINDOW, farm="0x" + "fa" * 20)
        self.claim_end = first + CLAIM

    def _placed(self, offer, node, block):
        self.net.events.append(dict(kind="book", offer=offer, block=block))
        self.booked_by.append(offer)
        return SUCCESSOR

    def new_acceptance(self):
        super().new_acceptance()
        self.place = keeper_place.AcceptorPlace(NODE, CLIENT, self.net.sender, self.acc,
                                                lambda: self.net.standing.offer, lambda: False, LOG)

    def tick(self, look=True, take=True):
        s = self.state()
        self.broker.offers = {i: (NODE.lower(), self.gflops) for i, o in s["offers"].items()
                              if o["status"] == standing.AVAILABLE and o["reserved"]}
        paused = s["period"] is not None and s["period"]["reason"] == standing.matching.END_PAUSED
        self.broker.faults = ({NODE.lower(): "node paused"} if paused else
                              {NODE.lower(): "node not bonded"} if s["bond"] < BOND_PER_OFFER else {})
        self.net.clock.t += standing.LOOK_SECONDS
        found = super().tick(look, take)
        if self.places:
            self.place.tick()
        return found

    def state(self):
        return self.net.state(self.net.chain.head)

    def status(self):
        """The states of the node's offers, by their ids."""
        return {i: o["status"] for i, o in self.state()["offers"].items()}

    def since(self):
        """The names of the node's transactions mined after the acceptance's
        in the order they were mined, but the beats."""
        sent = self.net.sent()
        return sent[sent.index("acceptHandover") + 1:]

    def until(self, holds, passes=160, take=True):
        for _ in range(passes):
            if holds():
                return
            self.tick(take=take)
        raise AssertionError(f"not after {passes} passes: {self.net.sent()}")

    def to_head(self, head):
        self.until(lambda: self.net.chain.head >= head)

    def daily_restart(self):
        """The handle built anew in the same process: its standing and its
        acceptance over the same files, the process's queue and leaves as
        they were."""
        self.net.standing = self.net.new_standing()
        self.new_acceptance()

    def gone(self):
        """The node's offer cancelled by a cancel the node asked before the
        acceptance was."""
        self.net.standing.file.update(cancels=[self.offer])
        self.net.at("cancel", offer=self.offer)


def is_accepted(h):
    return h.file.record is not None and h.file.record["accepted"] is not None


def accepted(tmp_path):
    """The acceptance mined, its claim open."""
    h = Accepted(tmp_path)
    h.until(lambda: is_accepted(h), 30)
    assert h.net.chain.head < h.claim_end and h.status() == {h.offer: standing.AVAILABLE}
    return h


def past_the_claim(tmp_path):
    """The acceptance mined, its claim over, the offer unlisted, the
    successor not due."""
    h = accepted(tmp_path)
    h.to_head(h.claim_end + 1)
    assert h.since() == ["setOfferTip"] and h.net.chain.head < h.file.record["dueBlock"]
    return h


def refuse_withdrawals(h):
    h.net.chain.contracts[h.broker.address.lower()].estimates["withdrawAcceptance"] = Revert("claim closed")


def leave_answer(h):
    """--leave asked; its answer at the next pass."""
    ask(h.net, standing.LEAVE)
    h.tick()
    return answer_of(h.net, standing.LEAVE)


def served(h):
    """Passes until the successor stands placed on the node's offer, and the
    record ended so."""
    h.until(lambda: h.file.record is None)
    assert h.broker.state(h.net.chain.head)["orders"][SUCCESSOR] == NODE.lower() and h.booked_by
    assert h.status()[h.booked_by[-1]] == standing.BOOKED


# ------------------------------------------------- a reason to take no order

@pytest.mark.parametrize("ends", [True, False], ids=["ends before the due block", "stands through it"])
def test_a_reason_past_the_claim_leaves_the_offer_and_the_successor_is_placed_on_it(tmp_path, caplog, ends):
    caplog.set_level(logging.INFO)
    h = past_the_claim(tmp_path)
    h.holding = REASON
    h.to_head(h.file.record["dueBlock"] - 5)
    assert h.since() == ["setOfferTip"] and h.status() == {h.offer: standing.AVAILABLE}
    if ends:
        h.holding = ()
    served(h)
    assert h.booked_by == [h.offer] and h.since() == ["setOfferTip", "place"]
    assert said(caplog, "The node holds its offer past the claim of") == 1
    assert said(caplog, "as HANDOVER_NOT_SERVED") == 0


def test_a_reason_that_stands_goes_on_once_the_record_ended_and_its_order_ran(tmp_path):
    h = past_the_claim(tmp_path)
    h.holding = REASON
    served(h)
    h.run(3)
    assert h.since() == ["setOfferTip", "place"]
    h.net.at("free", offer=h.offer)
    h.run(4)
    assert h.since() == ["setOfferTip", "place", "_cancelDPRequest"]


def test_a_reason_whose_window_passes_with_none_placed_cancels_the_offer_after_the_record(tmp_path):
    h = past_the_claim(tmp_path)
    h.holding, h.places = REASON, False
    last = h.file.record["toBlock"] + acceptance.RPC_REPLICA_LAG_BLOCKS
    h.to_head(last)
    assert h.file.record is not None and h.since() == ["setOfferTip"]
    h.run(5)
    assert h.file.record is None and h.since() == ["setOfferTip", "_cancelDPRequest"]


def test_a_reason_while_an_earlier_order_runs_on_the_offer_pauses_nothing_and_the_offer_is_unlisted_after_it(tmp_path):
    h = Accepted(tmp_path)
    h.net.at("book", offer=h.offer)
    h.until(lambda: is_accepted(h), 30)
    h.to_head(h.claim_end + 1)
    h.holding = REASON
    h.run(4)
    period = h.state()["period"]
    assert h.since() == [] and h.status() == {h.offer: standing.BOOKED} and period["to"] == 0
    h.net.at("free", offer=h.offer)
    h.run(4)
    assert h.since() == ["setOfferTip"] and h.status() == {h.offer: standing.AVAILABLE}
    assert h.state()["period"]["reason"] == standing.matching.END_REMOVED
    served(h)
    assert h.booked_by == [h.offer]


def test_a_reason_inside_the_claim_cancels_the_offer_once_the_withdrawal_is_mined(tmp_path):
    h = accepted(tmp_path)
    h.holding = REASON
    # The withdrawal asked and out: the offer stands.
    for _ in range(6):
        h.tick(take=False)
    assert h.net.queue.status(f"withdrawAcceptance:{ANNOUNCED}").state == sends.OUT
    assert h.status() == {h.offer: standing.AVAILABLE} and f"cancel:{h.offer}" not in h.net.queue.sends
    h.run(6)
    assert [name for name in h.since() if name != "setOfferTip"] == ["withdrawAcceptance", "_cancelDPRequest"]
    assert h.file.record is None


# -------------------------------------------------------------------- a leave

LEAVES_ONCE = (f"The node leaves this network once its acceptance of the hand-over of order {ANNOUNCED} (reservation "
               f"{RESERVATION}) ended: until then its offer is not cancelled, and its bond, its record and its "
               f"commitment are kept")
LEAVES_NOW = "The node leaves this network: it takes no order, its AVAILABLE offer is cancelled"


def test_a_leave_while_the_acceptance_is_out_cancels_the_offer_after_its_withdrawal(tmp_path, leaves, caplog):
    caplog.set_level(logging.INFO)
    h = Accepted(tmp_path)
    h.until(lambda: h.file.record is not None, 30, take=False)
    assert h.net.queue.status(f"acceptHandover:{ANNOUNCED}").state == sends.OUT
    ask(h.net, standing.LEAVE)
    for _ in range(4):
        h.tick(take=False)
    found = answer_of(h.net, standing.LEAVE)
    assert h.net.standing.leaving and found["acceptance"]["kept"] is False
    assert h.status() == {h.offer: standing.AVAILABLE} and f"cancel:{h.offer}" not in h.net.queue.sends
    h.run(8)
    assert [name for name in h.since() if name != "setOfferTip"] == ["withdrawAcceptance", "_cancelDPRequest"]
    assert h.file.record is None and said(caplog, LEAVES_ONCE) == said(caplog, LEAVES_NOW) == 1


def test_a_leave_while_the_acceptance_is_out_cancels_the_offer_once_it_is_lost(tmp_path, leaves):
    h = Accepted(tmp_path)
    h.until(lambda: h.file.record is not None, 30, take=False)
    ask(h.net, standing.LEAVE)
    h.tick(take=False)
    assert h.status() == {h.offer: standing.AVAILABLE}
    h.net.chain.outside(NODE)
    h.run(6)
    assert h.accepted() == [] and h.file.record is None and h.net.sent()[-1] == "_cancelDPRequest"


def test_a_leave_inside_the_claim_cancels_the_offer_once_the_withdrawal_is_mined(tmp_path, leaves):
    h = accepted(tmp_path)
    found = leave_answer(h)
    assert found["acceptance"]["kept"] is False
    h.run(6)
    assert [name for name in h.since() if name != "setOfferTip"] == ["withdrawAcceptance", "_cancelDPRequest"]
    found = leave_answer(h)
    assert found["offer"] is None and "acceptance" not in found


def test_a_leave_past_the_claim_serves_the_successor_to_its_end_then_cancels_the_offer(tmp_path, leaves, caplog):
    caplog.set_level(logging.INFO)
    h = past_the_claim(tmp_path)
    assert leave_answer(h)["acceptance"]["kept"] is True
    h.to_head(h.file.record["dueBlock"] - 5)
    assert h.since() == ["setOfferTip"] and h.status() == {h.offer: standing.AVAILABLE}
    assert said(caplog, LEAVES_ONCE) == 1 and said(caplog, LEAVES_NOW) == 0
    # The daily restart between the leave and the record's end.
    h.daily_restart()
    served(h)
    h.run(3)
    assert h.net.standing.leaving and h.booked_by == [h.offer] and h.since() == ["setOfferTip", "place"]
    assert said(caplog, LEAVES_NOW) == 1
    h.net.at("free", offer=h.offer)
    h.run(4)
    assert h.since() == ["setOfferTip", "place", "_cancelDPRequest"]


def test_a_leave_past_the_claim_with_none_placed_cancels_the_offer_once_the_record_ended(tmp_path, leaves):
    h = past_the_claim(tmp_path)
    h.places = False
    leave_answer(h)
    h.to_head(h.file.record["toBlock"] + acceptance.RPC_REPLICA_LAG_BLOCKS)
    assert h.file.record is not None and h.since() == ["setOfferTip"]
    h.run(5)
    assert h.file.record is None and h.since() == ["setOfferTip", "_cancelDPRequest"]


def test_a_withdrawal_the_broker_refuses_as_claim_closed_keeps_the_offer_for_the_successor(tmp_path, leaves):
    h = accepted(tmp_path)
    refuse_withdrawals(h)
    assert leave_answer(h)["acceptance"]["kept"] is False
    h.run(4)
    assert h.file.record[standing.WITHDRAW_REFUSED] is True and h.net.chain.head < h.claim_end
    assert h.status() == {h.offer: standing.AVAILABLE} and leave_answer(h)["acceptance"]["kept"] is True
    served(h)
    assert h.booked_by == [h.offer] and h.since() == ["setOfferTip", "place"]


# ---------------------------------------------------------- no offer standing

def stop(h, how):
    if how == "leave":
        ask(h.net, standing.LEAVE)
    else:
        h.holding = REASON


@pytest.mark.parametrize("how", ["reason", "leave"])
def test_no_offer_is_added_while_the_acceptance_can_be_withdrawn_and_one_is_once_the_withdrawal_is_refused(
        tmp_path, leaves, how):
    h = accepted(tmp_path)
    h.gone()
    stop(h, how)
    h.until(lambda: h.status() == {h.offer: standing.CANCELED}, 3, take=False)
    for _ in range(8):
        h.tick(take=False)
    assert h.net.queue.status(f"withdrawAcceptance:{ANNOUNCED}").state == sends.OUT and h.net.chain.head < h.claim_end
    assert not [key for key in h.net.queue.sends if key.startswith("offer:")]
    refused = h.net.chain.outcome
    h.net.chain.outcome = lambda t: 0 if t["name"] == "withdrawAcceptance" else refused(t)
    h.run(6)
    assert h.since() in (["addDPRequestV2"], ["setOfferTip", "addDPRequestV2"]) and len(h.status()) == 2
    (added,) = [o for o in h.state()["offers"].values() if o["status"] == standing.AVAILABLE]
    assert added["reserved"] is True
    served(h)


@pytest.mark.parametrize("how", ["reason", "leave"])
def test_an_offer_gone_past_the_claim_is_added_against_a_reason_and_a_leave(tmp_path, leaves, how):
    h = past_the_claim(tmp_path)
    stop(h, how)
    h.tick()
    h.gone()
    h.run(6)
    assert h.since() == ["setOfferTip", "addDPRequestV2"] and len(h.status()) == 2
    served(h)
    assert h.booked_by != [h.offer]


# --------------------------------------- ACCEPT_RESERVED turned to false since

def turned_off(h):
    """The agent started again with <NETWORK>_ACCEPT_RESERVED false."""
    h.net.accept_reserved = h.accept_reserved = False
    h.restart()


def flags(h):
    """Whether the node's offers accept reserved orders, by their ids, those
    not cancelled."""
    return {i: o["reserved"] for i, o in h.state()["offers"].items() if o["status"] != standing.CANCELED}


def test_the_commitment_is_renewed_for_the_successor_with_the_setting_turned_off_since(tmp_path):
    h = past_the_claim(tmp_path)
    turned_off(h)
    h.run(3)
    assert h.since() == ["setOfferTip"]
    due = h.net.chain.time_of(h.net.chain.head) + (h.file.record["dueBlock"] - h.net.chain.head) * 5
    h.net.at("commitment", until=due - 60)
    h.to_head(h.file.record["dueBlock"] - 5)
    assert h.since() == ["setOfferTip", "commitReserved"] and h.state()["commitment"]["until"] > due
    served(h)
    assert h.booked_by == [h.offer] and flags(h) == {h.offer: True}
    # The setting counts as written from the record's end on.
    h.net.at("commitment", until=0)
    h.net.at("free", offer=h.offer)
    h.run(8)
    assert h.since() == ["setOfferTip", "commitReserved", "place", "_cancelDPRequest", "addDPRequestV2", "announce"]
    assert list(flags(h).values()) == [False]


def test_an_offer_added_for_the_successor_accepts_reserved_orders_with_the_setting_turned_off_since(tmp_path):
    h = past_the_claim(tmp_path)
    h.gone()
    turned_off(h)
    h.run(6)
    assert h.since() == ["setOfferTip", "addDPRequestV2"]
    ((added, flag),) = flags(h).items()
    assert flag is True and added != h.offer
    served(h)
    assert h.booked_by == [added]
    h.net.at("free", offer=added)
    h.run(8)
    assert h.since()[2:] == ["place", "_cancelDPRequest", "addDPRequestV2", "announce"]
    assert list(flags(h).values()) == [False]


def test_the_setting_turned_off_counts_as_written_once_the_window_passed_with_none_placed(tmp_path):
    h = past_the_claim(tmp_path)
    h.places = False
    turned_off(h)
    h.to_head(h.file.record["toBlock"] + acceptance.RPC_REPLICA_LAG_BLOCKS)
    assert h.file.record is not None and h.since() == ["setOfferTip"] and flags(h) == {h.offer: True}
    h.run(10)
    assert h.file.record is None and list(flags(h).values()) == [False]
    assert h.since() == ["setOfferTip", "_cancelDPRequest", "addDPRequestV2", "announce"]


# --------------------- a pause under an acceptance that can not be withdrawn

# minPauseSeconds of the parameter set in force.
PAUSE_SECONDS = 3600
PAUSED_LINE = ("The node is paused in PoxMatching while its acceptance of the hand-over of order {order} (reservation "
               "{reservation}) stands, which can be withdrawn no more: offer {offer} is announced for no template")


def told_paused(h, offer):
    """The line before the announce that ends the pause, and the one at it."""
    line = PAUSED_LINE.format(order=ANNOUNCED, reservation=RESERVATION, offer=offer)
    at = standing.utc(h.state()["period"]["to"] + PAUSE_SECONDS)
    return f"{line} at {at}, {PAUSE_SECONDS} s after the pause", f"{line}: that announce ends the pause"


def paused_and_kept(tmp_path):
    """The node paused while its listing was open, its acceptance mined and
    its withdrawal for the pause refused by the broker; the listing not ended
    by the node."""
    h = Accepted(tmp_path)
    refuse_withdrawals(h)
    h.until(lambda: h.accepted(), 30)
    h.net.at("pause")
    h.until(lambda: h.file.record.get(standing.WITHDRAW_REFUSED), 12)
    assert h.state()["period"]["reason"] == matching.END_PAUSED and is_accepted(h)
    return h


def to_the_pauses_end(h):
    """The blocks after the head stand where minPauseSeconds have passed."""
    h.net.jump(h.state()["period"]["to"] + PAUSE_SECONDS - h.net.chain.time_of(h.net.chain.head))


def announces(h):
    """The offer and the mask of each announce of the node mined."""
    return [decode(["uint256", "uint16"], bytes.fromhex(t["data"][2:])[4:]) for t in h.net.chain.mined
            if t["name"] == "announce" and t["status"] == 1]


@pytest.mark.parametrize("how", ["nothing", "reason", "leave"])
def test_a_paused_node_is_announced_for_no_template_and_the_successor_is_placed(tmp_path, leaves, caplog, how):
    caplog.set_level(logging.INFO)
    h = paused_and_kept(tmp_path)
    if how != "nothing":
        stop(h, how)
    before = h.since()
    h.run(6)
    waits, says = told_paused(h, h.offer)
    assert h.since() == before and said(caplog, waits) == 1 and said(caplog, says) == 0
    to_the_pauses_end(h)
    h.until(lambda: len(h.since()) == len(before) + 2, 8)
    assert h.since() == before + ["announce", "setOfferTip"] and announces(h)[-1] == (h.offer, 0)
    assert said(caplog, waits) == said(caplog, says) == 1 and h.net.chain.head < h.file.record["dueBlock"]
    period = h.state()["period"]
    assert period["mask"] == 0 and period["reason"] == matching.END_REMOVED
    served(h)
    assert h.booked_by == [h.offer] and h.since() == before + ["announce", "setOfferTip", "place"]


def test_an_offer_added_while_the_node_is_paused_is_the_one_announced(tmp_path):
    h = paused_and_kept(tmp_path)
    h.gone()
    h.run(5)
    (added,) = [i for i, status in h.status().items() if status == standing.AVAILABLE]
    assert added != h.offer and "announce" not in h.since()
    to_the_pauses_end(h)
    served(h)
    assert announces(h)[-1] == (added, 0) and h.booked_by == [added]


# ---------------------------------------------------------------- the answers

def stated(h, block):
    """The time `block` is projected to from the head at 5 s a block, as an
    answer writes it."""
    head = h.net.chain.head
    return standing.utc(h.net.chain.time_of(head) + (block - head) * 5)


def named(h, answer):
    record, found = h.file.record, answer["acceptance"]
    assert (found["reservation"], found["order"]) == (RESERVATION, ANNOUNCED)
    assert (found["dueBlock"], found["toBlock"]) == (record["dueBlock"], record["toBlock"])
    return (f"its acceptance of the hand-over of order {ANNOUNCED} (reservation {RESERVATION}) stands, the successor "
            f"due at block {record['dueBlock']} (about {stated(h, record['dueBlock'])}) and the window over after "
            f"block {record['toBlock']} (about {stated(h, record['toBlock'])})")


TAIL = (f"--leave asked again answers what stands then; its bond of {BOND_PER_OFFER} stays posted on the PoX; the "
        f"leave holds until the agent ends")


@pytest.mark.parametrize("offer, said_of_it", [
    ("available", "offer 100 is cancelled once the withdrawal is mined"),
    ("booked", "offer 100 is cancelled after its order and once the withdrawal is mined"),
    ("none", "no offer stands and none is added meanwhile"),
])
def test_leave_answers_an_acceptance_that_is_withdrawn(tmp_path, leaves, offer, said_of_it):
    h = accepted(tmp_path)
    if offer == "booked":
        h.net.at("book", offer=h.offer)
    elif offer == "none":
        h.gone()
    h.net.chain.mine()
    answer = leave_answer(h)
    text = standing.answer_text(standing.LEAVE, "local", answer)
    assert text == (f"the node leaves local: it takes no order; {named(h, answer)}; it is withdrawn while its claim is "
                    f"open: {said_of_it}; a withdrawal the broker refuses leaves the acceptance standing, and the "
                    f"offer for it; {TAIL}")


@pytest.mark.parametrize("offer, said_of_it", [
    ("available", "offer 100 stays"), ("booked", "offer 100 stays after its order"),
    ("none", "the offer added for it, none standing, stays"),
])
def test_leave_answers_an_acceptance_that_is_kept(tmp_path, leaves, offer, said_of_it):
    h = past_the_claim(tmp_path)
    if offer == "booked":
        h.net.at("book", offer=h.offer)
    elif offer == "none":
        h.gone()
    h.net.chain.mine()
    answer = leave_answer(h)
    text = standing.answer_text(standing.LEAVE, "local", answer)
    assert text == (f"the node leaves local: it takes no order; {named(h, answer)}; it can be withdrawn no more: "
                    f"{said_of_it}, unlisted, until the successor is placed or block {h.file.record['toBlock']} has "
                    f"passed, and a successor placed is served to its end; {TAIL}")
    assert "cancelled" not in text and "it holds no offer" not in text


@pytest.mark.parametrize("offer", ["an offer", "no offer"])
def test_unbond_is_refused_while_the_acceptance_stands(tmp_path, leaves, offer):
    h = past_the_claim(tmp_path)
    ask(h.net, standing.UNBOND)
    h.tick()
    assert answer_of(h.net, standing.UNBOND) == {"refused": "leave"}
    leave_answer(h)
    if offer == "no offer":
        h.gone()
        h.net.chain.mine()
    ask(h.net, standing.UNBOND)
    h.tick()
    answer = answer_of(h.net, standing.UNBOND)
    assert answer["refused"] == "acceptance" and answer["acceptance"]["kept"] is True
    assert standing.answer_text(standing.UNBOND, "local", answer) == (
        f"--unbond is refused on local: {named(h, answer)}, and the broker places the successor on a bonded node "
        f"alone; ask --unbond again once --leave answers no acceptance and no offer")
    served(h)
    ask(h.net, standing.UNBOND)
    h.tick()
    assert answer_of(h.net, standing.UNBOND)["refused"] == "offer"
    assert h.state()["bond"] == BOND_PER_OFFER


# ------------------------------------------------ what a leave keeps, and not

def test_a_leave_with_an_acceptance_keeps_the_bond_and_the_record_and_names_no_wallet(tmp_path, leaves):
    h = past_the_claim(tmp_path)
    h.net.payout_address = WALLET
    h.daily_restart()
    leave_answer(h)
    h.net.at("draw", amount=BOND_PER_OFFER // 10)
    h.run(6)
    assert h.since() == ["setOfferTip", "approve", "bond"] and h.state()["bond"] == BOND_PER_OFFER
    ticks = h.net.record_ticks
    h.net.at("record", expiresAt=h.net.chain.time_of(h.net.chain.head))
    h.run(3)
    assert h.net.record_ticks > ticks and h.status() == {h.offer: standing.AVAILABLE}
    assert "setPayoutAddress" not in h.net.sent()


# ------------------------------------------------------------------ the table

RECORD = dict(reservation=RESERVATION, order=ANNOUNCED, accepted=1990, announcedAt=1_800_009_900, dueBlock=2100,
              toBlock=2200)
OPEN = SimpleNamespace(farmClaimSeconds=3600, blockMillis=5000)
OVER = SimpleNamespace(farmClaimSeconds=60, blockMillis=5000)


@pytest.mark.parametrize("record, claim, can", [
    ({}, OPEN, True),
    ({}, OVER, False),
    ({"dueBlock": 2000}, OPEN, False),
    ({"dueBlock": 2001}, OPEN, True),
    ({"noticed": 1999}, OPEN, False),
    ({standing.WITHDRAW_REFUSED: True}, OPEN, False),
    ({"accepted": None}, OPEN, True),
    ({"accepted": None}, OVER, True),
])
def test_an_acceptance_can_be_withdrawn_while_it_is_not_mined_or_its_claim_is_open_and_none_was_refused(record, claim,
                                                                                                       can):
    accepting = standing.Accepting(250, True, dict(RECORD, **record))
    assert standing.withdrawable(reading(claim=claim), accepting) is can


@pytest.mark.parametrize("held, offers, added", [
    (dict(leaving=True), OPEN, False), (dict(leaving=True), OVER, True),
    (dict(holding=REASON, reserved=True), OPEN, False), (dict(holding=REASON, reserved=True), OVER, True),
    (dict(holding=(matching_rules.SLOT_ELSEWHERE,), reserved=True), OPEN, True),
    (dict(holding=(matching_rules.SLOT_ELSEWHERE,), reserved=True), OVER, True),
])
def test_with_no_offer_a_reason_and_a_leave_keep_the_add_back_while_the_acceptance_can_be_withdrawn(held, offers,
                                                                                                    added):
    told = reading(offers=(), record=reading().record._replace(offerIds=[]), claim=offers)
    step, lines = standing.decide(told, HELD._replace(offer=None, accepting=standing.Accepting(250, True, RECORD),
                                                      **held))
    assert (step.kind if step else None) == ("add" if added else None)
    assert ("add" in [line.topic for line in lines]) is not added


def period(reason, to, mask=MASK):
    """The node's period on offer 7, ended by `reason` at `to` (0: open)."""
    return matching.Period(4, 1_800_000_000, to, 0, reason, 7, 8, 32, 37, 255, 250, 2, mask, 0, 0, 0)


# The head of reading() stands at block 2000, time 1,800,010,000.
ENDED = period(matching.END_PAUSED, 1_800_010_000 - PAUSE_SECONDS)


@pytest.mark.parametrize("paused, record, claim, step", [
    (ENDED, {}, OVER, standing.Step("announce", (7, 0))),
    (ENDED, {standing.WITHDRAW_REFUSED: True}, OPEN, standing.Step("announce", (7, 0))),
    (ENDED, {}, OPEN, None),
    (ENDED, {"accepted": None}, OVER, None),
    (ENDED, {"toBlock": 2001}, OVER, standing.Step("announce", (7, 0))),
    (ENDED, {"toBlock": 2000}, OVER, None),
    (period(matching.END_PAUSED, 1_800_010_001 - PAUSE_SECONDS), {}, OVER, None),
    (period(matching.END_REMOVED, 1_800_010_000 - PAUSE_SECONDS), {}, OVER, None),
], ids=["past the claim", "the withdrawal refused", "the claim open", "not mined", "a block before the window's last",
        "the window's last block", "a second before minPauseSeconds", "not paused"])
@pytest.mark.parametrize("held", [{}, dict(holding=REASON, reserved=True), dict(leaving=True)],
                         ids=["nothing", "a reason", "a leave"])
def test_the_announce_that_ends_a_pause_while_the_acceptance_stands(paused, record, claim, step, held):
    accepting = standing.Accepting(250, True, dict(RECORD, **record))
    told, held = reading(period=paused, claim=claim), HELD._replace(accepting=accepting, **held)
    assert standing.decide(told, held)[0] == step
    (_, offer), = told.offers
    booked = told._replace(offers=((7, offer._replace(status=standing.BOOKED)),))
    assert standing.decide(booked, held)[0] is None


@pytest.mark.parametrize("held", [{}, dict(holding=REASON)], ids=["nothing", "a reason"])
def test_a_listing_of_no_template_that_outlives_the_acceptance_is_ended_then_the_offer_announced(held):
    held = HELD._replace(**held)
    step, lines = standing.decide(reading(period=period(0, 0, mask=0)), held)
    assert step == standing.Step("unlist", (7, 0, 4)) and [line.text for line in lines] == [
        "The listing of offer 7 names no template, made for an acceptance of a hand-over that ended: it is ended by "
        "setOfferTip at the offer's tip 0"]
    ended = reading(period=period(matching.END_REMOVED, 1_800_009_990, mask=0))
    assert standing.decide(ended, held)[0] == standing.Step("announce", (7, MASK))
    assert standing.decide(reading(period=period(0, 0)), held)[0] is None


def test_a_ban_cancels_the_offer_whatever_acceptance_stands():
    banned = reading(standing=reading().standing._replace(bannedUntil=1_900_000_000), claim=OVER)
    held = HELD._replace(accepting=standing.Accepting(250, True, RECORD))
    assert standing.decide(banned, held)[0] == standing.decide(banned, held._replace(leaving=True))[0]
    assert standing.decide(banned, held)[0] == standing.Step("cancel", (7,))
