"""The image trees that stand for requests the node has not placed on
(placement.Images._room, passed; placement.IMAGE_TREES_UNPLACED_MAX) and the
free disk they are fetched under: no tree is fetched while the free disk of
the network's folder, of `/` or of docker's own data directory is under
ESR_MIN_FREE_STORAGE_GB, a collection
of Kubo's asked, but for the image of an order the node holds; Kubo's
collection is held off while a tree is fetched; a request
names its tree and has it fetched only at a pass whose eth_call takes its
placement (placement.Placement._judge); with five
standing a sixth is fetched only once one that no such request
names has left, the oldest first, its directory removed, unpinned and out of
the pin cache; a tree kept off for the certified build it holds is named by
none (Images.kept_off), and one whose certified build is not known, whose
build's compose is not held or whose images' last pull ended at its bound
leaves once each is named, asked for again no sooner than
certified_builds.BUILD_AGAIN_SECONDS later; while each of the five is named
and lacks none of these none is fetched and none removed, said once; the image of a hand-over the node may accept is fetched
next whatever stands and leaves for none (Images.state's `ahead`). Not
counted: the latest trustedzone images, the tree of a
test that runs, those of the placement in flight and of the order held, of a
hand-over the node may accept, of a
standing acceptance and of a reservation followed. On placement_net's passes
with test_placement_images' store, and on the agent's own hooks."""
import logging
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import certified_builds
import placement
import pox_client
import swift_stream_service
import utils
from placement_net import COMPOSE as TREE_COMPOSE, STRINGS, TRUSTEDZONE, Net
from test_ipfs_bounds import collecting_storage
from test_order_run import agent
from test_placement import kind_of, taken
from test_placement_images import Clock, Store, images_on, settled
from test_probe_run import FETCHES, probe, run_node
from test_tests_give_way import IMAGE, giving_node
from test_tests_give_way import TREE as TEST_TREE

LOG = logging.getLogger("test-image-trees-bound")
TREES = [utils.unixfs_cid(b"image tree %d" % n) for n in range(7)]
SHORT = "the disk holds less than 10 GB free (ESR_MIN_FREE_STORAGE_GB)"


def strings_of(tree):
    fields = STRINGS[0].split(":")
    fields[1] = tree
    return (":".join(fields),) + STRINGS[1:]


class Trees:
    """The node's passes over requests of one tree each, its images over a
    Store: `ask(tree)` adds a request of a tree, `look()` passes until every
    fetch the pass asked has ended, IMAGE_AGAIN_SECONDS after the one
    before."""

    def __init__(self, tmp_path):
        self.store = Store()
        self.clock = Clock()
        self.net = Net(tmp_path)
        self.net.held = images_on(self.store, self.clock)
        self.net.placement = self.net.new_placement()
        self.net.images.update({tree: dict(next(iter(self.net.images.values()))) for tree in TREES})

    def ask(self, tree, **values):
        request_id = self.net.add(strings=strings_of(tree), **values)
        self.net.chain.mine()
        return request_id

    def look(self, holding=()):
        found = taken(self.net, holding=holding)
        end = time.monotonic() + 10
        while time.monotonic() < end:
            with self.net.held.lock:
                if not self.net.held.wanted and self.net.held.thread is None:
                    break
            time.sleep(0.01)
        self.clock.t += placement.IMAGE_AGAIN_SECONDS
        return found

    def fetched(self):
        return [cid for kind, cid in self.store.fetched if kind == "tree"]


@pytest.fixture
def five(tmp_path):
    """Trees whose first five trees stand, each named by a request."""
    trees = Trees(tmp_path)
    trees.requests = [trees.ask(tree) for tree in TREES[:5]]
    trees.look()
    # The pass that asked them ends after its asks: the images stand in the
    # order of the pass, the newest request first.
    assert sorted(trees.store.standing) == sorted(TREES[:5]) and len(trees.look()) == 5
    return trees


