"""The watch of a bounded get's swarm pin and the holds of trees whose fetch
a deadline ended (utils.Storage._download_through_kubo, local_size,
pin_add_watched, download, download_many, fetch_of, hold_tree,
release_tree_hold, _pass_tree_holds, collect_garbage, _release_pin).

The pin's watch reads the bytes of the object's own DAG Kubo holds every
PIN_WATCH_SECONDS by the agent's walk of its blocks (local_size: block/stat
of a raw block, block/get of a dag-pb block, each with offline=true, each
block asked once) and ends the pin as at the object's bound where they pass
FetchLimit.pin_allowance. The DAGs of 67,108,864
bytes in 259 blocks (a DAG of 67,121,797 bytes) and of 1,024,000 bytes in
1,001 blocks (a DAG of 1,072,897 bytes), as Kubo 0.43.1 adds them, stay
within the allowance of a bound of their content's size.

A tree whose fetch a deadline ended is held by an MFS reference of its root
in TREE_HOLD_FOLDER; the pins the fetches made are released, the agent's
garbage collection runs beside the holds and collects everything else. One
pass bounds the holds, before every collection and before a hold is made:
it lists them in Kubo, ends those past their age, those whose name is no
hold's or states a time ahead of the clock, those whose tree's local bytes
(the same walk, ended once its count passes TREE_HOLDS_MAX_BYTES) are not
read within the pass's bound in all (TREE_HOLDS_PASS_SECONDS) or pass
TREE_HOLDS_MAX_BYTES alone, and then the oldest while more than
TREE_HOLDS_MAX stand or their bytes pass TREE_HOLDS_MAX_BYTES together; a
new hold is made only after that pass and only where its own tree's bytes
are read and fit. The end of every fetch of a held tree, of either kind and
whatever that end, ends its holds, but the end by its deadline of a
directory's fetch, which makes the tree's hold anew; a later fetch of the
tree fetches only the blocks the hold kept. Every taker of the holds' lock
waits for it at most TREE_HOLDS_PASS_SECONDS.

Kubo here is a stand-in over trees of real blocks (dag_blocks: a dag-pb
root that links raw leaves, each with its CID), which answers block/stat
and block/get as dag_blocks.BlockKubo does (Kubo 0.43.1; a call
that waits past its `timeout` option answers `context deadline exceeded`
then; a call made to give no answer waits the time-out its request was
given, Kubo's and KUBO_ANSWER_MARGIN_SECONDS, and raises requests'
ReadTimeout; a files/stat that carries with-local raises), and files/cp, files/rm,
files/ls, files/mkdir, pin/ls, pin/rm and repo/gc as Kubo 0.43.1 answered
them (a referenced tree's local blocks kept through repo/gc while an
unpinned file is collected; after files/rm a repo/gc leaves the tree's root
block alone; files/cp fetches nothing; files/ls answers Entries with Name
and Hash), and keeps through repo/gc every local block of a referenced
tree, whenever it was fetched (the blocks a pin fetched after the files/cp
were kept through a collection); pin/add streams as
test_pin_add_watched's stand-in streams it, fetching blocks of the tree at
each progress line. The suite runs no Kubo. The watch's and the holds'
tests run the real pin_add_watched, download, download_many, fetch_of and
collect_garbage on the real clock with PIN_WATCH_SECONDS,
DOWNLOAD_PIN_STALL_SECONDS and TREE_HOLDS_PASS_SECONDS set small, but the
test of the pass's bound, which runs on a clock the test holds (the
agent's time.monotonic and the stand-in's waits). The same on Windows and
on POSIX."""
import json
import logging
import threading
import time

import pytest
import requests

import utils
from dag_blocks import Blocks, BlockKubo, content, file_dag, many_links_tree
from utils import FetchLimit, Storage

LOGGER = logging.getLogger("tree-holds")


class Answer:
    """A streamed answer of Kubo's API: `lines` (JSON objects), each one
    every `every` seconds, read with iter_lines; a closed answer raises at
    its next line, as requests does."""

    def __init__(self, lines, every=0.0):
        self.lines, self.every = lines, every
        self.closed = threading.Event()

    def iter_lines(self):
        for line in self.lines:
            if self.closed.wait(self.every):
                raise ConnectionError("the answer was closed")
            yield json.dumps(line).encode()

    def close(self):
        self.closed.set()


