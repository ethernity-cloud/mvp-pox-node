"""The daemon is restarted where it does not answer its probe. Kubo's API is
a stand-in for the HTTP sessions (the Storage's session and the session of
each `get`, requests.Session()), so the agent's own _api_call reads each
answer. Where the daemon answered and its answer is no whole archive of the
kind asked (200 with no body byte; 200 with an archive cut inside a member;
500 with Kubo's JSON error), the fetch of that attempt failed as a broken
answer (utils.BrokenAnswer): no restart of the IPFS service, no drain of the
pending pins and no collection (their stand-ins record none),
nothing left at the destination or beside it, and the gateway is asked once
for that attempt; so is a read of the body that breaks or times out after
the response began, whose response is closed before the staging directory
is removed. Kubo is asked one `get`, the plain one. A connection error or a
time-out of the get, or of the read of an error status's text, closes the
get's session and then probes the daemon (`version`): where the probe is
not answered, the daemon is restarted; where it is, the get's failure is a
broken answer, and a get that timed out is not asked of Kubo again in the
call (the gateway is, at each attempt). A ValueError of tarfile and a
MemoryError raised inside the reading of an archive are broken answers. A
pin the fetch made after Kubo answered that the CID was not pinned is
removed after its last attempt; a pin that stood, one whose state pin/ls
did not answer and one the pin cache names are left. The same on Windows
and on POSIX."""
import io
import json
import logging
import os
import socket
import tarfile

import pytest
import requests
import urllib3

import utils
from tar_answers import CID, LOGGER, Response, archive, assert_nothing_left, place, unpack
from utils import BrokenAnswer, DIRECTORY_KIND, FILE_KIND, Storage

TREE = archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"layer")).getvalue()


class Answer:
    """A streamed answer of Kubo's API: status `status`, body `body`."""

    def __init__(self, status, body):
        self.status_code = status
        self.ok = status < 400
        self.body = body
        self.raw = io.BytesIO(body)
        self.raw.decode_content = False
        self.headers = {"Trailer": "X-Stream-Error"}

    @property
    def text(self):
        return self.body.decode()

    def json(self):
        return json.loads(self.body)

    def iter_content(self, chunk_size):
        return iter(lambda: self.raw.read(chunk_size), b"")

    def close(self):
        pass


class Session:
    """Kubo's HTTP API, the Storage's session and the session of each `get`
    alike: `get` answers `answer` (an Answer) or raises it (an exception),
    or, for a list, its answers in turn; `version`, the probe, answers 200
    where `probe`, and raises a connection error otherwise. The command of
    each call is appended to `asked`, and "close" for each close of the
    session."""

    def __init__(self, answer, probe=True):
        self.answer = answer
        self.probe = probe
        self.asked = []

    def post(self, url, **kwargs):
        command = url.rsplit("/api/v0/", 1)[1]
        self.asked.append(command)
        if command == "version":
            if not self.probe:
                raise requests.exceptions.ConnectionError("Connection refused")
            return Answer(200, b'{"Version":"0.43.1"}')
        answer = self.answer.pop(0) if isinstance(self.answer, list) else self.answer
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def close(self):
        self.asked.append("close")


def storage_on(monkeypatch, base, answer, gateway=None, probe=True):
    """(Storage, calls): a connected Storage on `base` with a local daemon,
    whose Kubo pins every CID and answers `get` with `answer` and its probe
    as `probe` says (Session; requests.Session() made by the Storage is that
    stand-in), and whose gateway answers every URL with the body `gateway`,
    or 404 where it is None. Restarts of the IPFS service, drains of the
    pending pins, collections, gateway asks, adds and pins after a gateway
    fetch are appended to calls."""
    calls = []
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.target = str(base)
    s.gateway = "https://gw.example"
    s.connected = True
    s.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    s.api_base = "http://127.0.0.1:5001"
    s.ipfs_timeout = 30
    s.session = Session(answer, probe)
    monkeypatch.setattr(utils.requests, "Session", lambda: s.session)

    class Cache:
        def contains(self, cid):
            return False

        def add(self, cid):
            calls.append("cache.add")

    s.cache = Cache()
    s.pin_state = lambda cid: True
    s.restart_ipfs_service = lambda: calls.append("restart")
    s.drain_pending_pins = lambda: calls.append("drain")
    s.collect_garbage = lambda: calls.append("collect")
    s.add_path = lambda path: calls.append("add_path") or CID
    s.pin_add = lambda cid, timeout=None: calls.append("pin_add") or True

    def http_request(method, url, **kwargs):
        calls.append(f"gateway {url.rsplit('/', 1)[-1]}")
        if gateway is None:
            raise requests.exceptions.HTTPError("404 Client Error: Not Found")
        return Response(gateway)

    s._http_request_with_retry = http_request
    return s, calls


