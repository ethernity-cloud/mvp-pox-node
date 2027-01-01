"""Storage.fetch_file: an order's challenge, code or input is asked of the
node's own Kubo at once and of the gateway beside it from
FILE_GATEWAY_FROM_SECONDS on, one try of the gateway at a time, each waiting
FILE_GATEWAY_WAIT_SECONDS; the first whole file whose bytes give its CID is
taken, and the body of the gateway's answer is read no further then; Kubo's
refusal of content, its bound in bytes and its own copy of other bytes end
the fetch; every other end, the gateway's refusals among them, is tried again
over each source until the deadline, the validators' nodes dialled between
two tries of Kubo. The Storage is built without its network setup; its Kubo
get (_download_through_kubo), its gateway try (fetch_ipfs_content, or, where
a test says so, the request under it) and the ask for the add and pin of a
gateway's file (_pin_taken_file) are stand-ins, and the figures of time are
cut to fractions of a second. An order whose get times out three times and
then answers starts (the run of test_order_run with this Storage), and so
does one whose files come from the gateway while Kubo takes their adds and
answers none: the adds and the pins are asked in the background, there the
agent's own over a stand-in of Kubo's API."""
import logging
import socket
import tarfile
import threading
import time
from types import SimpleNamespace

import pytest
import requests

import utils
from tar_answers import Response
from test_order_bounds import socket_shutdown, streamed
from test_order_run import CHALLENGE_TEXT, CODE, CODE_BYTES, INPUT, agent, order_node, run
from test_registry_answers import Listener, loopback
from utils import FILE_KIND, ArchiveRefused, BoundReached, DeadlinePassed, FetchLimit, OtherBytes, Storage

FILE = b"the sealed code of an order"
CID = utils.unixfs_cid(FILE)
OTHER = b"an index page the gateway rendered"


class Cache:
    def __init__(self, cids=()):
        self.cids = set(cids)

    def contains(self, cid):
        return cid in self.cids

    def add(self, cid):
        self.cids.add(cid)

    def add_written(self, cid):
        self.cids.add(cid)
        return True


def storage(tmp_path, kubo, gateway=None, cached=()):
    """A Storage on `tmp_path` whose Kubo get is `kubo(try, cid, path,
    limit)` and whose gateway try is `gateway(try, cid, path, limit, wait)`
    (None: no gateway configured), each try counted from 1 and recorded in
    `calls` as (source, try, the second of the fetch it began at)."""
    s = object.__new__(Storage)
    s.target = str(tmp_path)
    s.cache = Cache(cached)
    s.gateway = None if gateway is None else "https://gateway.example"
    s.logger = logging.getLogger("fetch-file")
    s.api_up = True
    s.FILE_GATEWAY_FROM_SECONDS = 0.2
    s.FILE_GATEWAY_WAIT_SECONDS = 0.1
    s.FILE_AGAIN_SECONDS = 0.05
    s.calls, s.pinned, s.began = [], [], time.monotonic()
    tries = {"kubo": 0, "gateway": 0}

    def through_kubo(cid, path, kind, made, timed_out, deadline, limit):
        tries["kubo"] += 1
        s.calls.append(("kubo", tries["kubo"], time.monotonic() - s.began))
        assert kind == FILE_KIND and timed_out == set()
        kubo(tries["kubo"], cid, path, limit)

    def through_gateway(cid, output, kind, tries=5, deadline=None, limit=None, wait=60, reads=None):
        tries_ = tries_of["gateway"] = tries_of.get("gateway", 0) + 1
        s.calls.append(("gateway", tries_, time.monotonic() - s.began))
        assert kind == FILE_KIND and tries == 1 and wait == s.FILE_GATEWAY_WAIT_SECONDS
        gateway(tries_, cid, output, limit, wait)

    tries_of = {}
    s._download_through_kubo = through_kubo
    s.fetch_ipfs_content = through_gateway
    s._pin_taken_file = lambda cid, path: s.pinned.append(cid)
    s.release_tree_hold = lambda cid: None
    return s


def write(path, data, limit, cid):
    """What a get writes: the bytes counted against `limit`, then the
    file."""
    limit.take(cid, len(data))
    with open(path, "wb") as f:
        f.write(data)


def silent(*args):
    """A source that takes the connection and gives nothing within its
    wait."""
    wait = args[-1] if len(args) == 5 else 0.3
    time.sleep(wait)
    raise requests.Timeout("no answer within its wait")


