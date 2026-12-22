"""Storage.fetch_file: an order's challenge, code or input is asked of the
node's own Kubo at once and of the gateway beside it from
FILE_GATEWAY_FROM_SECONDS on, one try of the gateway at a time, each waiting
FILE_GATEWAY_WAIT_SECONDS; the first whole file whose bytes give its CID is
taken; a refusal of content, a bound in bytes and Kubo's own copy of other
bytes end the fetch; every other end is tried again over each source until
the deadline, the validators' nodes dialled between two tries of Kubo. The
Storage is built without its network setup; its Kubo get
(_download_through_kubo), its gateway try (fetch_ipfs_content) and the add
and pin of a gateway's file (_post_download_processing) are stand-ins, and
the figures of time are cut to fractions of a second. An order whose get
times out three times and then answers starts (the run of test_order_run
with this Storage)."""
import logging
import threading
import time

import pytest
import requests

import utils
from test_order_run import CHALLENGE_TEXT, CODE, CODE_BYTES, INPUT, agent, order_node, run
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
    s.connected = True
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

    def through_gateway(cid, output, kind, tries=5, deadline=None, limit=None, wait=60):
        tries_ = tries_of["gateway"] = tries_of.get("gateway", 0) + 1
        s.calls.append(("gateway", tries_, time.monotonic() - s.began))
        assert kind == FILE_KIND and tries == 1 and wait == s.FILE_GATEWAY_WAIT_SECONDS
        gateway(tries_, cid, output, limit, wait)

    tries_of = {}
    s._download_through_kubo = through_kubo
    s.fetch_ipfs_content = through_gateway
    s._post_download_processing = lambda cid, path: (s.pinned.append(cid), s.cache.add(cid))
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
    s.connected = False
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
def test_a_refusal_and_a_bound_of_either_source_end_the_fetch(tmp_path, source, refusal):
    def refusing(*args):
        raise refusal

    s = storage(tmp_path, refusing if source == "kubo" else (lambda *a: silent(*a)),
                gateway=refusing if source == "gateway" else silent)
    with pytest.raises(type(refusal)):
        s.fetch_file(CID, time.monotonic() + 5, FetchLimit(1000, "bound"))
    assert not (tmp_path / CID).exists()
    assert len([call for call in s.calls if call[0] == source]) == 1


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
    node._EtnyPoXNode__maybe_sync_ipfs_peers = lambda: dialled.append(node._EtnyPoXNode__last_ipfs_peer_sync_at)
    run(node)
    assert results == [] and events[-1][0] == "start"
    assert asked.count(CODE) == 4 and dialled == [0, 0, 0]
    assert (base / CODE).read_bytes() == CODE_BYTES
