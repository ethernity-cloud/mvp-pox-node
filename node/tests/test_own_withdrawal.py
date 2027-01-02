"""The node's own withdrawal (standing.withdraw_step, <NETWORK>_WITHDRAW_
ABOVE_WEI) on the chain stand-in (standing_net.Net) with the wallet's real
queue of sends: at a look of the idle loop whose decision gives no other
step, withdrawFor of the node's payout address once that address's ledger
balance on the PoX is above the setting, at its estimate and a quarter and
the network's price, counted in standing.json; nothing at a setting of 0
(and nothing more read), at a balance equal to it, while a farm's join is
stored, under a ban, a leave or a wallet under MINIMUM_GAS_AT_START, while
an order of the node stands placed, while a money command stands, in an
order's run; a bond posted first; a send over a restart, refused, reverted
or lost; the lines of a send mined, from its receipt's Withdrawn log."""
import logging
from types import SimpleNamespace

import pytest
from web3 import Web3

import sends
import standing
from chain_stand_in import Revert
from standing_net import BOND_PER_OFFER, BROKER, NODE, POX, START, Net
from test_money_commands import QUIET, ask, answered
from test_standing import STANDING_OFFER

ABOVE = 10**18
BALANCE = 5 * 10**18
PAYOUT = Web3.to_checksum_address("0x" + "d7" * 20)
REWARD = Web3.to_checksum_address("0x" + "e8" * 20)
KEY = f"withdrawal:{NODE.lower()}:0"


@pytest.fixture
def leaves(monkeypatch):
    """The leaves taken in this process: none before the test."""
    taken = set()
    monkeypatch.setattr(standing, "_leaving", taken)
    return taken


def said(caplog, text):
    return len([r for r in caplog.records if text in r.getMessage()])


def calls(net, name):
    """The eth_calls of the PoX's `name` the RPC was asked."""
    contract = net.chain.contracts[POX.lower()]
    found = 0
    for method, request in net.chain.requests:
        if method == "eth_call" and str(request[0].get("to", "")).lower() == POX.lower():
            entry = contract.functions.get(bytes.fromhex(request[0]["data"][2:10]))
            found += entry is not None and entry["name"] == name
    return found


def file_of(net):
    return standing.StandingFile(net.folder / "standing.json", POX).state


def looks(net, count, passes=6):
    """`count` looks of the standing, each followed by `passes` passes."""
    for _ in range(count):
        net.clock.t += standing.LOOK_SECONDS
        net.run(passes)


def withdrawn(net):
    """[(payee, block)] of each withdrawFor mined with status 1."""
    return [(Web3.to_checksum_address("0x" + t["data"][-40:]), t["block"]) for t in net.chain.mined
            if t["name"] == "withdrawFor" and t["status"] == 1]


def test_a_balance_above_the_setting_is_withdrawn_once_to_the_node_at_its_estimate_and_the_networks_price(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE)
    looks(net, 2)
    assert withdrawn(net) and len(withdrawn(net)) == 1
    (handed,) = [t for t in net.chain.handed if t["name"] == "withdrawFor"]
    assert handed["gas"] == 50_000 + 50_000 // 4 and handed["price"] == 1_000_000
    s = net.state(net.chain.head)
    assert s["ledger"] == 0 and s["tokens"] == 10**21 + BALANCE and s["paid"] == {NODE.lower(): BALANCE}
    assert file_of(net)["withdrawals"] == 1 and file_of(net)["withdrawal"] is None
    block = withdrawn(net)[0][1]
    assert said(caplog, f"The ledger balance of the node on the PoX holds {BALANCE} wei of the token, above "
                        f"WITHDRAW_ABOVE_WEI ({ABOVE}): withdrawFor({NODE}) is sent from the node's wallet and pays "
                        f"that address its whole balance") == 1
    assert said(caplog, f"withdrawFor paid {BALANCE} wei of the token to the node's wallet {NODE} (block {block})") == 1
    # No second send while the balance stays at or below the setting.
    net.at("credit", to="node", amount=ABOVE)
    looks(net, 4)
    assert len(withdrawn(net)) == 1 and len(net.handed("withdrawFor")) == 1
    # Above it again: the next withdrawal, under the next count.
    net.at("credit", to="node", amount=1)
    looks(net, 2)
    assert len(withdrawn(net)) == 2 and file_of(net)["withdrawals"] == 2
    assert net.state(net.chain.head)["paid"] == {NODE.lower(): BALANCE + ABOVE + 1}


