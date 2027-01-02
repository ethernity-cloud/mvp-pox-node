"""The certified builds of a trustedzone (certified_builds.py): the config
digest of an image tree's etny-trustedzone image by one rule, over registry
storages of real bytes; the registry's list read on from where it was read to
and kept in a file with each build's digest and what was found for each
request's tree; the build a request's tree holds, the newest of two that give
one digest, found only once every newer one it could be is read, none once
all are; a build not read resting, longer after each further read that
fails, and read again at once for an order's start; and the run of an order
whose certified build is not known from a placement, which finds it and
fetches its compose within its start time-out or ends."""
import hashlib
import io
import json
import logging
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3.exceptions import ContractLogicError, Web3RPCError

import certified_builds
import placement
import pox_client
import utils
from certified_builds import Build, CertifiedBuilds, NoBuild, NotRead
from placement_net import COMPOSE, Net
from placement_net import TREE as REQUEST_TREE
from placement_net import TRUSTEDZONE as REQUESTED
from test_order_run import (BUILD, BUILD_TEXT, CHALLENGE_TEXT, DEADLINE_PASSED, ORDER, REFUSED, TREE,  # noqa: F401
                            TRUSTEDZONE, agent, order_node, run)
from test_placement import kind_of, taken
from test_placement_images import Clock, Store, images_on, settled

LOG = logging.getLogger("test-certified-builds")
NAME = TRUSTEDZONE
REGISTRY = "0x" + "E1" * 20
MANIFEST, OCI_MANIFEST = certified_builds.MANIFEST_TYPES
INDEX, OCI_INDEX = certified_builds.INDEX_TYPES