def cut_inside_a_member():
    """A file's answer whose header states 10 bytes and which holds 4 of
    them, with no end-of-archive block."""
    info = tarfile.TarInfo(CID)
    info.pax_headers = {"mtime": "1764700000.5"}
    info.size = 10
    return info.tobuf(tarfile.PAX_FORMAT) + b"XXXX"


TEXT = b"Error: archive/tar: write too long\n"


def whole_members_followed_by_text():
    """TREE's members, whole, followed directly by TEXT where the
    end-of-archive block belongs."""
    last = tarfile.open(fileobj=io.BytesIO(TREE)).getmembers()[-1]
    return TREE[:last.offset_data + -(-last.size // tarfile.BLOCKSIZE) * tarfile.BLOCKSIZE] + TEXT


JSON_ERROR = b'{"Message":"unknown node type","Code":0,"Type":"error"}\n'
BROKEN = {
    "200 with no body byte": (lambda: Answer(200, b""), DIRECTORY_KIND),
    "200 with an archive cut inside a member": (lambda: Answer(200, cut_inside_a_member()), FILE_KIND),
    "200 with whole members followed by other bytes": (lambda: Answer(200, whole_members_followed_by_text()),
                                                       DIRECTORY_KIND),
    "500 with Kubo's JSON error": (lambda: Answer(500, JSON_ERROR), DIRECTORY_KIND),
}


@pytest.mark.parametrize("case", list(BROKEN))
def test_an_answer_kubo_gave_that_is_no_whole_archive_is_a_failed_attempt_and_the_gateway_is_asked_once(
        tmp_path, monkeypatch, case):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    answer, kind = BROKEN[case]
    s, calls = storage_on(monkeypatch, destination.parent, answer())
    assert s.download_many([CID], kind, attempts=1) is False
    assert s.session.asked == ["get", "close"]
    # The gateway answers 404: no restart, no drain, no collection.
    assert calls == [f"gateway {CID}?format=tar"]
    assert_nothing_left(destination, sentinel, outside, before)


def test_kubos_error_status_is_a_broken_answer_quoting_its_error(tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    s, calls = storage_on(monkeypatch, destination.parent, Answer(500, JSON_ERROR))
    with pytest.raises(BrokenAnswer, match="unknown node type"):
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND)
    assert calls == []


class ErrorTextUnread(Answer):
    """An error status whose text is not read: requests raises its
    ConnectionError for urllib3's ReadTimeoutError while it reads the
    body."""

    @property
    def text(self):
        raise requests.exceptions.ConnectionError("Read timed out.")


NO_ANSWER = {
    "a connection error": lambda: requests.exceptions.ConnectionError("Connection refused"),
    "a timeout of the connection": lambda: requests.exceptions.ConnectTimeout("Connection timed out"),
    "a timeout before a response": lambda: requests.exceptions.ReadTimeout("Read timed out"),
    "an error status whose text is not read": lambda: ErrorTextUnread(500, b""),
}


@pytest.mark.parametrize("case", list(NO_ANSWER))
def test_a_get_without_an_answer_and_a_daemon_that_does_not_answer_its_probe_restart_it_and_the_gateway_is_asked(
        tmp_path, monkeypatch, case):
    destination, sentinel, outside = place(tmp_path)
    s, calls = storage_on(monkeypatch, destination.parent, NO_ANSWER[case](), gateway=TREE, probe=False)
    s.download(CID, DIRECTORY_KIND)
    # The get's connection is closed before the probe.
    assert s.session.asked == ["get", "close", "version"]
    assert calls[:2] == ["restart", f"gateway {CID}?format=tar"]
    assert os.path.isdir(destination / "docker")


@pytest.mark.parametrize("case", list(NO_ANSWER))
def test_a_get_without_an_answer_while_the_daemon_answers_its_probe_is_a_broken_answer(
        tmp_path, monkeypatch, case):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, calls = storage_on(monkeypatch, destination.parent, NO_ANSWER[case]())
    timed_out = set()
    with pytest.raises(BrokenAnswer, match="the daemon answers its probe"):
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND, timed_out=timed_out)
    assert s.session.asked == ["get", "close", "version"] and calls == []
    # Only a get that timed out after it was sent is named for the order; a
    # time-out of the connection, in which no get reached Kubo, is not.
    assert timed_out == ({CID} if case == "a timeout before a response" else set())
    assert_nothing_left(destination, sentinel, outside, before)


def test_a_get_that_timed_out_while_the_daemon_answered_is_not_asked_of_kubo_again_in_the_call(
        tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    s, calls = storage_on(monkeypatch, destination.parent, requests.exceptions.ReadTimeout("Read timed out"))
    assert s.download_many([CID], DIRECTORY_KIND, attempts=3, delay=0) is False
    # Kubo's get once and the gateway once; the fetch ends there, with no
    # second or third attempt.
    assert s.session.asked == ["get", "close", "version"]
    assert calls == [f"gateway {CID}?format=tar"]
    s, calls = storage_on(monkeypatch, destination.parent, requests.exceptions.ReadTimeout("Read timed out"))
    s.gateway = None
    assert s.download_many([CID], DIRECTORY_KIND, attempts=3, delay=0) is False
    assert s.session.asked == ["get", "close", "version"] and calls == []


def test_a_get_that_failed_otherwise_is_asked_of_kubo_again_at_the_next_attempt(tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    s, calls = storage_on(monkeypatch, destination.parent,
                          [requests.exceptions.ConnectionError("Connection reset"), Answer(200, TREE)])
    assert s.download_many([CID], DIRECTORY_KIND, attempts=2, delay=0) is True
    assert s.session.asked == ["get", "close", "version", "get", "close"]
    assert calls == [f"gateway {CID}?format=tar", "cache.add"] and os.path.isdir(destination / "docker")


class Interrupted(Answer):
    """An answer whose body gives its first `given` bytes and then raises
    `error` on the next read, as a read that times out or breaks after the
    response began."""

    def __init__(self, body, given, error):
        super().__init__(200, body)

        class Raw(io.BytesIO):
            decode_content = False

            def read(raw, size=-1):
                if raw.tell() >= given:
                    raise error
                return super().read(min(size, given - raw.tell()) if size and size > 0 else given - raw.tell())

        self.raw = Raw(body)

    def iter_content(self, chunk_size):
        return iter(lambda: self.raw.read(chunk_size), b"")


DIRECTORY_ERROR = b'{"Message":"this dag node is a directory","Code":0,"Type":"error"}\n'


def test_a_read_that_breaks_after_the_response_began_is_a_broken_answer(
        tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    # urllib3 raises its own errors from the raw body.
    error = urllib3.exceptions.ProtocolError("Connection broken")
    s, calls = storage_on(monkeypatch, destination.parent, Interrupted(TREE, 1024, error))
    timed_out = set()
    with pytest.raises(BrokenAnswer, match="was not read whole"):
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND, timed_out=timed_out)
    assert s.session.asked == ["get", "close"] and calls == [] and timed_out == set()
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("error", [urllib3.exceptions.ReadTimeoutError(None, None, "Read timed out."),
                                   socket.timeout("timed out")], ids=["urllib3's ReadTimeoutError", "a socket time-out"])
def test_a_read_that_times_out_after_the_response_began_names_the_cid_as_a_get_that_timed_out(
        tmp_path, monkeypatch, error):
    """The probe answers: a broken answer, nothing restarted, and the CID
    named for the order as for a time-out before the response."""
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, calls = storage_on(monkeypatch, destination.parent, Interrupted(TREE, 1024, error))
    timed_out = set()
    with pytest.raises(BrokenAnswer, match="the daemon answers its probe"):
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND, timed_out=timed_out)
    assert s.session.asked == ["get", "close", "version"] and calls == [] and timed_out == {CID}
    assert_nothing_left(destination, sentinel, outside, before)


def test_a_read_that_raises_closes_the_response_before_the_staging_directory_is_removed(tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    answer = Interrupted(TREE, 1024, urllib3.exceptions.ProtocolError("Connection broken"))
    order = []
    answer.close = lambda: order.append("response closed")
    s, calls = storage_on(monkeypatch, destination.parent, answer)
    rmtree = utils.shutil.rmtree
    monkeypatch.setattr(utils.shutil, "rmtree", lambda path, *args, **kwargs: order.append("staging removed")
                        or rmtree(path, *args, **kwargs))
    with pytest.raises(BrokenAnswer):
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND)
    assert order[:2] == ["response closed", "staging removed"]
    assert s.session.asked == ["get", "close"]


@pytest.mark.parametrize("body", [TREE, b""], ids=["a whole archive", "an empty body"])
def test_kubos_response_and_the_gets_session_are_closed_whatever_the_answer(tmp_path, monkeypatch, body):
    destination, sentinel, outside = place(tmp_path)
    answer = Answer(200, body)
    closed = []
    answer.close = lambda: closed.append("response")
    s, calls = storage_on(monkeypatch, destination.parent, answer)
    if body:
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND)
    else:
        with pytest.raises(BrokenAnswer):
            s._download_through_kubo(CID, str(destination), DIRECTORY_KIND)
    assert closed == ["response"] and s.session.asked == ["get", "close"]


def test_kubo_is_asked_one_get_and_an_error_status_of_it_is_a_broken_answer_whatever_its_text(
        tmp_path, monkeypatch):
    # Kubo 0.43.1 answers a UnixFS Metadata root over a directory with this
    # 500, for the plain get and for archive=true&compress=true alike.
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, calls = storage_on(monkeypatch, destination.parent, [Answer(500, DIRECTORY_ERROR), Answer(200, TREE)])
    with pytest.raises(BrokenAnswer, match="this dag node is a directory"):
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND)
    assert s.session.asked == ["get", "close"] and calls == []
    assert not hasattr(Storage, "_download_directory_as_tar")
    assert_nothing_left(destination, sentinel, outside, before)


