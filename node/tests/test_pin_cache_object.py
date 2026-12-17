"""utils.ListCacheWithTimestamp, a network's pin cache: one object per file
in the process (shared), so what one handle removes another's next add does
not write back; only CIDs in canonical text are recorded, and a load drops
every other key of either file form; an entry whose timestamp is no finite
number, 0 or less, or later than the load takes the load's time; a change
outside a batch asks for a write at once with write_beside, the changes of
a batch are written at its end or with an earlier write another thread
asks, and a batched change asks for no further write of a thread that
writes; no lock is held while the file is written; a sync at most once
each PIN_CACHE_SYNC_SECONDS, and write_beside syncs only where it is asked
to; add_written returns once a write that holds the record has ended; a
write that fails leaves the earlier file whole and is logged; a file that
does not parse is kept beside under another name and the cache starts
empty, and where that rename fails, or the read raises an error of the
disk, nothing is written over the file. What these tests show is the same
on Windows and on POSIX, but for the sync itself, an fsync that on Windows
reaches NTFS, not ext4."""
import contextlib
import json
import logging
import os
import threading
import time
from types import SimpleNamespace

import pytest

import utils
from utils import ListCacheWithTimestamp

V0 = "QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN"
V1 = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
OTHER = utils.unixfs_cid(b"another pinned object")
# 46 characters that begin Qm and are no CID in canonical text.
TOKEN = "Qm" + "0" * 44
NOT_CANONICAL = [TOKEN, V1.upper(), f"{V1} ", "", "orders", "Qm" + "1" * 44]
LOGGER = logging.getLogger("pin-cache")


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def test_two_handles_of_one_network_hold_one_object_and_neither_writes_back_what_the_other_removed(tmp_path):
    (tmp_path / "bloxberg_testnet").mkdir()
    path = tmp_path / "bloxberg_testnet" / "ipfs_cache.txt"
    processing = ListCacheWithTimestamp.shared(10, path, LOGGER)
    replication = ListCacheWithTimestamp.shared(10, os.path.join(str(tmp_path), "bloxberg_testnet", "..",
                                                                 "bloxberg_testnet", "ipfs_cache.txt"), LOGGER)
    assert processing is replication
    replication.add(V0)
    replication.add(V1)
    processing.rem(V0)
    replication.add(OTHER)
    assert list(read(path)) == [V1, OTHER]
    assert not replication.contains(V0) and replication.get_values == [V1, OTHER]
    assert ListCacheWithTimestamp.shared(10, tmp_path / "polygon_amoy" / "ipfs_cache.txt", LOGGER) is not processing


def test_add_records_only_a_cid_in_canonical_text(tmp_path):
    cache = ListCacheWithTimestamp(10, tmp_path / "ipfs_cache.txt", LOGGER)
    for value in NOT_CANONICAL + [None, 7]:
        cache.add(value)
    cache.add(V0)
    assert cache.get_values == [V0] and list(read(tmp_path / "ipfs_cache.txt")) == [V0]


@pytest.mark.parametrize("form", ["list", "dict"])
def test_a_load_drops_every_key_that_is_no_canonical_cid_and_writes_the_file_without_them(tmp_path, form):
    path = tmp_path / "ipfs_cache.txt"
    names = [V0] + NOT_CANONICAL + [V1]
    if form == "list":
        path.write_text(json.dumps(names + [None, 7]), encoding="utf-8")
    else:
        path.write_text(json.dumps({name: {"timestamp": 1000.0} for name in names}), encoding="utf-8")
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    assert cache.get_values == [V0, V1]
    assert list(read(path)) == [V0, V1]
    if form == "dict":
        assert cache.get_timestamp(V0) == 1000.0


def test_the_limit_drops_the_least_recently_recorded_entry(tmp_path):
    cache = ListCacheWithTimestamp(2, tmp_path / "ipfs_cache.txt", LOGGER)
    cache.add(V0)
    cache.add(V1)
    cache.add(V0)
    cache.add(OTHER)
    assert cache.get_values == [V0, OTHER]


def test_a_write_that_fails_leaves_the_earlier_file_whole_and_is_logged(tmp_path, monkeypatch, caplog):
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    cache.add(V0)
    earlier = path.read_bytes()
    replace = os.replace

    def refused(source, destination):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(utils.os, "replace", refused)
    cache.add(V1)
    assert path.read_bytes() == earlier
    assert sorted(os.listdir(tmp_path)) == ["ipfs_cache.txt"]
    assert [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR] == [
        f"The pin cache {path} was not written ([Errno 28] No space left on device); the earlier file stays"]
    monkeypatch.setattr(utils.os, "replace", replace)
    cache.add(OTHER)
    assert list(read(path)) == [V0, V1, OTHER]


