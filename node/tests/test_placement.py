"""placement.Placement's pass on the chain stand-in (placement_net.Net): a
request another node took and then rejected is taken up again once an
OrderRejected log names it; every refusal text of the placement
(_checkPlacement's and _matchPrice's at SPEC_COMMIT, PoxMatching's
PlacementRefused) gives its kind, decided by the request's own status
first; the requests out for good stand in placement.json across a restart,
read no more, until the age limit; the walk ends at the first request past
the age limit; a set with claims places nothing; each step of the check of
a request refusing alone (pinned, trustedzone, strings, suite, cover,
registry, reserved, price) gives its kind and reads nothing after it,
the steps in their order; a bid too low is taken up once raised; and the
agent binds the placement, answers the trustedzone and ticks it in its idle
loop."""
import importlib.util
import logging
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_utils import keccak
from web3 import Web3

import placement
from chain_stand_in import CustomError, Revert
from constants import RPC_REPLICA_LAG_BLOCKS
from litvm_spec import litvm_checkout, not_held, shown_at
from placement_net import CODE, COMPOSE, DAY, INPUT, NODE, OFFER, OTHER, POX, REGISTRY, RESOURCES, STRINGS, TREE, Net
from test_matching_node import params

NODE_DIR = Path(__file__).resolve().parents[1]


def kind_of(net, request_id):
    """The kind the placement keeps of a request: OUT, UNCOVERED, BOOKED, or
    None for one judged again at the next pass."""
    p = net.placement
    if request_id in p.file.out:
        return placement.OUT
    if request_id in p.uncovered:
        return placement.UNCOVERED
    if request_id in p.booked:
        return placement.BOOKED
    return None


def reads(net, name, *args):
    """The eth_calls of the PoX's `name` with `args` the RPC was asked."""
    entry = next(e for e in net.chain.contracts[POX.lower()].abi if e.get("type") == "function"
                 and e["name"] == name)
    selector = "0x" + keccak(text=f"{name}({','.join(i['type'] for i in entry['inputs'])})")[:4].hex()
    arguments = "".join("%064x" % a for a in args)
    return [p for method, p in net.chain.requests if method == "eth_call"
            and p[0]["data"].startswith(selector + arguments)]


def taken(net, passes=1, holding=()):
    """The requests the passes took up, each once, in order (passes alone,
    which place nothing)."""
    found = []
    for result in net.passes(passes, holding):
        for request_id in (result.taken if result is not None else []):
            if request_id not in found:
                found.append(request_id)
    return found


