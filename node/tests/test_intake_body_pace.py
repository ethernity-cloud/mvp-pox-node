"""A body's time and room at the payload intake
(ipfs_intake.PayloadIntake.upload; config.py IPFS_INTAKE_BODY_BYTES_PER_SECOND,
IPFS_INTAKE_READ_SECONDS, IPFS_INTAKE_MAX_BODIES, IPFS_INTAKE_MAX_BYTES).
The least rate is held from the body's first read and over a recent
window: at every piece, the bytes delivered since each of two marks of the
body's pace are held to the least rate times the seconds since that mark
less read_seconds, and the newer mark moves to a piece that comes
read_seconds or more after it. A piece that finds no room is answered 503.

Driven through PayloadIntake.upload, the function the handler calls, with
readers that deliver a body at a set pace (test_intake_bounds Paced), on
the real clock with the figures set small. The read's time-out is a
socket's and is not run here (test_intake_bounds runs it). The same on
Windows and on POSIX."""
import io
import threading
import time

import utils
from intake_requests import post
from test_intake_bounds import Paced, in_thread, started, stop, wait_for
from test_intake_cid import NETWORK, REQUEST, Contract

NO_ROOM = (503, {"error": "the intake holds as many body bytes as it takes; try again"})
HONEST = b"an honest payload " * 12
FURTHER = b"a further payload, thirty bytes"
STEADY = [bytes([index]) * 300 for index in range(2)]
LARGEST = [bytes([index]) * 1_000 for index in range(2)]


def pinned(data):
    return 200, {"status": "pinned", "cid": utils.unixfs_cid(data)}


class Naming(Contract):
    """test_intake_cid's PoX whose request REQUEST names, in its code
    metadata, the CIDs of the bodies these tests upload."""

    def caller(self):
        contract = self
        names = [utils.unixfs_cid(data) for data in [HONEST, FURTHER] + STEADY + LARGEST]

        class Caller:
            def _getDORequestMetadata(self, do_req):
                contract.reads.append("_getDORequestMetadata")
                return "0x", "v3:tree:etny-pynithy-testnet:compose:challenge:cert", ":".join(["v3"] + names), "v3:", ""
        return Caller()


class Burst(io.RawIOBase):
    """A body that gives `burst` bytes of `data` at its first read and then
    one byte every `gap` seconds; the moment of each piece is appended to
    `times`."""

    def __init__(self, data, burst, gap):
        super().__init__()
        self.data, self.burst, self.gap = data, burst, gap
        self.delivered = 0
        self.times = []

    def read1(self, n=-1):
        if self.delivered:
            time.sleep(self.gap)
            piece = self.data[self.delivered:self.delivered + 1]
        else:
            piece = self.data[:min(n, self.burst)]
        self.delivered += len(piece)
        self.times.append(time.monotonic())
        return piece


def test_a_body_below_the_least_rate_over_the_window_is_ended(tmp_path):
    read = 0.3
    one, storage = started(tmp_path, Naming(), max_bodies=2, max_bytes=1_000, read_seconds=read,
                           body_bytes_per_second=100)
    try:
        slow = []
        for data in LARGEST:
            reader = Burst(data, 960, read - 0.05)
            slow.append((reader, *in_thread(post, one, NETWORK, REQUEST, utils.unixfs_cid(data), data,
                                            reader=reader)))
        wait_for(lambda: all(reader.delivered >= 960 for reader, _, _ in slow))
        assert post(one, NETWORK, REQUEST, utils.unixfs_cid(HONEST), HONEST) == NO_ROOM
        for reader, thread, answers in slow:
            thread.join(30)
            assert answers == [(408, {"error": "the body arrived slower than 100 bytes a second"})]
            # Ended at its last piece, within four reads' time of its burst.
            assert reader.times[-1] - reader.times[0] < 4 * read
        assert one._body_bytes == 0
        assert post(one, NETWORK, REQUEST, utils.unixfs_cid(HONEST), HONEST) == pinned(HONEST)
    finally:
        stop(one)


def test_the_window_ends_no_body_that_keeps_the_rate_steadily_or_in_bursts(tmp_path):
    """The other side of the window's rule."""
    one, storage = started(tmp_path, Naming(), read_seconds=0.3, body_bytes_per_second=100)
    try:
        for data, (piece, gap) in zip(STEADY, [(11, 0.1), (25, 0.2)]):
            begun = time.monotonic()
            assert post(one, NETWORK, REQUEST, utils.unixfs_cid(data), data, reader=Paced(data, piece, gap)) == (
                pinned(data))
            # Several windows of 0.6 s.
            assert time.monotonic() - begun > 2.0
    finally:
        stop(one)


class Last(Paced):
    """Paced, whose last piece waits for the Event `gate`."""

    def __init__(self, data, piece, gap, gate):
        super().__init__(data, piece, gap)
        self.gate = gate

    def read1(self, n=-1):
        if len(self.data) - self.delivered <= self.piece:
            self.gate.wait(10)
        return super().read1(n)


def test_a_piece_that_finds_no_room_in_the_count_is_answered_503_and_taken_once_room_is_made(tmp_path):
    """A piece is answered 503 while the count holds no room for it and is
    taken once room is made."""
    one, storage = started(tmp_path, Naming(), max_bodies=2, max_bytes=1_000, read_seconds=1.0,
                           body_bytes_per_second=1_000)
    try:
        gates, bodies = [threading.Event(), threading.Event()], []
        for data, gate in zip(LARGEST, gates):
            reader = Last(data, 110, 0.1, gate)
            bodies.append((reader, *in_thread(post, one, NETWORK, REQUEST, utils.unixfs_cid(data), data,
                                              reader=reader)))
        wait_for(lambda: all(reader.delivered == 990 for reader, _, _ in bodies))
        assert one._body_bytes == 1_980
        for _ in range(3):
            assert post(one, NETWORK, REQUEST, utils.unixfs_cid(FURTHER), FURTHER) == NO_ROOM
        for (reader, thread, answers), gate in zip(bodies, gates):
            gate.set()
            thread.join(10)
            assert answers == [pinned(reader.data)]
            if reader.data == LARGEST[0]:
                assert post(one, NETWORK, REQUEST, utils.unixfs_cid(FURTHER), FURTHER) == pinned(FURTHER)
    finally:
        stop(one)
