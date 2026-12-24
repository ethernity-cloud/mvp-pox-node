"""The watch of a bounded get's swarm pin, its count and its ask that gives
no count (utils.Storage._download_through_kubo, local_size, pin_add_watched,
download, download_many; PIN_WATCH_ASK_SECONDS, FetchLimit.uncounted,
PinUncounted).

The watch counts the bytes of the object's own DAG Kubo holds every
PIN_WATCH_SECONDS, once the pin has reported its first block, by the agent's
walk of its blocks (local_size: block/stat of a raw block, block/get of a
dag-pb block, each with offline=true, each block asked once, the raw blocks
an earlier ask of the same pin counted counted with no call). An ask that
gives no count (the walk does not read the DAG, or is not done within
PIN_WATCH_ASK_SECONDS, which a call Kubo does not end at its time-out
passes by at most KUBO_ANSWER_MARGIN_SECONDS, at the request's time-out)
ends the pin at that ask: neither a refusal nor a
failure of the providers, which are not redialled. The CID is noted on the
fetch's FetchLimit, and no further swarm pin of it is made under that
limit: the gateway, where one is configured, is asked in its place and its
answer counted as it is written; without one the fetch ends with no further
attempt.

Kubo here is the stand-in of dag_blocks (block/stat and block/get over real
blocks with their CIDs, as Kubo 0.43.1 answered them; it raises for a
files/stat that carries with-local), whose pin/add fetches the DAG's blocks
one a progress line; the pin of a root no daemon holds streams `{}` lines
and no Progress (Kubo 0.43.1). The roots are a dag-cbor root, a dag-pb root
whose Data is the one byte 0xff, no UnixFS message, and a directory whose
links name one child (dag_blocks.many_links_tree). The suite
runs no Kubo. Each test runs the real pin_add_watched on the real clock
with PIN_WATCH_SECONDS and PIN_WATCH_ASK_SECONDS set small. A test that
holds that an ask ends the pin gives a pin that does not land by itself,
and reads that the close of the watch ended it, whatever the time the
pin's blocks and the watch's asks take on the machine. The same on
Windows and on POSIX."""
import json
import logging
import threading
import time

import pytest

import utils
from dag_blocks import DAG_PB, Blocks, BlockKubo, field, file_dag, many_links_tree
from utils import FetchLimit, Storage

LOGGER = logging.getLogger("pin-watch-asks")
ASK = 0.3


class Pinning:
    """pin/add's streamed answer over `kubo`: where `order` is given, every
    `every` seconds one block of it the repository does not hold is fetched
    and a progress line given, and once all are held the pin's line where
    `lands` (where not, the pin fetches nothing more); where `lines` is
    given, those lines one every `every` seconds. Then nothing until it is
    closed, after which the read raises, as requests does. `ended` is
    "closed" once a close ended the answer, "not closed" where its last
    wait of 30 s passed with none, None while it runs or once it landed."""

    def __init__(self, kubo, root, order=None, lines=None, every=0.01, lands=True):
        self.kubo, self.root, self.order, self.lines, self.every = kubo, root, order, lines, every
        self.lands = lands
        self.closed = threading.Event()
        self.ended = None

    def iter_lines(self):
        if self.order is None:
            for line in self.lines:
                if self.closed.wait(self.every):
                    self.ended = "closed"
                    raise ConnectionError("the answer was closed")
                yield json.dumps(line).encode()
        else:
            for index, block in enumerate(self.order):
                if self.closed.wait(self.every):
                    self.ended = "closed"
                    raise ConnectionError("the answer was closed")
                self.kubo.held.add(block)
                yield json.dumps({"Progress": index + 1}).encode()
            if self.lands:
                yield json.dumps({"Pins": [self.root]}).encode()
                return
        self.ended = "closed" if self.closed.wait(30) else "not closed"
        raise ConnectionError("the answer was closed")

    def close(self):
        self.closed.set()