def test_a_request_another_node_took_and_then_rejected_is_taken_up(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    request_id = net.add()
    order = net.at("place", request=request_id, node=OTHER)
    net.chain.mine()
    assert taken(net) == [] and kind_of(net, request_id) == placement.BOOKED
    # BOOKED: no stamp of it is read until an OrderRejected log names it.
    stamps = len(reads(net, "getDORequestStamp", request_id))
    assert taken(net, 3) == [] and len(reads(net, "getDORequestStamp", request_id)) == stamps
    net.at("reject", order=order)
    # The logs are read up to RPC_REPLICA_LAG_BLOCKS below the pass's block.
    assert taken(net, RPC_REPLICA_LAG_BLOCKS - 1) == []
    assert taken(net, 3) == [request_id]
    assert any(f"DO request {request_id}: taken up" in m for m in caplog.messages)


# The kinds of an AVAILABLE request's refusals: every text of _checkPlacement
# and _matchPrice and PoxMatching's PlacementRefused codes.
REFUSALS = {
    "request escrowed by another implementation": None,
    "status must be available": None,
    "record not admitted": None,
    "node address invalid": placement.OUT,
    "node has a live order": None,
    "invalid downer or dproc": None,
    **{text: placement.UNCOVERED for text in RESOURCES},
    "offer does not accept reserved orders": None,
    "node above maxGflops": placement.UNCOVERED,
    "bid price too low": None,
    "escrow does not cover the order": None,
}
PLACEMENT_REFUSED = {1: None, 2: None, 7: None}


def contract_texts(source, first, after):
    """The refusal texts of `require` in `source` between `function first`
    and `function after`."""
    body = source[source.index(f"function {first}("):source.index(f"function {after}(")]
    return re.findall(r'"([^"]+)"\)', body)


def test_the_table_holds_every_refusal_text_of_the_placement_at_the_spec_commit():
    checkout = litvm_checkout()
    if checkout is None:
        pytest.skip(not_held())
    pox = shown_at(checkout, "Ethernity20.sol")
    nodes = shown_at(checkout, "PoxMatchingNodes.sol")
    if pox is None or nodes is None:
        pytest.skip(not_held())
    pox, nodes = pox.decode(), nodes.decode()
    texts = contract_texts(pox, "_checkPlacement", "_parseAddress") + contract_texts(pox, "_matchPrice",
                                                                                     "_recordOrder")
    assert set(texts) == set(REFUSALS)
    codes = {name: int(value) for name, value in re.findall(r"uint8 internal constant (PLACE_\w+) = (\d+);", nodes)}
    hook = nodes[nodes.index("function onOrderPlaced("):nodes.index("function _claimsFlag(")]
    assert {codes[name] for name in re.findall(r"PlacementRefused\(orderId, (PLACE_\w+)\)", hook)} == \
        set(PLACEMENT_REFUSED)
    assert {text for text, kind in REFUSALS.items() if kind is not None} == set(placement.REFUSAL_KINDS)
    assert all(placement.REFUSAL_KINDS[text] == kind for text, kind in REFUSALS.items() if kind is not None)


@pytest.mark.parametrize("answer, kind", [(Revert(text), kind) for text, kind in REFUSALS.items()]
                         + [(CustomError("PlacementRefused", 0, code), kind) for code, kind in PLACEMENT_REFUSED.items()]
                         + [(Revert(None), None)],
                         ids=list(REFUSALS) + [f"PlacementRefused {c}" for c in PLACEMENT_REFUSED] + ["no reason"])
def test_each_refusal_of_an_available_request_gives_its_kind(tmp_path, caplog, answer, kind):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    request_id = net.add()
    net.chain.mine()
    net.forced = answer
    assert taken(net) == []
    assert kind_of(net, request_id) == kind
    said = {None: placement.NOT_NOW}.get(kind, kind)
    assert any(m.startswith(f"DO request {request_id}: {said}: the PoX refuses its placement on offer {OFFER}")
               for m in caplog.messages)
    # Not now: judged again at the next pass, and taken up once the PoX
    # takes it.
    net.forced = None
    assert taken(net) == ([request_id] if kind is None else [])


@pytest.mark.parametrize("status, kind", [(placement.CANCELED, placement.OUT), (placement.BOOKED, placement.BOOKED)])
def test_the_requests_own_status_decides_before_the_text(tmp_path, status, kind):
    net = Net(tmp_path)
    request_id = net.add()
    if status == placement.CANCELED:
        net.at("cancel", request=request_id)
    else:
        net.at("place", request=request_id, node=OTHER)
    net.chain.mine()
    # The status read at the pass's block decides, whatever the text.
    for text in ("status must be available", "request escrowed by another implementation", "bid price too low"):
        net.forced = Revert(text)
        assert refusal_of(net, request_id, text) == kind
    assert taken(net) == [] and kind_of(net, request_id) == kind
    assert reads(net, "_placeOrder", request_id, OFFER) == []


def refusal_of(net, request_id, text):
    """The kind refusal_kind gives the request's status at the head for
    `text`."""
    stamp = net.placement.client.view("getDORequestStamp", request_id, block=net.chain.head)
    return placement.refusal_kind(text, stamp.status)


def test_status_must_be_available_of_the_nodes_own_offer_is_not_now(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, offer_status=placement.BOOKED)
    request_id = net.add()
    net.chain.mine()
    assert taken(net, 2) == [] and kind_of(net, request_id) is None
    assert any(f"DO request {request_id}: not now: the PoX refuses its placement on offer {OFFER} (status must be "
               f"available)" in m for m in caplog.messages)


def test_a_cancelled_request_and_one_pinned_to_another_node_are_out_for_good(tmp_path):
    net = Net(tmp_path)
    cancelled = net.add()
    pinned = net.add(pinned=OTHER)
    net.at("cancel", request=cancelled)
    net.chain.mine()
    assert taken(net) == []
    assert kind_of(net, cancelled) == placement.OUT and kind_of(net, pinned) == placement.OUT
    assert net.placement.file.out[cancelled][1] == "it is cancelled"
    assert net.placement.file.out[pinned][1] == f"it is pinned to node {Web3.to_checksum_address(OTHER)}"


def test_a_request_refused_for_its_strings_is_out_for_good(tmp_path):
    net = Net(tmp_path)
    request_id = net.add(strings=("v3:orders", "v3:code", "v4:input", ""))
    net.chain.mine()
    assert taken(net) == [] and kind_of(net, request_id) == placement.OUT
    assert net.placement.file.out[request_id][1].startswith("its image metadata (metadata1)")
    assert reads(net, "_placeOrder", request_id, OFFER) == []


@pytest.mark.parametrize("name", ["metadata1", "metadata2", "metadata3", "metadata4"])
def test_a_request_whose_strings_are_no_text_is_out_for_good_and_the_pass_judges_the_others(tmp_path, caplog, name):
    """Three requests, the middle one's log holding a byte of no encoding:
    the newest is placed on, the oldest is taken up by the same pass, and
    the middle one is read no more."""
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    at = int(name[-1]) - 1
    oldest = net.add()
    middle = net.add(strings=STRINGS[:at] + (STRINGS[at].encode() + b"\xff",) + STRINGS[at + 1:])
    newest = net.add()
    net.chain.mine()
    found = net.tick()
    assert found.taken == [newest, oldest]
    assert kind_of(net, middle) == placement.OUT
    assert net.placement.file.out[middle][1] == f"its {name} is no UTF-8 text"
    net.tick()
    (placed,) = [t for t in net.chain.mined if t["name"] == "_placeOrder"]
    assert net._call_of(placed)[1][0] == newest
    stamps = len(reads(net, "getDORequestStamp", middle))
    net.passes(2)
    assert len(reads(net, "getDORequestStamp", middle)) == stamps
    assert caplog.messages.count(f"DO request {middle}: out for good: its {name} is no UTF-8 text") == 1
    assert not any("a read gave no answer" in message for message in caplog.messages)


def test_a_restart_keeps_the_requests_out_for_good_and_reads_them_no_more_until_the_age_limit(tmp_path):
    net = Net(tmp_path)
    pinned = net.add(pinned=OTHER)
    available = net.add()
    net.chain.mine()
    assert taken(net) == [available] and kind_of(net, pinned) == placement.OUT
    net.restart()
    stamps = len(reads(net, "getDORequestStamp", pinned))
    assert taken(net) == [available]
    assert len(reads(net, "getDORequestStamp", pinned)) == stamps and kind_of(net, pinned) == placement.OUT
    # Past the age limit the file forgets it and the walk ends before it.
    net.jump(DAY + 60)
    net.chain.mine()
    assert taken(net) == []
    assert net.placement.file.out == {} and placement.PlacementFile(tmp_path / "placement.json", POX).out == {}


def test_the_walk_ends_at_the_first_request_past_the_age_limit(tmp_path):
    net = Net(tmp_path)
    old = net.add()
    net.chain.mine()
    net.jump(DAY - 30)
    newer = net.add()
    net.chain.mine()
    assert taken(net) == [newer, old]
    net.jump(60)
    net.chain.mine()
    before = len(reads(net, "getDORequestStamp", old))
    assert taken(net) == [newer]
    # The request past the limit is read once, and the walk ends there.
    assert len(reads(net, "getDORequestStamp", old)) == before + 1


def test_a_set_with_claims_and_a_reason_to_take_no_order_place_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, params=params(claims=True))
    request_id = net.add()
    net.chain.mine()
    assert taken(net, 2) == [] and reads(net, "_placeOrder", request_id, OFFER) == []
    assert any("serves its requests by claims: the node places no order" in m for m in caplog.messages)
    net.params = params(claims=False)
    assert taken(net, 1, holding=("the wallet holds less than MINIMUM_GAS_AT_START",)) == []
    assert reads(net, "_placeOrder", request_id, OFFER) == []
    assert taken(net) == [request_id]


