"""The spool of pending pins (utils.Storage.spooled_read, pin_spooled_read,
drain_pending_pins): an object read into a new file of the spool is filed
there under its CID, its name beside it, and its pin queued; a read whose
CID the spool holds already is removed and queues no pin. A read a stopped process left in the spool is removed by the
next drain of the spool, and a read under way is not. Driven on a
utils.Storage built without __init__ whose spool is a temporary directory
and whose Kubo add stands in (test_bucket_object_bounds spool_storage). The
same on Windows and on POSIX: no test reads a file mode or a link."""
import os
from pathlib import Path

import utils
from test_bucket_object_bounds import spool_storage

STATE = b"the encrypted state of a key"


def spool(tmp_path):
    """The names in the directory of the spool of pending pins."""
    return sorted(os.listdir(tmp_path / "pending_pins"))


def test_a_read_whose_cid_the_spool_holds_already_is_removed_and_queues_no_pin(tmp_path):
    queued = []
    storage, pins = spool_storage(tmp_path, queued)
    cid = utils.unixfs_cid(STATE)
    with storage.spooled_read() as path:
        Path(path).write_bytes(STATE)
        assert storage.pin_spooled_read(path, "first") == cid
    with storage.spooled_read() as path:
        Path(path).write_bytes(STATE)
        assert storage.pin_spooled_read(path, "second") == cid
        assert not os.path.exists(path)
    assert spool(tmp_path) == [cid, f"{cid}.name"] and len(queued) == 1
    assert (tmp_path / "pending_pins" / f"{cid}.name").read_text() == "first"


def test_the_drain_removes_the_reads_no_read_of_this_process_writes_and_no_other_file(tmp_path):
    storage, pins = spool_storage(tmp_path)
    directory = tmp_path / "pending_pins"
    directory.mkdir()
    left = f"{utils.SPOOL_READ_PREFIX}left{utils.SPOOL_READ_SUFFIX}"
    (directory / left).write_bytes(b"what a stopped process read")
    cid = utils.unixfs_cid(b"a pin that waits")
    (directory / cid).write_bytes(b"a pin that waits")
    (directory / f"{cid}.name").write_text("waits")
    (directory / f"{cid}.tmp").write_bytes(b"a spool being written")
    storage.connected = False
    storage.connect = lambda *args, **kwargs: False
    with storage.spooled_read() as path:
        Path(path).write_bytes(b"an object being read")
        assert storage.drain_pending_pins() == 0
        assert spool(tmp_path) == sorted([cid, f"{cid}.name", f"{cid}.tmp", os.path.basename(path)])
    assert spool(tmp_path) == sorted([cid, f"{cid}.name", f"{cid}.tmp"]) and pins == []
