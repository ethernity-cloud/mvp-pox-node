"""--withdraw and --unbond, the operator's money commands, on the chain
stand-in (standing_net.Net) with the wallet's real queue of sends: each
command's sends go through the queue beside a row of an order in flight, at
the nonces after it, each handed once, and once again where the process
starts over the queue's file with the command's send out; nothing to
withdraw; an amount being unbonded whose time has not come, said with that
time and withdrawn once it has; a withdrawal while the read of the tip
fails; --unbond refused while an offer stands and where no --leave was
taken, then sent once neither stands; a send that ends unmined ends its
command; the amount said of a send mined, its receipt's log's or, with no
receipt or one without logs, the chain's; decide's place of the commands, first; the
answers' texts; and the commands of etny-node.py, which write the request
where none stands and print the running agent's answer."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

import sends
import standing
from constants import RPC_REPLICA_LAG_BLOCKS
from pox_client import NoAnswer
from chain_stand_in import Revert, abi_of
from standing_net import BOND_PER_OFFER, NODE, POX, START, W3, Net
from test_matching_node import params
from test_standing import HELD, reading

NODE_DIR = Path(__file__).resolve().parents[1]
NETWORK = "bloxberg_testnet_pox20"
PAYOUT = Web3.to_checksum_address("0x" + "d7" * 20)
ORDER = 9
# A parameter set not in force: the node holds its bond and its record and
# sends nothing of its own.
QUIET = [params(effectAt=2_000_000_000, claims=False)]
UNBONDING = 5 * 10**18
LEDGER = 3 * 10**18
PAYOUT_LEDGER = 7 * 10**18
WEEK = 7 * 86400
# The PoX's addOutput, a row of an order's session, bound alone.
ROWS = W3.eth.contract(address=Web3.to_checksum_address(POX),
                       abi=[e for e in abi_of("pox") if e.get("type") == "function" and e["name"] == "addOutput"])
ROW_KEY = f"row:{ORDER}:0"


@pytest.fixture
def leaves(monkeypatch):
    """The leaves taken in this process: none before the test."""
    taken = set()
    monkeypatch.setattr(standing, "_leaving", taken)
    return taken


def ask(net, command):
    """The command's request written, the standing's next look due."""
    standing.write_request(standing.request_path(net.folder, command), 1_800_000_000)
    net.clock.t += standing.LOOK_SECONDS


def answer_of(net, command):
    return standing.read_answer(standing.request_path(net.folder, command))


def answered(net, command, passes=60):
    """Passes until the command's request is answered; its answer."""
    for _ in range(passes):
        net.tick()
        found = answer_of(net, command)
        if found is not None:
            return found
    raise AssertionError(f"--{command} is not answered after {passes} passes: {net.sent()}")


def hold(net, passes):
    """Passes of the standing and the queue in which the chain makes blocks
    that include nothing: what is handed stays out."""
    for _ in range(passes):
        net.standing.tick(net.holding)
        net.queue.step()
        net.chain.mine(take=False)
        net.clock.t += sends.PASS_SECONDS + 1


def row_in_flight(net):
    """A row of order ORDER asked of the wallet's queue and handed: out."""
    net.queue.want(ROW_KEY, ROWS.functions.addOutput(ORDER, b"\x01" * 8, b"\x01" * 65), "row", lambda block: None)
    net.queue.step()
    assert net.queue.status(ROW_KEY).state == sends.OUT


def nonces(net, *names):
    return [t["nonce"] for t in net.chain.mined if t["name"] in names]


# ------------------------------------------------------------ --withdraw

