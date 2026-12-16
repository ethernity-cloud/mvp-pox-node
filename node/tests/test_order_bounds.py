"""An order's bounds in time and in bytes (etny-node.py __run_order,
__fetch_deadline, __order_limits, __pull_enclave_images; utils.time_left,
read_within, FetchLimit, BoundReached, _closing_reads, unpack_archive,
Storage.download_many; swift_stream_service.SwiftStreamService.within and
_StorePool).

Time: on a PoX 2.0 network one deadline of ORDER_START_SECONDS counts from
the order's begin and bounds every step up to the enclaves' start; on any
other network the fetches end ORDER_FETCH_SECONDS from the order's begin
and the start's deadline counts ORDER_START_SECONDS from the end of the
fetches. A step the deadline ends closes the order then: a fetch, a call of
the object store, the registry image's pull. A get whose body keeps
arriving, and one whose read waits on its socket, end at the deadline.
Bytes: every get of an order has a bound counted on the bytes it writes, the
answer an archive Kubo or the gateway gives and the content its unpack
writes, never on a size a root or a header states; a get that reaches it is
ended, what it staged removed, and the order refused with a text that names
the object and the bound. A fetch of a tree ended at its deadline or its
bound releases the pin it made, and one ended at its deadline asks for the
tree's hold (Storage.hold_tree) first.

Driven on stand-ins for Kubo, the gateway, the object store's client,
docker and the chain, the clock moved by hand where a test says so
(time.monotonic patched); what these tests show is the same on Windows and
on POSIX: the socket the deadline's timer ends is a stand-in, and how a
real socket's read returns after a shutdown is not shown here."""
import os
import tarfile
import threading
import time
from types import SimpleNamespace

import pytest

import swift_stream_service
import utils
from tar_answers import CID, LOGGER, Response, answering_storage, archive, place
from test_order_bucket import BUCKET, Client, bucket_node, failed
from test_order_run import (CHALLENGE, CODE, COMPOSE, INPUT, ORDER, TREE, CHALLENGE_TEXT, EnvironmentStarted, agent,
                            order_node, run)

STARTED_LATE = "the enclave environment did not start within 900 s"
# The largest size a ustar header states, 8 GiB less one byte: a root's
# stated size.
STATED = 8 ** 11 - 1


def storage_on(base, **answers):
    """tar_answers.answering_storage on `base`, whose Kubo calls wait 30 s
    (IPFS_TIMEOUT)."""
    s, calls = answering_storage(base, **answers)
    s.ipfs_timeout = 30
    return s, calls


def clock_at(monkeypatch, start):
    """A clock for time.monotonic, at `start`: a list whose one item a test
    moves."""
    clock = [start]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    return clock


# ---------------------------------------------------------------- time

def test_time_left_answers_the_seconds_left_and_raises_once_none_are():
    assert utils.time_left(None, "a step") == float("inf")
    assert 0 < utils.time_left(time.monotonic() + 5, "a step") <= 5
    with pytest.raises(utils.DeadlinePassed, match="^a step: the deadline passed$"):
        utils.time_left(time.monotonic(), "a step")


def test_a_read_is_waited_for_until_the_deadline_alone_and_its_answer_or_error_is_given():
    assert utils.read_within(lambda: 7, time.monotonic() + 5, "a read") == 7
    with pytest.raises(KeyError):
        utils.read_within(lambda: {}["x"], time.monotonic() + 5, "a read")
    release = threading.Event()
    begun = time.monotonic()
    with pytest.raises(utils.DeadlinePassed, match="^the order's read"):
        utils.read_within(lambda: release.wait(30), time.monotonic() + 0.2, "the order's read")
    assert time.monotonic() - begun < 5
    release.set()


class Endless:
    """A streamed body whose reads give `block` for ever, each read taking
    `pause` seconds; the socket of its connection is a stand-in whose
    shutdown is recorded."""

    def __init__(self, block, pause):
        self.block, self.pause = block, pause
        self.decode_content = False
        self.shut = []
        self.connection = SimpleNamespace(sock=self)

    def read(self, size):
        time.sleep(self.pause)
        return self.block

    def shutdown(self, how):
        self.shut.append(how)


