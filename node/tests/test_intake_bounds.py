"""The payload intake's road for one upload and its bounds
(ipfs_intake.PayloadIntake.upload, the function the handler calls, and the
handler; config.py IPFS_INTAKE_MAX_BODIES, IPFS_INTAKE_MAX_CHAIN_READS,
IPFS_INTAKE_HEADER_SECONDS, IPFS_INTAKE_BODY_BYTES_PER_SECOND,
IPFS_INTAKE_READ_SECONDS; OWNER_SIGNED_PAYLOADS_PER_REQUEST, the bound of
every upload); the queue the server's socket listens with
(INTAKE_LISTEN_QUEUE); the answer to a request whose chain read still
raised at the end of its chain wait, which one read of the PoX's count of
DO requests decides; and the answer to a network of the process that is
not served yet.

Driven through PayloadIntake.upload with the body read from memory or from
a reader stand-in that delivers it at a set pace, and through the handler
over a connection held in memory (intake_requests), on the real clock with
the figures set small (CHAIN_RETRY_SECONDS, chain_wait_seconds,
read_seconds, header_seconds, body_bytes_per_second). The PoX stand-ins
raise on a request id the chain does not hold, as the PoX's reads revert
(pox-smart-contract testnet Ethernity.sol 394-396 and 418-420, require
"idx invalid"), and answer the count of DO requests as the PoX's
_getDORequestsCount does (doRequestsList.length, Ethernity.sol 377-380):
the PoX holds a request whose id is below it. What a socket does at its
time-out and at a shutdown is Python's and the platform's: the stand-ins
here raise socket.timeout and return at a shutdown by their own code, the
same on Windows and on POSIX.
The test of a real socket runs the handler on a socket pair where the
platform makes one without a connect (socket.socketpair on POSIX); on
Windows socket.socketpair connects a TCP pair, which the suite's guard
refuses, and that test is skipped there: the stand-in Stalled then holds
that the timer shuts the connection down at the bound, and the POSIX run
adds that the shutdown ends a read of a real socket. The queue the kernel
holds for the listening socket is read on Linux alone, through sock_diag
as ss reads it; elsewhere that test is skipped, and the class the server
is made of and the queue its socket's listen is given hold the rule."""
import _socket
import importlib.util
import io
import json
import logging
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
import ipfs_intake
import utils
from intake_requests import Connection, Reader, post, request
from ipfs_intake import PayloadIntake
from test_intake_cid import BODY, CID, NETWORK, REQUEST, Contract, Requests, Storage

NODE = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("intake-bounds")
# A request id the PoX stand-ins do not hold.
UNMINED = 8
PINNED = (200, {"status": "pinned", "cid": CID})
# The answer to a request whose chain read still raised at the end of its
# chain wait where the PoX's count of DO requests does not show it absent.
SILENT = (503, {"error": "the chain did not answer; try again"})


def started(tmp_path, contract=None, storage=None, chain_wait_seconds=0.05, **bounds):
    """(intake, storage): a started intake on an ephemeral loopback port
    serving NETWORK over `contract` and `storage` (test_intake_cid's
    stand-ins by default), its chain wait 50 ms by default: a read that
    answers is made, and one that raises is tried once."""
    one = PayloadIntake(str(tmp_path / "ledger.json"), "127.0.0.1:0", LOGGER, chain_wait_seconds=chain_wait_seconds,
                        **bounds)
    storage, contract = storage or Storage(), contract or Contract()
    one.register_network(NETWORK, contract, storage, LOGGER, Requests(contract))
    one.start()
    return one, storage


def stop(one):
    one._server.shutdown()
    one._server.server_close()


def in_thread(call, *args, **kwargs):
    """(thread, answers): `call` run on a thread of its own, its answer
    appended to `answers`."""
    answers = []
    thread = threading.Thread(target=lambda: answers.append(call(*args, **kwargs)), daemon=True)
    thread.start()
    return thread, answers


def wait_for(condition, seconds=10):
    """Waits until `condition()` holds, for at most `seconds`."""
    ends = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < ends, "the condition did not come within the wait"
        time.sleep(0.01)


def logged(caplog):
    """The messages LOGGER's records in `caplog` carry."""
    return [record.getMessage() for record in caplog.records if record.name == LOGGER.name]


