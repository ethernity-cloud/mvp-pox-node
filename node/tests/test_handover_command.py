"""--handover, a hand-over announced (standing.handover_window,
standing.handover_step), on the chain stand-in (standing_net.Net) with the
wallet's real queue of sends and a reservation broker stand-in at the
order's data owner (broker_net.Broker): the window is the broker's own
centred window of the first slot whose window opens handoverNoticeSeconds
ahead of the head and a margin of blocks; a window mined the margin's
blocks later is admitted and one block later refused "notice too short",
which the answer says; the end slot and the reservation's end bound the
slot; the deposit, its approve and the order of the two sends behind a row
in flight; a requestHandover held waiting asked anew on the later head; a
process started again between the two sends; a send mined and gone from the
queue between two ticks of the order's run, or before the next process
starts, read by what the chain holds of it; the answers of each case,
the open hand-over's among them, and what the deposit pays (the result's
share, the rest, the bound of the successor's placement's credit, where the
rest returns, a rest below that bound said at WARNING); the window kept in
own_handover.json before the answer; a leave in a reserved order's run asks
nothing of a broker; --appoint; the announced window is the order's own
window."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import order_windows
import own_handover
import sends
import standing
from broker_net import RESERVATION, Broker, table_of
from chain_stand_in import Chain, Revert
from constants import RPC_REPLICA_LAG_BLOCKS
from rows_net import gas_words
from standing_net import BOND_PER_OFFER, NAMED, NODE, POX, Net
from test_money_commands import QUIET, ROW_KEY, ROWS, ORDER as ROW_ORDER

NODE_DIR = Path(__file__).resolve().parents[1]
OWNER = "0x" + "b0" * 20
ORDER = 41
ZERO = "0x" + "00" * 20
DEPOSIT = 5 * 10**16
DAY = 86400
# The gas table of keeperCreditOf, and an order's result gas constant and
# gas price cap.
TABLE = table_of(gas_words("bloxberg_testnet"))
RESULT_GAS, CAP = 1_000_000, 10**10
FARM = "0x" + "f3" * 20
REWARD = "0x" + "f4" * 20
# The bloxberg testnet broker's figures of a hand-over, the projection at
# the stand-in's 5 s a block.
PARAMS = {"handoverNoticeSeconds": 14_400, "handoverWindowBlocks": 116, "handoverWindowMinBlocks": 38,
          "handoverSeconds": 1_800, "blockMillis": 5_000, "handoverGasDepositWei": DEPOSIT,
          "openHandoverSuspensionSeconds": 604_800, "handoverCooldownSeconds": 86_400, "brokerGraceSeconds": 300}


@pytest.fixture
def leaves(monkeypatch):
    """The leaves taken in this process: none before the test."""
    taken = set()
    monkeypatch.setattr(standing, "_leaving", taken)
    return taken


def pull(net, node, amount, block):
    """The token's transferFrom of the deposit at `block`, as the ERC20 of
    the PoX's token refuses it."""
    s = net.state(block)
    if s["broker_allowance"] < amount:
        return "ERC20: insufficient allowance"
    if s["tokens"] < amount:
        return "ERC20: transfer amount exceeds balance"
    return None


def handover_net(folder, ahead=6 * 3600, params=None, end_slot=None, end=None, order_end=None, farm=None,
                 tokens=10**21, allowance=0, result_gas=0, cap=0, rate=0, table=None, rewards=None):
    """A node of rows' order ORDER, the current order of RESERVATION on a
    broker at OWNER, the order's data owner, whose template's slot stands
    `ahead` seconds past the head's time; the order's end slot `end_slot`
    (two days past the head where None; 0: the term's last order, bound by
    the reservation's `end`), its end on the PoX `order_end`, the node's
    farm `farm` (none where None), its tokens and its allowance of OWNER;
    of the deposit the order's result gas constant `result_gas`, its gas
    price cap `cap` and its tokenPerPol `rate`, the gas table `table` of
    the PoX's keeperCreditOf, and the farms' reward addresses `rewards`."""
    net = Net(folder, bond=BOND_PER_OFFER, sets=QUIET, tokens=tokens)
    net.deposit = DEPOSIT
    net.start["broker_allowance"] = allowance
    now = net.chain.time_of(net.chain.head)
    broker = Broker(net.chain, OWNER, POX, NAMED["pricing"], {ORDER: NODE}, ORDER, None,
                    pox_answers=False, params=dict(PARAMS, **(params or {})),
                    end=end if end is not None else now + 30 * DAY, time_of_day=(now + ahead) % DAY,
                    end_slots={ORDER: now + 2 * DAY if end_slot is None else end_slot},
                    order_ends={ORDER: now + 3 * DAY if order_end is None else order_end},
                    farms={} if farm is None else {NODE: farm}, pull=lambda node, amount, block: pull(net, node,
                                                                                                       amount, block),
                    order_terms=True, result_gas={ORDER: result_gas}, caps={ORDER: cap}, rates={ORDER: rate},
                    table=table, rewards=rewards, deposit=DEPOSIT)
    return net, broker


