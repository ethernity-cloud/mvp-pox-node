"""standing.Standing on the chain stand-in (standing_net.Net) with the
wallet's real queue of sends: a fresh node's sends in order to its first
heartbeat (approve, bond, addDPRequestV2, announce, beat), each once, with
the RPC a block behind at every step and with the process ended after each
send; no second bond; a ban, under which the AVAILABLE offer is cancelled
and nothing else is sent, and the way back; a drop and the way back; a
cancel of the validators, after which no offer is added under the same
record and templates; a second AVAILABLE offer cancelled; while no
parameter set is in force the bond and the record alone; a record not in
force, whose step is the record step's tick; the tip of the offer, the
operator's and the gas of the node's placement, set again where it moved
beyond TIP_KEEP_PERCENT, once a slot, on an AVAILABLE offer alone, then
announced; on an EIP-1559 network a cancel out behind a base fee that rose
signed again at its nonce, and a send asked after it mined after it; and
decide's table of steps."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

import gas_profile
import matching_rules
import sends
import standing
from standing_net import BOND_PER_OFFER, DIGEST, NAMES, NODE, POX, SLOT, TEMPLATE_BIT, W3, WORD, Net
from test_matching_node import params

MASK = 1 << TEMPLATE_BIT
NODE_DIR = Path(__file__).resolve().parents[1]


def stands(net, passes=40):
    """Passes until the node's offer is announced (a period open on it)."""
    for _ in range(passes):
        net.tick()
        s = net.state(net.chain.head)
        if s["period"] is not None and s["period"]["to"] == 0:
            return
    raise AssertionError(f"the node stands not after {passes} passes: {net.sent()}")


def first_heartbeat(net, passes=40):
    """Passes until a beat of the node is mined in the slot of the head."""
    slot = net.slot_of(net.chain.head + 1)
    for _ in range(passes):
        net.tick()
        if slot in net.beat_slots():
            return
    raise AssertionError(f"no beat in slot {slot} after {passes} passes: {net.beat_slots()}")


def test_a_fresh_node_approves_bonds_adds_announces_and_beats_each_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    stands(net)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    s = net.state(net.chain.head)
    assert s["bond"] == BOND_PER_OFFER and s["allowance"] == 0
    (offer,) = s["offers"].values()
    assert offer["resources"] == WORD and offer["templates"] == MASK and offer["status"] == standing.AVAILABLE
    assert s["period"]["mask"] == MASK
    # At most one beat in the slot of the announce; the next slot's
    # heartbeat is a beat at the node's offset.
    assert len(net.beat_slots()) <= 1
    net.jump(SLOT)
    first_heartbeat(net, passes=400)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    assert len(set(net.beat_slots())) == len(net.beat_slots())
    for name in ("approve", "bond", "addDPRequestV2", "announce"):
        assert len(net.handed(name)) == 1, name
    assert standing.StandingFile(tmp_path / "standing.json", POX).state["offer"] == 100