def sha(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


CONFIG = sha(b"the image's config")
AMD64 = {"architecture": "amd64", "os": "linux"}


def manifest(config=CONFIG, **more):
    """An image manifest whose config's digest is `config`."""
    return {"schemaVersion": 2, "mediaType": MANIFEST,
            "config": {"mediaType": "application/vnd.docker.container.image.v1+json", "size": 7, "digest": config},
            "layers": [{"size": 3, "digest": sha(b"a layer")}], **more}


def text(document):
    return document if isinstance(document, bytes) else json.dumps(document).encode()


def blob(raw, digest=None):
    digest = digest or sha(raw)
    return {f"{certified_builds.REGISTRY_ROOT}/blobs/sha256/{digest[7:9]}/{digest[7:]}/data": raw}


def tree_files(top, *others):
    """{path: bytes} of a registry storage whose tag latest is the document
    `top`, the documents `others` stored beside it."""
    files = {certified_builds.TAG_LINK: sha(text(top)).encode()}
    for document in (top,) + others:
        files.update(blob(text(document)))
    return files


def index(*entries, **more):
    return {"schemaVersion": 2, "mediaType": INDEX, "manifests": list(entries), **more}


def entry(document=None, platform=AMD64, **more):
    """An entry of an index that names `document`, manifest() by default,
    with no platform where `platform` is None."""
    named = {"mediaType": MANIFEST, "size": 9, "digest": sha(text(document or manifest()))}
    return {**named, **({} if platform is None else {"platform": platform}), **more}


def reader(files):
    def read(path, most):
        if path not in files:
            raise FileNotFoundError(path)
        return files[path][:most + 1]
    return read


def digest_of(files):
    return certified_builds.image_digest(reader(files))


# --------------------------------------------------------------- the digest

def platform(**values):
    return {**AMD64, **values}


@pytest.mark.parametrize("files", [
    tree_files(manifest()), tree_files(manifest(mediaType=OCI_MANIFEST)),
    tree_files(index(entry()), manifest()), tree_files(index(entry(), mediaType=OCI_INDEX), manifest()),
    tree_files(index(entry(), entry(platform={"architecture": "arm64", "os": "linux", "variant": "v8"}),
                     entry(platform={"architecture": "amd64", "os": "windows", "os.version": "10.0"}),
                     entry(platform={"architecture": "unknown", "os": "unknown"})), manifest()),
    tree_files(text(manifest()).replace(b'"layers"', b'"annotations": ' + b"[" * 60 + b"]" * 60 + b', "layers"'))],
    ids=["an image manifest", "an OCI manifest", "an index of one entry", "an OCI index",
         "an index of other platforms beside it", "a value nested deep in a key not read"])
def test_the_digest_of_a_tree_is_the_config_digest_docker_runs_on_linux_amd64(files):
    assert digest_of(files) == CONFIG


INDEXED = manifest()
KEY = certified_builds.TAG_LINK
NO_DIGEST = {
    "no link": blob(text(manifest())),
    "no document": {KEY: sha(text(manifest())).encode()},
    "a link with a line end": {**tree_files(manifest()), KEY: sha(text(manifest())).encode() + b"\n"},
    "a link of another case": {**tree_files(manifest()), KEY: sha(text(manifest())).upper().encode()},
    "a document of other bytes": {**tree_files(manifest()),
                                  **blob(text(manifest(config=sha(b"another"))), sha(text(manifest())))},
    "a document above the bound": tree_files(text(manifest()) + b" " * certified_builds.MANIFEST_MAX_BYTES),
    "no JSON": tree_files(b"{"),
    "no UTF-8": tree_files(text(manifest()).replace(b"layers", b"layer\xff")),
    "a constant of no JSON": tree_files(text(manifest()).replace(b'"size": 7', b'"size": NaN')),
    "a list": tree_files(b"[]"),
    "schemaVersion 1": tree_files(manifest(schemaVersion=1)),
    "schemaVersion 2.0": tree_files(text(manifest()).replace(b'"schemaVersion": 2', b'"schemaVersion": 2.0')),
    "schemaVersion true": tree_files(manifest(schemaVersion=True)),
    "no mediaType": tree_files({key: value for key, value in manifest().items() if key != "mediaType"}),
    "a mediaType of another image": tree_files(manifest(mediaType="application/vnd.oci.image.config.v1+json")),
    "a manifest with manifests": tree_files(manifest(manifests=[])),
    "fsLayers": tree_files(manifest(fsLayers=[])),
    "fsLayers in an index": tree_files(index(entry(), fsLayers=[]), manifest()),
    "no config": tree_files({key: value for key, value in manifest().items() if key != "config"}),
    "a config that is a list": tree_files(manifest(config=None) | {"config": [["digest", CONFIG]]}),
    "a config with no digest": tree_files(manifest() | {"config": {"size": 7}}),
    "a config of sha512": tree_files(manifest(config="sha512:" + "ab" * 64)),
    "a config digest in upper case": tree_files(manifest(config="sha256:" + "AB" * 32)),
    "a key twice": tree_files(text(manifest()).replace(b'"layers"', b'"config": {}, "layers"')),
    "a key in another letter case": tree_files(text(manifest()).replace(b'"config"', b'"Config"')),
    "a config's key in another letter case": tree_files(text(manifest()).replace(b'"digest"', b'"Digest"', 1)),
    "a key twice in two letter cases": tree_files(text(manifest()).replace(b'"size": 7', b'"note": 1, "Note": 2')),
    "a key outside ASCII": tree_files(text(manifest()).replace(b'"layers"', '"layers\u017f"'.encode())),
    "nested past the bound": tree_files(text(manifest()).replace(
        b'"layers"', b'"annotations": ' + b"[" * 68 + b"]" * 68 + b', "layers"')),
    "an index with config": tree_files(index(entry(), config={}), manifest()),
    "an index with layers": tree_files(index(entry(), layers=[]), manifest()),
    "an index whose manifests are no list": tree_files(index() | {"manifests": {}}, manifest()),
    "an index of no entry": tree_files(index(), manifest()),
    "an index of two entries docker may pull": tree_files(index(entry(), entry()), manifest()),
    "an index with an entry of no platform beside it": tree_files(index(entry(), entry(platform=None)), manifest()),
    "an index with an entry of 386 beside it": tree_files(index(entry(), entry(platform=platform(
        architecture="386"))), manifest()),
    "an index whose one entry has no platform": tree_files(index(entry(platform=None)), manifest()),
    "an index whose entry states a variant": tree_files(index(entry(platform=platform(variant="v2"))), manifest()),
    "an index whose entry states AMD64": tree_files(index(entry(platform=platform(architecture="AMD64"))), manifest()),
    "an index whose platform is a number": tree_files(index(entry(platform=platform(os=7))), manifest()),
    "an index whose platform is outside ASCII": tree_files(index(entry(), entry(platform=platform(
        os="l\u0131nux"))), manifest()),
    "an index whose platform is a text": tree_files(index(entry(platform="linux/amd64")), manifest()),
    "an index whose entry names no digest": tree_files(index(entry() | {"digest": "latest"}), manifest()),
    "an index whose manifest is not there": tree_files(index(entry())),
    "an index of an index": tree_files(index(entry(index(entry()))), index(entry()), manifest()),
}


@pytest.mark.parametrize("files", NO_DIGEST.values(), ids=NO_DIGEST.keys())
def test_any_other_tree_gives_no_digest(files):
    with pytest.raises(certified_builds.NoDigest):
        digest_of(files)


def test_a_read_that_gives_no_answer_is_no_answer_of_the_rule():
    def read(path, most):
        raise ConnectionError("Kubo gave no answer")
    with pytest.raises(ConnectionError):
        certified_builds.image_digest(read)


# ------------------------------------------------- the registry, Kubo, the disk

def cid(name):
    return utils.unixfs_cid(name.encode())


class World:
    """The image registry's list of NAME, the node's directories and its
    Kubo, and a CertifiedBuilds over them: `certify(name)` appends a build
    whose tree's image has the config digest sha(name), or the files given,
    and `hold(name)` has the node hold a request's tree of that image. `asked`
    counts what was asked: the entries of the list read, the paths read
    through Kubo."""

    def __init__(self, folder):
        self.path = os.path.join(str(folder), "certified_builds.json")
        self.listing, self.remote, self.local = [], {}, {}
        self.silent = set()
        self.registry_away = False
        self.entries, self.paths = [], []
        self.clock = Clock()
        self.builds = self.new()

    def new(self, registry=REGISTRY):
        """A CertifiedBuilds of another process."""
        builds = CertifiedBuilds(self.path, registry, LOG, self.clock)
        builds.attach(self.listed, lambda tree: reader(self.local[tree]) if tree in self.local else None, self.open)
        return builds

    def certify(self, name, image=None, files=None):
        build = Build(cid(f"{name}'s tree"), cid(f"{name}'s compose"))
        self.listing.append(build)
        self.remote[build.tree] = tree_files(manifest(sha((image or name).encode()))) if files is None else files
        return build

    def hold(self, name, tree=None):
        tree = tree or cid(f"a request's tree of {name}")
        self.local[tree] = tree_files(manifest(sha(name.encode()), layers=[]))
        return tree

    def listed(self, name, index):
        assert name == NAME
        self.entries.append(index)
        if self.registry_away:
            raise ConnectionError("the RPC gave no answer")
        return self.listing[index] if index < len(self.listing) else None

    def open(self, path, seconds):
        assert 1 <= seconds <= certified_builds.BUILD_READ_SECONDS
        tree, _, inner = path[len("/ipfs/"):].partition("/")
        self.paths.append(tree)
        if tree in self.silent:
            raise TimeoutError("Kubo did not find it")
        if inner not in self.remote.get(tree, {}):
            raise FileNotFoundError(path)
        return io.BytesIO(self.remote[tree][inner])


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_the_build_of_a_requests_tree_is_the_listed_one_whose_image_it_holds(world, caplog):
    caplog.set_level(logging.INFO)
    builds = [world.certify(name) for name in ("first", "second", "third")]
    request = world.hold("second")
    assert world.builds.held(request, NAME) is None and world.builds.kept(request, NAME) is None
    assert world.builds.find(request, NAME) == builds[1]
    # The newest is read first, and none older than the one found.
    assert world.entries == [0, 1, 2, 3] and world.paths == [builds[2].tree] * 2 + [builds[1].tree] * 2
    assert world.builds.held(request, NAME) == world.builds.kept(request, NAME) == builds[1]
    assert caplog.messages == [f"The image registry lists 3 certified builds of {NAME}"]
    del world.entries[:], world.paths[:]
    assert world.builds.find(request, NAME) == builds[1] and world.entries == world.paths == []


def test_the_newest_build_as_another_is_the_last_of_the_list_read_to_give_its_image(world):
    first, other = world.certify("first"), world.certify("other")
    assert world.builds.newest_as(first, NAME) == first
    while world.builds.look(NAME):
        pass
    assert world.builds.newest_as(first, NAME) == first and world.builds.newest_as(other, NAME) == other
    newer = world.certify("a newer one", image="first")
    world.builds.grow(NAME)
    # Its own tree is not read: which image it holds is not known.
    assert world.builds.newest_as(first, NAME) == first
    world.builds.look(NAME)
    assert world.builds.newest_as(first, NAME) == newer and world.builds.newest_as(other, NAME) == other
    none = Build(cid("no build's tree"), cid("no build's compose"))
    assert world.builds.newest_as(none, NAME) == none and world.builds.newest_as(first, "another name") == first


def test_what_was_read_and_found_is_read_back_by_another_process_and_the_list_is_read_on_from_there(world):
    first = world.certify("first")
    second = world.certify("second", files={})
    request = world.hold("first")
    assert world.builds.find(request, NAME) == first
    del world.entries[:], world.paths[:]
    again = world.new()
    assert again.held(request, NAME) == first and again.kept(request, NAME) == first
    other = world.hold("first", tree=cid("another request's tree"))
    assert again.find(other, NAME) == first and world.entries == world.paths == []
    third = world.certify("third")
    assert again.find(world.hold("third"), NAME) == third
    assert world.entries == [2, 3] and set(world.paths) == {third.tree}
    assert second in world.listing


def test_of_two_builds_of_one_digest_the_newest_is_the_build_also_once_it_is_certified_later(world):
    older = world.certify("older", image="the image")
    request = world.hold("the image")
    assert world.builds.find(request, NAME) == older
    newer = world.certify("newer", image="the image")
    other = world.certify("other")
    assert world.builds.held(request, NAME) == older
    while world.builds.look(NAME):
        pass
    # Its tree is read: what was found before is looked up again.
    assert world.builds.held(request, NAME) is None and world.builds.kept(request, NAME) == older
    del world.entries[:], world.paths[:]
    assert world.builds.find(request, NAME) == newer and world.entries == world.paths == []
    assert world.builds.held(request, NAME) == newer and other in world.listing


@pytest.mark.parametrize("files", [None, {}, blob(b"x")], ids=["another image", "no image", "no link"])
def test_a_tree_that_gives_no_digest_or_none_of_the_builds_holds_no_certified_build(world, files):
    world.certify("first")
    world.certify("second", files={})
    request = world.hold("another image")
    if files is not None:
        world.local[request] = files
    with pytest.raises(NoBuild) as none:
        world.builds.find(request, NAME)
    assert str(none.value) == f"its image tree (metadata1 field 1) holds no certified build of the trustedzone {NAME}"
    assert world.builds.kept(request, NAME) is None
    # Another process that read every build before says so with no read.
    if files is None:
        del world.paths[:]
        with pytest.raises(NoBuild):
            world.new().find(request, NAME)
        assert world.paths == []


def test_a_tree_that_gives_no_digest_reads_neither_the_registry_nor_kubo(world):
    request = world.hold("x")
    world.local[request] = {}
    world.registry_away = True
    with pytest.raises(NoBuild):
        world.builds.find(request, NAME)
    assert world.entries == world.paths == []


def test_while_a_build_is_not_read_no_tree_is_said_to_hold_none_and_the_build_rests(world, caplog):
    caplog.set_level(logging.INFO)
    first, silent, third = (world.certify(name) for name in ("first", "silent", "third"))
    world.silent.add(silent.tree)
    request = world.hold("silent")
    with pytest.raises(NotRead, match=f"^1 of the 3 certified builds of {NAME} the image registry lists are not read$"):
        world.builds.find(request, NAME)
    # A request of a build that is read is served meanwhile.
    assert world.builds.find(world.hold("first"), NAME) == first
    for _ in range(2):
        with pytest.raises(NotRead):
            world.builds.find(request, NAME)
    assert world.paths.count(silent.tree) == 1
    said = [m for m in caplog.messages if silent.tree in m]
    assert said == [f"The certified build {silent.tree} of {NAME} was not read (Kubo did not find it); it is read "
                    f"again in 300 s, and a request whose image tree holds none of the others waits"]
    world.silent.clear()
    world.clock.t += certified_builds.BUILD_AGAIN_FIRST_SECONDS
    assert world.builds.find(request, NAME) == silent
    assert third in world.listing and len([m for m in caplog.messages if "was not read" in m]) == 1


def test_the_rest_of_a_build_not_read_doubles_up_to_its_most_by_build_and_begins_anew_in_the_next_process(world,
                                                                                                         caplog):
    caplog.set_level(logging.INFO)
    silent = world.certify("silent")
    world.silent.add(silent.tree)
    world.builds.look(NAME)
    rests = []
    for reads in range(1, 7):
        until, seconds = world.builds.rests[silent.tree]
        assert until == world.clock.t + seconds
        rests.append(seconds)
        world.clock.t = until - 1
        world.builds.look(NAME)
        assert world.paths.count(silent.tree) == reads
        world.clock.t = until
        world.builds.look(NAME)
        assert world.paths.count(silent.tree) == reads + 1
    assert rests == [300, 600, 1200, 2400, 3600, 3600]
    # Another build's rest stands by itself.
    stands, another = world.builds.rests[silent.tree], world.certify("another")
    world.silent.add(another.tree)
    world.builds.look(NAME)
    assert world.builds.rests == {silent.tree: stands, another.tree: (world.clock.t + 300, 300)}
    assert [m for m in caplog.messages if "was not read" in m] == [
        f"The certified build {tree} of {NAME} was not read (Kubo did not find it); it is read again in 300 s, and a "
        f"request whose image tree holds none of the others waits" for tree in (silent.tree, another.tree)]
    # In the next process each rests as after its first read, until it is read.
    again = world.new()
    again.look(NAME)
    again.look(NAME)
    assert {tree: seconds for tree, (_, seconds) in again.rests.items()} == {silent.tree: 300, another.tree: 300}
    world.silent.clear()
    world.clock.t += 300
    again.look(NAME)
    again.look(NAME)
    assert again.rests == {} and again.find(world.hold("silent"), NAME) == silent


def test_an_orders_start_reads_a_build_that_rests(world):
    silent = world.certify("silent")
    world.silent.add(silent.tree)
    request = world.hold("silent")
    with pytest.raises(NotRead):
        world.builds.find(request, NAME)
    world.silent.clear()
    assert world.builds.find(request, NAME, time.monotonic() + 60, resting=False) == silent


@pytest.mark.parametrize("step", ["a request's find", "the look ahead of the requests"])
def test_a_build_that_rests_is_read_at_once_where_the_node_has_come_to_hold_its_tree(world, step):
    silent = world.certify("silent")
    world.silent.add(silent.tree)
    request = world.hold("silent")
    with pytest.raises(NotRead):
        world.builds.find(request, NAME)
    assert world.paths == [silent.tree]
    # A directory that gives no digest leaves it resting.
    world.local[silent.tree] = {}
    assert world.builds.look(NAME) is False and world.paths == [silent.tree]
    world.local[silent.tree] = world.remote[silent.tree]
    if step == "the look ahead of the requests":
        world.builds.look(NAME)
        assert world.builds.newest(NAME, sha(b"silent")) == silent
    assert world.builds.find(request, NAME) == silent and world.paths == [silent.tree]


@pytest.mark.parametrize("bent", [
    {**tree_files(manifest()), KEY: b"sha256:12"}, {**tree_files(manifest()), **blob(b"{}", sha(text(manifest())))}],
    ids=["a link cut", "a document cut"])
def test_a_builds_file_that_is_not_what_its_name_or_digest_asks_for_is_read_again_later(world, bent):
    build = world.certify("first", files=bent)
    with pytest.raises(NotRead):
        world.builds.find(world.hold("first"), NAME)
    world.remote[build.tree] = tree_files(manifest(sha(b"first")))
    world.clock.t += certified_builds.BUILD_AGAIN_FIRST_SECONDS
    assert world.builds.find(world.hold("first"), NAME) == build


def test_a_build_whose_tree_the_node_holds_is_read_from_its_directory(world):
    build = world.certify("first")
    world.local[build.tree] = world.remote.pop(build.tree)
    assert world.builds.find(world.hold("first"), NAME) == build and world.paths == []


def test_a_registry_that_gives_no_answer_leaves_the_build_not_known_and_an_empty_list_too(world):
    request = world.hold("first")
    with pytest.raises(NotRead, match="^0 of the 0 certified builds"):
        world.builds.find(request, NAME)
    build = world.certify("first")
    world.registry_away = True
    with pytest.raises(NotRead) as why:
        world.builds.find(request, NAME)
    assert str(why.value) == (f"the image registry gave no list of the certified builds of {NAME} (the RPC gave no "
                              f"answer)")
    world.registry_away = False
    assert world.builds.find(request, NAME) == build


def test_a_deadline_that_passes_ends_the_find(world):
    world.certify("first")
    with pytest.raises(utils.DeadlinePassed):
        world.builds.find(world.hold("another"), NAME, time.monotonic() - 1)


class Slow(io.BytesIO):
    """A stream of Kubo whose first `slow` reads in the test each take
    `seconds`."""
    slow, seconds = 0, 0.0

    def read(self, size=-1):
        if Slow.slow > 0:
            Slow.slow -= 1
            threading.Event().wait(Slow.seconds)
        return super().read(size)


@pytest.fixture
def slow_kubo(world, monkeypatch):
    """The open_path of a Kubo of `world` whose first answer is read past a
    build's bound, which is 0.1 s here."""
    monkeypatch.setattr(Slow, "slow", 1)
    monkeypatch.setattr(Slow, "seconds", 0.2)
    monkeypatch.setattr(certified_builds, "BUILD_READ_SECONDS", 0.1)

    def opened(path, seconds):
        tree, _, inner = path[len("/ipfs/"):].partition("/")
        world.paths.append(tree)
        return Slow(world.remote[tree][inner])
    return opened


@pytest.fixture
def slow_world(world, slow_kubo):
    """`world` over slow_kubo; the clocks of its builds and of `images_over`
    one, which begins at time.monotonic()."""
    world.clock.t = time.monotonic()
    world.builds.open_path = slow_kubo
    return world


def images_over(world, build):
    """(images, store): placement.Images over the builds of `world` and a
    Store that holds every compose but the one of `build`, which it
    fetches."""
    store = Store()
    store.builds, store.trees = world.builds, world.local
    store.composes = {COMPOSE: ("compose values", None)}
    store.remote = {build.compose: ("the build's values", None)}
    return images_on(store, world.clock), store


def test_the_end_of_a_builds_own_time_is_a_build_not_read_and_no_end_of_the_find_or_the_look(slow_world, caplog):
    caplog.set_level(logging.INFO)
    world, request = slow_world, slow_world.hold("first")
    build = world.certify("first")
    with pytest.raises(NotRead, match="^1 of the 1 certified builds"):
        world.builds.find(request, NAME, time.monotonic() + 60)
    first_rest = certified_builds.BUILD_AGAIN_FIRST_SECONDS
    assert world.builds.rests == {build.tree: (world.clock.t + first_rest, first_rest)}
    assert [m for m in caplog.messages if "was not read" in m] == [
        f"The certified build {build.tree} of {NAME} was not read (the read of a certified build: the deadline "
        f"passed); it is read again in 300 s, and a request whose image tree holds none of the others waits"]
    Slow.slow = 1
    world.clock.t += first_rest
    assert world.builds.look(NAME) is False and Slow.slow == 0
    assert world.builds.find(request, NAME, time.monotonic() + 60, resting=False) == build


def test_the_end_of_the_callers_time_and_what_its_waits_gave_way_to_end_the_find(world, monkeypatch):
    world.certify("first")
    request = world.hold("first")
    monkeypatch.setattr(Slow, "slow", 1)
    monkeypatch.setattr(Slow, "seconds", 0.2)
    world.builds.open_path = lambda path, seconds: Slow(b"x")
    with pytest.raises(utils.DeadlinePassed):
        world.builds.find(request, NAME, time.monotonic() + 0.1)

    def gives_way(path, seconds):
        raise utils.WaitGaveWay("an order appeared")
    world.builds.open_path = gives_way
    for deadline in (None, time.monotonic() + 60):
        with pytest.raises(utils.WaitGaveWay):
            world.builds.find(request, NAME, deadline)
    assert world.builds.rests == {}


def test_an_image_whose_build_is_not_read_within_its_own_time_is_asked_for_again_and_held(slow_world, caplog):
    world, tree = slow_world, slow_world.hold("first")
    build = world.certify("first")
    images, store = images_over(world, build)
    for wait in (placement.IMAGE_AGAIN_SECONDS, 0):
        assert images.state(tree, COMPOSE, NAME) == (placement.WANTED, None)
        found = settled(images, tree, trustedzone=NAME)
        world.clock.t += wait
    # Its build's rest is over at the second ask.
    assert found == (placement.HELD, placement.HeldImage("compose values", "the build's values", build))
    assert store.fetched == [("compose", build.compose)]


@pytest.mark.parametrize("passes_in", ["the build's read", "the fetch of its compose"])
def test_an_image_whose_own_time_ends_while_its_build_is_read_is_asked_for_again_and_held(slow_world, monkeypatch,
                                                                                          caplog, passes_in):
    caplog.set_level(logging.INFO)
    world, tree = slow_world, slow_world.hold("first")
    build = world.certify("first")
    images, store = images_over(world, build)
    monkeypatch.setattr(certified_builds, "BUILD_READ_SECONDS", 60)
    if passes_in == "the build's read":
        monkeypatch.setattr(placement, "ORDER_FETCH_SECONDS", 0.1)
        said = "its trustedzone's certified build is not known (the read of a certified build: the deadline passed)"
    else:
        def passed(cid, deadline):
            raise utils.DeadlinePassed(f"the fetch of {cid}: the deadline passed")
        images.fetch_compose = passed
        said = (f"the compose of its certified build {build.tree} is not held (the fetch of {build.compose}: the "
                f"deadline passed)")
    assert images.state(tree, COMPOSE, NAME) == (placement.WANTED, None)
    assert settled(images, tree, trustedzone=NAME) == (placement.WANTED, None)
    assert f"The image {tree}: {said}; it is looked at again every 300 s" in caplog.messages
    monkeypatch.setattr(placement, "ORDER_FETCH_SECONDS", 60)
    images.fetch_compose = store.fetch_compose
    # A build the image's own time ended the read of does not rest.
    world.clock.t += placement.IMAGE_AGAIN_SECONDS
    assert images.state(tree, COMPOSE, NAME) == (placement.WANTED, None)
    assert settled(images, tree, trustedzone=NAME) == (placement.HELD, placement.HeldImage("compose values",
                                                                                           "the build's values", build))


def test_the_builds_are_read_ahead_one_a_look_the_newest_first(world):
    trees = [world.certify(name).tree for name in ("first", "second", "third")]
    assert [world.builds.look(NAME) for _ in range(4)] == [True, True, False, False]
    read = [tree for at, tree in enumerate(world.paths) if at == 0 or world.paths[at - 1] != tree]
    assert read == trees[::-1]
    del world.paths[:]
    request = world.hold("first")
    world.builds.find(request, NAME)
    assert world.paths == []
    world.registry_away = True
    assert world.builds.look(NAME) is False


def test_a_file_of_another_registry_and_one_that_is_not_of_the_form_are_read_anew(world, caplog):
    build = world.certify("first")
    request = world.hold("first")
    world.builds.find(request, NAME)
    assert world.new(REGISTRY.lower()).held(request, NAME) == build
    other = world.new("0x" + "e2" * 20)
    assert other.lists == {} and other.found == {} and caplog.messages == []
    with open(world.path, "w", encoding="utf-8") as file:
        file.write('{"registry": "' + REGISTRY.lower() + '", "lists": 7}')
    again = world.new()
    assert again.lists == {} and len([m for m in caplog.messages if "are read anew" in m]) == 1
    assert again.find(request, NAME) == build and world.new().held(request, NAME) == build


def test_the_composes_kept_are_those_of_the_builds_of_the_trees_the_node_holds(world):
    first, second = world.certify("first"), world.certify("second")
    held, gone = world.hold("first"), world.hold("second")
    world.builds.find(held, NAME), world.builds.find(gone, NAME)
    assert world.builds.composes() == {first.compose, second.compose}
    del world.local[gone]
    assert world.builds.composes() == {first.compose} and world.builds.kept(gone, NAME) is None
    assert world.new().found.keys() == {held}


def test_a_network_has_one_object_of_its_builds_and_another_registry_another(tmp_path):
    path = tmp_path / "certified_builds.json"
    builds = certified_builds.builds_of(path, REGISTRY, LOG)
    assert certified_builds.builds_of(path, REGISTRY.lower(), LOG) is builds
    assert certified_builds.builds_of(path, "0x" + "e2" * 20, LOG) is not builds


# ---------------------------------------------------------------- the agent

class Chain:
    """An RPC of replicas whose newest block is `head`, and the image
    registry on it: `listing` holds the builds certified, each in the block
    of `blocks` at its index. The replica that answers the header, the list
    and the record stands `behind[what]` blocks below the head: it answers a
    block past its own with no answer, the list past its end at a block with
    a revert, and the record of an image not recorded by then empty. The
    blocks the registry was asked at are in `asked`."""

    def __init__(self, head=1000):
        self.head = head
        self.listing, self.blocks, self.asked = [], [], []
        self.behind = {"header": 0, "list": 0, "record": 0}
        self.functions = SimpleNamespace(trustedZoneVersionsHash=self.versions, trustedZoneImageDetails=self.details)

    def certify(self, build):
        self.listing.append(build)
        self.blocks.append(self.head)

    def at(self, what, block):
        newest = self.head - self.behind[what]
        block = newest if block == "latest" else block
        self.asked.append((what, block))
        if block > newest:
            raise Web3RPCError("{'code': -32602, 'message': 'Unknown block number'}")
        return [build for build, certified in zip(self.listing, self.blocks) if certified <= block]

    def versions(self, name, version, index):
        assert version == "v3"

        def call(block_identifier="latest"):
            listed = self.at("list", block_identifier)
            if index >= len(listed):
                raise ContractLogicError("Reverted 0x", data="0x")
            return listed[index].tree
        return SimpleNamespace(call=call)

    def details(self, tree):
        def call(block_identifier):
            composes = {build.tree: build.compose for build in self.at("record", block_identifier)}
            return ("a certificate", composes[tree]) if tree in composes else ("", "")
        return SimpleNamespace(abi={"outputs": [{"name": "certPublicKey"}, {"name": "dockerComposeHash"}]}, call=call)

    def header(self):
        return pox_client.Header(self.head - self.behind["header"], 0)

    def at_or_past(self, number):
        return pox_client.PoxClient.at_or_past(self, number)


def registry_node(agent, monkeypatch, chain, images=None):
    """A handle that reads the image registry of `chain`, the network's
    images `images`."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOG
    node._EtnyPoXNode__network = "this network"
    node._EtnyPoXNode__network_config = SimpleNamespace(rpc_delay=0)
    node._EtnyPoXNode__image_registry = node._EtnyPoXNode__pox_client = chain
    monkeypatch.setattr(placement, "_images", {} if images is None else {"this network": images})
    return node


def test_the_agent_reads_an_entry_and_its_record_at_one_block_at_or_past_the_last_passs_until_it_reverts(
        agent, monkeypatch):  # noqa: F811
    chain = Chain()
    chain.certify(Build("a tree", "a compose"))
    node = registry_node(agent, monkeypatch, chain)
    at = node._EtnyPoXNode__certified_build_at
    assert at(NAME, 0) == ("a tree", "a compose") and at(NAME, 1) is None
    assert chain.asked == [("list", 1000), ("record", 1000), ("list", 1000)]
    images = placement.images_of("this network", LOG)
    images.judging(1001)
    images.judging(900)
    with pytest.raises(pox_client.NotYet, match="^the head 1000 is below block 1001$"):
        at(NAME, 0)
    chain.head = 1001
    assert at(NAME, 1) is None and chain.asked[3:] == [("list", 1001)]
    chain.behind["list"] = 1
    with pytest.raises(Web3RPCError):
        at(NAME, 1)


@pytest.fixture
def requested(agent, monkeypatch, tmp_path, world):  # noqa: F811
    """The placement's passes over requests of the image (REQUEST_TREE,
    COMPOSE), whose tree, held, holds the image of `world`'s build "own",
    the list read by the agent over a Chain whose head is the net's:
    `certify(name)`, `add()` a request, `look()` a pass and the end of the
    fetches it asked, IMAGE_AGAIN_SECONDS after the one before."""
    net, chain, store = Net(tmp_path), Chain(), Store()
    store.builds, store.trees = world.builds, world.local
    store.composes = {COMPOSE: ("compose values", None)}
    world.clock.t = time.monotonic()
    images = net.held = images_on(store, world.clock)
    net.placement = net.new_placement()
    node = registry_node(agent, monkeypatch, chain, images)
    world.hold("own", tree=REQUEST_TREE)
    world.builds.attach(node._EtnyPoXNode__certified_build_at,
                        lambda tree: reader(world.local[tree]) if tree in world.local else None, world.open)

    def certify(name):
        net.chain.mine()
        chain.head = net.chain.head
        build = world.certify(name)
        chain.certify(build)
        store.remote[build.compose] = ("the build's values", None)
        return build

    def add():
        request_id = net.add()
        net.chain.mine()
        return request_id

    def look():
        chain.head = net.chain.head
        found = taken(net)
        if images.thread is not None:
            images.thread.join(10)
        world.clock.t += placement.IMAGE_AGAIN_SECONDS
        return found
    return SimpleNamespace(net=net, chain=chain, images=images, certify=certify, add=add, look=look)


@pytest.mark.parametrize("what", ["header", "list", "record"])
def test_a_request_judged_while_the_replica_that_answers_is_behind_its_builds_certification_waits_and_is_placed_on(
        requested, world, what):
    requested.certify("older")
    requested.look()
    build = requested.certify("own")
    request_id = requested.add()
    requested.chain.behind[what] = requested.net.chain.head - requested.chain.blocks[1] + 1
    for _ in range(3):
        assert requested.look() == [] and kind_of(requested.net, request_id) is None
    assert [tree for tree, *_ in world.builds.lists.get(REQUESTED, ())] in ([], [world.listing[0].tree])
    requested.chain.behind[what] = 0
    requested.look()
    assert requested.look() == [request_id]
    assert world.builds.kept(REQUEST_TREE, REQUESTED) == build and world.new().lists == world.builds.lists


def test_an_image_refused_for_no_build_of_the_list_is_judged_anew_once_the_list_has_grown_and_not_before(requested,
                                                                                                        world):
    requested.certify("older")
    first = requested.add()
    requested.look()
    assert requested.look() == [] and kind_of(requested.net, first) == placement.OUT
    asked = len(requested.chain.asked)
    second = requested.add()
    assert requested.look() == [] and kind_of(requested.net, second) == placement.OUT
    assert len(requested.chain.asked) == asked
    requested.certify("own")
    third = requested.add()
    world.builds.look(REQUESTED)
    requested.look()
    assert requested.look() == [third]


def test_a_build_whose_record_names_no_compose_is_read_again_and_holds_back_the_requests_of_its_image_alone(world):
    bare = world.certify("bare")
    world.listing[0] = bare._replace(compose="")
    other = world.certify("other")
    request, beside = world.hold("bare"), world.hold("other")
    for builds in (world.builds, world.builds, world.new()):
        with pytest.raises(NotRead, match=f"^the image registry's record of the certified build {bare.tree} names no "
                                          f"compose$"):
            builds.find(request, NAME)
        assert builds.held(request, NAME) is None and builds.find(beside, NAME) == other
    world.listing[0] = bare
    assert builds.find(request, NAME) == builds.held(request, NAME) == bare
    assert world.new().lists[NAME][0][1] == bare.compose


def test_a_build_kept_with_no_compose_by_an_earlier_read_is_not_held(world):
    build = world.certify("first")
    request = world.hold("first")
    world.builds.find(request, NAME)
    kept = json.loads(Path(world.path).read_text())
    kept["lists"][NAME][0][1] = kept["found"][request][NAME][1] = ""
    Path(world.path).write_text(json.dumps(kept))
    again = world.new()
    assert again.held(request, NAME) is None and again.kept(request, NAME) is None and again.composes() == set()
    assert again.find(request, NAME) == build and world.new().held(request, NAME) == build


def write_tree(folder, files):
    for path, raw in files.items():
        file = folder.joinpath(*path.split("/"))
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(raw)


def test_the_agent_reads_a_tree_it_holds_from_its_directory_and_takes_no_directory_for_a_file(agent, tmp_path):  # noqa: F811,E501
    node = object.__new__(agent.EtnyPoXNode)
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    write_tree(tmp_path / TREE, tree_files(manifest()))
    assert node._EtnyPoXNode__tree_reader(TREE) is None
    utils.record_extracted_image_tree(str(tmp_path), TREE)
    read = node._EtnyPoXNode__tree_reader(TREE)
    assert certified_builds.image_digest(read) == CONFIG
    assert len(read(KEY, 9)) == 10
    for path in ("docker", KEY + "/below", "docker/none"):
        with pytest.raises(FileNotFoundError):
            read(path, 9)


@pytest.fixture
def unknown(agent, monkeypatch, tmp_path, world):  # noqa: F811
    """(node, base, events, results, world) of an order another party placed:
    TREE, held, holds the image of `world`'s build "certified", whose compose
    is BUILD_TEXT; neither the build nor its compose is known."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    (base / BUILD.compose).unlink()
    write_tree(base / TREE, tree_files(manifest(sha(b"certified"))))
    world.certify("older")
    world.listing.append(Build(cid("certified's tree"), BUILD.compose))
    world.remote[world.listing[1].tree] = tree_files(manifest(sha(b"certified")))
    node._EtnyPoXNode__certified_builds = builds = world.new()
    builds.attach(world.listed, node._EtnyPoXNode__tree_reader, world.open)
    node.fetched = []

    def fetch_compose(name, deadline):
        assert 0 < deadline - time.monotonic() <= 900
        node.fetched.append(name)
        if len(node.fetched) > 1:
            (base / name).write_bytes(BUILD_TEXT.encode())
    node._EtnyPoXNode__placement_fetch_compose = fetch_compose
    monkeypatch.setattr(agent.time, "sleep", lambda seconds: None)
    return node, base, events, results, world