def facts(net, reserved=True):
    """What the run of ORDER hands the standing: a reserved order of OWNER
    (where `reserved`) whose end on the PoX is the broker's, three days past
    the chain's start."""
    return standing.RunFacts(ORDER, SimpleNamespace(reserved=reserved, owner=OWNER),
                             net.chain.time_of(1000) + 3 * DAY, None)


def ask(net, appoint=None):
    standing.write_request(standing.request_path(net.folder, standing.HANDOVER), 1_800_000_000,
                           {} if appoint is None else {"appoint": appoint})


def order_tick(net, run, mine=True):
    """A minute of an order's run as the standing gets it (requests_tick), a
    pass of the queue and, where `mine`, a block."""
    found = net.standing.requests_tick(lambda: (), run=run)
    net.queue.step()
    if mine:
        net.chain.mine()
    net.clock.t += 60
    return found


def answer(net):
    return standing.read_answer(standing.request_path(net.folder, standing.HANDOVER))


def answered(net, run, ticks=20):
    for _ in range(ticks):
        order_tick(net, run)
        found = answer(net)
        if found is not None:
            return found
    raise AssertionError(f"--handover is not answered after {ticks} ticks: {net.sent()}")


def text(found):
    return standing.answer_text(standing.HANDOVER, "bloxberg_testnet_pox20", found)


def args_of(net, name):
    """The arguments of each transaction of `name` handed, in their order."""
    from eth_abi import decode
    from eth_utils.abi import collapse_if_tuple
    found, seen = [], set()
    for t in net.chain.handed:
        if t["name"] == name and t["hash"] not in seen:
            seen.add(t["hash"])
            contract = net.chain.contracts[t["to"].lower()]
            data = bytes.fromhex(t["data"][2:])
            entry = contract.functions[data[:4]]
            found.append(decode([collapse_if_tuple(i) for i in entry["inputs"]], data[4:]))
    return found


# ------------------------------------------------------------ the window

def contract_check(number, time, millis, window, time_of_day, bound, order_end, margin):
    """The broker stand-in's checks of the window mined `margin` blocks
    after the head, its block's time projected from the head."""
    chain = Chain(head=number)
    chain.times[number + margin] = time + margin * millis // 1000
    broker = Broker(chain, OWNER, "0x" + "a1" * 20, "0x" + "a4" * 20, {ORDER: NODE}, ORDER, None, pox_answers=False,
                    params=dict(PARAMS, blockMillis=millis), end=bound, time_of_day=time_of_day,
                    end_slots={ORDER: bound}, order_ends={ORDER: order_end})
    return broker.refusal("requestHandover", (ORDER, window["fromBlock"], window["toBlock"], ZERO), number + margin,
                          NODE)


@pytest.mark.parametrize("ahead", [6 * 3600, 0, -3600], ids=["before the slot", "at the slot", "after the slot"])
def test_the_window_is_the_brokers_centred_window_of_the_first_slot_four_hours_ahead(ahead):
    millis, number, time = 2_300, 50_000, 1_800_000_000
    params = SimpleNamespace(**dict(PARAMS, blockMillis=millis))
    time_of_day = (time + ahead) % DAY
    window, why = standing.handover_window(number, time, params, time_of_day, time + 5 * DAY, time + 6 * DAY)
    assert why is None
    slot = time + ahead if ahead >= 4 * 3600 + 120 else time + ahead + DAY
    first = number + (slot - time) * 1000 // millis - 116 // 2
    assert (window["fromBlock"], window["toBlock"], window["slot"]) == (first, first + 116, slot)
    margin = standing.handover_margin(millis)
    assert contract_check(number, time, millis, window, time_of_day, time + 5 * DAY, time + 6 * DAY, margin) is None