def test_a_withdraw_beside_a_row_in_flight_sends_withdraw_bond_then_withdraw_for_of_each_balance_once(tmp_path,
                                                                                                       caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, unbonding=UNBONDING, withdrawable_at=START,
              ledger=LEDGER, payout=PAYOUT, payout_ledger=PAYOUT_LEDGER)
    net.run(5)
    assert net.sent() == []
    row_in_flight(net)
    ask(net, standing.WITHDRAW)
    hold(net, 3)
    # withdrawBond goes out beside the row, at the nonce after it.
    assert net.queue.status("withdrawBond:0").state == sends.OUT
    assert net.queue.status("withdrawBond:0").nonce == net.queue.status(ROW_KEY).nonce + 1
    found = answered(net, standing.WITHDRAW)
    assert net.sent() == ["addOutput", "withdrawBond", "withdrawFor", "withdrawFor"]
    assert nonces(net, "addOutput", "withdrawBond", "withdrawFor") == [0, 1, 2, 3]
    assert len(net.handed("withdrawBond")) == 1 and len(net.handed("withdrawFor")) == 2
    s = net.state(net.chain.head)
    assert s["paid"] == {NODE.lower(): LEDGER + UNBONDING, PAYOUT.lower(): PAYOUT_LEDGER}
    assert s["unbonding"] == 0 and s["ledger"] == 0 and s["payout_ledger"] == 0 and s["bond"] == BOND_PER_OFFER
    blocks = [t["block"] for t in net.chain.mined if t["name"] in ("withdrawBond", "withdrawFor")]
    assert found == {"sent": [
        {"key": "withdrawBond:0", "send": "withdrawBond", "to": None, "payee": None, "amount": UNBONDING,
         "block": blocks[0]},
        {"key": f"withdrawFor:{NODE.lower()}:1", "send": "withdrawFor", "to": "node", "payee": NODE,
         "amount": LEDGER + UNBONDING, "block": blocks[1]},
        {"key": f"withdrawFor:{PAYOUT.lower()}:2", "send": "withdrawFor", "to": "payout", "payee": PAYOUT,
         "amount": PAYOUT_LEDGER, "block": blocks[2]}],
        "unbonding": 0, "withdrawableAt": 0}
    assert standing.StandingFile(tmp_path / "standing.json", POX).state["commands"] == 3
    assert any(m.startswith("A --withdraw request is taken") for m in caplog.messages)
    # A second --withdraw finds nothing and sends nothing.
    ask(net, standing.WITHDRAW)
    assert answered(net, standing.WITHDRAW) == {"sent": [], "unbonding": 0, "withdrawableAt": 0}
    assert net.sent() == ["addOutput", "withdrawBond", "withdrawFor", "withdrawFor"]


def test_a_withdraw_asked_during_an_order_is_answered_by_the_orders_ticks_within_its_wait(tmp_path):
    """While an order runs the idle loop does not tick: the order's tick
    (Standing.requests_tick, once a minute) takes the request, follows each
    send out and answers it within the command's wait."""
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, unbonding=UNBONDING, withdrawable_at=START, ledger=LEDGER)
    net.run(5)
    assert net.sent() == [] and net.standing.requests_tick(lambda: net.holding) is None
    path = standing.request_path(net.folder, standing.WITHDRAW)
    standing.write_request(path, 1_800_000_000)
    waited = 0
    while standing.read_answer(path) is None and waited < standing.ANSWER_SECONDS[standing.WITHDRAW]:
        net.standing.requests_tick(lambda: net.holding)
        net.queue.step()
        net.chain.mine()
        net.clock.t += 60
        waited += 60
    found = standing.read_answer(path)
    assert found is not None and [entry["send"] for entry in found["sent"]] == ["withdrawBond", "withdrawFor"]
    assert net.sent() == ["withdrawBond", "withdrawFor"] and waited < standing.ANSWER_SECONDS[standing.WITHDRAW]
    assert net.standing.requests_tick(lambda: net.holding) is None


@pytest.mark.parametrize("state", [sends.WAITING, sends.OUT, sends.MINED])
def test_a_withdraw_taken_again_by_a_process_started_again_sends_its_send_once(tmp_path, state):
    """The process ends once withdrawFor is asked for (waiting), handed
    (out) or mined, and starts again over its files: the request stands
    with its send out, which is followed where the queue holds it and asked
    again under the same key where it does not."""
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=LEDGER)
    net.run(3)
    ask(net, standing.WITHDRAW)
    key = f"withdrawFor:{NODE.lower()}:0"
    net.standing.tick(())
    assert net.queue.status(key).state == sends.WAITING
    if state != sends.WAITING:
        hold(net, 1)
        assert net.queue.status(key).state == sends.OUT
    if state == sends.MINED:
        net.chain.mine()
        net.queue.step()
        assert net.queue.status(key).state == sends.MINED
    path = standing.request_path(tmp_path, standing.WITHDRAW)
    assert standing.read_request(path)["out"]["key"] == key
    net.restart()
    found = answered(net, standing.WITHDRAW)
    assert net.sent() == ["withdrawFor"] and len(net.handed("withdrawFor")) == 1
    assert net.state(net.chain.head)["paid"] == {NODE.lower(): LEDGER}
    assert [(e["key"], e["amount"]) for e in found["sent"]] == [(key, LEDGER)]
    assert standing.StandingFile(tmp_path / "standing.json", POX).state["commands"] == 1