def test_an_order_another_party_placed_has_its_certified_build_found_and_its_compose_fetched(unknown, caplog):
    caplog.set_level(logging.INFO)
    node, base, events, results, world = unknown
    run(node)
    assert results == [] and events[-1][:2] == ("start", TREE)
    assert node.fetched == [BUILD.compose] * 2
    assert node._EtnyPoXNode__certified_builds.held(TREE, NAME).compose == BUILD.compose
    assert f"Order {ORDER}: the certified build of {NAME} its image tree {TREE} holds is looked up within its start " \
           f"time-out" in caplog.messages
    # Known and stored, it is read with no fetch, by another process too.
    del node.fetched[:], world.entries[:], world.paths[:], events[:]
    node._EtnyPoXNode__certified_builds = world.new()
    run(node)
    assert events[-1][:2] == ("start", TREE) and node.fetched == world.entries == world.paths == []


def test_an_order_whose_tree_holds_no_certified_build_is_refused_before_its_files_are_fetched(unknown):
    node, base, events, results, world = unknown
    write_tree(base / TREE, tree_files(manifest(sha(b"another image"))))
    run(node)
    assert results == [(ORDER, REFUSED + f"its image tree (metadata1 field 1) holds no certified build of the "
                               f"trustedzone {NAME}")]
    assert events == [] and node.fetched == [] and not (base / "orders").exists()


