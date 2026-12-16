"""utils.unpack_archive, the agent's one unpacking of what IPFS answers, and
the two places that use it (Storage._download_from_local_ipfs, Kubo's plain
`get`; Storage.fetch_ipfs_content, the gateway's archive). It takes files of the
regular-file type and directories named <cid> or below <cid>/ by
plain segments, each name once, a directory excepted, which may be named
again, and writes every byte itself into a staging directory beside the
destination, whose result it renames to the destination; any other member
refuses the whole archive (ArchiveRefused), and nothing stays at the
destination or beside it. The archives are built in memory (tar_answers);
the destination's parent holds a sentinel file that no case may change. No
IPFS: the Storage is built without __init__ and its Kubo and gateway
answers are the archives. The same on Windows and on POSIX, but for the
modes, which a POSIX run alone checks."""
import io
import os
import stat
import tarfile

import pytest

import utils
from tar_answers import (CID, SENTINEL, answering_storage, archive, assert_nothing_left, contents, linked, named_tree,
                         place, unpack)
from utils import ArchiveRefused


def test_an_archive_of_files_and_directories_gives_exactly_those(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    unpack(archive((CID, "dir", None), (f"{CID}/docker", "dir", None),
                   (f"{CID}/docker/registry", "dir", None),
                   (f"{CID}/docker/registry/blob", "file", b"layer bytes"),
                   (f"{CID}/docker", "dir", None),
                   (f"{CID}/manifest", "file", b"{}"),
                   (f"{CID}/named", "dir", None), (f"{CID}/named/parent", "dir", None),
                   (f"{CID}/named/parent/file", "file", b"x")), destination)
    assert contents(destination) == {"docker": None, "docker/registry": None, "docker/registry/blob": b"layer bytes",
                                     "manifest": b"{}", "named": None, "named/parent": None,
                                     "named/parent/file": b"x"}
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])
    assert sentinel.read_bytes() == SENTINEL
    if os.name != "nt":
        # The archive's setuid and world-writable modes are not applied.
        assert stat.S_IMODE(os.stat(destination / "manifest").st_mode) & 0o7022 == 0
        assert stat.S_IMODE(os.stat(destination / "docker").st_mode) & 0o7022 == 0