def test_the_settings_defaults():
    assert (config.ipfs_intake_max_bodies, config.ipfs_intake_read_seconds, config.ipfs_intake_max_chain_reads,
            config.ipfs_intake_header_seconds, config.ipfs_intake_body_bytes_per_second) == (4, 30, 32, 30, 65_536)
    assert not hasattr(config, "ipfs_intake_request_seconds") and not hasattr(config, "ipfs_intake_max_waiting")
    assert not hasattr(config, "ipfs_intake_unsigned_per_request") and not hasattr(config, "ipfs_intake_max_rows")
    assert PayloadIntake.CHAIN_RETRY_SECONDS == 5 and ipfs_intake.OWNER_SIGNED_PAYLOADS_PER_REQUEST == 300


def test_an_accepted_upload_stays_pinned_25_h_and_is_released_by_the_pass_after_them(tmp_path, monkeypatch):
    """One hour past the 24 h a request takes an order for."""
    assert config.ipfs_intake_retention_seconds == config.do_request_max_age_seconds_default + 3600 == 90_000
    one = PayloadIntake(str(tmp_path / "accepted.json"), "127.0.0.1:0", LOGGER)
    assert one.retention_seconds == config.ipfs_intake_retention_seconds
    released = []
    one.register_network("net", None, SimpleNamespace(pin_rm=lambda cid: released.append(cid) or True), LOGGER)
    accepted = time.time()
    one.ledger.add("net", REQUEST, CID)
    monkeypatch.setattr(ipfs_intake.time, "time", lambda: accepted + 25 * 3600 - 1)
    one._release_expired()
    assert released == [] and one.ledger.has("net", REQUEST, CID)
    monkeypatch.setattr(ipfs_intake.time, "time", lambda: accepted + 25 * 3600 + 60)
    one._release_expired()
    assert released == [CID] and not one.ledger.has("net", REQUEST, CID)


def test_the_server_start_makes_listens_with_a_queue_of_intake_listen_queue_connections(tmp_path, monkeypatch):
    """The class of the server start() makes, and the queue its socket's
    listen is given (socket.socket.listen records it and listens); where
    the platform has SO_ACCEPTCONN, the socket reads as listening."""
    given = []
    listen = socket.socket.listen

    def recorded(sock, *args):
        given.append(args)
        return listen(sock, *args)

    monkeypatch.setattr(socket.socket, "listen", recorded)
    one, storage = started(tmp_path)
    try:
        assert ipfs_intake.INTAKE_LISTEN_QUEUE == 128
        assert type(one._server).request_queue_size == ipfs_intake.INTAKE_LISTEN_QUEUE
        assert given == [(ipfs_intake.INTAKE_LISTEN_QUEUE,)]
        if hasattr(socket, "SO_ACCEPTCONN"):
            assert one._server.socket.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) == 1
    finally:
        stop(one)


def listen_queue(port):
    """The queue Linux holds for the IPv4 TCP socket that listens on `port`,
    as ss reads it: sock_diag's answer for a listening socket carries its
    sk_max_ack_backlog in idiag_wqueue (linux/inet_diag.h: an nlmsghdr of 16
    bytes, then inet_diag_msg, its source port big-endian at byte 4 and
    idiag_wqueue at byte 60). None where no such socket is listed."""
    netlink_sock_diag, sock_diag_by_family, nlmsg_error, nlmsg_done, tcp_listen = 4, 20, 2, 3, 10
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, netlink_sock_diag) as diag:
        # inet_diag_req_v2: the family, the protocol, no extension, the
        # states (TCP_LISTEN's bit) and a socket id of zeros (every socket).
        asked = struct.pack("=BBBBI", socket.AF_INET, socket.IPPROTO_TCP, 0, 0, 1 << tcp_listen) + bytes(48)
        # nlmsghdr: NLM_F_REQUEST | NLM_F_DUMP (0x301), sequence 1.
        diag.sendto(struct.pack("=IHHII", 16 + len(asked), sock_diag_by_family, 0x301, 1, 0) + asked, (0, 0))
        found = None
        while True:
            data = diag.recv(65536)
            offset = 0
            while offset + 16 <= len(data):
                length, kind = struct.unpack_from("=IH", data, offset)
                if kind == nlmsg_done:
                    return found
                if kind == nlmsg_error:
                    raise OSError(f"sock_diag answered an error ({struct.unpack_from('=i', data, offset + 16)[0]})")
                if struct.unpack_from(">H", data, offset + 16 + 4)[0] == port:
                    found = struct.unpack_from("=I", data, offset + 16 + 60)[0]
                offset += (length + 3) & ~3