def test_nothing_to_withdraw_sends_nothing_and_says_so(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET)
    net.run(3)
    ask(net, standing.WITHDRAW)
    found = answered(net, standing.WITHDRAW)
    assert found == {"sent": [], "unbonding": 0, "withdrawableAt": 0} and net.sent() == []
    assert standing.answer_text(standing.WITHDRAW, NETWORK, found) == (
        "nothing to withdraw on bloxberg_testnet_pox20: no unbonded bond is due and the ledger balances of the node "
        "and of its payout address hold 0")


def test_an_unbonding_whose_time_has_not_come_is_said_with_its_time_and_withdrawn_once_it_has(tmp_path):
    due = START + 10**6
    net = Net(tmp_path, sets=QUIET, post_bond=False, unbonding=UNBONDING, withdrawable_at=due)
    net.run(3)
    ask(net, standing.WITHDRAW)
    found = answered(net, standing.WITHDRAW)
    assert found == {"sent": [], "unbonding": UNBONDING, "withdrawableAt": due} and net.sent() == []
    assert standing.answer_text(standing.WITHDRAW, NETWORK, found) == (
        "nothing to withdraw on bloxberg_testnet_pox20: no unbonded bond is due and the ledger balances of the node "
        "and of its payout address hold 0; 5000000000000000000 of the bond is being unbonded: --withdraw takes it "
        f"from {standing.utc(due)}")
    net.jump(10**6)
    net.chain.mine()
    ask(net, standing.WITHDRAW)
    found = answered(net, standing.WITHDRAW)
    assert net.sent() == ["withdrawBond", "withdrawFor"]
    assert [(e["send"], e["amount"]) for e in found["sent"]] == [("withdrawBond", UNBONDING),
                                                                  ("withdrawFor", UNBONDING)]
    assert net.state(net.chain.head)["paid"] == {NODE.lower(): UNBONDING}


def test_a_withdraw_goes_while_the_read_of_the_tip_fails(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=LEDGER)

    def unread():
        raise ConnectionError("the reader gave no answer")
    net.standing.tip = unread
    net.run(3)
    assert any("The standing waits: a read failed" in m for m in caplog.messages)
    ask(net, standing.WITHDRAW)
    found = answered(net, standing.WITHDRAW)
    assert net.sent() == ["withdrawFor"]
    assert [(e["send"], e["amount"]) for e in found["sent"]] == [("withdrawFor", LEDGER)]


def test_a_send_that_ends_unmined_ends_its_command_and_its_answer_names_it(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, unbonding=UNBONDING, withdrawable_at=START)
    net.chain.contracts[POX.lower()].estimates["withdrawFor"] = Revert("payee invalid")
    net.run(3)
    ask(net, standing.WITHDRAW)
    found = answered(net, standing.WITHDRAW)
    key = f"withdrawFor:{NODE.lower()}:1"
    assert found["ended"] == {"send": key, "state": sends.REFUSED, "reason": "payee invalid"}
    assert [(e["send"], e["amount"]) for e in found["sent"]] == [("withdrawBond", UNBONDING)]
    assert net.sent() == ["withdrawBond"] and net.handed("withdrawFor") == set()
    block = found["sent"][0]["block"]
    assert found["unbonding"] == 0 and found["withdrawableAt"] == 0
    assert standing.answer_text(standing.WITHDRAW, NETWORK, found) == (
        f"--withdraw on bloxberg_testnet_pox20 ended: its send {key} ended refused (payee invalid); before it "
        f"withdrawBond credited the 5000000000000000000 unbonded to the node's ledger balance (block {block})")
    # The answered request is taken no second time.
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.handed("withdrawFor") == set()


# -------------------------------------------------------------- --unbond

def leave_taken(net):
    standing.write_request(standing.request_path(net.folder, standing.LEAVE), 1_800_000_000)
    net.clock.t += standing.LOOK_SECONDS
    net.run(5)
    assert standing.read_answer(standing.request_path(net.folder, standing.LEAVE))["leaving"] is True


