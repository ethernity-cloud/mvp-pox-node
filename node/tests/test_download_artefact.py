"""Storage.download_artefact: an order's challenge, code or input is fetched
from the gateway first, ARTEFACT_GATEWAY_ATTEMPTS times, and from the swarm
(download) only when the gateway does not serve it; a cached artefact is not
fetched at all; a refusal on the gateway ends the fetch, is logged once and
removes the pins the fetch made. The Storage is built without its network
setup and its fetch
methods are stand-ins. The artefacts are CIDs in canonical text, the only
strings download_artefact fetches (utils.require_cid)."""
import logging
import os

import pytest

from utils import FILE_KIND, ArchiveRefused, Storage, unixfs_cid

CHALLENGE = unixfs_cid(b"challenge")
CODE = unixfs_cid(b"code")
INPUT = unixfs_cid(b"input")


class FakeCache:
    def __init__(self, cids=()):
        self.cids = set(cids)

    def contains(self, cid):
        return cid in self.cids

    def add(self, cid):
        self.cids.add(cid)


def storage(tmp_path, gateway="https://ipfs.ethernity.cloud", cached=()):
    s = object.__new__(Storage)
    s.target = str(tmp_path)
    s.cache = FakeCache(cached)
    s.gateway = gateway
    s.logger = logging.getLogger("test")
    s.ARTEFACT_GATEWAY_DELAY_SECONDS = 0
    s.calls = []
    s.fetch_ipfs_content = lambda cid, output, kind, deadline=None, limit=None: s.calls.append(("gateway", cid, kind))
    s._post_download_processing = lambda cid, out_path: s.calls.append(("pinned", cid))
    s.download = lambda cid, kind, made=None, timed_out=None, deadline=None, limit=None: s.calls.append(
        ("swarm", cid, kind))
    return s


def test_the_gateway_serves_the_artefact_and_it_is_pinned_locally(tmp_path):
    s = storage(tmp_path)
    s.download_artefact(CHALLENGE, FILE_KIND)
    assert s.calls == [("gateway", CHALLENGE, FILE_KIND), ("pinned", CHALLENGE)]


def test_the_swarm_is_the_fallback_after_the_gateway_attempts(tmp_path):
    s = storage(tmp_path)

    def refuse(cid, output, kind, deadline=None, limit=None):
        s.calls.append(("gateway", cid, kind))
        raise RuntimeError("404")

    s.fetch_ipfs_content = refuse
    s.download_artefact(CODE, FILE_KIND)
    assert s.calls == [("gateway", CODE, FILE_KIND)] * Storage.ARTEFACT_GATEWAY_ATTEMPTS + [
        ("swarm", CODE, FILE_KIND)]


def test_a_cached_artefact_on_disk_whose_bytes_give_its_cid_is_not_fetched(tmp_path):
    s = storage(tmp_path, cached=[INPUT])
    (tmp_path / INPUT).write_bytes(b"input")
    s.download_artefact(INPUT, FILE_KIND)
    assert s.calls == []


def test_a_cached_artefact_on_disk_whose_bytes_give_another_cid_is_fetched_again(tmp_path):
    s = storage(tmp_path, cached=[INPUT])
    (tmp_path / INPUT).write_bytes(b"<html>an index page</html>")
    s.download_artefact(INPUT, FILE_KIND)
    assert s.calls == [("gateway", INPUT, FILE_KIND), ("pinned", INPUT)]


def test_a_cached_artefact_whose_entry_is_a_directory_is_fetched_again(tmp_path):
    s = storage(tmp_path, cached=[INPUT])
    (tmp_path / INPUT).mkdir()
    s.download_artefact(INPUT, FILE_KIND)
    assert s.calls == [("gateway", INPUT, FILE_KIND), ("pinned", INPUT)]


def test_a_refusal_on_the_gateway_ends_the_fetch_is_logged_once_and_removes_the_pins_it_made(tmp_path, caplog):
    s = storage(tmp_path)
    released = []

    def refuse(cid, output, kind, deadline=None, limit=None):
        s.calls.append(("gateway", cid, kind))
        raise ArchiveRefused(cid, f"{cid} is a directory, and a file is asked")

    s.fetch_ipfs_content = refuse
    s._release_pin = released.append
    # The caller's fetch of CODE, which pinned it (pinned_within).
    with pytest.raises(ArchiveRefused):
        with s.fetch_of(CODE) as made:
            made.add(CODE)
            s.download_artefact(CODE, FILE_KIND, made)
    # One gateway attempt, no swarm fetch; the fetch's end releases the pin.
    assert s.calls == [("gateway", CODE, FILE_KIND)] and released == [CODE]
    assert [record.getMessage() for record in caplog.records if CODE in record.getMessage()
            and "refuses" in record.getMessage()] == [
        f"{CODE}: the node refuses this content: {CODE} is a directory, and a file is asked"]


def test_without_a_gateway_the_swarm_path_is_taken_at_once(tmp_path):
    s = storage(tmp_path, gateway=None)
    s.download_artefact(CHALLENGE, FILE_KIND)
    assert s.calls == [("swarm", CHALLENGE, FILE_KIND)]
