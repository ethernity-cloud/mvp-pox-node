"""A tree's directory changes only by renames of complete extractions this
agent made, and a tree stays named in the file of extracted trees through a
replacement. utils._replace_path moves the earlier directory aside to a
name of its own (<cid>.<8 random characters>.removing), renames the
complete extraction in, renames the earlier directory back when that
rename fails, and logs a removal of the aside directory that fails, which
then stops no later replacement. A fetch that fails at any step leaves the
tree named and its directory complete; a named tree with no directory is
fetched and renamed in; the image tree pass forgets a name whose directory
is absent. Driven through Storage.download with the Kubo and gateway
answers of tar_answers.answering_storage, and through etny-node.py's
__fetch_image_tree and __remove_stale_image_trees on an EtnyPoXNode built
without __init__. The same on Windows and on POSIX."""
import importlib.util
import logging
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from tar_answers import CID, answering_storage, archive, contents, named_tree, place

NODE = Path(__file__).resolve().parents[1]
FETCHED = {"docker": None, "docker/blob": b"fetched"}
BEFORE = {"docker": None, "docker/blob": b"extracted before"}


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fetched_tree(blob=b"fetched"):
    return archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", blob)).getvalue()


@pytest.mark.parametrize("step", ["the first rename", "the second rename"])
def test_a_fetch_that_fails_at_a_rename_of_the_swap_leaves_the_tree_named_and_its_directory_whole(
        tmp_path, monkeypatch, step):
    destination, sentinel, outside = place(tmp_path)
    named_tree(destination)
    rename, renames = os.rename, []

    def failing_rename(source, target):
        source, target = str(source), str(target)
        renames.append((os.path.basename(source), os.path.basename(target)))
        if step == "the first rename" and source == str(destination):
            raise PermissionError(13, "Permission denied", source)
        if step == "the second rename" and target == str(destination) and source.endswith(utils.STAGED_RESULT):
            raise PermissionError(13, "Permission denied", target)
        return rename(source, target)

    monkeypatch.setattr(utils.os, "rename", failing_rename)
    s, calls = answering_storage(destination.parent, plain=fetched_tree())
    s.gateway = None
    with pytest.raises(Exception) as raised:
        s.download(CID, utils.DIRECTORY_KIND)
    monkeypatch.setattr(utils.os, "rename", rename)
    assert isinstance(raised.value, PermissionError) or isinstance(raised.value.__cause__, PermissionError)
    assert contents(destination) == BEFORE
    assert utils.extracted_image_trees(str(destination.parent)) == [CID]
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel", utils.EXTRACTED_TREES_MARKER])
    if step == "the second rename":
        # The earlier directory went aside under a name of its own and came back.
        aside = renames[0][1]
        assert renames[0][0] == CID and aside.startswith(f"{CID}.") and aside.endswith(utils.REMOVING_SUFFIX)
        assert len(aside) == len(CID) + 1 + 8 + len(utils.REMOVING_SUFFIX)
        assert renames[-1] == (aside, CID)


def test_an_aside_directory_that_cannot_be_removed_is_logged_and_stops_no_later_replacement(
        tmp_path, monkeypatch, caplog):
    destination, sentinel, outside = place(tmp_path)
    named_tree(destination)
    rmtree = utils.shutil.rmtree

    def failing_rmtree(path, *args, **kwargs):
        if str(path).endswith(utils.REMOVING_SUFFIX):
            raise PermissionError(13, "Permission denied", str(path))
        return rmtree(path, *args, **kwargs)

    monkeypatch.setattr(utils.shutil, "rmtree", failing_rmtree)
    s, calls = answering_storage(destination.parent, plain=fetched_tree())
    s.download(CID, utils.DIRECTORY_KIND)
    assert contents(destination) == FETCHED
    asides = [name for name in os.listdir(destination.parent) if name.endswith(utils.REMOVING_SUFFIX)]
    assert len(asides) == 1 and contents(destination.parent / asides[0]) == BEFORE
    # The aside keeps the modification time of the directory it was: the
    # earlier extraction's, aged here an hour past.
    later = os.stat(destination.parent / asides[0]).st_mtime + 2 * 3600
    assert utils.removal_leftovers(str(destination.parent), later) == [str(destination.parent / asides[0])]
    assert f"{destination.parent / asides[0]}, which {destination} replaced, was not removed" in caplog.text
    # The next replacement moves the directory aside under another name.
    s, calls = answering_storage(destination.parent, plain=fetched_tree(b"fetched again"))
    s.download(CID, utils.DIRECTORY_KIND)
    assert contents(destination) == {"docker": None, "docker/blob": b"fetched again"}
    later = [name for name in os.listdir(destination.parent) if name.endswith(utils.REMOVING_SUFFIX)]
    assert len(later) == 2 and asides[0] in later
    assert utils.extracted_image_trees(str(destination.parent)) == [CID]


def fetching_node(agent, base, storage):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("tree-replacement")
    node.cache_config = SimpleNamespace(base_path=base)
    node.storage = storage
    return node


def test_a_named_tree_with_no_directory_is_fetched_and_renamed_in(agent, tmp_path):
    destination, sentinel, outside = place(tmp_path)
    # A stop between the swap's two renames leaves the tree named with no
    # directory under its name.
    utils.record_extracted_image_tree(str(destination.parent), CID)
    s, calls = answering_storage(destination.parent, plain=fetched_tree())
    node = fetching_node(agent, destination.parent, s)
    assert node._EtnyPoXNode__fetch_image_tree(CID, attempts=1, delay=0) is True
    assert contents(destination) == FETCHED
    assert utils.extracted_image_trees(str(destination.parent)) == [CID]
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel", utils.EXTRACTED_TREES_MARKER])


def test_the_image_tree_pass_forgets_a_name_whose_directory_is_absent(agent, tmp_path, monkeypatch):
    base = tmp_path / "base"
    kept, absent = utils.unixfs_cid(b"a tree with its directory"), utils.unixfs_cid(b"a tree without one")
    (base / kept / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
    for tree in (absent, kept):
        utils.record_extracted_image_tree(str(base), tree)
    monkeypatch.setattr(agent, "PROCESS_START", time.time())
    monkeypatch.setattr(agent.config, "image_tree_retention_days_default", 2, raising=False)
    node = fetching_node(agent, base, None)
    node._EtnyPoXNode__remove_stale_image_trees(set())
    assert utils.extracted_image_trees(str(base)) == [kept]
    assert (base / kept / utils.IMAGE_TREE_REGISTRY).is_dir()
