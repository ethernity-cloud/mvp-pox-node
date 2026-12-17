"""The suite's guards. conftest.no_real_program: while a test runs, a call
that would start the real docker, docker-compose, systemctl or ipfs program
fails the test with an error that names the program, through
subprocess.run, Popen, check_output and call, os.system and the agent's
runners, the command given by position or by keyword, unless the test set a
stand-in for that call. conftest.no_real_connection: a socket's connect or
connect_ex to any address, a loopback one included, fails the test with an
error that names the address, through the socket itself and through
requests. What these tests show is the same on Windows and on POSIX; the
guard itself differs in one point: on Windows an asyncio event loop makes
its socket pair with socket.socket.connect (socket.socketpair), so under
the guard a test that makes an event loop fails on Windows and passes on
POSIX, where the pair is made with no connect."""
import logging
import os
import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest
import requests

import utils

CONFTEST = Path(__file__).with_name("conftest.py")
CALLS = [
    ("subprocess.run", lambda command: subprocess.run(command)),
    ("subprocess.Popen", lambda command: subprocess.Popen(command)),
    ("subprocess.check_output", lambda command: subprocess.check_output(command)),
    ("subprocess.call", lambda command: subprocess.call(command)),
    ("os.system", lambda command: os.system(" ".join(command))),
    ("utils.run_subprocess_status", lambda command: utils.run_subprocess_status(command, 5,
                                                                                 logging.getLogger("guard"))),
    ("utils.run_subprocess_bounded", lambda command: utils.run_subprocess_bounded(command, 5)),
    ("utils.run_ended_at", lambda command: utils.run_ended_at(command, 5, True)),
]
COMMANDS = [["docker", "ps"], ["/usr/local/bin/docker-compose", "up", "-d"], ["systemctl", "restart", "ipfs"],
            ["ipfs", "daemon"], ["C:\\Docker\\resources\\bin\\docker.exe", "ps"]]
PROGRAMS = ["docker", "docker-compose", "systemctl", "ipfs", "docker"]


@pytest.mark.parametrize("name, call", CALLS, ids=[name for name, _ in CALLS])
def test_a_call_that_would_start_a_guarded_program_raises_naming_it(no_real_program, name, call):
    for command, program in zip(COMMANDS, PROGRAMS):
        with pytest.raises(BaseException, match=f"the test would start the real {program} program"):
            call(command)
    assert no_real_program == PROGRAMS
    # The calls above are this test's own: the record is emptied so the test
    # itself passes.
    no_real_program.clear()


KEYWORD_CALLS = [
    ("subprocess.run", lambda command: subprocess.run(args=command)),
    ("subprocess.Popen", lambda command: subprocess.Popen(args=command)),
    ("subprocess.check_output", lambda command: subprocess.check_output(args=command)),
    ("subprocess.call", lambda command: subprocess.call(args=command)),
    ("os.system", lambda command: os.system(command=" ".join(command))),
]


@pytest.mark.parametrize("name, call", KEYWORD_CALLS, ids=[name for name, _ in KEYWORD_CALLS])
def test_a_command_given_by_keyword_is_guarded_as_one_given_by_position(no_real_program, name, call):
    for command, program in zip(COMMANDS, PROGRAMS):
        with pytest.raises(BaseException, match=f"the test would start the real {program} program"):
            call(command)
    assert no_real_program == PROGRAMS
    no_real_program.clear()


def connect(address):
    with socket.socket() as sock:
        sock.connect(address)


def connect_ex(address):
    with socket.socket() as sock:
        return sock.connect_ex(address)


CONNECTS = [
    ("socket.connect", connect),
    ("socket.connect_ex", connect_ex),
    ("socket.create_connection", lambda address: socket.create_connection(address, timeout=1)),
    ("requests.get", lambda address: requests.get(f"http://{address[0]}:{address[1]}/api/v0/version", timeout=1)),
]


@pytest.mark.parametrize("name, connect", CONNECTS, ids=[name for name, _ in CONNECTS])
def test_a_connection_to_any_address_raises_naming_it(no_real_connection, name, connect):
    for address in (("127.0.0.1", 5001), ("10.0.0.1", 443)):
        with pytest.raises(BaseException, match=re.escape(f"the test would open a connection to {address!r}")):
            connect(address)
    assert no_real_connection == [repr(("127.0.0.1", 5001)), repr(("10.0.0.1", 443))]
    # The connections above are this test's own: the record is emptied so
    # the test itself passes.
    no_real_connection.clear()


CHILD_CONNECTIONS = '''
import socket

import requests


def test_a_connection_the_code_takes_fails_the_test():
    try:
        requests.get("http://127.0.0.1:5001/api/v0/version", timeout=1)
    except BaseException:
        pass


def test_a_connect_that_raises_fails_the_test():
    socket.create_connection(("127.0.0.1", 9), timeout=1)


def test_a_stand_in_of_the_client_connects_nothing(monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: "stand-in")
    assert requests.get("http://127.0.0.1:5001/api/v0/version") == "stand-in"


def test_a_listening_socket_is_no_connection():
    with socket.socket() as listening:
        listening.bind(("127.0.0.1", 0))
        listening.listen()
'''


def test_a_session_under_the_guard_fails_each_test_that_opens_a_connection(tmp_path):
    """A pytest session of its own, in a Python process of its own, over a
    copy of the suite's conftest: the test whose connection the code takes
    fails, as does the one whose connect raises; the test with a stand-in of
    the client and the one that only listens pass."""
    (tmp_path / "conftest.py").write_text(CONFTEST.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "test_child.py").write_text(CHILD_CONNECTIONS, encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)],
                          cwd=tmp_path, capture_output=True, text=True, timeout=300)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "2 failed, 2 passed" in done.stdout, done.stdout
    assert "the test would open a connection to ('127.0.0.1', 5001) (1 call(s))" in done.stdout
    assert "the test would open a connection to ('127.0.0.1', 9) (1 call(s))" in done.stdout


CHILD_TESTS = '''
import subprocess


def test_a_call_the_code_takes_fails_the_test():
    try:
        subprocess.run(["docker", "ps"])
    except BaseException:
        pass


def test_a_call_that_raises_fails_the_test():
    subprocess.check_output(["/usr/bin/systemctl", "restart", "ipfs"])


def test_a_stand_in_replaces_the_guard(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: "stand-in")
    assert subprocess.run(["docker", "ps"]) == "stand-in"


def test_another_program_runs():
    import sys
    assert subprocess.run([sys.executable, "-c", "pass"]).returncode == 0
'''


def test_a_session_under_the_guard_fails_each_test_that_starts_a_guarded_program(tmp_path):
    """A pytest session of its own, in a Python process of its own, over a
    copy of the suite's conftest: the test whose docker call the code takes
    fails, as does the one whose systemctl call raises; the test with a
    stand-in and the test that runs Python pass."""
    (tmp_path / "conftest.py").write_text(CONFTEST.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "test_child.py").write_text(CHILD_TESTS, encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)],
                          cwd=tmp_path, capture_output=True, text=True, timeout=300)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "2 failed, 2 passed" in done.stdout, done.stdout
    assert "the test would start the real docker program (1 call(s)) with no stand-in set" in done.stdout
    assert "the test would start the real systemctl program (1 call(s)) with no stand-in set" in done.stdout
