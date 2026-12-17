"""The pins of the node's own results and ESR state objects
(Storage.pin_bytes_deferred, drain_pending_pins): the pin cache names a CID
once Kubo answered its add with it, the bytes stored and pinned, and not
before; serve_esr_state_pins leaves that record to the pin. Each add holds
its CID among the fetches of the process (Storage.fetch_of) until the
record, so a fetch of the same CID that made its own pin and ends meanwhile
leaves the release to the add's hold, which spares the pin the cache names
by then. Driven on Storage and EtnyPoXNode objects built without __init__,
over a stand-in of Kubo's API; the same on Windows and on POSIX."""
import contextlib
import importlib.util
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from utils import ListCacheWithTimestamp, Storage

NODE = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("deferred-pins")
BLOB = b"the encrypted state of a key"
CID = utils.unixfs_cid(BLOB)


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Kubo:
    """Kubo's API (Storage._api_call): `add` answers `answer` (the CID the
    bytes give by default) and pins it; pin/rm removes a pin. Each call is
    recorded; `on_add` runs once, at the first add, before it answers."""

    def __init__(self, answer=CID, on_add=None, pinned=()):
        self.answer = answer
        self.on_add = on_add
        self.pinned = set(pinned)
        self.calls = []

    def __call__(self, command, params=None, files=None, **kwargs):
        self.calls.append(command)
        if command == "add":
            if self.on_add is not None:
                on_add, self.on_add = self.on_add, None
                on_add()
            self.pinned.add(self.answer)
            return {"Hash": self.answer}
        if command == "pin/rm":
            self.pinned.discard(params["arg"])
            return {"Pins": [params["arg"]]}
        raise AssertionError(f"no stand-in for {command}")


def storage_on(tmp_path, kubo):
    """(storage, queued): a connected Storage whose pin cache is under
    tmp_path, whose Kubo is `kubo` and whose executor queues the work it is
    given in `queued`."""
    queued = []
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.target = str(tmp_path)
    s.cache = ListCacheWithTimestamp(100, tmp_path / "ipfs_cache.txt", LOGGER)
    s.connected = True
    s._api_call = kubo
    s.provide = lambda cid: None
    s.executor = SimpleNamespace(submit=queued.append)
    return s, queued


@pytest.mark.parametrize("answer, recorded", [(CID, True), (utils.unixfs_cid(b"other bytes"), False)],
                         ids=["Kubo answers the CID", "Kubo answers another CID"])
def test_a_deferred_pin_is_recorded_once_kubo_stored_its_bytes_under_its_cid_and_not_before(
        tmp_path, answer, recorded):
    storage, queued = storage_on(tmp_path, Kubo(answer=answer))
    assert storage.pin_bytes_deferred(BLOB, name="state.k.enc", attempts=1, delay=0) == CID
    assert not storage.cache.contains(CID) and len(queued) == 1
    queued[0]()
    assert storage.cache.contains(CID) is recorded
    assert (tmp_path / "pending_pins" / CID).exists() is not recorded


@pytest.mark.parametrize("road", ["a deferred pin", "a drained pin, inside an open batch"])
def test_a_spool_is_removed_only_once_the_pin_caches_file_holds_its_record(tmp_path, road):
    kubo = Kubo()
    storage, queued = storage_on(tmp_path, kubo)
    unspool = storage._unspool_pending_pin
    at_unspool = []

    def reading(cid):
        at_unspool.append(json.loads((tmp_path / "ipfs_cache.txt").read_text(encoding="utf-8")))
        unspool(cid)

    storage._unspool_pending_pin = reading
    if road == "a deferred pin":
        storage.pin_bytes_deferred(BLOB, name="state.k.enc", attempts=1, delay=0)
        queued[0]()
    else:
        storage._spool_pending_pin(CID, BLOB, "state.k.enc")
        with storage.cache.batch():
            assert storage.drain_pending_pins() == 1
    assert len(at_unspool) == 1 and CID in at_unspool[0]
    assert not (tmp_path / "pending_pins" / CID).exists()


