"""utils.unpack_archive makes no directory that no member names: a member is
taken only where its parent is the CID's own directory or a directory an
earlier member of the archive named as a directory, and any other member
refuses the archive with nothing left at the destination or beside it. The
archives are built here in Kubo's form, each member preceded by a pax
header of an mtime record. The same on Windows and on POSIX."""
import io
import os
import tarfile

import pytest

from tar_answers import CID, assert_nothing_left, contents, place, unpack
from utils import ArchiveRefused


def kubo_archive(*members):
    """The archive of `members`, each (name, data): a directory for None, a
    file of the bytes `data` otherwise; each preceded by a pax header of an
    mtime record, and two end-of-archive blocks as Go's tar writer ends one."""
    buffer = io.BytesIO()
    for name, data in members:
        info = tarfile.TarInfo(name)
        info.pax_headers = {"mtime": "1764700000.5"}
        if data is None:
            info.type = tarfile.DIRTYPE
            buffer.write(info.tobuf(tarfile.PAX_FORMAT))
        else:
            info.size = len(data)
            buffer.write(info.tobuf(tarfile.PAX_FORMAT) + data + tarfile.NUL * (-len(data) % tarfile.BLOCKSIZE))
    buffer.write(tarfile.NUL * (2 * tarfile.BLOCKSIZE))
    buffer.seek(0)
    return buffer


DEEP = [f"{prefix}/" + "a/" * 137 + "f" for prefix in ("0fd1", "b39e", "fe95")]
REFUSED = {
    "the root, then <cid>/a/a/f": ([(CID, None), (f"{CID}/a/a/f", b"x")],
                                   "stands below a directory that no earlier member names"),
    "three members of 139 segments below directories no member names": (
        [(CID, None)] + [(f"{CID}/{name}", b"") for name in DEEP],
        "stands below a directory that no earlier member names"),
    "a member below a file member": ([(CID, None), (f"{CID}/a", b"a"), (f"{CID}/a/b", b"b")],
                                     "stands below a file"),
    "a file member under the root's own name": ([(CID, None), (CID, b"x")],
                                                f"{CID} is a file, and a directory is asked"),
}


@pytest.mark.parametrize("case", list(REFUSED))
def test_a_member_whose_parent_no_earlier_member_names_as_a_directory_is_refused_and_leaves_nothing(tmp_path, case):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    members, reason = REFUSED[case]
    with pytest.raises(ArchiveRefused, match=reason):
        unpack(kubo_archive(*members), destination)
    assert_nothing_left(destination, sentinel, outside, before)


def test_a_tree_whose_directories_are_members_before_their_entries_is_taken(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    unpack(kubo_archive((CID, None), (f"{CID}/a", None), (f"{CID}/a/a", None), (f"{CID}/a/a/f", b"x"),
                        (f"{CID}/a/g", b"g")), destination)
    assert contents(destination) == {"a": None, "a/a": None, "a/a/f": b"x", "a/g": b"g"}
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])
