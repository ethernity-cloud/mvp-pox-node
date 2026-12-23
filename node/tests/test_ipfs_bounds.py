"""Bounds and holds of the agent's calls to IPFS and to systemd, run on
stand-ins: Kubo's garbage collection (Storage.collect_garbage) is held off
while a hold of the process (utils.hold_collection) stands, a gateway
fetch's add and its pin among them, is asked after the pass over the holds
of trees has listed them in Kubo, and its answer is read for at most
COLLECTION_SECONDS in all; the construction's version check waits for
upgrade_lock at most IPFS_RESTART_LOCK_WAIT_SECONDS and runs its systemctl
commands within IPFS_RESTART_COMMAND_SECONDS; an empty gateway URL is no
gateway; utils._holds reads a link and a FIFO as no entry of either kind;
the cleanup pass connects a Storage marked not connected once, asking no
restart. No program is run and no connection opened. The same on Windows
and on POSIX, but for the two link cases, which run where the platform
makes a symbolic link."""
import logging
import os
import stat
import threading
import time
from types import SimpleNamespace

import pytest

import utils
from utils import DIRECTORY_KIND, FILE_KIND, Storage

LOGGER = logging.getLogger("ipfs-bounds")
CID = "bafkreiaonihv3zanotpc7lkt23ldjkwf2kppjq4muogrvpaagiawabjb2m"


class Collection:
    """repo/gc's streamed answer: its lines once `ends` is set, or none
    until it is closed, after which the read raises as a closed connection
    does."""

    def __init__(self, ends):
        self.ends = ends
        self.closed = threading.Event()

    def iter_lines(self):
        if self.ends:
            yield b'{"Key":"x"}'
            return
        self.closed.wait(10)
        raise ConnectionError("the response was closed")

    def close(self):
        self.closed.set()


def collecting_storage(ends=True):
    """(Storage, asked): a connected Storage whose Kubo answers repo/gc
    with a Collection; each call's command and keywords go to `asked`."""
    asked = []
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.api_up = True
    answer = Collection(ends)

    def api_call(command, **kwargs):
        asked.append((command, kwargs))
        return answer

    s._api_call = api_call
    return s, asked, answer


def test_a_collection_is_streamed_and_read_to_its_end():
    s, asked, answer = collecting_storage()
    assert s.collect_garbage() is True
    # The pass over the holds of trees lists them in Kubo first
    # (test_tree_holds).
    assert [command for command, _ in asked] == ["files/mkdir", "files/ls", "repo/gc"]
    assert asked[-1] == ("repo/gc", {"stream": True}) and answer.closed.is_set()


def test_a_collection_is_held_off_while_a_hold_stands_and_runs_once_it_ends():
    s, asked, _ = collecting_storage()
    with utils.hold_collection():
        with utils.hold_collection():
            assert utils.collection_held()
            assert s.collect_garbage() is False
        assert s.collect_garbage() is False
    assert asked == [] and not utils.collection_held()
    assert s.collect_garbage() is True and [command for command, _ in asked] == ["files/mkdir", "files/ls", "repo/gc"]


def test_a_collection_whose_answer_does_not_end_is_closed_at_its_bound_in_all(monkeypatch):
    s, asked, answer = collecting_storage(ends=False)
    monkeypatch.setattr(Storage, "COLLECTION_SECONDS", 0.05)
    started = time.monotonic()
    assert s.collect_garbage() is False
    assert answer.closed.is_set() and time.monotonic() - started < 5


def test_a_collection_with_no_kubo_connected_asks_nothing():
    s, asked, _ = collecting_storage()
    s.api_up = False
    assert s.collect_garbage() is False and asked == []


def test_a_gateway_fetchs_add_and_pin_stand_in_one_hold_of_the_collection(tmp_path):
    held = []
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.api_up = True
    s.cache = SimpleNamespace(add=lambda cid: held.append(("record", utils.collection_held())))
    s.add_path = lambda path: held.append(("add", utils.collection_held())) or CID
    s.pin_add = lambda cid, timeout=None: held.append(("pin", utils.collection_held())) or True
    s._post_download_processing(CID, str(tmp_path / CID))
    assert held == [("record", False), ("add", True), ("pin", True)] and not utils.collection_held()


