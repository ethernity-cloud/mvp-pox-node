"""Storage.restart_ipfs_service and Storage.connect: no thread waits without
end on the restart of the IPFS service. The lock that serializes the
restarts (utils._ipfs_restart_lock) is a stand-in that reports a thread
asking for the lock it holds (it raises, where the agent's
threading.Lock waits for good), reports a call of Kubo's API made while the
lock is held, records the bound of each wait and never waits: a wait that
another thread's restart would outlast is answered at once as a wait that
ran out. Kubo answers no call (every API call raises a connection error),
and no program is started: subprocess.run is a stand-in that records the
command and its time-out. Two sequences of a restart beside the
connection's calls, and download()'s connect(), each end, with the lock
free, no API call under it and the restart's own reconnect asking no
restart. The cooldown is read from time.monotonic() alone; after a command
ended at its bound, the next restart reads the unit's ActiveState first;
the drain and the collection follow a restart this call made, not a
reconnect within the cooldown. The same on Windows and on POSIX."""
import logging
import math
import subprocess
import threading
import time

import pytest
import requests

import utils
from utils import Storage


class HeldByItsOwnThread(BaseException):
    """A thread asked for the lock it holds: a threading.Lock waits for
    good there. A BaseException, so the agent's `except Exception` clauses
    do not take it."""


class WaitWithoutBound(BaseException):
    """A thread asked, with no time-out, for a lock another thread holds:
    a threading.Lock waits there until that thread releases it."""


class ReportingLock:
    """_ipfs_restart_lock's stand-in. `owner` is the thread that holds it;
    `waits` the time-out of each acquire; with `held_elsewhere` every
    acquire with a time-out answers False, as where another thread's
    restart holds the lock for the whole wait, and an acquire with none
    raises WaitWithoutBound."""

    def __init__(self, held_elsewhere=False):
        self.owner = None
        self.waits = []
        self.held_elsewhere = held_elsewhere

    def acquire(self, blocking=True, timeout=-1):
        if self.owner == threading.get_ident():
            raise HeldByItsOwnThread()
        self.waits.append(timeout)
        if self.held_elsewhere:
            if blocking and timeout < 0:
                raise WaitWithoutBound()
            return False
        self.owner = threading.get_ident()
        return True

    def release(self):
        self.owner = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()


def restarting_storage(monkeypatch, stamp, command_error=None, held_elsewhere=False):
    """(Storage, lock, record): a Storage of a local daemon whose Kubo
    answers no call, the lock stand-in in place of _ipfs_restart_lock and
    the last restart stamped at `stamp`. `record` holds the API calls
    (`api`), those made while the lock was held (`under_lock`), the
    commands and their time-outs (`programs`), the drains and collections
    (`after`). subprocess.run raises `command_error` where given."""
    lock = ReportingLock(held_elsewhere)
    record = {"api": [], "under_lock": [], "programs": [], "after": []}
    monkeypatch.setattr(utils, "_ipfs_restart_lock", lock)
    monkeypatch.setattr(utils, "_ipfs_last_restart", [stamp])
    monkeypatch.setattr(utils, "_ipfs_restart_ended", [False])
    monkeypatch.setattr(time, "sleep", lambda seconds: None)

    def run(command, **kwargs):
        record["programs"].append((list(command), kwargs.get("timeout")))
        if command_error is not None:
            raise command_error

    monkeypatch.setattr(utils.subprocess, "run", run)
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("ipfs-restart")
    s.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    s.api_up = True

    def api_call(command, **kwargs):
        record["api"].append(command)
        if lock.owner is not None:
            record["under_lock"].append(command)
        raise requests.exceptions.ConnectionError("Connection refused")

    s._api_call = api_call
    s.drain_pending_pins = lambda: record["after"].append("drain")
    s.collect_garbage = lambda: record["after"].append("collect")
    return s, lock, record