class Pinning:
    """pin/add's streamed answer (progress=true) over `kubo`: every `every`
    seconds `per_line` blocks of `cid` are fetched and a progress line given,
    for at most `blocks` blocks; where the tree is then whole it is pinned
    and the pin's line given, and otherwise no line comes until the answer
    is closed (a pin that fetches nothing more), after which the read
    raises, as requests does."""

    def __init__(self, kubo, cid, blocks, every, per_line=1):
        self.kubo, self.cid, self.blocks, self.every, self.per_line = kubo, cid, blocks, every, per_line
        self.closed = threading.Event()

    def iter_lines(self):
        fetched = 0
        while fetched < self.blocks and not self.kubo.whole(self.cid):
            if self.closed.wait(self.every):
                raise ConnectionError("the answer was closed")
            fetched += self.kubo.fetch(self.cid, min(self.per_line, self.blocks - fetched))
            yield json.dumps({"Progress": self.kubo.held_of(self.cid)}).encode()
        if self.kubo.whole(self.cid):
            self.kubo.pins.add(self.cid)
            yield json.dumps({"Pins": [self.cid]}).encode()
            return
        self.closed.wait(30)
        raise ConnectionError("the answer was closed")

    def close(self):
        self.closed.set()


class Kubo(BlockKubo):
    """Kubo 0.43.1's API over trees of real blocks: `shapes` {label: [the
    bytes of its root block, the bytes of each of its raw leaves]}, each
    tree a dag-pb root (dag_blocks.Blocks.node, padded to its bytes) that
    links its leaves, their content made of the label; `tree[label]` is its
    root's CID and `order[cid]` its blocks, the root first. `held` names the
    blocks the repository holds (none at first), `pins` the recursive pins,
    `mfs` {MFS path: cid} under the folders `folders`, and `loose` unpinned
    objects of no tree. Every command is appended to `commands`, and
    (command, its argument) to `asked`; block/stat and block/get answer as
    dag_blocks.BlockKubo does (each also in `calls`), `seconds` and
    `errors` among it; repo/gc removes every block that is not reached from
    a pin or an MFS reference through blocks held, but each tree's root
    block, and every loose object, and records in `collected` the holds and
    their trees' counted bytes it found. files/rm of an MFS path in
    `rm_raises` answers an error. A command of `silent_commands`, and a
    block call of a CID of `silent`, gives no answer: it waits the
    time-out its request was given and raises requests' ReadTimeout. The
    time.monotonic() of each command is in `times`. pin/add fetches
    `serving` {cid: blocks}
    blocks of a tree a pin, `per_line` blocks every `every` seconds
    (Pinning)."""

    def __init__(self, shapes):
        blocks = Blocks()
        self.tree, self.order = {}, {}
        for label, sizes in shapes.items():
            leaves = [blocks.raw(content(f"{label} {index}", size)) for index, size in enumerate(sizes[1:])]
            root = blocks.node([(f"f{index}", leaf) for index, leaf in enumerate(leaves)], size=sizes[0])
            self.tree[label] = root
            self.order[root] = [root] + leaves
        super().__init__(blocks, held=())
        self.pins = set()
        self.mfs = {}
        self.folders = set()
        self.loose = {"bafkreifuoyoawnnlfzowa5mx7y3jnks7d52c3ksnosezvazwyqjuf2sutq"}
        self.commands = []
        self.asked = []
        self.times = []
        self.silent_commands = set()
        self.collected = []
        self.rm_raises = set()
        self.serving = {}
        self.every = 0.01
        self.per_line = 1

    def roots(self, *labels):
        return [self.tree[label] for label in labels]

    def counted(self, cid):
        """The bytes the walk counts of `cid` over the blocks held."""
        return self.blocks.counted(cid, self.held)

    def held_of(self, cid):
        return sum(1 for block in self.order[cid] if block in self.held)

    def fetch(self, cid, blocks):
        """Fetches up to `blocks` blocks of `cid` the repository does not
        hold, the root first; returns how many it fetched."""
        missing = [block for block in self.order[cid] if block not in self.held][:blocks]
        self.held.update(missing)
        return len(missing)

    def whole(self, cid):
        return all(block in self.held for block in self.order[cid])

    def held_bytes(self):
        """(the trees the holds name, the counted bytes of those trees)."""
        trees = held(self)
        return trees, sum(self.counted(cid) for cid in trees)

    def __call__(self, command, params=None, stream=False, timeout=None, session=None, **kwargs):
        self.commands.append(command)
        self.asked.append((command, (params or {}).get("arg")))
        self.times.append(time.monotonic())
        return super().__call__(command, params, stream, timeout, session, **kwargs)

    def other(self, command, params, stream, timeout):
        if command in self.silent_commands:
            time.sleep(timeout)
            raise requests.exceptions.ReadTimeout(f"Read timed out. (read timeout={timeout})")
        if command == "files/mkdir":
            assert params["parents"] == "true"
            self.folders.add(params["arg"])
            return ""
        if command == "files/ls":
            folder = params["arg"]
            if folder not in self.folders:
                raise Exception(f"IPFS API error: files/ls 500 - file does not exist")
            return {"Entries": [{"Name": path.rsplit("/", 1)[-1], "Type": 1, "Size": 0, "Hash": cid}
                                for path, cid in sorted(self.mfs.items()) if path.rsplit("/", 1)[0] == folder]}
        if command == "files/cp":
            source, target = params["arg"]
            assert params["parents"] == "true" and source.startswith("/ipfs/")
            self.folders.add(target.rsplit("/", 1)[0])
            self.mfs[target] = source[len("/ipfs/"):]
            return ""
        if command == "files/rm":
            assert params["recursive"] == "true" and params["force"] == "true"
            if params["arg"] in self.rm_raises:
                raise Exception("IPFS API error: files/rm 500 - context deadline exceeded")
            self.mfs = {path: cid for path, cid in self.mfs.items()
                        if path != params["arg"] and not path.startswith(params["arg"] + "/")}
            return ""
        if command == "pin/ls":
            if params["arg"] not in self.pins:
                raise Exception(f"IPFS API error: pin/ls 500 - path '{params['arg']}' is not pinned")
            return {"Keys": {params["arg"]: {"Type": "recursive"}}}
        if command == "pin/add":
            assert stream and params["progress"] == "true"
            return Pinning(self, params["arg"], self.serving.get(params["arg"], 0), self.every, self.per_line)
        if command == "pin/rm":
            if params["arg"] not in self.pins:
                raise Exception(f"IPFS API error: pin/rm 500 - not pinned or pinned indirectly")
            self.pins.discard(params["arg"])
            return {"Pins": [params["arg"]]}
        if command == "repo/gc":
            self.collected.append(self.held_bytes())
            kept = {root for root in self.order if root in self.held}
            for root in self.pins | set(self.mfs.values()):
                kept.update(self.blocks.reached(root, self.held))
            self.held &= kept
            self.loose = set()
            return Answer([{"Key": {"/": "removed"}}])
        raise AssertionError(f"no stand-in for {command}")


