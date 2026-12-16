"""The pin a bucket object's read queues (utils.Storage.pin_spooled_read,
_pin_in_background, drain_pending_pins; etny-node.py __pin_bucket_object).
The work pin_spooled_read queues reads its spool before each attempt's add
and after an add that raised: where the spool is gone and a pin cache of the
process names the CID, a drain added and recorded it, and the work ends with
one line at info level; where none names it, the work ends with one line at
error level. Neither is a failed attempt: the Storage's connection is left as
it is, and no connect is asked. A spool filed is a pin queued: a read the
rename filed is pinned, and its CID answered, where the write of its name
beside it raises; None is answered only where the read was not filed.

Driven over the real spool functions of a utils.Storage built without
__init__ (test_bucket_object_bounds spool_storage: its spool is a temporary
directory, its Kubo add a stand-in that reads the spool's file and answers
the CID of its bytes, its executor one that keeps each queued work), on the
real clock with the attempts' delay set small. A connect that drains before
it answers stands in for connect's restart of the daemon, whose reconnect
drains in the thread that asked (Storage.restart_ipfs_service). On Windows
os.remove of a file that is open raises, and a drain does not take a spool
an add reads; on POSIX it does, and the add reads on from its open file:
test_a_spool_removed_while_its_add_reads_it_leaves_the_pin_recorded shows
the one where it runs, and the other tests, whose spool is gone before the
add opens it or after the add raised, hold the work's rule on both."""
import logging
import os
from pathlib import Path

import pytest

import utils
from test_bucket_object_bounds import agent, bucket_reader, spool_storage  # noqa: F401 (agent is a fixture)
from test_order_bucket import BUCKET

LOGGER_NAME = "bucket-object-bounds"
DELAY = 0.01
BLOB = b"the encrypted state of a key"
NAME = "state.k.enc"


def queued_storage(tmp_path):
    """(storage, pins, queued, connects): spool_storage whose executor keeps
    each queued work in `queued`, and whose connect answers True, each call
    appended to `connects`."""
    queued, connects = [], []
    storage, pins = spool_storage(tmp_path, queued)
    storage.connect = lambda *args, **kwargs: connects.append(1) or True
    return storage, pins, queued, connects


def spooled(storage, blob=BLOB, name=NAME):
    """The CID pin_spooled_read answers for `blob` read into a spooled_read,
    its pin queued with DELAY between attempts."""
    with storage.spooled_read() as path:
        Path(path).write_bytes(blob)
        return storage.pin_spooled_read(path, name, delay=DELAY)


def lines(caplog, level):
    return [record.getMessage() for record in caplog.records
            if record.name == LOGGER_NAME and record.levelno == level]


def failed_attempts(caplog):
    return [line for line in lines(caplog, logging.WARNING) if "attempt" in line]