SEQUENCES = {
    "a fetch's restart, no restart before, the daemon down after it": (-math.inf, lambda s: s.restart_ipfs_service()),
    "another thread's connect(1) while a restart was stamped a moment ago": (None, lambda s: s.connect(1)),
    "download()'s connect(), no restart before": (-math.inf, lambda s: s.connect()),
}


@pytest.mark.parametrize("sequence", list(SEQUENCES))
def test_each_road_into_the_restart_ends_with_the_lock_free_and_no_api_call_under_it(monkeypatch, sequence):
    stamp, call = SEQUENCES[sequence]
    s, lock, record = restarting_storage(monkeypatch, time.monotonic() if stamp is None else stamp)
    call(s)
    assert lock.owner is None
    assert record["under_lock"] == []
    # The restart's own reconnect asks no restart: at most one command, and
    # none within the cooldown.
    assert record["programs"] == ([] if stamp is None else
                                  [(["systemctl", "restart", "ipfs"], utils.IPFS_RESTART_COMMAND_SECONDS)])
    assert record["after"] == []
    assert s.api_up is False


def test_a_connect_from_inside_the_restart_asks_no_restart(monkeypatch):
    s, lock, record = restarting_storage(monkeypatch, -math.inf)
    asked = []
    real = Storage.restart_ipfs_service

    def counting(storage):
        asked.append("restart")
        return real(storage)

    s.restart_ipfs_service = lambda: counting(s)
    s.connect(3)
    # Three attempts of connect, each failing: one restart command, two
    # restarts within the cooldown, each reconnecting without a restart.
    assert asked == ["restart"] * 3
    assert [command for command, _ in record["programs"]] == [["systemctl", "restart", "ipfs"]]
    assert record["under_lock"] == [] and lock.owner is None


def test_a_thread_waits_for_the_lock_at_most_its_bound_and_then_goes_on_as_after_a_restart_that_did_not_bring_the_daemon_back(
        monkeypatch):
    s, lock, record = restarting_storage(monkeypatch, -math.inf, held_elsewhere=True)
    s.restart_ipfs_service()
    assert lock.waits == [utils.IPFS_RESTART_LOCK_WAIT_SECONDS]
    assert record["programs"] == [] and record["api"] == [] and record["after"] == []
    assert s.api_up is False


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired(["systemctl", "restart", "ipfs"], 180),
                                   subprocess.CalledProcessError(1, ["systemctl", "restart", "ipfs"], b"", b"failed")],
                         ids=["a command that runs past its bound", "a command that fails"])
def test_a_restart_command_that_runs_past_its_bound_or_fails_releases_the_lock_and_asks_nothing_more(
        monkeypatch, error):
    s, lock, record = restarting_storage(monkeypatch, -math.inf, command_error=error)
    s.restart_ipfs_service()
    assert record["programs"] == [(["systemctl", "restart", "ipfs"], utils.IPFS_RESTART_COMMAND_SECONDS)]
    assert lock.owner is None and record["api"] == [] and record["after"] == []


def test_the_bounds_of_the_restart():
    # The command's bound is systemd's default bound of a stop and of a
    # start, 90 s each; the wait for the lock is that and 10 s.
    assert utils.IPFS_RESTART_COMMAND_SECONDS == 90 + 90
    assert utils.IPFS_RESTART_LOCK_WAIT_SECONDS == utils.IPFS_RESTART_COMMAND_SECONDS + 10


def answering(s, lock, record):
    """Kubo answers every call of `s`: id, and swarm/peering/ls with no
    peer."""

    def api_call(command, **kwargs):
        record["api"].append(command)
        if lock.owner is not None:
            record["under_lock"].append(command)
        return {"Peers": []} if command == "swarm/peering/ls" else {}

    s._api_call = api_call
    s.ipfs_swarm = ""


