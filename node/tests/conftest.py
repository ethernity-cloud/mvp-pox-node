import os
import socket
import subprocess
import sys
import types
import uuid

import pytest

# config runs dependency_manager.check_dependencies() when imported, which
# pip-installs the agent's pinned packages; a test takes the environment as
# it is.
sys.modules.setdefault("dependency_manager", types.SimpleNamespace(check_dependencies=lambda: None))

# The agent's modules are imported by their names from node/, as etny-node.py imports them.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The programs no test starts: the node's docker, docker-compose, systemd and
# IPFS daemon belong to the operator of the machine the suite runs on.
GUARDED_PROGRAMS = ("docker", "docker-compose", "systemctl", "ipfs")
# The guarded programs a test's calls named, in the test item's stash.
STARTED_PROGRAMS = pytest.StashKey()


class RealProgramStarted(BaseException):
    """Raised by the guard (no_real_program) in place of a call that would
    start a program of GUARDED_PROGRAMS. It derives from BaseException, so
    the agent's `except Exception` clauses do not take it."""


def guarded_program(command):
    """The program of GUARDED_PROGRAMS that `command` starts, or None:
    the first element of an argument sequence, or the first word of a
    command text, by its file name, without its directory, in lower case
    and without an `.exe` ending."""
    if isinstance(command, (str, bytes, os.PathLike)):
        words = os.fsdecode(command).split()
        first = words[0] if words else ""
    else:
        try:
            first = os.fsdecode(list(command)[0])
        except (TypeError, IndexError):
            return None
    name = first.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name.endswith(".exe"):
        name = name[:-len(".exe")]
    return name if name in GUARDED_PROGRAMS else None


@pytest.fixture(autouse=True)
def no_real_program(request, monkeypatch):
    """While a test runs, subprocess.run, subprocess.Popen,
    subprocess.check_output, subprocess.call and os.system refuse a command
    that would start a program of GUARDED_PROGRAMS: the call raises
    RealProgramStarted, which names the program, and the test fails
    (pytest_runtest_call) even where the code under test takes the
    exception. The agent's runners (utils.run_ended_at, which
    run_subprocess_status and run_subprocess_bounded call, and Storage.
    restart_ipfs_service) call subprocess.Popen or subprocess.run, which are
    guarded. A test that
    sets its own stand-in for one of these calls, or for the agent's runner
    that makes it, inside the test replaces the guard for that call; a
    stand-in set before the fixture runs (at a module's import) is wrapped by
    the guard and refused like the call it stands for. The command is read
    from the first positional argument or the keyword `args` or `command`.
    Returns the list of the programs refused so far.

    What the guard does not see: a program started behind another one (bash
    -c, sh -c, sudo, env, timeout and any launcher), or by a command text
    whose first word is not the program (VAR=x docker ...); a program started
    with os.spawn*, os.exec* or os.posix_spawn, or by a child process; a call
    through a name bound before the fixture (from subprocess import run at a
    module's import); a call before the test's own fixtures run or after its
    teardown, by a thread that outlives it; a call in a fixture's teardown,
    which raises but fails no test where the code under test takes the
    exception, since the refusals are read at the end of the call phase
    (pytest_runtest_call); and the daemons' HTTP APIs, which
    no_real_connection refuses."""
    started = request.node.stash[STARTED_PROGRAMS] = []

    def guard(call):
        def guarded(*args, **kwargs):
            command = args[0] if args else kwargs.get("args", kwargs.get("command"))
            program = guarded_program(command)
            if program is not None:
                started.append(program)
                raise RealProgramStarted(f"the test would start the real {program} program")
            return call(*args, **kwargs)
        return guarded

    for name in ("run", "Popen", "check_output", "call"):
        monkeypatch.setattr(subprocess, name, guard(getattr(subprocess, name)))
    monkeypatch.setattr(os, "system", guard(os.system))
    return started


# The connections a test's calls tried to open, in the test item's stash.
OPENED_CONNECTIONS = pytest.StashKey()


class RealConnectionOpened(BaseException):
    """Raised by the guard (no_real_connection) in place of a socket's
    connect. It derives from BaseException, so the agent's `except
    Exception` clauses and requests' and urllib3's do not take it."""