def test_a_cached_file_whose_bytes_give_its_cid_is_used_and_nothing_is_asked(tmp_path):
    (tmp_path / CID).write_bytes(FILE)
    s = storage(tmp_path, lambda *a: pytest.fail("Kubo asked"), cached=[CID])
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert s.calls == []


@pytest.mark.parametrize("entry", ["other bytes", "a directory", "no regular file or directory"])
def test_a_cached_entry_that_is_no_file_whose_bytes_give_its_cid_is_fetched_again(tmp_path, monkeypatch, entry):
    """The entry the pin cache names holds other bytes, is a directory, or
    is read by os.lstat as a FIFO, which is removed as itself first."""
    path = tmp_path / CID
    if entry == "a directory":
        path.mkdir()
    else:
        path.write_bytes(OTHER)
    removed = []
    if entry == "no regular file or directory":
        import os
        import stat
        lstat, remove = os.lstat, os.remove

        def as_fifo(name, *args, **kwargs):
            status = lstat(name, *args, **kwargs)
            if os.fspath(name) == str(path) and not removed:
                return os.stat_result((stat.S_IFIFO | 0o644,) + tuple(status)[1:])
            return status

        monkeypatch.setattr(utils.os, "lstat", as_fifo)
        monkeypatch.setattr(utils.os, "remove", lambda name: removed.append(os.fspath(name)) or remove(name))
    s = storage(tmp_path, lambda n, cid, staged, limit: write(staged, FILE, limit, cid), cached=[CID])
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert path.read_bytes() == FILE and [call[:2] for call in s.calls] == [("kubo", 1)]
    assert removed == ([str(path)] if entry == "no regular file or directory" else [])


def test_kubo_answers_first_the_file_is_taken_and_the_gateway_is_not_asked(tmp_path):
    s = storage(tmp_path, lambda n, cid, path, limit: write(path, FILE, limit, cid),
                gateway=lambda *a: pytest.fail("gateway asked"))
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert (tmp_path / CID).read_bytes() == FILE and s.cache.contains(CID)
    assert [call[:2] for call in s.calls] == [("kubo", 1)] and s.pinned == []
    # The staging directory is removed on the thread of Kubo's tries.
    ends = time.monotonic() + 5
    while len(list(tmp_path.iterdir())) > 1 and time.monotonic() < ends:
        time.sleep(0.01)
    assert sorted(p.name for p in tmp_path.iterdir()) == [CID]


def test_a_get_that_times_out_three_times_then_answers_gives_the_file_and_the_validators_are_dialled_between(
        tmp_path):
    dialled = []

    def kubo(n, cid, path, limit):
        if n <= 3:
            raise utils.BrokenAnswer(f"Kubo's get of {cid} failed (read timed out); the daemon answers its probe")
        write(path, FILE, limit, cid)

    s = storage(tmp_path, kubo)
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"), dial=lambda: dialled.append(len(s.calls)))
    assert (tmp_path / CID).read_bytes() == FILE
    assert [call[:2] for call in s.calls] == [("kubo", 1), ("kubo", 2), ("kubo", 3), ("kubo", 4)]
    assert dialled == [1, 2, 3]


def test_an_answer_the_nodes_disk_did_not_take_and_no_kubo_connected_are_tried_again(tmp_path):
    def kubo(n, cid, path, limit):
        if n == 1:
            raise utils.AnswerNotStored(f"{cid}: the node did not store what it fetched: [Errno 28] No space")
        write(path, FILE, limit, cid)

    s = storage(tmp_path, kubo)
    s.api_up = False
    connects = []
    s.connect = lambda: connects.append(len(s.calls)) or len(connects) > 1
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert (tmp_path / CID).read_bytes() == FILE
    assert connects == [0, 0] and [call[:2] for call in s.calls] == [("kubo", 1), ("kubo", 2)]


def test_a_silent_gateway_is_asked_one_try_at_a_time_from_its_second_on_and_kubos_answer_is_taken(tmp_path):
    kubo_at = threading.Event()

    def kubo(n, cid, path, limit):
        time.sleep(0.6)
        write(path, FILE, limit, cid)
        kubo_at.set()

    s = storage(tmp_path, kubo, gateway=silent)
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    gateway = [call for call in s.calls if call[0] == "gateway"]
    assert kubo_at.is_set() and (tmp_path / CID).read_bytes() == FILE and s.pinned == []
    assert gateway and gateway[0][2] >= 0.19
    # One try at a time: each began after the one before had waited its 0.1 s.
    assert all(later[2] - earlier[2] >= 0.099 for earlier, later in zip(gateway, gateway[1:]))


