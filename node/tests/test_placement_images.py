"""The image before the placement (placement.Images): a request's compose
and image tree are held before the node places, fetched one image at a
time on a thread of their own while the passes go on. An unknown image:
no request of it is taken up until its tree is held; a compose outside the
form, and content the node refuses or a bound passed, never placed; a
request booked by another node during the fetch is not taken up; a tree
that does not come: the next image is fetched and its request served, the
first asked again later; an image already stored is held at once. Once its
tree is held, the certified build of the request's trustedzone the tree holds
is found and that build's compose fetched: a tree that holds none is refused,
its request never placed; a build not read, and a build's compose not held or
outside the form, leave the image to be asked for again; and the builds are
read ahead while no image is asked for. And the agent's reads and fetches of
an image."""
import importlib.util
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import certified_builds
import placement
import utils
from placement_net import COMPOSE, OTHER, STRINGS, TREE, TRUSTEDZONE, Net
from test_placement import kind_of, taken

NODE_DIR = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("test-placement-images")
OTHER_TREE = utils.unixfs_cid(b"another image tree")
# An image as Images knows it, the certified build its tree holds, and what
# it is once it is held.
IMAGE = (TREE, COMPOSE, TRUSTEDZONE)
BUILD = certified_builds.Build(utils.unixfs_cid(b"a certified build's tree"), utils.unixfs_cid(b"its compose"))
HELD_IMAGE = placement.HeldImage("compose values", "the build's values", BUILD)
NO_BUILD = f"its image tree (metadata1 field 1) holds no certified build of the trustedzone {TRUSTEDZONE}"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Builds:
    """The certified builds as Images asks for them: every tree holds BUILD,
    known without a find, but for the trees of `unknown`, whose build a find
    makes known, and those of `of` ({tree: its build, or the exception a find
    raises}). `newer` is the newest build of a build's digest, by that build.
    Each find is recorded in `finds`, each look in `looked`, where
    a look answers that another build waits while `waiting` is not 0."""

    def __init__(self):
        self.unknown = set()
        self.of = {}
        self.newer = {}
        self.finds = []
        self.looked = []
        self.waiting = 0

    def held(self, tree, name):
        build = self.of.get(tree, BUILD)
        return None if tree in self.unknown or isinstance(build, Exception) else build

    kept = held

    def newest_as(self, build, name):
        return self.newer.get(build, build)

    def count(self, name):
        return 1

    def find(self, tree, name, deadline):
        self.finds.append((tree, name))
        build = self.of.get(tree, BUILD)
        if isinstance(build, Exception):
            raise build
        self.unknown.discard(tree)
        return build

    def look(self, name):
        self.looked.append(name)
        self.waiting = max(0, self.waiting - 1)
        return self.waiting > 0


class Store:
    """The node's IPFS and disk as Images reads and fetches them: the
    composes stored ({cid: (values, why)}), the certified builds (`builds`,
    Builds) with BUILD's compose stored, the trees held, and each fetch
    held until its Event is set (`hold`), answering as `answers` gives
    (True, False, or an exception raised). `short` is why the disk takes no
    further image; the trees of `standing` stand for requests not placed on,
    the oldest first, each fetched tree after them, but for those of
    `in_use`, and a tree removed is
    recorded in `removed`; `unread` is raised where they are asked for.
    Docker's pulls of an image are recorded in `pulls` and answer the first
    of `pulled` (an exception raised), (HELD, False) where none is left."""

    def __init__(self):
        self.composes = {BUILD.compose: ("the build's values", None)}
        self.builds = Builds()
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
                  store.unplaced_trees, store.remove_tree, store.pull_images, store.builds)
    return images


def settled(images, tree, compose=COMPOSE, seconds=10, trustedzone=TRUSTEDZONE):
    """The state of the image of `tree`, `compose` and `trustedzone` once its
    fetch has ended."""
    image = (tree, compose, trustedzone)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        with images.lock:
            known = images.known.get(image)
            busy = images.thread is not None and images.thread.is_alive()
        if known is not None and known[0] != placement.WANTED and not busy:
            return images.state(*image)
        time.sleep(0.01)
    raise AssertionError(f"the fetch of {tree} did not end: {images.known}")