@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="the queue a listening socket holds is read through Linux's sock_diag; this platform "
                           "gives no such read, and the class and the queue listen is given hold the rule")
def test_the_kernel_holds_the_intake_socket_to_intake_listen_queue(tmp_path):
    """The queue Linux holds for the intake's listening socket: the
    INTAKE_LISTEN_QUEUE its listen was given, or net.core.somaxconn where
    that is lower, as listen(2) caps it."""
    one, storage = started(tmp_path)
    try:
        with open("/proc/sys/net/core/somaxconn") as f:
            most = int(f.read())
        try:
            queue = listen_queue(one._server.server_address[1])
        except PermissionError as e:
            pytest.skip(f"this host refuses a sock_diag socket ({e})")
        assert queue == min(ipfs_intake.INTAKE_LISTEN_QUEUE, most)
    finally:
        stop(one)


def test_a_network_the_intake_does_not_serve_is_answered_before_the_body_is_read(tmp_path):
    one, storage = started(tmp_path)
    try:
        status, _, data, unread = request(one, "POST", f"/payload/another/{REQUEST}/{CID}",
                                          {"Content-Length": str(len(BODY))}, BODY)
        assert (status, json.loads(data)) == (404, {"error": "unknown network another"})
        assert unread == BODY and storage.calls == []
    finally:
        stop(one)


def test_a_network_of_the_process_is_answered_503_before_its_body_is_read_until_it_is_served(tmp_path):
    """A network among the names the intake was made with, with no handle
    registered yet; then the same network once its handle registered, and
    a name not among them."""
    one, storage = started(tmp_path, networks=[NETWORK, "Polygon_Amoy"])
    later = Storage()
    try:
        path = f"/payload/polygon_amoy/{REQUEST}/{CID}"
        status, _, data, unread = request(one, "POST", path, {"Content-Length": str(len(BODY))}, BODY)
        assert (status, json.loads(data)) == (503, {"error": "network polygon_amoy is not served yet; try again"})
        assert unread == BODY and storage.calls == [] and later.calls == []
        status, _, data, unread = request(one, "POST", f"/payload/another/{REQUEST}/{CID}",
                                          {"Content-Length": str(len(BODY))}, BODY)
        assert (status, json.loads(data)) == (404, {"error": "unknown network another"})
        one.register_network("polygon_amoy", Contract(), later, LOGGER, Requests(Contract()))
        status, _, data, unread = request(one, "POST", path, {"Content-Length": str(len(BODY))}, BODY)
        assert (status, json.loads(data)) == PINNED
        assert unread == b"" and later.calls == [("add", BODY), ("provide", CID)] and storage.calls == []
    finally:
        stop(one)


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("network, names", [("bloxberg_testnet_pox20", ["bloxberg_testnet", "bloxberg_testnet_unsafe"]),
                                            ("polygon_amoy_unsafe_pox20", ["polygon_amoy_unsafe"])],
                         ids=["a network with an -unsafe twin", "an -unsafe network"])
def test_the_names_a_networks_handle_registers_at_the_intake(agent, network, names):
    """etny-node.intake_names, which gives the intake both the names of
    the process's networks at its making and the names each network's
    handle registers under: the runners' names of the network and of its
    -unsafe twin."""
    assert agent.intake_names(network) == names


class Unmined(Contract):
    """test_intake_cid's PoX, whose reads of the requests in `raising`
    (UNMINED by default) raise `error`, as a read of a request id the chain
    does not hold reverts or as an RPC that does not answer; its count of DO
    requests answers `requests` (UNMINED by default: the PoX holds the
    requests 0 to UNMINED - 1), or raises it where it is an exception.
    `unmined` counts the reads that raised, `counted` the reads of the
    count."""

    def __init__(self, raising=(UNMINED,), requests=UNMINED, error=None):
        super().__init__()
        self.raising, self.answer = set(raising), requests
        self.error = error or ValueError("execution reverted: idx invalid")
        self.unmined = self.counted = 0

    def caller(self):
        base, contract = super().caller(), self

        class Caller:
            def request_strings(self, do_req):
                if do_req in contract.raising:
                    contract.unmined += 1
                    raise contract.error
                return base.request_strings(do_req)

            def _getDORequest(self, do_req):
                if do_req in contract.raising:
                    contract.unmined += 1
                    raise contract.error
                return base._getDORequest(do_req)

            def _getDORequestsCount(self):
                contract.counted += 1
                if isinstance(contract.answer, Exception):
                    raise contract.answer
                return contract.answer
        return Caller()