def test_a_gateway_that_serves_other_bytes_is_not_used_and_asked_again(tmp_path):
    def kubo(n, cid, path, limit):
        time.sleep(0.6)
        write(path, FILE, limit, cid)

    s = storage(tmp_path, kubo, gateway=lambda n, cid, path, limit, wait: write(path, OTHER, limit, cid))
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert (tmp_path / CID).read_bytes() == FILE and s.pinned == []
    assert len([call for call in s.calls if call[0] == "gateway"]) >= 2


def test_the_gateways_file_is_taken_added_and_pinned_while_kubo_is_silent(tmp_path):
    s = storage(tmp_path, lambda *a: silent(*a), gateway=lambda n, cid, path, limit, wait: write(path, FILE, limit, cid))
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert (tmp_path / CID).read_bytes() == FILE and s.pinned == [CID]
    time.sleep(0.5)
    assert (tmp_path / CID).read_bytes() == FILE


def test_kubos_own_copy_of_other_bytes_ends_the_fetch(tmp_path):
    s = storage(tmp_path, lambda n, cid, path, limit: write(path, OTHER, limit, cid))
    with pytest.raises(OtherBytes):
        s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert not (tmp_path / CID).exists() and [call[:2] for call in s.calls] == [("kubo", 1)]


@pytest.mark.parametrize("source", ["kubo", "gateway"])
@pytest.mark.parametrize("refusal", [ArchiveRefused(CID, f"{CID} is a directory, and a file is asked"),
                                     BoundReached(CID, "its code holds more than 1000 bytes")],
                         ids=["content refused", "a bound reached"])
def test_a_refusal_and_a_bound_of_kubo_end_the_fetch_and_the_gateways_are_asked_again(tmp_path, caplog, source,
                                                                                       refusal):
    """The gateway's: its tries go on beside Kubo's, and the file is taken
    from whichever gives it first."""
    caplog.set_level(logging.INFO, logger="fetch-file")

    def refusing(*args):
        raise refusal

    def kubo(n, cid, path, limit):
        time.sleep(0.6)
        write(path, FILE, limit, cid)

    s = storage(tmp_path, refusing if source == "kubo" else kubo, gateway=refusing if source == "gateway" else silent)
    if source == "kubo":
        with pytest.raises(type(refusal)):
            s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
        assert not (tmp_path / CID).exists() and [call[:2] for call in s.calls] == [("kubo", 1)]
        assert caplog.messages == [f"{CID}: the node refuses this content: {refusal}"]
        return
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert (tmp_path / CID).read_bytes() == FILE and s.pinned == [] and s.cache.contains(CID)
    assert len([call for call in s.calls if call[0] == "gateway"]) >= 2
    assert set(caplog.messages) - {f"{CID}: the fetch has ended; the gateway's answer is read no further"} == {
        f"{CID}: downloading the file from the IPFS gateway https://gateway.example",
        f"{CID}: the gateway's try did not give the file ({refusal})"}


def test_an_archive_of_the_gateway_that_is_not_the_cids_content_does_not_end_the_fetch_kubo_serves(tmp_path):
    """The gateway's answers through the real fetch_ipfs_content: a
    directory's archive, a file above the bound, the media type of a
    symbolic link, and again."""
    directory = tarfile.TarInfo(CID)
    directory.type = tarfile.DIRTYPE
    long_file = tarfile.TarInfo(CID)
    long_file.size = 2000
    answers = [Response(directory.tobuf(format=tarfile.USTAR_FORMAT) + bytes(1024)),
               Response(long_file.tobuf(format=tarfile.USTAR_FORMAT) + b"x" * 2048 + bytes(1024)),
               Response(b"/etc/hosts", headers={"Content-Type": "inode/symlink"})]
    asked = []

    def kubo(n, cid, path, limit):
        ends = time.monotonic() + 4
        while len(asked) < 3 and time.monotonic() < ends:
            time.sleep(0.01)
        time.sleep(0.1)
        write(path, FILE, limit, cid)

    s = storage(tmp_path, kubo, gateway=silent)
    del s.fetch_ipfs_content

    def gateway(method, url, **kwargs):
        asked.append(url)
        return answers[(len(asked) - 1) % 3]
    s._http_request_with_retry = gateway
    s.fetch_file(CID, time.monotonic() + 10, FetchLimit(1000, "bound"))
    assert (tmp_path / CID).read_bytes() == FILE and s.pinned == [] and len(asked) >= 3
    assert set(asked) == {f"https://gateway.example/ipfs/{CID}?format=tar"}