class Kubo(BlockKubo):
    """dag_blocks.BlockKubo over `blocks`, holding nothing at first, whose
    pin/add of the root fetches `order` (Pinning, landing where `lands`) or
    streams `lines`; every command is recorded in `commands`, every pin's
    answer in `pinnings`."""

    def __init__(self, blocks, order=None, lines=None, every=0.01, lands=True):
        super().__init__(blocks, held=())
        self.order, self.lines, self.every, self.lands = order, lines, every, lands
        self.commands = []
        self.pinnings = []

    def __call__(self, command, params=None, stream=False, timeout=None, session=None, **kwargs):
        self.commands.append(command)
        return super().__call__(command, params, stream, timeout, session, **kwargs)

    def other(self, command, params, stream, timeout):
        if command == "pin/add":
            self.pinnings.append(Pinning(self, params["arg"], self.order, self.lines, self.every, self.lands))
            return self.pinnings[-1]
        raise AssertionError(f"no stand-in for {command}")


def asking_storage(tmp_path, monkeypatch, kubo, gateway=None):
    """(storage, calls): a connected Storage over `kubo` whose Kubo pins
    nothing yet; every Kubo command, redial of the provider path, get and
    gateway ask is recorded in `calls`. The gateway, where `gateway` is
    given, is `gateway(data, limit)`."""
    monkeypatch.setattr(Storage, "PIN_WATCH_SECONDS", 0.05)
    monkeypatch.setattr(Storage, "PIN_WATCH_ASK_SECONDS", ASK)
    monkeypatch.setattr(Storage, "DOWNLOAD_PIN_STALL_SECONDS", 0.3)
    calls = kubo.commands

    storage = Storage.__new__(Storage)
    storage.logger = LOGGER
    storage.api_up = True
    storage.target = str(tmp_path)
    storage.cache = type("Cache", (), {"contains": staticmethod(lambda cid: False),
                                       "add": staticmethod(lambda cid: calls.append("cache.add"))})()
    storage._api_call = kubo
    storage.pin_state = lambda cid: False
    storage._ensure_provider_path = lambda suspect=False: calls.append(f"redial {suspect}")
    storage._download_from_local_ipfs = lambda data, out_path, kind, deadline=None, limit=None: calls.append("get")
    storage.gateway = None if gateway is None else "http://gateway"

    def fetch_ipfs_content(data, out_path, kind, tries=None, deadline=None, limit=None):
        calls.append("gateway")
        gateway(data, limit)

    storage.fetch_ipfs_content = fetch_ipfs_content
    storage._post_download_processing = lambda data, out_path: calls.append("added")
    return storage, calls


def tree_limit(bound=1_000_000):
    return FetchLimit(bound, f"its image tree (metadata1 field 1) holds more than {bound} bytes")


def cbor_root(blocks):
    """A dag-cbor root C: a dag-cbor block that links a
    UnixFS file (here of 40 raw leaves of 100,000 bytes). (C, the blocks
    its pin fetches, C first.)"""
    below = file_dag(blocks, "under C", 40, 100_000)
    root = blocks.cbor(b"\xa1\x61t\xd8\x2a\x58\x25\x00" + blocks.binary[below])
    blocks.children[root] = [below]
    return root, blocks.reached(root, set(blocks.blocks))


def refused_root(blocks):
    """A dag-pb root whose links stand on both sides of its data, which the
    walk's reader refuses, over a file of 40 raw leaves."""
    below = file_dag(blocks, "under a refused root", 40, 100_000)
    link = field(2, 2, field(1, 2, blocks.binary[below]))
    root = blocks.put(link + field(1, 2, b"\x08\x01") + link, DAG_PB)
    blocks.children[root] = [below]
    return root, blocks.reached(root, set(blocks.blocks))


@pytest.mark.parametrize("road", ["a dag-cbor root", "a dag-pb root the reader refuses"])
def test_the_first_ask_of_a_dag_the_walk_does_not_read_ends_the_pin(tmp_path, monkeypatch, road):
    blocks = Blocks()
    root, order = (cbor_root if road == "a dag-cbor root" else refused_root)(blocks)
    kubo = Kubo(blocks, order=order, lands=False)
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo)
    limit = tree_limit()
    with pytest.raises(utils.PinUncounted) as ended:
        storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, set(), set(), None, limit)
    # The pin does not land by itself: the close of the watch's ask ended it.
    assert [pinning.ended for pinning in kubo.pinnings] == ["closed"]
    assert not isinstance(ended.value, utils.ArchiveRefused) and "no count" in str(ended.value)
    assert calls.count("pin/add") == 1 and "redial True" not in calls and "get" not in calls
    # The dag-cbor root is asked nothing; the refused root is read once.
    assert kubo.block_calls() == ([] if road == "a dag-cbor root" else [root])
    assert limit.uncounted == {root}