def sparse_map_no_number():
    """A member whose pax records state a sparse map whose offset is no
    number ('0,x'), on which tarfile raises ValueError."""
    def record(key, value):
        body = b" " + key + b"=" + value + b"\n"
        length = len(body) + 1
        while len(str(length).encode()) + len(body) != length:
            length = len(str(length).encode()) + len(body)
        return str(length).encode() + body

    records = record(b"GNU.sparse.map", b"0,x")
    head = tarfile.TarInfo("PaxHeaders/x")
    head.type = tarfile.XHDTYPE
    head.size = len(records)
    info = tarfile.TarInfo(f"{CID}/s")
    info.size = 4
    root = tarfile.TarInfo(CID)
    root.type = tarfile.DIRTYPE
    return (root.tobuf(tarfile.USTAR_FORMAT) + head.tobuf(tarfile.USTAR_FORMAT) + records
            + tarfile.NUL * (-len(records) % tarfile.BLOCKSIZE) + info.tobuf(tarfile.USTAR_FORMAT) + b"data"
            + tarfile.NUL * 508 + tarfile.NUL * (2 * tarfile.BLOCKSIZE))


def test_a_value_error_of_tarfile_is_a_broken_answer(tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    with pytest.raises(ValueError):
        tarfile.open(fileobj=io.BytesIO(sparse_map_no_number())).getmembers()
    with pytest.raises(BrokenAnswer, match="ValueError"):
        unpack(io.BytesIO(sparse_map_no_number()), destination)
    s, calls = storage_on(monkeypatch, destination.parent, Answer(200, sparse_map_no_number()))
    with pytest.raises(BrokenAnswer):
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND)
    assert calls == []
    assert_nothing_left(destination, sentinel, outside, before)