class Body:
    """The answer of a gateway for CID: the header of a file of 1,000,000
    bytes, then `rest()` at each read; its connection's socket a stand-in
    whose shutdown `down` holds."""

    def __init__(self, rest):
        info = tarfile.TarInfo(CID)
        info.size = 1_000_000
        self.head = info.tobuf(format=tarfile.USTAR_FORMAT)
        self.rest = rest
        self.began, self.down = threading.Event(), threading.Event()
        self.connection = SimpleNamespace(sock=self)
        self.decode_content = False

    def read(self, size):
        if self.head:
            head, self.head = self.head, b""
            return head
        self.began.set()
        return self.rest(self)

    def shutdown(self, how):
        self.down.set()


def keeps_arriving(body):
    """64 bytes every 10 ms, and the body's end once its socket is shut."""
    time.sleep(0.01)
    return b"" if body.down.is_set() else b"x" * 64


def waits(body):
    """A read that waits on its socket until it is shut."""
    assert body.down.wait(20), "the read was not ended"
    return b""


@pytest.mark.parametrize("rest", [keeps_arriving, waits])
def test_kubos_file_is_taken_while_the_gateways_body_runs_and_the_fetch_returns_at_once(tmp_path, caplog,
                                                                                         socket_shutdown, rest):
    caplog.set_level(logging.INFO, logger="fetch-file")
    body, taken = Body(rest), []

    def kubo(n, cid, path, limit):
        assert body.began.wait(5)
        write(path, FILE, limit, cid)
        taken.append(time.monotonic())

    s = storage(tmp_path, kubo, gateway=silent)
    del s.fetch_ipfs_content
    s._http_request_with_retry = lambda method, url, **kwargs: streamed(body)
    s.fetch_file(CID, time.monotonic() + 30, FetchLimit(2_000_000, "bound"))
    assert time.monotonic() - taken[0] < 2 and body.down.is_set()
    assert (tmp_path / CID).read_bytes() == FILE and s.cache.contains(CID) and s.pinned == []
    assert caplog.messages[-1] == f"{CID}: the fetch has ended; the gateway's answer is read no further"


def slow_gateway(connection_header, left):
    """What a Listener does with a connection: answers its request with the
    header `Connection: <connection_header>` and a tar of CID of 1,000,000
    bytes, 64 of them every 10 ms, until the other side ends the connection,
    whose second is appended to `left`, or for 8 s."""
    def answer(connection):
        with connection:
            connection.settimeout(5)
            request = b""
            while b"\r\n\r\n" not in request:
                request += connection.recv(65536)
            info = tarfile.TarInfo(CID)
            info.size = 1_000_000
            connection.sendall(f"HTTP/1.1 200 OK\r\nContent-Type: application/x-tar\r\nContent-Length: 1001984\r\n"
                               f"Connection: {connection_header}\r\n\r\n".encode()
                               + info.tobuf(format=tarfile.USTAR_FORMAT))
            connection.settimeout(0.01)
            ends = time.monotonic() + 8
            while time.monotonic() < ends:
                try:
                    if not connection.recv(1):
                        break
                except socket.timeout:
                    connection.sendall(b"x" * 64)
                except OSError:
                    break
            else:
                return
            left.append(time.monotonic())
    return answer


@pytest.mark.parametrize("connection", ["close", "keep-alive"])
@pytest.mark.parametrize("end", ["the fetch's end", "the deadline"])
def test_the_body_of_a_gateway_that_closes_its_connection_is_read_no_further_than_the_fetch(
        tmp_path, monkeypatch, loopback, connection, end):
    """A real connection to a local server: the answer that closes its
    connection leaves urllib3's response no connection with a socket."""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    left, over = [], []
    listener = Listener(loopback, slow_gateway(connection, left))
    began = threading.Event()

    def kubo(n, cid, path, limit):
        assert began.wait(5)
        time.sleep(0.3)
        write(path, FILE, limit, cid)
        over.append(time.monotonic())

    s = storage(tmp_path, kubo, gateway=silent)
    del s.fetch_ipfs_content
    s.gateway, s.session = f"http://127.0.0.1:{listener.port}", requests.Session()
    s.FILE_GATEWAY_WAIT_SECONDS = 5
    closing_reads = utils._closing_reads

    def reads(resp, deadline=None):
        assert (resp.raw.connection.sock is None) == (connection == "close")
        began.set()
        return closing_reads(resp, deadline)
    monkeypatch.setattr(utils, "_closing_reads", reads)
    try:
        if end == "the fetch's end":
            s.fetch_file(CID, time.monotonic() + 30, FetchLimit(2_000_000, "bound"))
            assert (tmp_path / CID).read_bytes() == FILE and s.pinned == []
        else:
            over.append(time.monotonic() + 0.5)
            with pytest.raises(DeadlinePassed):
                s.fetch_ipfs_content(CID, str(tmp_path / "out" / CID), FILE_KIND, tries=1, deadline=over[0], wait=5)
            assert not (tmp_path / "out" / CID).exists()
        ended = time.monotonic()
    finally:
        listener.close()
    assert ended - over[0] < 2 and len(left) == 1 and left[0] - over[0] < 2