@pytest.mark.parametrize("road", ["a deferred pin", "a drained pin"])
def test_an_add_that_answers_another_cid_has_that_cids_pin_removed_and_keeps_the_spool(tmp_path, road):
    other = utils.unixfs_cid(b"other bytes")
    kubo = Kubo(answer=other)
    storage, queued = storage_on(tmp_path, kubo)
    if road == "a deferred pin":
        storage.pin_bytes_deferred(BLOB, name="state.k.enc", attempts=1, delay=0)
        queued[0]()
    else:
        storage._spool_pending_pin(CID, BLOB, "state.k.enc")
        assert storage.drain_pending_pins() == 0
    assert kubo.calls == ["add", "pin/rm"] and other not in kubo.pinned
    assert not storage.cache.contains(other) and (tmp_path / "pending_pins" / CID).exists()


def test_an_add_that_answers_a_cid_a_pin_cache_names_leaves_its_pin(tmp_path):
    other = utils.unixfs_cid(b"other bytes")
    kubo = Kubo(answer=other)
    storage, queued = storage_on(tmp_path, kubo)
    storage.cache.add(other)
    storage.pin_bytes_deferred(BLOB, name="state.k.enc", attempts=1, delay=0)
    queued[0]()
    assert kubo.calls == ["add"] and other in kubo.pinned


def test_a_deferred_pin_whose_add_raises_is_not_recorded_and_stays_spooled(tmp_path):
    def refused(*args, **kwargs):
        raise Exception("IPFS API error: add 500")

    storage, queued = storage_on(tmp_path, refused)
    storage.pin_bytes_deferred(BLOB, name="state.k.enc", attempts=1, delay=0)
    queued[0]()
    assert not storage.cache.contains(CID) and (tmp_path / "pending_pins" / CID).exists()


def test_a_fetch_that_ends_during_a_deferred_pins_add_leaves_the_pin_the_add_records(tmp_path):
    fetch = contextlib.ExitStack()
    kubo = Kubo(on_add=fetch.close, pinned=[CID])
    storage, queued = storage_on(tmp_path, kubo)
    fetch.enter_context(storage.fetch_of(CID)).add(CID)
    storage.pin_bytes_deferred(BLOB, name="state.k.enc", attempts=1, delay=0)
    queued[0]()
    assert kubo.on_add is None and kubo.calls == ["add"] and CID in kubo.pinned
    assert storage.cache.contains(CID)


def test_a_fetch_that_ends_during_a_drained_pins_add_leaves_the_pin_the_add_records(tmp_path):
    fetch = contextlib.ExitStack()
    kubo = Kubo(on_add=fetch.close, pinned=[CID])
    storage, queued = storage_on(tmp_path, kubo)
    storage._spool_pending_pin(CID, BLOB, "state.k.enc")
    fetch.enter_context(storage.fetch_of(CID)).add(CID)
    assert storage.drain_pending_pins() == 1
    assert kubo.on_add is None and kubo.calls == ["add"] and CID in kubo.pinned
    assert storage.cache.contains(CID) and not (tmp_path / "pending_pins" / CID).exists()


def test_a_fetch_that_ends_with_no_add_holding_its_cid_releases_its_pin(tmp_path):
    kubo = Kubo(pinned=[CID])
    storage, queued = storage_on(tmp_path, kubo)
    with storage.fetch_of(CID) as made:
        made.add(CID)
    assert kubo.calls == ["pin/rm"] and CID not in kubo.pinned


class Bucket:
    """The object store's stand-in: the state object state.k.enc of BLOB and
    its CID object state.k.cid, which names CID."""

    def list_object_names(self, bucket):
        return ["state.k.enc", "state.k.cid"]

    def is_object_in_bucket(self, bucket, name):
        return True, ""

    def read_object(self, bucket, name, max_bytes, path=None):
        if name == "state.k.cid":
            return True, CID.encode()
        with open(path, "wb") as handle:
            handle.write(BLOB)
        return True, len(BLOB)


def test_serve_esr_state_pins_leaves_the_record_of_the_cid_to_its_pin(agent, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    node.swift_stream_service = Bucket()
    node._EtnyPoXNode__pox_is_20 = True
    node.storage, queued = storage_on(tmp_path, Kubo())
    node.ipfs_cache = node.storage.cache
    assert node.serve_esr_state_pins("bucket", 1e18) == {"state.k.enc": CID}
    assert len(queued) == 1 and (tmp_path / "pending_pins" / CID).read_bytes() == BLOB
    assert not node.ipfs_cache.contains(CID)
    queued[0]()
    assert node.ipfs_cache.contains(CID) and not (tmp_path / "pending_pins" / CID).exists()
