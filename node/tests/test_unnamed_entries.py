"""The cleanup pass (__clear_ipfs_cache) removes, by their age, the entries
under the network's base path named by a CID in canonical text that the pin
cache does not name (__remove_unnamed_entries): a file and a directory that
is no image tree, older than the pin retention, are removed, the directory
forgotten from the file of extracted trees; newer ones stay, as does one a
keep set names, an image tree, and every entry whose name is no canonical
CID; the composes of the certified builds found for the image trees the node
holds stay, in the pin cache or not; a link is removed and its target stays; a
removal that fails holds none of the others. Nothing is unpinned. The step does not run where the
retention is disabled, nor on a replication-only handle. Every case compares
the whole temporary directory before and after."""
import importlib.util
import logging
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from utils import Cache, ListCacheWithTimestamp

NODE = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("unnamed-entries")
DAY = 86400
OLD_FILE = utils.unixfs_cid(b"a file an earlier agent fetched")
OLD_DIRECTORY = utils.unixfs_cid(b"a directory an earlier agent fetched")
NEW_FILE = utils.unixfs_cid(b"a file fetched an hour ago")
NEW_DIRECTORY = utils.unixfs_cid(b"a directory fetched an hour ago")
KEPT = utils.unixfs_cid(b"a file a keep set names")
CACHED = utils.unixfs_cid(b"a file the cache names")
TREE = "QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN"
LINK = utils.unixfs_cid(b"a link an earlier agent left")
FAILING = utils.unixfs_cid(b"a directory whose removal fails")
# Names under the base path that are no canonical CID: the agent's own files and directories, and others.
OWN = ["ipfs_cache.txt", utils.EXTRACTED_TREES_MARKER, "las-tested-etny-pynithy-testnet.id", "orders", "pending_pins",
       "Qm with a blank", utils.unixfs_cid(b"spelt in upper case").upper(), f"{OLD_FILE}.removing",
       f"{OLD_FILE}.k3j2h1g0.tar", "Qm" + "1" * 44]
MARKER = os.path.join("repo", "node", "bloxberg_testnet", utils.EXTRACTED_TREES_MARKER)
CACHES = "caches"


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def age(path, days):
    """Sets the modification time of `path` (a link's own) `days` ago."""
    when = time.time() - days * DAY
    os.utime(path, (when, when), follow_symlinks=not os.path.islink(path))