def test_a_setting_of_0_sends_nothing_and_reads_nothing_more(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE)
    looks(net, 3)
    # farmJoinOf is read once, at the first look, for the rewards wallet.
    assert net.sent() == [] and calls(net, "payoutAddressOf") == 0 and calls(net, "farmJoinOf") == 1


def test_a_balance_equal_to_the_setting_stays(tmp_path):
    """A bound: nothing is sent."""
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=ABOVE, withdraw_above=ABOVE)
    looks(net, 3)
    assert net.sent() == [] and calls(net, "farmJoinOf") > 0


def test_a_payout_address_of_another_wallet_is_withdrawn_and_the_nodes_own_balance_left(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=3 * 10**18, payout=PAYOUT, payout_ledger=BALANCE,
              withdraw_above=ABOVE)
    looks(net, 3)
    assert [payee for payee, _ in withdrawn(net)] == [PAYOUT]
    s = net.state(net.chain.head)
    assert s["paid"] == {PAYOUT.lower(): BALANCE} and s["ledger"] == 3 * 10**18 and s["payout_ledger"] == 0
    assert said(caplog, f"The ledger balance of its payout address {PAYOUT} on the PoX holds {BALANCE} wei") == 1
    assert said(caplog, f"withdrawFor paid {BALANCE} wei of the token to the payout address {PAYOUT}") == 1


@pytest.mark.parametrize("payout", [REWARD, PAYOUT], ids=["the farm's reward address", "another payout named since"])
def test_a_farms_join_stored_withdraws_nothing_said_once(tmp_path, caplog, payout):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, payout=payout, payout_ledger=BALANCE, broker=True,
              join=(NODE, BROKER), withdraw_above=ABOVE)
    looks(net, 4)
    assert net.sent() == []
    assert said(caplog, f"A farm's join is stored for the node on the PoX: WITHDRAW_ABOVE_WEI withdraws nothing of its "
                        f"payout address {payout}") == 1


def test_a_bond_that_lacks_is_posted_first_and_what_is_left_withdrawn_at_a_later_look(tmp_path):
    net = Net(tmp_path, ledger=BOND_PER_OFFER + BALANCE, withdraw_above=ABOVE)
    looks(net, 6, passes=10)
    names = net.sent()
    assert names.index("bond") < names.index("withdrawFor") and names.count("withdrawFor") == 1
    assert names[:3] == ["bond", "addDPRequestV2", "announce"]
    s = net.state(net.chain.head)
    assert s["bond"] == BOND_PER_OFFER and s["paid"] == {NODE.lower(): BALANCE} and s["ledger"] == 0


def test_with_post_bond_false_and_a_bond_that_lacks_the_balance_is_withdrawn(tmp_path):
    net = Net(tmp_path, post_bond=False, ledger=BALANCE, withdraw_above=ABOVE)
    looks(net, 3)
    assert net.sent() == ["withdrawFor"]


def test_under_a_ban_nothing_is_withdrawn(tmp_path):
    """A bound: nothing is sent."""
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, withdraw_above=ABOVE)
    net.at("ban", until=START + 10**8)
    net.at("credit", to="node", amount=BALANCE)
    looks(net, 4)
    assert "withdrawFor" not in net.sent()


def test_under_a_leave_nothing_is_withdrawn(tmp_path, leaves):
    """A bound: nothing is sent."""
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE)
    ask(net, standing.LEAVE)
    looks(net, 4)
    assert net.standing.leaving and net.sent() == []


def test_an_amount_being_unbonded_whose_time_has_come_is_not_withdrawn(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, unbonding=BALANCE, withdrawable_at=START,
              withdraw_above=ABOVE)
    looks(net, 4)
    assert net.sent() == ["withdrawFor"] and net.state(net.chain.head)["unbonding"] == BALANCE