def test_a_files_archive_gives_the_file(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    unpack(archive((CID, "file", b"compose text")), destination, kind=utils.FILE_KIND)
    assert destination.is_file() and destination.read_bytes() == b"compose text"
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


def test_a_destination_that_exists_is_replaced_whole(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    (destination / "old").mkdir(parents=True)
    (destination / "old" / "file").write_text("left by an earlier extraction")
    unpack(archive((CID, "dir", None), (f"{CID}/new", "file", b"n")), destination)
    assert contents(destination) == {"new": b"n"}
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


REFUSED = {
    "a symbolic link": [(CID, "dir", None), (f"{CID}/a", "symlink", "OUTSIDE")],
    "a hard link": [(CID, "dir", None), (f"{CID}/a", "file", b"a"), (f"{CID}/b", "hardlink", f"{CID}/a")],
    "a device": [(CID, "dir", None), (f"{CID}/null", "device", None)],
    "a FIFO": [(CID, "dir", None), (f"{CID}/pipe", "fifo", None)],
    "a name outside the rule, 1": [(CID, "dir", None), (f"{CID}/../x", "file", b"x")],
    "a name outside the rule, 2": [(CID, "dir", None), (f"{CID}/a/../../x", "file", b"x")],
    "a name outside the rule, 3": [(CID, "dir", None), ("/tmp/x", "file", b"x")],
    "a name outside the CID": [(CID, "dir", None), ("other/x", "file", b"x")],
    "a name below another CID's text": [(CID, "dir", None), (f"{CID[:-1]}x/x", "file", b"x")],
    "an empty segment": [(CID, "dir", None), (f"{CID}//x", "file", b"x")],
    "a dot segment": [(CID, "dir", None), (f"{CID}/./x", "file", b"x")],
    "a NUL in a segment": [(CID, "dir", None), (f"{CID}/a\0b", "file", b"x")],
    "a name that stands twice as a file": [(CID, "dir", None), (f"{CID}/a", "file", b"1"), (f"{CID}/a", "file", b"2")],
    "a name that stands twice as two kinds": [
        (CID, "dir", None), (f"{CID}/a", "symlink", "OUTSIDE"), (f"{CID}/a", "dir", None),
        (f"{CID}/a/f.txt", "file", b"f.txt below the link's name\n")],
    "a file and then a directory of its name": [(CID, "dir", None), (f"{CID}/a", "file", b"a"),
                                                (f"{CID}/a", "dir", None)],
    "a directory and then a file of its name": [(CID, "dir", None), (f"{CID}/a", "dir", None),
                                                (f"{CID}/a", "file", b"a")],
    "a member below a file": [(CID, "dir", None), (f"{CID}/a", "file", b"a"), (f"{CID}/a/b", "file", b"b")],
    "a file named by the CID with another member": [(CID, "file", b"f"), (f"{CID}/x", "file", b"x")],
}


@pytest.mark.parametrize("case", list(REFUSED))
def test_an_archive_with_another_member_is_refused_whole_and_leaves_nothing(tmp_path, case):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    members = [(name, kind, str(outside) if value == "OUTSIDE" else value) for name, kind, value in REFUSED[case]]
    with pytest.raises(ArchiveRefused):
        unpack(archive(*members), destination)
    assert_nothing_left(destination, sentinel, outside, before)


def checksummed(block):
    """The header `block` (a bytearray of 512 bytes) with its checksum
    written, as tarfile writes it."""
    block[148:156] = b" " * 8
    block[148:155] = b"%06o\0" % tarfile.calc_chksums(bytes(block))[0]
    return bytes(block)


def contiguous_member():
    """A member of the contiguous type (7) holding 8 bytes."""
    info = tarfile.TarInfo(f"{CID}/contiguous")
    info.type = tarfile.CONTTYPE
    info.size = 8
    return info.tobuf(tarfile.USTAR_FORMAT) + b"contig\n\n" + tarfile.NUL * 504


def old_gnu_sparse_member(real_size=8 << 20):
    """A sparse member of the old GNU form (type S) with no data stored and
    `real_size` stated."""
    info = tarfile.TarInfo(f"{CID}/sparse")
    info.type = tarfile.GNUTYPE_SPARSE
    block = bytearray(info.tobuf(tarfile.GNU_FORMAT))
    block[483:495] = tarfile.itn(real_size, 12, tarfile.GNU_FORMAT)
    return checksummed(block)


def pax_sparse_member(real_size=8 << 20):
    """A member of the regular-file type whose pax records state a sparse map
    and `real_size`, with no data stored."""
    info = tarfile.TarInfo(f"{CID}/sparse")
    info.pax_headers = {"GNU.sparse.map": "0,0", "GNU.sparse.size": str(real_size)}
    return info.tobuf(tarfile.PAX_FORMAT)


@pytest.mark.parametrize("member", [contiguous_member, old_gnu_sparse_member, pax_sparse_member],
                         ids=["a contiguous member", "a sparse member of the old GNU form",
                              "a member with pax sparse records"])
def test_a_member_of_another_file_type_than_the_regular_one_is_refused_and_leaves_nothing(tmp_path, member):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    root = tarfile.TarInfo(CID)
    root.type = tarfile.DIRTYPE
    answer = io.BytesIO(root.tobuf(tarfile.USTAR_FORMAT) + member() + tarfile.NUL * 1024)
    # tarfile reads each as a regular file (isreg()).
    assert tarfile.open(fileobj=io.BytesIO(answer.getvalue())).getmembers()[1].isreg()
    with pytest.raises(ArchiveRefused, match="no regular file or directory"):
        unpack(answer, destination)
    assert_nothing_left(destination, sentinel, outside, before)


def test_a_refused_archive_leaves_a_destination_that_exists_as_it_was(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    (destination / "docker").mkdir(parents=True)
    (destination / "docker" / "blob").write_bytes(b"extracted before")
    with pytest.raises(ArchiveRefused):
        unpack(archive(*REFUSED["a name that stands twice as two kinds"][:3]), destination)
    assert contents(destination) == {"docker": None, "docker/blob": b"extracted before"}
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


def test_the_plain_get_goes_through_unpack_archive_and_a_link_fails_the_download(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, calls = answering_storage(destination.parent, plain=linked(outside), gateway=linked(outside))
    with pytest.raises(ArchiveRefused):
        s.download(CID, utils.DIRECTORY_KIND)
    # No daemon restart and no gateway: the gateway serves the same content.
    assert calls == []
    assert_nothing_left(destination, sentinel, outside, before)


def test_the_gateways_archive_goes_through_unpack_archive_and_a_link_fails_the_download(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, calls = answering_storage(destination.parent, gateway=linked(outside))
    s.connected = False
    s.connect = lambda attempts=3: False
    with pytest.raises(ArchiveRefused):
        s.download(CID, utils.DIRECTORY_KIND)
    assert calls == [f"gateway {CID}?format=tar"]
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("way", ["plain", "gateway"])
def test_each_way_unpacks_a_tree_of_files_and_directories(tmp_path, way):
    destination, sentinel, outside = place(tmp_path)
    tree = [(CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"layer")]
    body = archive(*tree).getvalue()
    s, calls = answering_storage(destination.parent, plain=body if way == "plain" else None, gateway=body)
    if way == "gateway":
        s.connected = False
        s.connect = lambda attempts=3: False
    s.download(CID, utils.DIRECTORY_KIND)
    assert contents(destination) == {"docker": None, "docker/blob": b"layer"}
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


def test_a_refused_archive_ends_an_artefacts_fetch_at_the_gateways_first_answer(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, calls = answering_storage(destination.parent, plain=linked(outside), gateway=linked(outside))
    s.ARTEFACT_GATEWAY_DELAY_SECONDS = 0
    with pytest.raises(ArchiveRefused):
        s.download_artefact(CID, utils.DIRECTORY_KIND)
    # One gateway answer, no second attempt and no swarm fetch.
    assert calls == [f"gateway {CID}?format=tar"]
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("answer", ["refused", "truncated"])
def test_a_fetch_that_fails_leaves_a_tree_this_agent_extracted_named_and_in_place(tmp_path, answer):
    destination, sentinel, outside = place(tmp_path)
    named_tree(destination)
    tree = archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"x" * 4096))
    # A refused archive, or one whose answer ends inside the blob's data.
    body = linked(outside) if answer == "refused" else tree.getvalue()[:1536]
    s, calls = answering_storage(destination.parent, plain=body, gateway=body)
    with pytest.raises(ArchiveRefused if answer == "refused" else utils.BrokenAnswer):
        s.download(CID, utils.DIRECTORY_KIND)
    assert contents(destination) == {"docker": None, "docker/blob": b"extracted before"}
    assert utils.extracted_image_trees(str(destination.parent)) == [CID]
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel", utils.EXTRACTED_TREES_MARKER])


def test_a_complete_fetch_replaces_an_extracted_tree_which_stays_named(tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    named_tree(destination)
    monkeypatch.setattr(utils, "forget_extracted_image_tree", lambda base_path, tree: pytest.fail("forgotten"))
    body = archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"fetched"))
    s, calls = answering_storage(destination.parent, plain=body.getvalue())
    s.download(CID, utils.DIRECTORY_KIND)
    assert contents(destination) == {"docker": None, "docker/blob": b"fetched"}
    assert utils.extracted_image_trees(str(destination.parent)) == [CID]
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel", utils.EXTRACTED_TREES_MARKER])


def test_a_leftover_of_an_interrupted_unpack_is_a_removal_leftover(tmp_path):
    (tmp_path / f"{CID}.x1x1x1x1.unpacking").mkdir()
    (tmp_path / f"{CID}.r2r2r2r2.removing").mkdir()
    (tmp_path / CID).mkdir()
    later = os.stat(tmp_path / CID).st_mtime + 2 * 3600
    assert sorted(utils.removal_leftovers(str(tmp_path), later)) == sorted(
        [str(tmp_path / f"{CID}.x1x1x1x1.unpacking"), str(tmp_path / f"{CID}.r2r2r2r2.removing")])
