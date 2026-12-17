"""The fetch and the records (utils.Storage.connect, drain_pending_pins,
remove_stagings_beside; etny-node.py __collect_garbage_if_due,
stage_esr_state_for_read, __stage_esr_object).

connect answers what the reconnect of the last restart its failed tries
asked read, and False where that restart made no reconnect. The
replication-only agent's collection is Storage.collect_garbage, due again
until a collection answered True.
An ESR state object whose staging its content ended is not asked again in
the order and is deferred across orders; one whose staging the node's own
store, daemon or disk ended is asked again at the next staging and not
deferred; a staging that writes the object forgets its waits. The
order thread's staging time counts from before the registry's records are
read. A staging a stop of the process left beside a spool is removed by
the next spool of that seq, and nothing else beside it. A drain passes
over a spool whose CID the pin cache names in memory and whose record no
write holds, and drains the spools after it. Driven on Storage and
EtnyPoXNode objects built without __init__; the same on Windows and on
POSIX."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from test_deferred_pins import BLOB, CID, Kubo, storage_on
from utils import ArchiveRefused, Storage

NODE = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("fetch-records")


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("reconnected", [True, False])
def test_connect_answers_what_the_restarts_reconnect_read(reconnected):
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.client_connect_url = "http://127.0.0.1:5001"
    s.connected = not reconnected

    def api_call(command, *args, **kwargs):
        raise ConnectionError("the daemon does not answer")

    def restart():
        s.connected = reconnected

    s._api_call = api_call
    s.restart_ipfs_service = restart
    assert s.connect(1) is reconnected


@pytest.mark.parametrize("attempts", [1, 2])
def test_connect_answers_false_where_the_restart_made_no_reconnect_whatever_it_held_before(attempts):
    """A restart whose systemctl fails or is ended returns before any
    reconnect (restart_ipfs_service): the state held before the call, and a
    reconnect of an earlier restart of the call, are not the answer."""
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.client_connect_url = "http://127.0.0.1:5001"
    s.connected = True
    restarts = []

    def api_call(command, *args, **kwargs):
        raise ConnectionError("the daemon does not answer")

    def restart():
        restarts.append(s.connected)
        if len(restarts) < attempts:
            s.connected = True

    s._api_call = api_call
    s.restart_ipfs_service = restart
    assert s.connect(attempts) is False
    assert restarts == [False] * attempts and s.connected is False


def test_the_replication_only_collection_is_storage_collect_garbage(agent, monkeypatch):
    monkeypatch.setattr(agent.config, "replication_only", True)
    monkeypatch.setattr(agent, "_registered_image_gc", {"due": True, "at": 0})
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    calls = []
    node.storage = SimpleNamespace(collect_garbage=lambda: calls.append("collect_garbage"))
    node._EtnyPoXNode__collect_garbage_if_due()
    assert calls == ["collect_garbage"]


def refusing_collection():
    raise ConnectionError("the daemon does not answer")


@pytest.mark.parametrize("first", [lambda: False, refusing_collection], ids=["answered False", "raised"])
def test_the_replication_only_collection_stays_due_until_a_collection_answered_true(agent, monkeypatch, first):
    monkeypatch.setattr(agent.config, "replication_only", True)
    monkeypatch.setattr(agent, "_registered_image_gc", {"due": True, "at": 0})
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    answers = [first, lambda: True]
    calls = []

    def collect_garbage():
        calls.append("collect_garbage")
        return answers.pop(0)()

    node.storage = SimpleNamespace(collect_garbage=collect_garbage)
    node._EtnyPoXNode__collect_garbage_if_due()
    assert agent._registered_image_gc == {"due": True, "at": 0}
    node._EtnyPoXNode__collect_garbage_if_due()
    assert calls == ["collect_garbage"] * 2
    assert agent._registered_image_gc["due"] is False and agent._registered_image_gc["at"] > 0
    node._EtnyPoXNode__collect_garbage_if_due()
    assert calls == ["collect_garbage"] * 2


class Deferrals:
    def __init__(self):
        self.failed_cids = []
        self.served_cids = []

    def failed(self, cid):
        self.failed_cids.append(cid)
        return 60

    def served(self, cid):
        self.served_cids.append(cid)

    def deferred(self, cid):
        return False


def staging_node(agent, tmp_path, download, put=(True, "")):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    node._esr_timed_out = set()
    node._EtnyPoXNode__esr_get_deferrals = Deferrals()
    node._EtnyPoXNode__pox_is_20 = True
    asked = []

    def fetch(cid, kind, made, timed_out, deadline=None, limit=None):
        asked.append(cid)
        download(cid)

    node.storage = SimpleNamespace(download=fetch, target=str(tmp_path))
    node.swift_stream_service = SimpleNamespace(is_object_in_bucket=lambda bucket, name: (False, ""),
                                                put_file_content=lambda bucket, name, path: put)
    return node, asked


def refused(cid):
    raise ArchiveRefused(cid, "the node refuses it")


def timed_out(cid):
    raise utils.GetTimedOut(f"{cid}: Kubo's get of it timed out while the daemon answered")


def other_bytes(tmp_path):
    return lambda cid: (tmp_path / cid).write_bytes(b"other bytes")


@pytest.mark.parametrize("download", [refused, timed_out, "other bytes"],
                         ids=["content refused", "a get timed out", "bytes of another CID"])
def test_an_esr_object_its_content_did_not_stage_is_not_asked_again_in_the_order_and_is_deferred(
        agent, tmp_path, download):
    node, asked = staging_node(agent, tmp_path, other_bytes(tmp_path) if download == "other bytes" else download)
    stage = node._EtnyPoXNode__stage_esr_object
    assert stage("bucket", CID) == 0
    assert stage("bucket", CID) == 0
    assert asked == [CID]
    assert node._EtnyPoXNode__esr_get_deferrals.failed_cids == [CID]


def unanswered(cid):
    raise ConnectionError(f"{cid}: no IPFS connection and no gateway configured")


def unstored(cid):
    raise utils.AnswerNotStored("no space left on the device")


def raising(*args):
    raise ConnectionError("the object store does not answer")


@pytest.mark.parametrize("download, store", [
    (unanswered, {}),
    (unstored, {}),
    (lambda cid: None, {}),
    ("own bytes", {"put_file_content": lambda bucket, name, path: (False, "the store did not answer")}),
    ("own bytes", {"put_file_content": raising}),
    ("own bytes", {"is_object_in_bucket": raising}),
], ids=["a fetch with no IPFS connection", "an answer the disk did not store", "no file", "an upload not Ok",
        "an upload that raised", "the store's answer whether it holds it raised"])
def test_an_esr_object_the_nodes_own_store_daemon_or_disk_did_not_stage_is_asked_again_and_not_deferred(
        agent, tmp_path, download, store):
    if download == "own bytes":
        download = lambda cid: (tmp_path / cid).write_bytes(BLOB)
    node, asked = staging_node(agent, tmp_path, download)
    for name, call in store.items():
        setattr(node.swift_stream_service, name, call)
    stage = node._EtnyPoXNode__stage_esr_object
    assert stage("bucket", CID) == 0
    assert stage("bucket", CID) == 0
    assert asked == ([] if "is_object_in_bucket" in store else [CID, CID])
    assert node._EtnyPoXNode__esr_get_deferrals.failed_cids == [] and CID not in node._esr_timed_out


def test_a_staging_that_writes_the_object_forgets_its_waits_so_the_next_failure_waits_the_first_wait(
        agent, tmp_path):
    """Three orders' stagings of one object over the agent's FetchDeferrals:
    content refused, then written, then refused again; the third wait is the
    first one (ESR_FETCH_DEFER_SECONDS), so the next failure's is twice it,
    not four times it."""
    node, _ = staging_node(agent, tmp_path, refused)
    deferrals =node._EtnyPoXNode__esr_get_deferrals = utils.FetchDeferrals()
    stage = node._EtnyPoXNode__stage_esr_object
    assert stage("bucket", CID) == 0
    assert deferrals.deferred(CID)
    node._esr_timed_out = set()
    node.storage.download = lambda cid, kind, made, timed_out, deadline=None, limit=None: (
        tmp_path / cid).write_bytes(BLOB)
    assert stage("bucket", CID) == 1
    assert not deferrals.deferred(CID)
    node._esr_timed_out = set()
    node.storage.download = lambda cid, kind, made, timed_out, deadline=None, limit=None: refused(cid)
    assert stage("bucket", CID) == 0
    assert deferrals.failed(CID) == 2 * utils.ESR_FETCH_DEFER_SECONDS


@pytest.mark.parametrize("pox_is_20", [True, False])
def test_an_esr_objects_get_ends_within_the_start_seconds_and_carries_its_networks_bound(agent, tmp_path,
                                                                                         pox_is_20):
    node, asked = staging_node(agent, tmp_path, lambda cid: None)
    node._EtnyPoXNode__pox_is_20 = pox_is_20
    gets = []

    def download(cid, kind, made, timed_out, deadline=None, limit=None):
        gets.append((deadline, limit))
        raise agent.DeadlinePassed("the fetch: the deadline passed")

    node.storage.download = download
    assert node._EtnyPoXNode__stage_esr_object("bucket", CID) == 0
    deadline, limit = gets[0]
    assert 0 < deadline - agent.time.monotonic() <= agent.ORDER_START_SECONDS
    assert (limit.bound if pox_is_20 else limit) == (agent.ORDER_DATA_MAX_BYTES if pox_is_20 else None)
    assert CID in node._esr_timed_out and node._EtnyPoXNode__esr_get_deferrals.failed_cids == [CID]


def test_the_order_threads_staging_time_counts_from_before_the_registrys_records(agent, monkeypatch, tmp_path):
    clock = [0.0]
    monkeypatch.setattr(agent.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(agent.config, "esr_stage_fetch_seconds", 10)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 10 ** 6))
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    node._EtnyPoXNode__esr = object()
    node._EtnyPoXNode__esr_get_deferrals = Deferrals()
    node._EtnyPoXNode__esr_fetch_deferrals = Deferrals()

    def records():
        clock[0] = 11.0
        return [{"cid": CID}]

    node._EtnyPoXNode__esr_current_state_cids = records
    node.storage = SimpleNamespace(is_pinned=lambda cid: True)
    staged, remote = [], []
    node._EtnyPoXNode__stage_esr_object = lambda bucket, cid: staged.append(cid) or 1
    node._EtnyPoXNode__stage_esr_objects_from_network = lambda bucket, cids: remote.extend(cids)
    assert node.stage_esr_state_for_read("bucket") == 0
    assert staged == []


def test_the_next_spool_of_a_seq_removes_the_stagings_a_stop_left_beside_it_and_nothing_else(tmp_path):
    folder = tmp_path / "orders" / "7" / "replay"
    folder.mkdir(parents=True)
    spool = folder / "3"
    left = folder / "3.abc_1234.unpacking"
    kept = [folder / "4.abc_1234.unpacking", folder / "3.XYZ_5678.unpacking", folder / "3.abc_12345.unpacking",
            folder / "3.abc_1234.unpacking.x"]
    for path in [left] + kept:
        path.mkdir()
        (path / "copy").write_bytes(b"x")
    (folder / "3.abcd1234.unpacking").write_bytes(b"a file, not a staging")
    utils.remove_stagings_beside(str(spool), LOGGER)
    assert not left.exists()
    assert all(path.is_dir() for path in kept) and (folder / "3.abcd1234.unpacking").is_file()


class HeldCache:
    """A pin cache whose file is held: it names `held` in memory and writes
    no record."""

    def __init__(self, held):
        self.held = held
        self.recorded = {held}

    def contains(self, cid):
        return cid in self.recorded

    def add_written(self, cid):
        if cid == self.held:
            return False
        self.recorded.add(cid)
        return True


def test_a_drain_passes_over_a_spool_whose_record_no_write_holds_and_drains_the_ones_after_it(tmp_path):
    held = utils.unixfs_cid(b"a blob whose record the held file does not write")
    s, queued = storage_on(tmp_path, Kubo())
    s.cache = HeldCache(held)
    s._spool_pending_pin(held, b"a blob whose record the held file does not write", "held")
    s._spool_pending_pin(CID, BLOB, "state")
    assert s.drain_pending_pins(limit=1) == 1
    assert sorted(p.name for p in (tmp_path / "pending_pins").iterdir()) == sorted([held, f"{held}.name"])
    assert s._api_call.calls == ["add"]