def test_an_unbond_after_the_leave_beside_a_row_in_flight_is_sent_once_over_a_restart_and_says_when(tmp_path,
                                                                                                   leaves):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, post_bond=False, unbond_seconds=WEEK)
    net.run(3)
    leave_taken(net)
    row_in_flight(net)
    ask(net, standing.UNBOND)
    hold(net, 3)
    assert net.queue.status("unbond:0").state == sends.OUT
    assert net.queue.status("unbond:0").nonce == net.queue.status(ROW_KEY).nonce + 1
    # The process ends with the unbond out and starts again, with no leave:
    # the request stands taken and its send is the same.
    leaves.clear()
    net.restart()
    found = answered(net, standing.UNBOND)
    assert net.sent() == ["addOutput", "unbond"] and len(net.handed("unbond")) == 1
    (block,) = [t["block"] for t in net.chain.mined if t["name"] == "unbond"]
    at = net.chain.time_of(block) + WEEK
    s = net.state(net.chain.head)
    assert s["bond"] == 0 and s["unbonding"] == BOND_PER_OFFER and s["withdrawableAt"] == at
    assert found == {"sent": [{"key": "unbond:0", "send": "unbond", "to": None, "payee": None,
                               "amount": BOND_PER_OFFER, "block": block}],
                     "unbonding": BOND_PER_OFFER, "withdrawableAt": at}
    assert standing.answer_text(standing.UNBOND, NETWORK, found) == (
        f"unbonded on bloxberg_testnet_pox20: unbond moved 20000000000000000000 of the bonded amount to the amount "
        f"being unbonded (block {block}); 20000000000000000000 of the bond is being unbonded: --withdraw takes it "
        f"from {standing.utc(at)}; BLOXBERG_TESTNET_POX20_POST_BOND=false keeps the agent from posting the bond "
        f"again at its next start")
    # Its time come, --withdraw takes it.
    net.jump(WEEK)
    net.chain.mine()
    ask(net, standing.WITHDRAW)
    answered(net, standing.WITHDRAW)
    assert net.sent() == ["addOutput", "unbond", "withdrawBond", "withdrawFor"]
    assert net.state(net.chain.head)["paid"] == {NODE.lower(): BOND_PER_OFFER}


def test_an_unbond_with_no_leave_asked_is_refused_and_sends_nothing(tmp_path, leaves):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET)
    net.run(3)
    ask(net, standing.UNBOND)
    found = answered(net, standing.UNBOND)
    assert found == {"refused": "leave"} and net.sent() == []
    assert standing.answer_text(standing.UNBOND, NETWORK, found) == (
        "--unbond is refused on bloxberg_testnet_pox20: the running agent took no --leave there; ask --leave first, "
        "then --unbond once the node holds no offer")


def test_an_unbond_while_an_offer_stands_is_refused_and_goes_once_the_leave_cancelled_it(tmp_path, leaves):
    net = Net(tmp_path)
    for _ in range(40):
        net.tick()
        if net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]:
            break
    net.at("book", offer=100)
    net.chain.mine()
    leave_taken(net)
    ask(net, standing.UNBOND)
    found = answered(net, standing.UNBOND)
    assert found == {"refused": "offer", "offers": [[100, standing.BOOKED]]}
    assert net.sent()[4:] == []
    assert standing.answer_text(standing.UNBOND, NETWORK, found) == (
        "--unbond is refused on bloxberg_testnet_pox20: the node holds offer 100 (BOOKED), which the leave cancels, "
        "a BOOKED one after its order; ask --unbond again once it is cancelled")
    # The order ends, the leave cancels the offer, and the unbond goes.
    net.at("free", offer=100)
    net.chain.mine()
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest"]
    ask(net, standing.UNBOND)
    found = answered(net, standing.UNBOND)
    assert net.sent()[4:] == ["_cancelDPRequest", "unbond"]
    assert [(e["send"], e["amount"]) for e in found["sent"]] == [("unbond", BOND_PER_OFFER)]
    # Under the leave the bond is not posted again.
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest", "unbond"]


# ------------------------------- a send gone from the queue between two looks

def fast_minute(net):
    """A tick of an order's run on a chain whose blocks pass faster than the
    run ticks: the send asked is mined and gone from the queue before the
    next tick."""
    found = net.standing.requests_tick(lambda: ())
    for _ in range(3):
        net.queue.step()
        net.chain.mine(RPC_REPLICA_LAG_BLOCKS + 1)
    net.queue.step()
    net.clock.t += 60
    return found


def fast_answer(net, command, ticks=10):
    for _ in range(ticks):
        fast_minute(net)
        assert net.queue.sends == {}
        found = answer_of(net, command)
        if found is not None:
            return found
    raise AssertionError(f"--{command} is not answered: {net.sent()}")


def mined_blocks(net, *names):
    return [t["block"] for t in net.chain.mined if t["name"] in names]