def test_no_tree_is_fetched_while_the_disk_is_short_said_once_and_it_is_fetched_after(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    trees = Trees(tmp_path)
    trees.store.short = SHORT
    request_id = trees.ask(TREES[0])
    for _ in range(3):
        assert trees.look() == []
    assert trees.fetched() == [] and kind_of(trees.net, request_id) is None
    assert [m for m in caplog.messages if SHORT in m] == [
        f"The image {TREES[0]}: it is not fetched now ({SHORT}); it is looked at again every 300 s"]
    trees.store.short = None
    trees.look()
    assert trees.look() == [request_id] and trees.fetched() == [TREES[0]]


def test_a_sixth_tree_is_fetched_once_the_oldest_that_no_request_names_has_left(five):
    oldest_first = list(five.store.standing)
    gone = [oldest_first[1], oldest_first[3]]
    for tree in gone:
        five.net.at("cancel", request=five.requests[TREES.index(tree)])
    sixth = five.ask(TREES[5])
    # The pass that asks the sixth ends with the two named by none.
    five.look()
    if five.store.removed == []:
        five.look()
    assert five.store.removed == gone[:1] and five.fetched()[5:] == [TREES[5]]
    assert sixth in five.look() and five.store.removed == gone[:1]
    # The image that left is known no more: a request of it asks for it again.
    again = five.ask(gone[0])
    five.look()
    five.look()
    assert again in five.look() and five.fetched()[6:] == [gone[0]] and five.store.removed == gone


def test_while_each_of_five_trees_is_named_no_sixth_is_fetched_and_none_leaves_at_every_pass(five, caplog):
    caplog.set_level(logging.INFO)
    sixth = five.ask(TREES[5])
    for _ in range(4):
        assert sorted(five.look()) == sorted(five.requests)
    assert five.store.removed == [] and five.fetched()[5:] == [] and kind_of(five.net, sixth) is None
    assert [m for m in caplog.messages if TREES[5] in m] == [
        f"The image {TREES[5]}: it is not fetched now (5 image trees stand for requests the node has not placed on "
        f"and each is named by one it judges); it is looked at again every 300 s"]
    five.net.at("cancel", request=five.requests[2])
    five.net.chain.mine()
    five.look()
    five.look()
    assert sixth in five.look() and five.store.removed == [TREES[2]]


# ------------------------ the trees the node places on no request of

REFUSED_BUILD = certified_builds.Build(utils.unixfs_cid(b"the build's tree"), utils.unixfs_cid(b"the build's compose"))
NOT_KNOWN = "1 of the 4 certified builds of its trustedzone the image registry lists are not read"


@pytest.mark.parametrize("why", [
    f"the CAS of every member asked refused the trustedzone of the certified build {REFUSED_BUILD.tree} its image tree "
    f"holds, for order 7",
    f"the compose of the certified build {REFUSED_BUILD.tree} its image tree holds is outside the form"],
    ids=["the members' refusal of their build", "its compose outside the form"])
def test_five_trees_kept_off_for_their_build_hold_no_place_and_are_fetched_once(tmp_path, caplog, why):
    """Five requests' trees hold the build, which their fetch makes known,
    and what was found for a tree is forgotten with it: a sixth's request is
    placed on, and no pass names or fetches one of the five again."""
    caplog.set_level(logging.INFO)
    trees = Trees(tmp_path)
    store, images = trees.store, trees.net.held
    store.builds.unknown = set(TREES[:5])
    store.builds.of = dict.fromkeys(TREES[:5], REFUSED_BUILD)
    store.remote[REFUSED_BUILD.compose] = ("its values", None)
    if "outside the form" in why:
        store.remote[REFUSED_BUILD.compose] = (None, "its compose (metadata1 field 3) is not in the form")
    else:
        images.refused_by_members(REFUSED_BUILD, 7)
    requests = [trees.ask(tree) for tree in TREES[:5]]
    assert trees.look() == [] and sorted(trees.fetched()) == sorted(TREES[:5])
    assert trees.look() == [] and images.named == set()
    assert all(f"DO request {request_id}: {placement.NOT_NOW}: {why}" in caplog.messages for request_id in requests)
    oldest = store.standing[0]
    sixth = trees.ask(TREES[5])
    trees.look()
    store.builds.unknown.add(oldest)
    assert trees.look() == [sixth] and store.removed == [oldest]
    for _ in range(3):
        assert trees.look() == [sixth] and images.named == {TREES[5]}
    assert trees.fetched()[5:] == [TREES[5]] and store.removed == [oldest]
    trees.net.tick()
    assert trees.net.placement.placing["request"] == sixth


# A build that is not read, and one whose compose nobody serves.
lacking_builds = pytest.mark.parametrize("build, lacks", [
    (certified_builds.NotRead(NOT_KNOWN), "its certified build is not known"),
    (REFUSED_BUILD, "the compose of its certified build is not held")], ids=["its build", "its build's compose"])


@lacking_builds
def test_a_tree_whose_build_or_its_compose_is_not_held_leaves_for_a_sixth_and_is_fetched_again_after_its_rest_alone(
        tmp_path, caplog, build, lacks):
    caplog.set_level(logging.INFO)
    trees = Trees(tmp_path)
    store = trees.store
    store.builds.of = dict.fromkeys(TREES[:5], build)
    for tree in TREES[:5]:
        trees.ask(tree)
    assert trees.look() == trees.look() == [] and trees.net.held.named == set(TREES[:5])
    oldest_first = list(store.standing)
    sixth = trees.ask(TREES[5])
    trees.look()
    left = trees.clock.t - placement.IMAGE_AGAIN_SECONDS
    assert trees.look() == [sixth] and store.removed == oldest_first[:1]
    said = (f"The image {oldest_first[0]}: it left for the image of another request ({lacks}); it is looked at again "
            f"in 3600 s")
    while trees.clock.t < left + certified_builds.BUILD_AGAIN_SECONDS:
        assert trees.look() == [sixth]
    assert trees.fetched()[5:] == [TREES[5]] and store.removed == oldest_first[:1]
    assert [m for m in caplog.messages if "it left for" in m] == [said]
    # Its rest is over: it is fetched once more, and the next of the five
    # that lacks the same leaves for it.
    trees.look()
    assert trees.fetched()[6:] == oldest_first[:1] and store.removed == oldest_first[:2]
    store.builds.of.pop(oldest_first[0])
    trees.look()
    assert len(trees.look()) == 2 and trees.fetched()[7:] == []


ENDED = "docker pull was ended after 315 s"


def pull_all(trees, answer):
    """One pull of the images of each of the first five trees, held all,
    that docker answers with `answer`."""
    for tree in TREES[:5]:
        trees.store.pulled = [answer]
        assert trees.net.held.pull(tree, TREE_COMPOSE, TRUSTEDZONE) == (placement.AGAIN, answer[1])


@pytest.mark.parametrize("pulls, wait, rest", [(1, 300, 3600), (5, 4800, 4800)],
                         ids=["a wait under 3600 s", "a wait above it"])
def test_a_tree_whose_last_pull_ended_at_its_bound_leaves_for_another_and_is_fetched_again_after_its_rest_alone(
        five, caplog, pulls, wait, rest):
    """The tree no request names leaves for a sixth, the oldest of the others
    for a seventh, and the sixth, once its request is gone, for that one."""
    caplog.set_level(logging.INFO)
    store = five.store
    for n in range(pulls):
        for _ in range(20):
            if len(five.look()) == 5:
                break
        pull_all(five, (placement.BOUND, ENDED))
    assert f"({ENDED}); it is looked at again in {wait} s" in caplog.messages[-1]
    oldest, gone = store.standing[0], store.standing[2]
    five.net.at("cancel", request=five.requests[TREES.index(gone)])
    five.net.chain.mine()
    taken(five.net)
    sixth = five.ask(TREES[5])
    five.look()
    assert store.removed == [gone] and five.fetched()[5:] == [TREES[5]]
    five.clock.t -= placement.IMAGE_AGAIN_SECONDS
    five.ask(TREES[6])
    left = five.clock.t
    five.look()
    assert store.removed == [gone, oldest] and five.fetched()[6:] == [TREES[6]]
    assert [m for m in caplog.messages if "it left for" in m] == [
        f"The image {oldest}: it left for the image of another request (the last pull of its images ended at its "
        f"bound); it is looked at again in {rest} s"]
    five.net.at("cancel", request=sixth)
    five.net.chain.mine()
    while five.clock.t < left + rest:
        five.look()
        assert store.removed == [gone, oldest] and five.fetched()[7:] == []
    five.look()
    assert store.removed == [gone, oldest, TREES[5]] and five.fetched()[7:] == [oldest]
    # The pulls that ended at their bound before it left count for the wait
    # after the next.
    store.pulled = [(placement.BOUND, ENDED)]
    assert five.net.held.pull(oldest, TREE_COMPOSE, TRUSTEDZONE)[0] == placement.AGAIN
    assert f"({ENDED}); it is looked at again in {2 * wait} s" in caplog.messages[-1]


@pytest.mark.parametrize("answer", [(placement.PUT_OFF, SHORT), (placement.PUT_OFF, "order 7 of the node appeared"),
                                    (placement.AGAIN, "docker gave no answer")],
                         ids=["the free disk", "an order", "no answer of docker"])
def test_a_tree_whose_pull_was_put_off_or_not_answered_leaves_for_none(five, answer):
    pull_all(five, answer)
    five.ask(TREES[5])
    five.look()
    assert five.store.removed == [] and five.fetched()[5:] == []


def test_a_tree_leaves_for_what_its_images_lack_only_while_each_lacks_something():
    """Two images of each tree, one whose pull ended at its bound: the tree
    stays while the other is held, and leaves once its pull ended so too."""
    store, images, _ = standing_images()
    store.composes["another"] = ("compose values", None)
    for tree in TREES[:5]:
        for compose in ("compose", "another"):
            assert images.state(tree, compose, TRUSTEDZONE)[0] == placement.HELD
    images.passed(TREES[:5])
    for compose, removed in (("compose", []), ("another", [TREES[1]])):
        store.pulled = [(placement.BOUND, ENDED)]
        images.pull(TREES[1], compose, TRUSTEDZONE)
        images.state(TREES[5], "compose", TRUSTEDZONE, ahead=False)
        settled(images, TREES[5], "compose")
        assert store.removed == removed
        images.known.pop((TREES[5], "compose", TRUSTEDZONE))


@lacking_builds
def test_a_tree_no_request_names_leaves_before_one_that_lacks_its_build_or_its_compose_and_one_that_lacks_nothing_never(
        five, caplog, build, lacks):
    caplog.set_level(logging.INFO)
    oldest_first = list(five.store.standing)
    unknown, gone, later = oldest_first[0], oldest_first[2], oldest_first[4]
    for tree in (unknown, later):
        five.store.builds.of[tree] = build
    five.look()
    five.net.at("cancel", request=five.requests[TREES.index(gone)])
    five.net.chain.mine()
    five.look()
    five.ask(TREES[5])
    for _ in range(3):
        five.look()
    assert five.store.removed == [gone] and five.fetched()[5:] == [TREES[5]]
    five.ask(TREES[6])
    for _ in range(3):
        five.look()
    assert five.store.removed == [gone, unknown] and five.fetched()[6:] == [TREES[6]]
    assert set(five.store.standing) == {oldest_first[1], oldest_first[3], later, TREES[5], TREES[6]}


# ------------------------------ the requests whose placement the PoX takes

# A reason to take no order, as the idle loop gives it.
HOLDING = ("the wallet holds no gas",)


def test_five_requests_the_pox_refuses_for_their_price_have_nothing_fetched_and_a_sixth_it_takes_is_placed_on(
        tmp_path):
    trees = Trees(tmp_path)
    for tree in TREES[:5]:
        trees.ask(tree, bid=1)
    for holding in ((), HOLDING, ()):
        assert trees.look(holding) == []
    assert trees.store.fetched == [] and trees.net.held.named == set() and trees.net.held.known == {}
    sixth = trees.ask(TREES[5])
    trees.look()
    assert trees.fetched() == [TREES[5]] and trees.net.held.named == {TREES[5]}
    assert trees.look() == [sixth]
    trees.net.tick()
    assert trees.net.placement.placing["request"] == sixth


def test_while_the_node_takes_no_order_nothing_is_fetched_for_a_request_and_no_held_tree_leaves(five):
    named, known = set(five.net.held.named), set(five.net.held.known)
    sixth = five.ask(TREES[5])
    for _ in range(3):
        assert five.look(HOLDING) == []
    assert five.fetched()[5:] == [] and five.store.removed == []
    assert five.net.held.named == named == set(TREES[:5]) and set(five.net.held.known) == known
    assert kind_of(five.net, sixth) is None
    assert sorted(five.look()) == sorted(five.requests)


def test_a_request_taken_at_one_pass_and_refused_at_the_next_is_named_no_more(five):
    five.net.at("bid", request=five.requests[2], bid=1)
    five.net.chain.mine()
    sixth = five.ask(TREES[5])
    five.look()
    assert five.net.held.named == {TREES[n] for n in (0, 1, 3, 4, 5)}
    five.look()
    assert sixth in five.look() and five.store.removed == [TREES[2]]


@pytest.mark.parametrize("read", ["the eth_call", "the stamp", "the registry's record"])
def test_a_read_of_a_request_that_gives_no_answer_keeps_what_the_last_pass_named_and_fetches_nothing(five, monkeypatch,
                                                                                                      read):
    """A sixth request at the pass whose reads give no answer: nothing of
    it is asked; the tree that leaves for a hand-over's or for any other
    fetch meanwhile is none of the five."""
    def no_answer(*args, **kwargs):
        raise pox_client.NoAnswer("the RPC gave no answer")
    client, sixth = five.net.client, five.ask(TREES[5])
    with monkeypatch.context() as m:
        if read == "the eth_call":
            m.setattr(client, "simulate", no_answer)
        elif read == "the stamp":
            view = client.view
            m.setattr(client, "view", lambda name, *args, **kwargs: (
                no_answer() if name == "getDORequestStamp" else view(name, *args, **kwargs)))
        else:
            m.setattr(placement, "image_record", no_answer)
        for _ in range(3):
            assert five.look() == []
    assert five.net.held.named == set(TREES[:5]) and five.fetched()[5:] == [] and five.store.removed == []
    assert sorted(five.look()) == sorted(five.requests) and sixth not in five.requests


# ------------------------------------------------ the image of a hand-over

def test_a_hand_overs_image_is_fetched_next_and_stands_through_the_passes_while_five_requests_trees_stand(tmp_path):
    """Four requests' trees held, the fifth's fetch running and a sixth's
    waiting: the hand-over's is fetched once the running fetch ended, none of
    the five leaves, and at the passes after it its tree leaves for no
    request's."""
    trees = Trees(tmp_path)
    store, images = trees.store, trees.net.held
    requests = [trees.ask(tree) for tree in TREES[:4]]
    trees.look()
    store.hold[TREES[4]] = threading.Event()
    requests.append(trees.ask(TREES[4]))
    taken(trees.net)
    trees.ask(TREES[5])
    taken(trees.net)
    store.in_use.add(TREES[6])
    assert images.state(TREES[6], TREE_COMPOSE, TRUSTEDZONE, ahead=True) == (placement.WANTED, None)
    store.hold[TREES[4]].set()
    trees.look()
    assert trees.fetched()[4:] == [TREES[4], TREES[6]] and store.removed == []
    for request_id in requests[:2]:
        trees.net.at("cancel", request=request_id)
        trees.net.chain.mine()
        trees.look()
        trees.look()
        assert images.state(TREES[6], TREE_COMPOSE, TRUSTEDZONE, ahead=True)[0] == placement.HELD
    assert set(store.removed) <= {TREES[0], TREES[1]} and TREES[5] in trees.fetched()


def test_a_hand_overs_image_that_waits_as_a_requests_is_asked_at_its_first_ask_ahead(five):
    five.ask(TREES[5])
    five.look()
    five.clock.t -= placement.IMAGE_AGAIN_SECONDS
    assert five.net.held.known[(TREES[5], TREE_COMPOSE, TRUSTEDZONE)][0] == placement.AGAIN and five.fetched()[5:] == []
    five.store.in_use.add(TREES[5])
    five.net.held.state(TREES[5], TREE_COMPOSE, TRUSTEDZONE, ahead=True)
    assert settled(five.net.held, TREES[5], TREE_COMPOSE)[0] == placement.HELD
    assert five.fetched()[5:] == [TREES[5]] and five.store.removed == []


def test_a_hand_overs_image_waits_for_the_disks_floor_as_any_other(five):
    five.store.short = SHORT
    five.net.held.state(TREES[5], TREE_COMPOSE, TRUSTEDZONE, ahead=True)
    assert settled(five.net.held, TREES[5], TREE_COMPOSE) == (placement.WANTED, None) and five.fetched()[5:] == []


def standing_images(count=5):
    store, clock = Store(), Clock()
    store.composes["compose"] = ("compose values", None)
    store.standing = TREES[:count]
    store.trees = set(store.standing)
    return store, images_on(store, clock), clock


def test_a_tree_asked_for_since_the_last_pass_does_not_leave():
    store, images, _ = standing_images()
    images.passed(TREES[2:5])
    assert images.state(TREES[0], "compose", TRUSTEDZONE)[0] == placement.HELD
    images.state(TREES[5], "compose", TRUSTEDZONE)
    assert settled(images, TREES[5], "compose")[0] == placement.HELD
    assert store.removed == [TREES[1]] and images.state(TREES[0], "compose", TRUSTEDZONE)[0] == placement.HELD


def test_no_tree_leaves_before_a_pass_has_ended_and_the_image_is_asked_for_again_at_once():
    store, images, _ = standing_images()
    images.state(TREES[5], "compose", TRUSTEDZONE)
    end = time.monotonic() + 10
    while images.known[(TREES[5], "compose", TRUSTEDZONE)][0] == placement.WANTED and time.monotonic() < end:
        time.sleep(0.01)
    assert images.known[(TREES[5], "compose", TRUSTEDZONE)][0] == placement.AGAIN and store.removed == []
    images.passed([])
    images.state(TREES[5], "compose", TRUSTEDZONE)
    assert settled(images, TREES[5], "compose")[0] == placement.HELD and store.removed == [TREES[0]]


def test_trees_whose_use_is_not_read_do_not_leave_and_nothing_is_fetched():
    store, images, clock = standing_images()
    images.passed([])
    store.unread = ConnectionError("the RPC gave no answer")
    images.state(TREES[5], "compose", TRUSTEDZONE)
    assert settled(images, TREES[5], "compose") == (placement.WANTED, None)
    assert store.removed == [] and store.fetched == []


def test_a_tree_taken_into_use_while_another_is_removed_does_not_leave():
    store, images, _ = standing_images(6)
    images.passed([])
    remove = store.remove_tree

    def removing(cid):
        remove(cid)
        store.in_use.add(TREES[1])
    images.remove_tree = removing
    images.state(TREES[6], "compose", TRUSTEDZONE)
    assert settled(images, TREES[6], "compose")[0] == placement.HELD
    assert store.removed == [TREES[0]] and TREES[1] in store.trees


def test_a_tree_that_stands_after_its_removal_is_not_chosen_again():
    store, images, _ = standing_images(6)
    images.passed([])
    asked = []
    images.remove_tree = asked.append
    images.state(TREES[6], "compose", TRUSTEDZONE)
    assert settled(images, TREES[6], "compose")[0] == placement.HELD and asked == TREES[:2]


def test_a_tree_that_leaves_is_not_held_from_its_choice_on():
    store, images, _ = standing_images()
    images.passed(TREES[1:5])
    seen = []
    remove = store.remove_tree

    def removing(cid):
        seen.append(images.state(cid, "compose", TRUSTEDZONE))
        remove(cid)
    images.remove_tree = removing
    images.state(TREES[5], "compose", TRUSTEDZONE)
    assert settled(images, TREES[5], "compose")[0] == placement.HELD
    assert seen == [(placement.WANTED, None)]


# -------------------------------------------------------------- the agent

class Kubo:
    """The pins of the node's Kubo: each unpin recorded, answered by
    `answer` (True, False, or an exception raised)."""

    def __init__(self, answer=True):
        self.answer = answer
        self.unpinned = []

    def pin_rm(self, cid):
        self.unpinned.append(cid)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def tree_node(agent, monkeypatch, tmp_path, count=5):
    """A handle whose folder holds the first `count` of TREES, extracted by
    it, the oldest first, each pinned and in the pin cache; nothing in
    use."""
    monkeypatch.setattr(agent, "_registered_image_gc", {"at": 0, "due": False})
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOG
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    node.ipfs_cache = utils.ListCacheWithTimestamp(100, tmp_path / "ipfs_cache.txt", LOG)
    node.esr_progress = {}
    node.storage = Kubo()
    for n, tree in enumerate(TREES[:count]):
        (tmp_path / tree / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
        os.utime(tmp_path / tree, (1_700_000_000 + n, 1_700_000_000 + n))
        utils.record_extracted_image_tree(str(tmp_path), tree)
        node.ipfs_cache.add(tree)
    node._EtnyPoXNode__trustedzones = {"a trustedzone": "dcap", "another": "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda name: None
    node._EtnyPoXNode__pox_client = SimpleNamespace(header=lambda: SimpleNamespace(number=1000))
    node._EtnyPoXNode__placement = SimpleNamespace(trees=set)
    node._EtnyPoXNode__acceptance = SimpleNamespace(record=None, strings=None, awaited={})
    node._EtnyPoXNode__reservation_look = SimpleNamespace(strings=None, broker="0xb0", file=SimpleNamespace(follows={}))
    return node


def template_strings(of):
    """keeper_place.Strings of the templates `of` ({(reservation, version):
    tree})."""
    def strings(broker, reservation, version, block):
        return strings_of(of[(reservation, version)])[:3]
    return SimpleNamespace(of=strings)


def latest_trustedzone(node):
    node._EtnyPoXNode__latest_trustedzone_image = lambda name: (TREES[0], "compose") if name == "another" else None


def running_test(node):
    node._EtnyPoXNode__test_tree = TREES[0]


def placement_or_order(node):
    node._EtnyPoXNode__placement = SimpleNamespace(trees=lambda: {TREES[0]})


def standing_acceptance(node):
    node._EtnyPoXNode__acceptance = SimpleNamespace(record={"broker": "0xb0", "reservation": 4, "version": 2},
                                                    strings=template_strings({(4, 2): TREES[0]}), awaited={})


def hand_over_the_node_may_accept(node):
    node._EtnyPoXNode__acceptance.awaited[(4, 70)] = TREES[0]


def followed_reservation(node):
    node._EtnyPoXNode__reservation_look = SimpleNamespace(
        strings=template_strings({(7, 1): TREES[0]}), broker="0xb0",
        file=SimpleNamespace(follows={7: {"version": 1}}))


def test_the_trees_that_stand_are_those_the_agent_extracted_the_oldest_first(agent, monkeypatch, tmp_path):
    node = tree_node(agent, monkeypatch, tmp_path)
    assert node._EtnyPoXNode__unplaced_trees() == TREES[:5]
    os.utime(tmp_path / TREES[0], (1_700_000_100, 1_700_000_100))
    (tmp_path / TREES[6]).mkdir()
    utils.record_extracted_image_tree(str(tmp_path), TREES[5])
    assert node._EtnyPoXNode__unplaced_trees() == TREES[1:5] + TREES[:1]


@pytest.mark.parametrize("use", [latest_trustedzone, running_test, placement_or_order, standing_acceptance,
                                 hand_over_the_node_may_accept, followed_reservation], ids=lambda f: f.__name__.replace("_", " "))
def test_a_tree_in_use_is_not_counted_and_so_does_not_leave(agent, monkeypatch, tmp_path, use):
    node = tree_node(agent, monkeypatch, tmp_path)
    use(node)
    assert node._EtnyPoXNode__unplaced_trees() == TREES[1:5]


def test_a_use_that_is_not_read_raises_and_is_not_read_below_the_bound(agent, monkeypatch, tmp_path):
    def unread(name):
        raise ConnectionError("the RPC gave no answer")
    node = tree_node(agent, monkeypatch, tmp_path)
    node._EtnyPoXNode__latest_trustedzone_image = unread
    with pytest.raises(ConnectionError):
        node._EtnyPoXNode__unplaced_trees()
    (tmp_path / "four").mkdir()
    fewer = tree_node(agent, monkeypatch, tmp_path / "four", count=4)
    fewer._EtnyPoXNode__latest_trustedzone_image = unread
    assert fewer._EtnyPoXNode__unplaced_trees() == TREES[:4]


def in_use_at_its_fetch(node):
    """The tree in use at each fetch of a file by `node`, as it goes."""
    seen, download = [], node.storage.download_many

    def download_many(hashes, *args, **rest):
        seen.append(node._EtnyPoXNode__test_tree)
        return download(hashes, *args, **rest)
    node.storage = SimpleNamespace(download_many=download_many)
    return seen


def test_the_tree_of_an_integration_test_and_of_a_probe_is_in_use_while_it_runs(agent, monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds=None: "sha256:" + "a" * 64)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__admit_capability_record", lambda self, *args: None)
    for name, value in (("integration_test_passed", {}), ("integration_test_retry", {}),
                        ("integration_test_remeasure", set()), ("order_appeared", lambda logger: None)):
        monkeypatch.setattr(agent, name, value)
    (tmp_path / "test").mkdir()
    node, *_ = giving_node(agent, monkeypatch, tmp_path / "test", SimpleNamespace(appeared=None))
    seen = in_use_at_its_fetch(node)
    node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True)
    assert seen == [TEST_TREE, TEST_TREE] and node._EtnyPoXNode__test_tree is None
    (tmp_path / "probe").mkdir()
    node, _ = run_node(agent, monkeypatch, tmp_path / "probe")
    node._EtnyPoXNode__network = "bloxberg_testnet"
    seen = in_use_at_its_fetch(node)
    node._EtnyPoXNode__run_probe_own_slot(probe(2), 1024, FETCHES)
    assert seen == [probe(2).image_hash] and node._EtnyPoXNode__test_tree is None


def test_a_tree_removed_leaves_its_file_its_directory_kubos_pins_and_the_pin_cache_and_asks_a_collection(
        agent, monkeypatch, tmp_path):
    node = tree_node(agent, monkeypatch, tmp_path)
    node._EtnyPoXNode__remove_unplaced_tree(TREES[1])
    assert not (tmp_path / TREES[1]).exists() and TREES[1] not in utils.extracted_image_trees(str(tmp_path))
    assert node.storage.unpinned == [TREES[1]] and not node.ipfs_cache.contains(TREES[1])
    assert agent._registered_image_gc["due"] is True
    assert node.ipfs_cache.contains(TREES[0]) and (tmp_path / TREES[0]).is_dir()


@pytest.mark.parametrize("answer", [False, ConnectionError("no answer")], ids=["no Kubo connected", "a failed unpin"])
def test_a_tree_whose_unpin_is_not_answered_stays_in_the_pin_cache_for_the_clean_up(agent, monkeypatch, tmp_path,
                                                                                    answer):
    node = tree_node(agent, monkeypatch, tmp_path)
    node.storage = Kubo(answer)
    node._EtnyPoXNode__remove_unplaced_tree(TREES[1])
    assert not (tmp_path / TREES[1]).exists() and node.ipfs_cache.contains(TREES[1])


def test_a_tree_another_record_of_the_process_holds_stays_pinned_and_leaves_this_networks_pin_cache(
        agent, monkeypatch, tmp_path):
    node = tree_node(agent, monkeypatch, tmp_path)
    (tmp_path / "another").mkdir()
    other = utils.ListCacheWithTimestamp.shared(100, tmp_path / "another" / "ipfs_cache.txt", LOG)
    other.add(TREES[1])
    progress = utils.Cache.shared(100, str(tmp_path / "another" / "esr_progress.json"))
    progress.add("registered_images", {TREES[2]: {"compose": "", "pinned_cids": [TREES[2]]}})
    for tree in TREES[1:3]:
        node._EtnyPoXNode__remove_unplaced_tree(tree)
        assert not node.ipfs_cache.contains(tree) and not (tmp_path / tree).exists()
    assert node.storage.unpinned == [] and agent._registered_image_gc["due"] is False
    other.rem(TREES[1])
    other.add(TREES[3])
    monkeypatch.setattr(other, "contains", lambda cid: 1 / 0)
    node._EtnyPoXNode__remove_unplaced_tree(TREES[3])
    assert node.storage.unpinned == [] and node.ipfs_cache.contains(TREES[3])


def disks(agent, monkeypatch, folder, root):
    """The free disk of the network's folder's filesystem and of `/`, in
    GiB, under the default floor of 10."""
    monkeypatch.setattr(agent.config, "esr_min_free_storage_gb", 10.0)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_storage_bytes",
                        staticmethod(lambda path: (10 ** 13, int(folder * 1024 ** 3))))
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: root))