def test_a_slot_whose_window_opens_inside_the_margin_past_the_notice_is_passed_over():
    millis, number, time = 5_000, 50_000, 1_800_000_000
    params = SimpleNamespace(**PARAMS)
    margin = standing.handover_margin(millis)
    # The window of a slot `ahead` past the head opens (ahead / 5 - 58) blocks
    # past the head: one block short of the notice's 2,880 and the margin.
    ahead = (2_880 + margin + 58 - 1) * 5
    window, _ = standing.handover_window(number, time, params, (time + ahead) % DAY, time + 5 * DAY, time + 6 * DAY)
    assert window["slot"] == time + ahead + DAY
    window, _ = standing.handover_window(number, time, params, (time + ahead + 5) % DAY, time + 5 * DAY,
                                         time + 6 * DAY)
    assert window["slot"] == time + ahead + 5


def test_the_margin_is_the_larger_of_the_replica_lag_and_a_minute_of_blocks():
    assert [standing.handover_margin(millis) for millis in (31_000, 12_800, 1_000)] == [8, 8, 60]


def test_a_window_span_below_the_brokers_least_is_refused_by_the_agents_own_count():
    params = SimpleNamespace(**dict(PARAMS, handoverWindowMinBlocks=200))
    window, why = standing.handover_window(50_000, 1_800_000_000, params, 0, 1_900_000_000, 1_900_000_000)
    assert window is None and why == {"rule": "window span invalid", "span": 116, "least": 200}


# ------------------------------------------------------------ the command

def test_a_window_mined_the_margins_blocks_later_is_admitted_and_one_block_later_refused_notice_too_short(tmp_path):
    margin = standing.handover_margin(5_000)
    for late, announced in ((0, True), (1, False)):
        folder = tmp_path / str(late)
        folder.mkdir()
        net, broker = handover_net(folder, allowance=DEPOSIT)
        # The slot whose window opens exactly the notice and the margin past
        # the head of the look that asks the send.
        now = net.chain.time_of(net.chain.head)
        broker.time_of_day = (now + (2_880 + margin + 58) * 5) % DAY
        ask(net)
        net.standing.requests_tick(lambda: (), run=facts(net))
        net.queue.step()
        assert net.queue.status(f"requestHandover:{ORDER}").state == sends.OUT
        net.chain.mine(blocks=margin - 1 + late, take=False)
        net.chain.mine()
        found = answered(net, facts(net))
        if announced:
            assert found["announced"]["fromBlock"] - found["announced"]["block"] == 2_880
            assert text(found).startswith(f"the hand-over of order {ORDER} is announced on bloxberg_testnet_pox20")
        else:
            assert found["ended"]["state"] == sends.REVERTED and found["ended"]["reason"] == "notice too short"
            assert "ended reverted ('notice too short'); no hand-over is announced" in text(found)


def test_the_first_slot_not_below_the_end_slot_announces_nothing(tmp_path):
    net, broker = handover_net(tmp_path, end_slot=1)
    now = net.chain.time_of(net.chain.head)
    broker.end_slots[ORDER] = now + 6 * 3600
    ask(net)
    found = answered(net, facts(net))
    assert found["refused"] == "slot" and found["rule"] == "no slot in window" and net.sent() == []
    assert "(no slot in window)" in text(found) and "the order is served to its end" in text(found)


@pytest.mark.parametrize("end, fits", [(6 * 3600, False), (6 * 3600 + 1, True)],
                         ids=["the slot at the reservation's end", "the slot below it"])
def test_the_terms_last_order_is_held_to_the_reservations_end(tmp_path, end, fits):
    net, broker = handover_net(tmp_path, end_slot=0, allowance=DEPOSIT)
    broker.end = net.chain.time_of(net.chain.head) + end
    ask(net)
    found = answered(net, facts(net))
    assert ("announced" in found) is fits and (found.get("rule") == "no slot in window") is (not fits)


def test_a_window_past_the_orders_end_announces_nothing(tmp_path):
    net, broker = handover_net(tmp_path)
    ask(net)
    run = facts(net)
    run = run._replace(end=net.chain.time_of(net.chain.head) + 6 * 3600 + 1000)
    found = answered(net, run)
    assert found["rule"] == "window past order end" and net.sent() == []
    assert "(window past order end)" in text(found)


def test_a_broker_whose_least_span_is_above_its_window_has_nothing_announced(tmp_path):
    net, broker = handover_net(tmp_path, params={"handoverWindowMinBlocks": 200})
    ask(net)
    found = answered(net, facts(net))
    assert found["rule"] == "window span invalid" and net.sent() == []
    assert "handoverWindowBlocks 116 is below its handoverWindowMinBlocks 200" in text(found)