def test_with_no_offer_kept_the_pass_reads_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    net.add()
    net.chain.mine()
    net.offer = None
    asked = len(net.chain.requests)
    assert taken(net, 2) == [] and len(net.chain.requests) == asked
    assert sum(m == "No placement: the node keeps no offer" for m in caplog.messages) == 1


# ------------------------------------------------- the check of a request

def registry_reads(net):
    return [p for method, p in net.chain.requests if method == "eth_call"
            and str(p[0].get("to", "")).lower() == REGISTRY.lower()]


OTHER_TRUSTEDZONE = (placement.OUT, "its trustedzone (metadata1 field 2) 'another' is not a trustedzone of this "
                                    "network")
UNTESTED = (placement.NOT_NOW, "etny-nodenithy-testnet-pox20 needs dcap and no dcap integration test passed on this "
                               "platform")
# Each step refusing alone: (the request's fields, the net's change, the
# kind, the start of why, whether the registry is read).
STEPS = {
    "pinned to another node": (dict(pinned=OTHER), None, placement.OUT, "it is pinned to node", False),
    "a trustedzone of another network": ({}, ("trustedzone", OTHER_TRUSTEDZONE), placement.OUT,
                                         OTHER_TRUSTEDZONE[1], False),
    "a trustedzone whose test has not passed": ({}, ("trustedzone", UNTESTED), placement.NOT_NOW, UNTESTED[1], False),
    "strings": (dict(strings=(STRINGS[0], "v3", STRINGS[2], "")), None, placement.OUT,
                "its code metadata (metadata2) has no field 1", False),
    "suite 3": (dict(strings=(STRINGS[0], STRINGS[1], f"v5:{INPUT}", "")), None, placement.OUT,
                "its input metadata (metadata3) names suite 3, not suite 2", False),
    "suite 1": (dict(strings=(STRINGS[0], STRINGS[1], f"v3:{INPUT}", "")), None, placement.OUT,
                "its input metadata (metadata3) names suite 1, not suite 2", False),
    "cores": (dict(cpu=9), None, placement.UNCOVERED, f"offer {OFFER} does not cover it", False),
    "GFLOPS asked": (dict(max_gflops=300 << 16), None, placement.UNCOVERED, f"offer {OFFER} does not cover it", False),
    "ceiling": (dict(max_gflops=200), None, placement.UNCOVERED, f"offer {OFFER} does not cover it", False),
    "enclave memory": (dict(mem=20), None, placement.UNCOVERED, f"offer {OFFER} does not cover it", False),
    "EPC": (dict(epc=17), None, placement.UNCOVERED, f"offer {OFFER} does not cover it", False),
    "an unregistered image": ({}, ("images", {}), placement.NOT_NOW,
                              "its image tree (metadata1 field 1) is not registered with a certificate", True),
    "no certificate": ({}, ("images", {TREE: dict(certPublicKey="", dockerComposeHash=COMPOSE)}), placement.NOT_NOW,
                       "its image tree (metadata1 field 1) is not registered with a certificate", True),
    "another compose than the registry's": ({}, ("images", {TREE: dict(certPublicKey="c", dockerComposeHash=CODE)}),
                                            placement.OUT, "the image registry names another compose", True),
    "reserved": (dict(reserved=True), None, placement.NOT_NOW, "it is reserved", True),
    "a bid too low": (dict(bid=10**10), None, placement.NOT_NOW,
                      f"the PoX refuses its placement on offer {OFFER} (bid price too low)", True),
}