@pytest.mark.parametrize("gateway", [None, waits], ids=["Kubo's try runs on", "the gateway's body runs on"])
def test_a_later_orders_fetch_makes_the_open_windows_upkeep_every_60_s_on_the_runs_thread(agent, monkeypatch, tmp_path,
                                                                                           socket_shutdown, gateway):
    """An order's code whose one try of Kubo gives the file once the upkeep
    was made three times, PEERS_SECONDS cut to 0.3 s: each upkeep on the
    thread that fetches, which waits for the try or reads the gateway's
    body, and 0.3 s after the one before it."""
    upkept, looks = [], []

    def kubo(n, cid, path, limit):
        ends = time.monotonic() + 20
        while len(upkept) < 3 and time.monotonic() < ends:
            time.sleep(0.01)
        write(path, FILE, limit, cid)

    s = storage(tmp_path, kubo, gateway=gateway and silent)
    if gateway is not None:
        body = Body(gateway)
        del s.fetch_ipfs_content
        s._http_request_with_retry = lambda method, url, **kwargs: streamed(body)
    s.reprovide_recent = lambda: None
    node = object.__new__(agent.EtnyPoXNode)
    node.logger, node.storage = s.logger, s
    node._EtnyPoXNode__placement = node._EtnyPoXNode__validators_read = None
    node._EtnyPoXNode__file_windows = [SimpleNamespace()]
    node._EtnyPoXNode__file_windows_upkeep = lambda addrs: upkept.append((time.time(), threading.current_thread()))
    node._EtnyPoXNode__start_peers_look = looks.append
    monkeypatch.setattr(agent.config, "ipfs_peer_sync_seconds", 300)
    monkeypatch.setattr(agent.order_run, "PEERS_SECONDS", 0.3)
    monkeypatch.setattr(utils, "ASK_SECONDS", 0.02)
    assert node._EtnyPoXNode__fetch_order_files(7, SimpleNamespace(code=CID), ("code",),
                                                {"code": FetchLimit(2_000_000, "bound")}, time.monotonic() + 30,
                                                "x") is None
    assert (tmp_path / CID).read_bytes() == FILE and [call[:2] for call in s.calls] == [("kubo", 1)]
    assert gateway is None or body.began.is_set()
    at, threads = zip(*upkept)
    assert set(threads) == {threading.current_thread()} and len(at) == 3 and looks == [True] * 3
    assert all(later - before >= 0.25 for before, later in zip(at, at[1:]))


def test_the_deadline_of_the_gateways_body_does_not_end_a_fetch_whose_file_kubo_gave(tmp_path):
    given = threading.Event()

    def kubo(n, cid, path, limit):
        assert given.wait(5)
        write(path, FILE, limit, cid)

    def gateway(n, cid, path, limit, wait):
        given.set()
        ends = time.monotonic() + 5
        while not s.cache.contains(CID) and time.monotonic() < ends:
            time.sleep(0.01)
        raise DeadlinePassed("the get's body: the deadline passed")

    s = storage(tmp_path, kubo, gateway=gateway)
    s.fetch_file(CID, time.monotonic() + 30, FetchLimit(1000, "bound"))
    assert (tmp_path / CID).read_bytes() == FILE and s.cache.contains(CID)


def test_the_deadline_of_the_gateways_body_does_not_take_the_place_of_kubos_refusal(tmp_path, caplog):
    given = threading.Event()

    def kubo(n, cid, path, limit):
        assert given.wait(5)
        raise BoundReached(CID, "its code holds more than 1000 bytes")

    def gateway(n, cid, path, limit, wait):
        given.set()
        ends = time.monotonic() + 5
        while "the node refuses this content" not in caplog.text and time.monotonic() < ends:
            time.sleep(0.01)
        time.sleep(0.1)
        raise DeadlinePassed("the get's body: the deadline passed")

    s = storage(tmp_path, kubo, gateway=gateway)
    with pytest.raises(BoundReached):
        s.fetch_file(CID, time.monotonic() + 30, FetchLimit(1000, "bound"))


