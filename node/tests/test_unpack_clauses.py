"""Clauses of the agent's unpacking and of write_beside that no other test
notices missing: the exact modes of what unpack_archive makes, under a umask
the test sets (POSIX: the Windows run skips it, Windows keeping no such
modes); the exclusive creation of a file, on a file system that folds case
(the Windows run shows the refusal; a POSIX run on a file system that keeps
case shows both files taken); a refusal over a destination that is a file;
a tree the agent's file does not name whose fetch fails stays unnamed; a
file that replaces a file with one rename; the pull of an order's images
and an integration test whose tree is refused; and write_beside's flush
before its sync and its file's mode (the mode on POSIX alone)."""
import importlib.util
import logging
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from tar_answers import CID, archive, assert_nothing_left, contents, place, unpack
from utils import ArchiveRefused

NODE = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


@pytest.mark.skipif(os.name != "posix", reason="Windows keeps no POSIX modes")
@pytest.mark.parametrize("umask, directory, file", [(0, 0o755, 0o644), (0o027, 0o750, 0o640)],
                         ids=["umask 0", "umask 027"])
def test_the_modes_of_what_an_unpack_makes_are_its_fixed_modes_less_the_umask(tmp_path, umask, directory, file):
    destination, sentinel, outside = place(tmp_path)
    single = tmp_path / "base" / utils.unixfs_cid(b"a file's CID")
    earlier = os.umask(umask)
    try:
        # Setuid and world-writable modes in the archive are not applied.
        unpack(archive((CID, "dir", None), (f"{CID}/named", "dir", None), (f"{CID}/named/inner", "dir", None),
                       (f"{CID}/named/inner/file", "file", b"x")), destination)
        utils.unpack_archive([archive((single.name, "file", b"f")).getvalue()], single.name, str(single),
                             utils.FILE_KIND, logging.getLogger("modes"))
    finally:
        os.umask(earlier)
    assert [mode(destination), mode(destination / "named"), mode(destination / "named" / "inner"),
            mode(destination / "named" / "inner" / "file"), mode(single)] == [directory, directory, directory, file,
                                                                             file]


def folds_case(directory):
    """Whether the file system of `directory` folds the case of names."""
    probe = directory / "case-probe"
    probe.write_text("")
    try:
        return (directory / "CASE-PROBE").exists()
    finally:
        probe.unlink()


@pytest.mark.parametrize("members", [
    [(CID, "dir", None), (f"{CID}/a", "file", b"first"), (f"{CID}/A", "file", b"second")],
    [(CID, "dir", None), (f"{CID}/d", "dir", None), (f"{CID}/D", "dir", None), (f"{CID}/D/x", "file", b"below")],
    [(CID, "dir", None), (f"{CID}/f", "file", b"file"), (f"{CID}/F", "dir", None), (f"{CID}/F/x", "file", b"below")],
], ids=["two files", "a directory and one of its other case holding a file",
        "a file and a directory of its other case holding a file"])
def test_names_that_differ_in_case_alone_are_refused_where_the_file_system_folds_case(tmp_path, members):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    if folds_case(tmp_path):
        with pytest.raises(ArchiveRefused, match="is not created"):
            unpack(archive(*members), destination)
        assert_nothing_left(destination, sentinel, outside, before)
    else:
        unpack(archive(*members), destination)
        assert set(contents(destination)) >= {name.split("/", 1)[1] for name, kind, _ in members if name != CID}


