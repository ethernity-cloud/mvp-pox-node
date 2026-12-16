"""On the gateway's road the kind is read from the archive, never from a
page: for a tree and for a file, Storage asks the gateway for the archive
(GET /ipfs/<cid>?format=tar) and for nothing else, reads its body whole into
the staging directory and unpacks it (utils.unpack_archive), which judges
the kind by the first member. A directory's archive where a file is asked,
and the reverse, are refused with nothing left; a page as the answer (a
directory's listing, or the bytes of the index.html a directory holds,
which a Kubo 0.43.1 gateway serves at /ipfs/<cid>/, measured) is a broken
answer with nothing left. The gateway is a stand-in for the HTTP session
that records every URL, its keyword arguments (stream, the time-out, the
headers), the content decoding at each read, whether the body was read to
its end and whether the answer was closed; Storage has no probe of the
kind. The gateway is asked for no content coding and its raw bytes are
read; an answer that states a coding is a broken answer, its body unread.
After the last try of a gateway that does not answer, the error that try
met is raised, and the artefact's log lines quote it. What a gateway fetch
adds to Kubo is added with
pin=false, a CID Kubo answers for the add that differs from the fetched one
is said once at debug level and pinned by nothing, and the fetched CID
alone is pinned and recorded. The same on Windows and on POSIX."""
import gzip
import io
import logging
import os
import tarfile

import pytest
import requests

import utils
from tar_answers import CID, archive, assert_nothing_left, contents, place
from utils import ArchiveRefused, BrokenAnswer, DIRECTORY_KIND, FILE_KIND, Storage

GATEWAY = "https://gw.example"
TREE = archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"layer")).getvalue()
FILE = archive((CID, "file", b"the sealed challenge")).getvalue()
LISTING = (f'<!DOCTYPE html><html><body><a href="/ipfs/{CID}">{CID}</a>'
           f'<a href="/ipfs/{CID}/docker">docker</a></body></html>').encode()
INDEX = b"<html>hello</html>"


class Body(io.BytesIO):
    """A response body that records, in `ends`, each read that found its
    end."""

    def __init__(self, data, ends):
        super().__init__(data)
        self.ends = ends
        self.decode_content = False

    def read(self, size=-1):
        block = super().read(size)
        if not block:
            self.ends.append(True)
        return block


class Answer:
    """A streamed answer of `body` with the headers `headers`; `closed`
    holds True for each close, and `decoding` the value of
    raw.decode_content at each read."""

    def __init__(self, body, ends, closed, headers=None):
        self.status_code = 200
        self.headers = dict(headers or {})
        self.raw = Body(body, ends)
        self.closed = closed

    def raise_for_status(self):
        pass

    def close(self):
        self.closed.append(True)


class Gateway:
    """The HTTP session: every GET is answered with `body` and the headers
    `headers`; its URL is appended to `asked` and its keyword arguments to
    `kwargs`, `ends` holds True for each body read to its end, `closed`
    True for each answer closed, and `decoding` raw.decode_content at each
    read."""

    def __init__(self, body, headers=None):
        self.body, self.headers, self.asked, self.kwargs, self.ends, self.closed = body, headers, [], [], [], []
        self.decoding = []

    def get(self, url, **kwargs):
        self.asked.append(url)
        self.kwargs.append(kwargs)
        answer = Answer(self.body, self.ends, self.closed, self.headers)
        read = answer.raw.read
        answer.raw.read = lambda size=-1: self.decoding.append(answer.raw.decode_content) or read(size)
        return answer


def gateway_storage(base, body, headers=None):
    """(Storage, gateway): a Storage on `base` with no Kubo connected, whose
    gateway's HTTP session is a Gateway answering `body` with `headers`."""
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("gateway")
    s.target = str(base)
    s.gateway = GATEWAY
    s.connected = False
    s.connect = lambda attempts=3: False
    s.ARTEFACT_GATEWAY_DELAY_SECONDS = 0

    class Cache:
        def contains(self, cid):
            return False

        def add(self, cid):
            pass

    s.cache = Cache()
    s.session = Gateway(body, headers)
    return s, s.session


def test_storage_has_no_probe_of_the_kind():
    assert not hasattr(Storage, "is_ipfs_folder")


@pytest.mark.parametrize("body, kind, fetch", [(TREE, DIRECTORY_KIND, "download"),
                                              (FILE, FILE_KIND, "download_artefact")],
                         ids=["a tree", "a file"])
