"""Two handles of one network write one file at once (the order-processing
handle and the replication's, each of which holds its own object of the
file): the passed integration tests (capability.RecordStore) where both drop
an entry at their load, the bench record (bench_record.BenchStore) and the
Kubo version (utils.Cache), absent at both handles' start. Neither write
raises, the file is whole, and nothing else is left beside it."""
import json
import os
import threading

import bench_record
import capability
import utils

NOW = 1_762_000_000
KEPT = {"image_hash": "a tree", "passed_at": NOW, "store_user": True, "record": None, "probe_first_pending": False}
REPLACE = os.replace


def at_once(monkeypatch, *handles):
    """What the calls `handles` return, each on a thread of its own, where
    every write of theirs has written its bytes before the first of them is
    moved over the file."""
    written, moving = threading.Barrier(len(handles), timeout=30), threading.Lock()

    def moved(source, destination):
        written.wait()
        with moving:
            REPLACE(source, destination)
    monkeypatch.setattr(os, "replace", moved)
    returned, raised = [], []

    def run(handle):
        try:
            returned.append(handle())
        except Exception as e:
            raised.append(e)
    threads = [threading.Thread(target=run, args=(handle,)) for handle in handles]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert raised == [] and len(returned) == len(handles)
    return returned


def names(path):
    return sorted(os.listdir(path))


def test_two_record_stores_of_one_file_that_both_drop_an_entry_leave_it_whole(tmp_path, monkeypatch):
    path = tmp_path / "capability.json"
    path.write_text(json.dumps({"a-tz": dict(KEPT, store_user=False), "b-tz": KEPT}))
    stores = at_once(monkeypatch, *[lambda: capability.RecordStore(path)] * 2)
    assert [(store.entries, store.forgotten) for store in stores] == [({"b-tz": KEPT}, {"a-tz"})] * 2
    assert json.loads(path.read_text()) == {"b-tz": KEPT} and names(tmp_path) == ["capability.json"]


def test_two_bench_stores_of_one_file_that_both_write_leave_it_whole(tmp_path, monkeypatch):
    path = tmp_path / "bench.json"
    record = {"size": 2, "line": "a bench line"}
    stores = [bench_record.BenchStore(path) for _ in range(2)]
    at_once(monkeypatch, *[lambda store=store: store.put(record, "a tree", NOW) for store in stores])
    assert json.loads(path.read_text()) == stores[0].entry == stores[1].entry and names(tmp_path) == ["bench.json"]


def test_two_caches_of_one_absent_file_leave_it_whole(tmp_path, monkeypatch):
    path = tmp_path / "node" / "ipfs_version.txt"
    caches = at_once(monkeypatch, *[lambda: utils.Cache(10, path)] * 2)
    assert path.read_text() == "{}" and names(path.parent) == ["ipfs_version.txt"]
    at_once(monkeypatch, *[lambda cache=cache: cache.add("GLOBAL_IPFS_VERSION", "0.43.1") for cache in caches])
    assert json.loads(path.read_text()) == {"GLOBAL_IPFS_VERSION": "0.43.1"}
    assert names(path.parent) == ["ipfs_version.txt"]
