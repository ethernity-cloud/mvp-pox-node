"""An entry under the base path is reused only as what it is: a cached CID
is reused where os.lstat reads a regular file for a file, whose bytes give
the CID (utils._reusable), and a directory for a tree (utils._holds), its
modification time set. Any other entry named by
the CID (a symbolic link, a FIFO) is not reused and nothing is done through
it: no os.utime, no read, and the entry the link names is left as it was;
the entry itself is removed with os.remove (utils.remove_other_entry),
whether the pin cache names the CID or not, and the CID fetched again, on
download and on download_artefact. A real symbolic link is made on POSIX
alone (Windows makes none without a privilege: the cases are skipped
there); the stand-in of os.lstat that reads a regular file as a FIFO runs
everywhere and shows the decision and the removal of that one entry."""
import os
import stat
import time

import pytest

import utils
from tar_answers import CID, answering_storage, archive, place

FILE_BODY = archive((CID, "file", b"the fetched file")).getvalue()
TREE_BODY = archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"x")).getvalue()


def cached_storage(base, body, monkeypatch):
    """(Storage, calls, touched): answering_storage on `base` whose Kubo
    and gateway answer `body`, whose pin cache names CID; the paths
    os.utime is asked for are appended to touched."""
    s, calls = answering_storage(base, plain=body, gateway=body)
    s.cache.contains = lambda cid: cid == CID
    s.ARTEFACT_GATEWAY_DELAY_SECONDS = 0
    touched = []
    utime = os.utime
    monkeypatch.setattr(utils.os, "utime", lambda path, *args, **kwargs: touched.append(str(path))
                        or utime(path, *args, **kwargs))
    return s, calls, touched


def symlink_or_skip(target, link):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"no symbolic link is made here ({e})")


@pytest.mark.parametrize("cached", [True, False], ids=["cached", "not cached"])
@pytest.mark.parametrize("fetch", ["download", "download_artefact"])
@pytest.mark.parametrize("kind", [utils.FILE_KIND, utils.DIRECTORY_KIND])
def test_a_symbolic_link_named_by_a_cid_is_removed_and_the_cid_fetched_again(tmp_path, monkeypatch, fetch, kind,
                                                                               cached):
    destination, sentinel, outside = place(tmp_path)
    if kind == utils.FILE_KIND:
        target = outside / "key"
        target.write_bytes(b"a file of the node")
    else:
        target = outside / "tree"
        (target / "docker").mkdir(parents=True)
    old = time.time() - 3 * 86400
    os.utime(target, (old, old))
    symlink_or_skip(str(target), str(destination))
    s, calls, touched = cached_storage(destination.parent,
                                       FILE_BODY if kind == utils.FILE_KIND else TREE_BODY, monkeypatch)
    if not cached:
        s.cache.contains = lambda cid: False
    getattr(s, fetch)(CID, kind)
    # The link is gone, the CID fetched again, and the entry it named left
    # as it was, its modification time too.
    mode = os.lstat(destination).st_mode
    assert stat.S_ISREG(mode) if kind == utils.FILE_KIND else stat.S_ISDIR(mode)
    assert "cache.add" in calls and str(destination) not in touched
    assert os.stat(target).st_mtime == pytest.approx(old)
    if kind == utils.FILE_KIND:
        assert destination.read_bytes() == b"the fetched file" and target.read_bytes() == b"a file of the node"
    else:
        assert sorted(os.listdir(target)) == ["docker"]


@pytest.mark.parametrize("fetch", ["download", "download_artefact"])
def test_an_entry_os_lstat_reads_as_neither_a_file_nor_a_directory_is_not_reused_and_removed(tmp_path, monkeypatch,
                                                                                             fetch):
    destination, sentinel, outside = place(tmp_path)
    destination.write_bytes(b"read as a FIFO")
    s, calls, touched = cached_storage(destination.parent, FILE_BODY, monkeypatch)
    lstat = os.lstat
    removed = []

    def as_fifo(path, *args, **kwargs):
        status = lstat(path, *args, **kwargs)
        if os.fspath(path) == str(destination) and not removed:
            return os.stat_result((stat.S_IFIFO | 0o644,) + tuple(status)[1:])
        return status

    remove = os.remove
    monkeypatch.setattr(utils.os, "lstat", as_fifo)
    monkeypatch.setattr(utils.os, "remove", lambda path: removed.append(os.fspath(path)) or remove(path))
    getattr(s, fetch)(CID, utils.FILE_KIND)
    assert removed[:1] == [str(destination)] and str(destination) not in touched
    assert destination.read_bytes() == b"the fetched file" and "cache.add" in calls
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


@pytest.mark.parametrize("fetch", ["download", "download_artefact"])
@pytest.mark.parametrize("kind", [utils.FILE_KIND, utils.DIRECTORY_KIND])
def test_a_regular_file_and_a_directory_are_reused_and_touched(tmp_path, monkeypatch, fetch, kind):
    """A file is reused where its bytes give its CID: it is named by the CID
    of its bytes here."""
    destination, sentinel, outside = place(tmp_path)
    cid = CID
    if kind == utils.FILE_KIND:
        cid = utils.unixfs_cid(b"fetched before")
        destination = destination.parent / cid
        destination.write_bytes(b"fetched before")
    else:
        (destination / "docker").mkdir(parents=True)
    s, calls, touched = cached_storage(destination.parent, FILE_BODY, monkeypatch)
    s.cache.contains = lambda asked: asked == cid
    getattr(s, fetch)(cid, kind)
    assert calls == [] and touched == [str(destination)]
    if kind == utils.FILE_KIND:
        assert destination.read_bytes() == b"fetched before"
    else:
        assert sorted(os.listdir(destination)) == ["docker"]