def test_a_memory_error_inside_the_reading_of_an_archive_is_a_broken_answer(
        tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    real_next = tarfile.TarFile.next

    def next_member(tar):
        member = real_next(tar)
        if member is not None and member.name.endswith("/blob"):
            raise MemoryError()
        return member

    monkeypatch.setattr(tarfile.TarFile, "next", next_member)
    with pytest.raises(BrokenAnswer, match="MemoryError"):
        unpack(io.BytesIO(TREE), destination)
    s, calls = storage_on(monkeypatch, destination.parent, Answer(200, TREE))
    with pytest.raises(BrokenAnswer):
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND)
    assert calls == []
    assert_nothing_left(destination, sentinel, outside, before)


def pinning_storage(monkeypatch, base, states, cached=()):
    """(Storage, pins): storage_on whose every `get` is broken (an empty
    body), whose gateway answers 404, whose pin_state answers the values of
    `states` in turn, whose swarm pin and pin_rm are appended to pins and
    whose pin cache names `cached`."""
    s, calls = storage_on(monkeypatch, base, Answer(200, b""))
    pins, answers = [], list(states)
    s.pin_state = lambda cid: answers.pop(0)
    s._ensure_provider_path = lambda suspect=False: None
    s.pin_add_watched = lambda cid, timeout, watch, interval=10, stall=None, reported=None: pins.append(("add", cid))
    s.pin_rm = lambda cid: pins.append(("rm", cid)) or True
    s.cache.contains = lambda cid: cid in cached
    return s, pins


