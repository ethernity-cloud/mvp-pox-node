"""What an archive's content causes is a refusal; what the node's state
causes is a fetch that failed; neither is Kubo's failure. An OSError that a
member's own name or kind causes while it is created (an errno of
utils.MEMBER_REFUSAL_ERRNOS) refuses the archive (ArchiveRefused); any other
OSError of the node's disk (no space) raises AnswerNotStored. Neither asks
for a restart of the IPFS service, the gateway or a second call of Kubo.
A removal that
raises anything, RecursionError among them, is a removal that failed: it
replaces no refusal on its way, ends no image tree pass and no leftover
pass, and makes __fetch_image_tree return False. A store that failed for
the node's disk is asked once in an order (download_many makes no further
attempt). Stand-ins raise the errors; the same on Windows and on POSIX."""
import errno
import importlib.util
import logging
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from tar_answers import (CID, LOGGER, answering_storage, archive, assert_nothing_left, linked, place)
from utils import AnswerNotStored, ArchiveRefused

NODE = Path(__file__).resolve().parents[1]
TREE = archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"layer"),
               (f"{CID}/manifest", "file", b"{}")).getvalue()


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def asking_storage(base, plain):
    """(Storage, calls, asked): tar_answers.answering_storage on `base` whose
    Kubo answers the plain `get` with `plain`, the parameters of every Kubo
    call appended to `asked`."""
    s, calls = answering_storage(base, plain=plain, gateway=plain)
    asked, api_call = [], s._api_call

    def asking(command, params=None, **kwargs):
        asked.append(dict(params))
        return api_call(command, params, **kwargs)

    s._api_call = asking
    return s, calls, asked