def test_a_restart_that_brings_the_daemon_back_drains_the_pending_pins_and_collects(monkeypatch):
    s, lock, record = restarting_storage(monkeypatch, -math.inf)
    answering(s, lock, record)
    s.restart_ipfs_service()
    assert record["api"] == ["id", "swarm/peering/ls", "config", "config"] and record["under_lock"] == []
    assert record["after"] == ["drain", "collect"] and s.api_up is True


def test_a_reconnect_within_the_cooldown_that_answers_drains_and_collects_nothing(monkeypatch):
    s, lock, record = restarting_storage(monkeypatch, time.monotonic())
    answering(s, lock, record)
    s.restart_ipfs_service()
    assert record["programs"] == [] and record["api"] == ["id", "swarm/peering/ls"]
    assert record["after"] == [] and s.api_up is True


def test_the_stamp_is_the_monotonic_time_at_which_the_command_ended_and_a_wall_clock_set_back_moves_nothing(
        monkeypatch):
    clock = [5000.0]
    monkeypatch.setattr(utils.time, "monotonic", lambda: clock[0])
    s, lock, record = restarting_storage(monkeypatch, -math.inf)

    def run(command, **kwargs):
        record["programs"].append((list(command), kwargs.get("timeout")))
        clock[0] += 42.0

    monkeypatch.setattr(utils.subprocess, "run", run)
    # The wall clock stands an hour back; the decision reads no wall clock.
    monkeypatch.setattr(utils.time, "time", lambda: 1_700_000_000.0 - 3600)
    s.restart_ipfs_service()
    assert utils._ipfs_last_restart == [5042.0]
    clock[0] += utils.IPFS_RESTART_COOLDOWN - 1
    s.restart_ipfs_service()
    assert len(record["programs"]) == 1
    clock[0] += 1
    s.restart_ipfs_service()
    assert len(record["programs"]) == 2


@pytest.mark.parametrize("state, commands", [
    ("activating", []), ("deactivating", []), ("reloading", []), (None, []),
    ("active", [["systemctl", "restart", "ipfs"]]), ("failed", [["systemctl", "restart", "ipfs"]])],
    ids=["activating", "deactivating", "reloading", "not read", "active", "failed"])
def test_after_a_command_ended_at_its_bound_the_next_restart_reads_the_units_state_first(monkeypatch, state,
                                                                                         commands):
    s, lock, record = restarting_storage(monkeypatch, -math.inf,
                                         command_error=subprocess.TimeoutExpired(["systemctl"], 180))
    s.restart_ipfs_service()
    assert utils._ipfs_restart_ended == [True]
    utils._ipfs_last_restart[0] = -math.inf
    shown = []

    def run(command, **kwargs):
        record["programs"].append((list(command), kwargs.get("timeout")))

    def bounded(command, timeout):
        assert command[:2] == ["systemctl", "show"]
        shown.append((list(command), timeout))
        return (0 if state else 1), (state or "") + "\n"

    monkeypatch.setattr(utils.subprocess, "run", run)
    monkeypatch.setattr(utils, "run_subprocess_bounded", bounded)
    s.restart_ipfs_service()
    assert shown == [(["systemctl", "show", "-p", "ActiveState", "--value", "ipfs"], utils.IPFS_UNIT_STATE_SECONDS)]
    assert [command for command, _ in record["programs"][1:]] == commands
    assert utils._ipfs_restart_ended == ([True] if not commands else [False])
    assert lock.owner is None and record["under_lock"] == []


def test_the_probe_of_the_daemon_asks_version_within_its_bound_over_the_storages_session():
    asked = []
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("ipfs-restart")
    s.api_base = "http://127.0.0.1:5001"

    class Session:
        def post(self, url, timeout=None):
            asked.append((url, timeout))
            raise requests.exceptions.ReadTimeout("Read timed out")

    s.session = Session()
    assert s.daemon_answers() is False
    assert asked == [("http://127.0.0.1:5001/api/v0/version", Storage.IPFS_PROBE_SECONDS)]