def test_a_withdraw_request_sends_its_own_sends_under_their_keys_and_nothing_after_its_answer(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE)
    ask(net, standing.WITHDRAW)
    found = answered(net, standing.WITHDRAW)
    assert [entry["key"] for entry in found["sent"]] == [f"withdrawFor:{NODE.lower()}:0"]
    looks(net, 4)
    assert net.sent() == ["withdrawFor"] and len(net.handed("withdrawFor")) == 1
    assert file_of(net)["withdrawals"] == 0 and file_of(net)["commands"] == 1


def test_a_wallet_under_its_minimum_withdraws_nothing(tmp_path):
    """A bound: nothing is sent."""
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE)
    net.short = True
    looks(net, 4)
    assert net.sent() == []
    net.short = False
    looks(net, 2)
    assert net.sent() == ["withdrawFor"]


def test_an_order_placed_and_not_run_holds_the_withdrawal_until_it_ends(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, withdraw_above=ABOVE)
    net.at("book", offer=7)
    net.at("credit", to="node", amount=BALANCE)
    looks(net, 4)
    assert "withdrawFor" not in net.sent()
    net.at("free", offer=7)
    looks(net, 3)
    assert net.sent().count("withdrawFor") == 1


def test_a_base_fee_that_sets_a_price_above_the_ceiling_makes_the_withdrawal_wait(tmp_path):
    network = SimpleNamespace(name="local", eip1559=True, gas_price=0, gas_price_measure="wei",
                              max_fee_per_gas=10**9, max_priority_fee_per_gas=10**6, rpc_delay=0)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE, network=network)
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(10**10)}
    looks(net, 3)
    assert net.queue.status(KEY).state == sends.WAITING and net.handed("withdrawFor") == set()
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(10**7)}
    looks(net, 2)
    (handed,) = [t for t in net.chain.handed if t["name"] == "withdrawFor"]
    assert handed["price"] == int(10**7 * 1.1) + 10**6 and net.sent() == ["withdrawFor"]


@pytest.mark.parametrize("state", [sends.OUT, sends.MINED])
def test_a_withdrawal_over_a_restart_is_handed_once_and_counted_once(tmp_path, caplog, state):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE)
    net.clock.t += standing.LOOK_SECONDS
    net.matching.read_sets()
    net.standing.tick((), idle=True)
    net.queue.step()
    assert net.queue.status(KEY).state == sends.OUT
    if state == sends.MINED:
        net.chain.mine()
        net.queue.step()
        assert net.queue.status(KEY).state == sends.MINED
    net.restart()
    looks(net, 3)
    assert len(net.handed("withdrawFor")) == 1 and len(withdrawn(net)) == 1
    assert file_of(net)["withdrawals"] == 1 and file_of(net)["withdrawal"] is None
    block = withdrawn(net)[0][1]
    if state == sends.MINED:
        assert said(caplog, f"withdrawFor paid the node's wallet {NODE} the ledger balance it was decided on, "
                            f"{BALANCE} wei of the token (block {block}; its receipt holds no logs)") == 1
    else:
        assert said(caplog, f"withdrawFor paid {BALANCE} wei of the token to the node's wallet {NODE} "
                            f"(block {block})") == 1


@pytest.mark.parametrize("end", [sends.REFUSED, sends.REVERTED])
def test_a_withdrawal_refused_or_reverted_is_kept_and_asked_again_once_the_balance_changes(tmp_path, caplog, end):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE)
    if end == sends.REFUSED:
        net.chain.contracts[POX.lower()].estimates["withdrawFor"] = Revert("token transfer failed")
    else:
        net.outcomes["withdrawFor"] = 0
    looks(net, 2)
    kept = file_of(net)["withdrawRefused"]
    assert kept is not None and kept[1:] == [NODE.lower(), BALANCE]
    handed = len(net.handed("withdrawFor"))
    looks(net, 4)
    assert len(net.handed("withdrawFor")) == handed and withdrawn(net) == []
    assert said(caplog, f"on the ledger balance {BALANCE}; it is not asked again before the balance or the payout "
                        f"address changes") == 1
    net.chain.contracts[POX.lower()].estimates.pop("withdrawFor", None)
    net.outcomes.pop("withdrawFor", None)
    net.at("credit", to="node", amount=1)
    looks(net, 2)
    assert len(withdrawn(net)) == 1 and file_of(net)["withdrawRefused"] is None