class Cache:
    """The pin cache: the CIDs whose fetch ended with their content."""

    def __init__(self):
        self.named = set()

    def add(self, cid):
        self.named.add(cid)

    def contains(self, cid):
        return cid in self.named


def kubo_storage(kubo):
    """A connected Storage built without __init__ whose Kubo is `kubo`."""
    storage = Storage.__new__(Storage)
    storage.logger = LOGGER
    storage.api_up = True
    storage.cache = Cache()
    storage._api_call = kubo
    return storage


def fetching(storage, kubo, blocks):
    """Storage.download standing in for the agent's: one attempt fetches
    `blocks` {cid: the blocks an attempt fetches} of the tree; a tree then
    whole is pinned by this fetch (`made`) and named in the pin cache, as a
    fetch with its content is; one not whole ends at the deadline."""
    fetched = {}

    def download(data, kind, made, timed_out, deadline, limit):
        fetched[data] = fetched.get(data, 0) + kubo.fetch(data, blocks[data])
        if not kubo.whole(data):
            raise utils.DeadlinePassed(f"the fetch of {data}: the deadline passed")
        if data not in kubo.pins:
            kubo.pins.add(data)
            made.add(data)
        storage.cache.add(data)

    storage.download = download
    return fetched


def held(kubo):
    """The trees the holds name, in the order of their names."""
    return [cid for path, cid in sorted(kubo.mfs.items()) if path.startswith(utils.TREE_HOLD_FOLDER + "/")]


def ended_at_the_deadline(storage, cid):
    with pytest.raises(utils.DeadlinePassed):
        storage.download_many([cid], utils.DIRECTORY_KIND)


def test_two_trees_their_deadline_ended_are_held_their_pins_released_and_the_collection_runs():
    kubo = Kubo({"A": [655, 1000, 1000], "B": [655, 2000, 2000, 2000, 2000]})
    a, b = kubo.roots("A", "B")
    storage = kubo_storage(kubo)

    def download(data, kind, made, timed_out, deadline, limit):
        kubo.fetch(data, 3)
        if data == a:
            # Its pin landed and its get ended at the deadline.
            kubo.pins.add(data)
            made.add(data)
        raise utils.DeadlinePassed(f"the fetch of {data}: the deadline passed")

    storage.download = download
    ended_at_the_deadline(storage, a)
    ended_at_the_deadline(storage, b)
    assert sorted(held(kubo)) == sorted([a, b]) and kubo.pins == set()
    assert storage.collect_garbage() is True and "repo/gc" in kubo.commands
    assert {cid: kubo.counted(cid) for cid in (a, b)} == {a: 2655, b: 4655}
    assert kubo.loose == set()


def hold_named(kubo, at, cid):
    """A hold made at `at` (time.time(), whole seconds), as an earlier fetch,
    or an earlier process, left it."""
    kubo.folders.add(utils.TREE_HOLD_FOLDER)
    kubo.mfs[f"{utils.TREE_HOLD_FOLDER}/{int(at)}-{cid}"] = cid


