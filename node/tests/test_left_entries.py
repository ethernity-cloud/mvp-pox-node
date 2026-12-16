"""What the cleanup's passes leave and take: utils.image_trees lists a
directory only where its name is a CID in canonical text, and the image
tree pass leaves a directory of another name holding a registry's layout,
said once in the process; the image tree pass and the leftover pass read
node/, the parent of the network's base path where agents before the
network folders kept their downloads, and remove there exactly the names
they remove under the base path; the leftover pass removes a pin cache file
a load set aside once it is more than 30 days old and a newer one exists,
the newest staying; the handle keeps one entry for each ESR record set
aside. Driven on EtnyPoXNode objects built without __init__; every case
that removes compares the whole temporary directory before and after. What
these tests show is the same on Windows and on POSIX: the entries are
regular files and directories, aged with os.utime."""
import importlib.util
import logging
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils

NODE = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("left-entries")
DAY = 86400
HOUR = 3600
STALE = utils.unixfs_cid(b"a tree under the base path unused for ten days")
STALE_THERE = utils.unixfs_cid(b"a tree under node/ unused for ten days")
USED_THERE = utils.unixfs_cid(b"a tree under node/ used an hour ago")
LEFT = utils.unixfs_cid(b"an object a removal moved aside")
# Directories that hold a registry's layout under names that are no CID in
# canonical text: 46 characters beginning Qm that decode to no sha2-256
# multihash, a CIDv1 in upper case, and one with a blank.
MISNAMED = ["Qm" + "1" * 44, utils.unixfs_cid(b"spelt in upper case").upper(), "Qm with a blank"]
RANDOM = "ab12cd34"


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def age(path, seconds):
    """Sets the modification time of `path` `seconds` ago."""
    when = time.time() - seconds
    os.utime(path, (when, when))


def tree(directory, name, seconds):
    """An image tree's layout under directory/name, every directory of it
    last modified `seconds` ago."""
    layer = directory / name / utils.IMAGE_TREE_REGISTRY / "etny-securelock"
    layer.mkdir(parents=True)
    (layer / "layer").write_bytes(b"x" * 10)
    for path in [layer, *layer.parents]:
        if path == directory:
            break
        age(path, seconds)


def snapshot(root):
    """{relative path: (kind, bytes of a regular file)} of everything under
    `root`, no link followed."""
    found = {}
    for directory, dirs, files in os.walk(root):
        for name in dirs + files:
            path = os.path.join(directory, name)
            mode = os.lstat(path).st_mode
            found[os.path.relpath(path, root)] = (stat.S_IFMT(mode),
                                                  Path(path).read_bytes() if stat.S_ISREG(mode) else None)
    return found


def node_on(agent, monkeypatch, base):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    node.cache_config = SimpleNamespace(base_path=base)
    monkeypatch.setattr(agent, "PROCESS_START", time.time() - 10 * DAY)
    monkeypatch.setattr(agent.config, "image_tree_retention_days_default", 2, raising=False)
    return node


def unreadable(directory, days):
    """A pin cache file a load set aside `days` ago, by the time its name
    records."""
    path = directory / f"ipfs_cache.txt.{int((time.time() - days * DAY) * 1e9)}.unreadable"
    path.write_text("{\"cut")
    return path


def test_image_trees_lists_a_directory_only_where_its_name_is_a_cid_in_canonical_text(tmp_path):
    tree(tmp_path, STALE, 0)
    for name in MISNAMED:
        tree(tmp_path, name, 0)
    (tmp_path / USED_THERE).mkdir()
    misnamed = set()
    assert list(utils.image_trees(str(tmp_path), misnamed)) == [STALE]
    assert misnamed == set(MISNAMED)
    assert list(utils.image_trees(str(tmp_path))) == [STALE]