def test_a_withdrawal_lost_is_asked_again_at_the_next_look(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE)
    net.clock.t += standing.LOOK_SECONDS
    net.matching.read_sets()
    net.standing.tick((), idle=True)
    net.queue.step()
    assert net.queue.status(KEY).state == sends.OUT
    net.chain.outside(NODE)
    net.queue.step()
    assert net.queue.status(KEY).state == sends.LOST
    looks(net, 3)
    assert len(net.handed("withdrawFor")) == 2 and len(withdrawn(net)) == 1 and file_of(net)["withdrawals"] == 1


def order_tick(net, holding=()):
    """A tick of an order's run as the standing gets it (requests_tick), a
    pass of the queue, a block, a minute."""
    found = net.standing.requests_tick(lambda: holding)
    net.queue.step()
    net.chain.mine()
    net.clock.t += 60
    return found


def test_in_an_orders_run_nothing_of_the_withdrawal_is_read_or_decided(tmp_path, leaves):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, withdraw_above=ABOVE)
    looks(net, 2)
    assert net.sent() == ["announce"]
    # The idle loop's look asks a tip change, which is out as an order's run
    # begins; then a balance above the setting is credited.
    net.standing.tip = lambda: standing.TipFacts(10**12, 0, 0, 0)
    net.clock.t += standing.LOOK_SECONDS
    net.matching.read_sets()
    net.standing.tick((), idle=True)
    assert net.standing.out is not None and net.standing.out.step.kind == "tip"
    net.at("credit", to="node", amount=BALANCE)
    read = calls(net, "farmJoinOf")
    # The send of the standing ends in the run: its look decides no
    # withdrawal.
    for _ in range(4):
        order_tick(net)
    assert "setOfferTip" in net.sent()
    # A request standing: the --unbond's answer, refused for no leave.
    standing.write_request(standing.request_path(net.folder, standing.UNBOND), 1_800_000_000)
    for _ in range(3):
        order_tick(net)
    assert standing.read_answer(standing.request_path(net.folder, standing.UNBOND)) == {"refused": "leave"}
    assert "withdrawFor" not in net.sent() and calls(net, "farmJoinOf") == read
    assert net.queue.status(KEY) is None


def test_a_withdrawal_out_when_a_run_begins_and_let_go_by_the_queue_counts_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE)
    net.clock.t += standing.LOOK_SECONDS
    net.matching.read_sets()
    net.standing.tick((), idle=True)
    net.queue.step()
    for _ in range(sends.RPC_REPLICA_LAG_BLOCKS + 2):
        net.chain.mine()
        net.queue.step()
    assert net.queue.status(KEY) is None
    order_tick(net)
    assert said(caplog, f"The standing's send {KEY} ended unknown") == 1
    assert file_of(net)["withdrawals"] == 0 and file_of(net)["withdrawal"] is None
    assert said(caplog, "withdrawFor paid") == 0
    looks(net, 3)
    assert len(net.handed("withdrawFor")) == 1 and file_of(net)["withdrawals"] == 0


def test_a_receipt_with_no_withdrawn_log_says_the_send_moved_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, sets=QUIET, ledger=BALANCE, withdraw_above=ABOVE)
    net.clock.t += standing.LOOK_SECONDS
    net.matching.read_sets()
    net.standing.tick((), idle=True)
    net.queue.step()
    # Another wallet's withdrawFor takes the balance in the block before.
    net.at("debit", to="node")
    net.chain.mine(take=False)
    looks(net, 2)
    (payee, block), = withdrawn(net)
    assert said(caplog, f"withdrawFor({NODE}) is mined in block {block} and moved nothing: its receipt holds no "
                        f"Withdrawn log of it") == 1
    assert file_of(net)["withdrawals"] == 1