def test_a_request_the_chain_does_not_hold_is_answered_404_before_its_body_is_read(tmp_path):
    one, storage = started(tmp_path, Unmined())
    try:
        status, _, data, unread = request(one, "POST", f"/payload/{NETWORK}/{UNMINED}/{CID}",
                                          {"Content-Length": str(len(BODY))}, BODY)
        assert (status, json.loads(data)) == (404, {"error": f"DO request {UNMINED} not found on chain"})
        assert unread == BODY and storage.calls == []
    finally:
        stop(one)


def test_uploads_waiting_for_the_chain_hold_no_permit_another_upload_needs(tmp_path, monkeypatch):
    monkeypatch.setattr(PayloadIntake, "CHAIN_RETRY_SECONDS", 0.05)
    contract = Unmined()
    one, storage = started(tmp_path, contract, chain_wait_seconds=1.0, max_chain_reads=2)
    try:
        waiting = [in_thread(post, one, NETWORK, UNMINED, CID, BODY) for _ in range(2)]
        wait_for(lambda: contract.unmined >= 4)
        assert post(one, NETWORK, REQUEST, CID, BODY) == PINNED
        assert all(thread.is_alive() for thread, _ in waiting)
        for thread, answers in waiting:
            thread.join(10)
            assert answers == [(404, {"error": f"DO request {UNMINED} not found on chain"})]
    finally:
        stop(one)


@pytest.mark.parametrize("signature", [None, "ab" * 65], ids=["the metadata's read", "the owner's read"])
def test_a_request_the_pox_does_not_hold_is_answered_404_after_its_chain_wait_and_one_read_of_the_count(
        tmp_path, monkeypatch, caplog, signature):
    monkeypatch.setattr(PayloadIntake, "CHAIN_RETRY_SECONDS", 0.05)
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    contract = Unmined()
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.3)
    try:
        begun = time.monotonic()
        assert post(one, NETWORK, UNMINED, CID, BODY, signature=signature) == (
            404, {"error": f"DO request {UNMINED} not found on chain"})
        assert 0.3 <= time.monotonic() - begun < 0.3 + 0.05 + 1
        assert contract.unmined >= 2 and contract.counted == 1 and storage.calls == []
        assert (f"[intake] {NETWORK} request {UNMINED}: not on chain (the PoX holds {UNMINED} DO requests); "
                f"refusing {CID}") in logged(caplog)
    finally:
        stop(one)


@pytest.mark.parametrize("signature", [None, "ab" * 65], ids=["the metadata's read", "the owner's read"])
def test_a_request_whose_reads_and_the_count_raise_to_the_end_of_its_chain_wait_is_answered_503(
        tmp_path, monkeypatch, caplog, signature):
    """An RPC that raises at every read."""
    monkeypatch.setattr(PayloadIntake, "CHAIN_RETRY_SECONDS", 0.05)
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    failure = OSError("the RPC did not answer")
    contract = Unmined(raising=[REQUEST, UNMINED], requests=failure, error=failure)
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.3)
    try:
        for request_id in (REQUEST, UNMINED):
            assert post(one, NETWORK, request_id, CID, BODY, signature=signature) == SILENT
            assert (f"[intake] {NETWORK} request {request_id}: a chain read did not answer within 0.3s and its "
                    f"count of DO requests did not answer (OSError); {CID} answered 503") in logged(caplog)
        assert contract.counted == 2 and storage.calls == [] and one._chain_reads._free == 32
    finally:
        stop(one)


def test_a_request_below_the_count_whose_read_raises_to_the_end_of_its_chain_wait_is_answered_503_before_its_body(
        tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(PayloadIntake, "CHAIN_RETRY_SECONDS", 0.05)
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    contract = Unmined(raising=[REQUEST], error=OSError("the RPC did not answer"))
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.3)
    try:
        status, _, data, unread = request(one, "POST", f"/payload/{NETWORK}/{REQUEST}/{CID}",
                                          {"Content-Length": str(len(BODY))}, BODY)
        assert (status, json.loads(data)) == SILENT
        assert unread == BODY and contract.unmined >= 2 and contract.counted == 1 and storage.calls == []
        assert (f"[intake] {NETWORK} request {REQUEST}: a chain read did not answer within 0.3s and the PoX holds "
                f"{UNMINED} DO requests; {CID} answered 503") in logged(caplog)
    finally:
        stop(one)


