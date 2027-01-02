"""The naming of the node's rewards wallet (standing.payout_step, <NETWORK>_
PAYOUT_ADDRESS) on the chain stand-in (standing_net.Net), whose PoX takes and
refuses setPayoutAddress by its own rules, with the wallet's real queue of
sends: the setting's one form, an address with its EIP-55 checksum that is
neither the zero address nor the PoX's, any other text one line at ERROR and
nothing sent; the wallet named once, after the bond and the record and before
an offer is added, and for a node whose offer stands; no offer added while
the send waits or is out; not under a ban, a leave or an operator's command;
another wallet named, a join of the PoX's broker, a join left behind by a
change of the PoX's broker with each payout it may have stored; a send
refused at its estimate or reverted, said once and kept in standing.json; a
process ended with the send asked, out or mined; the ledger balance of before
the naming; what of payoutAddressOf and farmJoinOf a look reads."""
import logging
from collections import namedtuple

import pytest
from eth_account import Account
from web3 import Web3

import sends
import standing
from standing_net import BOND_PER_OFFER, BROKER, NODE, POX, SLOT, ZERO, Net
from test_money_commands import answered, ask
from test_own_withdrawal import calls, file_of, looks, said
from test_standing import HELD, STANDING_OFFER, reading, stands
from utils import shown

WALLET = Web3.to_checksum_address("0x" + "d7" * 20)
OTHER = Web3.to_checksum_address("0x" + "ae" * 20)
REWARD = Web3.to_checksum_address("0x" + "e8" * 20)
OLD_BROKER = Web3.to_checksum_address("0x" + "b6" * 20)
LEDGER = 3 * 10**18
EARNED = 7 * 10**18
SETTING = "LOCAL_PAYOUT_ADDRESS"
FRESH = ["approve", "bond", "setPayoutAddress", "addDPRequestV2", "announce"]


@pytest.fixture
def leaves(monkeypatch):
    """The leaves taken in this process: none before the test."""
    taken = set()
    monkeypatch.setattr(standing, "_leaving", taken)
    return taken


def named(net):
    """[the address] of each setPayoutAddress mined with status 1."""
    return [Web3.to_checksum_address("0x" + t["data"][-40:]) for t in net.chain.mined
            if t["name"] == "setPayoutAddress" and t["status"] == 1]


def payout_of(net):
    return net.state(net.chain.head)["payout"]


def naming_out(net):
    """A look at which the standing asks its naming, and a pass of the queue
    that hands it, no block mined; its key."""
    net.matching.read_sets()
    net.standing.tick((), idle=True)
    net.queue.step()
    assert net.standing.out.step.kind == "payout" and net.queue.status(net.standing.out.key).state == sends.OUT
    return net.standing.out.key


# ------------------------------------------------------------- the setting

def digit_changed(address):
    """The address with its last digit another, its letters' cases kept."""
    return address[:-1] + ("0" if address[-1] != "0" else "1")


@pytest.mark.parametrize("text, rule", [
    (digit_changed(WALLET), "letters' cases are its EIP-55 checksum"),
    (WALLET.lower(), "letters' cases are its EIP-55 checksum"),
    ("0x" + WALLET[2:].upper(), "letters' cases are its EIP-55 checksum"),
    (WALLET[2:], "letters' cases are its EIP-55 checksum"),
    (WALLET + "0", "letters' cases are its EIP-55 checksum"),
    ("the wallet", "letters' cases are its EIP-55 checksum"),
    (ZERO, "is the zero address"),
    (Web3.to_checksum_address(POX), "is the PoX's own address"),
], ids=["a digit wrong", "small letters", "capitals", "no 0x", "a digit more", "a word", "zero", "the PoX"])
def test_a_text_that_names_no_wallet_is_said_once_at_error_and_sends_nothing(tmp_path, caplog, text, rule):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, payout_address=text)
    stands(net)
    looks(net, 3)
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1 and errors[0].startswith(f"{SETTING} ") and rule in errors[0]
    assert errors[0].endswith("it names no rewards wallet, nothing is sent for it and the node goes on")
    assert text not in errors[0]
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"] and payout_of(net) == NODE