@pytest.mark.parametrize("folder, root, short", [(9.9, 100, True), (100, 9, True), (10, 10, False)],
                         ids=["the network's folder", "the root", "at the floor"])
def test_the_floor_is_the_lesser_of_the_two_filesystems_and_asks_a_collection(agent, monkeypatch, tmp_path, folder,
                                                                              root, short):
    node = tree_node(agent, monkeypatch, tmp_path)
    disks(agent, monkeypatch, folder, root)
    assert node._EtnyPoXNode__disk_short() == (SHORT if short else None)
    assert agent._registered_image_gc["due"] is short


@pytest.mark.parametrize("made", [True, False], ids=["its directory stands", "the store never started"])
@pytest.mark.parametrize("free, short", [(9.9, True), (10, False)], ids=["short", "at the floor"])
def test_the_floor_reads_the_filesystem_of_the_object_stores_data_directory(agent, monkeypatch, tmp_path, made, free,
                                                                            short):
    node = tree_node(agent, monkeypatch, tmp_path)
    disks(agent, monkeypatch, 100, 100)
    compose = Path(swift_stream_service.SWIFT_STREAM_COMPOSE)
    assert Path(swift_stream_service.STORE_DATA) == compose.parent / "etny-swift-stream-data"
    assert "      - ./etny-swift-stream-data:/data" in compose.read_text(encoding="utf-8").splitlines()
    data = tmp_path / "docker" / "etny-swift-stream-data"
    (data if made else data.parent).mkdir(parents=True)
    monkeypatch.setattr(agent, "STORE_DATA", str(data))
    read = str(data if made else data.parent)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_storage_bytes", staticmethod(
        lambda path: (10 ** 13, int((free if str(path) == read else 100) * 1024 ** 3))))
    assert node._EtnyPoXNode__disk_short() == (SHORT if short else None)
    assert agent._registered_image_gc["due"] is short