def test_the_take_ends_the_fetch_under_its_lock_and_no_later_end_is_the_fetchs(tmp_path, socket_shutdown):
    """A response a try begins to read after the end is shut at once, and
    what the record of the take raises is raised with the fetch ended."""
    fetch, source, place = utils._FileFetch(), tmp_path / "staged", tmp_path / CID
    source.write_bytes(FILE)
    first, later = Body(waits), Body(waits)
    fetch.reads(streamed(first))
    seen = []
    assert fetch.take(str(source), str(place), logging.getLogger("fetch-file"),
                      record=lambda: seen.append((fetch.ended(), first.down.is_set())))
    assert seen == [(False, False)] and fetch.ended() and fetch.taken and first.down.is_set()
    fetch.end(ArchiveRefused(CID, "a later refusal"))
    assert fetch.refusal is None
    source.write_bytes(OTHER)
    assert not fetch.take(str(source), str(place), logging.getLogger("fetch-file")) and place.read_bytes() == FILE
    fetch.reads(streamed(later))
    assert later.down.is_set()

    def full():
        raise OSError("no space left on the device")
    other = utils._FileFetch()
    with pytest.raises(OSError, match="no space left"):
        other.take(str(source), str(tmp_path / "other"), logging.getLogger("fetch-file"), record=full)
    assert other.ended() and other.taken


def test_neither_source_answering_ends_the_fetch_at_the_deadline(tmp_path):
    s = storage(tmp_path, lambda *a: silent(*a), gateway=silent)
    begun = time.monotonic()
    with pytest.raises(DeadlinePassed):
        s.fetch_file(CID, begun + 1, FetchLimit(1000, "bound"))
    assert 1 <= time.monotonic() - begun < 1.5 and not (tmp_path / CID).exists()


def test_a_swarm_pin_that_gave_no_count_is_not_asked_of_kubo_again_and_the_gateway_goes_on(tmp_path):
    def kubo(n, cid, path, limit):
        raise utils.PinUncounted(f"{cid}: its swarm pin is ended")

    s = storage(tmp_path, kubo, gateway=lambda n, cid, path, limit, wait: write(path, FILE, limit, cid))
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert [call[:2] for call in s.calls] == [("kubo", 1), ("gateway", 1)] and s.pinned == [CID]


def refused_answer(answer):
    """A try of the gateway whose answer the node refuses: a raised refusal,
    or the bytes of another file."""
    def gateway(n, cid, path, limit, wait):
        if isinstance(answer, Exception):
            raise answer
        write(path, answer, limit, cid)
    return gateway


REFUSED = [ArchiveRefused(CID, "the member is no regular file or directory"), BoundReached(CID, "bound"), OTHER]
REFUSED_IDS = ["an archive", "the bound", "other bytes"]


@pytest.mark.parametrize("answer", REFUSED, ids=REFUSED_IDS)
def test_the_wait_doubles_after_each_answer_of_the_gateway_the_node_refuses_up_to_its_bound(tmp_path, monkeypatch,
                                                                                             answer):
    """Seven tries of a gateway whose sixth is an error of its own, each
    wait as it is asked; Kubo's one try ends once they are made."""
    waits_asked, caller = [], threading.current_thread()

    def kubo(n, cid, path, limit):
        ends = time.monotonic() + 20
        while len(waits_asked) < 8 and time.monotonic() < ends:
            time.sleep(0.001)
        write(path, FILE, limit, cid)

    def gateway(n, *args):
        if n == 6:
            raise requests.ConnectionError("no answer")
        refused_answer(answer)(n, *args)

    def wait(fetch, seconds):
        if threading.current_thread() is caller:
            waits_asked.append(seconds)
            fetch.event.wait(20 if len(waits_asked) > 7 else 0)
    s = storage(tmp_path, kubo, gateway=gateway)
    del s.FILE_GATEWAY_FROM_SECONDS, s.FILE_AGAIN_SECONDS
    monkeypatch.setattr(utils._FileFetch, "wait", wait)
    s.fetch_file(CID, time.monotonic() + 1000, FetchLimit(1000, "bound"))
    assert waits_asked[:8] == [10, 10, 20, 40, 60, 60, 5, 60]
    assert (tmp_path / CID).read_bytes() == FILE and s.pinned == []