def test_an_unknown_image_is_asked_for_and_held_once_its_tree_is_fetched():
    store = Store()
    store.hold[TREE] = threading.Event()
    images = images_on(store)
    assert images.state(*IMAGE) == (placement.WANTED, None)
    assert images.state(*IMAGE) == (placement.WANTED, None)
    store.hold[TREE].set()
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE)
    assert store.fetched == [("compose", COMPOSE), ("tree", TREE)]


def test_an_image_already_stored_is_held_at_once_and_fetches_nothing():
    store = Store()
    store.composes[COMPOSE] = ("compose values", None)
    store.trees.add(TREE)
    images = images_on(store)
    assert images.state(*IMAGE) == (placement.HELD, HELD_IMAGE)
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
    images.state(*IMAGE)
    assert settled(images, TREE) == (placement.REFUSED, why)
    assert (("tree", TREE) in store.fetched) == (remote[1] is None)
    fetched = len(store.fetched)
    assert images.state(*IMAGE) == (placement.REFUSED, why) and len(store.fetched) == fetched


def test_a_compose_refused_for_its_content_is_refused():
    store = Store()

    def refused(cid, deadline):
        raise utils.ArchiveRefused(cid, "a directory")
    store.fetch_compose = refused
    images = images_on(store)
    images.state(*IMAGE)
    assert settled(images, TREE) == (placement.REFUSED, "its compose (metadata1 field 3) names content the node "
                                                        "refuses")


def test_one_image_at_a_time_and_a_tree_that_does_not_come_is_asked_again_after_the_next():
    store = Store()
    clock = Clock()
    store.hold[TREE] = threading.Event()
    store.answers[TREE] = False
    images = images_on(store, clock)
    images.state(*IMAGE)
    images.state(OTHER_TREE, COMPOSE, TRUSTEDZONE)
    time.sleep(0.05)
    # The second image waits for the first's fetch.
    assert ("tree", OTHER_TREE) not in store.fetched
    store.hold[TREE].set()
    assert settled(images, OTHER_TREE) == (placement.HELD, HELD_IMAGE)
    assert images.state(*IMAGE) == (placement.WANTED, None)
    assert store.fetched.count(("tree", TREE)) == 1
    clock.t += placement.IMAGE_AGAIN_SECONDS
    store.answers[TREE] = True
    images.state(*IMAGE)
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE)
    assert store.fetched.count(("tree", TREE)) == 2


def test_a_tree_held_that_is_no_longer_is_asked_for_again():
    store = Store()
    images = images_on(store)
    images.state(*IMAGE)
    assert settled(images, TREE)[0] == placement.HELD
    store.trees.discard(TREE)
    assert images.state(*IMAGE) == (placement.WANTED, None)
    assert settled(images, TREE)[0] == placement.HELD and store.fetched.count(("tree", TREE)) == 2


# ------------------------------------------------- the pulls before a placement

def pulling(caplog, *pulled):
    """(images, store, clock) of an image held whose pulls end as `pulled`
    in turn, then with docker holding it."""
    caplog.set_level(logging.INFO)
    store, clock = Store(), Clock()
    store.composes[COMPOSE] = ("compose values", None)
    store.trees.add(TREE)
    store.pulled = list(pulled)
    return images_on(store, clock), store, clock


def wait_after(images, clock):
    """What the image waits after a pull that did not end with docker
    holding it, in seconds: it is asked for at no look before, and its tree
    held once it is over."""
    state, at = images.known[IMAGE]
    assert state == placement.AGAIN
    seconds = at - clock.t
    clock.t = at - 1
    assert images.state(*IMAGE) == (placement.WANTED, None) and images.known[IMAGE][0] == state
    clock.t = at
    images.state(*IMAGE)
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE)
    return seconds


ENDED = (placement.BOUND, "docker pull was ended after 315 s")
AWAY = (placement.PUT_OFF, "the pull of its enclave images gave way: order 7 of the node appeared")


def test_pulls_that_each_end_at_their_bound_wait_twice_as_long_each_time_up_to_four_hours(caplog):
    images, store, clock = pulling(caplog, *[ENDED] * 8)
    waits = []
    for _ in range(8):
        assert images.pull(*IMAGE) == (placement.AGAIN, ENDED[1])
        waits.append(wait_after(images, clock))
    assert waits == [300, 600, 1200, 2400, 4800, 9600, 14400, 14400] and len(store.pulls) == 8
    said = [m for m in caplog.messages if "its images are not pulled" in m]
    assert said == [f"The image {TREE}: its images are not pulled ({ENDED[1]}); it is looked at again in "
                    f"{seconds:.0f} s" for seconds in waits[:7]]
    assert not [m for m in caplog.messages if "is held" in m]