@pytest.fixture(autouse=True)
def no_real_connection(request, monkeypatch):
    """While a test runs, every socket.socket's connect and connect_ex
    refuse their address, whatever it is (a loopback address and a socket
    of a local family among them): the call raises RealConnectionOpened,
    which names the address, and the test fails (pytest_runtest_call) even
    where the code under test takes the exception. A test that sets its own
    stand-in for a client (requests, web3, Kubo's API) makes no connection
    and is not refused. Returns the list of the addresses refused so far.

    What the guard does not see: a connection made before the test's own
    fixtures run (at the collection, an import, a module- or session-scoped
    fixture) or after its teardown, by a thread that outlives it; one made
    in a fixture's teardown, which raises but fails no test where the code
    takes the exception, since the refusals are read at the end of the call
    phase; one a
    child process opens (a program or a Python the test starts); one opened
    by C code that does not call socket.socket's methods (a C extension's
    own sockets); a datagram sent with sendto and no connect; a name
    resolution (socket.getaddrinfo, which the C library's resolver
    answers); and a listening socket (bind, listen, accept), which connects
    to nothing."""
    opened = request.node.stash[OPENED_CONNECTIONS] = []

    def guard(sock, address, *args, **kwargs):
        opened.append(repr(address)[:120])
        raise RealConnectionOpened(f"the test would open a connection to {address!r}")

    monkeypatch.setattr(socket.socket, "connect", guard)
    monkeypatch.setattr(socket.socket, "connect_ex", guard)
    return opened


@pytest.fixture(autouse=True)
def own_pin_caches(monkeypatch):
    """Each test that runs with utils loaded starts with no pin cache, no
    progress file and no holder of pins shared in the process
    (utils._shared_pin_caches, whose entries Storage._release_pin reads,
    utils._shared_caches and utils._pin_holders, which utils.pin_reasons
    reads with them), and leaves none to the tests after it."""
    utils = sys.modules.get("utils")
    if utils is not None:
        for name in ("_shared_pin_caches", "_shared_caches", "_pin_holders"):
            monkeypatch.setattr(utils, name, {})


@pytest.fixture(autouse=True)
def no_tree_hold_known(monkeypatch):
    """Each test that runs with utils loaded starts with a process that
    knows the holds of trees in Kubo and knows none (utils.
    _tree_holds_known), so that the end of a fetch asks Kubo nothing of
    them (a collection's pass lists them in Kubo all the same); a test of
    the holds sets the knowledge it needs."""
    utils = sys.modules.get("utils")
    if utils is not None:
        monkeypatch.setattr(utils, "_tree_holds_known", {"holds": []})


@pytest.fixture(autouse=True)
def own_store_root(monkeypatch, tmp_path_factory):
    """Each test that runs with store_access loaded has a file of the object
    store's root credential of its own (store_access.STORE_ROOT_FILE), which
    the process has not read (store_access._root), and a directory of the
    store's users' files of its own (store_access.RUN_DIRECTORY), under
    pytest's temporary folder and not there yet, the agent's uid 0
    (host_os.HostOs): no test reads or writes those of the machine."""
    store_access = sys.modules.get("store_access")
    if store_access is not None:
        from host_os import HostOs
        folder = os.path.join(str(tmp_path_factory.getbasetemp()), f"store-{uuid.uuid4().hex}")
        monkeypatch.setattr(store_access, "STORE_ROOT_FILE", os.path.join(folder, "etny", "store-root.json"))
        monkeypatch.setattr(store_access, "_root", None)
        monkeypatch.setattr(store_access, "RUN_DIRECTORY", os.path.join(folder, "run", "ecld-store"))
        monkeypatch.setattr(store_access, "os", HostOs())


@pytest.fixture(autouse=True)
def no_rpc_url_known(monkeypatch):
    """Each test that runs with config loaded starts with no network's RPC
    URL in the filter of the agent's logger (config.rpc_urls), which takes
    each one config.parse_networks was given out of every record, and leaves
    none to the tests after it."""
    config = sys.modules.get("config")
    if config is not None:
        monkeypatch.setattr(config.rpc_urls, "texts", {})
        monkeypatch.setattr(config.rpc_urls, "pattern", None)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """Fails a test whose calls named a program of GUARDED_PROGRAMS
    (no_real_program), naming the programs, or tried to open a connection
    (no_real_connection), naming the addresses."""
    try:
        return (yield)
    finally:
        started = item.stash.get(STARTED_PROGRAMS, [])
        opened = item.stash.get(OPENED_CONNECTIONS, [])
        if started:
            pytest.fail(f"the test would start the real {', '.join(sorted(set(started)))} program "
                        f"({len(started)} call(s)) with no stand-in set", pytrace=False)
        if opened:
            pytest.fail(f"the test would open a connection to {', '.join(sorted(set(opened)))} "
                        f"({len(opened)} call(s))", pytrace=False)