class Held(Unmined):
    """Unmined whose metadata read of request REQUEST waits for the Event
    `gate` once it began, holding its permit; `holding` is set then."""

    def __init__(self):
        super().__init__()
        self.gate, self.holding = threading.Event(), threading.Event()

    def caller(self):
        base, contract = super().caller(), self

        class Caller:
            def request_strings(self, do_req):
                if do_req == REQUEST:
                    contract.holding.set()
                    contract.gate.wait(10)
                return base.request_strings(do_req)

            def _getDORequestsCount(self):
                return base._getDORequestsCount()
        return Caller()


def test_a_count_that_gets_no_permit_within_chain_retry_seconds_is_answered_503(tmp_path, monkeypatch, caplog):
    """The request's read raised; the one permit is then held by another
    request's read to past the request's chain wait and the count's wait."""
    monkeypatch.setattr(PayloadIntake, "CHAIN_RETRY_SECONDS", 0.1)
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    contract = Held()
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.3, max_chain_reads=1)
    try:
        begun = time.monotonic()
        waiting = in_thread(post, one, NETWORK, UNMINED, CID, BODY)
        wait_for(lambda: contract.unmined >= 1)
        holding = in_thread(post, one, NETWORK, REQUEST, CID, BODY)
        assert contract.holding.wait(10)
        waiting[0].join(10)
        assert waiting[1] == [SILENT] and contract.counted == 0
        assert 0.3 + 0.1 <= time.monotonic() - begun < 0.3 + 0.1 + 0.5
        assert (f"[intake] {NETWORK} request {UNMINED}: a chain read did not answer within 0.3s and no chain read "
                f"of the intake's came free for its count of DO requests; {CID} answered 503") in logged(caplog)
        contract.gate.set()
        holding[0].join(10)
        assert holding[1] == [PINNED]
    finally:
        contract.gate.set()
        stop(one)


def test_no_permit_of_the_chain_reads_within_the_chain_wait_is_answered_503(tmp_path):
    contract = Contract()
    one, storage = started(tmp_path, contract, chain_wait_seconds=0.2, max_chain_reads=1)
    try:
        assert one._chain_reads.take(0)
        begun = time.monotonic()
        assert post(one, NETWORK, REQUEST, CID, BODY) == (
            503, {"error": "the intake reads the chain for as many requests as it holds; try again"})
        assert 0.2 <= time.monotonic() - begun < 5 and contract.reads == [] and storage.calls == []
        one._chain_reads.give()
    finally:
        stop(one)


class Paced(io.RawIOBase):
    """A body as a connection delivers it: `piece` bytes of `data` every
    `gap` seconds, read1 answering one piece at most; after `data`, nothing
    (b''), or, where `hold` is an Event, a read that waits for it first.
    `delivered` counts the bytes given; `reading` is set at the first
    read."""

    def __init__(self, data, piece, gap, hold=None):
        super().__init__()
        self.data, self.piece, self.gap, self.hold = data, piece, gap, hold
        self.delivered = 0
        self.reading = threading.Event()

    def read1(self, n=-1):
        self.reading.set()
        if self.delivered >= len(self.data):
            if self.hold is not None:
                self.hold.wait(10)
            return b""
        time.sleep(self.gap)
        piece = self.data[self.delivered:self.delivered + min(n, self.piece)]
        self.delivered += len(piece)
        return piece


class NamingTwo(Contract):
    """test_intake_cid's PoX whose request REQUEST names CID and `other`."""

    def __init__(self, other):
        super().__init__()
        self.other = other

    def caller(self):
        contract = self

        class Caller:
            def request_strings(self, do_req):
                contract.reads.append("request_strings")
                return ("0x", "v3:tree:etny-pynithy-testnet:compose:challenge:cert", f"v3:{CID}:{contract.other}",
                        "v3:", "")
        return Caller()


def test_a_body_slower_than_the_least_rate_is_answered_408(tmp_path):
    other = utils.unixfs_cid(b"x" * 1_000)
    one, storage = started(tmp_path, NamingTwo(other), max_bodies=2, max_bytes=1_000, read_seconds=0.5,
                           body_bytes_per_second=100)
    try:
        slow = []
        for _ in range(2):
            reader = Paced(b"x" * 1_000, 1, 0.05)
            slow.append((reader, *in_thread(post, one, NETWORK, REQUEST, other, b"x" * 1_000, reader=reader)))
        wait_for(lambda: all(reader.delivered >= 1 for reader, _, _ in slow))
        assert post(one, NETWORK, REQUEST, CID, BODY) == PINNED
        assert all(thread.is_alive() for _, thread, _ in slow)
        begun = time.monotonic()
        for reader, thread, answers in slow:
            thread.join(10)
            assert answers == [(408, {"error": "the body arrived slower than 100 bytes a second"})]
            assert reader.delivered < 100
        assert time.monotonic() - begun < 3 and one._body_bytes == 0
    finally:
        stop(one)