def test_a_withdraws_sends_gone_from_the_queue_are_read_by_the_poxs_logs_and_each_counted_once(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, unbonding=UNBONDING, withdrawable_at=START, ledger=LEDGER,
              payout=PAYOUT, payout_ledger=PAYOUT_LEDGER)
    net.run(3)
    ask(net, standing.WITHDRAW)
    found = fast_answer(net, standing.WITHDRAW)
    assert net.sent() == ["withdrawBond", "withdrawFor", "withdrawFor"] and "ended" not in found
    blocks = mined_blocks(net, "withdrawBond", "withdrawFor")
    assert [(e["send"], e["amount"], e["block"]) for e in found["sent"]] == [
        ("withdrawBond", UNBONDING, blocks[0]), ("withdrawFor", LEDGER + UNBONDING, blocks[1]),
        ("withdrawFor", PAYOUT_LEDGER, blocks[2])]
    assert not any("by" in entry or "head" in entry for entry in found["sent"])
    assert standing.StandingFile(tmp_path / "standing.json", POX).state["commands"] == 3
    assert f"(block {blocks[2]})" in standing.answer_text(standing.WITHDRAW, NETWORK, found)


def test_an_unbond_gone_from_the_queue_is_read_by_the_poxs_log_and_sent_once(tmp_path, leaves):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, post_bond=False, unbond_seconds=WEEK)
    net.run(3)
    leave_taken(net)
    ask(net, standing.UNBOND)
    found = fast_answer(net, standing.UNBOND)
    assert net.sent() == ["unbond"] and len(net.handed("unbond")) == 1
    (block,) = mined_blocks(net, "unbond")
    assert [(e["send"], e["amount"], e["block"]) for e in found["sent"]] == [("unbond", BOND_PER_OFFER, block)]
    assert found["unbonding"] == BOND_PER_OFFER and "ended" not in found


def test_the_amount_said_of_a_withdraw_gone_from_the_queue_is_the_logs_and_not_the_one_asked(tmp_path):
    """Another verdict credits the payee between the reading and the block:
    the send moves the whole balance."""
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=LEDGER)
    net.run(3)
    ask(net, standing.WITHDRAW)
    net.standing.requests_tick(lambda: ())
    net.at("credit", to="node", amount=5)
    net.chain.mine()
    found = fast_answer(net, standing.WITHDRAW)
    assert [(e["send"], e["amount"]) for e in found["sent"]] == [("withdrawFor", LEDGER + 5)]
    assert net.sent() == ["withdrawFor"]


def test_a_withdraw_another_wallets_send_paid_is_counted_by_that_sends_log(tmp_path):
    """The payee's balance is taken whole by another wallet's withdrawFor,
    and the node's own send is gone from the queue unmined: the payee is
    paid, and the amount is that log's."""
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=LEDGER)
    net.run(3)
    ask(net, standing.WITHDRAW)
    net.standing.requests_tick(lambda: ())
    key = f"withdrawFor:{NODE.lower()}:0"
    assert net.queue.drop(key)
    net.at("debit", to="node")
    net.chain.mine()
    net.chain.emit(POX, "Withdrawn", net.chain.head, account=NODE, amount=LEDGER - 1)
    net.chain.emit(POX, "Withdrawn", net.chain.head, account=PAYOUT, amount=99)
    block = net.chain.head
    found = fast_answer(net, standing.WITHDRAW)
    assert [(e["key"], e["amount"], e["block"]) for e in found["sent"]] == [(key, LEDGER - 1, block)]
    assert net.sent() == [] and "ended" not in found


@pytest.mark.parametrize("command", [standing.WITHDRAW, standing.UNBOND])
def test_logs_of_a_money_send_that_are_not_read_are_read_again_and_a_send_with_none_ends_unknown(
        tmp_path, leaves, command, monkeypatch):
    """A read of the logs that gives no answer is made again; a send that
    left the queue and no log names ends the command as unknown."""
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, post_bond=False, unbond_seconds=WEEK, ledger=LEDGER)
    net.run(3)
    if command == standing.UNBOND:
        leave_taken(net)
    ask(net, command)
    fast_minute(net)
    name = "withdrawFor" if command == standing.WITHDRAW else "unbond"
    assert net.sent() == [name] and net.queue.sends == {}
    read = net.standing.client.money_moved

    def no_answer(*args):
        raise NoAnswer("no answer")
    monkeypatch.setattr(net.standing.client, "money_moved", no_answer)
    for _ in range(2):
        assert fast_minute(net) == "wait" and answer_of(net, command) is None
    monkeypatch.setattr(net.standing.client, "money_moved", read)
    found = fast_answer(net, command)
    assert [e["send"] for e in found["sent"]] == [name] and net.sent() == [name]


def test_a_money_send_dropped_from_the_queue_that_no_log_names_ends_its_command_unknown(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=LEDGER)
    net.run(3)
    ask(net, standing.WITHDRAW)
    net.standing.requests_tick(lambda: ())
    assert net.queue.drop(f"withdrawFor:{NODE.lower()}:0")
    net.chain.mine(3)
    net.clock.t += 60
    net.standing.requests_tick(lambda: ())
    found = answer_of(net, standing.WITHDRAW)
    assert found["ended"]["state"] == "unknown" and found["sent"] == [] and net.sent() == []


