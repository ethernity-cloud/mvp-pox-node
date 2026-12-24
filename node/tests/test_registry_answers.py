"""The wait for the docker registry's answer before the first pull of an
image tree (etny-node.py registry_answers; REGISTRY_ASK_SECONDS,
REGISTRY_ASK_INTERVAL_SECONDS): True once `GET /v2/` is answered with status
200; a connection refused, reset, closed or not answered within its limit,
or another status, is asked again; False at the wait's bound, at most one
request's limit after it; no proxy setting of the environment is read.

Driven on the real clock against listeners on 127.0.0.1 that the tests make
themselves, each on a free port: one that takes each connection and resets
it (SO_LINGER 0; on docker 27.3.1 a connection to a container's published
port before the process in it listens is reset) and then answers 200, one
that takes connections and never answers, one that answers 503, and a port
nothing listens on. The suite's guard (conftest.no_real_connection) refuses
every connection but those to the tests' own listeners (`loopback`). On
Windows a connect to a port nothing listens on is refused only after the
system's own tries (about 2 s), which the request's limit ends: there the
refusing port's test is passed by one connect that the system's tries carry
to the listener, and the request made again after a refusal is shown on
POSIX alone; the rest is the same on Windows and on POSIX."""
import importlib.util
import socket
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

NODE = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def loopback(monkeypatch):
    """The set of ports on 127.0.0.1 a test may connect to (its own
    listeners); every other connection goes to the suite's guard
    (conftest.no_real_connection), which refuses it."""
    ports = set()
    guard = socket.socket.connect
    real = socket.socket.__mro__[1].connect

    def connect(sock, address, *args):
        if isinstance(address, tuple) and address[:1] == ("127.0.0.1",) and address[1] in ports:
            return real(sock, address)
        return guard(sock, address, *args)

    monkeypatch.setattr(socket.socket, "connect", connect)
    return ports


def free_port():
    """A port of 127.0.0.1 no socket listens on at the time of the call."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def reset(connection):
    """Closes `connection` with a reset (SO_LINGER on, 0 s)."""
    linger = struct.pack("HH" if sys.platform == "win32" else "ii", 1, 0)
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
    connection.close()


def answer(status):
    """Reads a request's line and headers from a connection, answers it with
    `status` and closes it."""
    def answered(connection):
        connection.settimeout(5)
        request = b""
        while b"\r\n\r\n" not in request:
            piece = connection.recv(4096)
            if not piece:
                break
            request += piece
        connection.sendall(f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: 2\r\n"
                           f"Connection: close\r\n\r\n{{}}".encode())
        connection.close()
    return answered


class Listener:
    """A listener on 127.0.0.1 at a free port, served by a thread, which
    `loopback` lets the test reach: from `listen_at` seconds after it is
    made (0: at once; before then nothing listens) it takes each
    connection; until `late_at` seconds after it is made it does `early`
    with each, after it `late`, where "hold" keeps the connection open in
    `held` and answers nothing. `taken` counts the connections taken."""

    def __init__(self, loopback, early, late=None, late_at=0.0, listen_at=0.0):
        self.port = free_port()
        loopback.add(self.port)
        self.early, self.late = early, late or early
        self.made = time.monotonic()
        self.late_at, self.listen_at = late_at, listen_at
        self.taken = 0
        self.held = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        if self.stop.wait(max(0.0, self.made + self.listen_at - time.monotonic())):
            return
        with socket.socket() as server:
            server.bind(("127.0.0.1", self.port))
            server.listen(16)
            server.settimeout(0.02)
            while not self.stop.is_set():
                try:
                    connection, _ = server.accept()
                except OSError:
                    continue
                self.taken += 1
                action = self.late if time.monotonic() - self.made >= self.late_at else self.early
                if action == "hold":
                    self.held.append(connection)
                else:
                    action(connection)

    def close(self):
        self.stop.set()
        self.thread.join(5)
        for connection in self.held:
            connection.close()


def test_a_registry_that_resets_connections_and_then_answers_200_is_waited_for(agent, loopback):
    listener = Listener(loopback, reset, answer(200), late_at=0.7)
    try:
        begun = time.monotonic()
        assert agent.registry_answers("127.0.0.1", listener.port, 10) is True
        answered = time.monotonic()
        # late_at counts from the listener's making, which comes before `begun`.
        assert answered - listener.made >= 0.7 and answered - begun < 0.7 + 1.0
        assert listener.taken >= 3
    finally:
        listener.close()


def test_a_port_that_refuses_until_the_registry_listens_is_waited_for(agent, loopback):
    listener = Listener(loopback, answer(200), listen_at=0.7)
    try:
        begun = time.monotonic()
        assert agent.registry_answers("127.0.0.1", listener.port, 10) is True
        answered = time.monotonic()
        # listen_at counts from the listener's making, which comes before
        # `begun`.
        assert answered - listener.made >= 0.7 and answered - begun < 0.7 + agent.REGISTRY_ASK_SECONDS + 0.5
    finally:
        listener.close()


@pytest.mark.parametrize("kind", ["takes connections and never answers", "answers 503", "nothing listens"])
def test_a_registry_that_gives_no_200_ends_the_wait_at_its_bound(agent, loopback, kind):
    bound = 0.6
    if kind == "takes connections and never answers":
        listener = Listener(loopback, "hold")
    elif kind == "answers 503":
        listener = Listener(loopback, answer(503))
    else:
        listener = Listener(loopback, answer(200), listen_at=60)
    try:
        begun = time.monotonic()
        assert agent.registry_answers("127.0.0.1", listener.port, bound) is False
        took = time.monotonic() - begun
        assert bound <= took < bound + 0.5 and took < bound + agent.REGISTRY_ASK_SECONDS
        if kind == "answers 503":
            assert listener.taken >= 2
    finally:
        listener.close()


def test_the_wait_reads_no_proxy_setting(agent, loopback, monkeypatch):
    """A proxy the environment names is not asked: the suite's guard
    refuses any connection to it, and the wait reaches the listener."""
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://192.0.2.1:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    listener = Listener(loopback, answer(200))
    try:
        assert agent.registry_answers("127.0.0.1", listener.port, 5) is True
        assert listener.taken == 1
    finally:
        listener.close()