def test_every_address_the_library_gives_is_of_the_form_and_its_other_cases_are_not():
    for _ in range(50):
        address = Account.create().address
        assert standing.payout_wallet(address, NODE, POX) == (address, None)
        for text in {address.lower(), "0x" + address[2:].upper(), "0x" + address[2:].swapcase()} - {address}:
            wallet, why = standing.payout_wallet(text, NODE, POX)
            assert wallet is None and "EIP-55" in why


def test_the_nodes_own_address_and_no_setting_name_no_wallet_and_say_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    for place, text in enumerate((NODE, "")):
        folder = tmp_path / str(place)
        folder.mkdir()
        net = Net(folder, payout_address=text)
        stands(net)
        looks(net, 2)
        assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    assert said(caplog, "PAYOUT_ADDRESS") == said(caplog, "setPayoutAddress") == 0
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


# --------------------------------------------------------------- the naming

@pytest.mark.parametrize("lag", [0, 3])
def test_a_fresh_node_names_its_wallet_once_after_its_bond_and_before_its_offer(tmp_path, caplog, lag):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, payout_address=WALLET)
    net.chain.lag = lag
    stands(net, passes=100)
    looks(net, 3)
    assert net.sent() == FRESH and named(net) == [WALLET] and len(net.handed("setPayoutAddress")) == 1
    assert payout_of(net) == WALLET and file_of(net)["payouts"] == 1 and file_of(net)["payoutRefused"] is None
    assert said(caplog, f"The PoX pays what the node earns to the node: setPayoutAddress({WALLET}) is sent, the wallet "
                        f"of {SETTING}, which alone changes it from then on") == 1
    block = next(t["block"] for t in net.chain.mined if t["name"] == "setPayoutAddress")
    assert said(caplog, f"setPayoutAddress({WALLET}) is mined (block {block}): the PoX pays what the node earns to "
                        f"that wallet; the ledger balance the node itself holds from before stays the node's, and "
                        f"--withdraw pays it") == 1


def test_no_offer_is_added_while_the_naming_waits_or_is_out(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, payout_address=WALLET)

    def pass_without_a_block_of_sends(steps):
        for _ in range(8):
            net.matching.read_sets()
            net.standing.tick((), idle=True)
            if steps:
                net.queue.step()
            net.chain.mine(take=False)
            net.clock.t += standing.LOOK_SECONDS
    key = f"payout:{WALLET.lower()}:0"
    for state, steps in ((sends.WAITING, False), (sends.OUT, True)):
        pass_without_a_block_of_sends(steps)
        assert net.queue.status(key).state == state and list(net.queue.sends) == [key]
    stands(net)
    assert net.sent() == FRESH[2:] and len(net.handed("setPayoutAddress")) == 1


def test_a_node_whose_offer_stands_names_its_wallet_and_keeps_its_offer(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER)
    stands(net)
    assert net.sent() == ["announce"]
    # The agent started again with the setting: the offer and its listing
    # stand as they did.
    net.payout_address = WALLET
    net.restart()
    before = net.state(net.chain.head)
    looks(net, 3)
    assert net.sent() == ["announce", "setPayoutAddress"] and payout_of(net) == WALLET
    after = net.state(net.chain.head)
    assert after["offers"] == before["offers"] and after["period"] == before["period"]


def test_the_wallet_is_named_while_an_order_of_the_node_runs_on_its_offer(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, payout_address=WALLET)
    net.at("book", offer=7)
    net.chain.mine()
    looks(net, 2)
    assert net.sent() == ["setPayoutAddress"] and net.state(net.chain.head)["offers"][7]["status"] == standing.BOOKED


def test_under_a_ban_nothing_is_named_and_after_it_the_wallet_is(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, payout_address=WALLET)
    net.at("ban", until=net.chain.time_of(net.chain.head) + 2 * SLOT)
    net.chain.mine()
    looks(net, 3)
    assert net.sent() == ["_cancelDPRequest"]
    net.jump(2 * SLOT + 10)
    stands(net)
    assert net.sent() == ["_cancelDPRequest", "setPayoutAddress", "addDPRequestV2", "announce"]


