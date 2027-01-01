"""The image before the placement (placement.Images): a request's compose
and image tree are held before the node places, fetched one image at a
time on a thread of their own while the passes go on. An unknown image:
no request of it is taken up until its tree is held; a compose outside the
form, and content the node refuses or a bound passed, never placed; a
request booked by another node during the fetch is not taken up; a tree
that does not come: the next image is fetched and its request served, the
first asked again later; an image already stored is held at once; and the
agent's reads and fetches of an image."""
import importlib.util
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import placement
import utils
from placement_net import COMPOSE, OTHER, STRINGS, TREE, TRUSTEDZONE, Net
from test_placement import kind_of, taken

NODE_DIR = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("test-placement-images")
OTHER_TREE = utils.unixfs_cid(b"another image tree")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Store:
    """The node's IPFS and disk as Images reads and fetches them: the
    composes stored ({cid: (values, why)}), the trees held, and each fetch
    held until its Event is set (`hold`), answering as `answers` gives
    (True, False, or an exception raised). `short` is why the disk takes no
    further image; the trees of `standing` stand for requests not placed on,
    the oldest first, each fetched tree after them, but for those of
    `in_use`, and a tree removed is
    recorded in `removed`; `unread` is raised where they are asked for.
    Docker's pulls of an image are recorded in `pulls` and answer the first
    of `pulled` (an exception raised), (HELD, False) where none is left."""

    def __init__(self):
        self.composes = {}
        self.trees = set()
        self.short = None
        self.standing = []
        self.in_use = set()
        self.removed = []
        self.unread = None
        self.pulls = []
        self.pulled = []
        self.hold = {}
        self.answers = {}
        self.fetched = []
        self.remote = {COMPOSE: ("compose values", None)}

    def fetch_compose(self, cid, deadline):
        self.fetched.append(("compose", cid))
        if cid in self.remote:
            self.composes[cid] = self.remote[cid]
            return True
        return False

    def read_compose(self, cid):
        return self.composes.get(cid)

    def fetch_tree(self, cid, deadline):
        self.fetched.append(("tree", cid))
        if cid in self.hold:
            self.hold[cid].wait(10)
        answer = self.answers.get(cid, True)
        if isinstance(answer, BaseException):
            raise answer
        if answer:
            self.trees.add(cid)
            self.standing.append(cid)
        return answer

    def tree_held(self, cid):
        return cid in self.trees

    def disk_short(self):
        return self.short

    def unplaced_trees(self):
        if self.unread is not None:
            raise self.unread
        return [cid for cid in self.standing if cid not in self.in_use]

    def remove_tree(self, cid):
        self.removed.append(cid)
        self.trees.discard(cid)
        self.standing.remove(cid)

    def pull_images(self, tree, values):
        self.pulls.append((tree, values))
        answer = self.pulled.pop(0) if self.pulled else (placement.HELD, False)
        if isinstance(answer, Exception):
            raise answer
        return answer


def images_on(store, clock=time.monotonic):
    images = placement.Images(LOG, clock)
    images.attach(store.fetch_compose, store.read_compose, store.fetch_tree, store.tree_held, store.disk_short,
                  store.unplaced_trees, store.remove_tree, store.pull_images)
    return images