def test_a_wallet_below_the_deposit_sends_nothing(tmp_path):
    net, broker = handover_net(tmp_path, tokens=DEPOSIT - 1)
    ask(net)
    found = answered(net, facts(net))
    assert found == {"refused": "tokens", "tokens": DEPOSIT - 1, "deposit": DEPOSIT} and net.sent() == []


def test_an_allowance_that_covers_the_deposit_sends_no_approve(tmp_path):
    net, broker = handover_net(tmp_path, allowance=DEPOSIT)
    ask(net)
    found = answered(net, facts(net))
    assert "announced" in found and net.sent() == ["requestHandover"]
    s = net.state(net.chain.head)
    assert s["tokens"] == 10**21 - DEPOSIT and s["broker_allowance"] == 0


def test_the_two_sends_go_in_their_order_behind_a_row_in_flight_the_window_computed_after_the_approve(tmp_path):
    net, broker = handover_net(tmp_path, params={"blockMillis": 31_000})
    net.queue.want(ROW_KEY, ROWS.functions.addOutput(ROW_ORDER, b"\x01" * 8, b"\x01" * 65), "row", lambda block: None)
    net.queue.step()
    ask(net)
    for _ in range(3):
        order_tick(net, facts(net), mine=False)
    assert net.queue.status(f"handoverApprove:{ORDER}").state == sends.OUT
    net.chain.mine()
    approved_at = next(t["block"] for t in net.chain.mined if t["name"] == "approve")
    net.chain.mine(blocks=6, take=False)
    found = answered(net, facts(net))
    assert [t["name"] for t in net.chain.mined] == ["addOutput", "approve", "requestHandover"]
    assert [t["nonce"] for t in net.chain.mined] == [0, 1, 2]
    (approve,) = args_of(net, "approve")
    assert approve[0].lower() == OWNER.lower() and approve[1] == DEPOSIT
    asked_at = found["announced"]["block"] - 1
    assert asked_at > approved_at + 6
    expected, _ = standing.handover_window(asked_at, net.chain.time_of(asked_at),
                                           SimpleNamespace(**dict(PARAMS, blockMillis=31_000)), broker.time_of_day,
                                           broker.end_slots[ORDER], facts(net).end)
    assert (found["announced"]["fromBlock"], found["announced"]["toBlock"]) == (expected["fromBlock"],
                                                                                expected["toBlock"])
    assert args_of(net, "requestHandover") == [(ORDER, expected["fromBlock"], expected["toBlock"], ZERO)]


def test_a_request_handover_held_waiting_behind_a_row_is_asked_anew_with_the_later_heads_window(tmp_path):
    net, broker = handover_net(tmp_path, params={"blockMillis": 31_000}, allowance=DEPOSIT)
    # The row takes more than half a block's gas limit: nothing else is
    # handed while it is out.
    net.chain.contracts[POX.lower()].estimates["addOutput"] = 6_000_000
    net.queue.want(ROW_KEY, ROWS.functions.addOutput(ROW_ORDER, b"\x01" * 8, b"\x01" * 65), "row", lambda block: None)
    net.queue.step()
    ask(net)
    heads = []
    for _ in range(3):
        heads.append(net.chain.head)
        order_tick(net, facts(net), mine=False)
        net.chain.mine(blocks=5, take=False)
        assert net.queue.status(f"requestHandover:{ORDER}").state == sends.WAITING
    net.chain.mine()
    found = answered(net, facts(net))
    # The look after the row is mined asks it anew at its head, and the
    # queue hands it at that pass: it is mined in the block after.
    asked_at = found["announced"]["block"] - 1
    expected, _ = standing.handover_window(asked_at, net.chain.time_of(asked_at),
                                           SimpleNamespace(**dict(PARAMS, blockMillis=31_000)), broker.time_of_day,
                                           broker.end_slots[ORDER], facts(net).end)
    first, _ = standing.handover_window(heads[0], net.chain.time_of(heads[0]),
                                        SimpleNamespace(**dict(PARAMS, blockMillis=31_000)), broker.time_of_day,
                                        broker.end_slots[ORDER], facts(net).end)
    assert len(args_of(net, "requestHandover")) == 1 and first["fromBlock"] != expected["fromBlock"]
    assert args_of(net, "requestHandover")[0][1] == expected["fromBlock"]