def test_the_gateway_is_asked_for_the_archive_and_for_nothing_else(tmp_path, body, kind, fetch):
    destination, sentinel, outside = place(tmp_path)
    s, gateway = gateway_storage(destination.parent, body)
    getattr(s, fetch)(CID, kind)
    assert gateway.asked == [f"{GATEWAY}/ipfs/{CID}?format=tar"] and gateway.ends == [True]
    # Streamed, within 60 s a read, with no content coding asked; its raw
    # bytes read; the answer closed.
    assert gateway.kwargs == [{"stream": True, "timeout": 60, "headers": {"Accept-Encoding": "identity"}}]
    assert gateway.decoding and not any(gateway.decoding) and gateway.closed == [True]
    if kind == DIRECTORY_KIND:
        assert contents(destination) == {"docker": None, "docker/blob": b"layer"}
    else:
        assert destination.read_bytes() == b"the sealed challenge"
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


@pytest.mark.parametrize("body, kind", [(TREE, FILE_KIND), (FILE, DIRECTORY_KIND)],
                         ids=["a directory's archive where a file is asked", "a file's archive where a directory is asked"])
def test_an_archive_of_the_other_kind_is_refused_and_leaves_nothing(tmp_path, body, kind):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, gateway = gateway_storage(destination.parent, body)
    with pytest.raises(ArchiveRefused, match="is asked"):
        s.fetch_ipfs_content(CID, str(destination), kind)
    assert gateway.asked == [f"{GATEWAY}/ipfs/{CID}?format=tar"]
    assert_nothing_left(destination, sentinel, outside, before)


@pytest.mark.parametrize("coding", ["gzip", "br", "deflate"])
def test_an_answer_that_states_a_content_coding_is_a_broken_answer_and_its_body_is_not_read(tmp_path, coding):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, gateway = gateway_storage(destination.parent, gzip.compress(TREE), {"Content-Encoding": coding})
    with pytest.raises(BrokenAnswer, match="states the content coding"):
        s.fetch_ipfs_content(CID, str(destination), DIRECTORY_KIND)
    assert gateway.decoding == [] and gateway.closed == [True]
    assert_nothing_left(destination, sentinel, outside, before)


def test_an_answer_whose_body_starts_decoding_is_read_raw(tmp_path):
    """requests sets decode_content on the raw body it hands over; the body
    here starts with it True, and every read finds it False."""
    destination, sentinel, outside = place(tmp_path)
    s, gateway = gateway_storage(destination.parent, TREE)
    get = gateway.get

    def decoding_get(url, **kwargs):
        answer = get(url, **kwargs)
        answer.raw.decode_content = True
        return answer

    gateway.get = decoding_get
    s.fetch_ipfs_content(CID, str(destination), DIRECTORY_KIND)
    assert gateway.decoding and not any(gateway.decoding)
    assert contents(destination) == {"docker": None, "docker/blob": b"layer"}