def test_a_pin_the_fetch_made_is_removed_after_its_last_attempt(tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    # Kubo answers not pinned at the first attempt, pinned at the second.
    s, pins = pinning_storage(monkeypatch, destination.parent, [False, True])
    assert s.download_many([CID], DIRECTORY_KIND, attempts=2, delay=0) is False
    assert pins == [("add", CID), ("rm", CID)]


@pytest.mark.parametrize("states, cached", [([True, True], ()), ([None, True], ()), ([False, True], (CID,))],
                         ids=["a pin that stood", "a pin whose state pin/ls did not answer",
                              "a pin the pin cache names"])
def test_a_pin_the_fetch_did_not_make_or_the_cache_names_is_left_after_its_last_attempt(
        tmp_path, monkeypatch, states, cached):
    destination, sentinel, outside = place(tmp_path)
    s, pins = pinning_storage(monkeypatch, destination.parent, states, cached)
    assert s.download_many([CID], DIRECTORY_KIND, attempts=2, delay=0) is False
    assert ("rm", CID) not in pins


def test_the_gets_own_session_is_closed_and_the_probe_goes_over_the_storages_session(tmp_path, monkeypatch):
    """Two stand-ins: requests.Session() gives the get's session, apart from
    the Storage's, so the close and the probe are told apart."""
    destination, sentinel, outside = place(tmp_path)
    s, calls = storage_on(monkeypatch, destination.parent, requests.exceptions.ReadTimeout("Read timed out"))
    get_session = Session(requests.exceptions.ReadTimeout("Read timed out"))
    monkeypatch.setattr(utils.requests, "Session", lambda: get_session)
    s.session = Session(None)
    with pytest.raises(BrokenAnswer, match="the daemon answers its probe"):
        s._download_through_kubo(CID, str(destination), DIRECTORY_KIND)
    assert get_session.asked == ["get", "close"] and s.session.asked == ["version"]


def test_a_get_that_timed_out_and_whose_one_gateway_try_failed_ends_the_fetch_and_a_later_call_asks_nothing(
        tmp_path, monkeypatch):
    destination, sentinel, outside = place(tmp_path)
    s, calls = storage_on(monkeypatch, destination.parent, requests.exceptions.ReadTimeout("Read timed out"))
    tries = []

    def gateway(method, url, **kwargs):
        tries.append(kwargs.get("max_retries"))
        raise requests.exceptions.ReadTimeout("the gateway timed out")

    s._http_request_with_retry = gateway
    timed_out = set()
    with pytest.raises(utils.GetTimedOut, match="one try did not serve it"):
        s.download(CID, DIRECTORY_KIND, timed_out=timed_out)
    assert timed_out == {CID} and tries == [1]
    with pytest.raises(utils.GetTimedOut, match="neither Kubo nor the gateway"):
        s.download(CID, DIRECTORY_KIND, timed_out=timed_out)
    with pytest.raises(utils.GetTimedOut):
        s.download_artefact(CID, DIRECTORY_KIND, timed_out=timed_out)
    assert s.session.asked == ["get", "close", "version"] and tries == [1]
    assert_nothing_left(destination, sentinel, outside, os.stat(sentinel).st_mtime_ns)
