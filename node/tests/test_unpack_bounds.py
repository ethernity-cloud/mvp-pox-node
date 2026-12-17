"""utils.unpack_archive bounds a member's name and the count of members before
anything is built from them: a path below the CID of more than
MEMBER_PATH_MAX_SEGMENTS segments or MEMBER_PATH_MAX_BYTES bytes, a segment
of more than MEMBER_SEGMENT_MAX_BYTES bytes and an archive of more than
ARCHIVE_MAX_MEMBERS members are refused with nothing left at the destination
or beside it; each at its bound is taken. Every directory of these archives
is a member before its entries, so each member makes one entry and the count
of members bounds what an unpack makes: the count is tested on distinct
paths below named directories. A name past the bound of segments is
refused within a bound of memory, and what is held for a member below named
directories, at the longest path, is under the bound ARCHIVE_MAX_MEMBERS'
text states. The same on Windows and on POSIX: the paths at the bounds fit
a file system that takes long paths."""
import io
import os
import shutil
import tarfile
import tracemalloc

import pytest

import utils
from tar_answers import CID, archive, assert_nothing_left, contents, place, unpack
from utils import ArchiveRefused


def test_the_bounds_are_those_the_registry_layout_gives():
    # docker/registry/v2/repositories/<128 components>/_manifests/tags/<tag>/index/sha512/<hex>/link
    name = "/".join(["a"] * 128)
    assert len(name) == 255
    deepest = f"docker/registry/v2/repositories/{name}/_manifests/tags/{'t' * 128}/index/sha512/{'0' * 128}/link"
    assert len(deepest.split("/")) == utils.MEMBER_PATH_MAX_SEGMENTS == 139
    assert len(deepest.encode()) == utils.MEMBER_PATH_MAX_BYTES == 579
    assert utils.MEMBER_SEGMENT_MAX_BYTES == 255 and utils.ARCHIVE_MAX_MEMBERS == 65536


def segments(count):
    """A path below the CID of `count` one-character segments."""
    return "/".join(["a"] * count)


def named(relative, data):
    """The members of an archive of the CID's directory, each directory of
    the path `relative` below it, and the file `relative` holding `data`:
    every directory a member before its entries."""
    parts = relative.split("/")
    return ([(CID, "dir", None)] + [(f"{CID}/{'/'.join(parts[:depth])}", "dir", None) for depth in range(1, len(parts))]
            + [(f"{CID}/{relative}", "file", data)])


REFUSED = {
    "a path of one segment more than the bound": (segments(utils.MEMBER_PATH_MAX_SEGMENTS + 1), "segments below"),
    "a segment of 256 bytes": ("s" * (utils.MEMBER_SEGMENT_MAX_BYTES + 1), "is longer than 255 bytes"),
    "a path one byte over the bound": ("s" * 255 + "/" + "s" * 255 + "/" + "s" * 68, "longer than 579 bytes below"),
    "a segment of 256 bytes as the file system receives them": ("é" * 128, "is longer than 255 bytes"),
    # 362 characters, within the bound of characters, and 722 bytes as the
    # file system receives them, in three segments of 240 bytes.
    "a path of 722 bytes in segments of 240": ("/".join(["é" * 120] * 3), "longer than 579 bytes below"),
}
TAKEN = {
    "a path at the bound of segments": segments(utils.MEMBER_PATH_MAX_SEGMENTS),
    "a segment of 255 bytes": "s" * utils.MEMBER_SEGMENT_MAX_BYTES,
    "a path at the bound of bytes": "s" * 255 + "/" + "s" * 255 + "/" + "s" * 67,
}


@pytest.mark.parametrize("case", list(REFUSED))
def test_a_name_past_a_bound_is_refused_and_leaves_nothing(tmp_path, case):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    relative, reason = REFUSED[case]
    # Its directories are members before it: the bound refuses it.
    with pytest.raises(ArchiveRefused, match=reason):
        unpack(archive(*named(relative, b"x")), destination)
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("case", list(TAKEN))
def test_a_name_at_its_bound_is_taken(tmp_path, case):
    destination, sentinel, outside = place(tmp_path)
    relative = TAKEN[case]
    unpack(archive(*named(relative, b"at the bound")), destination)
    assert contents(destination)[relative] == b"at the bound"
    assert len(relative.encode()) <= utils.MEMBER_PATH_MAX_BYTES
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