DOCKER_DATA = "/srv/docker"


@pytest.mark.parametrize("answer, free, short", [
    ((0, DOCKER_DATA + "\n"), 9.9, True), ((0, DOCKER_DATA + "\n"), 10, False), ((None, ""), 0, False),
    ((1, ""), 0, False), ((0, "\n"), 0, False), ((0, DOCKER_DATA + "\n"), None, False)],
    ids=["short", "at the floor", "docker ended at its bound", "docker refuses", "no directory", "not read"])
def test_the_floor_reads_the_filesystem_of_dockers_own_data_directory_asked_once_at_the_start(
        agent, monkeypatch, tmp_path, caplog, answer, free, short):
    node = tree_node(agent, monkeypatch, tmp_path)
    disks(agent, monkeypatch, 100, 100)
    monkeypatch.setattr(agent, "_docker_data_dir", None)
    asked = []
    monkeypatch.setattr(agent, "run_subprocess_bounded", lambda args, timeout: asked.append((args, timeout)) or answer)

    def free_of(path):
        if str(path) != DOCKER_DATA:
            return 10 ** 13, 100 * 1024 ** 3
        if free is None:
            raise FileNotFoundError(path)
        return 10 ** 13, int(free * 1024 ** 3)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_storage_bytes", staticmethod(free_of))
    agent.read_docker_data_dir(LOG)
    read = answer == (0, DOCKER_DATA + "\n") and free is not None
    assert agent._docker_data_dir == (DOCKER_DATA if read else None)
    for _ in range(2):
        assert node._EtnyPoXNode__disk_short() == (SHORT if short else None)
    assert asked == [(["docker", "info", "--format", "{{.DockerRootDir}}"], agent.DOCKER_INSPECT_SECONDS)]
    assert len([m for m in caplog.messages if "data directory was not read" in m]) == (0 if read else 1)