def test_the_mark_of_an_upload_is_taken_after_its_body(tmp_path):
    one, storage = started(tmp_path)
    try:
        hold = threading.Event()
        reader = Paced(b"", 1, 0, hold)
        thread, answers = in_thread(post, one, NETWORK, REQUEST, CID, BODY, reader=reader)
        assert reader.reading.wait(10)
        assert post(one, NETWORK, REQUEST, CID, BODY) == PINNED
        hold.set()
        thread.join(10)
        assert answers == [(400, {"error": "the body ended before its Content-Length"})]
    finally:
        stop(one)


BODIES = [f"payload {index} of a request".encode() for index in range(3)]
CIDS = [utils.unixfs_cid(body) for body in BODIES]


class Naming(Contract):
    """test_intake_cid's PoX whose request REQUEST names the CIDS in its
    code metadata."""

    def caller(self):
        base, contract = super().caller(), self

        class Caller:
            def request_strings(self, do_req):
                contract.reads.append("request_strings")
                return ("0x", "v3:tree:etny-pynithy-testnet:compose:challenge:cert", "v3:" + ":".join(CIDS), "v3:",
                        "")
        return Caller()


class Holding(Storage):
    """test_intake_cid's Kubo whose add of a CID in `gates` waits for its
    Event; `waiting` counts the adds that wait."""

    def __init__(self, gates):
        super().__init__()
        self.gates = gates
        self.waiting = 0

    def add_bytes_raw(self, body, name):
        gate = self.gates.get(utils.unixfs_cid(body))
        if gate is not None:
            self.waiting += 1
            gate.wait(10)
        return super().add_bytes_raw(body, name)


def test_the_body_bytes_held_stay_within_their_count_until_the_adds_end(tmp_path):
    gates = {CIDS[0]: threading.Event(), CIDS[1]: threading.Event()}
    storage = Holding(gates)
    length = len(BODIES[0])
    one, _ = started(tmp_path, Naming(), storage, max_bodies=2, max_bytes=length)
    try:
        first = in_thread(post, one, NETWORK, REQUEST, CIDS[0], BODIES[0])
        second = in_thread(post, one, NETWORK, REQUEST, CIDS[1], BODIES[1])
        wait_for(lambda: storage.waiting == 2)
        assert one._body_bytes == 2 * length == one.body_bytes_max
        assert post(one, NETWORK, REQUEST, CIDS[2], BODIES[2]) == (
            503, {"error": "the intake holds as many body bytes as it takes; try again"})
        assert one._body_bytes == 2 * length
        gates[CIDS[0]].set()
        first[0].join(10)
        assert first[1] == [(200, {"status": "pinned", "cid": CIDS[0]})] and one._body_bytes == length
        assert post(one, NETWORK, REQUEST, CIDS[2], BODIES[2]) == (200, {"status": "pinned", "cid": CIDS[2]})
        gates[CIDS[1]].set()
        second[0].join(10)
        assert second[1] == [(200, {"status": "pinned", "cid": CIDS[1]})] and one._body_bytes == 0
    finally:
        stop(one)


def test_the_uploads_of_a_request_in_flight_count_against_its_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(ipfs_intake, "OWNER_SIGNED_PAYLOADS_PER_REQUEST", 1)
    gates = {CIDS[0]: threading.Event()}
    storage = Holding(gates)
    one, _ = started(tmp_path, Naming(), storage)
    try:
        first = in_thread(post, one, NETWORK, REQUEST, CIDS[0], BODIES[0])
        wait_for(lambda: storage.waiting == 1)
        assert post(one, NETWORK, REQUEST, CIDS[1], BODIES[1]) == (
            429, {"error": "the request has 1 payloads lodged or in flight already"})
        gates[CIDS[0]].set()
        first[0].join(10)
        assert first[1] == [(200, {"status": "pinned", "cid": CIDS[0]})]
        assert post(one, NETWORK, REQUEST, CIDS[1], BODIES[1]) == (
            429, {"error": "the request has 1 payloads lodged already"})
    finally:
        stop(one)