def test_the_ledger_pays_first_and_no_approve_is_sent_where_it_covers_the_bond(tmp_path):
    net = Net(tmp_path, ledger=BOND_PER_OFFER)
    stands(net)
    assert net.sent() == ["bond", "addDPRequestV2", "announce"]
    (tmp_path / "part").mkdir()
    net = Net(tmp_path / "part", ledger=BOND_PER_OFFER // 4)
    stands(net)
    approve = net.chain.mined[0]
    assert approve["name"] == "approve" and approve["data"].endswith("%064x" % (BOND_PER_OFFER * 3 // 4))
    assert net.state(net.chain.head)["bond"] == BOND_PER_OFFER and net.state(net.chain.head)["ledger"] == 0


@pytest.mark.parametrize("lag", [1, 3])
def test_a_replica_behind_at_every_step_sends_each_step_once(tmp_path, lag):
    net = Net(tmp_path)
    net.chain.lag = lag
    stands(net, passes=80)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    for name in ("approve", "bond", "addDPRequestV2", "announce"):
        assert len(net.handed(name)) == 1, name


@pytest.mark.parametrize("state", [sends.WAITING, sends.OUT, sends.MINED])
@pytest.mark.parametrize("name", ["approve", "bond", "addDPRequestV2", "announce"])
def test_the_process_ended_after_each_send_sends_it_once(tmp_path, name, state):
    """The process ends once the send of `name` is asked for (waiting),
    handed (out) or mined, and starts again over its files."""
    net = Net(tmp_path)
    for _ in range(60):
        net.matching.read_sets()
        net.standing.tick(())
        if net.standing.out is not None and KEYS[net.standing.out.key.partition(":")[0]] == name:
            break
        net.queue.step()
        net.chain.mine()
        net.clock.t += 3
    else:
        raise AssertionError(f"no send of {name}")
    if state != sends.WAITING:
        net.queue.step()
    if state == sends.MINED:
        net.chain.mine()
        net.queue.step()
        assert net.queue.status(net.standing.out.key).state == sends.MINED
    net.restart()
    stands(net, passes=80)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    for sent in ("approve", "bond", "addDPRequestV2", "announce"):
        assert len(net.handed(sent)) == 1, sent


# The sends' keys by their prefix.
KEYS = {"approve": "approve", "bond": "bond", "offer": "addDPRequestV2", "announce": "announce"}


def test_a_bond_mined_and_read_on_a_replica_behind_is_posted_once(tmp_path):
    net = Net(tmp_path)
    net.run(6)
    assert net.sent()[:2] == ["approve", "bond"]
    # The replica stands a block below the bond's: the standing waits.
    net.chain.lag = 4
    for _ in range(6):
        net.standing.tick(())
        net.queue.step()
        net.clock.t += 61
    net.chain.lag = 0
    stands(net)
    assert net.sent("bond") == ["bond"] and len(net.handed("bond")) == 1


def test_a_ban_cancels_the_available_offer_and_sends_nothing_else_until_its_end(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    stands(net)
    until = net.chain.time_of(net.chain.head) + 2 * SLOT
    net.at("ban", until=until)
    net.clock.t += 61
    net.run(10)
    assert net.sent()[-1] == "_cancelDPRequest"
    assert any("banned until" in m for m in caplog.messages)
    count = len(net.sent())
    net.clock.t += 61
    net.run(10)
    assert len(net.sent()) == count
    # After the ban: an offer added again and announced.
    net.jump(2 * SLOT + 10)
    stands(net)
    assert net.sent()[count:] == ["addDPRequestV2", "announce"]


def test_a_drop_cancels_the_offer_and_the_node_posts_its_bond_adds_and_announces_again(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    stands(net)
    net.jump(3 * SLOT)
    net.at("drop", amount=BOND_PER_OFFER // 10)
    net.clock.t += 61
    stands(net)
    # The token's allowance went with the first bond: approve, then bond.
    assert net.sent()[4:] == ["approve", "bond", "addDPRequestV2", "announce"]
    assert any("cancelled by a drop" in m for m in caplog.messages)
    assert net.state(net.chain.head)["bond"] == BOND_PER_OFFER


def test_a_cancel_of_the_validators_adds_no_offer_under_the_same_record_and_templates(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    stands(net)
    net.at("cancel", offer=100)
    net.clock.t += 61
    net.run(10)
    net.clock.t += 61
    net.run(10)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    assert any("cancelled by the validators" in m for m in caplog.messages)
    assert any("No offer is added under record version 1" in m for m in caplog.messages)
    # A new record: the offer is added again.
    net.at("record", version=2, digest=b"\x02" * 32)
    net.clock.t += 61
    stands(net)
    assert net.sent()[4:] == ["addDPRequestV2", "announce"]


@pytest.mark.parametrize("busy, pending", [(False, False), (True, False), (False, True)],
                         ids=["nothing runs", "a test runs", "the start's tests are still to run"])
def test_the_offer_serves_a_template_from_the_look_after_its_trustedzones_test_passed(tmp_path, busy, pending):
    """The node runs a second trustedzone PoxMatching registers once its
    integration test passed: the template bits are read again at the next
    look, and the offer is replaced by one that serves both, not while an
    order or a test runs, nor before the tests of the node's start have
    run."""
    net = Net(tmp_path)
    running = list(NAMES)
    net.template_bits["another trustedzone"] = 5
    net.standing.names = lambda: set(running)
    stands(net)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    running.append("another trustedzone")
    net.busy, net.tests_pending = busy, pending
    for _ in range(4):
        net.clock.t += 61
        net.run(4)
    offers = net.state(net.chain.head)["offers"].values()
    served = [int(o["templates"]) for o in offers if o["status"] == standing.AVAILABLE]
    assert served == [MASK if busy or pending else MASK | 1 << 5]


def test_an_offer_is_announced_from_the_first_pass_of_a_trustedzone_it_serves_with_the_templates_that_passed(tmp_path,
                                                                                                            caplog):
    """A node started over its offer with no pass of an integration test
    kept: no announce goes out, and one line says so, until a trustedzone of
    the offer passed; the announce, sent by the heartbeat or by the
    standing, names that trustedzone's template alone of the two the offer
    serves."""
    caplog.set_level(logging.INFO)
    both = MASK | 1 << 5
    offers = {7: dict(status=standing.AVAILABLE, resources=WORD, tip=0, templates=both)}
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=offers)
    running = []
    net.template_bits["another trustedzone"] = 5
    net.standing.names = lambda: set(running)
    net.tests_pending = True
    for _ in range(4):
        net.run(4)
        net.jump(SLOT)
    assert net.sent("announce") == [] and net.standing.announcing is None
    assert net.state(net.chain.head)["period"] is None
    line = (f"Offer 7 is not announced: the node runs no trustedzone of its templates {both}; one runs once its "
            f"integration test passed")
    assert [r.getMessage() for r in caplog.records].count(line) == 1
    running.append(NAMES[0])
    stands(net)
    assert net.sent() == ["announce"]
    assert net.state(net.chain.head)["period"]["mask"] == MASK


def test_a_second_available_offer_is_cancelled(tmp_path):
    resources = WORD
    offers = {7: dict(status=standing.AVAILABLE, resources=resources, tip=0, templates=MASK),
              8: dict(status=standing.AVAILABLE, resources=resources, tip=0, templates=MASK)}
    net = Net(tmp_path, bond=2 * BOND_PER_OFFER, offers=offers)
    stands(net)
    assert net.sent() == ["_cancelDPRequest", "announce"]
    s = net.state(net.chain.head)
    assert s["offers"][8]["status"] == standing.CANCELED and s["period"]["offer"] == 7


def test_with_no_parameter_set_in_force_the_node_holds_its_bond_and_record_alone(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, sets=[params(effectAt=2_000_000_000, claims=False)])
    net.run(20)
    assert net.sent() == ["approve", "bond"]
    assert any("No parameter set of PoxMatching is in force" in m for m in caplog.messages)


def test_a_record_not_in_force_is_the_record_steps_tick_and_nothing_after_it(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, record=False)
    net.run(5)
    assert net.sent() == [] and net.record_ticks >= 1


def test_a_record_in_force_inside_the_margin_is_ticked_beside_the_steps(tmp_path):
    net = Net(tmp_path)
    net.record["expiresAt"] = net.chain.time_of(net.chain.head) + 3600
    stands(net)
    assert net.record_ticks >= 1


# ------------------------------------------------------------- the bond

def test_with_post_bond_false_no_bond_is_posted_and_the_node_serves_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, post_bond=False)
    net.run(20)
    assert net.sent() == [] and net.record_ticks == 0
    assert sum("POST_BOND is false: no bond is posted and the node serves nothing on this network" in m
               for m in caplog.messages) == 1


def test_too_few_tokens_say_what_lacks_every_ten_minutes_and_the_bond_follows_them(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, tokens=BOND_PER_OFFER // 2, ledger=BOND_PER_OFFER // 4)
    lacking = BOND_PER_OFFER * 3 // 4 - BOND_PER_OFFER // 2
    said = (f"The bond lacks {BOND_PER_OFFER}: the ledger balance covers {BOND_PER_OFFER // 4} and the wallet holds "
            f"{BOND_PER_OFFER // 2} of the token, {lacking} fewer than the rest")
    for _ in range(10):
        net.tick()
        net.clock.t += standing.LOOK_SECONDS
    assert net.sent() == [] and caplog.messages.count(said) == 1
    net.clock.t += standing.TOKENS_LINE_SECONDS
    net.tick()
    assert caplog.messages.count(said) == 2
    net.at("tokens", amount=BOND_PER_OFFER)
    net.clock.t += standing.LOOK_SECONDS
    stands(net)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]


def draw_and_look(net, amount):
    """A draw of `amount` in the next block, and the passes of a look after
    it."""
    net.at("draw", amount=amount)
    net.chain.mine()
    net.clock.t += standing.LOOK_SECONDS
    net.run(12)


def test_draws_past_one_top_up_in_seven_days_take_the_offer_back_until_the_week_has_passed(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    stands(net)
    # The first draw: one top-up of what lacks.
    draw_and_look(net, BOND_PER_OFFER // 10)
    assert net.sent()[4:] == ["approve", "bond"]
    # A second draw in the week: no bond, the offer taken back.
    draw_and_look(net, BOND_PER_OFFER // 10)
    assert net.sent()[6:] == ["_cancelDPRequest"]
    assert any("tops it up once in 604800 s without an order paid between" in m for m in caplog.messages)
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[7:] == []
    # The week has passed: a top-up, the offer added and announced again.
    net.jump(standing.TOP_UP_SECONDS)
    stands(net)
    assert net.sent()[7:] == ["approve", "bond", "addDPRequestV2", "announce"]
    posts = standing.StandingFile(tmp_path / "standing.json", POX).state["posts"]
    assert [amount for _, amount in posts] == [BOND_PER_OFFER, BOND_PER_OFFER // 10, BOND_PER_OFFER // 10]


def test_an_order_paid_since_the_last_top_up_admits_the_next(tmp_path):
    net = Net(tmp_path)
    stands(net)
    draw_and_look(net, BOND_PER_OFFER // 10)
    assert net.sent()[4:] == ["approve", "bond"]
    # An order placed before the top-up and paid does not count; one placed
    # after it and paid does.
    net.at("order", id=5, outcome=standing.OUTCOME_PAID)
    net.chain.mine()
    net.at("order", id=6, outcome=3)
    draw_and_look(net, BOND_PER_OFFER // 10)
    assert net.sent()[6:] == ["approve", "bond"]
    net.at("order", id=7, outcome=4)
    draw_and_look(net, BOND_PER_OFFER // 10)
    assert net.sent()[8:] == ["_cancelDPRequest"]
    net.at("order", id=8, outcome=standing.OUTCOME_PAID)
    net.clock.t += standing.LOOK_SECONDS
    stands(net)
    assert net.sent()[9:] == ["approve", "bond", "addDPRequestV2", "announce"]


def test_a_top_up_posts_at_most_one_offers_bond():
    posts = ((1, BOND_PER_OFFER),)
    drawn = reading(bond=reading().bond._replace(amount=0), terms=reading().terms._replace(
        bondPerOffer=BOND_PER_OFFER), offers=(), allowance=10**30, tokens=10**30)
    drawn = drawn._replace(record=drawn.record._replace(offerIds=[]))
    assert standing.decide(drawn, HELD._replace(posts=posts))[0] == standing.Step("bond", (BOND_PER_OFFER,))
    two = reading(bond=reading().bond._replace(amount=0), allowance=10**30, tokens=10**30, offers=(
        (7, reading().offers[0][1]), (8, reading().offers[0][1]._replace(status=standing.BOOKED))))
    assert standing.decide(two, HELD)[0] == standing.Step("bond", (2 * BOND_PER_OFFER,))
    assert standing.decide(two, HELD._replace(posts=posts))[0] == standing.Step("bond", (BOND_PER_OFFER,))


def test_a_bond_the_nodes_own_reading_holds_is_not_posted(tmp_path):
    """The standing posts only where its own reading of bondOf lacks."""
    net = Net(tmp_path, bond=BOND_PER_OFFER)
    stands(net)
    assert net.sent() == ["addDPRequestV2", "announce"] and net.sent("bond") == []


# --------------------------------------------------------- the heartbeat

STANDING_OFFER = {7: dict(status=standing.AVAILABLE, resources=WORD, tip=0, templates=MASK)}


def test_a_heartbeat_goes_on_while_no_record_is_in_force_and_no_member_answers(tmp_path):
    net = Net(tmp_path, bond=BOND_PER_OFFER, record=False, offers=STANDING_OFFER)
    for slot in range(3):
        net.jump(SLOT)
        first_heartbeat(net, passes=400)
    assert net.sent() == [] and len(net.beat_slots()) == 3 and net.record_ticks >= 3


def test_a_heartbeat_whose_fee_stands_above_the_ceiling_goes_out_in_the_slots_last_minute(tmp_path):
    network = SimpleNamespace(name="local", eip1559=True, gas_price=0, gas_price_measure="wei",
                              max_fee_per_gas=10**9, max_priority_fee_per_gas=10**6, rpc_delay=0)
    net = Net(tmp_path, bond=BOND_PER_OFFER, offers=STANDING_OFFER, network=network)
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(10**7)}
    stands(net)
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(10**10)}
    net.jump(SLOT)
    slot = net.slot_of(net.chain.head + 1)
    end = (slot + 1) * SLOT
    # Up to the slot's last minute the fee stands above the ceiling: nothing
    # is mined, the heartbeat waits in the queue.
    while net.chain.time_of(net.chain.head + 1) < end - 60:
        net.chain.jumps.append((net.chain.head, 55))
        net.tick()
    assert slot not in net.beat_slots()
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(10**7)}
    for _ in range(5):
        net.tick()
    assert slot in net.beat_slots()


def test_a_cancel_out_behind_a_base_fee_that_rose_is_signed_again_and_a_start_asked_after_it_lands_after_it(tmp_path):
    """On an EIP-1559 network whose blocks take no transaction below their
    base fee: the cancel of a ban is signed at the base fee of its head, the
    next block's stands above it, and an order's start is asked of the queue
    after it, at the next nonce. The cancel is signed again at its nonce and
    mined, the start after it."""
    network = SimpleNamespace(name="local", eip1559=True, gas_price=0, gas_price_measure="wei",
                              max_fee_per_gas=10**12, max_priority_fee_per_gas=10**6, rpc_delay=0)
    net = Net(tmp_path, network=network)
    net.chain.fee_floor = True
    net.chain.replace_step = True
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(10**7)}
    stands(net)
    net.at("ban", until=net.chain.time_of(net.chain.head) + 2 * SLOT)
    net.clock.t += 61
    keys = []
    for _ in range(10):
        net.matching.read_sets()
        net.standing.tick(net.holding, idle=True, wallet_short=net.short)
        keys = [key for key in net.queue.sends if key.startswith("cancel:")]
        if keys:
            break
        net.queue.step()
        net.chain.mine()
        net.clock.t += sends.PASS_SECONDS + 1
    (key,) = keys
    net.queue.step()
    assert net.queue.status(key).state == sends.OUT
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(10**9)}
    net.chain.mine()
    assert "_cancelDPRequest" not in net.sent()
    pox = net.chain.contracts[POX.lower()]
    start = W3.eth.contract(address=pox.address, abi=[e for e in pox.abi if e.get("name") == "start"])
    call = start.functions.start(7, NODE, b"\x01")
    net.sender.want("start:7", call, "start", lambda block: any(
        t["name"] == "start" and t["status"] == 1 and t["block"] <= block for t in net.chain.mined))
    for _ in range(4):
        net.tick()
    sent = net.sent()
    assert "start" in sent and sent.index("_cancelDPRequest") < sent.index("start")
    assert len(net.queue.sends[key].versions) == 2
    assert net.queue.status("start:7").nonce == net.queue.status(key).nonce + 1


def test_a_wallet_under_its_minimum_holds_the_offer_and_its_heartbeat_goes_on(agent):
    hold_node(agent)


def hold_node(agent):
    """A bare handle whose hold list reads a wallet under its minimum, then
    at it; the handle."""
    import matching_node
    from test_matching_node import FakeChain
    node = object.__new__(agent.EtnyPoXNode)
    node._EtnyPoXNode__network = "bloxberg_testnet_pox20"
    node._EtnyPoXNode__address = NODE
    node._EtnyPoXNode__network_config = SimpleNamespace(eip1559=False, max_fee_per_gas=0, minimum_gas_at_start=10**17,
                                                        fee_ceiling_pause_percent=80)
    balance = {"wei": 10**16}
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(get_balance=lambda address: balance["wei"]))
    chain = FakeChain(NODE, slot_seconds=3600)
    node._EtnyPoXNode__matching = matching_node.MatchingNode(chain, NODE, matching_node.Settings(False, 0),
                                                             logging.getLogger("test"))
    node._EtnyPoXNode__runnable_trustedzones = lambda: {"etny-nodenithy-testnet-pox20"}
    node._EtnyPoXNode__without_tested_las = lambda: None
    assert node._EtnyPoXNode__matching_hold_reasons() == ["the wallet holds less than MINIMUM_GAS_AT_START"]
    balance["wei"] = 10**17
    assert node._EtnyPoXNode__matching_hold_reasons() == []
    return node


# ------------------------------------------------------------- the holds

def test_the_hold_list_names_the_registry_image_the_tested_las_the_store_and_the_environment(agent, monkeypatch):
    node = hold_node(agent)
    monkeypatch.setitem(agent.registry_image, "held", False)
    node._EtnyPoXNode__without_tested_las = lambda: "etny-nodenithy-testnet-pox20"
    node._EtnyPoXNode__tested_las_answer = (["etny-nodenithy-testnet-pox20"], "etny-nodenithy-testnet-pox20")
    monkeypatch.setitem(agent._tested_las_unanswered, "bloxberg_testnet_pox20", (3, 0.0))
    monkeypatch.setitem(agent._buckets_unprepared, "etny-nodenithy-testnet-pox20-v3", (None, 0.0, "clean-up"))
    monkeypatch.setattr(agent, "_environment_standing", ("etny-trustedzone", 0.0))
    monkeypatch.setattr(agent, "_store_users_unmade", ["a step", 0.0, 0])
    assert node._EtnyPoXNode__matching_hold_reasons() == [
        "docker holds no registry image", "docker holds no tested LAS of a trustedzone it runs",
        "docker gives no answer whether it holds the tested LASes of the trustedzones it runs",
        "the object store's bucket is not prepared", "the object store's users of the enclaves are not made",
        "the enclave environment is not prepared"]


def test_the_hold_of_a_node_without_a_tested_las_names_skip_integration_test_where_it_is_set(agent, monkeypatch):
    node = hold_node(agent)
    node._EtnyPoXNode__without_tested_las = lambda: "etny-nodenithy-testnet-pox20"
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    assert node._EtnyPoXNode__matching_hold_reasons() == [
        "docker holds no tested LAS of a trustedzone it runs; SKIP_INTEGRATION_TEST runs no test that would keep one"]


HOLD = ("the task slot is taken on another network",)


def test_with_claims_off_a_hold_pauses_nothing_and_the_offer_is_announced(tmp_path):
    net = Net(tmp_path)
    net.holding = HOLD
    stands(net)
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"] and net.sent("pause") == []


@pytest.mark.parametrize("holding", [HOLD, matching_rules.hold_reasons(False, False, False,
                                                                       tested_las_unanswered=True)],
                         ids=["the task slot elsewhere", "no answer of docker for the tested LASes"])
def test_with_claims_on_a_hold_pauses_the_open_period_and_cancels_an_offer_with_no_listing(tmp_path, caplog, holding):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, sets=[params(effectAt=0, claims=True)])
    stands(net)
    assert sum("serves its requests by claims" in m for m in caplog.messages) == 1
    assert len(holding) == 1
    net.holding = holding
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    # The pause, and then, no listing open, the AVAILABLE offer's cancel;
    # none is added while the hold stands.
    assert net.sent()[4:] == ["pause", "_cancelDPRequest"]
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == ["pause", "_cancelDPRequest"]
    assert any("No offer is added while the node holds it" in m for m in caplog.messages)
    # The hold ends: an offer added, and announced minPauseSeconds after the
    # pause.
    net.holding = ()
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[6:] == ["addDPRequestV2"]
    assert any("is announced once 3600 s have passed since the pause" in m for m in caplog.messages)
    net.jump(3600)
    stands(net)
    assert net.sent()[6:] == ["addDPRequestV2", "announce"]


def test_the_score_is_a_reason_under_claims_alone_and_an_accepted_handover_is_none(tmp_path):
    from test_matching_node import FakeChain
    import matching_node
    chain = FakeChain(NODE, slot_seconds=3600, parameter_sets=[params(claims=False)])
    chain.score, chain.minimum = 0, True
    node = matching_node.MatchingNode(chain, NODE, matching_node.Settings(True, 0), logging.getLogger("test"))
    node.read_sets()
    assert node.hold_reasons(False, 0, 0, 80) == []
    chain.sets = [params(claims=True)]
    node.read_sets()
    node.sets = list(chain.sets)
    assert node.hold_reasons(False, 0, 0, 80) == ["its score is below the runner's default minimum"]
    assert "handover" not in " ".join(standing_rules_reasons())


def standing_rules_reasons():
    return matching_rules.hold_reasons(True, True, True, True, True, True, True, True, True, True, True, True)


# ----------------------------------------------------------- the renewal

LOWER = standing.node_record.word_of({"cpu": 8, "memGB": 30, "storageGB": 37, "bandwidthMbps": 255, "enclaveGiB": 2,
                                      "epcUnits": 16, "gflops": 250})


def renewal_net(tmp_path, **changes):
    """A node standing, its record in force with 72 hours or less left."""
    net = Net(tmp_path, **changes)
    stands(net)
    net.at("record", expiresAt=net.chain.time_of(net.chain.head) + 3 * 86400 - 60)
    net.chain.mine()
    net.clock.t += standing.LOOK_SECONDS
    return net


def test_a_renewal_whose_word_covers_the_offer_is_set_record_alone(tmp_path):
    net = renewal_net(tmp_path)
    ticks = net.record_ticks
    net.run(5)
    assert net.record_ticks > ticks and net.renews[-1] is False
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]


def test_a_renewal_whose_word_does_not_cover_the_offer_cancels_sets_adds_and_announces_in_turn(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = renewal_net(tmp_path)
    net.stated = LOWER
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest"]
    assert any("does not cover offer 100, which is cancelled" in m for m in caplog.messages)
    # No add while the old version stands; the record step is asked to renew.
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest"] and net.renews[-1] is True
    # The members admit version 2 with the lower word: the offer is added
    # under it and announced.
    net.at("record", version=2, word=LOWER, digest=b"\x02" * 32, expiresAt=net.chain.time_of(net.chain.head) + 10**6)
    net.chain.mine()
    net.clock.t += standing.LOOK_SECONDS
    stands(net)
    assert net.sent()[4:] == ["_cancelDPRequest", "addDPRequestV2", "announce"]
    s = net.state(net.chain.head)
    assert s["offers"][101]["resources"] == LOWER


@pytest.mark.parametrize("busy", ["order", "test"])
def test_a_renewal_waits_for_the_order_and_the_test_and_a_booked_offer_is_renewed_after_its_order(tmp_path, busy,
                                                                                               caplog):
    caplog.set_level(logging.INFO)
    net = renewal_net(tmp_path)
    net.stated = LOWER
    if busy == "order":
        net.at("book", offer=100)
        net.chain.mine()
    else:
        net.busy = True
    ticks = net.record_ticks
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == [] and net.record_ticks == ticks
    assert any("waits until no order and no test runs" in m for m in caplog.messages)
    if busy == "order":
        net.at("free", offer=100)
        net.chain.mine()
    else:
        net.busy = False
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest"]


@pytest.mark.parametrize("covers", [True, False], ids=["its word covers the offer", "its word does not cover the offer"])
def test_a_renewal_is_made_while_the_tests_of_the_start_are_still_to_run(tmp_path, covers):
    """The renewal of the record waits for no test that is still to run: the
    record is set again where its word covers the offer, and the offer
    cancelled for it where it does not."""
    net = renewal_net(tmp_path)
    net.tests_pending = True
    if not covers:
        net.stated = LOWER
    ticks = net.record_ticks
    net.run(10)
    assert net.sent()[4:] == ([] if covers else ["_cancelDPRequest"])
    assert net.record_ticks > ticks


def test_an_offers_flag_is_replaced_while_the_tests_of_the_start_are_still_to_run():
    """The tests still to run hold back the replacement for the templates
    alone: not the one for the flag of reserved orders, nor the one for an
    announced hand-over that waits for the offer to state its GFLOPS."""
    import matching
    listed = reading(period=matching.Period(4, 1, 0, 0, 0, 7, 8, 32, 37, 255, 250, 2, MASK, 0, 0, 16))
    pending = HELD._replace(tests_pending=True)
    cancel = standing.Step("cancel", (7,))
    assert standing.decide(listed, pending._replace(templates=MASK | 1 << 5))[0] is None
    assert standing.decide(listed, HELD._replace(templates=MASK | 1 << 5))[0] == cancel
    assert standing.decide(listed, pending._replace(reserved=True))[0] == cancel
    assert standing.decide(listed, pending._replace(accepting=standing.Accepting(1, False)))[0] == cancel


def test_a_changed_template_replaces_the_offer_and_free_memory_or_disk_replaces_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    stands(net)
    # The word the node states drops (less free memory) outside the margin:
    # nothing.
    net.stated = LOWER
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == [] and net.renews == []
    # PoxMatching registers another bit of the node's trustedzone: the offer
    # is cancelled, added with the new templates and announced.
    net.template_bits[NAMES[0]] = 5
    net.clock.t += standing.TEMPLATES_READ_SECONDS
    stands(net)
    assert net.sent()[4:] == ["_cancelDPRequest", "addDPRequestV2", "announce"]
    assert net.state(net.chain.head)["offers"][101]["templates"] == 1 << 5


def test_a_changed_setting_renews_the_record_at_once(tmp_path):
    net = Net(tmp_path)
    stands(net)
    net.settings = (100, 0, 0)
    net.clock.t += standing.LOOK_SECONDS
    net.run(5)
    assert net.renews and net.renews[-1] is True
    # The word it states with the setting does not cover the offer: the
    # offer is cancelled first.
    net.stated = standing.node_record.word_of({"cpu": 8, "memGB": 32, "storageGB": 37, "bandwidthMbps": 100,
                                                "enclaveGiB": 2, "epcUnits": 16, "gflops": 250})
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest"]
    # A new version read in force ends the renewal: its settings are kept.
    net.at("record", version=2, word=net.stated, digest=b"\x03" * 32)
    net.chain.mine()
    net.clock.t += standing.LOOK_SECONDS
    stands(net)
    renews = len(net.renews)
    net.clock.t += standing.LOOK_SECONDS
    net.run(5)
    assert len(net.renews) == renews


# -------------------------------------------------------------- the leave

@pytest.fixture
def leaves(monkeypatch):
    """The leaves taken in this process: none before the test."""
    taken = set()
    monkeypatch.setattr(standing, "_leaving", taken)
    return taken


def leave(net):
    standing.write_request(standing.request_path(net.folder, standing.LEAVE), 1_800_000_000)
    net.clock.t += standing.LOOK_SECONDS


def test_a_leave_cancels_the_available_offer_and_answers_what_stays_posted(tmp_path, leaves, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    stands(net)
    leave(net)
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest"]
    assert standing.read_answer(standing.request_path(tmp_path, standing.LEAVE)) == {
        "leaving": True, "offer": {"id": 100, "status": standing.AVAILABLE}, "bond": BOND_PER_OFFER, "unbonding": 0}
    assert net.standing.leaving and any("its bond of 20000000000000000000 stays posted" in m
                                        for m in caplog.messages)
    # No new offer, no announce, no bond: nothing more is sent.
    net.at("draw", amount=BOND_PER_OFFER // 10)
    net.chain.mine()
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest"]


def test_a_leave_on_a_booked_offer_beats_until_the_order_ends_then_cancels_and_holds_over_the_daily_restart(
        tmp_path, leaves):
    net = Net(tmp_path)
    stands(net)
    net.at("book", offer=100)
    net.chain.mine()
    leave(net)
    net.run(10)
    assert net.sent()[4:] == []
    # Heartbeats go on while the order runs.
    beats = len(net.beat_slots())
    net.jump(SLOT)
    first_heartbeat(net, passes=400)
    assert len(net.beat_slots()) == beats + 1
    # The daily restart builds the handle again in the same process: the
    # leave holds; the order ends and the offer is cancelled.
    net.standing = net.new_standing()
    net.at("free", offer=100)
    net.chain.mine()
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.standing.leaving and net.sent()[4:] == ["_cancelDPRequest"]
    net.clock.t += standing.LOOK_SECONDS
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest"]


def test_a_leave_on_a_booked_offer_others_place_on_pauses_its_open_period(tmp_path, leaves):
    net = Net(tmp_path, sets=[params(effectAt=0, claims=True)])
    stands(net)
    net.at("book", offer=100)
    net.chain.mine()
    leave(net)
    net.run(10)
    assert net.sent()[4:] == ["pause"]


def order_tick(net):
    """One tick of an order's run as the standing gets it: its request tick
    (Standing.requests_tick, the heartbeat's minute), a pass of the queue,
    a block, a minute."""
    found = net.standing.requests_tick(lambda: net.holding)
    net.queue.step()
    net.chain.mine()
    net.clock.t += 60
    return found


def test_a_leave_asked_during_an_order_is_taken_in_the_orders_tick_within_its_wait(tmp_path, leaves):
    net = Net(tmp_path)
    stands(net)
    net.at("book", offer=100)
    net.chain.mine()
    # The order runs: the idle loop does not tick; the order's tick follows
    # the standing's send out to its end, and then, with no request, reads
    # nothing.
    ticked = [order_tick(net) for _ in range(4)]
    assert ticked[-2:] == [None, None]
    requests = len(net.chain.requests)
    assert net.standing.requests_tick(lambda: net.holding) is None and len(net.chain.requests) == requests
    path = standing.request_path(net.folder, standing.LEAVE)
    standing.write_request(path, 1_800_000_000)
    for _ in range(standing.ANSWER_SECONDS[standing.LEAVE] // 60):
        order_tick(net)
        if standing.read_answer(path) is not None:
            break
    assert standing.read_answer(path) == {"leaving": True, "offer": {"id": 100, "status": standing.BOOKED},
                                          "bond": BOND_PER_OFFER, "unbonding": 0}
    assert net.standing.leaving and net.sent()[4:] == []
    # Its request answered, the order's tick reads nothing again.
    assert order_tick(net) is None


def test_a_process_started_again_is_no_leave(tmp_path, leaves):
    net = Net(tmp_path)
    stands(net)
    leave(net)
    net.run(10)
    assert net.sent()[4:] == ["_cancelDPRequest"]
    # The process ends: the answered request is taken no second time.
    leaves.clear()
    net.restart()
    stands(net)
    assert not net.standing.leaving and net.sent()[4:] == ["_cancelDPRequest", "addDPRequestV2", "announce"]


def test_the_leave_command_writes_its_request_and_prints_the_answer(agent, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(agent, "CacheConfig", lambda network: SimpleNamespace(base_path=tmp_path / network))
    (tmp_path / "bloxberg_testnet_pox20").mkdir()
    asked = []

    def answered(path, seconds):
        asked.append((path, standing.read_request(path), seconds))
        return {"leaving": True, "offer": {"id": 7, "status": standing.BOOKED}, "bond": 25, "unbonding": 0}
    monkeypatch.setattr(agent.standing, "await_answer", answered)
    assert agent.operator_command(standing.LEAVE, ["--leave", "--network", "bloxberg_testnet_unsafe_pox20"]) == 0
    path = standing.request_path(tmp_path / "bloxberg_testnet_pox20", standing.LEAVE)
    assert asked[0][0] == path and asked[0][1] is not None and asked[0][2] == 180
    assert ("the node leaves bloxberg_testnet_pox20: it takes no order; offer 7 is cancelled after its order; its "
            "bond of 25 stays posted on the PoX; the leave holds until the agent ends") in capsys.readouterr().out
    assert agent.operator_command(standing.LEAVE, ["--leave", "--network", "mainnet"]) == 2
    monkeypatch.setattr(agent.standing, "await_answer", lambda path, seconds: None)
    assert agent.operator_command(standing.LEAVE, ["--leave", "--network", "bloxberg_testnet_pox20"]) == 2


def test_a_leave_is_a_reason_to_take_no_order(agent, leaves, tmp_path):
    node = hold_node(agent)
    node._EtnyPoXNode__standing = SimpleNamespace(leaving=True)
    assert node._EtnyPoXNode__matching_hold_reasons() == ["the node leaves this network"]


# ------------------------------------------------------------ the agent

@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node_standing", NODE_DIR / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("accept", [True, False])
def test_a_handle_binds_its_standing_with_its_broker_and_its_setting_of_reserved_orders(agent, tmp_path, caplog,
                                                                                         monkeypatch, accept):
    caplog.set_level(logging.INFO)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test-standing-agent")
    node._EtnyPoXNode__broker = SimpleNamespace(address="0x" + "b7" * 20)
    node._EtnyPoXNode__address = NODE
    node._EtnyPoXNode__etny = SimpleNamespace(address=POX)
    node._EtnyPoXNode__token = SimpleNamespace(address="0x" + "c6" * 20)
    node._EtnyPoXNode__pox_client = "client"
    node._EtnyPoXNode__sender = "sender"
    node._EtnyPoXNode__matching = "matching"
    node._EtnyPoXNode__record_step = None
    wallet = Web3.to_checksum_address("0x" + "d7" * 20)
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet_pox20", accept_reserved=accept,
                                                        contract_address=POX, tip_per_cu_hour_wei=25,
                                                        post_bond=not accept, tip_keep_percent=15,
                                                        withdraw_above_wei=7 * 10**18, logs_chunk_blocks=3000,
                                                        payout_address=wallet if accept else wallet.lower())
    node.cache_config = SimpleNamespace(standing_filepath=tmp_path / "standing.json", base_path=tmp_path)
    # The reader's quote(): (pricePerCuHourWei, tokenPerPol, avgGasPriceWei, ...).
    node._EtnyPoXNode__reader = SimpleNamespace(caller=lambda: SimpleNamespace(
        quote=lambda: (0, 3 * 10**18, 2_000_000, 0, 0, 0, 0, None)))
    node._EtnyPoXNode__gas_profile = gas_profile.GasProfile.load(tmp_path / "gas_profile.json", {"placement": 246589})
    # The void of the node's own hand-overs, whose records the standing keeps.
    node._EtnyPoXNode__own_handover = SimpleNamespace(file="the records of the node's own hand-overs")
    bound = node._EtnyPoXNode__bind_standing()
    assert bound.handover_file == "the records of the node's own hand-overs"
    assert bound.request_folder == str(tmp_path)
    assert bound._path(standing.LEAVE) == str(tmp_path / "leave.json")
    assert isinstance(bound, standing.Standing)
    assert bound.pox.address == POX and bound.client == "client" and bound.sender == "sender"
    assert bound.matching == "matching" and bound.file.path == str(tmp_path / "standing.json")
    assert bound.tip() == standing.TipFacts(25, 246589, 2_000_000, 3 * 10**18) and bound.keep_percent == 15
    assert bound.post_bond is (not accept)
    assert bound.broker is node._EtnyPoXNode__broker and bound.accept_reserved is accept
    assert bound._reserved() is accept and bound.withdraw_above == 7 * 10**18 and bound.logs_chunk == 3000
    assert not [m for m in caplog.messages if "ACCEPT_RESERVED" in m]
    assert bound.payout_wallet == (wallet if accept else None) and bound.broker_named == "0x" + "b7" * 20
    assert len([m for m in caplog.messages if m.startswith("BLOXBERG_TESTNET_POX20_PAYOUT_ADDRESS is no address of ")]
               ) == (0 if accept else 1)
    # The task slot alone is what runs: the tests of the handle's start that
    # are still to run are told beside it.
    running = {"on": None}
    monkeypatch.setattr(agent, "get_task_running_on", lambda: running["on"])
    for pending in (True, False):
        node._EtnyPoXNode__start_tests_pending = pending
        assert (bound.busy(), bound.tests_pending()) == (False, pending)
    running["on"] = "another network"
    assert bound.busy()


# ------------------------------------------------------------ the table

def reading(**changes):
    from collections import namedtuple
    from pox_client import Header
    Record = namedtuple("Record", "word expiresAt eventBlock version admitted reason digest offerIds")
    Offer = namedtuple("Offer", "node resources tipPerCuHourWei acceptsReservedOrders status templates")
    Bond = namedtuple("Bond", "amount unbonding withdrawableAt")
    Terms = namedtuple("Terms", "bondPerOffer noticeSeconds judgingSeconds unbondSeconds graceSeconds")
    Standing = namedtuple("Standing", "score beatAgeSlots bannedUntil")
    Orders = namedtuple("Orders", "liveOrders found lastOrderId")
    offers = changes.pop("offers", ((7, Offer(NODE, WORD, 0, False, standing.AVAILABLE, MASK)),))
    base = dict(head=Header(2000, 1_800_010_000), params=params(effectAt=0, claims=False),
                record=Record(WORD, 1_800_010_000 + 10**6, 0, 1, True, 0, DIGEST, [i for i, _ in offers]),
                offers=offers, bond=Bond(BOND_PER_OFFER, 0, 0), terms=Terms(BOND_PER_OFFER, 0, 0, 0, 0), ledger=0,
                allowance=None, tokens=None, standing=Standing(5000, 0, 0), period=None,
                orders=Orders(0, False, 0), paid=None)
    base.update(changes)
    return standing.Reading(**base)


HELD = standing.Held(7, None, MASK, standing.TipFacts(0, 0, 0, 0), (), True, ())


def test_decide_gives_one_step_in_the_order_of_the_table():
    assert standing.decide(reading(), HELD)[0] == standing.Step("announce", (7, MASK))
    bare = reading(bond=reading().bond._replace(amount=0), allowance=0, tokens=10**21)
    assert standing.decide(bare, HELD)[0] == standing.Step("approve", (BOND_PER_OFFER,))
    assert standing.decide(bare._replace(allowance=BOND_PER_OFFER), HELD)[0] == standing.Step("bond",
                                                                                                (BOND_PER_OFFER,))
    expired = reading().record._replace(expiresAt=1)
    assert standing.decide(reading(record=expired), HELD)[0] == standing.Step("record", ())
    banned = reading(standing=reading().standing._replace(bannedUntil=1_900_000_000))
    assert standing.decide(banned, HELD)[0] == standing.Step("cancel", (7,))
    none = reading(offers=(), record=reading().record._replace(offerIds=[]))
    resources = standing.offer_resources(WORD)
    assert standing.decide(none, HELD._replace(offer=None))[0] == standing.Step("add", (resources, 0, MASK, False))
    # A hold pauses nothing where only the node places; under claims it
    # cancels the offer with no listing open, and pauses an open period. A
    # cancel of the validators under the same record and templates adds
    # nothing.
    holding = HELD._replace(holding=("x",))
    assert standing.decide(reading(), holding)[0] == standing.Step("announce", (7, MASK))
    claims = reading(params=params(effectAt=0, claims=True))
    assert standing.decide(claims, holding)[0] == standing.Step("cancel", (7,))
    import matching
    period = matching.Period(4, 1, 0, 0, 0, 7, 8, 32, 37, 255, 250, 2, MASK, 0, 0, 16)
    assert standing.decide(claims._replace(period=period), holding)[0] == standing.Step("pause", (4,))
    refused = HELD._replace(offer=None, refused=(1, DIGEST.hex(), MASK))
    step, lines = standing.decide(none, refused)
    assert step is None and "validators cancelled" in lines[-1].text
    # Under a hold an add is held back where it would carry the flag of
    # reserved orders, and made where only the node places.
    step, lines = standing.decide(none, holding._replace(offer=None, reserved=True))
    assert step is None and lines[-1].text == "No offer is added while the node holds it: x"
    assert standing.decide(none, holding._replace(offer=None))[0] == standing.Step("add", (resources, 0, MASK, False))


# ------------------------------------------------------------ the tip

# The reader's average gas price on bloxberg and a token rate of one, and
# the GFLOPS of WORD.
GAS_PRICE = 2_000_000
RATE = 10**18
GFLOPS = 250


def test_the_tip_is_the_operators_without_a_placement_receipt_and_carries_the_placements_gas_with_one(tmp_path):
    profile = gas_profile.GasProfile.load(tmp_path / "gas_profile.json", {})
    facts = standing.TipFacts(25, profile.gas(), GAS_PRICE, RATE)
    assert profile.gas() == 0 and standing.offer_tip(facts, GFLOPS) == 25
    assert profile.record("placement", {"status": 1, "gasUsed": 246589})
    facts = standing.TipFacts(25, profile.gas(), GAS_PRICE, RATE)
    # 246,589 gas at 2,000,000 wei over one CU-hour of 2.5 CU, rounded up.
    assert standing.offer_tip(facts, GFLOPS) == 25 + -(-246589 * GAS_PRICE * 100 // GFLOPS)
    assert standing.offer_tip(facts._replace(token_per_pol=3 * RATE), 300) == 25 + 246589 * GAS_PRICE * 3 // 3
    assert standing.offer_tip(facts, 0) == standing.offer_tip(facts, 100)
    assert standing.offer_tip(standing.TipFacts(standing.TIP_MAX, 1, 1, 1), 1) == standing.TIP_MAX
    assert standing.tip_moved(100, 110, 10) is False and standing.tip_moved(100, 111, 10) is True
    assert standing.tip_moved(100, 89, 10) is True and standing.tip_moved(0, 1, 10) is True


def tip_net(tmp_path, configured=10**9):
    """A node standing with its offer 100 announced at the operator's tip
    `configured`, no placement receipt held."""
    net = Net(tmp_path)
    net.tip_facts = standing.TipFacts(configured, 0, GAS_PRICE, RATE)
    stands(net)
    assert net.sent() == ["approve", "bond", "addDPRequestV2", "announce"]
    assert net.state(net.chain.head)["offers"][100]["tip"] == configured
    return net


def look(net, passes=60):
    net.clock.t += standing.LOOK_SECONDS
    net.run(passes)


def test_a_tip_moved_beyond_the_keep_percent_is_set_then_announced_and_once_a_slot(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = tip_net(tmp_path)
    # Within TIP_KEEP_PERCENT of the offer's tip nothing is sent.
    net.tip_facts = net.tip_facts._replace(configured=10**9 + 10**8)
    look(net)
    assert net.sent()[4:] == []
    # The first receipt of a placement moves it: setOfferTip, which ends the
    # listing, then the announce.
    net.tip_facts = standing.TipFacts(10**9, 246589, GAS_PRICE, RATE)
    tip = standing.offer_tip(net.tip_facts, GFLOPS)
    look(net)
    assert net.sent()[4:] == ["setOfferTip", "announce"]
    s = net.state(net.chain.head)
    assert s["offers"][100]["tip"] == tip and s["period"]["to"] == 0
    assert standing.StandingFile(tmp_path / "standing.json", POX).state["tips"] == 1
    # A second change in the same slot waits for the next one.
    net.tip_facts = net.tip_facts._replace(gas=2 * 246589)
    look(net)
    assert net.sent()[4:] == ["setOfferTip", "announce"]
    assert any("keeps its tip" in m and "until the next slot" in m for m in caplog.messages)
    net.jump(SLOT)
    look(net, passes=200)
    assert net.sent(name="setOfferTip") == ["setOfferTip", "setOfferTip"]
    assert net.state(net.chain.head)["offers"][100]["tip"] == standing.offer_tip(net.tip_facts, GFLOPS)
    assert net.sent()[-1] == "announce" and len(net.handed("setOfferTip")) == 2


def test_a_booked_offer_keeps_its_tip_until_its_order_ends(tmp_path):
    net = tip_net(tmp_path)
    net.at("book", offer=100)
    net.chain.mine()
    net.tip_facts = standing.TipFacts(10**9, 246589, GAS_PRICE, RATE)
    look(net)
    assert net.sent(name="setOfferTip") == []
    net.at("free", offer=100)
    net.chain.mine()
    look(net)
    assert net.sent(name="setOfferTip") == ["setOfferTip"]


def test_a_tip_that_is_not_read_sends_nothing_and_the_standing_waits(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = tip_net(tmp_path)

    def unread():
        raise ConnectionError("the reader gave no answer")
    net.standing.tip = unread
    look(net)
    assert net.sent()[4:] == [] and any("The standing waits: a read failed" in m for m in caplog.messages)


def test_an_offer_states_the_words_fields_each_of_the_four_at_most_255():
    word = standing.node_record.word_of({"cpu": 300, "memGB": 512, "storageGB": 1000, "bandwidthMbps": 1000,
                                         "enclaveGiB": 64, "epcUnits": 300, "gflops": 70000})
    assert standing.offer_resources(word) == {"cpu": 255, "memGB": 255, "storageGB": 255, "bandwidthMbps": 255,
                                              "enclaveGiB": 64, "epcUnits": 300, "gflops": 70000}
    zero = standing.node_record.word_of({"cpu": 8, "memGB": 0, "storageGB": 1, "bandwidthMbps": 1})
    none = reading(offers=(), record=reading().record._replace(offerIds=[], word=zero))
    step, lines = standing.decide(none, HELD._replace(offer=None))
    assert step is None and "states 0 for memGB" in lines[-1].text