class Waiting:
    """A streamed body whose one read waits on its socket until the socket
    is shut down, and then ends, as a read of a socket shut down for
    reading does."""

    def __init__(self):
        self.decode_content = False
        self.down = threading.Event()
        self.connection = SimpleNamespace(sock=self)

    def read(self, size):
        if not self.down.wait(30):
            raise AssertionError("the read was not ended")
        return b""

    def shutdown(self, how):
        self.down.set()


def streamed(raw):
    """A requests response over the body `raw`."""
    response = Response(b"")
    response.raw = raw
    return response


@pytest.fixture
def socket_shutdown(monkeypatch):
    """socket.socket.shutdown of a stand-in socket calls its own shutdown."""
    real = utils.socket.socket.shutdown
    monkeypatch.setattr(utils.socket.socket, "shutdown",
                        lambda sock, how: sock.shutdown(how) if not isinstance(sock, utils.socket.socket)
                        else real(sock, how))


def test_a_get_whose_answer_keeps_arriving_is_ended_at_the_deadline_and_leaves_nothing(tmp_path, socket_shutdown):
    destination, sentinel, outside = place(tmp_path)
    header = answer_of(STATED, b"", 0).__next__()
    parts = iter([header])

    class Body(Endless):
        def read(self, size):
            return next(parts, None) or super().read(size)

    body = Body(b"\0" * 4096, 0.01)
    s, calls = storage_on(destination.parent)
    s._api_call = lambda command, params=None, stream=False, **kwargs: streamed(body)
    begun = time.monotonic()
    with pytest.raises(utils.DeadlinePassed):
        s._download_from_local_ipfs(CID, str(destination), utils.FILE_KIND, time.monotonic() + 0.3)
    assert time.monotonic() - begun < 5
    assert sorted(os.listdir(destination.parent)) == ["sentinel"]


def test_a_get_whose_read_waits_on_its_socket_is_ended_when_the_deadline_passes(tmp_path, socket_shutdown):
    destination, sentinel, outside = place(tmp_path)
    body = Waiting()
    s, calls = storage_on(destination.parent)
    s._http_request_with_retry = lambda method, url, **kwargs: streamed(body)
    begun = time.monotonic()
    with pytest.raises(utils.DeadlinePassed):
        s.fetch_ipfs_content(CID, str(destination), utils.FILE_KIND, deadline=time.monotonic() + 0.3)
    assert 0.25 < time.monotonic() - begun < 5
    assert body.down.is_set()
    assert sorted(os.listdir(destination.parent)) == ["sentinel"]


def test_the_gateways_tries_and_the_waits_between_them_take_what_is_left_of_the_deadline(monkeypatch):
    """Each try of 50 waits at most what is left of a deadline 1,000 s away,
    and the waits between them, 1 s doubling, are cut to what is left: the
    tenth wait (512 s) is cut to 489 s, ends at the deadline, and no try
    follows it."""
    s = utils.Storage.__new__(utils.Storage)
    s.logger = LOGGER
    clock = clock_at(monkeypatch, 0.0)
    asked, slept = [], []

    def get(url, **kwargs):
        asked.append((clock[0], kwargs["timeout"]))
        raise utils.requests.exceptions.ConnectionError("no answer")

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += seconds

    s.session = SimpleNamespace(get=get)
    monkeypatch.setattr(utils.time, "sleep", sleep)
    with pytest.raises(utils.DeadlinePassed):
        s._http_request_with_retry("get", "https://gw.example/ipfs/x", max_retries=50, deadline=1000.0, timeout=60)
    assert all(timeout == min(60, 1000.0 - at) for at, timeout in asked)
    assert clock[0] == 1000.0 and slept[-1] == 1000.0 - sum(slept[:-1])


def test_a_fetch_whose_deadline_passes_between_attempts_makes_no_further_attempt(tmp_path, monkeypatch):
    s, calls = storage_on(tmp_path)
    attempts = []
    clock = clock_at(monkeypatch, 1000.0)

    def fails(data, kind, made, timed_out, deadline, limit):
        attempts.append((deadline, limit))
        clock[0] += 50
        raise utils.BrokenAnswer("no whole archive")

    s.download = fails
    monkeypatch.setattr(utils.time, "sleep", lambda seconds: None)
    with pytest.raises(utils.DeadlinePassed):
        s.download_many([CID], utils.FILE_KIND, attempts=5, delay=3, deadline=1120.0)
    assert len(attempts) == 3 and all(deadline == 1120.0 for deadline, _ in attempts)