def test_a_node_that_leaves_names_nothing(tmp_path, leaves):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, payout_address=WALLET)
    ask(net, standing.LEAVE)
    looks(net, 3)
    assert net.standing.leaving and net.sent() == ["_cancelDPRequest"] and payout_of(net) == NODE


def test_an_operators_command_is_carried_out_before_the_wallet_is_named(tmp_path, leaves):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, ledger=LEDGER, payout_address=WALLET)
    ask(net, standing.WITHDRAW)
    found = answered(net, standing.WITHDRAW)
    assert net.sent() == ["withdrawFor"] and [sent["payee"] for sent in found["sent"]] == [NODE]
    looks(net, 2)
    assert net.sent()[:2] == ["withdrawFor", "setPayoutAddress"] and payout_of(net) == WALLET


def test_without_a_bond_or_a_record_nothing_is_named(tmp_path):
    for name, state in (("bond", dict(post_bond=False)), ("record", dict(bond=BOND_PER_OFFER, record=False))):
        (tmp_path / name).mkdir()
        net = Net(tmp_path / name, payout_address=WALLET, **state)
        looks(net, 3)
        assert net.sent() == [], name


# ------------------------------------------ another wallet, and a farm's join

def test_another_wallet_named_is_said_once_as_that_wallets_own_change_and_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, payout=OTHER, payout_address=WALLET)
    stands(net)
    looks(net, 4)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    assert said(caplog, f"The PoX pays what the node earns to {OTHER}, not to the wallet {WALLET} of {SETTING}: the "
                        f"change is the transaction changePayoutAddress({NODE}, {WALLET}) of {OTHER}; the node sends "
                        f"nothing for it") == 1
    # The named wallet's own transaction: the line is said no more.
    net.at("payout", payout=WALLET)
    caplog.clear()
    looks(net, 3)
    assert said(caplog, "changePayoutAddress") == 0 and named(net) == []


def test_a_farms_join_of_the_poxs_broker_sends_and_says_nothing_until_the_node_leaves_the_farm(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, broker=True, payout=REWARD, join=(NODE, BROKER),
              payout_address=WALLET)
    looks(net, 4)
    assert net.sent() == ["announce"] and said(caplog, "PayoutAddress(") == 0
    net.at("left")
    looks(net, 2)
    assert named(net) == [WALLET] and payout_of(net) == WALLET
    # A farm joined with the wallet named: its reward address is paid, and
    # nothing is sent or said; left, the wallet's again.
    caplog.clear()
    net.at("join", reward=REWARD)
    looks(net, 2)
    assert payout_of(net) == REWARD
    net.at("left")
    looks(net, 2)
    assert payout_of(net) == WALLET and named(net) == [WALLET] and said(caplog, "PayoutAddress(") == 0


def test_a_farm_whose_reward_address_is_the_node_itself_sends_nothing(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, broker=True, join=(NODE, BROKER),
              payout_address=WALLET)
    looks(net, 3)
    assert net.sent() == ["announce"]


@pytest.mark.parametrize("broker", [True, False], ids=["another broker named", "no broker named"])
@pytest.mark.parametrize("setting, target", [(WALLET, WALLET), ("", NODE)], ids=["with the setting", "without it"])
@pytest.mark.parametrize("stored", [ZERO, NODE], ids=["stored zero", "stored the node"])
def test_a_join_left_behind_that_stored_no_wallet_is_undone_by_the_node(tmp_path, caplog, stored, setting, target,
                                                                         broker):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, broker=broker, payout=REWARD, join=(stored, OLD_BROKER), payout_address=setting)
    stands(net)
    looks(net, 3)
    assert net.sent() == FRESH and named(net) == [target]
    s = net.state(net.chain.head)
    assert s["join"] is None and s["payout"] == target
    assert said(caplog, f"The PoX stores a farm's join of the node that a broker it names no more reported, and pays "
                        f"what the node earns to {REWARD}: setPayoutAddress({target}) is sent, which undoes the "
                        f"join") == 1
    assert said(caplog, f"the PoX pays what the node earns to {'that wallet;' if setting else 'the node'}") == 1
    # The join is read again after the naming, and no more at a look.
    read = calls(net, "farmJoinOf")
    looks(net, 3)
    assert calls(net, "farmJoinOf") == read and len(net.handed("setPayoutAddress")) == 1


