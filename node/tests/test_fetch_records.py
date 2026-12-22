"""The fetch and the records (utils.Storage.connect, drain_pending_pins,
remove_stagings_beside; etny-node.py __collect_garbage_if_due).

connect answers what the reconnect of the last restart its failed tries
asked read, and False where that restart made no reconnect. The
replication-only agent's collection is Storage.collect_garbage, due again
until a collection answered True. A staging a stop of the process left beside a spool is removed by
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
from utils import Storage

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