@pytest.mark.parametrize("first", ["the gateway's answer", "Kubo's end"])
@pytest.mark.parametrize("answer", REFUSED, ids=REFUSED_IDS)
def test_the_gateways_refusal_ends_the_fetch_of_a_file_kubo_is_asked_no_more_for(tmp_path, caplog, answer, first):
    """The answer before Kubo's swarm pin ended with no count, and after
    it; the refusal is logged once, and the gateway asked once."""
    caplog.set_level(logging.INFO, logger="fetch-file")

    def kubo(n, cid, path, limit):
        ends = time.monotonic() + 20
        while first == "the gateway's answer" and ("gateway", 1) not in [call[:2] for call in s.calls] \
                and time.monotonic() < ends:
            time.sleep(0.01)
        time.sleep(0.1)
        raise utils.PinUncounted(f"{cid}: its swarm pin is ended")

    s = storage(tmp_path, kubo, gateway=refused_answer(answer))
    s.FILE_AGAIN_SECONDS = 20
    s.FILE_GATEWAY_FROM_SECONDS = 0 if first == "the gateway's answer" else 0.5
    begun = time.monotonic()
    with pytest.raises(ArchiveRefused) as refused:
        s.fetch_file(CID, begun + 60, FetchLimit(1000, "bound"))
    assert time.monotonic() - begun < 5 and not (tmp_path / CID).exists()
    assert sorted(call[:2] for call in s.calls) == [("gateway", 1), ("kubo", 1)]
    assert refused.value is answer or (answer is OTHER and type(refused.value) is ArchiveRefused)
    why = "the gateway served a file whose bytes give another CID" if answer is OTHER else str(answer)
    assert caplog.messages.count(f"{CID}: the node refuses this content: {why}") == 1


def test_a_code_and_an_input_of_60_mb_each_are_both_fetched_each_within_its_own_bound(tmp_path):
    """Each within a bound of 64 MiB (fileMaxBytes); together 120 MB, more
    than one bound of their sum would take."""
    code, data = b"c" * 60_000_000, b"i" * 60_000_000
    named = {utils.unixfs_cid(code): code, utils.unixfs_cid(data): data}
    s = storage(tmp_path, lambda n, cid, path, limit: write(path, named[cid], limit, cid))
    for cid in named:
        s.fetch_file(cid, time.monotonic() + 30, FetchLimit(67_108_864, "its file holds more than 67108864 bytes"))
    assert {cid: (tmp_path / cid).stat().st_size for cid in named} == {cid: 60_000_000 for cid in named}