def recording_writes(monkeypatch, path):
    """The writes of the file `path` through utils.write_beside, as a list of
    (the content written, whether it was synced), each made as well."""
    writes, write_beside = [], utils.write_beside

    def recorded(target, text, sync=True):
        if os.fspath(target) == os.fspath(path):
            writes.append((json.loads(text), sync))
        return write_beside(target, text, sync=sync)

    monkeypatch.setattr(utils, "write_beside", recorded)
    return writes


def test_the_changes_of_a_batch_are_written_once_at_its_outermost_end(tmp_path, monkeypatch):
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    writes = recording_writes(monkeypatch, path)
    cache.add(V0)
    assert [list(content) for content, _ in writes] == [[V0]]
    with cache.batch():
        cache.add(V1)
        with cache.batch():
            cache.add(OTHER)
            cache.rem(V0)
        cache.add(V1)
        assert len(writes) == 1 and list(read(path)) == [V0]
    assert [list(content) for content, _ in writes] == [[V0], [OTHER, V1]]
    assert list(read(path)) == [OTHER, V1]
    with cache.batch():
        pass
    assert len(writes) == 2


def test_a_stop_inside_a_batch_leaves_the_file_as_its_last_write(tmp_path):
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    cache.add(V0)
    batch = cache.batch()
    batch.__enter__()
    cache.add(V1)
    cache.rem(V0)
    assert ListCacheWithTimestamp(10, path, LOGGER).get_values == [V0]
    assert cache.get_values == [V1]


def test_another_threads_change_inside_a_batch_is_written_at_once_with_the_batchs_changes(tmp_path, monkeypatch):
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    writes = recording_writes(monkeypatch, path)
    with cache.batch():
        cache.add(V0)
        other = threading.Thread(target=cache.add, args=(V1,))
        other.start()
        other.join(10)
        assert [list(content) for content, _ in writes] == [[V0, V1]]
    assert len(writes) == 1


def test_no_lock_is_held_while_the_file_is_written_and_a_change_meanwhile_is_written_after_it(
        tmp_path, monkeypatch):
    """The first write waits until another thread has recorded a CID: that
    thread's add returns while the write runs, and writes nothing itself;
    the writing thread writes again, with it, before it stops."""
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    write_beside = utils.write_beside
    recorded, writers = threading.Event(), []

    def slow(target, text, sync=True):
        writers.append((threading.current_thread().name, list(json.loads(text))))
        if len(writers) == 1:
            other = threading.Thread(target=lambda: (cache.add(V1), recorded.set()), name="other")
            other.start()
            assert recorded.wait(10), "the other thread's add waited for the write"
        return write_beside(target, text, sync=sync)

    monkeypatch.setattr(utils, "write_beside", slow)
    cache.add(V0)
    me = threading.current_thread().name
    assert writers == [(me, [V0]), (me, [V0, V1])]
    assert list(read(path)) == [V0, V1]


def test_four_threads_recording_and_removing_at_once_leave_the_file_equal_to_the_memory(tmp_path, caplog):
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10_000, path, LOGGER)
    cids = [[utils.unixfs_cid(f"thread {t} object {i}".encode()) for i in range(100)] for t in range(4)]
    errors = []

    def work(own):
        try:
            with cache.batch() if own is cids[0] else contextlib.nullcontext():
                for i, cid in enumerate(own):
                    cache.add(cid)
                    if i % 2:
                        cache.rem(own[i - 1])
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=work, args=(own,)) for own in cids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    kept = {cid for own in cids for i, cid in enumerate(own) if i % 2}
    assert errors == [] and set(cache.get_values) == kept
    assert set(read(path)) == kept
    assert [record for record in caplog.records if record.levelno >= logging.WARNING] == []


def test_the_file_is_synced_at_most_once_each_pin_cache_sync_seconds(tmp_path, monkeypatch):
    path = tmp_path / "ipfs_cache.txt"
    clock = [1000.0]
    monkeypatch.setattr(utils, "time", SimpleNamespace(time=time.time, time_ns=time.time_ns,
                                                      monotonic=lambda: clock[0]))
    writes = recording_writes(monkeypatch, path)
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    syncs = []
    for at, cid in ((1000.0, V0), (1010.0, V1), (1059.9, OTHER), (1060.0, V0), (1061.0, V1), (1120.0, OTHER)):
        clock[0] = at
        cache.add(cid)
        syncs.append(writes[-1][1])
    assert utils.PIN_CACHE_SYNC_SECONDS == 60
    assert writes[0][1] is True and syncs == [False, False, False, True, False, True]