def test_a_join_left_behind_whose_reward_address_is_the_wallet_itself_is_undone_too(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, payout=WALLET, join=(NODE, OLD_BROKER),
              payout_address=WALLET)
    looks(net, 3)
    assert named(net) == [WALLET] and net.state(net.chain.head)["join"] is None


@pytest.mark.parametrize("setting, change", [(WALLET, WALLET), ("", OTHER)], ids=["with the setting", "without it"])
def test_a_join_left_behind_that_stored_a_wallet_is_said_once_as_that_wallets_own_change(tmp_path, caplog, setting,
                                                                                          change):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, broker=True, payout=REWARD, join=(OTHER, OLD_BROKER), payout_address=setting)
    stands(net)
    looks(net, 4)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    assert said(caplog, f"The PoX stores a farm's join of the node that a broker it names no more reported, and pays "
                        f"what the node earns to {REWARD}: the change is the transaction changePayoutAddress({NODE}, "
                        f"{change}) of the wallet {OTHER} the join stored, which undoes the join; the node sends "
                        f"nothing for it") == 1
    # That wallet's transaction: payoutAddressOf answers another address, the
    # join is read again, and nothing is sent or said after it.
    net.at("payout", payout=change)
    caplog.clear()
    looks(net, 3)
    assert net.state(net.chain.head)["join"] is None and named(net) == []
    assert said(caplog, "PayoutAddress(") == 0


# ------------------------------------------------ a send refused or reverted

def refuse(net, how):
    if how == "refused":
        net.naming_refusal = "rewards wallet named"
    else:
        net.outcomes["setPayoutAddress"] = 0


def allow(net):
    net.naming_refusal = None
    net.outcomes.clear()


@pytest.mark.parametrize("how", ["refused", "reverted"])
def test_a_naming_refused_or_reverted_is_said_once_and_kept_and_the_offer_added_all_the_same(tmp_path, caplog, how):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, payout_address=WALLET)
    refuse(net, how)
    looks(net, 4, passes=10)
    handed = len(net.handed("setPayoutAddress"))
    assert handed == (0 if how == "refused" else 1)
    assert net.sent() == ["addDPRequestV2", "announce"] and payout_of(net) == NODE
    reason, target, answered_then = file_of(net)["payoutRefused"]
    assert (target, answered_then) == (WALLET.lower(), NODE.lower()) and file_of(net)["payouts"] == 0
    line = (f"setPayoutAddress({WALLET}) ended {shown(reason)}; it is not asked again before {SETTING} or the "
            f"PoX's payoutAddressOf the node changes")
    assert said(caplog, line) == 1
    # A process started again under the same setting asks nothing again.
    allow(net)
    net.restart()
    looks(net, 4)
    assert net.sent() == ["addDPRequestV2", "announce"] and len(net.handed("setPayoutAddress")) == handed
    assert said(caplog, line) == 2
    # Another setting is asked, and the refusal is gone once it is mined.
    net.payout_address = OTHER
    net.restart()
    looks(net, 3)
    assert named(net) == [OTHER] and payout_of(net) == OTHER
    assert file_of(net)["payoutRefused"] is None and file_of(net)["payouts"] == 1


def test_a_refused_naming_is_asked_again_where_the_poxs_answer_is_another(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, broker=True, payout=REWARD,
              join=(NODE, OLD_BROKER), payout_address=WALLET)
    refuse(net, "refused")
    looks(net, 3)
    assert file_of(net)["payoutRefused"][1:] == [WALLET.lower(), REWARD.lower()] and net.sent() == ["announce"]
    allow(net)
    looks(net, 3)
    assert net.sent() == ["announce"]
    # The PoX answers the node's own address: the same wallet is asked again.
    net.at("payout", payout=NODE)
    looks(net, 3)
    assert named(net) == [WALLET] and file_of(net)["payoutRefused"] is None