def test_an_order_whose_get_times_out_three_times_and_then_answers_starts(agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    contents = {utils.unixfs_cid(CHALLENGE_TEXT.encode()): CHALLENGE_TEXT.encode(), CODE: CODE_BYTES,
                INPUT: b"the sealed input"}
    asked = []

    def kubo(n, cid, path, limit):
        asked.append(cid)
        if cid == CODE and asked.count(CODE) <= 3:
            raise utils.BrokenAnswer(f"Kubo's get of {cid} failed (read timed out); the daemon answers its probe")
        write(path, contents[cid], limit, cid)

    node.storage = storage(base, kubo)
    dialled = []
    monkeypatch.setattr(agent.config, "ipfs_peer_sync_seconds", 300)
    node._EtnyPoXNode__start_peers_look = dialled.append
    run(node)
    assert results == [] and events[-1][0] == "start"
    assert asked.count(CODE) == 4 and dialled[:3] == [True, True, True]
    assert (base / CODE).read_bytes() == CODE_BYTES


# ------------------------------------- the add and the pin of a gateway's file

class KuboApi:
    """Kubo's API as an add and a pin of a file ask it: each call waits for
    `answers` (threading.Event) and is recorded in `calls` as (command, the
    CID it concerns, whether a hold of the collection stands). An add reads
    its body to its end and answers the CID its parameters give the one of
    `files` the body holds."""

    def __init__(self, files):
        self.files, self.calls, self.answers = files, [], threading.Event()

    def __call__(self, command, params=None, data=None, headers=None, timeout=None):
        cid = params.get("arg")
        if command == "add":
            body = b"".join(iter(data.read, b""))
            held = next(file for file in self.files if file in body)
            raw = {key: params[key] for key in params if key != "pin"} == Storage.RAW_ADD_PARAMS
            assert params["pin"] == ("true" if raw else "false")
            cid = utils.unixfs_cid(held) if raw else utils.dag_pb_file_cidv0(held)
        self.calls.append((command, cid, utils.collection_held()))
        assert self.answers.wait(30)
        return {"Hash": cid} if command == "add" else {"Pins": [cid]}


def pinning(s, files, queued=None):
    """`s` with the agent's own _pin_taken_file over a KuboApi of `files`
    (the one returned) that answers nothing yet; its work runs on threads of
    its own, or is appended to `queued` where given."""
    del s._pin_taken_file
    s._api_call = kubo = KuboApi(files)
    s._pin_fail_streak, s.announced = 0, []
    s.provide = s.announced.append
    s.executor = SimpleNamespace(
        submit=queued.append if queued is not None else
        lambda work: threading.Thread(target=work, daemon=True).start())
    return kubo


def until(true, seconds=20):
    end = time.monotonic() + seconds
    while not true() and time.monotonic() < end:
        time.sleep(0.02)
    return true()


def test_an_order_whose_files_the_gateway_gives_starts_while_kubo_answers_no_add_and_pins_them_once_it_does(
        agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    contents = {utils.unixfs_cid(CHALLENGE_TEXT.encode()): CHALLENGE_TEXT.encode(), CODE: CODE_BYTES,
                INPUT: b"the sealed input"}
    node.storage = s = storage(base, silent, gateway=lambda n, cid, path, limit, wait: write(
        path, contents[cid], limit, cid))
    kubo = pinning(s, contents.values())
    monkeypatch.setattr(agent.config, "ipfs_peer_sync_seconds", 300)
    node._EtnyPoXNode__start_peers_look = lambda look: None
    began = time.monotonic()
    run(node)
    assert results == [] and events[-1][0] == "start" and time.monotonic() - began < 10
    assert all((base / cid).read_bytes() == data and s.cache.contains(cid) for cid, data in contents.items())
    # Each add was taken by Kubo and answered by nothing, under a hold of the
    # collection.
    assert until(lambda: len(kubo.calls) == 3)
    assert sorted(kubo.calls) == sorted(("add", cid, True) for cid in contents) and s.announced == []
    kubo.answers.set()
    assert until(lambda: len(s.announced) == 3) and sorted(s.announced) == sorted(contents)
    assert until(lambda: not utils.collection_held())


def test_a_gateways_cidv0_file_is_added_as_kubos_default_add_names_it_and_pinned_in_the_same_hold(tmp_path):
    cid, queued = utils.dag_pb_file_cidv0(FILE), []
    s = storage(tmp_path, silent, gateway=lambda n, cid, path, limit, wait: write(path, FILE, limit, cid))
    kubo = pinning(s, [FILE], queued)
    s.fetch_file(cid, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert (tmp_path / cid).read_bytes() == FILE and s.cache.contains(cid) and kubo.calls == [] and len(queued) == 1
    kubo.answers.set()
    queued[0]()
    assert kubo.calls == [("add", cid, True), ("pin/add", cid, True)] and s.announced == [cid]
    assert not utils.collection_held()


def test_a_gateways_file_removed_before_its_add_is_not_added(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    queued = []
    s = storage(tmp_path, silent, gateway=lambda n, cid, path, limit, wait: write(path, FILE, limit, cid))
    kubo = pinning(s, [FILE], queued)
    s.connect = lambda: pytest.fail("Kubo was asked")
    s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    (tmp_path / CID).unlink()
    s.api_up = False
    queued[0]()
    assert kubo.calls == [] and s.announced == []
    assert f"the gateway's file ({CID}) is removed; its queued pin ends" in caplog.messages
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_the_pin_of_a_gateways_file_is_asked_again_while_the_file_stands_and_then_no_more(tmp_path, caplog):
    s, queued = storage(tmp_path, silent), []
    (tmp_path / CID).write_bytes(FILE)
    kubo = pinning(s, [FILE], queued)
    kubo.answers.set()
    answers = [False, True]
    s.api_up, s.connect = False, lambda: answers.pop(0)
    Storage._pin_taken_file(s, CID, str(tmp_path / CID), attempts=3, delay=0)
    queued[0]()
    assert kubo.calls == [("add", CID, True)] and s.announced == [CID] and answers == []
    s.api_up, s.connect = False, lambda: False
    Storage._pin_taken_file(s, CID, str(tmp_path / CID), attempts=2, delay=0)
    queued[1]()
    assert len(kubo.calls) == 1 and not utils.collection_held()
    assert f"Background pin of the gateway's file ({CID}) failed after 2 attempts; it is asked no more" in caplog.messages