@pytest.mark.parametrize("between, waits", [
    ((placement.AGAIN, "the docker registry did not start"), [300, 600, 300, 300, 600]),
    (AWAY, [300, 600, 300, 1200, 2400])], ids=["ended otherwise", "given up for an order that appeared"])
def test_a_pull_between_two_that_end_at_their_bound(caplog, between, waits):
    images, store, clock = pulling(caplog, ENDED, ENDED, between, ENDED, ENDED)
    for seconds in waits:
        assert images.pull(*IMAGE)[0] == placement.AGAIN and wait_after(images, clock) == seconds
    assert images.pull(*IMAGE) == (placement.HELD, False) and images.unpulled == {}


def test_docker_refusing_an_image_is_final_at_the_second_pull_that_ends_so_300_s_after_the_first(caplog):
    why = "the enclave images were not pulled - unexpected EOF"
    images, store, clock = pulling(caplog, *[(placement.REFUSED, why)] * 3)
    assert images.pull(*IMAGE) == (placement.AGAIN, why)
    # A pull less than 300 s after the first leaves it to be asked for again.
    images.known[IMAGE] = (placement.HELD, HELD_IMAGE)
    clock.t += placement.IMAGE_AGAIN_SECONDS - 1
    assert images.pull(*IMAGE) == (placement.AGAIN, why)
    assert wait_after(images, clock) == placement.IMAGE_AGAIN_SECONDS
    assert images.pull(*IMAGE) == (placement.REFUSED, why)
    assert images.state(*IMAGE) == (placement.REFUSED, why) and len(store.pulls) == 3
    assert [m for m in caplog.messages if TREE in m] == [
        f"The image {TREE}: its images are not pulled ({why}); it is looked at again every 300 s",
        f"The image {TREE} is refused: {why}"]


def test_a_pull_docker_takes_between_two_it_refuses_leaves_the_second_the_first(caplog):
    refused = (placement.REFUSED, "the enclave images were not pulled - unexpected EOF")
    images, store, clock = pulling(caplog, refused, (placement.HELD, True), refused)
    assert images.pull(*IMAGE)[0] == placement.AGAIN and wait_after(images, clock) == 300
    assert images.pull(*IMAGE) == (placement.HELD, True)
    clock.t += placement.IMAGE_AGAIN_SECONDS
    assert images.pull(*IMAGE)[0] == placement.AGAIN
    # What a pull that failed again says stands anew after one that did not.
    assert len([m for m in caplog.messages if "its images are not pulled" in m]) == 2


def test_the_image_of_a_hand_over_is_held_while_its_requests_wait_for_a_further_pull(caplog):
    images, store, clock = pulling(caplog, ENDED)
    images.pull(*IMAGE)
    for _ in range(2):
        assert images.state(*IMAGE, ahead=True) == (placement.HELD, HELD_IMAGE)
        assert images.state(*IMAGE) == (placement.WANTED, None)
        assert images.pull(*IMAGE) == (placement.AGAIN, "its image is not held") and len(store.pulls) == 1
        clock.t += placement.IMAGE_AGAIN_SECONDS - 1
    # Its tree gone, it is asked for before every request's image.
    store.trees.discard(TREE)
    assert images.state(*IMAGE, ahead=True) == (placement.WANTED, None)
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE) and store.fetched == [("tree", TREE)]


def test_the_image_of_a_hand_over_is_held_while_a_request_of_it_waits_behind_another_trees_fetch(caplog):
    images, store, clock = pulling(caplog, ENDED)
    images.pull(*IMAGE)
    clock.t += placement.IMAGE_AGAIN_SECONDS
    release = store.hold[OTHER_TREE] = threading.Event()
    try:
        assert images.state(OTHER_TREE, COMPOSE, TRUSTEDZONE) == (placement.WANTED, None)
        # The wait over, a request of it has it asked for again.
        assert images.state(*IMAGE) == (placement.WANTED, None)
        assert images.known[IMAGE][0] == placement.WANTED and IMAGE in images.wanted
        assert images.state(*IMAGE, ahead=True) == (placement.HELD, HELD_IMAGE)
        store.trees.discard(TREE)
        assert images.state(*IMAGE, ahead=True) == (placement.WANTED, None)
    finally:
        release.set()
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE)