def test_a_naming_out_while_the_payout_becomes_another_wallets_reverts_at_its_block_and_names_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, payout_address=WALLET)
    naming_out(net)
    net.at("payout", payout=OTHER)
    net.chain.mine(take=False)
    looks(net, 4)
    assert [t["status"] for t in net.chain.mined if t["name"] == "setPayoutAddress"] == [0]
    assert net.sent() == ["announce"] and payout_of(net) == OTHER
    assert said(caplog, f"The PoX pays what the node earns to {OTHER}, not to the wallet {WALLET} of {SETTING}: the "
                        f"change is the transaction changePayoutAddress({NODE}, {WALLET}) of {OTHER}; the node sends "
                        f"nothing for it") == 1


# ----------------------------------------------------------- a process ended

@pytest.mark.parametrize("state", [sends.WAITING, sends.OUT, sends.MINED])
def test_a_process_ended_with_the_naming_asked_out_or_mined_names_the_wallet_once(tmp_path, state):
    net = Net(tmp_path, bond=BOND_PER_OFFER, payout_address=WALLET)
    net.matching.read_sets()
    net.standing.tick((), idle=True)
    assert net.standing.out.step == standing.Step("payout", (WALLET,))
    if state != sends.WAITING:
        net.queue.step()
    if state == sends.MINED:
        net.chain.mine()
        net.queue.step()
    assert net.queue.status(net.standing.out.key).state == state
    net.restart()
    if state == sends.OUT:
        # The send is followed, and nothing is added beside it.
        for _ in range(4):
            net.matching.read_sets()
            net.standing.tick((), idle=True)
            net.chain.mine(take=False)
            net.clock.t += standing.LOOK_SECONDS
        assert net.standing.out.key == f"payout:{WALLET.lower()}:0" and len(net.queue.sends) == 1
    stands(net)
    looks(net, 2)
    assert net.sent() == FRESH[2:] and len(net.handed("setPayoutAddress")) == 1


# -------------------------------------------------------- what does not change

def test_the_ledger_balance_of_before_the_naming_stays_the_nodes_and_withdraw_pays_it(tmp_path, caplog, leaves):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, ledger=LEDGER, payout_address=WALLET)
    looks(net, 2)
    s = net.state(net.chain.head)
    assert s["payout"] == WALLET and (s["ledger"], s["payout_ledger"]) == (LEDGER, 0)
    # What is earned from then on stands under the wallet.
    net.at("credit", to="payout", amount=EARNED)
    looks(net, 1)
    ask(net, standing.WITHDRAW)
    found = answered(net, standing.WITHDRAW)
    assert [(sent["payee"], sent["amount"]) for sent in found["sent"]] == [(NODE, LEDGER), (WALLET, EARNED)]
    assert net.state(net.chain.head)["paid"] == {NODE.lower(): LEDGER, WALLET.lower(): EARNED}


def test_the_nodes_own_withdrawal_pays_the_wallet_once_it_is_named(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, ledger=LEDGER, withdraw_above=LEDGER,
              payout_address=WALLET)
    looks(net, 2)
    net.at("credit", to="payout", amount=EARNED)
    looks(net, 3)
    s = net.state(net.chain.head)
    assert s["paid"] == {WALLET.lower(): EARNED} and s["ledger"] == LEDGER


def test_a_look_reads_the_payout_with_a_wallet_to_name_and_the_join_at_the_first_look_and_while_it_is_needed(tmp_path):
    (tmp_path / "none").mkdir()
    net = Net(tmp_path / "none", bond=BOND_PER_OFFER, offers=STANDING_OFFER)
    looks(net, 5)
    assert calls(net, "payoutAddressOf") == 0 and calls(net, "farmJoinOf") == 1
    (tmp_path / "set").mkdir()
    net = Net(tmp_path / "set", bond=BOND_PER_OFFER, offers=STANDING_OFFER, payout=WALLET, payout_address=WALLET)
    looks(net, 1)
    payout, join = calls(net, "payoutAddressOf"), calls(net, "farmJoinOf")
    looks(net, 4)
    assert calls(net, "payoutAddressOf") == payout + 4 and calls(net, "farmJoinOf") == join == 1