def layout(tmp_path):
    """The base path tmp_path/repo/node/bloxberg_testnet with the entries the
    cases use, each but the new ones last modified ten days ago, and the
    file tmp_path/link-target outside it. Returns the base path."""
    base = tmp_path / "repo" / "node" / "bloxberg_testnet"
    base.mkdir(parents=True)
    for name in OWN:
        path = base / name
        if name in ("orders", "pending_pins", "Qm with a blank"):
            path.mkdir()
            (path / "held").write_text(f"held by {name}")
        else:
            path.write_text(f"the agent's {name}")
    (base / OLD_FILE).write_text("fetched by an earlier agent")
    (base / OLD_DIRECTORY / "inner").mkdir(parents=True)
    (base / OLD_DIRECTORY / "inner" / "file").write_text("fetched by an earlier agent")
    (base / NEW_FILE).write_text("fetched an hour ago")
    (base / NEW_DIRECTORY).mkdir()
    (base / KEPT).write_text("named by a keep set")
    (base / CACHED).write_text("named by the cache")
    (base / TREE / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
    (base / FAILING).mkdir()
    (base / FAILING / "file").write_text("its removal fails")
    utils.record_extracted_image_tree(str(base), OLD_DIRECTORY)
    utils.record_extracted_image_tree(str(base), TREE)
    for name in os.listdir(base):
        if name not in (NEW_FILE, NEW_DIRECTORY, utils.EXTRACTED_TREES_MARKER):
            age(base / name, 10)
    age(base / NEW_FILE, 1 / 24)
    age(base / NEW_DIRECTORY, 1 / 24)
    (tmp_path / "link-target").write_text("what the link names")
    (tmp_path / CACHES).mkdir()
    return base


def snapshot(root):
    """{relative path: (kind, bytes of a regular file)} of everything under
    `root` but CACHES, no link followed."""
    found = {}
    for directory, dirs, files in os.walk(root):
        if os.path.relpath(directory, root).split(os.sep)[0] == CACHES:
            continue
        for name in dirs + files:
            path = os.path.join(directory, name)
            relative = os.path.relpath(path, root)
            if relative == CACHES:
                continue
            mode = os.lstat(path).st_mode
            found[relative] = (stat.S_IFMT(mode), Path(path).read_bytes() if stat.S_ISREG(mode) else None)
    return found


def node_on(agent, monkeypatch, tmp_path, base, replication_only=False, retention_days=7):
    """An EtnyPoXNode on `base` whose cleanup keeps KEPT (the latest
    trustedzone's compose), whose pin cache names CACHED, recorded now, and
    whose Kubo is a stand-in that records every call."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    node.cache_config = SimpleNamespace(base_path=base)
    node.ipfs_cache = ListCacheWithTimestamp(10_000, tmp_path / CACHES / "ipfs_cache.txt", LOGGER)
    node.ipfs_cache.add(CACHED)
    node.esr_progress = Cache(10_000, str(tmp_path / CACHES / "esr_progress.json"))
    node._EtnyPoXNode__replication_only = replication_only
    node._EtnyPoXNode__esr = None
    node._EtnyPoXNode__trustedzones = {"etny-pynithy-testnet": "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (TREE, KEPT)
    calls = []
    node.storage = SimpleNamespace(api_up=True, drain_pending_pins=lambda: 0,
                                   pin_rm=lambda cid: calls.append(("pin_rm", cid)) or True,
                                   pin_add=lambda cid: calls.append(("pin_add", cid)) or True,
                                   rm=lambda cid: calls.append(("rm", cid)))
    monkeypatch.setattr(agent, "collect_garbage", lambda storage, logger: None)
    monkeypatch.setattr(agent.config, "ipfs_pin_retention_days_default", retention_days)
    monkeypatch.setattr(agent.config, "image_tree_retention_days_default", 2)
    return node, calls


def removed_paths(base, *names):
    """The relative paths under the temporary directory of the entries
    `names` of the base path, with everything they hold."""
    prefix = os.path.join("repo", "node", "bloxberg_testnet")
    paths = set()
    for name in names:
        paths.add(os.path.join(prefix, name))
        for directory, dirs, files in os.walk(base / name):
            for entry in dirs + files:
                paths.add(os.path.join(prefix, os.path.relpath(os.path.join(directory, entry), base)))
    return paths


def test_the_cleanup_removes_the_old_entries_the_cache_does_not_name_and_nothing_else(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    base = layout(tmp_path)
    before = snapshot(tmp_path)
    gone = removed_paths(base, OLD_FILE, OLD_DIRECTORY, FAILING)
    real = utils.remove_tree

    def remove_tree(path):
        if os.path.basename(path) == FAILING:
            raise RecursionError("maximum recursion depth exceeded")
        real(path)

    monkeypatch.setattr(agent, "remove_tree", remove_tree)
    node, calls = node_on(agent, monkeypatch, tmp_path, base)
    node._EtnyPoXNode__clear_ipfs_cache()
    gone -= removed_paths(base, FAILING)
    assert {path: entry for path, entry in snapshot(tmp_path).items() if path != MARKER} == {
        path: entry for path, entry in before.items() if path not in gone and path != MARKER}
    assert utils.extracted_image_trees(str(base)) == [TREE]
    # Nothing is unpinned or removed through the cache for these entries.
    assert calls == []
    lines = [record.getMessage() for record in caplog.records if "the pin cache does not name" in record.getMessage()]
    assert sorted(lines) == sorted(
        [f"Removed {base / name}: the pin cache does not name it, last modified 10.0 days ago"
         for name in (OLD_FILE, OLD_DIRECTORY)]
        + [f"Could not remove {base / FAILING}, which the pin cache does not name: maximum recursion depth exceeded"])


def test_the_composes_of_the_certified_builds_of_held_trees_are_kept_whatever_their_age(agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    node, calls = node_on(agent, monkeypatch, tmp_path, base)
    cached = utils.unixfs_cid(b"a certified build's compose the cache names")
    (base / cached).write_text("a compose")
    age(base / cached, 10)
    node.ipfs_cache.add(cached)
    node.ipfs_cache.mem[cached]["timestamp"] -= 30 * DAY
    node._EtnyPoXNode__certified_builds = SimpleNamespace(composes=lambda: {OLD_FILE, cached})
    node._EtnyPoXNode__clear_ipfs_cache()
    assert (base / OLD_FILE).is_file() and (base / cached).is_file() and not (base / OLD_DIRECTORY).exists()
    assert calls == [("pin_add", cached)] and node.ipfs_cache.mem[cached]["timestamp"] > time.time() - DAY


def test_a_link_the_cache_does_not_name_is_removed_and_its_target_stays(agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    try:
        os.symlink(tmp_path / "link-target", base / LINK)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"this platform makes no symbolic link here ({e})")
    age(base / LINK, 10)
    before = snapshot(tmp_path)
    gone = removed_paths(base, LINK, OLD_FILE, OLD_DIRECTORY, FAILING)
    node, calls = node_on(agent, monkeypatch, tmp_path, base)
    node._EtnyPoXNode__remove_unnamed_entries({KEPT, TREE}, 7 * DAY)
    after = snapshot(tmp_path)
    assert {path: entry for path, entry in after.items() if path != MARKER} == {
        path: entry for path, entry in before.items() if path not in gone and path != MARKER}
    assert (tmp_path / "link-target").read_text() == "what the link names"


def test_an_entry_of_another_kind_the_cache_does_not_name_is_left(agent, monkeypatch, tmp_path, caplog):
    """os.lstat's stand-in reads the old regular file OLD_FILE as a FIFO (the
    same on Windows and on POSIX; a real FIFO is made on POSIX alone): it is
    left, with no line, and the other old entries go."""
    caplog.set_level(logging.INFO)
    base = layout(tmp_path)
    before = snapshot(tmp_path)
    gone = removed_paths(base, OLD_DIRECTORY, FAILING)
    lstat = os.lstat

    def as_fifo(path, *args, **kwargs):
        status = lstat(path, *args, **kwargs)
        if os.path.basename(os.fspath(path)) == OLD_FILE:
            return os.stat_result((stat.S_IFIFO | 0o644,) + tuple(status)[1:])
        return status

    node, calls = node_on(agent, monkeypatch, tmp_path, base)
    monkeypatch.setattr(utils.os, "lstat", as_fifo)
    node._EtnyPoXNode__remove_unnamed_entries({KEPT, TREE}, 7 * DAY)
    monkeypatch.setattr(utils.os, "lstat", lstat)
    assert {path: entry for path, entry in snapshot(tmp_path).items() if path != MARKER} == {
        path: entry for path, entry in before.items() if path not in gone and path != MARKER}
    assert OLD_FILE not in caplog.text


def test_nothing_is_removed_where_the_retention_is_disabled(agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    before = snapshot(tmp_path)
    node, calls = node_on(agent, monkeypatch, tmp_path, base, retention_days=0)
    node._EtnyPoXNode__clear_ipfs_cache()
    assert snapshot(tmp_path) == before and calls == []


@pytest.mark.parametrize("answers", [True, False], ids=["the daemon answers", "the daemon does not answer"])
def test_a_cleanup_pass_whose_storage_is_marked_not_connected_connects_once_asking_no_restart(
        agent, monkeypatch, tmp_path, answers):
    base = layout(tmp_path)
    node, calls = node_on(agent, monkeypatch, tmp_path, base, retention_days=0)
    node.storage.api_up = False
    node.storage.connect = lambda attempts=3, restart=True: calls.append(("connect", attempts, restart)) or answers
    node._EtnyPoXNode__clear_ipfs_cache()
    assert calls == [("connect", 1, False)] and node.storage.api_up is answers


def test_a_replication_only_handle_removes_nothing(agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    before = snapshot(tmp_path)
    node, calls = node_on(agent, monkeypatch, tmp_path, base, replication_only=True)
    node._EtnyPoXNode__remove_unnamed_entries({KEPT, TREE}, 7 * DAY)
    assert snapshot(tmp_path) == before