def test_a_refusal_over_a_destination_that_is_a_file_leaves_the_file(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    destination.write_bytes(b"the file an earlier fetch wrote")
    with pytest.raises(ArchiveRefused):
        unpack(archive((CID, "dir", None), (f"{CID}/a", "symlink", str(outside))), destination)
    assert destination.read_bytes() == b"the file an earlier fetch wrote"
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"]) and os.listdir(outside) == []


def test_a_tree_the_agents_file_does_not_name_whose_fetch_fails_stays_unnamed(agent, tmp_path):
    base = tmp_path / "base"
    (base / CID / "docker").mkdir(parents=True)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("clauses")
    node.cache_config = SimpleNamespace(base_path=base)
    node.storage = SimpleNamespace(download_many=lambda hashes, kind, attempts, delay, **bounds: False)
    assert node._EtnyPoXNode__fetch_image_tree(CID, attempts=1, delay=0) is False
    assert utils.extracted_image_trees(str(base)) == []
    # The directory it did not extract was removed before the fetch.
    assert os.listdir(base) == []


def test_a_file_replaces_a_file_with_one_rename_and_nothing_moved_aside(tmp_path, monkeypatch):
    (tmp_path / "result").write_bytes(b"new")
    (tmp_path / "destination").write_bytes(b"earlier")
    replaced, replace = [], os.replace
    monkeypatch.setattr(utils.os, "replace", lambda source, target: replaced.append(target) or replace(source, target))
    utils._replace_path(str(tmp_path / "result"), str(tmp_path / "destination"), logging.getLogger("clauses"))
    assert replaced == [str(tmp_path / "destination")]
    assert sorted(os.listdir(tmp_path)) == ["destination"] and (tmp_path / "destination").read_bytes() == b"new"


def refusing_node(agent, tmp_path):
    """An EtnyPoXNode whose image tree fetch raises the refusal of the
    tree's content."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("clauses")
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    node._EtnyPoXNode__pox_is_12 = True

    def refused(enclave_image_hash, attempts, delay, **bounds):
        raise ArchiveRefused(enclave_image_hash, f"the member '{enclave_image_hash}/a' is no regular file or directory")

    node._EtnyPoXNode__fetch_image_tree = refused
    return node


def test_the_pull_of_an_orders_images_ends_with_the_refusal_of_its_tree(agent, tmp_path):
    node = refusing_node(agent, tmp_path)
    with pytest.raises(agent.EnclaveFailed, match="the node refuses the content of the image tree"):
        node._EtnyPoXNode__pull_enclave_images(["localhost:5000/etny-las:latest"], CID, time.monotonic() + 900)


def test_an_integration_test_whose_tree_is_refused_ends_unpassed_and_cleans_up(agent, tmp_path, caplog):
    node = refusing_node(agent, tmp_path)
    cleaned = []
    compose = utils.unixfs_cid(b"compose")

    def download_many(hashes, kind, attempts, delay, **bounds):
        assert hashes == [compose] and kind == utils.FILE_KIND
        (tmp_path / compose).write_bytes(b"services:\n  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n"
                                         b"networks:\n  ethernity:\n    external: true\n")
        return True

    node.storage = SimpleNamespace(download_many=download_many)
    node._EtnyPoXNode__trustedzones = {"etny-pynithy-testnet": "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (CID, compose)
    node._EtnyPoXNode__clean_up_integration_test = lambda: cleaned.append(True)
    assert node._EtnyPoXNode__run_integration_test("etny-pynithy-testnet") is None
    assert cleaned == [True]
    assert "Integration test of etny-pynithy-testnet: the node refuses the content of its image." in caplog.text


def test_write_beside_flushes_before_it_syncs_and_its_file_has_mode_600(tmp_path, monkeypatch):
    target = tmp_path / utils.EXTRACTED_TREES_MARKER
    target.write_text("[]")
    seen, fsync, replace = [], os.fsync, os.replace

    def syncing(descriptor):
        seen.append(("fsync", os.fstat(descriptor).st_size))
        return fsync(descriptor)

    def replacing(source, destination):
        seen.append(("replace", mode(source)))
        return replace(source, destination)

    monkeypatch.setattr(utils.os, "fsync", syncing)
    monkeypatch.setattr(utils.os, "replace", replacing)
    text = '["' + CID + '"]'
    utils.write_beside(str(target), text)
    # The whole text is in the file when it is synced: flushed before.
    assert seen[0] == ("fsync", len(text.encode()))
    assert seen[1][0] == "replace" and target.read_text() == text
    if os.name == "posix":
        assert seen[1][1] == 0o600 and mode(target) == 0o600