@pytest.mark.parametrize("command", [standing.WITHDRAW, standing.UNBOND])
def test_a_process_started_again_past_the_queues_keep_reads_the_money_send_by_its_log(tmp_path, leaves, command):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, post_bond=False, unbond_seconds=WEEK, ledger=LEDGER)
    net.run(3)
    if command == standing.UNBOND:
        leave_taken(net)
    ask(net, command)
    fast_minute(net)
    assert net.queue.sends == {}
    net.restart()
    found = fast_answer(net, command)
    name = "withdrawFor" if command == standing.WITHDRAW else "unbond"
    assert [e["send"] for e in found["sent"]] == [name] and net.sent() == [name]
    assert found["sent"][0]["block"] == mined_blocks(net, name)[0]


# ------------------------------------- the amount of a send mined

def handed_out(net, command, event=None, **values):
    """The command's first send decided, asked and handed; then a block of
    the chain that holds `event` (standing_net.Net.at) and not the send."""
    ask(net, command)
    net.standing.requests_tick(lambda: ())
    net.queue.step()
    assert len(net.chain.handed) == 1
    if event is not None:
        net.at(event, **values)
        net.chain.mine(take=False)


def sent_of(found):
    return [(e["send"], e["amount"], e["block"]) for e in found["sent"]]


@pytest.mark.parametrize("between, amount, says", [
    (None, LEDGER, f"the PoX paid {LEDGER} to the node's wallet {NODE} from its ledger balance (block "),
    (("credit", dict(to="node", amount=5)), LEDGER + 5,
     f"the PoX paid {LEDGER + 5} to the node's wallet {NODE} from its ledger balance (block "),
    (("debit", dict(to="node")), 0, f"withdrawFor({NODE}) is mined (block ")],
    ids=["nothing", "a credit", "another wallet's withdrawFor"])
def test_the_amount_said_of_a_withdraw_is_its_receipts_log_whatever_happened_since_its_reading(tmp_path, between,
                                                                                              amount, says):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=LEDGER)
    net.run(3)
    handed_out(net, standing.WITHDRAW, *(between[:1] if between else ()), **(between[1] if between else {}))
    if amount == 0:
        net.chain.emit(POX, "Withdrawn", net.chain.head, account=NODE, amount=LEDGER)
    found = answered(net, standing.WITHDRAW)
    (block,) = mined_blocks(net, "withdrawFor")
    assert sent_of(found) == [("withdrawFor", amount, block)] and "by" not in found["sent"][0]
    text = standing.answer_text(standing.WITHDRAW, NETWORK, found)
    assert f"{says}{block})" in text and text.endswith("and moved nothing") is (amount == 0)
    assert standing.StandingFile(tmp_path / "standing.json", POX).state["commands"] == 1


def test_the_amount_said_of_a_withdraw_bond_after_a_draw_on_the_amount_being_unbonded_is_its_receipts_log(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, unbonding=UNBONDING, withdrawable_at=START)
    net.run(3)
    handed_out(net, standing.WITHDRAW, "draw unbonding", amount=10**18)
    found = answered(net, standing.WITHDRAW)
    assert sent_of(found)[0] == ("withdrawBond", UNBONDING - 10**18, mined_blocks(net, "withdrawBond")[0])


def test_the_amount_said_of_an_unbond_is_its_receipts_log(tmp_path, leaves, monkeypatch):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, post_bond=False, unbond_seconds=WEEK)
    net.run(3)
    leave_taken(net)
    monkeypatch.setattr(net.standing.client, "money_moved", None)
    ask(net, standing.UNBOND)
    found = answered(net, standing.UNBOND)
    assert sent_of(found) == [("unbond", BOND_PER_OFFER, mined_blocks(net, "unbond")[0])]