def test_the_restarts_collection_is_held_off_as_the_cleanups(monkeypatch):
    s, asked, _ = collecting_storage()
    monkeypatch.setattr(utils, "_ipfs_last_restart", [float("-inf")])
    monkeypatch.setattr(utils, "_ipfs_restart_ended", [False])
    monkeypatch.setattr(utils.subprocess, "run", lambda command, **kwargs: None)
    s.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    s.connect = lambda attempts=3, restart=True: True
    s.drain_pending_pins = lambda: asked.append(("drain", {}))
    with utils.hold_collection():
        s.restart_ipfs_service()
    assert [call for call in asked if call[0] != "config"] == [("drain", {})]


def test_the_version_check_waits_for_another_handles_check_at_most_its_bound(monkeypatch):
    waits = []

    class Held:
        def acquire(self, timeout=-1):
            waits.append(timeout)
            return False

        def release(self):
            raise AssertionError("a lock that was not taken is not released")

    monkeypatch.setattr(utils, "upgrade_lock", Held())
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.get_version = lambda: pytest.fail("no version is asked without the lock")
    s._check_and_upgrade_ipfs_version()
    assert waits == [utils.IPFS_RESTART_LOCK_WAIT_SECONDS]


def test_the_constructions_systemctl_commands_are_bounded(monkeypatch):
    ran = []
    monkeypatch.setattr(utils, "run_subprocess_bounded",
                        lambda args, timeout: ran.append((list(args), timeout)) or (None, ""))
    monkeypatch.setattr(utils.time, "sleep", lambda seconds: None)
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.kubo_version = "0.43.1"
    s.client_connect_url = "/ip4/10.0.0.2/tcp/5001/http"
    # An outdated remote daemon: the local one is started, and answers the
    # required version, so no upgrade runs.
    versions = ["0.20.0", "0.43.1"]
    s.get_version = lambda: versions.pop(0)
    s._perform_ipfs_upgrade = lambda: pytest.fail("no upgrade runs here")
    s._check_and_upgrade_ipfs_version()
    assert ran == [(["systemctl", "start", "ipfs"], utils.IPFS_RESTART_COMMAND_SECONDS)]


@pytest.mark.parametrize("url, gateway", [("", None), ("/", None), ("https://gw.example/", "https://gw.example")],
                         ids=["empty", "a slash alone", "a URL"])
def test_an_empty_gateway_url_is_no_gateway(monkeypatch, url, gateway):
    for step in ("_setup_session_and_executor", "_check_and_upgrade_ipfs_version",
                 "_detect_and_handle_version_change", "_connect_and_configure"):
        monkeypatch.setattr(Storage, step, lambda self: None)
    s = Storage([], 30, "/ip4/127.0.0.1/tcp/5001/http", url, None, None, LOGGER, "target", "", "0.43.1",
                "bloxberg_testnet")
    assert s.gateway == gateway


def test_the_rounds_connect_tries_once_and_asks_no_restart(monkeypatch):
    """Storage.connect itself, as a replication round and the cleanup call
    it: one try of `id`, and no restart of the local daemon."""
    asked, restarts = [], []
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    s.restart_ipfs_service = lambda: restarts.append("restart")

    def api_call(command, **kwargs):
        asked.append(command)
        raise ConnectionError("Connection refused")

    s._api_call = api_call
    monkeypatch.setattr(time, "sleep", lambda seconds: pytest.fail("one try sleeps nowhere"))
    assert s.connect(attempts=1, restart=False) is False
    assert asked == ["id"] and restarts == []


def symlink_or_skip(target, link):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"no symbolic link is made here ({e})")


@pytest.mark.parametrize("kind", ["a file", "a directory"])
def test_holds_reads_a_link_as_no_entry_of_either_kind(tmp_path, kind):
    target = tmp_path / "target"
    if kind == "a file":
        target.write_bytes(b"x")
    else:
        target.mkdir()
    symlink_or_skip(str(target), str(tmp_path / "link"))
    assert not utils._holds(str(tmp_path / "link"), FILE_KIND)
    assert not utils._holds(str(tmp_path / "link"), DIRECTORY_KIND)


def test_holds_reads_a_fifo_as_no_entry_of_either_kind(tmp_path, monkeypatch):
    path = tmp_path / "fifo"
    path.write_bytes(b"read as a FIFO")
    lstat = os.lstat
    monkeypatch.setattr(utils.os, "lstat", lambda p, *args, **kwargs: os.stat_result(
        (stat.S_IFIFO | 0o644,) + tuple(lstat(p))[1:]) if os.fspath(p) == str(path) else lstat(p))
    assert not utils._holds(str(path), FILE_KIND) and not utils._holds(str(path), DIRECTORY_KIND)
    monkeypatch.undo()
    assert utils._holds(str(path), FILE_KIND) and not utils._holds(str(path), DIRECTORY_KIND)