# ----------------------------------------------------------------- the table

Join = namedtuple("Join", "payout broker joined")
NO_JOIN = Join(ZERO, ZERO, False)
NAMING = standing.Naming(NODE, WALLET, SETTING, BROKER, None)


@pytest.mark.parametrize("named_then, join, naming, step", [
    (NODE, NO_JOIN, {}, ("payout", (WALLET,))),
    (NODE, NO_JOIN, dict(wallet=None), None),
    (WALLET, NO_JOIN, {}, None),
    (WALLET.lower(), NO_JOIN, {}, None),
    (OTHER, NO_JOIN, {}, None),
    (REWARD, Join(NODE, BROKER, True), {}, None),
    (NODE, Join(NODE, BROKER, True), {}, None),
    (REWARD, Join(ZERO, OLD_BROKER, True), {}, ("payout", (WALLET,))),
    (REWARD, Join(ZERO, OLD_BROKER, True), dict(wallet=None), ("payout", (NODE,))),
    (REWARD, Join(NODE, BROKER, True), dict(broker=ZERO), ("payout", (WALLET,))),
    (REWARD, Join(OTHER, OLD_BROKER, True), {}, None),
    (REWARD, Join(OTHER, OLD_BROKER, True), dict(wallet=None), None),
    (NODE, NO_JOIN, dict(refused=["a reason", WALLET.lower(), NODE.lower()]), None),
    (NODE, NO_JOIN, dict(refused=["a reason", OTHER.lower(), NODE.lower()]), ("payout", (WALLET,))),
    (REWARD, Join(NODE, OLD_BROKER, True), dict(refused=["a reason", WALLET.lower(), NODE.lower()]),
     ("payout", (WALLET,))),
])
def test_each_state_of_the_payout_and_the_join_gives_its_step(named_then, join, naming, step):
    held = HELD._replace(naming=NAMING._replace(**naming))
    found = standing.payout_step(reading(named=named_then, join=join), held, [])
    assert found == (None if step is None else standing.Step(*step))


def test_the_naming_stands_after_the_bond_and_the_record_and_before_every_step_of_the_offer():
    held = HELD._replace(naming=NAMING)
    told = reading(named=NODE, join=NO_JOIN)
    naming = standing.Step("payout", (WALLET,))
    assert standing.decide(told, held)[0] == naming
    bare = told._replace(bond=told.bond._replace(amount=0), allowance=0, tokens=10**21)
    assert standing.decide(bare, held)[0].kind == "approve"
    expired = told._replace(record=told.record._replace(expiresAt=1))
    assert standing.decide(expired, held)[0].kind == "record"
    # Before an add, a second offer's cancel and a renewal.
    none = told._replace(offers=(), record=told.record._replace(offerIds=[]))
    assert standing.decide(none, held._replace(offer=None))[0] == naming
    second = told._replace(offers=told.offers + ((8, told.offers[0][1]),),
                           bond=told.bond._replace(amount=2 * BOND_PER_OFFER))
    assert standing.decide(second, held)[0] == naming
    assert standing.decide(told, held._replace(due=True, stated=1))[0] == naming
    # A ban, a leave, an operator's command and no parameter set in force.
    banned = told._replace(standing=told.standing._replace(bannedUntil=1_900_000_000))
    assert standing.decide(banned, held)[0] == standing.Step("cancel", (7,))
    assert standing.decide(told, held._replace(leaving=True))[0] == standing.Step("cancel", (7,))
    command = standing.Asked(standing.WITHDRAW, None, ())
    assert standing.decide(told, held._replace(command=command))[0].kind == "answer"
    assert standing.decide(told._replace(params=None), held)[0] is None