@pytest.mark.parametrize("receipt", ["the queue file's", "none read"])
@pytest.mark.parametrize("logs", [True, False], ids=["its log on the chain", "no log read"])
@pytest.mark.parametrize("command", [standing.WITHDRAW, standing.UNBOND])
def test_a_money_send_mined_whose_receipt_holds_no_logs_is_read_by_its_log_on_the_chain_or_said_as_not_read(
        tmp_path, leaves, monkeypatch, command, receipt, logs):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, post_bond=False, unbond_seconds=WEEK, ledger=LEDGER)
    net.run(3)
    name, amount = ("withdrawFor", LEDGER + 5) if command == standing.WITHDRAW else ("unbond", BOND_PER_OFFER)
    if command == standing.UNBOND:
        leave_taken(net)
    handed_out(net, command, "credit", to="node", amount=5)
    net.chain.mine()
    net.queue.step()
    if receipt == "the queue file's":
        net.restart()
    else:
        status = net.queue.status
        monkeypatch.setattr(net.queue, "status", lambda key: status(key) and status(key)._replace(receipt=None))
    client, asked = net.standing.client, []

    def moved(*args):
        asked.append(args)
        if logs and len(asked) == 1:
            raise NoAnswer("no answer")
        return read(*args) if logs else []
    read = client.money_moved
    monkeypatch.setattr(client, "money_moved", moved)
    found = answered(net, command)
    (block,) = mined_blocks(net, name)
    assert sent_of(found) == [(name, amount if logs else None, block)] and len(asked) == (2 if logs else 1)
    # A send with no receipt read is mined by the block its log or its test
    # names.
    assert found["sent"][0].get("by", False) is (receipt == "none read" and not logs)
    said = standing.answer_text(command, NETWORK, found)
    what = f"withdrawFor({NODE})" if command == standing.WITHDRAW else "unbond"
    by = "by " if receipt == "none read" else ""
    assert (f"{what} is mined ({by}block {block}) and its amount is not read" in said) is not logs


# -------------------------------------------------------------- the table

def test_a_money_command_is_decided_before_every_other_step_on_the_state():
    bond = reading().bond
    withdraw = HELD._replace(command=standing.Asked(standing.WITHDRAW, None, []))
    banned = reading(standing=reading().standing._replace(bannedUntil=1_900_000_000), ledger=5)
    assert standing.decide(banned, withdraw)[0] == standing.Step("withdrawFor", ("node", 5))
    t = reading().head.timestamp
    assert standing.decide(reading(bond=bond._replace(unbonding=7, withdrawableAt=t), ledger=5),
                           withdraw)[0] == standing.Step("withdrawBond", (7,))
    assert standing.decide(reading(bond=bond._replace(unbonding=7, withdrawableAt=t + 1), ledger=0, payout=PAYOUT,
                                   payout_ledger=9), withdraw)[0] == standing.Step("withdrawFor", ("payout", 9))
    assert standing.decide(reading(bond=bond._replace(unbonding=7, withdrawableAt=t + 1)), withdraw)[0] == (
        standing.Step("answer", ({"sent": [], "unbonding": 7, "withdrawableAt": t + 1},)))
    unbond = HELD._replace(command=standing.Asked(standing.UNBOND, None, []))
    assert standing.decide(reading(), unbond)[0] == standing.Step("answer", ({"refused": "leave"},))
    assert standing.decide(reading(), unbond._replace(leaving=True))[0] == standing.Step(
        "answer", ({"refused": "offer", "offers": [[7, standing.AVAILABLE]]},))
    none = reading(offers=(), record=reading().record._replace(offerIds=[]))
    assert standing.decide(none, unbond._replace(leaving=True))[0] == standing.Step("unbond", (BOND_PER_OFFER,))
    # Once a send of it is mined the state alone decides: a process
    # started again holds no leave.
    mined = {"key": "unbond:0", "send": "unbond", "to": None, "payee": None, "amount": 1, "block": 1010}
    taken = HELD._replace(command=standing.Asked(standing.UNBOND, None, [mined]))
    assert standing.decide(none, taken)[0] == standing.Step("unbond", (BOND_PER_OFFER,))
    empty = reading(bond=bond._replace(amount=0, unbonding=BOND_PER_OFFER, withdrawableAt=t + 5))
    assert standing.decide(empty, unbond)[0] == standing.Step(
        "answer", ({"sent": [], "unbonding": BOND_PER_OFFER, "withdrawableAt": t + 5},))


# -------------------------------------------------------------- the texts

