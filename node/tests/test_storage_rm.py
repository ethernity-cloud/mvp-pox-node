"""utils.Storage.rm removes exactly the entry named by a CID in canonical text
directly under the target and directly under the directory earlier versions
kept downloads in (the target's parent), both absolute paths fixed when the
Storage is made, whatever the process's working directory: a regular file or
a symbolic link with os.remove (a link as a link), a directory that is no
image tree whole and forgotten from the file of extracted trees, an image
tree not at all; then the cache entry. A string that is no CID in canonical
text raises ValueError and nothing changes. Each case runs with the working
directory set to another directory holding entries of the same names, and
compares the whole temporary directory before and after."""
import logging
import os
import stat
from pathlib import Path

import pytest

import utils
from utils import Storage

V0 = "QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN"
V1 = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
DIRECTORY = utils.unixfs_cid(b"a directory that is no image tree")
TREE = utils.unixfs_cid(b"an image tree")
LINK = utils.unixfs_cid(b"a symbolic link")
EARLIER = utils.unixfs_cid(b"a download of an earlier version")
# 46 characters that begin Qm and are no CID in canonical text.
TOKEN = "Qm" + "0" * 44
REFUSED = ["orders", "", f"{V1} ", V1.upper(), TOKEN]
REFUSED_IDS = ["orders", "empty", "trailing space", "upper-case base32", "token of 46 characters"]


class CacheRecorder:
    def __init__(self):
        self.removed = []

    def rem(self, value):
        self.removed.append(value)


def layout(tmp_path):
    """(target, earlier, elsewhere): the target tmp_path/repo/node/
    bloxberg_testnet, the earlier versions' directory tmp_path/repo/node, and
    tmp_path/elsewhere, which holds an entry of each name the cases use;
    tmp_path/link-target is the file the link names."""
    earlier = tmp_path / "repo" / "node"
    target = earlier / "bloxberg_testnet"
    (target / "orders" / "12").mkdir(parents=True)
    (target / "orders" / "12" / "placed_at").write_text("1")
    (target / V0).write_text("a CIDv0 file")
    (target / V1).write_text("a CIDv1 file")
    (target / DIRECTORY / "inner").mkdir(parents=True)
    (target / DIRECTORY / "inner" / "file").write_text("held by a directory that is no image tree")
    (target / TREE / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
    (target / TREE / utils.IMAGE_TREE_REGISTRY / "blob").write_text("layer")
    utils.record_extracted_image_tree(str(target), TREE)
    utils.record_extracted_image_tree(str(target), DIRECTORY)
    (earlier / EARLIER).write_text("a download of an earlier version")
    (earlier / "etny-node.py").write_text("the agent")
    elsewhere = tmp_path / "elsewhere"
    for name in (V0, V1, DIRECTORY, TREE, LINK, EARLIER):
        (elsewhere / name).mkdir(parents=True)
        (elsewhere / name / "kept").write_text(f"{name} in the working directory")
    (tmp_path / "link-target").write_text("what the link names")
    return target, earlier, elsewhere


def snapshot(root):
    """{relative path: (kind, bytes of a regular file, link target)} of
    everything under `root`, no link followed."""
    found = {}
    for directory, dirs, files in os.walk(root):
        for name in dirs + files:
            path = os.path.join(directory, name)
            mode = os.lstat(path).st_mode
            found[os.path.relpath(path, root)] = (stat.S_IFMT(mode),
                                                  Path(path).read_bytes() if stat.S_ISREG(mode) else None,
                                                  os.readlink(path) if stat.S_ISLNK(mode) else None)
    return found


def storage_on(target):
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("storage-rm")
    s.download_directories = (os.path.abspath(target), os.path.dirname(os.path.abspath(target)))
    s.cache = CacheRecorder()
    return s


def under(*parts):
    return os.path.join(*parts)


TARGET = under("repo", "node", "bloxberg_testnet")
MARKER = under(TARGET, utils.EXTRACTED_TREES_MARKER)


@pytest.mark.parametrize("cid, removed", [
    (V0, [under(TARGET, V0)]),
    (V1, [under(TARGET, V1)]),
    (DIRECTORY, [under(TARGET, DIRECTORY), under(TARGET, DIRECTORY, "inner"), under(TARGET, DIRECTORY, "inner", "file")]),
    (TREE, []),
    (EARLIER, [under("repo", "node", EARLIER)]),
], ids=["a CIDv0 file", "a CIDv1 file", "a directory that is no image tree", "an image tree",
        "an entry of the earlier versions' directory"])
def test_rm_removes_the_entry_its_cid_names_under_the_two_directories_and_nothing_in_the_working_directory(
        tmp_path, monkeypatch, cid, removed):
    target, earlier, elsewhere = layout(tmp_path)
    monkeypatch.chdir(elsewhere)
    before = snapshot(tmp_path)
    s = storage_on(target)
    s.rm(cid)
    after = snapshot(tmp_path)
    expected = {path: entry for path, entry in before.items() if path not in removed and path != MARKER}
    assert {path: entry for path, entry in after.items() if path != MARKER} == expected
    assert s.cache.removed == [cid]
    assert utils.extracted_image_trees(str(target)) == ([TREE] if cid == DIRECTORY else [TREE, DIRECTORY])


def test_rm_removes_a_symbolic_link_as_a_link_and_its_target_stays(tmp_path, monkeypatch):
    target, earlier, elsewhere = layout(tmp_path)
    try:
        os.symlink(tmp_path / "link-target", target / LINK)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"this platform makes no symbolic link here ({e})")
    monkeypatch.chdir(elsewhere)
    before = snapshot(tmp_path)
    s = storage_on(target)
    s.rm(LINK)
    after = snapshot(tmp_path)
    assert after == {path: entry for path, entry in before.items() if path != under(TARGET, LINK)}
    assert (tmp_path / "link-target").read_text() == "what the link names"
    assert s.cache.removed == [LINK]


