"""The node's setPayoutAddress beside its farm's join and over a start of the
agent, on the chain stand-in (standing_net.Net) with the wallet's real queue.
The farm's step (etny-node.py __farm_tick) and the standing's naming of the
rewards wallet: neither is asked while the queue holds the other, in both
orders, and none of the two is refused or reverts. The refusal standing.json
keeps: out at the first look that reads payoutAddressOf answering another
address, over a start of the agent too. The naming standing.json keeps
(standing.Standing._naming_held): followed where it names the setting's
wallet or the node itself, taken off its nonce where the setting names
another or none, and counted where it is mined all the same."""
import importlib.util
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

import matching_node
import sends
import standing
from chain_stand_in import Revert, abi_of
from constants import RPC_REPLICA_LAG_BLOCKS
from standing_net import BOND_PER_OFFER, BROKER, CLIENT_BROKER, LOG, MATCHING_CONTRACT, NODE, POX, W3, ZERO, Net
from test_own_withdrawal import file_of, looks, said
from test_payout_wallet import OLD_BROKER, OTHER, REWARD, SETTING, WALLET, allow, named, naming_out, payout_of, refuse
from test_standing import STANDING_OFFER

AGENT = Path(__file__).resolve().parents[1] / "etny-node.py"
FARM = "0x" + "44" * 20
INVITE = f"{FARM}:1900000000:0x" + "ab" * 65
JOIN = f"joinFarm:{FARM}"
KEY = f"payout:{WALLET.lower()}:0"


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", AGENT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def net_of(tmp_path, **values):
    """A node whose bond, record and offer stand, on a PoX that names the
    broker BROKER, with the setting WALLET."""
    return Net(tmp_path, **{**dict(bond=BOND_PER_OFFER, offers=STANDING_OFFER, broker=True, payout_address=WALLET),
                            **values})


class Farm:
    """The farm FARM, whose reward address is REWARD, on `net`, and the
    farm's step of a handle built without __init__ over the same wallet's
    queue, whose look is made at each call. The PoX admits the node where it
    pays the node itself, or where the wallet it pays approved the farm
    (`approved`), at the estimate and at the block before the mined one."""

    def __init__(self, net, agent, monkeypatch):
        self.net, self.approved = net, False
        net.farm_reward = REWARD
        chain = net.chain
        chain.answer(BROKER, "farmOf", lambda a, b: ZERO if net.state(b)["join"] is None else FARM)
        chain.answer(POX, "farmApprovalOf", lambda a, b: FARM if self.approved else ZERO)
        chain.contracts[BROKER.lower()].estimates["joinFarm"] = lambda args: (
            50_000 if self.admitted(chain.head) else Revert("farm not approved"))
        outcome = chain.outcome
        chain.outcome = lambda t: (int(self.admitted(chain.head - 1)) if t["name"] == "joinFarm" else outcome(t))
        monkeypatch.setattr(agent, "FARM_LOOK_SECONDS", 0)
        self.handle = handle = object.__new__(agent.EtnyPoXNode)
        handle.logger = LOG
        handle.cache_config = SimpleNamespace(farm_refusal_filepath=net.folder / "farm.json")
        for name, value in {
                "network": "this network", "network_config": SimpleNamespace(farm_invite=INVITE),
                "address": NODE, "w3": W3, "sender": net.sender,
                "matching": matching_node.MatchingNode(
                    matching_node.ChainAdapter(W3, MATCHING_CONTRACT, CLIENT_BROKER.contracts["pox"], NODE, net.sender),
                    NODE, matching_node.Settings(True, 690000), LOG),
                "broker": W3.eth.contract(address=Web3.to_checksum_address(BROKER),
                                          abi=[e for e in abi_of("broker") if e.get("name") in ("joinFarm", "farmOf")]),
        }.items():
            setattr(handle, f"_EtnyPoXNode__{name}", value)

    def admitted(self, block):
        return self.net.state(block)["payout"].lower() == NODE.lower() or self.approved

    def tick(self):
        self.handle._EtnyPoXNode__farm_tick()

    def run(self, passes):
        """Passes of the idle loop, the farm's step before the standing."""
        for _ in range(passes):
            self.net.clock.t += standing.LOOK_SECONDS
            self.tick()
            self.net.tick()