def test_the_holds_are_bounded_in_count_the_oldest_ending_first(monkeypatch):
    monkeypatch.setattr(utils, "TREE_HOLDS_MAX", 2)
    kubo = Kubo({"A": [655, 100], "B": [655, 100], "C": [655, 100, 100]})
    a, b, c = kubo.roots("A", "B", "C")
    storage = kubo_storage(kubo)
    fetching(storage, kubo, {c: 2})
    now = time.time()
    hold_named(kubo, now - 200, a)
    hold_named(kubo, now - 100, b)
    for cid in (a, b):
        kubo.fetch(cid, 2)
    ended_at_the_deadline(storage, c)
    assert held(kubo) == [b, c]
    assert storage.collect_garbage() is True
    assert kubo.counted(a) == 655 and kubo.counted(b) == 755 and kubo.counted(c) == 755


def test_the_holds_are_bounded_in_the_bytes_of_their_trees_and_a_tree_past_the_bound_is_not_held(monkeypatch):
    monkeypatch.setattr(utils, "TREE_HOLDS_MAX_BYTES", 2_000)
    kubo = Kubo({"A": [655, 600], "B": [655, 600], "C": [655, 600, 600], "D": [655, 1000, 1000, 1000]})
    a, b, c, d = kubo.roots("A", "B", "C", "D")
    storage = kubo_storage(kubo)
    fetching(storage, kubo, {c: 2, d: 3})
    now = time.time()
    hold_named(kubo, now - 200, a)
    hold_named(kubo, now - 100, b)
    for cid in (a, b):
        kubo.fetch(cid, 2)
    ended_at_the_deadline(storage, c)
    # 1,255 + 1,255 + 1,255 bytes pass 2,000: the two oldest end.
    assert held(kubo) == [c]
    ended_at_the_deadline(storage, d)
    # D's 2,655 local bytes pass the bound alone: it is not held.
    assert held(kubo) == [c]


def fresh_process(monkeypatch):
    """The process has not read TREE_HOLD_FOLDER yet, as at its start
    (utils._tree_holds_known)."""
    monkeypatch.setattr(utils, "_tree_holds_known", {"holds": None})


def test_a_hold_past_its_age_ends_at_the_collection_and_its_tree_is_collected(monkeypatch):
    fresh_process(monkeypatch)
    kubo = Kubo({"A": [655, 1000], "B": [655, 1000]})
    a, b = kubo.roots("A", "B")
    storage = kubo_storage(kubo)
    now = time.time()
    hold_named(kubo, now - utils.TREE_HOLD_SECONDS - 5, a)
    hold_named(kubo, now - 60, b)
    for cid in (a, b):
        kubo.fetch(cid, 2)
    assert storage.collect_garbage() is True
    assert held(kubo) == [b]
    assert kubo.counted(a) == 655 and kubo.counted(b) == 1655


def test_an_entry_of_the_folder_that_is_no_hold_is_ended(monkeypatch):
    fresh_process(monkeypatch)
    kubo = Kubo({"A": [655, 1000]})
    storage = kubo_storage(kubo)
    kubo.folders.add(utils.TREE_HOLD_FOLDER)
    kubo.mfs[f"{utils.TREE_HOLD_FOLDER}/another"] = kubo.tree["A"]
    assert storage.collect_garbage() is True
    assert kubo.mfs == {}


def test_a_later_fetch_of_a_held_tree_fetches_only_what_the_hold_did_not_keep_and_ends_the_hold():
    kubo = Kubo({"C": [655, 100, 100, 100, 100, 100]})
    c = kubo.tree["C"]
    storage = kubo_storage(kubo)
    fetched = fetching(storage, kubo, {c: 3})
    ended_at_the_deadline(storage, c)
    assert held(kubo) == [c] and fetched == {c: 3}
    assert storage.collect_garbage() is True and kubo.counted(c) == 855
    assert storage.download_many([c], utils.DIRECTORY_KIND) is True
    assert fetched == {c: 6} and kubo.whole(c)
    assert held(kubo) == [] and kubo.pins == {c}
    assert storage.collect_garbage() is True and kubo.whole(c)


def test_after_its_first_read_the_process_asks_kubo_nothing_for_a_tree_no_hold_names(monkeypatch):
    fresh_process(monkeypatch)
    kubo = Kubo({"A": [655, 100], "B": [655, 100]})
    a, b = kubo.roots("A", "B")
    storage = kubo_storage(kubo)
    hold_named(kubo, time.time() - 10, a)
    for _ in range(2):
        with storage.fetch_of(b):
            pass
    assert kubo.commands == ["files/mkdir", "files/ls"] and held(kubo) == [a]
    with storage.fetch_of(a):
        pass
    assert kubo.commands == ["files/mkdir", "files/ls", "files/rm"] and held(kubo) == []


def test_no_hold_is_made_and_no_call_asked_where_no_kubo_is_connected():
    kubo = Kubo({"A": [655, 100]})
    storage = kubo_storage(kubo)
    storage.api_up = False
    storage.hold_tree(kubo.tree["A"])
    storage.release_tree_hold(kubo.tree["A"])
    assert storage.collect_garbage() is False
    assert kubo.commands == []


# ---------------------------------------- the pass over the holds and their ends

T_BLOCKS = [655] + [500] * 7