def test_a_process_started_again_between_the_two_sends_sends_each_once(tmp_path):
    net, broker = handover_net(tmp_path)
    ask(net)
    for _ in range(3):
        order_tick(net, facts(net))
        if net.sent() == ["approve"]:
            break
    assert net.sent() == ["approve"]
    net.restart()
    found = answered(net, facts(net))
    assert "announced" in found and net.sent() == ["approve", "requestHandover"]
    assert len(net.handed("approve")) == 1 and len(net.handed("requestHandover")) == 1
    assert [entry["send"] for entry in found["sent"]] == ["handoverApprove", "requestHandover"]


def fast_minute(net, run):
    """order_tick on a chain whose blocks pass faster than an order's run
    ticks: the send asked is mined and gone from the queue, its block more
    than RPC_REPLICA_LAG_BLOCKS below the head, before the next tick."""
    found = net.standing.requests_tick(lambda: (), run=run)
    for _ in range(3):
        net.queue.step()
        net.chain.mine(RPC_REPLICA_LAG_BLOCKS + 1)
    net.queue.step()
    net.clock.t += 60
    return found


def test_a_send_mined_and_gone_from_the_queue_between_two_ticks_is_read_on_the_chain_and_the_record_kept(tmp_path):
    net, broker = handover_net(tmp_path)
    ask(net)
    for _ in range(8):
        fast_minute(net, facts(net))
        assert net.queue.sends == {}
        if answer(net) is not None:
            break
    found = answer(net)
    assert net.sent() == ["approve", "requestHandover"] and "announced" in found
    assert [entry["send"] for entry in found["sent"]] == ["handoverApprove", "requestHandover"]
    window = broker.state(net.chain.head)["windows"][ORDER]
    (record,) = own_handover.HandoverFile(net.folder / "own_handover.json", POX).records
    assert [record[name] for name in ("order", "fromBlock", "toBlock", "deposit")] == [
        ORDER, window["fromBlock"], window["toBlock"], DEPOSIT]
    assert (found["announced"]["fromBlock"], found["announced"]["toBlock"]) == (window["fromBlock"], window["toBlock"])
    mined = next(t["block"] for t in net.chain.mined if t["name"] == "requestHandover")
    assert mined <= record["announced"] == found["announced"]["block"] <= net.chain.head
    # The block is the one of the read that found it, not the send's own.
    assert found["announced"]["by"] is True
    assert f"is announced on bloxberg_testnet_pox20 by block {found['announced']['block']}: " in text(found)


def test_a_read_of_what_a_send_gone_from_the_queue_carried_that_gives_no_answer_is_made_again(tmp_path):
    net, broker = handover_net(tmp_path, allowance=DEPOSIT)
    ask(net)
    fast_minute(net, facts(net))
    assert net.sent() == ["requestHandover"] and net.queue.sends == {}
    answers = net.chain.contracts[OWNER.lower()].answers
    kept = answers["reservationOf"]
    answers["reservationOf"] = Revert(None)
    for _ in range(2):
        assert fast_minute(net, facts(net)) == "wait" and answer(net) is None
    answers["reservationOf"] = kept
    fast_minute(net, facts(net))
    assert "announced" in answer(net) and len(net.handed("requestHandover")) == 1


@pytest.mark.parametrize("ended", ["the approve", "the requestHandover"])
def test_a_process_started_again_past_the_queues_keep_of_a_send_reads_it_on_the_chain(tmp_path, ended):
    """The process ends with the send asked and handed; it is mined, and the
    next process starts more than RPC_REPLICA_LAG_BLOCKS past its block."""
    net, broker = handover_net(tmp_path, allowance=0 if ended == "the approve" else DEPOSIT)
    ask(net)
    fast_minute(net, facts(net))
    assert net.sent() == ["approve" if ended == "the approve" else "requestHandover"] and net.queue.sends == {}
    net.restart()
    for _ in range(8):
        fast_minute(net, facts(net))
        if answer(net) is not None:
            break
    found = answer(net)
    assert "announced" in found and net.sent()[-1] == "requestHandover"
    assert len(net.handed("approve")) == (1 if ended == "the approve" else 0) and len(net.handed("requestHandover")) == 1
    assert [entry["send"] for entry in found["sent"]] == (["handoverApprove", "requestHandover"]
                                                          if ended == "the approve" else ["requestHandover"])
    assert len(own_handover.HandoverFile(net.folder / "own_handover.json", POX).records) == 1