@pytest.mark.parametrize("ending", [utils.DeadlinePassed("the fetch: the deadline passed"),
                                    utils.BoundReached(CID, "its image tree holds more than 1 bytes")],
                         ids=["the deadline", "the bound"])
def test_a_tree_fetch_ended_at_its_deadline_is_held_and_one_ended_at_its_bound_is_not_and_both_release_their_pin(
        tmp_path, monkeypatch, ending):
    s, calls = storage_on(tmp_path)
    held, removed, holds = set(), [], []
    s.cache = SimpleNamespace(add=held.add, contains=lambda cid: cid in held)
    s.pin_rm = lambda cid: removed.append(cid) or True
    s.hold_tree = holds.append

    def pins_then_ends(data, kind, made, timed_out, deadline, limit):
        made.add(data)
        raise ending

    s.download = pins_then_ends
    with pytest.raises(type(ending)):
        s.download_many([CID], utils.DIRECTORY_KIND, attempts=5, delay=0)
    assert held == set() and removed == [CID]
    assert holds == ([CID] if isinstance(ending, utils.DeadlinePassed) else [])


def test_a_file_fetch_ended_at_its_deadline_releases_the_pin_it_made(tmp_path):
    s, calls = storage_on(tmp_path)
    held, removed = set(), []
    s.cache = SimpleNamespace(add=held.add, contains=lambda cid: cid in held)
    s.pin_rm = lambda cid: removed.append(cid) or True

    def pins_then_ends(data, kind, made, timed_out, deadline, limit):
        made.add(data)
        raise utils.DeadlinePassed("the fetch: the deadline passed")

    s.download = pins_then_ends
    with pytest.raises(utils.DeadlinePassed):
        s.download_many([CID], utils.FILE_KIND, attempts=5, delay=0)
    assert held == set() and removed == [CID]


def test_the_swarm_pin_is_asked_for_what_is_left_of_the_deadline_and_its_watch_ends_it_then(tmp_path, monkeypatch):
    s, calls = storage_on(tmp_path)
    s.pin_state = lambda cid: False
    s._ensure_provider_path = lambda suspect=False: None
    asked = []
    clock = clock_at(monkeypatch, 500.0)

    def pin_add_watched(cid, timeout, watch, interval=10, stall=None, reported=None):
        asked.append((timeout, watch()))
        clock[0] += 200
        asked.append(watch())
        raise utils.PinAborted(watch())

    s.pin_add_watched = pin_add_watched
    with pytest.raises(utils.DeadlinePassed):
        s._download_through_kubo(CID, str(tmp_path / CID), utils.FILE_KIND, deadline=620.5)
    assert asked == [(121, None), "the order's deadline passed"]


# ---------------------------------------------------------------- bytes

def answer_of(size_stated, data, count):
    """The chunks of an answer whose one member, named CID, states
    `size_stated` bytes and whose body holds `data` `count` times."""
    info = tarfile.TarInfo(CID)
    info.size = size_stated
    yield info.tobuf(format=tarfile.USTAR_FORMAT)
    for _ in range(count):
        yield data


def file_answer(data):
    """The bytes of the archive of one file `data` named CID as Go's
    archive/tar writes it, Kubo's writer: a ustar header, the data padded to
    its block and two end-of-archive blocks, with no record padding
    (Python's tarfile pads an archive to 10,240 bytes)."""
    return b"".join(answer_of(len(data), data, 1)) + tarfile.NUL * (-len(data) % 512 + 1024)