def test_the_answers_texts():
    assert standing.utc(1_800_000_000) == "2027-01-15 08:00:00 UTC"
    sent = [{"send": "withdrawBond", "to": None, "payee": None, "amount": 5, "block": 1010},
            {"send": "withdrawFor", "to": "node", "payee": NODE, "amount": 8, "block": 1012},
            {"send": "withdrawFor", "to": "payout", "payee": PAYOUT, "amount": 7, "block": 1014}]
    assert standing.answer_text(standing.WITHDRAW, NETWORK, {"sent": sent, "unbonding": 0, "withdrawableAt": 0}) == (
        "withdrawn on bloxberg_testnet_pox20: withdrawBond credited the 5 unbonded to the node's ledger balance "
        f"(block 1010); the PoX paid 8 to the node's wallet {NODE} from its ledger balance (block 1012); the PoX paid "
        f"7 to the payout address {PAYOUT} from its ledger balance (block 1014)")
    assert standing.sent_text(dict(sent[0], by=True)) == (
        "withdrawBond credited the 5 unbonded to the node's ledger balance (by block 1010)")
    assert standing.sent_text(dict(sent[1], amount=0)) == f"withdrawFor({NODE}) is mined (block 1012) and moved nothing"
    assert standing.sent_text(dict(sent[0], amount=None, by=True)) == (
        "withdrawBond is mined (by block 1010) and its amount is not read")
    assert standing.answer_text(standing.WITHDRAW, NETWORK, {"sent": sent[1:2], "unbonding": 3,
                                                             "withdrawableAt": 1_800_000_000}) == (
        f"withdrawn on bloxberg_testnet_pox20: the PoX paid 8 to the node's wallet {NODE} from its ledger balance "
        "(block 1012); 3 of the bond is being unbonded: --withdraw takes it from 2027-01-15 08:00:00 UTC")
    assert standing.answer_text(standing.UNBOND, NETWORK, {"sent": [], "unbonding": 0, "withdrawableAt": 0}) == (
        "nothing to unbond on bloxberg_testnet_pox20: the bond holds 0")
    assert standing.answer_text(standing.UNBOND, NETWORK, {
        "sent": [], "unbonding": 4, "withdrawableAt": 1_800_000_000,
        "ended": {"send": "unbond:2", "state": sends.REVERTED, "reason": None}}) == (
        "--unbond on bloxberg_testnet_pox20 ended: its send unbond:2 ended reverted; 4 of the bond is being "
        "unbonded: --withdraw takes it from 2027-01-15 08:00:00 UTC")
    assert standing.answer_text(standing.UNBOND, NETWORK, {"refused": "offer", "offers": [[3, 0], [4, 1]]}) == (
        "--unbond is refused on bloxberg_testnet_pox20: the node holds offer 3 (AVAILABLE), 4 (BOOKED), which the "
        "leave cancels, a BOOKED one after its order; ask --unbond again once it is cancelled")


# -------------------------------------------------------------- the agent

@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node_money", NODE_DIR / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("command", [standing.WITHDRAW, standing.UNBOND])
def test_the_command_writes_its_request_where_none_stands_and_prints_the_agents_answer(agent, tmp_path, monkeypatch,
                                                                                       capsys, command):
    monkeypatch.setattr(agent, "CacheConfig", lambda network: SimpleNamespace(base_path=tmp_path / network))
    folder = tmp_path / NETWORK
    folder.mkdir()
    path = standing.request_path(folder, command)
    answer = {"sent": [], "unbonding": 0, "withdrawableAt": 0}
    asked = []

    def answered(at, seconds):
        asked.append((at, standing.read_request(at), seconds))
        return answer
    monkeypatch.setattr(agent.standing, "await_answer", answered)
    assert agent.operator_command(command, [f"--{command}", "--network", "bloxberg_testnet_unsafe_pox20"]) == 0
    assert asked[0][0] == path and asked[0][1]["request"] == {} and asked[0][2] == 900
    out = capsys.readouterr().out
    assert f"--{command} requested on bloxberg_testnet_pox20; waiting for the agent's answer" in out
    assert standing.answer_text(command, NETWORK, answer) in out
    # A request the agent took and has not answered is not replaced: the
    # command waits for its answer.
    standing.write_into(path, out={"key": "withdrawFor:x:1", "send": "withdrawFor", "to": "node", "payee": NODE,
                                   "amount": 8},
                        sent=[{"key": "withdrawBond:0", "send": "withdrawBond", "to": None, "payee": None,
                               "amount": 5, "block": 1010}])
    before = standing.read_request(path)
    assert before["out"]["key"] == "withdrawFor:x:1" and len(before["sent"]) == 1
    monkeypatch.setattr(agent.standing, "await_answer", lambda at, seconds: None)
    assert agent.operator_command(command, [f"--{command}", "--network", NETWORK]) == 2
    assert standing.read_request(path) == before
    out = capsys.readouterr().out
    assert f"a --{command} request stands on bloxberg_testnet_pox20" in out
    assert (f"no answer from the agent within 900 s (is it running on bloxberg_testnet_pox20?); the request stands "
            f"in {path}, the agent answers it there, and --{command} run again waits for that answer") in out
    assert agent.operator_command(command, [f"--{command}", "--network", "mainnet"]) == 2
    with pytest.raises(SystemExit):
        standing.command_arguments(command, [f"--{command}"])