def test_a_send_gone_from_the_queue_that_the_chain_does_not_hold_ends_the_command_as_before(tmp_path):
    net, broker = handover_net(tmp_path, allowance=DEPOSIT)
    ask(net)
    net.standing.requests_tick(lambda: (), run=facts(net))
    assert net.queue.drop(f"requestHandover:{ORDER}")
    net.clock.t += 60
    net.standing.requests_tick(lambda: (), run=facts(net))
    assert answer(net)["ended"]["state"] == "unknown" and net.sent() == []
    assert own_handover.HandoverFile(net.folder / "own_handover.json", POX).records == []


@pytest.mark.parametrize("farm, open_", [(None, True), ("0x" + "f3" * 20, False)], ids=["no farm", "a farm"])
def test_the_answer_states_the_window_and_for_a_node_of_no_farm_the_open_hand_over(tmp_path, farm, open_):
    net, broker = handover_net(tmp_path, farm=farm, allowance=DEPOSIT)
    ask(net)
    found = answered(net, facts(net))
    window = found["announced"]
    assert window["open"] is open_ and window["appointee"] == ZERO and window["deposit"] == DEPOSIT
    line = text(found)
    assert (f"blocks {window['fromBlock']} to {window['toBlock']}" in line and "no appointee" in line
            and f"a deposit of {DEPOSIT} wei of the token" in line)
    assert ("it is an open hand-over: after it the broker suspends the node from reserved orders for 604800 s and "
            f"excludes it from reservation {RESERVATION} to its end" in line) is open_


def test_an_appointee_is_named_in_the_send_and_the_answer(tmp_path):
    appointee = "0x" + "A5" * 20
    net, broker = handover_net(tmp_path, allowance=DEPOSIT)
    ask(net, appoint=standing.appointee(appointee))
    found = answered(net, facts(net))
    assert args_of(net, "requestHandover")[0][3].lower() == appointee.lower()
    assert found["announced"]["open"] is False and f"appointee {standing.appointee(appointee)}" in text(found)