def handed(net, *names):
    return [t["name"] for t in net.chain.handed if t["name"] in names]


def statuses(net, name):
    return [t["status"] for t in net.chain.mined if t["name"] == name]


# ------------------------------------------------ the join and the naming

def test_no_wallet_is_named_while_the_nodes_join_waits_or_is_out_and_it_is_named_once_the_node_left_the_farm(
        tmp_path, agent, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    net = net_of(tmp_path)
    farm = Farm(net, agent, monkeypatch)
    farm.tick()
    assert net.queue.status(JOIN).state == sends.WAITING
    for state in (sends.WAITING, sends.OUT, sends.OUT):
        assert net.queue.status(JOIN).state == state
        net.clock.t += standing.LOOK_SECONDS
        net.matching.read_sets()
        net.standing.tick((), idle=True)
        assert net.standing.out is None or net.standing.out.step.kind != "payout"
        net.queue.step()
        net.chain.mine(take=False)
    assert handed(net, "setPayoutAddress") == []
    farm.run(6)
    assert statuses(net, "joinFarm") == [1] and payout_of(net) == REWARD and handed(net, "setPayoutAddress") == []
    net.at("left")
    farm.run(RPC_REPLICA_LAG_BLOCKS + 4)
    assert statuses(net, "setPayoutAddress") == [1] and payout_of(net) == WALLET
    assert file_of(net)["payoutRefused"] is None and not (tmp_path / "farm.json").exists()
    quiet = [r for r in caplog.records if "joinFarm" in r.getMessage() and "No rewards wallet is named" in
             r.getMessage()]
    assert quiet and all(r.levelno == logging.DEBUG for r in quiet)


def test_the_node_joins_no_farm_while_its_naming_is_out_and_waits_for_the_wallets_approval_after_it(
        tmp_path, agent, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    net = net_of(tmp_path)
    farm = Farm(net, agent, monkeypatch)
    naming_out(net)
    for _ in range(3):
        farm.tick()
        net.queue.step()
        net.chain.mine(take=False)
    assert net.queue.status(JOIN) is None
    # Mined, the PoX pays the wallet: its approval is waited for.
    farm.run(RPC_REPLICA_LAG_BLOCKS + 4)
    assert payout_of(net) == WALLET and handed(net, "joinFarm") == [] and not (tmp_path / "farm.json").exists()
    assert said(caplog, f"waits for the rewards wallet {WALLET} to send approveFarm({NODE}, {FARM}) on the PoX") > 0
    farm.approved = True
    farm.run(4)
    assert statuses(net, "joinFarm") == [1] and not (tmp_path / "farm.json").exists()
    quiet = [r for r in caplog.records if "is not asked while the queue holds the node's setPayoutAddress" in
             r.getMessage()]
    assert quiet and all(r.levelno == logging.DEBUG for r in quiet)


# ----------------------------------------------------- the refusal kept

@pytest.mark.parametrize("again", [None, "before the join", "in the farm", "after it"])
def test_a_refusal_is_out_once_the_payout_was_anothers_and_the_wallet_is_named_when_it_is_the_nodes_again(tmp_path,
                                                                                                          again):
    net = net_of(tmp_path)
    refuse(net, "refused")
    looks(net, 2)
    assert file_of(net)["payoutRefused"][1:] == [WALLET.lower(), NODE.lower()] and file_of(net)["naming"] is None
    allow(net)
    looks(net, 2)
    assert named(net) == [] and file_of(net)["payoutRefused"] is not None
    for when, event in (("before the join", dict(kind="join", reward=REWARD)), ("in the farm", dict(kind="left"))):
        if again == when:
            net.restart()
            looks(net, 1)
        net.at(**event)
        looks(net, 2)
        assert file_of(net)["payoutRefused"] is None
        if when == "before the join":
            assert named(net) == [] and payout_of(net) == REWARD
    if again == "after it":
        net.restart()
    looks(net, 2)
    assert named(net) == [WALLET] and payout_of(net) == WALLET


# ----------------------------------------------------- the naming kept

def goes_on(net, setting):
    """The agent started again under `setting`, the naming out as it was; a
    pass of the standing, whose send is followed."""
    net.payout_address = setting
    net.restart()
    net.matching.read_sets()
    assert net.standing.tick((), idle=True) == "sent" and net.standing.out.key == KEY


@pytest.mark.parametrize("setting, names", [(OTHER, OTHER), ("", "no wallet")], ids=["changed", "emptied"])
def test_a_naming_out_is_taken_back_where_the_setting_changed_over_a_start(tmp_path, caplog, setting, names):
    caplog.set_level(logging.INFO)
    net = net_of(tmp_path, offers={})
    assert naming_out(net) == KEY and file_of(net)["naming"] == [KEY, WALLET.lower(), NODE.lower()]
    goes_on(net, setting)
    assert said(caplog, f"setPayoutAddress({WALLET}), sent before the agent was started again, is taken back: "
                        f"{SETTING} names {names}. A transfer of 0 from the node to itself is signed at its nonce, "
                        f"and the standing sends nothing else before one of the two is mined") == 1
    # Neither is mined: nothing else of the standing is asked.
    for _ in range(3):
        net.clock.t += standing.LOOK_SECONDS
        net.matching.read_sets()
        net.standing.tick((), idle=True)
        net.queue.step()
        net.chain.mine(take=False)
    assert net.standing.out.key == KEY and [k for k in net.queue.sends if not k.startswith("beat:")] == [KEY]
    looks(net, 4)
    assert statuses(net, "setPayoutAddress") == ([1] if setting else []) and named(net) == ([OTHER] if setting else [])
    assert payout_of(net) == (OTHER if setting else NODE) and net.sent()[-2:] == ["addDPRequestV2", "announce"]
    assert file_of(net)["naming"] is None and file_of(net)["payouts"] == (1 if setting else 0)
    assert said(caplog, f"The standing's send {KEY} ended cancelled") == 1


def test_a_naming_out_goes_on_over_a_start_under_the_same_setting(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = net_of(tmp_path)
    naming_out(net)
    goes_on(net, WALLET)
    assert net.queue.sends[KEY].call is not None and net.queue.sends[KEY].cancel is None
    looks(net, 2)
    assert named(net) == [WALLET] and len({t["hash"] for t in net.chain.handed if t["name"] == "setPayoutAddress"}) == 1
    assert file_of(net)["naming"] is None and file_of(net)["payouts"] == 1 and said(caplog, "is taken back") == 0


@pytest.mark.parametrize("when", ["before the start", "after it"])
@pytest.mark.parametrize("setting", [OTHER, ""], ids=["changed", "emptied"])
def test_a_naming_mined_before_the_transfer_that_takes_it_back_is_counted_and_said(tmp_path, caplog, when, setting):
    caplog.set_level(logging.INFO)
    net = net_of(tmp_path)
    naming_out(net)
    if when == "before the start":
        net.chain.mine()
    goes_on(net, setting)
    if when == "after it":
        net.chain.mine()
    looks(net, 3)
    assert named(net) == [WALLET] and payout_of(net) == WALLET
    assert file_of(net)["naming"] is None and file_of(net)["payouts"] == 1
    assert said(caplog, f"setPayoutAddress({WALLET}) is mined (block ") == 1
    assert said(caplog, f"The PoX pays what the node earns to {WALLET}, not to the wallet {OTHER} of {SETTING}: the "
                        f"change is the transaction changePayoutAddress({NODE}, {OTHER}) of {WALLET}; the node "
                        f"sends nothing for it") == (1 if setting else 0)


def test_a_naming_being_taken_back_is_followed_over_a_further_start_and_the_setting_put_back_is_named(tmp_path):
    net = net_of(tmp_path)
    naming_out(net)
    goes_on(net, OTHER)
    net.queue.step()
    net.chain.mine(take=False)
    goes_on(net, WALLET)
    looks(net, 3)
    # The transfer took the nonce; the same wallet is then named anew.
    assert named(net) == [WALLET] and file_of(net)["payouts"] == 1 and file_of(net)["naming"] is None
    assert [t["name"] for t in net.chain.mined if t["nonce"] == 0] != ["setPayoutAddress"]


def test_the_naming_of_the_node_itself_which_undoes_a_join_goes_on_over_a_start_whatever_the_setting(tmp_path):
    net = net_of(tmp_path, payout=REWARD, join=(NODE, OLD_BROKER), payout_address="")
    naming_out(net)
    net.payout_address = WALLET
    net.restart()
    looks(net, 4)
    assert named(net) == [NODE, WALLET] and file_of(net)["payouts"] == 2


@pytest.mark.parametrize("held", ["a file of before the member", "another form", "an address of none"])
def test_a_file_that_names_no_naming_of_the_form_is_read_as_none_and_the_wallet_named_once(tmp_path, held):
    net = net_of(tmp_path)
    naming_out(net)
    net.queue._keep_file()
    path = tmp_path / "standing.json"
    kept = json.loads(path.read_text())
    if held == "a file of before the member":
        del kept["naming"]
    else:
        kept["naming"] = [KEY] if held == "another form" else [KEY, "0x12", NODE.lower()]
    path.write_text(json.dumps(kept))
    net.restart()
    looks(net, 3)
    assert named(net) == [WALLET] and len(net.handed("setPayoutAddress")) == 1 and file_of(net)["payouts"] == 1


def test_a_naming_the_queue_holds_no_more_leaves_the_file_and_the_look_goes_on(tmp_path):
    net = net_of(tmp_path)
    naming_out(net)
    net.chain.mine()
    net.chain.mine(RPC_REPLICA_LAG_BLOCKS)
    net.queue.step()
    net.queue.step()
    assert net.queue.status(KEY) is None
    net.restart()
    looks(net, 2)
    assert file_of(net)["naming"] is None and named(net) == [WALLET] and net.sent()[-1] == "announce"


@pytest.mark.parametrize("how", ["refused", "reverted"])
def test_a_naming_that_ended_unmined_before_a_new_handle_looked_is_kept_as_refused(tmp_path, how):
    # A handle built anew in the same process, whose queue holds the end.
    net = net_of(tmp_path)
    refuse(net, how)
    net.matching.read_sets()
    assert net.standing.tick((), idle=True) == "payout"
    net.queue.step()
    net.chain.mine()
    net.queue.step()
    net.standing = net.new_standing()
    assert net.standing.tick((), idle=True) == "idle"
    kept = file_of(net)
    assert kept["naming"] is None and kept["payoutRefused"][1:] == [WALLET.lower(), NODE.lower()]
    assert net.standing.out is None


def test_a_naming_that_waits_under_another_setting_is_looked_at_again_until_it_is_out_and_taken_back(tmp_path):
    net = net_of(tmp_path)
    net.matching.read_sets()
    assert net.standing.tick((), idle=True) == "payout" and net.queue.status(KEY).state == sends.WAITING
    net.payout_address = OTHER
    net.standing = net.new_standing()
    for _ in range(2):
        assert net.standing.tick((), idle=True) == "sent" and net.standing.out is None
    net.queue.step()
    assert net.standing.tick((), idle=True) == "sent" and net.standing.out.key == KEY
    looks(net, 4)
    assert named(net) == [OTHER]