@pytest.mark.parametrize("content", [b"{\"QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN\": {", b"\xff\xfe not text",
                                     b"42", b"null", b"\"a text\""],
                         ids=["cut JSON", "not UTF-8", "a number", "null", "a string"])
def test_a_file_that_does_not_parse_is_kept_beside_and_the_cache_starts_empty(tmp_path, caplog, content):
    path = tmp_path / "ipfs_cache.txt"
    path.write_bytes(content)
    caplog.set_level(logging.WARNING)
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    assert cache.get_values == []
    kept = [name for name in os.listdir(tmp_path) if name != "ipfs_cache.txt"]
    assert len(kept) == 1 and kept[0].startswith("ipfs_cache.txt.") and kept[0].endswith(".unreadable")
    assert (tmp_path / kept[0]).read_bytes() == content
    assert read(path) == {}
    assert [record.getMessage() for record in caplog.records] == [
        f"The pin cache {path} does not parse; it is kept as {tmp_path / kept[0]} and starts empty"]


def test_a_file_that_does_not_parse_and_is_not_renamed_is_never_written_over(tmp_path, monkeypatch, caplog):
    path = tmp_path / "ipfs_cache.txt"
    content = b"{\"QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN\": {"
    path.write_bytes(content)

    def refused(source, destination):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(utils.os, "rename", refused)
    caplog.set_level(logging.WARNING)
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    cache.add(V0)
    cache.add(V1)
    cache.rem(V0)
    assert cache.get_values == [V1]
    cache.wipe()
    assert path.read_bytes() == content and os.listdir(tmp_path) == ["ipfs_cache.txt"]
    assert [record.getMessage() for record in caplog.records] == [
        f"The pin cache {path} does not parse and was not renamed ([Errno 13] Permission denied); it starts "
        f"empty, is not written over and is kept in memory alone"]


@pytest.mark.parametrize("stamp", ['"1000"', "true", "false", "null", "[]", "{}", "NaN", "Infinity", "-Infinity",
                                   "1" + "0" * 400],
                         ids=["a text", "true", "false", "null", "a list", "an object", "NaN", "Infinity",
                              "-Infinity", "an integer no float holds"])
def test_a_timestamp_that_is_no_finite_number_is_read_as_the_loads_time(tmp_path, stamp):
    path = tmp_path / "ipfs_cache.txt"
    path.write_text('{"%s": {"timestamp": %s}, "%s": 5, "%s": {"timestamp": 1000}}' % (V0, stamp, OTHER, V1),
                    encoding="utf-8")
    before = time.time()
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    after = time.time()
    assert cache.get_values == [V0, OTHER, V1]
    for cid in (V0, OTHER):
        assert before <= cache.get_timestamp(cid) <= after
        assert before <= read(path)[cid]["timestamp"] <= after
    assert cache.get_timestamp(V1) == 1000 and read(path)[V1] == {"timestamp": 1000}


@pytest.mark.parametrize("stamp", ["0", "0.0", "-0.0", "-5", "32503680000", "1e308"],
                         ids=["0", "0.0", "-0.0", "-5", "the year 3000", "1e308"])
def test_a_timestamp_of_0_or_less_or_later_than_the_load_is_read_as_the_loads_time(tmp_path, stamp):
    path = tmp_path / "ipfs_cache.txt"
    path.write_text('{"%s": {"timestamp": %s}, "%s": {"timestamp": 1000}}' % (V0, stamp, V1), encoding="utf-8")
    before = time.time()
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    after = time.time()
    assert before <= cache.get_timestamp(V0) <= after and before <= read(path)[V0]["timestamp"] <= after
    assert cache.get_timestamp(V1) == 1000


def test_a_file_nested_deeper_than_json_reads_is_set_aside(tmp_path, caplog):
    path = tmp_path / "ipfs_cache.txt"
    path.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8")
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    assert cache.get_values == [] and read(path) == {}
    assert len([name for name in os.listdir(tmp_path) if name.endswith(".unreadable")]) == 1