@pytest.fixture
def small(monkeypatch):
    """The figures of the holds' tests set small: TREE_HOLDS_MAX_BYTES
    2,000, PIN_WATCH_SECONDS 0.05, DOWNLOAD_PIN_STALL_SECONDS 0.3."""
    monkeypatch.setattr(utils, "TREE_HOLDS_MAX_BYTES", 2_000)
    monkeypatch.setattr(Storage, "PIN_WATCH_SECONDS", 0.05)
    monkeypatch.setattr(Storage, "DOWNLOAD_PIN_STALL_SECONDS", 0.3)


def fetching_storage(tmp_path, kubo):
    """kubo_storage(kubo) whose real download fetches into `tmp_path`, with
    no gateway; its redials of the provider path are stood in for."""
    storage = kubo_storage(kubo)
    storage.target = str(tmp_path)
    storage.gateway = None
    storage._ensure_provider_path = lambda suspect=False: None
    return storage


def held_after_its_deadline(storage, kubo, cid, blocks):
    """The real download_many of the tree `cid`, whose pin fetches `blocks`
    blocks and then none until the deadline, 0.15 s on (before the pin's
    stall bound), ends the fetch: the tree is held."""
    kubo.serving[cid] = blocks
    with pytest.raises(utils.DeadlinePassed):
        storage.download_many([cid], utils.DIRECTORY_KIND, deadline=time.monotonic() + 0.15)
    assert held(kubo) == [cid] and kubo.pins == set()


def test_a_held_tree_whose_later_fetch_ends_by_its_stalls_loses_its_hold_at_that_fetchs_end(small, tmp_path):
    kubo = Kubo({"A": list(T_BLOCKS)})
    a = kubo.tree["A"]
    storage = fetching_storage(tmp_path, kubo)
    held_after_its_deadline(storage, kubo, a, 2)
    assert kubo.counted(a) == 1155
    kubo.serving[a] = 2
    assert storage.download_many([a], utils.DIRECTORY_KIND, attempts=2) is False
    assert kubo.counted(a) == 3155 and held(kubo) == []
    assert storage.collect_garbage() is True and kubo.counted(a) == 655


@pytest.mark.parametrize("road", ["download_many", "download"])
def test_a_held_tree_fetched_as_a_file_loses_its_hold_at_that_fetchs_end(small, tmp_path, road):
    kubo = Kubo({"A": list(T_BLOCKS)})
    a = kubo.tree["A"]
    storage = fetching_storage(tmp_path, kubo)
    held_after_its_deadline(storage, kubo, a, 2)

    def refused(data, out_path, kind, deadline=None, limit=None):
        # Kubo's get of the whole tree, which unpack_archive refuses where
        # a file is asked: its first member is a directory.
        raise utils.ArchiveRefused(data, f"{data} is a directory where a file is asked")

    storage._download_from_local_ipfs = refused
    kubo.serving[a] = len(T_BLOCKS)
    with pytest.raises(utils.ArchiveRefused):
        if road == "download_many":
            storage.download_many([a], utils.FILE_KIND)
        else:
            storage.download(a, utils.FILE_KIND)
    assert kubo.whole(a) and held(kubo) == [] and kubo.pins == set()
    assert storage.collect_garbage() is True and kubo.counted(a) == 655


def test_blocks_that_reach_a_held_tree_with_no_fetch_of_it_end_its_hold_before_the_collection(small):
    kubo = Kubo({"A": list(T_BLOCKS)})
    a = kubo.tree["A"]
    storage = kubo_storage(kubo)
    hold_named(kubo, time.time() - 10, a)
    kubo.fetch(a, 2)
    assert storage.collect_garbage() is True and held(kubo) == [a]
    # A pin of a DAG that shares the tree's blocks brings four more.
    kubo.fetch(a, 4)
    assert kubo.counted(a) == 3155
    assert storage.collect_garbage() is True
    removed = [index for index, (command, _) in enumerate(kubo.asked) if command == "files/rm"]
    collections = [index for index, (command, _) in enumerate(kubo.asked) if command == "repo/gc"]
    assert len(removed) == 1 and collections[0] < removed[0] < collections[1]
    assert kubo.collected[-1] == ([], 0) and kubo.counted(a) == 655


def test_holds_an_earlier_process_left_past_both_bounds_are_bounded_before_the_first_collection(small,
                                                                                                monkeypatch):
    fresh_process(monkeypatch)
    kubo = Kubo({f"tree {index}": [655, 600, 600] for index in range(5)})
    trees = kubo.roots(*(f"tree {index}" for index in range(5)))
    storage = kubo_storage(kubo)
    now = time.time()
    for age, cid in enumerate(trees):
        hold_named(kubo, now - 100 + age, cid)
        kubo.fetch(cid, 2)
    assert len(held(kubo)) == 5 > utils.TREE_HOLDS_MAX and 5 * 1255 > utils.TREE_HOLDS_MAX_BYTES
    assert storage.collect_garbage() is True
    standing, size = kubo.collected[0]
    assert len(standing) <= utils.TREE_HOLDS_MAX and size <= utils.TREE_HOLDS_MAX_BYTES
    assert standing == [trees[-1]] and size == 1255