def test_the_images_of_a_network_are_one_in_the_process():
    assert placement.images_of("a network", LOG) is placement.images_of("a network", LOG)
    assert placement.images_of("a network", LOG) is not placement.images_of("another network", LOG)


# --------------------------------- the certified build the tree of an image holds

def looked_up():
    """(images, store, clock) of an image whose compose and tree are stored
    and whose certified build is not known; BUILD's compose not stored."""
    store, clock = Store(), Clock()
    store.composes = {COMPOSE: ("compose values", None)}
    store.remote[BUILD.compose] = ("the build's values", None)
    store.trees.add(TREE)
    store.builds.unknown.add(TREE)
    return images_on(store, clock), store, clock


def test_the_certified_build_of_a_tree_held_is_found_and_its_compose_fetched_before_the_image_is_held(caplog):
    caplog.set_level(logging.INFO)
    images, store, _ = looked_up()
    assert images.state(*IMAGE) == (placement.WANTED, None)
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE)
    assert store.builds.finds == [(TREE, TRUSTEDZONE)] and store.fetched == [("compose", BUILD.compose)]
    assert caplog.messages == [f"The image {TREE} is held: the requests of it are placed"]
    # Both known and stored, the image is held with no find and no fetch.
    again = images_on(store)
    assert again.state(*IMAGE) == (placement.HELD, HELD_IMAGE) and again.thread is None
    assert len(store.builds.finds) == 1 and len(store.fetched) == 1


def test_a_tree_that_holds_no_certified_build_is_refused(caplog):
    caplog.set_level(logging.INFO)
    images, store, clock = looked_up()
    store.builds.of[TREE] = certified_builds.NoBuild(NO_BUILD)
    images.state(*IMAGE)
    assert settled(images, TREE) == (placement.REFUSED, NO_BUILD)
    clock.t += placement.IMAGE_AGAIN_SECONDS
    assert images.state(*IMAGE) == (placement.REFUSED, NO_BUILD) and len(store.builds.finds) == 1
    assert images.pull(*IMAGE) == (placement.REFUSED, NO_BUILD) and store.pulls == []
    assert caplog.messages == [f"The image {TREE} is refused: {NO_BUILD}"]


def test_one_tree_is_judged_for_each_trustedzone_that_requests_of_it_name():
    images, store, _ = looked_up()
    store.builds.unknown.clear()
    store.composes[BUILD.compose] = store.remote[BUILD.compose]
    assert images.state(*IMAGE) == (placement.HELD, HELD_IMAGE)
    store.builds.of[TREE] = certified_builds.NoBuild(NO_BUILD)
    other = (TREE, COMPOSE, "another trustedzone")
    images.state(*other)
    end = time.monotonic() + 10
    while images.known[other][0] == placement.WANTED and time.monotonic() < end:
        time.sleep(0.01)
    assert images.known[other] == (placement.REFUSED, NO_BUILD) and images.known[IMAGE][0] == placement.HELD


@pytest.mark.parametrize("why, said", [
    (certified_builds.NotRead("1 of the 3 certified builds of it are not read"),
     "1 of the 3 certified builds of it are not read"),
    (OSError("the folder is not read"), "OSError('the folder is not read')")],
    ids=["a build not read", "a tree whose folder is not read"])
def test_an_image_whose_certified_build_is_not_known_is_asked_for_again_and_said_once(caplog, why, said):
    caplog.set_level(logging.INFO)
    images, store, clock = looked_up()
    store.builds.of[TREE] = why
    for _ in range(3):
        assert images.state(*IMAGE) == (placement.WANTED, None)
        assert settled(images, TREE) == (placement.WANTED, None)
        clock.t += placement.IMAGE_AGAIN_SECONDS
    assert len(store.builds.finds) == 3 and store.fetched == []
    assert caplog.messages == [f"The image {TREE}: its trustedzone's certified build is not known ({said}); it is looked "
                               f"at again every 300 s"]
    del store.builds.of[TREE]
    images.state(*IMAGE)
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE)


def fetched_by_none(store):
    store.remote.pop(BUILD.compose)


def refused_content(store):
    store.fetch_compose = raising(utils.ArchiveRefused(BUILD.compose, "a directory"))


def raising(error):
    def fetch(cid, deadline):
        raise error
    return fetch