@pytest.mark.parametrize("value", REFUSED, ids=REFUSED_IDS)
def test_rm_refuses_a_string_that_is_no_canonical_cid_and_nothing_changes(tmp_path, monkeypatch, value):
    target, earlier, elsewhere = layout(tmp_path)
    monkeypatch.chdir(target)
    before = snapshot(tmp_path)
    s = storage_on(target)
    with pytest.raises(ValueError, match="is not a CID in canonical text; nothing is removed"):
        s.rm(value)
    assert snapshot(tmp_path) == before
    assert s.cache.removed == []


def test_a_removal_that_fails_is_logged_with_its_path_and_raised_and_the_cache_entry_stays(
        tmp_path, monkeypatch, caplog):
    target, earlier, elsewhere = layout(tmp_path)
    monkeypatch.chdir(elsewhere)

    def refused(path):
        raise PermissionError(13, "Permission denied", path)

    monkeypatch.setattr(utils.os, "remove", refused)
    s = storage_on(target)
    with pytest.raises(PermissionError):
        s.rm(V1)
    assert s.cache.removed == []
    assert any(f"Error while removing '{os.path.join(str(target), V1)}'" in record.getMessage()
               for record in caplog.records)


EARLIER_DIRECTORY = utils.unixfs_cid(b"a directory of an earlier version")
EARLIER_TREE = utils.unixfs_cid(b"an image tree of an earlier version")


def test_rm_removes_a_directory_under_the_earlier_versions_directory_whole_and_leaves_an_image_tree_there(
        tmp_path, monkeypatch):
    target, earlier, elsewhere = layout(tmp_path)
    (earlier / EARLIER_DIRECTORY / "inner").mkdir(parents=True)
    (earlier / EARLIER_DIRECTORY / "inner" / "file").write_text("held by an earlier version's directory")
    (earlier / EARLIER_TREE / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
    for name in (EARLIER_DIRECTORY, EARLIER_TREE):
        utils.record_extracted_image_tree(str(earlier), name)
    monkeypatch.chdir(elsewhere)
    before = snapshot(tmp_path)
    s = storage_on(target)
    s.rm(EARLIER_DIRECTORY)
    s.rm(EARLIER_TREE)
    removed = {under("repo", "node", EARLIER_DIRECTORY), under("repo", "node", EARLIER_DIRECTORY, "inner"),
               under("repo", "node", EARLIER_DIRECTORY, "inner", "file")}
    marker = under("repo", "node", utils.EXTRACTED_TREES_MARKER)
    assert {path: entry for path, entry in snapshot(tmp_path).items() if path != marker} == {
        path: entry for path, entry in before.items() if path not in removed and path != marker}
    assert utils.extracted_image_trees(str(earlier)) == [EARLIER_TREE]
    assert s.cache.removed == [EARLIER_DIRECTORY, EARLIER_TREE]


def test_rm_leaves_an_entry_of_another_kind_and_removes_the_cache_entry(tmp_path, monkeypatch, caplog):
    """os.lstat's stand-in reads the regular file V1 as a FIFO (the same on
    Windows and on POSIX; a real FIFO is made on POSIX alone)."""
    caplog.set_level(logging.INFO)
    target, earlier, elsewhere = layout(tmp_path)
    monkeypatch.chdir(elsewhere)
    before = snapshot(tmp_path)
    lstat = os.lstat

    def as_fifo(path, *args, **kwargs):
        status = lstat(path, *args, **kwargs)
        if os.path.basename(os.fspath(path)) == V1:
            return os.stat_result((stat.S_IFIFO | 0o644,) + tuple(status)[1:])
        return status

    monkeypatch.setattr(utils.os, "lstat", as_fifo)
    s = storage_on(target)
    s.rm(V1)
    monkeypatch.setattr(utils.os, "lstat", lstat)
    assert snapshot(tmp_path) == before
    assert s.cache.removed == [V1]
    assert f"{os.path.join(str(target), V1)} is no file, link or directory; it is left" in caplog.text


def test_a_storage_fixes_the_two_directories_as_absolute_paths_when_it_is_made(tmp_path, monkeypatch):
    target, earlier, elsewhere = layout(tmp_path)
    monkeypatch.setattr(Storage, "_setup_session_and_executor", lambda self: None)
    monkeypatch.setattr(Storage, "_parse_multiaddr", lambda self, ma: "http://127.0.0.1:5001")
    monkeypatch.setattr(Storage, "_check_and_upgrade_ipfs_version", lambda self: None)
    monkeypatch.setattr(Storage, "_detect_and_handle_version_change", lambda self: None)
    monkeypatch.setattr(Storage, "_connect_and_configure", lambda self: None)
    s = Storage([], 60, "/ip4/127.0.0.1/tcp/5001/http", "https://gw.example", CacheRecorder(), None,
                logging.getLogger("storage-rm"), target, None, "0.43.1", "bloxberg_testnet")
    assert s.download_directories == (str(target), str(earlier))
    monkeypatch.chdir(elsewhere)
    s.rm(V0)
    assert not (target / V0).exists() and (elsewhere / V0 / "kept").exists()