def test_the_many_links_tree_is_counted_at_every_ask_and_its_pin_lands(tmp_path, monkeypatch):
    blocks = Blocks()
    root = many_links_tree(blocks)
    order = blocks.reached(root, set(blocks.blocks))
    kubo = Kubo(blocks, order=order, every=0.5)
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo)
    monkeypatch.setattr(Storage, "DOWNLOAD_PIN_STALL_SECONDS", 2.0)
    counts = []
    walk = storage.local_size
    storage.local_size = lambda *args: counts.append(walk(*args)) or counts[-1]
    made = set()
    storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, made, set(), None,
                                   tree_limit())
    assert calls[-1] == "get" and made == {root}
    # Each ask gave a count, of the blocks held by then: R alone, then R and D.
    assert len(counts) >= 3 and counts == sorted(counts)
    assert counts[0] >= blocks.size(root) and counts[-1] >= blocks.size(root) + blocks.size(order[1])
    assert len(kubo.block_calls()) <= 3 * len(counts)


def test_a_dag_pb_root_whose_data_is_no_unixfs_message_is_counted_and_ended_at_its_bound(tmp_path, monkeypatch):
    # A dag-pb root whose Data is the one byte 0xff.
    blocks = Blocks()
    below = file_dag(blocks, "under P", 30, 100_000)
    root = blocks.node([("v", below)], data=b"\xff")
    order = blocks.reached(root, set(blocks.blocks))
    kubo = Kubo(blocks, order=order)
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo)
    limit = tree_limit(1_000)
    assert blocks.counted(root, set(order)) > limit.pin_allowance()
    with pytest.raises(utils.BoundReached) as reached:
        storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, set(), set(), None, limit)
    assert str(reached.value) == limit.refusal and limit.uncounted == set()
    assert len(kubo.held) < len(order) and "get" not in calls


def test_a_later_ask_of_the_same_pin_makes_no_call_for_a_raw_block_an_earlier_ask_counted(tmp_path, monkeypatch):
    blocks = Blocks()
    root = file_dag(blocks, "asked again", 20, 1_000)
    order = blocks.reached(root, set(blocks.blocks))
    kubo = Kubo(blocks, order=order, every=0.02)
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo)
    storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, set(), set(), None,
                                   tree_limit())
    # A raw block is asked again while Kubo does not hold it, and found held
    # by one call alone.
    found = [cid for command, cid in kubo.found if command == "block/stat"]
    assert kubo.block_calls("block/get").count(root) >= 3
    assert len(found) == len(set(found)) > 0


def test_an_ask_whose_calls_wait_past_its_bound_ends_the_pin_as_one_that_raised(tmp_path, monkeypatch):
    # Each block call waits past the Kubo time-out it is given and answers
    # then the error Kubo 0.43.1 answered at a call's time-out (`context
    # deadline exceeded`, status 500, for files/stat of a root it did not
    # hold).
    blocks = Blocks()
    root = file_dag(blocks, "slow", 20, 1_000)
    kubo = Kubo(blocks, order=blocks.reached(root, set(blocks.blocks)), every=0.1, lands=False)
    kubo.seconds = 2.0
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo)
    limit = tree_limit()
    begun = time.monotonic()
    with pytest.raises(utils.PinUncounted):
        storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, set(), set(), None, limit)
    # The first block comes 0.1 s in, the first ask after it; the ask waits
    # for its call to the call's bound, and its close ends the pin, which
    # does not land by itself.
    assert time.monotonic() - begun >= ASK and [pinning.ended for pinning in kubo.pinnings] == ["closed"]
    assert len(kubo.calls) == 1 and float(kubo.calls[0][2]["timeout"].rstrip("s")) <= ASK
    assert "redial True" not in calls and limit.uncounted == {root}


MARGIN = 0.2