def test_a_standing_hold_whose_bytes_are_not_read_is_ended_before_a_new_hold_is_made(small, monkeypatch):
    monkeypatch.setattr(utils, "TREE_HOLDS_MAX_BYTES", 3 * 1024 ** 3)
    monkeypatch.setattr(utils, "TREE_HOLDS_MAX", 2)
    kubo = Kubo({f"tree {index}": [655, 500, 500] for index in range(6)})
    trees = kubo.roots(*(f"tree {index}" for index in range(6)))
    storage = kubo_storage(kubo)
    fetching(storage, kubo, {cid: 2 for cid in trees})
    ended_at_the_deadline(storage, trees[0])
    ended_at_the_deadline(storage, trees[1])
    assert sorted(held(kubo)) == sorted(trees[:2])
    kubo.errors[trees[0]] = "context deadline exceeded"
    for cid in trees[2:]:
        before = len(kubo.asked)
        ended_at_the_deadline(storage, cid)
        commands = [command for command, _ in kubo.asked[before:]]
        assert "files/cp" in commands
        copied = commands.index("files/cp")
        assert all(index < copied for index, command in enumerate(commands) if command == "files/rm")
        assert len(held(kubo)) <= 2 and trees[0] not in held(kubo) and cid in held(kubo)


def test_a_tree_whose_own_bytes_are_not_read_is_not_held_and_the_standing_holds_are_bounded_all_the_same(small):
    kubo = Kubo({"A": [655, 600], "B": [655, 600], "C": [655, 600, 600]})
    a, b, c = kubo.roots("A", "B", "C")
    storage = kubo_storage(kubo)
    now = time.time()
    hold_named(kubo, now - 200, a)
    hold_named(kubo, now - 100, b)
    for cid in (a, b, c):
        kubo.fetch(cid, 2)
    kubo.errors[c] = "context deadline exceeded"
    assert storage.hold_tree(c) is False
    assert "files/cp" not in kubo.commands and held(kubo) == [b]


class Clock:
    """A clock the test holds: `monotonic` gives its time, which `sleep`
    moves on by the seconds it is given, and nothing else does."""

    def __init__(self):
        self.now = 0.0
        self.lock = threading.Lock()

    def monotonic(self):
        with self.lock:
            return self.now

    def sleep(self, seconds):
        with self.lock:
            self.now += seconds


