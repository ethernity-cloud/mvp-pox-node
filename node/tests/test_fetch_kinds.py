"""A caller says whether it fetches a file or a tree (utils.FILE_KIND,
DIRECTORY_KIND): utils.unpack_archive refuses an archive of the other kind
at its first member that shows it, before anything is renamed, on Kubo's
road and on the gateway's alike, where the gateway is asked for the archive
of either kind. Where a file is asked, an archive that is not one member
named by the CID (a first member below the CID, a member after the file) is
a broken answer. Where a directory is asked, a first member that is not
named by the CID (below it with no member for it, the root named by
another text, a name beside it) is a broken answer, and the gateway is
still asked; a first member named by the CID that is a file or a link, and
a later member beside the root, are refusals. A cached CID whose entry is
of the other kind is fetched again. The same on Windows and on POSIX."""
import io
import os

import pytest

import utils
from tar_answers import CID, Response, answering_storage, archive, assert_nothing_left, place, unpack
from utils import ArchiveRefused, BrokenAnswer, DIRECTORY_KIND, FILE_KIND

TREE = [(CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"layer")]
FILE = [(CID, "file", b"compose text")]


@pytest.mark.parametrize("members, kind, found", [(TREE, FILE_KIND, DIRECTORY_KIND),
                                                  (FILE, DIRECTORY_KIND, FILE_KIND)],
                         ids=["a directory's archive where a file is asked",
                              "a file's archive where a directory is asked"])
def test_an_archive_of_the_other_kind_is_refused_and_leaves_nothing(tmp_path, members, kind, found):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(ArchiveRefused, match=f"{CID} is a {found}, and a {kind} is asked"):
        unpack(archive(*members), destination, kind)
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("members", [
    [(f"{CID}/docker/blob", "file", b"layer")], [(f"{CID}.txt", "file", b"compose text")],
    [(CID, "file", b"compose text"), (CID, "file", b"again")], FILE + [(f"{CID}/x", "file", b"x")]],
    ids=["a first member below the CID", "a first member of another name", "the file named twice",
         "a member below the file"])
def test_where_a_file_is_asked_an_archive_that_is_not_one_member_named_by_the_cid_is_broken(tmp_path, members):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(BrokenAnswer, match="is no archive of one member named"):
        unpack(archive(*members), destination, FILE_KIND)
    assert_nothing_left(destination, sentinel, outside, before)


FIRST_NOT_THE_ROOT = {
    "a first member below the CID with no member for the CID": [(f"{CID}/docker", "dir", None),
                                                                (f"{CID}/docker/blob", "file", b"layer")],
    "a first member naming the root by another text": [("bafybeihdwdcefgh4dqkjv67uzcmw7ojee6xedzdetojuzjevtenxquvyku",
                                                        "dir", None)],
    "a first member beside the root": [(f"{CID}z", "dir", None), (CID, "dir", None)],
}


@pytest.mark.parametrize("case", list(FIRST_NOT_THE_ROOT))
def test_where_a_directory_is_asked_a_first_member_that_is_not_the_cid_is_a_broken_answer(tmp_path, case):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(BrokenAnswer, match="is no archive whose first member is"):
        unpack(archive(*FIRST_NOT_THE_ROOT[case]), destination, DIRECTORY_KIND)
    assert_nothing_left(destination, sentinel, outside, before)


def test_on_kubos_road_a_first_member_that_is_not_the_cid_is_no_refusal_and_the_gateway_is_asked(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    s, calls = answering_storage(destination.parent, plain=archive(*TREE[1:]).getvalue(),
                                 gateway=archive(*TREE).getvalue())
    s.download(CID, DIRECTORY_KIND)
    assert calls[:1] == [f"gateway {CID}?format=tar"] and os.path.isdir(destination / "docker")


@pytest.mark.parametrize("members, reason", [
    ([(CID, "dir", None), (f"{CID}z", "file", b"x")], "is not .* or below it"),
    ([(CID, "symlink", "elsewhere")], "is no regular file or directory"),
    ([(CID, "file", b"x")], f"{CID} is a file, and a directory is asked")],
    ids=["a later member beside the root", "a first member named by the CID that is a link",
         "a first member named by the CID that is a file"])
def test_where_a_directory_is_asked_the_member_named_by_the_cid_and_later_members_stay_refusals(
        tmp_path, members, reason):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(ArchiveRefused, match=reason):
        unpack(archive(*members), destination, DIRECTORY_KIND)
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("members, kind", [(TREE, FILE_KIND), (FILE, DIRECTORY_KIND)],
                         ids=["a directory where a file is asked", "a file where a directory is asked"])
def test_kubos_answer_of_the_other_kind_is_refused_and_leaves_nothing(tmp_path, members, kind):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, calls = answering_storage(destination.parent, plain=archive(*members).getvalue())
    with pytest.raises(ArchiveRefused):
        s.download(CID, kind)
    assert calls == []
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("members, kind", [(TREE, FILE_KIND), (FILE, DIRECTORY_KIND)],
                         ids=["a directory where a file is asked", "a file where a directory is asked"])
def test_on_the_gateways_road_the_other_kind_is_refused_by_its_archive_and_leaves_nothing(tmp_path, members, kind):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, calls = answering_storage(destination.parent, gateway=archive(*members).getvalue())
    s.connected = False
    s.connect = lambda attempts=3: False
    with pytest.raises(ArchiveRefused, match="is asked"):
        s.download(CID, kind)
    # The archive, and nothing else, was asked of the gateway.
    assert calls == [f"gateway {CID}?format=tar"]
    assert_nothing_left(destination, sentinel, outside, before)


def test_a_cached_cid_whose_entry_is_of_the_other_kind_is_fetched_again(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    (destination / "left").mkdir(parents=True)
    s, calls = answering_storage(destination.parent, plain=archive(*FILE).getvalue())
    s.cache.contains = lambda cid: cid == CID
    s.download(CID, FILE_KIND)
    assert destination.is_file() and destination.read_bytes() == b"compose text"
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])