def failing(monkeypatch, call, ending, error):
    """Makes os.mkdir or os.open (`call`) raise OSError `error` for a path
    of the result that ends with `ending`."""
    real = getattr(os, call)

    def stand_in(path, *args, **kwargs):
        if f"{os.sep}{utils.STAGED_RESULT}{os.sep}" in os.fspath(path) and os.fspath(path).endswith(ending):
            raise OSError(error, os.strerror(error), os.fspath(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(utils.os, call, stand_in)


CREATIONS = {"mkdir": "docker", "open": "blob"}


@pytest.mark.parametrize("call", list(CREATIONS))
@pytest.mark.parametrize("error", sorted(utils.MEMBER_REFUSAL_ERRNOS), ids=lambda e: errno.errorcode[e])
def test_a_member_whose_creation_raises_an_errno_of_its_name_or_kind_is_refused_and_asks_nothing_else(
        tmp_path, monkeypatch, call, error):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    failing(monkeypatch, call, CREATIONS[call], error)
    s, calls, asked = asking_storage(destination.parent, TREE)
    with pytest.raises(ArchiveRefused, match="is not created"):
        s.download(CID, utils.DIRECTORY_KIND)
    assert calls == [] and asked == [{"arg": CID}]
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("call", list(CREATIONS) + ["write"])
def test_no_space_while_the_answer_or_a_member_is_written_is_no_refusal_and_asks_nothing_else(
        tmp_path, monkeypatch, call):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    if call == "write":
        # The first write is the answer's, into the staging directory.
        def full(descriptor, data):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

        monkeypatch.setattr(utils, "_write_all", full)
    else:
        failing(monkeypatch, call, CREATIONS[call], errno.ENOSPC)
    s, calls, asked = asking_storage(destination.parent, TREE)
    with pytest.raises(AnswerNotStored) as raised:
        s.download(CID, utils.DIRECTORY_KIND)
    assert not isinstance(raised.value, ArchiveRefused)
    assert isinstance(raised.value.__cause__, OSError) and raised.value.__cause__.errno == errno.ENOSPC
    # No restart of the IPFS service, no gateway, no second call of Kubo.
    assert calls == [] and asked == [{"arg": CID}]
    assert_nothing_left(destination, sentinel, outside, before)


def test_no_space_on_the_gateways_road_ends_an_artefacts_fetch_at_its_first_answer(tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    failing(monkeypatch, "open", "blob", errno.ENOSPC)
    s, calls, asked = asking_storage(destination.parent, TREE)
    s.ARTEFACT_GATEWAY_DELAY_SECONDS = 0
    with pytest.raises(AnswerNotStored):
        s.download_artefact(CID, utils.DIRECTORY_KIND)
    # One answer of the gateway, no second attempt, and Kubo is not asked.
    assert calls == [f"gateway {CID}?format=tar"] and asked == []
    assert_nothing_left(destination, sentinel, outside, before)


def test_a_refusal_whose_staging_removal_raises_is_still_what_the_caller_gets(tmp_path, monkeypatch, caplog):
    destination, sentinel, outside = place(tmp_path)
    rmtree = utils.shutil.rmtree

    def deep(path, *args, **kwargs):
        if str(path).endswith(utils.UNPACKING_SUFFIX):
            raise RecursionError("maximum recursion depth exceeded")
        return rmtree(path, *args, **kwargs)

    monkeypatch.setattr(utils.shutil, "rmtree", deep)
    with pytest.raises(ArchiveRefused):
        utils.unpack_archive([linked(outside)], CID, str(destination), utils.DIRECTORY_KIND, LOGGER)
    # An hour later the leftover pass takes it.
    leftovers = utils.removal_leftovers(str(destination.parent), time.time() + 2 * 3600)
    assert len(leftovers) == 1 and f"The staging directory {leftovers[0]} was not removed" in caplog.text
    assert not os.path.lexists(destination) and os.listdir(outside) == []


def pass_node(agent, base):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("failures")
    node.cache_config = SimpleNamespace(base_path=base)
    return node


def test_the_image_tree_pass_and_the_leftover_pass_go_on_after_a_removal_that_raises(
        agent, tmp_path, monkeypatch, caplog):
    base = tmp_path / "base"
    old = time.time() - 30 * 86400
    first, second = utils.unixfs_cid(b"first tree"), utils.unixfs_cid(b"second tree")
    for tree in (first, second):
        (base / tree / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
        utils.record_extracted_image_tree(str(base), tree)
        os.utime(base / tree, (old, old))
    for leftover in ("a", "b"):
        (base / f"{first}.{leftover * 8}.unpacking").mkdir()
        os.utime(base / f"{first}.{leftover * 8}.unpacking", (old, old))
    for name in (f"{first}.tar.gz", f"{second}.tar.gz"):
        (base / name).write_bytes(b"answer")
        os.utime(base / name, (old, old))
    rmtree, remove = utils.shutil.rmtree, os.remove
    raised = []

    def deep_rmtree(path, *args, **kwargs):
        name = os.path.basename(str(path))
        if name == f"{first}.aaaaaaaa.unpacking" or (name.startswith(f"{first}.") and name.endswith(".removing")):
            raised.append(name)
            raise RecursionError("maximum recursion depth exceeded")
        return rmtree(path, *args, **kwargs)

    def deep_remove(path, *args, **kwargs):
        if os.path.basename(str(path)) == f"{first}.tar.gz":
            raised.append(os.path.basename(str(path)))
            raise RecursionError("maximum recursion depth exceeded")
        return remove(path, *args, **kwargs)

    monkeypatch.setattr(utils.shutil, "rmtree", deep_rmtree)
    monkeypatch.setattr(utils.os, "remove", deep_remove)
    monkeypatch.setattr(agent, "PROCESS_START", 0.0)
    monkeypatch.setattr(agent.config, "image_tree_retention_days_default", 2, raising=False)
    node = pass_node(agent, base)
    node._EtnyPoXNode__remove_leftovers()
    node._EtnyPoXNode__remove_stale_image_trees(set())
    monkeypatch.setattr(utils.os, "remove", remove)
    left = sorted(os.listdir(base))
    # Each removal that raised left its entry, the ones after it went.
    assert len(raised) == 3
    aside = [name for name in left if name.endswith(utils.REMOVING_SUFFIX)]
    assert len(aside) == 1 and aside[0].startswith(f"{first}.")
    assert sorted(set(left) - set(aside)) == sorted([f"{first}.aaaaaaaa.unpacking", f"{first}.tar.gz",
                                                     utils.EXTRACTED_TREES_MARKER])
    assert utils.extracted_image_trees(str(base)) == []
    assert "Could not remove" in caplog.text and "Could not remove the image tree" in caplog.text


def test_a_store_that_failed_for_the_nodes_disk_is_asked_once_in_an_order(tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    failing(monkeypatch, "open", "blob", errno.ENOSPC)
    s, calls, asked = asking_storage(destination.parent, TREE)
    assert s.download_many([CID], utils.DIRECTORY_KIND, attempts=5, delay=0) is False
    # One plain call of Kubo, no second attempt, no gateway.
    assert asked == [{"arg": CID}] and calls == []
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("step", ["its removal", "its fetch"])
def test_fetch_image_tree_returns_false_for_a_recursion_error_of_its_removal_or_its_fetch(
        agent, tmp_path, monkeypatch, step):
    base = tmp_path / "base"
    (base / CID / "docker").mkdir(parents=True)

    def deep(*args, **kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    node = pass_node(agent, base)
    if step == "its removal":
        monkeypatch.setattr(agent, "remove_tree", deep)
        node.storage = SimpleNamespace(download_many=lambda *args, **kwargs: pytest.fail("fetched"))
    else:
        utils.record_extracted_image_tree(str(base), CID)
        node.storage = SimpleNamespace(download_many=deep)
    assert node._EtnyPoXNode__fetch_image_tree(CID, attempts=1, delay=0) is False
    assert (base / CID / "docker").is_dir()