def test_the_image_of_an_order_the_node_holds_is_fetched_whatever_the_free_disk(agent, monkeypatch, tmp_path):
    from test_order_run import COMPOSE, COMPOSE_TEXT, ORDER, TREE, registry_of
    node = tree_node(agent, monkeypatch, tmp_path)
    disks(agent, monkeypatch, 0, 0)
    assert node._EtnyPoXNode__disk_short() is not None
    node._EtnyPoXNode__image_registry = registry_of({TREE: ("certificate", COMPOSE)})
    fetched = []

    def download_many(hashes, kind, attempts, delay, **bounds):
        for cid in hashes:
            fetched.append(cid)
            if cid == COMPOSE:
                (tmp_path / cid).write_bytes(COMPOSE_TEXT.encode())
            else:
                (tmp_path / cid / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
        return True
    node.storage.download_many = download_many
    assert node._EtnyPoXNode__fetch_order_image(ORDER, TREE, COMPOSE, time.monotonic() + 60, "late") is None
    assert fetched == [COMPOSE, TREE] and node._EtnyPoXNode__placement_tree_held(TREE)


def test_a_collection_asked_is_made_in_the_idle_loop_once_an_hour_at_most_and_again_where_it_did_not_end(
        agent, monkeypatch, tmp_path):
    node = tree_node(agent, monkeypatch, tmp_path)
    monkeypatch.delenv("IPFS_PERIODIC_GC", raising=False)
    made, answers, clock = [], [False, True, True], [1000.0]
    node.storage = SimpleNamespace(collect_garbage=lambda: made.append(clock[0]) or answers.pop(0))
    monkeypatch.setattr(agent, "time", SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0] + 10 ** 9))
    collect = node._EtnyPoXNode__collect_asked_garbage
    collect()
    assert made == []
    agent._registered_image_gc["due"] = True
    collect()
    collect()
    assert made == [1000.0] and agent._registered_image_gc["due"] is True
    clock[0] += agent.ASKED_COLLECTION_RETRY_SECONDS
    collect()
    assert made == [1000.0, 1300.0] and agent._registered_image_gc == {"at": 1300.0 + 10 ** 9, "due": False}
    agent._registered_image_gc["due"] = True
    clock[0] += 3599
    collect()
    assert len(made) == 2
    clock[0] += 1
    monkeypatch.setenv("IPFS_PERIODIC_GC", "0")
    collect()
    assert len(made) == 2
    monkeypatch.delenv("IPFS_PERIODIC_GC")
    collect()
    assert len(made) == 3 and agent._registered_image_gc["due"] is False