@pytest.mark.parametrize("step", list(STEPS))
def test_each_step_of_the_check_refusing_alone_gives_its_kind_and_reads_nothing_after_it(tmp_path, caplog, step):
    caplog.set_level(logging.INFO)
    fields, change, kind, why, registry = STEPS[step]
    net = Net(tmp_path)
    if change is not None:
        setattr(net, change[0], (lambda m, answer=change[1]: answer) if change[0] == "trustedzone" else change[1])
    request_id = net.add(**fields)
    net.chain.mine()
    assert taken(net) == []
    assert kind_of(net, request_id) == {placement.NOT_NOW: None}.get(kind, kind)
    said = [m for m in caplog.messages if m.startswith(f"DO request {request_id}: {kind}: ")]
    assert said and said[-1].split(": ", 2)[2].startswith(why), caplog.messages
    assert bool(registry_reads(net)) == registry
    if step != "a bid too low":
        assert reads(net, "_placeOrder", request_id, OFFER) == []


def test_the_steps_are_taken_in_their_order(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    net.images = {}
    first = net.add(pinned=OTHER, strings=("v3:orders", "v3", "v4", ""))
    second = net.add(strings=(STRINGS[0], STRINGS[1], f"v5:{INPUT}", ""), cpu=9)
    third = net.add(cpu=9, relays=2)
    net.chain.mine()
    assert taken(net) == []
    assert net.placement.file.out[first][1].startswith("it is pinned to node")
    assert net.placement.file.out[second][1] == "its input metadata (metadata3) names suite 3, not suite 2"
    assert kind_of(net, third) == placement.UNCOVERED and registry_reads(net) == []


def test_a_bid_too_low_is_taken_up_once_it_is_raised(tmp_path):
    net = Net(tmp_path)
    request_id = net.add(bid=10**10)
    net.chain.mine()
    assert taken(net, 2) == [] and kind_of(net, request_id) is None
    net.at("bid", request=request_id, bid=10**12)
    assert taken(net, 2) == [request_id]


def test_an_offer_the_node_keeps_anew_judges_the_uncovered_requests_again(tmp_path):
    net = Net(tmp_path)
    request_id = net.add(cpu=9)
    net.chain.mine()
    assert taken(net) == [] and kind_of(net, request_id) == placement.UNCOVERED
    stamps = len(reads(net, "getDORequestStamp", request_id))
    assert taken(net) == [] and len(reads(net, "getDORequestStamp", request_id)) == stamps
    net.offer = net.offer._replace(dp_request_id=OFFER + 1)
    taken(net)
    assert len(reads(net, "getDORequestStamp", request_id)) == stamps + 1


# ------------------------------------------------------------- the agent

@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE_DIR / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OnePass(threading.Event):
    def wait(self, timeout=None):
        self.set()
        return True


def test_the_agent_binds_the_placement_and_its_idle_loop_ticks_it_with_the_reasons(agent, tmp_path, monkeypatch,
                                                                                    caplog):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test-placement-agent")
    node._EtnyPoXNode__address = NODE
    node._EtnyPoXNode__pox_client = "client"
    node._EtnyPoXNode__sender = "sender"
    node._EtnyPoXNode__etny = SimpleNamespace(address=POX)
    node._EtnyPoXNode__network_config = SimpleNamespace(contract_address=POX, do_request_max_age_seconds=DAY,
                                                        logs_chunk_blocks=3000, block_time=5)
    node._EtnyPoXNode__standing = SimpleNamespace(offer="the offer", announcing=None, pause_held=False,
                                                  tick=lambda holding: None)
    node._EtnyPoXNode__matching = SimpleNamespace(params=lambda t: "set", read_sets=lambda: None,
                                                  heartbeat_tick=lambda offer, holding: None)
    node.cache_config = SimpleNamespace(placement_filepath=tmp_path / "placement.json", base_path=tmp_path)
    node._EtnyPoXNode__image_registry = "registry"
    node._EtnyPoXNode__network = "bloxberg_testnet_pox20"
    node._EtnyPoXNode__trustedzones = {"a trustedzone": "dcap", "another": "sgx"}
    looked = []
    node._EtnyPoXNode__certified_builds = SimpleNamespace(look=looked.append)
    bound =node._EtnyPoXNode__bind_placement()
    assert bound.images is placement.images_of("bloxberg_testnet_pox20", node.logger)
    assert bound.images.tree_held.__name__ == "__placement_tree_held"
    # The certified builds of each of the network's trustedzones are looked at
    # from the handle's start.
    assert bound.images.builds is node._EtnyPoXNode__certified_builds
    thread = bound.images.thread
    if thread is not None:
        thread.join(10)
    assert looked == ["a trustedzone", "another"]
    assert bound.challenges is placement.challenges_of("bloxberg_testnet_pox20", node.logger)
    assert (bound.challenges.fetch.__name__, bound.challenges.read.__name__) == ("__placement_fetch_challenge",
                                                                                 "__placement_challenge")
    assert isinstance(bound, placement.Placement)
    assert bound.node == NODE.lower() and bound.client == "client" and bound.sender == "sender"
    assert bound.pox.address == POX and bound.file.path == str(tmp_path / "placement.json") and bound.file.pox == POX
    assert bound.max_age == DAY and bound.logs_chunk == 3000 and bound.registry == "registry"
    assert bound.offer() == "the offer" and bound.params(5) == "set"
    # The trustedzone: of this network with no passed test not now, of
    # another network or not v3 out for good.
    node._EtnyPoXNode__trustedzones = {"etny-nodenithy-testnet-pox20": "dcap"}
    node._EtnyPoXNode__integration_images = []
    node._EtnyPoXNode__runnable_trustedzones = lambda: set()
    tested = bound.trustedzone("v3:tree:etny-nodenithy-testnet-pox20:compose:challenge:cert")
    assert tested == (placement.NOT_NOW, "etny-nodenithy-testnet-pox20 needs dcap and no dcap integration test "
                                         "passed on this platform")
    assert bound.trustedzone("v3:tree:another:compose:challenge:cert")[0] == placement.OUT
    assert bound.trustedzone("v2:tree") == (placement.OUT, "its image metadata is not v3")
    node._EtnyPoXNode__runnable_trustedzones = lambda: {"etny-nodenithy-testnet-pox20"}
    assert bound.trustedzone("v3:tree:etny-nodenithy-testnet-pox20:compose:challenge:cert") is None
    ticks = []

    class Ticked:
        def tick(self, holding):
            ticks.append(holding)
            raise RuntimeError("no answer")
    node._EtnyPoXNode__placement = Ticked()
    node._EtnyPoXNode__matching_hold_reasons = lambda: ["a reason"]
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__trustedzones = {}
    node._EtnyPoXNode__unsafe_only_stop_logged = False
    node._EtnyPoXNode__maybe_clear_ipfs_cache = lambda: None
    node._EtnyPoXNode__maybe_sync_ipfs_peers = lambda: None
    node._EtnyPoXNode__start_tests_pending = False
    node._EtnyPoXNode__maybe_retry_integration_tests = lambda: None
    node._EtnyPoXNode__network = "bloxberg_testnet_pox20"
    node.storage = SimpleNamespace(connect=lambda attempts: True, api_up=False)
    monkeypatch.setattr(agent, "stop_of", lambda name: OnePass())
    caplog.set_level(logging.WARNING)
    node.resume_processing()
    assert ticks == [["a reason"]]
    assert "The placement: the pass failed (no answer); next pass" in caplog.messages