def counted(count):
    """An archive of `count` members of distinct paths, each a directory
    named before its entries: the CID's directory, then d000, d000/e000 to
    d000/e255, d001 and its 256 entries, and so on; and its end-of-archive
    blocks. (archive, {path below the CID: None}) of what it holds."""
    def directory(name):
        info = tarfile.TarInfo(name)
        info.type = tarfile.DIRTYPE
        return info.tobuf(tarfile.USTAR_FORMAT)

    blocks, paths = [directory(CID)], {}
    index = 0
    while len(blocks) < count:
        parent = f"d{index:03d}"
        blocks.append(directory(f"{CID}/{parent}"))
        paths[parent] = None
        for entry in range(256):
            if len(blocks) == count:
                break
            blocks.append(directory(f"{CID}/{parent}/e{entry:03d}"))
            paths[f"{parent}/e{entry:03d}"] = None
        index += 1
    return io.BytesIO(b"".join(blocks) + tarfile.NUL * (2 * tarfile.BLOCKSIZE)), paths


def test_an_archive_of_one_member_more_than_the_bound_is_refused_and_leaves_nothing(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    answer, paths = counted(utils.ARCHIVE_MAX_MEMBERS + 1)
    assert len(paths) == utils.ARCHIVE_MAX_MEMBERS
    with pytest.raises(ArchiveRefused, match=f"more than {utils.ARCHIVE_MAX_MEMBERS} members"):
        unpack(answer, destination)
    assert_nothing_left(destination, sentinel, outside, before)


def test_an_archive_of_distinct_members_at_the_bound_is_taken_and_makes_one_entry_a_member(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    answer, paths = counted(utils.ARCHIVE_MAX_MEMBERS)
    # The CID's directory and 65,535 entries below it.
    assert len(paths) == utils.ARCHIVE_MAX_MEMBERS - 1
    unpack(answer, destination)
    try:
        assert contents(destination) == paths
        assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])
    finally:
        shutil.rmtree(destination)


def test_a_name_past_the_bound_of_segments_is_refused_within_a_bound_of_memory(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    # One member below a file, its name a pax path record of 31,999 bytes.
    answer = archive((CID, "dir", None), (f"{CID}/a", "file", b"a"), (f"{CID}/{segments(16000)}", "file", b"f"))
    tracemalloc.start()
    try:
        with pytest.raises(ArchiveRefused, match="segments below"):
            unpack(answer, destination)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # The bound refuses the name at the cost of reading its header.
    assert peak < 4 * 1024 * 1024
    assert_nothing_left(destination, sentinel, outside, before)


def kubo_form(count):
    """(answer, parent): an archive of the CID's directory, two directories
    of 255-byte names below it, and `count` directories in the second, each
    of a 67-byte name, so each of those paths below the CID is
    MEMBER_PATH_MAX_BYTES long; each member preceded by a pax header of an
    mtime record and a path record, as Kubo 0.43.1 writes a member of a name
    past 100 bytes."""
    buffer = io.BytesIO()
    first, second = "d" * 255, "e" * 255
    parent = f"{first}/{second}"
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name in [CID, f"{CID}/{first}", f"{CID}/{parent}"] + [
                f"{CID}/{parent}/{index:06d}{'n' * 61}" for index in range(count)]:
            info = tarfile.TarInfo(name)
            info.type = tarfile.DIRTYPE
            info.pax_headers = {"mtime": "1764700000.5"}
            tar.addfile(info)
    buffer.seek(0)
    return buffer, parent


def test_what_is_held_in_memory_for_a_member_below_named_directories_at_the_longest_path(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    count = 2048
    answer, parent = kubo_form(count)
    members = tarfile.open(fileobj=io.BytesIO(answer.getvalue())).getmembers()
    assert len(members[-1].name) - len(CID) - 1 == utils.MEMBER_PATH_MAX_BYTES
    assert set(members[-1].pax_headers) == {"mtime", "path"}
    tracemalloc.start()
    try:
        unpack(answer, destination)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(contents(destination / parent)) == count
    # tarfile's TarInfo of each member with its pax records, and the path
    # below the CID with its kind: about 2,700 bytes a member on Python
    # 3.11.5 (ARCHIVE_MAX_MEMBERS' text).
    assert peak / count < 4096