def test_an_order_whose_certified_build_is_not_read_by_its_start_time_out_ends_as_one_that_did_not_start(
        agent, monkeypatch, unknown, caplog):  # noqa: F811
    caplog.set_level(logging.INFO)
    node, base, events, results, world = unknown
    world.silent.add(world.listing[1].tree)
    clock = [time.monotonic()]
    stepped = SimpleNamespace(time=time.time, monotonic=lambda: clock[0],
                              sleep=lambda seconds: clock.__setitem__(0, clock[0] + 100))
    for module in (agent, utils, certified_builds):
        monkeypatch.setattr(module, "time", stepped)
    run(node)
    assert results == [(ORDER, DEADLINE_PASSED)]
    assert events == [] and node.fetched == [] and world.paths.count(world.listing[1].tree) > 3
    assert len([m for m in caplog.messages if "its certified build is not known" in m]) == 1
    assert [m for m in caplog.messages if m.startswith(f"Order {ORDER}: its certified build was not read (")]


def test_a_builds_own_time_that_ends_in_an_orders_start_is_not_the_orders(unknown, slow_kubo, caplog):
    node, base, events, results, world = unknown
    node._EtnyPoXNode__certified_builds.open_path = slow_kubo
    run(node)
    assert results == [] and events[-1][:2] == ("start", TREE) and Slow.slow == 0
    assert len([m for m in caplog.messages if "its certified build is not known" in m]) == 1