def test_the_pass_ends_by_its_bound_and_the_holds_it_did_not_measure_end(small, monkeypatch):
    # The pass's bound and its calls run on the test's clock (the agent's
    # time.monotonic and the stand-in's waits), in figures a binary fraction
    # holds exactly: each call 0.25 s, the bound 1.125 s.
    clock = Clock()
    monkeypatch.setattr(utils.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(utils, "TREE_HOLDS_PASS_SECONDS", 1.125)
    kubo = Kubo({label: [655, 100] for label in "ABCD"})
    kubo.sleep = clock.sleep
    a, b, c, d = kubo.roots(*"ABCD")
    storage = kubo_storage(kubo)
    now = time.time()
    for age, cid in enumerate((a, b, c, d)):
        hold_named(kubo, now - 100 + age, cid)
        kubo.fetch(cid, 2)
    kubo.seconds = 0.25
    assert storage.collect_garbage() is True
    # The newest two trees are counted in two calls each by 1 s; the third's
    # first call is ended at the bound, 0.125 s later, and the fourth is not
    # asked: the pass ends at its bound.
    assert clock.now == utils.TREE_HOLDS_PASS_SECONDS
    assert kubo.collected == [([c, d], 1510)] and len(kubo.block_calls()) == 5
    assert kubo.block_calls()[-1] == b and a not in kubo.block_calls()
    assert kubo.commands[-1] == "repo/gc"


PASS, MARGIN = 0.5, 0.2


def test_a_pass_whose_listing_gives_no_answer_asks_the_collection_once_its_bound_and_the_margin_passed(small,
                                                                                                      monkeypatch):
    # Kubo does not end the listing at its own time-out: the request waits
    # the time-out it was given, what is left of the pass's bound and
    # KUBO_ANSWER_MARGIN_SECONDS, and requests raises ReadTimeout.
    monkeypatch.setattr(utils, "TREE_HOLDS_PASS_SECONDS", PASS)
    monkeypatch.setattr(Storage, "KUBO_ANSWER_MARGIN_SECONDS", MARGIN)
    kubo = Kubo({"A": [655, 100]})
    storage = kubo_storage(kubo)
    hold_named(kubo, time.time() - 10, kubo.tree["A"])
    kubo.silent_commands.add("files/mkdir")
    begun = time.monotonic()
    assert storage.collect_garbage() is True
    asked = kubo.times[kubo.commands.index("repo/gc")] - begun
    assert PASS <= asked < PASS + MARGIN + 0.15
    assert kubo.commands == ["files/mkdir", "repo/gc"]


def test_a_pass_in_which_one_measurement_gives_no_answer_ends_that_hold_within_its_bounds(small, monkeypatch):
    monkeypatch.setattr(utils, "TREE_HOLDS_PASS_SECONDS", PASS)
    monkeypatch.setattr(Storage, "KUBO_ANSWER_MARGIN_SECONDS", MARGIN)
    kubo = Kubo({"A": [655, 100], "B": [655, 100]})
    a, b = kubo.roots("A", "B")
    storage = kubo_storage(kubo)
    now = time.time()
    hold_named(kubo, now - 200, a)
    hold_named(kubo, now - 100, b)
    for cid in (a, b):
        kubo.fetch(cid, 2)
    kubo.silent.add(a)
    begun = time.monotonic()
    assert storage.collect_garbage() is True
    gc = kubo.times[kubo.commands.index("repo/gc")] - begun
    assert PASS <= gc < PASS + MARGIN + 0.15
    assert held(kubo) == [b] and kubo.commands.index("files/rm") < kubo.commands.index("repo/gc")
    # The option's text is the call's time-out rounded to the millisecond
    # (f'{seconds:.3f}s', Storage._walk_blocks): the request's time-out, the
    # unrounded value and the margin, is within half a millisecond of it.
    option = float(kubo.calls[-1][2]["timeout"].rstrip("s"))
    assert kubo.waits[-1] == pytest.approx(option + MARGIN, abs=0.0005)


def test_a_many_links_tree_held_is_measured_in_three_calls_and_its_hold_stands(monkeypatch):
    fresh_process(monkeypatch)
    kubo = Kubo({})
    root = many_links_tree(kubo.blocks)
    kubo.held = set(kubo.blocks.blocks)
    storage = kubo_storage(kubo)
    hold_named(kubo, time.time() - 10, root)
    begun = time.monotonic()
    assert storage.collect_garbage() is True
    assert time.monotonic() - begun < 2.0
    assert len(kubo.block_calls()) == 3 and held(kubo) == [root]
    assert kubo.collected == [([root], sum(kubo.blocks.size(cid) for cid in kubo.blocks.blocks))]


def test_a_removal_that_raises_leaves_its_hold_standing_and_counted_and_the_collection_is_asked(small,
                                                                                                monkeypatch):
    monkeypatch.setattr(utils, "TREE_HOLDS_MAX", 2)
    kubo = Kubo({"A": [655, 100], "B": [655, 100], "C": [655, 100, 100]})
    a, b, c = kubo.roots("A", "B", "C")
    storage = kubo_storage(kubo)
    fetching(storage, kubo, {c: 2})
    now = time.time()
    hold_named(kubo, now - utils.TREE_HOLD_SECONDS - 5, a)
    hold_named(kubo, now - 100, b)
    kubo.rm_raises.add(f"{utils.TREE_HOLD_FOLDER}/{int(now - utils.TREE_HOLD_SECONDS - 5)}-{a}")
    for cid in (a, b):
        kubo.fetch(cid, 2)
    ended_at_the_deadline(storage, c)
    assert "files/cp" not in kubo.commands and held(kubo) == [a, b]
    assert storage.collect_garbage() is True and kubo.commands[-1] == "repo/gc"
    assert held(kubo) == [a, b]


def test_a_hold_whose_name_states_a_time_ahead_of_the_clock_ends_at_the_next_pass(small):
    kubo = Kubo({"A": [655, 100], "B": [655, 100]})
    a, b = kubo.roots("A", "B")
    storage = kubo_storage(kubo)
    now = time.time()
    hold_named(kubo, now + 3600, a)
    hold_named(kubo, now - 60, b)
    assert storage.collect_garbage() is True
    assert held(kubo) == [b]


def test_a_fetchs_end_waits_for_a_pass_under_way_at_most_the_pass_bound(small, monkeypatch):
    monkeypatch.setattr(utils, "TREE_HOLDS_PASS_SECONDS", 0.5)
    kubo = Kubo({"A": [655, 100], "B": [655, 100, 100]})
    a, b = kubo.roots("A", "B")
    storage = kubo_storage(kubo)
    fetching(storage, kubo, {a: 2})
    hold_named(kubo, time.time() - 10, a)
    kubo.fetch(b, 2)
    kubo.seconds = 2.0
    passing = threading.Thread(target=storage.hold_tree, args=(b,), daemon=True)
    passing.start()
    waited = time.monotonic() + 5
    while not kubo.calls and time.monotonic() < waited:
        time.sleep(0.01)
    assert kubo.calls, "the pass made no block call"
    begun = time.monotonic()
    assert storage.download_many([a], utils.DIRECTORY_KIND) is True
    assert time.monotonic() - begun < 0.5 + 0.5 + 0.3
    passing.join(10)
    assert not passing.is_alive()


# --------------------------------------------------------------- the watch

def watched_storage(monkeypatch, kubo, root, per_line=1, every=0.01):
    """(storage, calls): a connected Storage over `kubo` whose Kubo pins
    nothing yet, whose pin/add of `root` fetches `per_line` blocks every
    `every` seconds until the DAG is whole and then gives its Pins (longer
    than several of PIN_WATCH_SECONDS, set to 0.05), and whose get is
    recorded; the redials of the provider path and the gateway's asks are
    recorded. The ask that gives no count is test_pin_watch_asks'."""
    calls = []
    monkeypatch.setattr(Storage, "PIN_WATCH_SECONDS", 0.05)
    kubo.serving[root] = len(kubo.order[root])
    kubo.every, kubo.per_line = every, per_line
    storage = kubo_storage(kubo)
    storage.pin_state = lambda cid: False
    storage._ensure_provider_path = lambda suspect=False: calls.append(f"redial {suspect}")
    storage._download_from_local_ipfs = lambda data, out_path, kind, deadline=None, limit=None: calls.append("get")
    storage.fetch_ipfs_content = lambda *args, **kwargs: calls.append("gateway")
    return storage, calls


def tree_limit(bound):
    return FetchLimit(bound, f"its image tree (metadata1 field 1) holds more than {bound} bytes")


def file_kubo(label, leaves, leaf_bytes, kind="file"):
    """A Kubo whose one object is a UnixFS file of `leaves` raw leaves of
    `leaf_bytes` bytes (dag_blocks.file_dag), or, for the kind "directory",
    a directory of `leaves` files of one raw block each, with a tree of
    another writer held whole beside it."""
    kubo = Kubo({"other": [655, 100_000, 100_000]})
    kubo.held.update(kubo.order[kubo.tree["other"]])
    if kind == "file":
        root = file_dag(kubo.blocks, label, leaves, leaf_bytes)
    else:
        root = kubo.blocks.node([(f"f{index}", kubo.blocks.raw(content(f"{label} {index}", leaf_bytes)))
                                 for index in range(leaves)])
    kubo.order[root] = kubo.blocks.reached(root, set(kubo.blocks.blocks))
    return kubo, root


def test_a_pin_whose_own_bytes_stay_within_the_allowance_lands_whatever_the_repository_grew(monkeypatch, tmp_path):
    limit = tree_limit(1_000_000)
    kubo, root = file_kubo("within", 30, 30_000)
    assert kubo.blocks.counted(root, set(kubo.blocks.blocks)) <= limit.pin_allowance()
    storage, calls = watched_storage(monkeypatch, kubo, root, every=0.02)
    made = set()
    begun = time.monotonic()
    storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, made, set(), None, limit)
    assert time.monotonic() - begun > 2 * Storage.PIN_WATCH_SECONDS
    assert kubo.block_calls("block/get").count(root) >= 2 and "repo/stat" not in kubo.commands
    assert calls[-1] == "get" and made == {root}