def test_a_collection_asked_during_the_fetch_of_a_requests_tree_is_not_made_and_stays_asked(agent, monkeypatch,
                                                                                            tmp_path):
    node = tree_node(agent, monkeypatch, tmp_path)
    monkeypatch.delenv("IPFS_PERIODIC_GC", raising=False)
    node.storage, calls, _ = collecting_storage()
    collect, held = node._EtnyPoXNode__collect_asked_garbage, []
    agent._registered_image_gc["due"] = True

    def download_many(hashes, **bounds):
        collect()
        held.append((utils.collection_held(), agent._registered_image_gc["due"], list(calls)))
        (tmp_path / TREES[5] / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
        return True
    node.storage.download_many = download_many
    assert node._EtnyPoXNode__placement_fetch_tree(TREES[5], time.monotonic() + 60) is True
    assert held == [(True, True, [])] and not utils.collection_held()
    node._EtnyPoXNode__collection_tried_at = None
    collect()
    assert calls[-1][0] == "repo/gc" and agent._registered_image_gc["due"] is False


# ------------------------------------------------------- the placement's trees

def test_the_placement_names_the_trees_of_the_one_in_flight_and_of_the_order_held(tmp_path):
    net = Net(tmp_path)
    net.images.update({tree: dict(next(iter(net.images.values()))) for tree in TREES})
    assert net.placement.trees() == set()
    net.add(strings=strings_of(TREES[0]))
    net.chain.mine()
    net.placement.tick(())
    assert net.placement.placing is not None and net.placement.trees() == {TREES[0]}
    # A process started again names it before its first tick too.
    net.restart()
    assert net.placement.placing is None and net.placement.trees() == {TREES[0]}
    for _ in range(4):
        net.tick()
    assert net.placement.order is not None and net.placement.trees() == {TREES[0]}
    assert net.held.named is None or net.held.named <= {TREES[0]}