def test_a_file_whose_open_raises_an_error_of_the_disk_is_neither_set_aside_nor_written_over(
        tmp_path, monkeypatch, caplog):
    path = tmp_path / "ipfs_cache.txt"
    path.write_text('{"%s": {"timestamp": 1000}}' % V0, encoding="utf-8")
    real_open = open

    def failing(file, *args, **kwargs):
        if os.fspath(file) == os.fspath(path) and "r" in (args[0] if args else kwargs.get("mode", "r")):
            raise OSError(5, "Input/output error")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", failing)
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    cache.add(V1)
    monkeypatch.undo()
    assert cache.get_values == [V1] and read(path) == {V0: {"timestamp": 1000}}
    assert os.listdir(tmp_path) == ["ipfs_cache.txt"]
    assert [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR] == [
        f"The pin cache {path} was not read ([Errno 5] Input/output error); it starts empty, is not written over "
        f"and is kept in memory alone"]


def test_a_batched_threads_changes_while_another_thread_writes_ask_for_no_further_write(tmp_path, monkeypatch):
    """Another thread's add writes once while this thread's batch keeps
    changing the entries: that write is not made again for the batch's
    changes, and the batch's end writes them: two writes in all."""
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10_000, path, LOGGER)
    write_beside = utils.write_beside
    writes, writing, changed = [], threading.Event(), threading.Event()

    def slow(target, text, sync=True):
        writes.append((threading.current_thread().name, len(json.loads(text))))
        if threading.current_thread().name == "other":
            writing.set()
            assert changed.wait(10)
        return write_beside(target, text, sync=sync)

    monkeypatch.setattr(utils, "write_beside", slow)
    cids = [utils.unixfs_cid(f"batched {i}".encode()) for i in range(50)]
    me = threading.current_thread().name
    with cache.batch():
        other = threading.Thread(target=cache.add, args=(V0,), name="other")
        other.start()
        assert writing.wait(10)
        for cid in cids:
            cache.add(cid)
            cache.rem(cid)
            cache.add(cid)
        changed.set()
        other.join(10)
        assert writes == [("other", 1)]
    assert writes == [("other", 1), (me, 51)] and len(read(path)) == 51


class Stopped(BaseException):
    """A BaseException raised in a write, as an interrupt of the thread."""


def test_a_write_ended_by_a_base_exception_leaves_the_entries_to_the_next_write_asked(tmp_path, monkeypatch):
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    write_beside = utils.write_beside
    stopped = []

    def stopping(target, text, sync=True):
        if not stopped:
            stopped.append(True)
            raise Stopped()
        return write_beside(target, text, sync=sync)

    monkeypatch.setattr(utils, "write_beside", stopping)
    with pytest.raises(Stopped):
        cache.add(V0)
    assert read(path) == {}
    with cache.batch():
        pass
    assert list(read(path)) == [V0]


@pytest.mark.parametrize("sync", [True, False])
def test_write_beside_syncs_the_file_only_where_it_is_asked_to(tmp_path, monkeypatch, sync):
    synced = []
    fsync = os.fsync
    monkeypatch.setattr(utils.os, "fsync", lambda descriptor: synced.append(descriptor) or fsync(descriptor))
    utils.write_beside(tmp_path / "f", "text", sync=sync)
    assert (tmp_path / "f").read_text() == "text" and bool(synced) is sync


def test_add_written_returns_once_a_write_that_holds_the_record_has_ended_whatever_batch_is_open(tmp_path):
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    with cache.batch():
        cache.add(V0)
        assert cache.add_written(V1) is True
        assert list(read(path)) == [V0, V1]
    assert cache.add_written("not a cid") is False


def test_add_written_waits_for_the_write_another_thread_makes(tmp_path, monkeypatch):
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    write_beside = utils.write_beside
    writing, go = threading.Event(), threading.Event()
    answers = []

    def slow(target, text, sync=True):
        if threading.current_thread().name == "writer" and not writing.is_set():
            writing.set()
            assert go.wait(10)
        return write_beside(target, text, sync=sync)

    monkeypatch.setattr(utils, "write_beside", slow)
    writer = threading.Thread(target=cache.add, args=(V0,), name="writer")
    writer.start()
    assert writing.wait(10)
    recorder = threading.Thread(target=lambda: answers.append((cache.add_written(V1), list(read(path)))))
    recorder.start()
    recorder.join(0.2)
    assert answers == []
    go.set()
    recorder.join(10)
    writer.join(10)
    assert answers == [(True, [V0, V1])]


def test_add_written_is_false_where_the_file_is_held_or_the_write_fails(tmp_path, monkeypatch):
    path = tmp_path / "ipfs_cache.txt"
    cache = ListCacheWithTimestamp(10, path, LOGGER)
    def refused(source, destination):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(utils.os, "replace", refused)
    assert cache.add_written(V0) is False and cache.contains(V0)
    monkeypatch.undo()
    cache._held = True
    assert cache.add_written(V1) is False