def deposit_of(net, caplog):
    """The answer of --handover on `net`, and the lines said at WARNING."""
    caplog.set_level(logging.INFO)
    ask(net)
    found = answered(net, facts(net))
    return found, [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def test_the_answer_states_the_share_the_rest_the_bound_of_the_places_credit_and_where_the_rest_returns(tmp_path,
                                                                                                      caplog):
    rate = 6 * 10**17
    net, broker = handover_net(tmp_path, allowance=DEPOSIT, result_gas=RESULT_GAS, cap=CAP, rate=rate, table=TABLE)
    found, warnings = deposit_of(net, caplog)
    window = found["announced"]
    share = RESULT_GAS * CAP * rate // 10**18
    credit = int(TABLE.gPlace) * broker.factor
    assert window["share"] == share == broker.state(net.chain.head)["windows"][ORDER]["share"]
    assert window["rest"] == DEPOSIT - share and window["placeCredit"] == credit == broker.credit_of(
        ORDER, 0, net.chain.head)
    assert window["returnsTo"] == NODE.lower() and window["owner"] == OWNER.lower()
    line = text(found)
    assert (f"a deposit of {DEPOSIT} wei of the token: {share} wei of it are the result's share, which the order's "
            f"booking moves into the reservation's allocation where its result lands at or after fromBlock and the "
            f"PoX paid for it; the rest, {DEPOSIT - share} wei, pays, each credit at most what is left of it, the "
            f"broker's credits of the sends of the node's own window: the placement of its successor (at most "
            f"{credit} wei), the failure of a node that accepted the hand-over and was not placed on, and a failure "
            f"of the order itself; what is left of it returns to {NODE.lower()}, and a window that passes its toBlock "
            f"without the order's result in it leaves the node none of the deposit") in line
    assert "stands below" not in line and warnings == []


@pytest.mark.parametrize("rewards, returns", [({FARM: REWARD}, REWARD), ({}, NODE)],
                         ids=["a farm with a reward address", "a farm with none"])
def test_the_rest_returns_to_the_reward_address_of_the_nodes_farm_where_it_has_one(tmp_path, caplog, rewards,
                                                                                    returns):
    net, broker = handover_net(tmp_path, allowance=DEPOSIT, farm=FARM, rewards=rewards)
    found, _ = deposit_of(net, caplog)
    assert found["announced"]["returnsTo"] == returns.lower()
    assert broker.state(net.chain.head)["windows"][ORDER]["depositTo"] == returns.lower()
    assert f"what is left of it returns to {returns.lower()}" in text(found)


@pytest.mark.parametrize("rate, rest", [(49 * 10**17, 10**15), (10**19, 0)],
                         ids=["a rest below the bound", "a share above the deposit"])
def test_a_rest_below_the_bound_of_the_places_credit_is_announced_and_said_once_at_warning(tmp_path, caplog, rate,
                                                                                          rest):
    net, broker = handover_net(tmp_path, allowance=DEPOSIT, result_gas=RESULT_GAS, cap=CAP, rate=rate, table=TABLE)
    found, warnings = deposit_of(net, caplog)
    window = found["announced"]
    credit = int(TABLE.gPlace) * broker.factor
    assert window["rest"] == rest < credit and window["share"] == RESULT_GAS * CAP * rate // 10**18
    paid = "nothing" if rest == 0 else f"at most the rest, {rest} wei"
    short = (f"the rest of {rest} wei stands below the {credit} wei of the credit of the successor's placement "
             f"before the broker divides it by the gas level of the order's template version: the sender of that "
             f"placement is credited {paid}")
    assert short in text(found)
    assert warnings == [f"The hand-over of order {ORDER} (reservation {RESERVATION}) is announced with a deposit of "
                        f"{DEPOSIT} wei of the token: {short}"]
    for _ in range(3):
        order_tick(net, facts(net))
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_the_announced_window_is_kept_as_the_nodes_own_hand_over_before_the_answer(tmp_path, monkeypatch):
    rate = 6 * 10**17
    net, broker = handover_net(tmp_path, allowance=DEPOSIT, result_gas=RESULT_GAS, cap=CAP, rate=rate, table=TABLE)
    kept = []
    write_answer = standing.write_answer

    def answering(path, found):
        kept.append(own_handover.HandoverFile(net.folder / "own_handover.json", POX).records)
        write_answer(path, found)
    monkeypatch.setattr(standing, "write_answer", answering)
    ask(net)
    window = answered(net, facts(net))["announced"]
    record = {"owner": OWNER.lower(), "reservation": RESERVATION, "order": ORDER, "fromBlock": window["fromBlock"],
              "toBlock": window["toBlock"], "deposit": DEPOSIT, "share": RESULT_GAS * CAP * rate // 10**18,
              "returnsTo": NODE.lower(), "announced": window["block"], "key": None, "reverts": 0}
    assert kept == [[record]]
    assert own_handover.HandoverFile(net.folder / "own_handover.json", POX).records == [record]


def test_the_announced_window_is_the_orders_own_window_the_run_keeps(tmp_path):
    net, broker = handover_net(tmp_path, allowance=DEPOSIT)
    ask(net)
    window = answered(net, facts(net))["announced"]
    answer_of = net.standing.client.view("handoverOf", ORDER, block=net.chain.head, at=OWNER)
    assert order_windows.own_window(answer_of, ORDER) == order_windows.Window(ORDER, window["fromBlock"],
                                                                                window["toBlock"])


def test_a_request_while_the_node_idles_and_while_a_spot_order_runs_is_answered_that_no_reserved_order_runs(
        tmp_path):
    net, broker = handover_net(tmp_path)
    ask(net)
    net.clock.t += standing.LOOK_SECONDS
    net.run(2)
    found = answer(net)
    assert found == {"refused": "none"} and "no reserved order runs on bloxberg_testnet_pox20" in text(found)
    ask(net)
    assert answered(net, facts(net, reserved=False)) == {"refused": "none"} and net.sent() == []


@pytest.mark.parametrize("case", ["not current", "recorded", "cooldown"])
def test_the_answer_says_why_no_window_is_announced(tmp_path, case):
    net, broker = handover_net(tmp_path, allowance=DEPOSIT)
    now = net.chain.time_of(net.chain.head)
    if case == "not current":
        broker.write(net.chain.head, lambda s: s.__setitem__("current", ORDER + 1))
    elif case == "recorded":
        broker.write(net.chain.head, lambda s: s["windows"].__setitem__(ORDER, {"fromBlock": 7, "toBlock": 9,
                                                                               "switched": False}))
    else:
        broker.write(net.chain.head, lambda s: s["commitments"].__setitem__(NODE.lower(), {
            "handoverAllowedAfter": now + 3600}))
    ask(net)
    found = answered(net, facts(net))
    assert net.sent() == []
    expected = {"not current": f"order {ORDER} is not the current order of its reservation {RESERVATION}",
                "recorded": f"a window is recorded for order {ORDER}, blocks 7 to 9",
                "cooldown": f"the broker admits no hand-over of the node before {standing.utc(now + 3600)}"}[case]
    assert text(found).startswith(expected) and text(found).endswith("the order is served to its end")


def test_the_look_reads_at_or_past_the_runs_newest_header(tmp_path):
    from pox_client import Header
    net, broker = handover_net(tmp_path, allowance=DEPOSIT)
    ask(net)
    run = facts(net)._replace(head=Header(net.chain.head + 3, 0))
    assert net.standing.requests_tick(lambda: (), run=run) == 'wait' and answer(net) is None
    net.chain.mine(blocks=3)
    net.clock.t += standing.LOOK_SECONDS
    assert net.standing.requests_tick(lambda: (), run=run) == 'requestHandover'


def test_a_token_that_reverts_with_its_own_text_is_said_in_the_answer(tmp_path):
    net, broker = handover_net(tmp_path, allowance=DEPOSIT)
    broker.pull = lambda node, amount, block: "ERC20: transfer amount exceeds balance"
    ask(net)
    found = answered(net, facts(net))
    assert found["ended"]["state"] == sends.REFUSED and net.sent() == []
    assert "ended refused ('ERC20: transfer amount exceeds balance')" in text(found)


def test_a_broker_refusal_at_the_estimate_is_said_by_its_text(tmp_path):
    net, broker = handover_net(tmp_path, allowance=DEPOSIT)
    net.chain.contracts[OWNER.lower()].estimates["requestHandover"] = Revert("appointee not eligible")
    ask(net)
    found = answered(net, facts(net))
    assert "ended refused ('appointee not eligible')" in text(found)


def test_a_leave_in_a_reserved_orders_run_asks_nothing_of_a_broker_and_says_what_handover_would(tmp_path, leaves,
                                                                                               caplog):
    caplog.set_level(logging.INFO)
    net, broker = handover_net(tmp_path)
    standing.write_request(standing.request_path(net.folder, standing.LEAVE), 1_800_000_000)
    for _ in range(3):
        order_tick(net, facts(net))
    found = standing.read_answer(standing.request_path(net.folder, standing.LEAVE))
    assert found["reserved"] == {"order": ORDER, "deposit": DEPOSIT, "open": True, "suspension": 604_800}
    assert net.sent() == [] and net.standing.leaving
    line = standing.answer_text(standing.LEAVE, "bloxberg_testnet_pox20", found)
    assert (f"reserved order {ORDER} is served to its end, and --handover hands it over sooner: the node's wallet "
            f"pays the broker a deposit of {DEPOSIT} wei of the token, and, the node being of no farm, naming no "
            f"appointee makes it an open hand-over") in line
    # A --handover asked after the leave announces as at any time.
    ask(net)
    assert "announced" in answered(net, facts(net)) and net.sent() == ["approve", "requestHandover"]


# ------------------------------------------------------------ the agent

@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node_handover", NODE_DIR / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_command_writes_its_request_with_the_appointee_and_refuses_a_text_that_is_no_address(agent, tmp_path,
                                                                                                 monkeypatch):
    monkeypatch.setattr(agent, "CacheConfig", lambda network: SimpleNamespace(base_path=tmp_path / network))
    (tmp_path / "bloxberg_testnet_pox20").mkdir()
    path = standing.request_path(tmp_path / "bloxberg_testnet_pox20", standing.HANDOVER)
    with pytest.raises(SystemExit) as ended:
        agent.operator_command(standing.HANDOVER, ["--handover", "--network", "bloxberg_testnet_pox20",
                                                   "--appoint", "0x12"])
    assert ended.value.code == 2 and not Path(path).exists()
    asked = []

    def answered_now(request_path, seconds):
        asked.append((standing.read_request(request_path), seconds))
        return {"refused": "none"}
    monkeypatch.setattr(agent.standing, "await_answer", answered_now)
    appointee = "0x" + "a5" * 20
    assert agent.operator_command(standing.HANDOVER, ["--handover", "--network", "bloxberg_testnet_pox20",
                                                      "--appoint", appointee]) == 0
    assert asked[0][0]["request"] == {"appoint": standing.appointee(appointee)} and asked[0][1] == 900