def test_an_answer_that_states_the_identity_coding_is_taken(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    s, gateway = gateway_storage(destination.parent, TREE, {"Content-Encoding": "identity"})
    s.fetch_ipfs_content(CID, str(destination), DIRECTORY_KIND)
    assert contents(destination) == {"docker": None, "docker/blob": b"layer"}


class Failing:
    """The HTTP session of a gateway that does not answer: each GET raises
    the error `error` makes; the errors raised are appended to `raised`."""

    def __init__(self, error):
        self.error, self.raised = error, []

    def get(self, url, **kwargs):
        self.raised.append(self.error())
        raise self.raised[-1]


@pytest.mark.parametrize("error", [lambda: requests.exceptions.ConnectionError("Connection refused"),
                                   lambda: requests.exceptions.ReadTimeout("Read timed out. (read timeout=60)")],
                         ids=["a connection error", "a time-out"])
def test_the_gateways_last_try_raises_the_error_it_met_and_the_log_quotes_it(tmp_path, monkeypatch, caplog, error):
    destination, sentinel, outside = place(tmp_path)
    s, gateway = gateway_storage(destination.parent, TREE)
    s.session = Failing(error)
    waits = []
    monkeypatch.setattr(utils.time, "sleep", waits.append)
    with pytest.raises(type(error())) as raised:
        s._http_request_with_retry("get", f"{GATEWAY}/ipfs/{CID}?format=tar", stream=True, timeout=60)
    assert raised.value is s.session.raised[-1] and len(s.session.raised) == 5 and waits == [1, 2, 4, 8]
    s.session = Failing(error)
    s.download = lambda cid, kind, made=None, timed_out=None, deadline=None, limit=None: None
    caplog.set_level(logging.INFO)
    s.download_artefact(CID, FILE_KIND)
    lines = [record.getMessage() for record in caplog.records if "did not serve the artefact" in record.getMessage()]
    assert len(lines) == Storage.ARTEFACT_GATEWAY_ATTEMPTS
    assert all(str(error()) in line for line in lines)


ADDED = "QmULKig5Fxrs2sC4qt9nNduucXfb92AFYQ6Hi3YRqDmrYC"


@pytest.mark.parametrize("answered", [ADDED, CID], ids=["a CID of its own", "the fetched CID"])
def test_what_a_gateway_fetch_adds_to_kubo_is_added_unpinned_and_the_fetched_cid_alone_is_pinned_and_recorded(
        tmp_path, caplog, answered):
    destination, sentinel, outside = place(tmp_path)
    s, gateway = gateway_storage(destination.parent, FILE)
    s.connected = True
    recorded, kubo = [], []
    s.cache.add = recorded.append

    def api_call(command, params=None, data=None, **kwargs):
        kubo.append((command, dict(params or {})))
        if data is not None:
            for _ in iter(lambda: data.read(8192), b""):
                pass
        return '{"Name":"x","Hash":"%s","Size":"9"}\n' % answered if command == "add" else {"Pins": [CID]}

    s._api_call = api_call
    caplog.set_level(logging.DEBUG)
    s.download_artefact(CID, FILE_KIND)
    # Kubo answers a plain add with a CIDv0 it pins (measured on Kubo
    # 0.43.1): the add carries pin=false, and the fetched CID is pinned.
    assert kubo == [("add", {"pin": "false"}), ("pin/add", {"arg": CID})]
    assert recorded == [CID]
    said = [record.getMessage() for record in caplog.records if ADDED in record.getMessage()]
    assert said == ([f"{CID}: Kubo's add of what the gateway served answered {ADDED}, which is not pinned; {CID} is "
                     f"pinned"] if answered == ADDED else [])
    assert [record.levelno for record in caplog.records if ADDED in record.getMessage()] == (
        [logging.DEBUG] if answered == ADDED else [])


# A directory holding one file x of 4 bytes, as the gateway's ?format=tar
# answers it: the member `cid`, a directory, and the member `cid`/x, in the
# tar format with no pax header.
D2_WHOLE = archive((CID, "dir", None), (f"{CID}/x", "file", b"QUJD"), tar_format=tarfile.GNU_FORMAT).getvalue()
# The directory's member alone, then a text where the next header belongs and
# two zero blocks; and the directory's member alone with no further byte.
D2_ROOT = archive((CID, "dir", None), tar_format=tarfile.GNU_FORMAT).getvalue()[:tarfile.BLOCKSIZE]
D2_WITH_ERROR_TEXT = D2_ROOT + b"failed to fetch block: context deadline exceeded" + b"\0" * (2 * tarfile.BLOCKSIZE)


@pytest.mark.parametrize("body", [D2_WITH_ERROR_TEXT, D2_ROOT, D2_ROOT + b"\0" * 100],
                         ids=["the error text where x's header belongs", "the answer cut after the directory",
                              "the answer cut inside its end blocks"])
def test_a_directorys_archive_that_ends_before_its_entries_is_a_failed_fetch_and_leaves_nothing(tmp_path, body):
    """The answer holds no end-of-archive block after its last member."""
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, gateway = gateway_storage(destination.parent, body)
    assert [member.name for member in tarfile.open(fileobj=io.BytesIO(body)).getmembers()] == [CID]
    with pytest.raises(BrokenAnswer):
        s.fetch_ipfs_content(CID, str(destination), DIRECTORY_KIND)
    assert_nothing_left(destination, sentinel, outside, before)
    with pytest.raises(BrokenAnswer):
        s.download_artefact(CID, DIRECTORY_KIND)
    assert_nothing_left(destination, sentinel, outside, before)


def test_a_directorys_whole_archive_of_the_gateways_shape_gives_exactly_its_entries(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    s, gateway = gateway_storage(destination.parent, D2_WHOLE)
    s.fetch_ipfs_content(CID, str(destination), DIRECTORY_KIND)
    assert contents(destination) == {"x": b"QUJD"}
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


@pytest.mark.parametrize("kind", [DIRECTORY_KIND, FILE_KIND])
@pytest.mark.parametrize("page", [LISTING, INDEX], ids=["a directory's listing", "the bytes of index.html"])
def test_a_page_as_the_answer_is_a_broken_answer_and_leaves_nothing(tmp_path, page, kind):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, gateway = gateway_storage(destination.parent, page)
    with pytest.raises(BrokenAnswer):
        s.fetch_ipfs_content(CID, str(destination), kind)
    assert gateway.asked == [f"{GATEWAY}/ipfs/{CID}?format=tar"] and gateway.ends == [True]
    assert_nothing_left(destination, sentinel, outside, before)