def test_the_image_tree_pass_leaves_a_misnamed_directory_and_says_it_once(agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    base = tmp_path / "repo" / "node" / "bloxberg_testnet"
    base.mkdir(parents=True)
    for name in MISNAMED:
        tree(base, name, 10 * DAY)
    before = snapshot(tmp_path)
    node = node_on(agent, monkeypatch, base)
    node._EtnyPoXNode__remove_stale_image_trees(set())
    node._EtnyPoXNode__remove_stale_image_trees(set())
    assert snapshot(tmp_path) == before
    assert sorted(record.getMessage() for record in caplog.records) == sorted(
        f"{base / name} holds a docker registry's layout under a name that is no CID in canonical text; it is no "
        f"image tree and is left" for name in MISNAMED)


def test_the_tree_and_leftover_passes_remove_under_node_exactly_the_names_they_remove_under_the_base_path(
        agent, monkeypatch, tmp_path):
    node_dir = tmp_path / "repo" / "node"
    base = node_dir / "bloxberg_testnet"
    base.mkdir(parents=True)
    (node_dir / "polygon_amoy").mkdir()
    (node_dir / "polygon_amoy" / "ipfs_cache.txt").write_text("{}")
    (node_dir / "utils.py").write_text("the agent's code")
    (node_dir / "ipfs_cache.txt").write_text("[]")
    tree(base, STALE, 10 * DAY)
    tree(node_dir, STALE_THERE, 10 * DAY)
    tree(node_dir, USED_THERE, HOUR)
    tree(node_dir, MISNAMED[0], 10 * DAY)
    utils.record_extracted_image_tree(str(base), STALE)
    utils.record_extracted_image_tree(str(node_dir), STALE_THERE)
    utils.record_extracted_image_tree(str(node_dir), USED_THERE)
    gone = []
    for directory in (base, node_dir):
        aside = directory / f"{LEFT}.{RANDOM}.removing"
        (aside / "inner").mkdir(parents=True)
        age(aside / "inner", 2 * HOUR)
        age(aside, 2 * HOUR)
        staging = directory / f"{LEFT}.k3j2h1g0.unpacking"
        staging.mkdir()
        age(staging, 2 * HOUR)
        for name in (f"{LEFT}.tar.gz", f"temp_{LEFT}.tar", f".extracted-image-trees.{RANDOM}.writing"):
            (directory / name).write_text("left")
            age(directory / name, 2 * HOUR)
        young = directory / f"{STALE}.zz99yy88.removing"
        young.mkdir()
        age(young, HOUR / 2)
        (directory / f"{LEFT}.removing").mkdir()
        age(directory / f"{LEFT}.removing", 2 * HOUR)
        gone += [aside, aside / "inner", staging, directory / f"{LEFT}.tar.gz", directory / f"temp_{LEFT}.tar",
                 directory / f".extracted-image-trees.{RANDOM}.writing"]
    gone += [base / STALE, node_dir / STALE_THERE]
    gone += [path for root in (base / STALE, node_dir / STALE_THERE) for path in root.rglob("*")]
    before = snapshot(tmp_path)
    node = node_on(agent, monkeypatch, base)
    node._EtnyPoXNode__remove_leftovers()
    node._EtnyPoXNode__remove_stale_image_trees(set())
    removed = {os.path.relpath(path, tmp_path) for path in gone}
    after = {path: entry for path, entry in snapshot(tmp_path).items() if not path.endswith(".extracted-image-trees")}
    assert after == {path: entry for path, entry in before.items()
                     if path not in removed and not path.endswith(".extracted-image-trees")}
    assert utils.extracted_image_trees(str(base)) == []
    assert utils.extracted_image_trees(str(node_dir)) == [USED_THERE]


def test_the_leftover_pass_removes_a_set_aside_pin_cache_file_past_30_days_beside_a_newer_one(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    node_dir = tmp_path / "repo" / "node"
    base = node_dir / "bloxberg_testnet"
    base.mkdir(parents=True)
    oldest, older, newest = unreadable(base, 40), unreadable(base, 35), unreadable(base, 5)
    only_old, newest_old = unreadable(node_dir, 40), unreadable(node_dir, 31)
    left = [newest, newest_old]
    (base / f"ipfs_cache.txt.{int((time.time() - 50 * DAY) * 1e9)}.unreadable").mkdir()
    (base / "ipfs_cache.txt.1x.unreadable").write_text("not the agent's name")
    before = snapshot(tmp_path)
    node_on(agent, monkeypatch, base)._EtnyPoXNode__remove_leftovers()
    removed = {os.path.relpath(path, tmp_path) for path in (oldest, older, only_old)}
    assert snapshot(tmp_path) == {path: entry for path, entry in before.items() if path not in removed}
    assert all(path.exists() for path in left)
    assert sorted(record.getMessage() for record in caplog.records) == sorted(
        f"Removed {path}, a pin cache file set aside more than 30 days ago beside a newer one"
        for path in (oldest, older, only_old))
    assert utils.unreadable_pin_caches(str(base), time.time()) == []
    assert utils.UNREADABLE_MIN_AGE_SECONDS == 30 * DAY


def test_the_newest_set_aside_pin_cache_file_stays_whatever_its_age(tmp_path):
    only = unreadable(tmp_path, 400)
    assert utils.unreadable_pin_caches(str(tmp_path), time.time()) == []
    younger = unreadable(tmp_path, 29)
    assert utils.unreadable_pin_caches(str(tmp_path), time.time()) == [str(only)]
    assert younger.exists()


def test_a_set_aside_that_is_31_days_old_goes_and_one_of_29_stays_beside_a_newer_one(tmp_path):
    """The 30 days clause tells these two sets apart: 29 and 5 days leave
    both, 31 and 5 days remove the older."""
    younger = unreadable(tmp_path, 29)
    unreadable(tmp_path, 5)
    assert utils.unreadable_pin_caches(str(tmp_path), time.time()) == []
    older = unreadable(tmp_path, 31)
    assert utils.unreadable_pin_caches(str(tmp_path), time.time()) == [str(older)] and younger.exists()


@pytest.mark.parametrize("name", ["ipfs_cache.txt.20261201.unreadable", "ipfs_cache.txt." + "9" * 20 + ".unreadable",
                                  "ipfs_cache.txt." + "1" * 18 + ".unreadable", "ipfs_cache.txt.0" + "9" * 18 +
                                  ".unreadable", "FUTURE"],
                         ids=["8 digits", "20 digits", "18 digits", "a leading zero", "a time to come"])
def test_a_name_whose_number_is_no_time_the_agent_can_have_written_is_left_and_counts_for_nothing(tmp_path, name):
    if name == "FUTURE":
        name = f"ipfs_cache.txt.{int((time.time() + 400 * DAY) * 1e9)}.unreadable"
    (tmp_path / name).write_text("{\"cut")
    old = unreadable(tmp_path, 40)
    newer = unreadable(tmp_path, 35)
    # The hand-named file neither goes nor stands as the newest: the 40-day
    # one goes beside the 35-day one.
    assert utils.unreadable_pin_caches(str(tmp_path), time.time()) == [str(old)]
    assert newer.exists()


def test_a_removal_or_a_staging_aside_holding_a_registry_layout_is_no_misnamed_tree(
        agent, monkeypatch, tmp_path, caplog):
    """A <cid>.<8>.removing or .unpacking directory younger than an hour,
    which the leftover pass leaves at that age, is not said as a misnamed tree,
    under the base path or under node/; a misnamed tree under node/ is said
    with its node/ path."""
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    node_dir = tmp_path / "repo" / "node"
    base = node_dir / "bloxberg_testnet"
    base.mkdir(parents=True)
    for directory in (base, node_dir):
        tree(directory, f"{LEFT}.{RANDOM}.removing", HOUR / 2)
        tree(directory, f"{LEFT}.k3j2h1g0.unpacking", HOUR / 2)
    tree(node_dir, MISNAMED[0], 10 * DAY)
    monkeypatch.setattr(agent, "misnamed_image_trees_said", set())
    before = snapshot(tmp_path)
    node = node_on(agent, monkeypatch, base)
    node._EtnyPoXNode__remove_leftovers()
    node._EtnyPoXNode__remove_stale_image_trees(set())
    assert snapshot(tmp_path) == before
    assert [record.getMessage() for record in caplog.records] == [
        f"{node_dir / MISNAMED[0]} holds a docker registry's layout under a name that is no CID in canonical text; "
        f"it is no image tree and is left"]


def test_a_regular_file_moved_aside_under_node_is_removed_once_an_hour_old(agent, monkeypatch, tmp_path):
    node_dir = tmp_path / "repo" / "node"
    base = node_dir / "bloxberg_testnet"
    base.mkdir(parents=True)
    old, young = node_dir / f"{LEFT}.{RANDOM}.removing", node_dir / f"{STALE}.zz99yy88.removing"
    for path, seconds in ((old, 2 * HOUR), (young, HOUR / 2)):
        path.write_bytes(b"a file moved aside")
        age(path, seconds)
    node_on(agent, monkeypatch, base)._EtnyPoXNode__remove_leftovers()
    assert not old.exists() and young.exists()


def test_a_stale_tree_under_node_that_keep_names_stays(agent, monkeypatch, tmp_path):
    node_dir = tmp_path / "repo" / "node"
    base = node_dir / "bloxberg_testnet"
    base.mkdir(parents=True)
    tree(node_dir, STALE_THERE, 10 * DAY)
    tree(node_dir, STALE, 10 * DAY)
    node_on(agent, monkeypatch, base)._EtnyPoXNode__remove_stale_image_trees({STALE_THERE})
    assert (node_dir / STALE_THERE).is_dir() and not (node_dir / STALE).exists()


def test_the_handle_keeps_one_entry_for_each_esr_record_set_aside(agent, caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER.name)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    enclave, other = "0x" + "33" * 20, "0x" + "44" * 20
    key = "01" * 32
    check = node._EtnyPoXNode__esr_record_cid
    for i in range(100):
        assert check(enclave, key, f"{'z' * 90} {i}") is False
    assert check(enclave, key, f"{'z' * 90} 99") is False
    assert check(other, key, "/ipns/a name") is False
    assert node._esr_records_set_aside == {(enclave, key): "z" * 80, (other, key): "/ipns/a name"}
    assert len(caplog.records) == 2
    assert check(enclave, key, STALE) is True
    assert node._esr_records_set_aside == {(other, key): "/ipns/a name"}
    assert check(enclave, key, "not a cid") is False and len(caplog.records) == 3
