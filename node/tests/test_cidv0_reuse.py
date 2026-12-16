"""utils.dag_pb_file_cidv0 computes the CIDv0 Kubo's default add gives a
file of one block, and utils.file_gives_cid holds a cached file named by a
CIDv0 to it: a cached compose (a CIDv0 file) whose bytes give its CID is
reused, one whose bytes give another or that is longer than one block is
fetched again. What these tests show is the same on Windows and on POSIX:
the functions read bytes."""
import pytest

import utils
from test_download import Recorder
from utils import FILE_KIND

# Three texts and the CIDv0 Kubo's default add gives each, computed with
# hashlib and hand-built bytes alone: the dag-pb node 0x0a <length> holding
# the UnixFS message 0x08 0x02, 0x12 <length> <bytes> (left out for no
# bytes) and 0x18 <length>, its sha2-256 behind 0x12 0x20 in base58btc. The
# first two are the CIDs `ipfs add` prints for an empty file and for the
# text "hello world" and a line feed.
FIXED = [(b"", "QmbFMke1KXqnYyBBWxB74N4c5SBnJMVAiMNRcGu6x1AwQH"),
         (b"hello world\n", "QmT78zSuBmuS4z925WZfrqQ1qHaJ56DQaTfyMUF7F8ff5o"),
         (b"services:\n  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n",
          "QmSFiQ5PHgsZNicnvDLdyzpWycAFsiXffiijq53tWGVwiU")]


@pytest.mark.parametrize("content, cid", FIXED, ids=["empty", "hello world", "a compose"])
def test_the_cidv0_of_three_fixed_texts(tmp_path, content, cid):
    assert utils.dag_pb_file_cidv0(content) == cid and utils.canonical_cid(cid)
    path = tmp_path / "file"
    path.write_bytes(content)
    assert utils.file_gives_cid(str(path), cid)


def test_a_cached_cidv0_file_whose_bytes_give_its_cid_is_reused(tmp_path):
    content, cid = FIXED[2]
    r = Recorder(tmp_path)
    (tmp_path / cid).write_bytes(content)
    r.storage.cache.add(cid)
    r.storage.download(cid, FILE_KIND)
    assert r.calls == []


@pytest.mark.parametrize("fetch", ["download", "download_artefact"])
def test_a_cached_cidv0_file_whose_bytes_give_another_cid_is_fetched_again(tmp_path, fetch):
    content, cid = FIXED[2]
    r = Recorder(tmp_path, pinned=True, gateway=None)
    (tmp_path / cid).write_bytes(content + b"#")
    r.storage.cache.add(cid)
    getattr(r.storage, fetch)(cid, FILE_KIND)
    assert r.calls == ["pin_state", "local_get"]


def test_a_file_longer_than_one_block_gives_no_cidv0_and_is_read_one_block_and_one_byte_far(tmp_path, monkeypatch):
    """The CIDv0 of a file of BLOCK_SIZE bytes is taken for it; the same
    bytes and one more give none of the CIDv0s this computes."""
    block = b"a" * utils.BLOCK_SIZE
    cid = utils.dag_pb_file_cidv0(block)
    path = tmp_path / "file"
    path.write_bytes(block)
    assert utils.file_gives_cid(str(path), cid)
    path.write_bytes(block + b"a" * utils.BLOCK_SIZE)
    sizes = []
    real_open = open

    def recording_open(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        read = handle.read
        handle_read = lambda size=-1: sizes.append(size) or read(size)
        return type("Handle", (), {"read": staticmethod(handle_read), "__enter__": lambda self: self,
                                   "__exit__": lambda self, *exc: handle.close()})()

    monkeypatch.setattr("builtins.open", recording_open)
    assert utils.file_gives_cid(str(path), cid) is False
    assert sizes == [utils.BLOCK_SIZE + 1]