def test_a_queued_pin_whose_spool_a_drain_recorded_ends_with_no_attempt(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    storage, pins, queued, connects = queued_storage(tmp_path)
    cid = spooled(storage)
    assert cid == utils.unixfs_cid(BLOB) and len(queued) == 1
    assert storage.drain_pending_pins() == 1
    assert not (tmp_path / "pending_pins" / cid).exists() and storage.cache.contains(cid)
    assert pins == [(NAME, BLOB)]
    queued[0]()
    assert pins == [(NAME, BLOB)] and connects == [] and storage.connected is True
    assert failed_attempts(caplog) == [] and lines(caplog, logging.ERROR) == []
    assert len([line for line in lines(caplog, logging.INFO) if cid in line and "another add" in line]) == 1


def test_queued_pins_whose_own_reconnect_drains_their_spools_count_no_failed_attempt(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    storage, pins, queued, connects = queued_storage(tmp_path)
    blobs = [b"state object %d" % index for index in range(3)]
    cids = [spooled(storage, blob, f"state.k{index}.enc") for index, blob in enumerate(blobs)]
    storage.connected = False
    drained = []

    def connect(*args, **kwargs):
        connects.append(1)
        if not drained:
            storage.connected = True
            drained.append(storage.drain_pending_pins())
        return True

    storage.connect = connect
    for work in queued:
        work()
    assert drained == [3] and sorted(data for _, data in pins) == sorted(blobs)
    assert all(storage.cache.contains(cid) for cid in cids) and storage.connected is True
    assert failed_attempts(caplog) == [] and lines(caplog, logging.ERROR) == []
    assert os.listdir(tmp_path / "pending_pins") == []


def test_an_add_that_raises_once_a_drain_took_its_spool_ends_the_work(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    storage, pins, queued, connects = queued_storage(tmp_path)
    cid = spooled(storage)
    add = storage.add_file_raw
    asked = []

    def add_file_raw(path, name="blob"):
        # A drain of the folder adds and records the spool, and removes it,
        # before this add opens it: its read of the file raises.
        asked.append(path)
        storage.add_file_raw = add
        assert storage.drain_pending_pins() == 1
        return add(path, name)

    storage.add_file_raw = add_file_raw
    queued[0]()
    assert len(asked) == 1 and pins == [(NAME, BLOB)] and storage.cache.contains(cid)
    assert connects == [] and storage.connected is True
    assert failed_attempts(caplog) == [] and lines(caplog, logging.ERROR) == []


def test_a_queued_pin_whose_spool_is_gone_and_named_by_no_pin_cache_ends_with_one_error_line(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    storage, pins, queued, connects = queued_storage(tmp_path)
    cid = spooled(storage)
    for name in (cid, f"{cid}.name"):
        os.remove(tmp_path / "pending_pins" / name)
    storage.connected = False
    queued[0]()
    assert pins == [] and connects == [] and storage.connected is False
    assert failed_attempts(caplog) == []
    errors = lines(caplog, logging.ERROR)
    assert len(errors) == 1 and cid in errors[0] and "no spool" in errors[0]


def test_a_spool_removed_while_its_add_reads_it_leaves_the_pin_recorded(tmp_path, caplog):
    """A spool taken while its add reads it. On POSIX the removal is made and the add
    reads on from its open file; on Windows the removal raises and the
    spool stays until the work's own record removes it."""
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    storage, pins, queued, connects = queued_storage(tmp_path)
    cid = spooled(storage)
    removed = []

    def add_file_raw(path, name="blob"):
        with open(path, "rb") as opened:
            try:
                os.remove(path)
                removed.append(True)
            except OSError:
                removed.append(False)
            data = opened.read()
        pins.append((name, data))
        return utils.unixfs_cid(data)

    storage.add_file_raw = add_file_raw
    queued[0]()
    assert removed == [os.name != "nt"] and pins == [(NAME, BLOB)] and storage.cache.contains(cid)
    assert storage.connected is True and failed_attempts(caplog) == [] and lines(caplog, logging.ERROR) == []
    assert not (tmp_path / "pending_pins" / cid).exists()


def name_blocked(tmp_path, blob=BLOB):
    """A directory standing at <cid>.name in the spool of pending pins, the
    CID that of `blob`, so that the name of its spool cannot be written."""
    blocked = tmp_path / "pending_pins" / f"{utils.unixfs_cid(blob)}.name"
    blocked.mkdir(parents=True)
    return blocked


def test_a_read_filed_whose_name_cannot_be_written_is_pinned_and_its_cid_answered(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    storage, pins, queued, connects = queued_storage(tmp_path)
    name_blocked(tmp_path)
    cid = spooled(storage)
    assert cid == utils.unixfs_cid(BLOB) and len(queued) == 1
    assert (tmp_path / "pending_pins" / cid).read_bytes() == BLOB
    queued[0]()
    assert pins == [(NAME, BLOB)] and storage.cache.contains(cid) and failed_attempts(caplog) == []


def test_a_bucket_object_filed_whose_name_cannot_be_written_is_counted_and_recorded_once(agent, tmp_path):
    queued = []
    cid = utils.unixfs_cid(BLOB)
    node, client, pins = bucket_reader(agent, {NAME: BLOB, "state.k.cid": cid.encode()}, tmp_path, queued=queued)
    name_blocked(tmp_path)
    assert node._EtnyPoXNode__pin_bucket_object(BUCKET, NAME, cid, utils.unixfs_file_cid, NAME) == (True, None)
    assert node._order_pinned_bytes == [len(BLOB)] and node._order_objects_pinned == {NAME: cid}
    assert len(queued) == 1
    assert node.serve_esr_state_pins(BUCKET, 1e18) == {NAME: cid}
    assert node._order_pinned_bytes == [len(BLOB)] and len(queued) == 1


def refused_rename(monkeypatch, tmp_path, blob=BLOB):
    """os.replace stood in for the one call that files the read of `blob`
    under its CID in the spool, which raises an OSError; every other call is
    the real os.replace's."""
    spool = os.path.abspath(tmp_path / "pending_pins" / utils.unixfs_cid(blob))
    replace = os.replace

    def standing_in(source, target, *args, **kwargs):
        if os.path.abspath(target) == spool:
            raise OSError(f"the rename to {target} is refused")
        return replace(source, target, *args, **kwargs)

    monkeypatch.setattr(os, "replace", standing_in)


def test_a_read_whose_rename_raises_is_not_filed_and_queues_nothing(tmp_path, monkeypatch):
    """None is answered where the read was not filed."""
    storage, pins, queued, connects = queued_storage(tmp_path)
    refused_rename(monkeypatch, tmp_path)
    assert spooled(storage) is None
    assert queued == [] and os.listdir(tmp_path / "pending_pins") == []


def test_a_bucket_object_whose_rename_raises_is_answered_not_filed_and_counted_nowhere(agent, tmp_path, monkeypatch):
    """The answer `was not filed` is given where the read was not filed."""
    queued = []
    cid = utils.unixfs_cid(BLOB)
    node, client, pins = bucket_reader(agent, {NAME: BLOB, "state.k.cid": cid.encode()}, tmp_path, queued=queued)
    refused_rename(monkeypatch, tmp_path)
    assert node._EtnyPoXNode__pin_bucket_object(BUCKET, NAME, cid, utils.unixfs_file_cid, NAME) == (
        False, "was not filed in the spool of pending pins")
    assert node.__dict__.get("_order_pinned_bytes") == [0] and not node.__dict__.get("_order_objects_pinned")
    assert queued == [] and os.listdir(tmp_path / "pending_pins") == []
