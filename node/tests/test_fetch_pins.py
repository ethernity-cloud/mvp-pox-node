"""A pin a fetch made is released wherever that fetch ends without the
content (Storage.fetch_of, Storage._release_pin). The release reads the
registry of the holders of the CID (the fetches, the replication roads and
the node's own pins that hold it) and the pin caches of the process: the
last holder of a CID to end releases a pin a fetch of it made, so a pin
another holder of the process still holds stays until that holder ends; a
pin the pin cache of any network of the process names
(ListCacheWithTimestamp.shared) stays. A fetch that ended
with the content recorded its CID, and its pin stays. A store that failed
for the node's disk releases the pin its fetch made. Stand-ins for Kubo;
the same on Windows and on POSIX."""
import errno
import logging
import os
import threading
import time

import pytest

import utils
from tar_answers import CID, answering_storage, archive, place
from utils import ArchiveRefused, BrokenAnswer, ListCacheWithTimestamp

TREE = archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"x")).getvalue()


def pinning(base, plain, network="bloxberg_testnet"):
    """(Storage, pins): answering_storage on `base` with no gateway, whose
    Kubo answers `plain`, pin/ls answers not pinned until the swarm pin
    lands and pinned after it, and whose swarm pin and pin_rm are appended
    to pins."""
    s, calls = answering_storage(base, plain=plain)
    pins, pinned = [], set()
    s.pin_state = lambda cid: cid in pinned
    s._ensure_provider_path = lambda suspect=False: None

    def pin_add_watched(cid, timeout, watch, interval=10, stall=None, reported=None):
        pins.append((network, "add", cid))
        pinned.add(cid)

    def pin_rm(cid):
        pins.append((network, "rm", cid))
        pinned.discard(cid)
        return True

    s.pin_add_watched = pin_add_watched
    s.pin_rm = pin_rm
    s.gateway = None
    return s, pins


@pytest.mark.parametrize("plain, error", [(b"", BrokenAnswer), (None, BrokenAnswer)],
                         ids=["an empty body", "an error status"])
def test_a_pin_the_fetch_made_is_released_where_the_fetch_ends_without_the_content(tmp_path, plain, error):
    destination, sentinel, outside = place(tmp_path)
    s, pins = pinning(destination.parent, plain)
    with pytest.raises(error):
        s.download(CID, utils.DIRECTORY_KIND)
    assert pins == [("bloxberg_testnet", "add", CID), ("bloxberg_testnet", "rm", CID)]
    assert utils._fetches_holding == {}


def test_a_pin_the_fetch_made_stays_where_the_fetch_ended_with_the_content(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    s, pins = pinning(destination.parent, TREE)
    held = set()
    s.cache.add = held.add
    s.cache.contains = lambda cid: cid in held
    s.download(CID, utils.DIRECTORY_KIND)
    assert pins == [("bloxberg_testnet", "add", CID)] and held == {CID}


def test_a_pin_the_pin_cache_of_another_network_names_stays(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    other = ListCacheWithTimestamp.shared(10, tmp_path / "polygon_amoy" / "ipfs_cache.txt",
                                          logging.getLogger("pins"))
    other.add(CID)
    s, pins = pinning(destination.parent, b"")
    with pytest.raises(BrokenAnswer):
        s.download(CID, utils.DIRECTORY_KIND)
    assert pins == [("bloxberg_testnet", "add", CID)]


def test_a_pin_another_fetch_of_the_process_holds_stays_until_the_last_fetch_of_the_cid_ends(tmp_path):
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    first, first_pins = pinning(tmp_path / "one", b"", "bloxberg_testnet")
    second, second_pins = pinning(tmp_path / "two", b"", "polygon_amoy")
    with second.fetch_of(CID):
        # The first network's fetch pins the CID and ends without the
        # content while the second's holds it: the pin stays.
        with pytest.raises(BrokenAnswer):
            first.download(CID, utils.DIRECTORY_KIND)
        assert first_pins == [("bloxberg_testnet", "add", CID)]
        assert utils._fetches_holding == {CID: [1, True]}
    # The second fetch, the last of the CID, ends without the content and
    # releases the pin the first made.
    assert second_pins == [("polygon_amoy", "rm", CID)] and utils._fetches_holding == {}


@pytest.mark.parametrize("road", ["a refusal", "a store that failed"])
def test_download_many_releases_the_pin_its_fetch_made_after_a_refusal_and_a_store_that_failed(
        tmp_path, monkeypatch, road):
    destination, sentinel, outside = place(tmp_path)
    if road == "a refusal":
        body = archive((CID, "dir", None), (f"{CID}/a", "symlink", "elsewhere")).getvalue()
    else:
        body = TREE
        real = os.open

        def full(path, *args, **kwargs):
            if os.fspath(path).endswith("blob"):
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), os.fspath(path))
            return real(path, *args, **kwargs)

        monkeypatch.setattr(utils.os, "open", full)
    s, pins = pinning(destination.parent, body)
    if road == "a refusal":
        with pytest.raises(ArchiveRefused):
            s.download_many([CID], utils.DIRECTORY_KIND, attempts=5, delay=0)
    else:
        assert s.download_many([CID], utils.DIRECTORY_KIND, attempts=5, delay=0) is False
    assert pins == [("bloxberg_testnet", "add", CID), ("bloxberg_testnet", "rm", CID)]


def test_a_holder_that_begins_while_its_cids_release_runs_waits_for_the_release_to_end(tmp_path):
    """The release's pin/rm waits until a second holder has asked for the
    CID: that holder holds it only once the pin/rm has ended, so the record
    it makes then is not followed by a removal of the pin."""
    s, calls = answering_storage(tmp_path)
    events = []
    asking = threading.Event()

    def second_holder():
        asking.set()
        with s.fetch_of(CID):
            events.append("second holder holds")

    second = threading.Thread(target=second_holder)

    def slow_pin_rm(cid):
        # The second holder begins while this pin/rm runs.
        events.append("pin/rm begins")
        second.start()
        assert asking.wait(10)
        time.sleep(0.2)
        events.append("pin/rm ends")
        return True

    s.pin_rm = slow_pin_rm
    with s.fetch_of(CID) as made:
        made.add(CID)
    second.join(10)
    assert events == ["pin/rm begins", "pin/rm ends", "second holder holds"]
    assert utils._fetches_holding == {} and utils._releases_in_flight == set()