def settled(images, tree, compose=COMPOSE, seconds=10):
    """The image's state once its fetch has ended."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        with images.lock:
            known = images.known.get((tree, compose))
            busy = images.thread is not None and images.thread.is_alive()
        if known is not None and known[0] != placement.WANTED and not busy:
            return images.state(tree, compose)
        time.sleep(0.01)
    raise AssertionError(f"the fetch of {tree} did not end: {images.known}")


def test_an_unknown_image_is_asked_for_and_held_once_its_tree_is_fetched():
    store = Store()
    store.hold[TREE] = threading.Event()
    images = images_on(store)
    assert images.state(TREE, COMPOSE) == (placement.WANTED, None)
    assert images.state(TREE, COMPOSE) == (placement.WANTED, None)
    store.hold[TREE].set()
    assert settled(images, TREE) == (placement.HELD, "compose values")
    assert store.fetched == [("compose", COMPOSE), ("tree", TREE)]


def test_an_image_already_stored_is_held_at_once_and_fetches_nothing():
    store = Store()
    store.composes[COMPOSE] = ("compose values", None)
    store.trees.add(TREE)
    images = images_on(store)
    assert images.state(TREE, COMPOSE) == (placement.HELD, "compose values")
    assert store.fetched == [] and images.thread is None


@pytest.mark.parametrize("remote, answer, why", [
    (("", "its compose (metadata1 field 3) is not in the form (rule service-key)"), True,
     "its compose (metadata1 field 3) is not in the form (rule service-key)"),
    (("compose values", None), utils.ArchiveRefused(TREE, "a link"),
     "its image tree (metadata1 field 1) names content the node refuses"),
    (("compose values", None), utils.BoundReached(TREE, "its image tree (metadata1 field 1) holds more than 2 bytes"),
     "its image tree (metadata1 field 1) holds more than 2 bytes"),
], ids=["a compose outside the form", "a tree the node refuses", "a tree past its bound"])
def test_a_refused_image_stays_refused_and_a_compose_outside_the_form_fetches_no_tree(remote, answer, why):
    store = Store()
    store.remote[COMPOSE] = (None, remote[1]) if remote[1] else remote
    store.answers[TREE] = answer
    images = images_on(store)
    images.state(TREE, COMPOSE)
    assert settled(images, TREE) == (placement.REFUSED, why)
    assert (("tree", TREE) in store.fetched) == (remote[1] is None)
    fetched = len(store.fetched)
    assert images.state(TREE, COMPOSE) == (placement.REFUSED, why) and len(store.fetched) == fetched


def test_a_compose_refused_for_its_content_is_refused():
    store = Store()

    def refused(cid, deadline):
        raise utils.ArchiveRefused(cid, "a directory")
    store.fetch_compose = refused
    images = images_on(store)
    images.state(TREE, COMPOSE)
    assert settled(images, TREE) == (placement.REFUSED, "its compose (metadata1 field 3) names content the node "
                                                        "refuses")


def test_one_image_at_a_time_and_a_tree_that_does_not_come_is_asked_again_after_the_next():
    store = Store()
    clock = Clock()
    store.hold[TREE] = threading.Event()
    store.answers[TREE] = False
    images = images_on(store, clock)
    images.state(TREE, COMPOSE)
    images.state(OTHER_TREE, COMPOSE)
    time.sleep(0.05)
    # The second image waits for the first's fetch.
    assert ("tree", OTHER_TREE) not in store.fetched
    store.hold[TREE].set()
    assert settled(images, OTHER_TREE) == (placement.HELD, "compose values")
    assert images.state(TREE, COMPOSE) == (placement.WANTED, None)
    assert store.fetched.count(("tree", TREE)) == 1
    clock.t += placement.IMAGE_AGAIN_SECONDS
    store.answers[TREE] = True
    images.state(TREE, COMPOSE)
    assert settled(images, TREE) == (placement.HELD, "compose values")
    assert store.fetched.count(("tree", TREE)) == 2


def test_a_tree_held_that_is_no_longer_is_asked_for_again():
    store = Store()
    images = images_on(store)
    images.state(TREE, COMPOSE)
    assert settled(images, TREE)[0] == placement.HELD
    store.trees.discard(TREE)
    assert images.state(TREE, COMPOSE) == (placement.WANTED, None)
    assert settled(images, TREE)[0] == placement.HELD and store.fetched.count(("tree", TREE)) == 2


def test_the_images_of_a_network_are_one_in_the_process():
    assert placement.images_of("a network", LOG) is placement.images_of("a network", LOG)
    assert placement.images_of("a network", LOG) is not placement.images_of("another network", LOG)


# ------------------------------------------------- the pass and the images

def net_with(tmp_path, store):
    net = Net(tmp_path)
    net.held = images_on(store)
    net.placement = net.new_placement()
    return net


def test_an_unknown_image_no_request_of_it_is_taken_up_until_its_tree_is_held(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    store = Store()
    store.hold[TREE] = threading.Event()
    net = net_with(tmp_path, store)
    request_id = net.add()
    net.chain.mine()
    assert taken(net, 3) == [] and kind_of(net, request_id) is None
    assert any(f"DO request {request_id}: not now: its image is not held" in m for m in caplog.messages)
    store.hold[TREE].set()
    settled(net.held, TREE)
    assert taken(net) == [request_id]


def test_a_compose_outside_the_form_is_never_placed(tmp_path):
    store = Store()
    store.remote[COMPOSE] = (None, "its compose (metadata1 field 3) is not in the form (rule environment)")
    net = net_with(tmp_path, store)
    request_id = net.add()
    net.chain.mine()
    taken(net)
    settled(net.held, TREE)
    assert taken(net, 2) == [] and kind_of(net, request_id) == placement.OUT
    assert net.placement.file.out[request_id][1] == "its compose (metadata1 field 3) is not in the form (rule " \
                                                    "environment)"
    assert ("tree", TREE) not in store.fetched


def test_a_request_booked_by_another_node_during_the_fetch_is_not_taken_up(tmp_path):
    store = Store()
    store.hold[TREE] = threading.Event()
    net = net_with(tmp_path, store)
    request_id = net.add()
    net.chain.mine()
    assert taken(net) == []
    net.at("place", request=request_id, node=OTHER)
    net.chain.mine()
    store.hold[TREE].set()
    settled(net.held, TREE)
    assert taken(net, 2) == [] and kind_of(net, request_id) == placement.BOOKED


def test_a_tree_that_does_not_come_the_next_request_is_served(tmp_path):
    store = Store()
    store.hold[TREE] = threading.Event()
    store.answers[TREE] = False
    net = net_with(tmp_path, store)
    hanging = net.add()
    served = net.add(strings=(f"v3:{OTHER_TREE}:{TRUSTEDZONE}:{COMPOSE}:{STRINGS[0].split(':')[4]}:c",)
                     + STRINGS[1:])
    net.images[OTHER_TREE] = dict(net.images[TREE])
    net.chain.mine()
    assert taken(net) == []
    store.hold[TREE].set()
    settled(net.held, OTHER_TREE)
    assert taken(net) == [served] and kind_of(net, hanging) is None


def test_a_request_whose_image_is_held_is_taken_up_before_a_newer_one_whose_image_is_not(tmp_path):
    store = Store()
    store.composes[COMPOSE] = ("compose values", None)
    store.trees.add(OTHER_TREE)
    store.hold[TREE] = threading.Event()
    net = net_with(tmp_path, store)
    net.images[OTHER_TREE] = dict(net.images[TREE])
    held = net.add(strings=(f"v3:{OTHER_TREE}:{TRUSTEDZONE}:{COMPOSE}:{STRINGS[0].split(':')[4]}:c",)
                   + STRINGS[1:])
    newer = net.add()
    net.chain.mine()
    assert taken(net) == [held] and kind_of(net, newer) is None
    store.hold[TREE].set()


# ------------------------------------------------------------- the agent

@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE_DIR / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_agent_reads_a_stored_compose_only_where_its_bytes_give_its_cid_and_a_tree_it_extracted(agent, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOG
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    text = (b"services:\n  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone:latest\n")
    cid = utils.unixfs_cid(text)
    assert node._EtnyPoXNode__placement_compose(cid) is None
    (tmp_path / cid).write_bytes(text + b"#")
    assert node._EtnyPoXNode__placement_compose(cid) is None
    (tmp_path / cid).write_bytes(text)
    values, why = node._EtnyPoXNode__placement_compose(cid)
    assert (values is None) != (why is None)
    assert node._EtnyPoXNode__placement_tree_held(TREE) is False
    (tmp_path / TREE).mkdir()
    assert node._EtnyPoXNode__placement_tree_held(TREE) is False
    utils.record_extracted_image_tree(str(tmp_path), TREE)
    assert node._EtnyPoXNode__placement_tree_held(TREE) is True