def test_a_count_whose_call_gives_no_answer_ends_within_its_bound_and_the_margin(tmp_path, monkeypatch):
    # Kubo does not end the call at its own time-out: the request waits the
    # time-out it was given, the call's Kubo time-out and
    # KUBO_ANSWER_MARGIN_SECONDS, and requests raises ReadTimeout.
    monkeypatch.setattr(Storage, "KUBO_ANSWER_MARGIN_SECONDS", MARGIN)
    blocks = Blocks()
    root = file_dag(blocks, "no answer", 20, 1_000)
    kubo = Kubo(blocks, order=blocks.reached(root, set(blocks.blocks)), every=0.1)
    kubo.silent.add(root)
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo)
    asks = []
    walk = storage.local_size

    def timed(*args):
        begun = time.monotonic()
        try:
            return walk(*args)
        finally:
            asks.append(time.monotonic() - begun)

    storage.local_size = timed
    limit = tree_limit()
    with pytest.raises(utils.PinUncounted):
        storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, set(), set(), None, limit)
    assert len(asks) == 1 and ASK <= asks[0] < ASK + MARGIN + Storage.PIN_WATCH_SECONDS
    # The option's text is the call's time-out rounded to the millisecond
    # (f'{seconds:.3f}s', Storage._walk_blocks): the request's time-out, the
    # unrounded value and the margin, is within half a millisecond of it.
    option = float(kubo.calls[0][2]["timeout"].rstrip("s"))
    assert option <= ASK and kubo.waits == [pytest.approx(option + MARGIN, abs=0.0005)]
    assert "redial True" not in calls and limit.uncounted == {root}


def test_a_pin_whose_stream_reports_no_block_is_asked_nothing_and_ended_by_its_stall(tmp_path, monkeypatch):
    blocks = Blocks()
    root = file_dag(blocks, "absent", 4, 1_000)
    kubo = Kubo(blocks, lines=[{}] * 600)
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo)
    with pytest.raises(utils.PinAborted, match="no block fetched"):
        storage._download_through_kubo(root, str(tmp_path / root), utils.DIRECTORY_KIND, set(), set(), None,
                                       tree_limit())
    assert kubo.calls == []


def cbor_kubo():
    blocks = Blocks()
    root, order = cbor_root(blocks)
    return Kubo(blocks, order=order), root


@pytest.mark.parametrize("served, bound", [(600_000, 1_000_000), (1_000_001, 1_000_000)],
                         ids=["within the bound", "past the bound"])
def test_through_download_the_gateway_is_asked_and_its_answer_counted(tmp_path, monkeypatch, served, bound):
    def gateway(data, limit):
        limit.take(data, served)

    kubo, root = cbor_kubo()
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo, gateway=gateway)
    limit = tree_limit(bound)
    if served <= bound:
        storage.download(root, utils.DIRECTORY_KIND, limit=limit)
        assert calls[-1] == "added" and limit.content == served
    else:
        with pytest.raises(utils.BoundReached) as reached:
            storage.download(root, utils.DIRECTORY_KIND, limit=limit)
        assert str(reached.value) == limit.refusal and "added" not in calls
    assert calls.count("pin/add") == 1 and calls.count("gateway") == 1 and "redial True" not in calls


def test_through_download_many_the_cid_is_pinned_once_and_the_gateway_asked_in_its_place(tmp_path, monkeypatch):
    def gateway(data, limit):
        raise Exception("the gateway did not serve it")

    kubo, root = cbor_kubo()
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo, gateway=gateway)
    monkeypatch.setattr(utils.time, "sleep", time.sleep)
    assert storage.download_many([root], utils.DIRECTORY_KIND, attempts=5, limit=tree_limit()) is False
    assert calls.count("pin/add") == 1 and calls.count("gateway") == 5 and kubo.block_calls() == []


def test_without_a_gateway_the_fetch_ends_at_once(tmp_path, monkeypatch):
    kubo, root = cbor_kubo()
    storage, calls = asking_storage(tmp_path, monkeypatch, kubo)
    assert storage.download_many([root], utils.DIRECTORY_KIND, attempts=5, limit=tree_limit()) is False
    assert calls.count("pin/add") == 1 and "gateway" not in calls and kubo.block_calls() == []


def test_the_ask_has_its_own_bound_measured_on_a_cold_tree():
    """20 s: three times the 5.404 s the walk took, 8 calls at once, for a
    3 GiB tree held whole with its blocks out of the page cache (Kubo 0.43.1
    on a non-rotational disk), rounded up to a multiple of 10 s."""
    assert Storage.PIN_WATCH_ASK_SECONDS == 20 and Storage.PIN_WATCH_SECONDS == 10