def test_a_pin_whose_own_bytes_pass_the_allowance_is_ended_as_at_the_objects_bound(monkeypatch, tmp_path):
    limit = tree_limit(1_000)
    kubo, root = file_kubo("past", 30, 100_000)
    assert kubo.blocks.counted(root, set(kubo.blocks.blocks)) > limit.pin_allowance()
    storage, calls = watched_storage(monkeypatch, kubo, root)
    made = set()
    with pytest.raises(utils.BoundReached) as reached:
        storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, made, set(), None, limit)
    assert str(reached.value) == limit.refusal and not kubo.whole(root)
    assert "get" not in calls and "gateway" not in calls and "redial True" not in calls and made == set()
    assert limit.pin_allowance() == 1_000 + 1_000 // 64 + 1024 * 1024


@pytest.mark.parametrize("content_bytes, dag, shape, count",
                         [(67_108_864, 67_121_797, (256, 262_144, "file"), 259),
                          (1_024_000, 1_072_897, (1_000, 1_024, "directory"), 1_001),
                          (1_024_000, 1_072_897, (1_000, 1_024, "directory"), 1_001)],
                         ids=["P1: 64 MiB in 259 blocks", "P2: 1,000 files of 1 KiB", "P3: the same shape again"])
def test_the_measured_dags_stay_within_the_allowance_of_their_contents_size(monkeypatch, tmp_path, content_bytes,
                                                                            dag, shape, count):
    limit = tree_limit(content_bytes)
    assert dag <= limit.pin_allowance()
    kubo, root = file_kubo("measured", *shape)
    blocks = kubo.order[root]
    assert len(blocks) == count
    assert content_bytes < kubo.blocks.counted(root, set(blocks)) <= limit.pin_allowance()
    storage, calls = watched_storage(monkeypatch, kubo, root, per_line=max(1, len(blocks) // 20))
    storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, set(), set(), None, limit)
    assert kubo.block_calls() and calls[-1] == "get" and kubo.whole(root)
