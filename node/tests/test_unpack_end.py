"""utils.unpack_archive takes an answer as whole only where it ends as an
archive ends: the block after its last member is an end-of-archive block.
An answer cut short, or whose last member is followed directly by bytes
that are no end-of-archive block, a gzip-compressed answer (the agent asks
Kubo and the gateway for a plain tar archive alone), and an answer of no
member, is a broken answer (utils.BrokenAnswer, no refusal) and leaves
nothing at the destination or beside it. The first end-of-archive block
ends the reading: a member after it is not taken, and bytes after it are
not read as the archive. The archives are built in memory, each member with
a pax header as Kubo's answers carry one (three blocks a member, measured on
Kubo 0.43.1). The same on Windows and on POSIX."""
import gzip
import io
import os
import tarfile

import pytest

from tar_answers import CID, assert_nothing_left, contents, place, unpack
from utils import ArchiveRefused, BrokenAnswer


def tree():
    """(answer, members): a tree of two directories and three files, each
    member preceded by a pax header, and two end-of-archive blocks, as Go's
    tar writer ends an archive (Python's pads it to a record of 10,240 bytes
    besides); its members as tarfile reads them."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, data in ((CID, None), (f"{CID}/docker", None), (f"{CID}/docker/blob", b"b" * 4096),
                           (f"{CID}/docker/link", b"sha256:" + b"0" * 64), (f"{CID}/manifest", b"{}")):
            info = tarfile.TarInfo(name)
            info.pax_headers = {"mtime": "1764700000.5"}
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    members = tarfile.open(fileobj=io.BytesIO(buffer.getvalue())).getmembers()
    last = members[-1]
    end = last.offset_data + -(-last.size // tarfile.BLOCKSIZE) * tarfile.BLOCKSIZE
    return buffer.getvalue()[:end] + tarfile.NUL * (2 * tarfile.BLOCKSIZE), members


WHOLE = {"docker": None, "docker/blob": b"b" * 4096, "docker/link": b"sha256:" + b"0" * 64, "manifest": b"{}"}
TEXT = b"Error: the stream ended because a block of the tree could not be read.\n"


def broken(case):
    answer, members = tree()
    end = len(answer) - 2 * tarfile.BLOCKSIZE
    assert answer[end:] == tarfile.NUL * (2 * tarfile.BLOCKSIZE)
    return {
        "cut after its directory members": answer[:members[2].offset],
        "cut after a whole file": answer[:members[3].offset],
        "cut 100 bytes into a header": answer[:members[3].offset + 100],
        "cut inside a file's data": answer[:members[2].offset_data + 100],
        "whole members followed by 71 bytes of text": answer[:end] + TEXT,
        "whole members followed by that text and 1,024 zero bytes": answer[:end] + TEXT + tarfile.NUL * 1024,
        "whole members followed by 512 bytes that are no header": answer[:end] + (b"no header " * 52)[:512],
        "a tree with no end-of-archive block": answer[:end],
    }[case]


CASES = ["cut after its directory members", "cut after a whole file", "cut 100 bytes into a header",
         "cut inside a file's data", "whole members followed by 71 bytes of text",
         "whole members followed by that text and 1,024 zero bytes",
         "whole members followed by 512 bytes that are no header", "a tree with no end-of-archive block"]


def test_the_cuts_end_where_each_case_says():
    answer, members = tree()
    assert [member.name for member in members] == [CID, f"{CID}/docker", f"{CID}/docker/blob", f"{CID}/docker/link",
                                                   f"{CID}/manifest"]
    assert len(TEXT) == 71
    # A whole file's member and its pax header end on a block boundary.
    assert members[3].offset % tarfile.BLOCKSIZE == 0


@pytest.mark.parametrize("case", CASES)
def test_an_answer_that_does_not_end_as_an_archive_ends_is_broken_and_leaves_nothing(tmp_path, case):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(BrokenAnswer) as raised:
        unpack(io.BytesIO(broken(case)), destination)
    assert not isinstance(raised.value, ArchiveRefused)
    assert_nothing_left(destination, sentinel, outside, before)


def test_the_whole_answer_is_taken(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    answer, _ = tree()
    unpack(io.BytesIO(answer), destination)
    assert contents(destination) == WHOLE
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


@pytest.mark.parametrize("body", [b"", tarfile.NUL * (2 * tarfile.BLOCKSIZE)],
                         ids=["an empty body", "end-of-archive blocks alone"])
def test_an_answer_of_no_member_is_broken_and_leaves_nothing(tmp_path, body):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(BrokenAnswer):
        unpack(io.BytesIO(body), destination)
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("after", ["a member", "3,000 bytes of text"])
def test_the_first_end_of_archive_block_ends_the_reading_and_what_follows_it_is_not_read(tmp_path, after):
    destination, sentinel, outside = place(tmp_path)
    answer, members = tree()
    # The members up to docker/blob, one end-of-archive block, then the rest
    # of the members and their end, or text.
    cut = members[3].offset
    body = (answer[:cut] + tarfile.NUL * tarfile.BLOCKSIZE
            + (answer[cut:] if after == "a member" else b"x" * 3000))
    unpack(io.BytesIO(body), destination)
    assert contents(destination) == {"docker": None, "docker/blob": b"b" * 4096}
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


def test_a_gzip_compressed_answer_is_not_unpacked(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(BrokenAnswer):
        unpack(io.BytesIO(gzip.compress(tree()[0])), destination)
    assert_nothing_left(destination, sentinel, outside, before)
