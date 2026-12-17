"""The bytes between a file member's data and its block boundary are zero,
or the answer is broken (utils.BrokenAnswer), on the unpack and on each
road, with nothing left. An archive Python's tarfile writes and one in Go's
form (zero padding, two end blocks) are taken. The same on Windows and on
POSIX."""
import io
import logging
import os
import tarfile

import pytest

import utils
from tar_answers import answering_storage, assert_nothing_left, contents
from utils import BrokenAnswer, DIRECTORY_KIND, FILE_KIND

LOGGER = logging.getLogger("padding")
FILE_CID = "bafybeicz262c6uzo5htr64o7tvhex3v35kmqi5jiwg7uacej4xttst6y44"
TREE_CID = "bafybeidkkex7jvxnokbweyli6ien7ehekjodcg3gex2crjjeoluyu255va"
TEXT = b"bytes that are not zero"


def go_header(name, typeflag, mode, size):
    """A ustar header as Go's archive/tar writes it: the name, mode,
    uid and gid 0, size, mtime 15307026056 (octal), the checksum as six
    octal digits, NUL and a space, the magic `ustar\\0` and version `00`,
    and devmajor and devminor 0."""
    block = bytearray(tarfile.BLOCKSIZE)
    block[0:len(name)] = name.encode()
    block[100:108] = b"%07o\0" % mode
    block[108:116] = b"0000000\0"
    block[116:124] = b"0000000\0"
    block[124:136] = b"%011o\0" % size
    block[136:148] = b"15307026056\0"
    block[148:156] = b" " * 8
    block[156:157] = typeflag
    block[257:263] = b"ustar\0"
    block[263:265] = b"00"
    block[329:337] = b"0000000\0"
    block[337:345] = b"0000000\0"
    block[148:156] = b"%06o\0 " % tarfile.calc_chksums(bytes(block))[0]
    return bytes(block)


def padded_file():
    """A file's archive whose padding is not zero."""
    return go_header(FILE_CID, b"0", 0o644, 5) + b"XXXXX" + TEXT + bytes(507) + bytes(1024)


def padded_directory():
    """A directory's archive whose last file's padding is not zero."""
    return (go_header(TREE_CID, b"5", 0o755, 0)
            + go_header(f"{TREE_CID}/a", b"0", 0o644, 8) + b"small a\n" + bytes(504)
            + go_header(f"{TREE_CID}/b", b"0", 0o644, 5) + b"XXXXX" + TEXT + bytes(507) + bytes(1024))


def go_tree():
    """A tree in Go's form: the directory, a and b each of their own bytes,
    zero padding, two end-of-archive blocks."""
    return (go_header(TREE_CID, b"5", 0o755, 0)
            + go_header(f"{TREE_CID}/a", b"0", 0o644, 8) + b"small a\n" + bytes(504)
            + go_header(f"{TREE_CID}/b", b"0", 0o644, 5) + b"XXXXX" + bytes(507) + bytes(1024))


def place(tmp_path, cid):
    """(destination, sentinel, outside) as tar_answers.place, the
    destination named `cid`."""
    base = tmp_path / "base"
    base.mkdir()
    sentinel = base / "sentinel"
    sentinel.write_bytes(b"the sentinel beside the destination")
    outside = tmp_path / "outside"
    outside.mkdir()
    return base / cid, sentinel, outside


@pytest.mark.parametrize("body, cid, kind", [(padded_file, FILE_CID, FILE_KIND),
                                             (padded_directory, TREE_CID, DIRECTORY_KIND)], ids=["a file", "a directory"])
def test_a_body_whose_padding_is_not_zero_is_broken_and_leaves_nothing(tmp_path, body, cid, kind):
    destination, sentinel, outside = place(tmp_path, cid)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(BrokenAnswer, match="up to the block boundary, not all zero"):
        utils.unpack_archive([body()], cid, str(destination), kind, LOGGER)
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("road", ["Kubo's get", "the gateway's archive"])
@pytest.mark.parametrize("body, cid, kind", [(padded_file, FILE_CID, FILE_KIND),
                                             (padded_directory, TREE_CID, DIRECTORY_KIND)], ids=["a file", "a directory"])
def test_on_each_road_a_body_whose_padding_is_not_zero_is_a_broken_answer(tmp_path, road, body, cid, kind):
    destination, sentinel, outside = place(tmp_path, cid)
    before = os.stat(sentinel).st_mtime_ns
    s, calls = answering_storage(destination.parent, plain=body(), gateway=body())
    with pytest.raises(BrokenAnswer, match="not all zero"):
        if road == "Kubo's get":
            s._download_from_local_ipfs(cid, str(destination), kind)
        else:
            s.fetch_ipfs_content(cid, str(destination), kind)
    assert_nothing_left(destination, sentinel, outside, before)


def test_a_padding_cut_short_is_broken(tmp_path):
    destination, sentinel, outside = place(tmp_path, FILE_CID)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(BrokenAnswer, match="and ends"):
        utils.unpack_archive([go_header(FILE_CID, b"0", 0o644, 5) + b"XXXXX" + bytes(100)], FILE_CID,
                             str(destination), FILE_KIND, LOGGER)
    assert_nothing_left(destination, sentinel, outside, before)


def test_an_archive_in_gos_form_is_taken(tmp_path):
    destination, sentinel, outside = place(tmp_path, TREE_CID)
    utils.unpack_archive([go_tree()], TREE_CID, str(destination), DIRECTORY_KIND, LOGGER)
    assert contents(destination) == {"a": b"small a\n", "b": b"XXXXX"}
    (tmp_path / "file").mkdir()
    destination, sentinel, outside = place(tmp_path / "file", FILE_CID)
    utils.unpack_archive([go_header(FILE_CID, b"0", 0o644, 5) + b"XXXXX" + bytes(507) + bytes(1024)], FILE_CID,
                         str(destination), FILE_KIND, LOGGER)
    assert destination.read_bytes() == b"XXXXX"


def test_an_archive_pythons_tarfile_writes_is_taken(tmp_path):
    destination, sentinel, outside = place(tmp_path, TREE_CID)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        root = tarfile.TarInfo(TREE_CID)
        root.type = tarfile.DIRTYPE
        tar.addfile(root)
        for name, data in (("a", b"small a\n"), ("b", b"X" * 513), ("c", b"")):
            info = tarfile.TarInfo(f"{TREE_CID}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    utils.unpack_archive([buffer.getvalue()], TREE_CID, str(destination), DIRECTORY_KIND, LOGGER)
    assert contents(destination) == {"a": b"small a\n", "b": b"X" * 513, "c": b""}