class Lagging(Contract):
    """test_intake_cid's PoX whose reads raise until `seconds` after it was
    made, as an RPC that does not show the request yet answers, and name
    the CID of `named` after it."""

    def __init__(self, seconds, named):
        super().__init__()
        self.shown = time.monotonic() + seconds
        self.named = utils.unixfs_cid(named)

    def caller(self):
        contract = self

        class Caller:
            def request_strings(self, do_req):
                contract.reads.append("request_strings")
                if time.monotonic() < contract.shown:
                    raise ValueError("execution reverted: idx invalid")
                return ("0x", "v3:tree:etny-pynithy-testnet:compose:challenge:cert", f"v3:{contract.named}", "v3:",
                        "")
        return Caller()


def test_a_body_after_a_chain_wait_counts_its_time_from_its_first_read(tmp_path, monkeypatch):
    monkeypatch.setattr(PayloadIntake, "CHAIN_RETRY_SECONDS", 0.05)
    data = bytes(range(256)) * 2
    one, storage = started(tmp_path, Lagging(0.6, data), chain_wait_seconds=3, read_seconds=0.2,
                           body_bytes_per_second=1_000)
    try:
        reader = Paced(data, 50, 0.02)
        begun = time.monotonic()
        assert post(one, NETWORK, REQUEST, utils.unixfs_cid(data), data, reader=reader) == (
            200, {"status": "pinned", "cid": utils.unixfs_cid(data)})
        assert time.monotonic() - begun > 0.6 + 0.2
    finally:
        stop(one)


def head(path=f"/payload/{NETWORK}/{REQUEST}/{CID}", length=len(BODY)):
    """The request's line and headers of an upload of `length` bytes."""
    return (f"POST {path} HTTP/1.1\r\nHost: intake\r\nContent-Length: {length}\r\n\r\n").encode("latin-1")


class Slow(Storage):
    """test_intake_cid's Kubo whose add lasts `seconds`."""

    def __init__(self, seconds):
        super().__init__()
        self.seconds = seconds

    def add_bytes_raw(self, body, name):
        time.sleep(self.seconds)
        return super().add_bytes_raw(body, name)


def test_an_add_that_lasts_past_the_headers_bound_is_answered_and_its_connection_not_shut_down(tmp_path):
    one, storage = started(tmp_path, storage=Slow(0.6), header_seconds=0.2)
    try:
        connection = Connection(head() + BODY)
        one._server.RequestHandlerClass(connection, ("127.0.0.1", 1), one._server)
        assert bytes(connection.sent).startswith(b"HTTP/1.0 200 ")
        assert not hasattr(connection, "shut")
    finally:
        stop(one)


class Stalled(Connection):
    """A connection that sends the lines of `lines` and then nothing: the
    next read of a line waits until the connection is shut down, and then
    reads the end of the connection (b''), as a socket's read does."""

    def __init__(self, lines):
        super().__init__(b"")
        self.lines = list(lines)
        self.closed = threading.Event()

    def makefile(self, mode, *args, **kwargs):
        connection = self

        class Lines(Reader):
            def readline(self, *args):
                if connection.lines:
                    return connection.lines.pop(0)
                connection.closed.wait(10)
                return b""
        return Lines(b"")

    def shutdown(self, how):
        self.shut = how
        self.closed.set()


@pytest.mark.parametrize("lines", [[], [f"POST /payload/{NETWORK}/{REQUEST}/{CID} HTTP/1.1\r\n".encode()],
                                   [f"POST /payload/{NETWORK}/{REQUEST}/{CID} HTTP/1.1\r\n".encode(),
                                    b"Host: intake\r\n"]],
                         ids=["the request line", "the headers", "the rest of the headers"])
def test_a_line_or_headers_slower_than_their_bound_end_with_the_connection_shut_down(tmp_path, lines):
    one, storage = started(tmp_path, header_seconds=0.2)
    try:
        connection = Stalled(lines)
        begun = time.monotonic()
        one._server.RequestHandlerClass(connection, ("127.0.0.1", 1), one._server)
        assert connection.shut == socket.SHUT_RDWR and 0.2 <= time.monotonic() - begun < 5
        assert storage.calls == []
    finally:
        stop(one)


@pytest.mark.skipif(not hasattr(_socket, "socketpair"),
                    reason="this platform makes a socket pair through socket.connect (a TCP pair), which the "
                           "suite's guard refuses; the stand-in Stalled holds that the timer shuts the connection "
                           "down")