@pytest.mark.parametrize("without, why, fetches", [
    (fetched_by_none, "it was not fetched", 3), (refused_content, None, 0)],
    ids=["not fetched", "content the node refuses"])
def test_an_image_whose_builds_compose_is_not_held_is_asked_for_again_and_said_once(caplog, without, why, fetches):
    caplog.set_level(logging.INFO)
    store, clock = Store(), Clock()
    store.composes = {COMPOSE: ("compose values", None)}
    store.remote[BUILD.compose] = ("the build's values", None)
    store.trees.add(TREE)
    without(store)
    images = images_on(store, clock)
    for _ in range(3):
        assert images.state(*IMAGE) == (placement.WANTED, None)
        assert settled(images, TREE) == (placement.WANTED, None)
        clock.t += placement.IMAGE_AGAIN_SECONDS
    why = why or str(utils.ArchiveRefused(BUILD.compose, "a directory"))
    assert caplog.messages == [f"The image {TREE}: the compose of its certified build {BUILD.tree} is not held ({why}); "
                               f"it is looked at again every 300 s"]
    assert store.fetched == [("compose", BUILD.compose)] * fetches


UNFIT = f"the compose of the certified build {BUILD.tree} its image tree holds is outside the form"
MARKED = (f"the CAS of every member asked refused the trustedzone of the certified build {BUILD.tree} its image tree "
          f"holds, for order 7")


def test_a_tree_whose_builds_compose_is_outside_the_form_is_kept_off_from_then_on_and_said_once(caplog):
    caplog.set_level(logging.INFO)
    store, clock = Store(), Clock()
    store.composes = {COMPOSE: ("compose values", None)}
    store.remote[BUILD.compose] = (None, "its compose (metadata1 field 3) is not in the form (rule environment)")
    store.trees.add(TREE)
    images = images_on(store, clock)
    assert images.kept_off(TREE, TRUSTEDZONE) is None
    for _ in range(3):
        assert images.state(*IMAGE) == (placement.WANTED, None)
        assert settled(images, TREE) == (placement.WANTED, None)
        assert images.kept_off(TREE, TRUSTEDZONE) == UNFIT
        clock.t += placement.IMAGE_AGAIN_SECONDS
    assert caplog.messages == [f"The image {TREE}: the node places on no request of it ({UNFIT})"]
    assert store.fetched == [("compose", BUILD.compose)]


def test_a_tree_held_whose_build_the_members_refused_is_not_said_to_be_placed_on(caplog):
    caplog.set_level(logging.INFO)
    images, _, _ = looked_up()
    images.refused_by_members(BUILD, 7)
    images.state(*IMAGE)
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE) and images.kept_off(TREE, TRUSTEDZONE) == MARKED
    assert caplog.messages == [f"The image {TREE} is held"]


@pytest.mark.parametrize("why", [MARKED, UNFIT], ids=["refused by the members", "its compose outside the form"])
def test_a_tree_is_kept_off_for_its_build_once_it_is_gone_too_until_the_list_holds_a_newer_build_of_the_image(why):
    """Another tree that holds the build is kept off with it; one whose
    build is not known, and the same tree under another trustedzone's name
    whose build is not, are not."""
    store = Store()
    images = images_on(store)
    store.builds.unknown |= {TREE, OTHER_TREE}
    images.refused_by_members(BUILD, 7) if why == MARKED else images.unfit.add(BUILD.compose)
    assert images.kept_off(TREE, TRUSTEDZONE) is None
    store.builds.unknown.clear()
    assert images.kept_off(TREE, TRUSTEDZONE) == images.kept_off(OTHER_TREE, TRUSTEDZONE) == why
    store.builds.unknown |= {TREE, OTHER_TREE}
    assert images.kept_off(TREE, TRUSTEDZONE) == why and images.kept_off(TREE, "another trustedzone") is None
    newer = certified_builds.Build(utils.unixfs_cid(b"a newer build's tree"), utils.unixfs_cid(b"its newer compose"))
    store.builds.newer[BUILD] = newer
    assert images.kept_off(TREE, TRUSTEDZONE) is None and images.kept_trees == {(OTHER_TREE, TRUSTEDZONE): BUILD}