def test_a_root_that_states_more_than_it_holds_is_ended_at_its_bound_written_not_stated(tmp_path):
    """The member states STATED bytes, and the answer carries them: the
    get is ended at the bound plus the archive's framing, before any more of
    it is written."""
    destination, sentinel, outside = place(tmp_path)
    taken = []
    chunks = answer_of(STATED, b"y" * 1024, STATED // 1024)
    limit = utils.FetchLimit(2048, "its compose (metadata1 field 3) holds more than 2048 bytes")

    def counted():
        for chunk in chunks:
            taken.append(len(chunk))
            yield chunk

    with pytest.raises(utils.BoundReached, match="^its compose .* was sent as an archive longer than 6144 bytes"):
        utils.unpack_archive(counted(), CID, str(destination), utils.FILE_KIND, LOGGER, limit)
    assert sum(taken) <= 2048 + utils.ARCHIVE_FRAMING_BYTES + 1024
    assert sorted(os.listdir(destination.parent)) == ["sentinel"]


def test_a_file_that_holds_more_than_its_bound_is_ended_at_its_content_and_one_at_the_bound_is_taken(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    limit = utils.FetchLimit(1000, "its challenge (metadata1 field 4) holds more than 1000 bytes")
    with pytest.raises(utils.BoundReached):
        utils.unpack_archive(iter([file_answer(b"z" * 1001)]), CID, str(destination), utils.FILE_KIND, LOGGER, limit)
    assert sorted(os.listdir(destination.parent)) == ["sentinel"]
    limit = utils.FetchLimit(1000, "its challenge (metadata1 field 4) holds more than 1000 bytes")
    utils.unpack_archive(iter([file_answer(b"z" * 1000)]), CID, str(destination), utils.FILE_KIND, LOGGER, limit)
    assert destination.read_bytes() == b"z" * 1000 and limit.content == 1000


def test_the_code_and_the_input_share_their_bound(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    limit = utils.FetchLimit(1500, "its code (metadata2 field 1) and input (metadata3 field 1) hold more than 1500 "
                                   "bytes together")
    utils.unpack_archive(iter([file_answer(b"c" * 1000)]), CID, str(destination), utils.FILE_KIND, LOGGER, limit)
    other = tmp_path / "base" / "input"
    with pytest.raises(utils.BoundReached, match="together$"):
        utils.unpack_archive(iter([file_answer(b"i" * 501)]), CID, str(other), utils.FILE_KIND, LOGGER, limit)
    assert not other.exists()


def test_a_get_through_kubo_and_one_through_the_gateway_take_the_limit(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    big = file_answer(b"q" * 9000)
    s, calls = storage_on(destination.parent, plain=big, gateway=big)
    for road in (lambda limit: s._download_from_local_ipfs(CID, str(destination), utils.FILE_KIND, None, limit),
                 lambda limit: s.fetch_ipfs_content(CID, str(destination), utils.FILE_KIND, limit=limit)):
        with pytest.raises(utils.BoundReached):
            road(utils.FetchLimit(100, "its code (metadata2 field 1) holds more than 100 bytes"))
        assert sorted(os.listdir(destination.parent)) == ["sentinel"]


def test_a_get_that_reaches_its_bound_is_a_refusal_no_gateway_and_no_further_attempt_follows(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    big = archive((CID, "file", b"q" * 9000)).getvalue()
    s, calls = storage_on(destination.parent, plain=big, gateway=big)
    with pytest.raises(utils.BoundReached):
        s.download_many([CID], utils.FILE_KIND, attempts=5, delay=0,
                        limit=utils.FetchLimit(100, "its code (metadata2 field 1) holds more than 100 bytes"))
    assert not [call for call in calls if call.startswith("gateway")]


# ------------------------------------------------------- the order's run

@pytest.mark.parametrize("pox_is_12", [True, False], ids=["PoX 2.0", "another network"])
def test_an_orders_gets_carry_their_bounds_in_bytes_and_the_fetches_deadline(agent, monkeypatch, tmp_path, pox_is_12):
    """On a PoX 2.0 network the tree's bound is ORDER_TREE_MAX_BYTES, held
    to the size its root states too, and the code's and the input's
    ORDER_DATA_MAX_BYTES, whatever the mirror's REGISTERED_IMAGE_MAX_BYTES
    and the intake's IPFS_INTAKE_MAX_BYTES hold (both set to 1 here); the
    challenge and the compose carry theirs."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    node._EtnyPoXNode__pox_is_12 = pox_is_12
    monkeypatch.setattr(agent.config, "registered_image_max_bytes", 1)
    monkeypatch.setattr(agent.config, "ipfs_intake_max_bytes", 1)
    run(node)
    bounds = {cids: (deadline, limit) for cids, deadline, limit in node.storage.fetch_bounds}
    assert {cids: limit and limit.bound for cids, (deadline, limit) in bounds.items()} == {
        (CHALLENGE,): utils.CHALLENGE_MAX_BYTES + 1, (COMPOSE,): 16385,
        (TREE,): 2_147_483_648 if pox_is_12 else None, (CODE, INPUT): 104_857_600 if pox_is_12 else None}
    assert agent.ORDER_TREE_MAX_BYTES == 2_147_483_648 and agent.ORDER_DATA_MAX_BYTES == 104_857_600
    assert (bounds[(TREE,)][1].stated if pox_is_12 else bounds[(TREE,)][1]) == (True if pox_is_12 else None)
    assert len({deadline for deadline, limit in bounds.values()}) == 1


@pytest.mark.parametrize("pox_is_12, passed", [(True, STARTED_LATE),
                                               (False, "the order's files were not fetched within 3600 s")],
                         ids=["PoX 2.0", "another network"])
def test_a_deadline_that_passes_during_a_fetch_closes_the_order_then(agent, monkeypatch, tmp_path, pox_is_12, passed):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    node._EtnyPoXNode__pox_is_12 = pox_is_12
    fetched = node.storage.download_many

    def ends_at_the_tree(hashes, kind, attempts, delay, artefacts=False, deadline=None, limit=None):
        if hashes == [TREE]:
            raise utils.DeadlinePassed(f"the fetch of {TREE}: the deadline passed")
        return fetched(hashes, kind, attempts, delay, artefacts, deadline, limit)

    node.storage.download_many = ends_at_the_tree
    run(node)
    assert results == [(ORDER, failed(passed))]
    assert [event[1] for event in events if event[0] == "download_many"] == [(CHALLENGE,), (COMPOSE,)]
    assert not [event for event in events if event[0] in ("object store up", "delete_bucket", "start")]


def test_a_get_that_reaches_its_bound_refuses_the_order_naming_the_object_and_the_bound(agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    fetched = node.storage.download_many

    def bounded(hashes, kind, attempts, delay, artefacts=False, deadline=None, limit=None):
        if hashes == [COMPOSE]:
            raise utils.BoundReached(COMPOSE, limit.refusal)
        return fetched(hashes, kind, attempts, delay, artefacts, deadline, limit)

    node.storage.download_many = bounded
    run(node)
    assert results == [(ORDER, "[Warn] Order refused by the node: its compose (metadata1 field 3) holds more than "
                               "16385 bytes")]
    assert not [event for event in events if event[0] in ("object store up", "delete_bucket", "start")]


def test_a_deadline_that_passes_during_a_call_of_the_object_store_closes_the_order_then(agent, monkeypatch, tmp_path):
    """The removal of the earlier order's payload.etny takes the clock past
    the deadline: no further call of the store is made, no enclave starts,
    the order closes as one whose environment did not start, and the bucket
    is held back for the clean-up the deadline ended."""
    monkeypatch.setattr(agent, "_buckets_unprepared", {})
    client = Client({BUCKET: {"payload.etny": b"p", "result.txt": b"r", "transaction.txt": b"t"}})
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    clock = clock_at(monkeypatch, 10_000.0)
    client.after[("remove_object", "payload.etny")] = lambda: clock.__setitem__(0, clock[0] + 1000)
    run(node)
    assert results == [(ORDER, failed(STARTED_LATE))]
    assert client.calls[-1] == ("remove_object", BUCKET, "payload.etny")
    assert [event for event in events if event[0] == "start"] == []
    assert agent._buckets_unprepared[BUCKET][0] == "the clean-up of the order's bucket was ended at the deadline"
    assert agent._buckets_unprepared[BUCKET][2] == agent.STEP_CLEAN_UP


def test_a_request_of_the_store_while_a_deadline_holds_waits_what_is_left_and_is_not_retried(monkeypatch):
    asked = []
    answered = SimpleNamespace(status=200, headers={})
    monkeypatch.setattr(swift_stream_service.urllib3.PoolManager, "urlopen",
                        lambda pool, method, url, redirect=True, **kw: asked.append(kw) or answered)
    service = object.__new__(swift_stream_service.SwiftStreamService)
    pool = swift_stream_service._StorePool(service)
    assert pool.urlopen("GET", "http://127.0.0.1:9000/b") is answered and asked[-1] == {}
    with service.within(time.monotonic() + 20):
        pool.urlopen("GET", "http://127.0.0.1:9000/b")
        timeout = asked[-1]["timeout"]
        assert timeout.connect_timeout <= 20 and asked[-1]["retries"] is False
    assert service.deadline is None
    with service.within(time.monotonic() - 1):
        with pytest.raises(swift_stream_service.StoreDeadlinePassed) as raised:
            pool.urlopen("GET", "http://127.0.0.1:9000/b")
        assert isinstance(raised.value, Exception)
    assert len(asked) == 2


def test_the_registry_images_pull_takes_what_is_left_and_a_deadline_passed_during_it_starts_no_registry(
        agent, monkeypatch, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = LOGGER
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    node._EtnyPoXNode__pox_is_12 = True
    node._EtnyPoXNode__fetch_image_tree = lambda *args, **kwargs: True
    clock = clock_at(monkeypatch, 50_000.0)
    deadline = clock[0] + 30
    pulled, commands = [], []

    def held(pull_seconds):
        pulled.append(pull_seconds)
        clock[0] += 31
        return "sha256:" + "ab" * 32

    monkeypatch.setattr(agent, "held_registry_image", held)
    monkeypatch.setattr(agent, "run_subprocess_status",
                        lambda command, timeout, logger, **kwargs: commands.append(command) or (0, ""))
    with pytest.raises(agent.EnclaveFailed, match=f"^{STARTED_LATE}$"):
        node._EtnyPoXNode__pull_enclave_images(["localhost:5000/etny-trustedzone:latest"], TREE, deadline)
    assert pulled == [30]
    assert not [command for command in commands if command[:2] == ["docker", "run"]]


def test_held_registry_image_pulls_for_the_seconds_it_is_given(agent, monkeypatch):
    ran = []
    monkeypatch.setattr(agent, "run_subprocess_bounded", lambda command, timeout: (1, ""))
    monkeypatch.setattr(agent, "registry_image_read", lambda: None)
    monkeypatch.setattr(agent, "kept_registry_image_id", lambda: None)
    monkeypatch.setattr(agent, "run_subprocess_status",
                        lambda command, timeout, logger, **kwargs: ran.append((command, timeout)) or (1, "refused"))
    monkeypatch.setitem(agent.registry_image, "pull_after", 0.0)
    monkeypatch.setitem(agent.registry_image, "id", None)
    monkeypatch.setitem(agent.registry_image, "held", agent.registry_image["held"])
    monkeypatch.setitem(agent.registry_image, "said", agent.registry_image["said"])
    assert agent.held_registry_image(42.5) is None
    assert ran == [(["docker", "pull", "--", agent.REGISTRY_IMAGE], 42.5)]


@pytest.mark.parametrize("pox_is_12", [True, False], ids=["PoX 2.0", "another network"])
def test_the_fetches_and_the_start_take_their_networks_deadlines(agent, monkeypatch, tmp_path, pox_is_12):
    """The fetch of the code and the input takes 3,000 s of the clock: on a
    PoX 2.0 network the order's one deadline has passed by then and the order
    closes; on another network the fetches had 3,600 s and the start's
    deadline counts 900 s from their end."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    node._EtnyPoXNode__pox_is_12 = pox_is_12
    clock = clock_at(monkeypatch, 7_000.0)
    fetched = node.storage.download_many
    started = []

    def slow_artefacts(hashes, kind, attempts, delay, artefacts=False, deadline=None, limit=None):
        done = fetched(hashes, kind, attempts, delay, artefacts, deadline, limit)
        if hashes == [CODE, INPUT]:
            clock[0] += 3000
        return done

    def start(tree, compose, deadline, trustedzones=()):
        started.append(deadline)
        raise EnvironmentStarted

    node.storage.download_many = slow_artefacts
    node._EtnyPoXNode__start_enclave_environment = start
    node._EtnyPoXNode__dprequest = 7
    run(node)
    deadlines = {deadline for cids, deadline, limit in node.storage.fetch_bounds}
    if pox_is_12:
        assert deadlines == {7_000.0 + agent.ORDER_START_SECONDS}
        assert started == [] and results == [(ORDER, failed(STARTED_LATE))]
    else:
        assert deadlines == {7_000.0 + agent.ORDER_FETCH_SECONDS}
        assert started == [10_000.0 + agent.ORDER_START_SECONDS]