@pytest.mark.parametrize("fetch, stored", [
    (utils.ArchiveRefused(BUILD.compose, "a directory"), None), (None, b"services:\n  web:\n")],
    ids=["content the node refuses", "outside the form"])
def test_an_order_whose_builds_compose_gives_no_environment_ends_as_one_that_did_not_start(
        unknown, monkeypatch, fetch, stored):
    node, base, events, results, world = unknown
    compose = BUILD.compose if stored is None else utils.unixfs_cid(stored)
    world.listing[1] = Build(world.listing[1].tree, compose)

    def fetch_compose(name, deadline):
        if fetch is not None:
            raise fetch
        (base / name).write_bytes(stored)
    node._EtnyPoXNode__placement_fetch_compose = fetch_compose
    run(node)
    assert results == [(ORDER, f"Order {ORDER}: Task execution failed, the compose of its trustedzone's certified build "
                               f"{world.listing[1].tree} gives no environment")]
    assert events == []


def test_the_handle_asks_for_its_trustedzones_builds_at_its_start_and_once_an_interval(agent, monkeypatch):  # noqa: F811
    asked, clock = [], Clock()
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOG
    node._EtnyPoXNode__network = "a network of builds"
    node._EtnyPoXNode__trustedzones = {NAME: "dcap"}
    monkeypatch.setattr(agent.placement, "images_of", lambda network, logger: SimpleNamespace(
        look_at_builds=lambda names: asked.append((network, list(names)))))
    monkeypatch.setattr(agent, "time", SimpleNamespace(monotonic=clock))
    for seconds in (0, 1, agent.INTEGRATION_TEST_REGISTRY_CHECK_SECONDS - 2, 1):
        clock.t += seconds
        node._EtnyPoXNode__look_at_builds()
    assert asked == [("a network of builds", [NAME])] * 2