def test_an_image_whose_digest_a_newer_build_gives_is_that_builds(caplog):
    images, store, _ = looked_up()
    images.state(*IMAGE)
    settled(images, TREE)
    newer = certified_builds.Build(utils.unixfs_cid(b"a newer build's tree"), utils.unixfs_cid(b"its compose"))
    store.composes[newer.compose] = ("the newer build's values", None)
    store.builds.of[TREE] = newer
    store.builds.unknown.add(TREE)
    assert images.state(*IMAGE) == (placement.WANTED, None)
    assert settled(images, TREE) == (placement.HELD, placement.HeldImage("compose values", "the newer build's values",
                                                                         newer))


def test_the_builds_of_the_names_asked_for_are_read_one_at_a_time_and_an_image_asked_for_goes_before_them():
    store = Store()
    images = images_on(store)
    store.trees.add(OTHER_TREE)
    store.composes[COMPOSE] = ("compose values", None)
    order, begun, asked = [], threading.Event(), threading.Event()
    store.builds.waiting = 3
    look, find = store.builds.look, store.builds.find

    def looking(name):
        order.append(name)
        if len(order) == 1:
            begun.set()
            asked.wait(10)
        return look(name)

    def finding(tree, name, deadline):
        order.append(tree)
        return find(tree, name, deadline)
    store.builds.look, store.builds.find = looking, finding
    store.builds.unknown.add(OTHER_TREE)
    images.look_at_builds(["a name", "another name"])
    assert begun.wait(10)
    images.look_at_builds(["a name"])
    images.state(OTHER_TREE, COMPOSE, TRUSTEDZONE)
    asked.set()
    assert settled(images, OTHER_TREE) == (placement.HELD, HELD_IMAGE)
    assert order == ["a name", OTHER_TREE, "a name", "a name", "another name"] and images.looks == []


class Ended(BaseException):
    """What no clause of a fetch or a look takes."""


def test_an_image_whose_fetch_ends_in_any_exception_is_asked_for_again_and_held(caplog):
    caplog.set_level(logging.INFO)
    store, clock = Store(), Clock()
    images = images_on(store, clock)
    store.answers[TREE] = Ended()
    images.state(*IMAGE)
    images.state(OTHER_TREE, COMPOSE, TRUSTEDZONE)
    assert settled(images, OTHER_TREE) == (placement.HELD, HELD_IMAGE)
    assert images.known[IMAGE] == (placement.AGAIN, clock.t + placement.IMAGE_AGAIN_SECONDS)
    assert f"The image {TREE} is not held (its fetch raised Ended()); it is fetched again in 300 s" in caplog.messages
    clock.t += placement.IMAGE_AGAIN_SECONDS
    store.answers[TREE] = True
    assert images.state(*IMAGE) == (placement.WANTED, None)
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE)


def test_a_look_at_the_builds_that_ends_in_any_exception_leaves_the_thread_to_the_next_name_and_image(caplog):
    caplog.set_level(logging.INFO)
    store = Store()
    images = images_on(store)
    look = store.builds.look

    def looking(name):
        if name == "a name":
            raise Ended()
        return look(name)
    store.builds.look = looking
    images.look_at_builds(["a name", "another name"])
    images.state(*IMAGE)
    assert settled(images, TREE) == (placement.HELD, HELD_IMAGE)
    assert images.looks == [] and store.builds.looked == ["another name"]
    assert caplog.messages.count("The certified builds of a name are not read (Ended()); they are read again at their "
                                 "next look") == 1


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


def test_a_request_whose_tree_holds_no_certified_build_is_never_placed(tmp_path):
    store = Store()
    store.builds.of[TREE] = certified_builds.NoBuild(NO_BUILD)
    net = net_with(tmp_path, store)
    request_id = net.add()
    net.chain.mine()
    taken(net)
    settled(net.held, TREE)
    assert taken(net, 2) == [] and net.placement.file.out[request_id][1] == NO_BUILD
    assert net.placement.order is None and net.queue.sends == {}


def test_a_request_whose_certified_build_is_not_read_is_not_now_and_placed_once_it_is(tmp_path):
    store = Store()
    store.builds.of[TREE] = certified_builds.NotRead("a build of its trustedzone is not read")
    net = net_with(tmp_path, store)
    clock = net.held.clock = Clock()
    request_id = net.add()
    net.chain.mine()
    taken(net)
    settled(net.held, TREE)
    assert taken(net, 2) == [] and kind_of(net, request_id) is None
    del store.builds.of[TREE]
    clock.t += placement.IMAGE_AGAIN_SECONDS
    taken(net)
    settled(net.held, TREE)
    assert taken(net) == [request_id]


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