def test_the_shutdown_ends_a_read_of_a_real_socket(tmp_path):
    one, storage = started(tmp_path, header_seconds=0.3)
    server_side, client_side = socket.socketpair()
    try:
        client_side.sendall(f"POST /payload/{NETWORK}/{REQUEST}/{CID} HTTP/1.1\r\n".encode())
        thread = threading.Thread(target=one._server.RequestHandlerClass,
                                  args=(server_side, ("socket pair", 0), one._server), daemon=True)
        begun = time.monotonic()
        thread.start()
        thread.join(10)
        assert not thread.is_alive() and 0.3 <= time.monotonic() - begun < 5
        assert storage.calls == []
    finally:
        client_side.close()
        server_side.close()
        stop(one)


def test_an_unsigned_upload_past_the_payloads_of_one_request_is_refused_before_the_chain_is_read(tmp_path,
                                                                                                 monkeypatch):
    monkeypatch.setattr(ipfs_intake, "OWNER_SIGNED_PAYLOADS_PER_REQUEST", 1)
    contract = Contract()
    one, storage = started(tmp_path, contract)
    try:
        one.ledger.add(NETWORK, REQUEST, utils.unixfs_cid(b"an earlier payload"))
        assert post(one, NETWORK, REQUEST, CID, BODY) == (429, {"error": "the request has 1 payloads lodged already"})
        assert contract.reads == []
    finally:
        stop(one)


@pytest.mark.parametrize("signature", ["0x1234", "0x" + "ab" * 64, "ab" * 66, "0x" + "zz" * 65],
                         ids=["two bytes", "64 bytes", "66 bytes", "no hex"])
def test_a_signature_that_is_no_65_bytes_of_hex_is_refused_before_any_chain_read(tmp_path, signature):
    contract = Contract()
    one, storage = started(tmp_path, contract)
    try:
        assert post(one, NETWORK, REQUEST, CID, BODY, signature=signature) == (
            403, {"error": "the signature is not the request owner's"})
        assert contract.reads == [] and storage.calls == []
    finally:
        stop(one)


class Unnamed(Contract):
    """A request whose metadata names no payload; its metadata reads are
    recorded."""

    def caller(self):
        contract = self

        class Caller:
            def request_strings(self, do_req):
                contract.reads.append("request_strings")
                return ("0x", "v3:tree:etny-pynithy-testnet:compose:challenge:cert", "v3:", "v3:", "")
        return Caller()


def test_an_unsigned_upload_the_metadata_does_not_name_is_refused_after_that_read_alone_before_its_body(tmp_path):
    contract = Unnamed()
    one, storage = started(tmp_path, contract)
    try:
        reader = io.BytesIO(BODY)
        assert post(one, NETWORK, REQUEST, CID, BODY, reader=reader) == (
            403, {"error": "the DO request does not name this cid"})
        assert contract.reads == ["request_strings"] and reader.tell() == 0 and storage.calls == []
        assert one._in_flight == set() and one._counted == set() and one._body_bytes == 0
    finally:
        stop(one)


class Silent(Connection):
    """A connection that sends nothing: a read on it waits for the time-out
    the handler set on it and then raises socket.timeout, as a socket with
    that time-out does."""

    def makefile(self, mode, *args, **kwargs):
        connection = self

        class Lines:
            def readline(self, *args):
                raise socket.timeout(f"no byte within {connection.timeout} s")

            def read1(self, *args):
                raise socket.timeout(f"no byte within {connection.timeout} s")

            def close(self):
                pass
        return Lines()


def test_a_connection_that_sends_nothing_is_ended_at_the_read_bound(tmp_path):
    one, storage = started(tmp_path, read_seconds=7)
    try:
        connection = Silent(b"")
        one._server.RequestHandlerClass(connection, ("127.0.0.1", 1), one._server)
        assert connection.timeout == 7
        assert connection.sent == bytearray() and storage.calls == []
    finally:
        stop(one)


def test_a_body_whose_read_waits_past_the_read_bound_is_ended_with_no_answer(tmp_path):
    one, storage = started(tmp_path)

    class Waiting(io.RawIOBase):
        def read1(self, n=-1):
            raise socket.timeout("no byte within the read bound")

    try:
        assert post(one, NETWORK, REQUEST, CID, BODY, reader=Waiting()) == (None, None)
        assert storage.calls == [] and one._body_bytes == 0 and one._in_flight == set()
    finally:
        stop(one)
