"""What the agent takes as an answer of its object store
(swift_stream_service.SwiftStreamService, _StorePool, no_answer).

A put, a stat and a get count as answered where the answer carries the
object's ETag, a get's body where it is as long as its own answer names, a
listing where its body reads as one, and no answer of status 499 or of 500
and above counts, with a body or without. A put not answered is made again,
within its call's bound or, where the thread holds no deadline, twice, as is a
bucket's creation or removal that was answered and not done; a read not
answered is made again once the store's container was seen to, and raises
where it is not answered then: it never says that an object is there, is not
there or is of a size. The container is seen to where no connection was had
and where the store did not answer; a store that refuses the root is not
started for it, and is said as one under another root.

Driven on the agent's service and minio's own client, which ask a stand-in
of the store over HTTP at a port of 127.0.0.1 (Store); the waits between the
tries are cut short. The same on Windows and on POSIX."""
import io
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit
from xml.etree import ElementTree

import pytest

import store_access
import swift_stream_service
import utils
from swift_stream_service import StoreRefused, StoreUnanswered, SwiftStreamService
from test_order_bucket import store_at
from test_registry_answers import Listener, free_port, loopback, reset  # noqa: F401 (the fixture)

BUCKET, OBJECT = "etny-trustedzone-v3", "transaction.call"
BYTES = b"v3:the bytes of the object"
# An object of two parts (minio's least part is 5 MiB).
LONG = bytes(range(256)) * (6 * 4096)

# Answers the store gives in place of the right one: 200 with an empty body,
# no ETag and nothing done, as an ending store answers; the right headers and
# half the body, the connection closed; 499 to what it did. A status alone is
# answered with S3's error document, one in BARE without a body.
ENDING, CUT, DONE = "ending", "cut", "done"
CODES = {400: "InvalidRequest", 403: "AccessDenied", 404: "NoSuchKey", 499: "ClientDisconnected",
         500: "InternalError", 503: "XMinioServerNotInitialized"}


class Bare(int):
    """A status answered without a body."""


def kind_of(method, name, query, bucket):
    """What a request asks of the store."""
    if not bucket:
        return "buckets"
    if not name:
        return ("location" if "location" in query else
                {"GET": "list", "HEAD": "exists", "PUT": "make", "DELETE": "remove"}[method])
    if "uploads" in query:
        return "begin"
    if "uploadId" in query:
        return {"PUT": "part", "POST": "end", "DELETE": "abort"}[method]
    return {"GET": "get", "HEAD": "stat", "PUT": "put", "DELETE": "delete"}[method]


class Store:
    """A store at `port` of 127.0.0.1: `buckets` {bucket: {name: bytes}},
    `uploads` {upload ID: (name, {part: bytes})}, `requests` the kind of each
    request in turn (kind_of), `answers` {kind: the answers its next requests
    are given in place of the right ones, in turn}."""

    def __init__(self, loopback):
        self.port = free_port()
        loopback.add(self.port)
        self.buckets, self.uploads, self.requests, self.answers = {}, {}, [], {}
        self.server = None

    def serve(self):
        store = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            # An answer's head and its body are two writes: without this the
            # second waits for the client's acknowledgement of the first.
            disable_nagle_algorithm = True

            def log_message(self, *args):
                pass

            def asked(self):
                store.answer(self, self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            do_GET = do_HEAD = do_PUT = do_POST = do_DELETE = asked
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return self

    def close(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()

    def count(self, kind):
        return self.requests.count(kind)

    def answer(self, handler, body):
        url = urlsplit(handler.path)
        query = parse_qs(url.query, keep_blank_values=True)
        bucket, _, name = unquote(url.path)[1:].partition("/")
        kind = kind_of(handler.command, name, query, bucket)
        self.requests.append(kind)
        given = self.answers.get(kind)
        answer = given.pop(0) if given else None
        if answer == ENDING:
            status, headers, content = 200, {}, b""
        elif isinstance(answer, int):
            status, headers, content = self.error(answer)
            content = b"" if isinstance(answer, Bare) else content
        else:
            status, headers, content = self.done(kind, bucket, name, query, body)
            if answer == DONE:
                status, headers, content = 499, {}, b""
        handler.send_response_only(status)
        if "Content-Length" not in headers:
            handler.send_header("Content-Length", str(len(content)))
        for header, value in headers.items():
            handler.send_header(header, value)
        if answer == CUT:
            handler.send_header("Connection", "close")
            handler.close_connection = True
            content = content[:len(content) // 2]
        handler.end_headers()
        if handler.command != "HEAD":
            handler.wfile.write(content)

    @staticmethod
    def error(status, code=None):
        code = code or CODES[status]
        return status, {"Content-Type": "application/xml"}, f"<Error><Code>{code}</Code></Error>".encode()

    def done(self, kind, bucket, name, query, body):
        """(status, headers, content) of the right answer to a request."""
        def xml(text):
            return 200, {"Content-Type": "application/xml"}, text.encode()

        def put(target, key):
            target[key] = body
            return 200, {"ETag": '"etag"'}, b""
        if kind == "buckets":
            return xml("<ListAllMyBucketsResult><Buckets></Buckets></ListAllMyBucketsResult>")
        if kind == "location":
            return xml("<LocationConstraint></LocationConstraint>")
        if kind == "make":
            if bucket in self.buckets:
                return self.error(409, "BucketAlreadyOwnedByYou")
            self.buckets[bucket] = {}
            return 200, {}, b""
        objects = self.buckets.get(bucket)
        if objects is None:
            return self.error(404, "NoSuchBucket")
        if kind == "exists":
            return 200, {}, b""
        if kind == "remove":
            if objects:
                return self.error(409, "BucketNotEmpty")
            del self.buckets[bucket]
            return 204, {}, b""
        if kind == "list":
            entry, root = ("Version", "ListVersionsResult") if "versions" in query else ("Contents", "ListBucketResult")
            listed = "".join(f"<{entry}><Key>{key}</Key><LastModified>2027-01-01T00:00:00.000Z</LastModified>"
                             f"<ETag>etag</ETag><Size>{len(objects[key])}</Size><VersionId>null</VersionId></{entry}>"
                             for key in sorted(objects) if key.startswith(query.get("prefix", [""])[0]))
            return xml(f"<{root}><Name>{bucket}</Name><IsTruncated>false</IsTruncated>{listed}</{root}>")
        if kind == "put":
            return put(objects, name)
        if kind == "begin":
            upload = f"upload-{len(self.uploads)}"
            self.uploads[upload] = (name, {})
            return xml(f"<InitiateMultipartUploadResult><UploadId>{upload}</UploadId></InitiateMultipartUploadResult>")
        if kind in ("part", "end", "abort"):
            upload = query["uploadId"][0]
            if upload not in self.uploads:
                return self.error(404, "NoSuchUpload")
            if kind == "part":
                return put(self.uploads[upload][1], int(query["partNumber"][0]))
            parts = self.uploads[upload][1]
            if kind == "end":
                tags = [part.findtext("ETag") for part in ElementTree.fromstring(
                    body.decode().replace(' xmlns="http://s3.amazonaws.com/doc/2006-03-01/"', "")).iter("Part")]
                if tags != ['"etag"'] * len(parts) or not tags:
                    return self.error(400, "InvalidPart")
                objects[name] = b"".join(parts[number] for number in sorted(parts))
            del self.uploads[upload]
            return xml("<CompleteMultipartUploadResult><ETag>etag-2</ETag></CompleteMultipartUploadResult>") \
                if kind == "end" else (204, {}, b"")
        if name not in objects:
            return self.error(404)
        if kind == "delete":
            del objects[name]
            return 204, {}, b""
        return 200, {"ETag": '"etag"', "Content-Length": str(len(objects[name]))}, objects[name]


@pytest.fixture
def short(monkeypatch):
    """The waits between the tries of a request and of a put, and the time a
    request is sent again under a deadline before the store's container is
    seen to, cut short."""
    sleep = time.sleep
    monkeypatch.setattr(time, "sleep", lambda seconds: sleep(min(seconds, 0.005)))
    monkeypatch.setattr(swift_stream_service, "STORE_RETRIES",
                        swift_stream_service.STORE_RETRIES.new(backoff_factor=0))
    monkeypatch.setattr(swift_stream_service, "STORE_RETRY_WAIT_SECONDS", 0.005)
    monkeypatch.setattr(swift_stream_service, "STORE_UNTAKEN_SECONDS", 0.05)


@pytest.fixture
def standing(loopback, short):  # noqa: F811
    """(store, service, seen): a Store that holds OBJECT in BUCKET, the
    agent's service at it, and the count of the times its container was seen
    to, which the store answers after where `service.mended`, and does not
    otherwise."""
    store = Store(loopback).serve()
    store.buckets[BUCKET] = {OBJECT: BYTES}
    service, seen = store_at(store.port), []
    service.mended = True
    service.restart_etny_swift_stream_and_reconnect = lambda: seen.append(1) or service.mended
    yield store, service, seen
    store.close()


def within(service, seconds):
    return service.within(None if seconds is None else time.monotonic() + seconds)


# ------------------------------------------------------------------- the puts

def put_bytes(service, tmp_path, data):
    return service.put_file_content(BUCKET, "new", "", io.BytesIO(data))


def put_file(service, tmp_path, data):
    (tmp_path / "file").write_bytes(data)
    return service.put_file_content(BUCKET, "new", str(tmp_path / "file"))


def upload(service, tmp_path, data):
    (tmp_path / "file").write_bytes(data)
    return service.upload_file(BUCKET, "new", str(tmp_path / "file"))


PUTS = pytest.mark.parametrize("put", [put_bytes, put_file, upload])
BOUNDS = pytest.mark.parametrize("seconds", [None, 60], ids=["no deadline", "a deadline"])


@PUTS
@BOUNDS
def test_a_put_answered_without_an_etag_is_made_again_and_its_bytes_stand(standing, tmp_path, put, seconds):
    store, service, seen = standing
    store.answers["put"] = [ENDING, ENDING]
    with within(service, seconds):
        assert put(service, tmp_path, b"new bytes")[0] is True
    assert store.count("put") == 3 and store.buckets[BUCKET]["new"] == b"new bytes" and seen == []


@PUTS
def test_a_put_never_answered_is_not_ok_after_three_where_no_deadline_bounds_it(standing, tmp_path, put):
    store, service, seen = standing
    store.answers["put"] = [ENDING] * 100
    done, why = put(service, tmp_path, b"new bytes")
    assert done is False and why == "the object store did not answer the put of an object: its answer carries no ETag"
    assert store.count("put") == swift_stream_service.STORE_TRIES == 3 and "new" not in store.buckets[BUCKET]


@PUTS
def test_a_put_never_answered_is_not_ok_at_the_bound_of_its_call(standing, monkeypatch, tmp_path, put):
    store, service, seen = standing
    monkeypatch.setattr(swift_stream_service, "STORE_RETRY_WAIT_SECONDS", 0.5)
    store.answers["put"] = [ENDING] * 10_000
    begun = time.monotonic()
    with within(service, 1):
        assert put(service, tmp_path, b"new bytes")[0] is False
    assert 0.4 < time.monotonic() - begun < 1 and store.count("put") > swift_stream_service.STORE_TRIES
    assert "new" not in store.buckets[BUCKET]


@PUTS
@BOUNDS
@pytest.mark.parametrize("kind, answers", [
    ("begin", [ENDING]), ("part", [ENDING]), ("part", [None, ENDING]), ("end", [ENDING]), ("end", [DONE])],
    ids=["its begin", "its first part", "its last part", "its end", "its end, which was stored"])
def test_a_put_in_parts_one_of_whose_requests_was_not_answered_is_made_again(standing, tmp_path, put, seconds, kind,
                                                                             answers):
    store, service, seen = standing
    store.answers[kind] = list(answers)
    with within(service, seconds):
        assert put(service, tmp_path, LONG)[0] is True
    assert store.buckets[BUCKET]["new"] == LONG and store.count("begin") == 2


@PUTS
@pytest.mark.parametrize("data", [b"new bytes", LONG], ids=["one request", "in parts"])
def test_a_put_over_an_open_upload_of_the_same_name_stores_the_new_bytes(standing, tmp_path, put, data):
    store, service, seen = standing
    store.uploads["open"] = ("new", {1: b"old bytes", 2: b"of another put"})
    assert put(service, tmp_path, data)[0] is True
    assert store.buckets[BUCKET]["new"] == data
    assert store.uploads == {"open": ("new", {1: b"old bytes", 2: b"of another put"})}


def test_the_client_reads_of_each_request_of_a_put_in_parts_an_ending_store_answers(standing):
    """What minio's put_object raises or answers where a request of it is
    answered without an ETag: each is a put not answered (_not_stored)."""
    store, service, seen = standing
    met = {}
    for kind in ("put", "begin", "part", "end"):
        store.answers[kind] = [ENDING]
        data = b"short" if kind == "put" else LONG
        met[kind] = swift_stream_service._not_stored(lambda: service.client.put_object(
            BUCKET, "new", io.BytesIO(data), len(data), num_parallel_uploads=1))
    assert met["put"] == "its answer carries no ETag"
    assert met["begin"].startswith("its answer holds no document (") and met["end"] == met["begin"]
    assert met["part"] == "the upload in parts was not done (InvalidPart)"
    assert "new" not in store.buckets[BUCKET]


# ------------------------------------------------ a bucket's creation and removal

NEW = "new-bucket"
MADE = (True, f"Bucket, {NEW} successfully created!")
REMOVED = (True, f"Bucket, {BUCKET} successfully deleted!")


@BOUNDS
def test_a_creation_the_store_did_and_answered_499_is_the_calls_own_bucket(standing, seconds):
    store, service, seen = standing
    store.answers["make"] = [DONE]
    with within(service, seconds):
        assert service.create_bucket(NEW) == MADE
    assert store.buckets[NEW] == {} and store.count("make") == 2 and seen == []


@BOUNDS
def test_a_creation_answered_200_and_not_done_is_made_again(standing, seconds):
    store, service, seen = standing
    store.answers["make"] = [ENDING, ENDING]
    with within(service, seconds):
        assert service.create_bucket(NEW) == MADE
    assert store.buckets[NEW] == {} and store.count("make") == 3 and seen == []


@BOUNDS
def test_a_creation_begun_anew_once_the_container_was_seen_to_finds_its_own_bucket(standing, seconds):
    """The store makes the bucket, answers 499 and no request after it until
    its container was seen to."""
    store, service, seen = standing
    store.answers["make"] = [DONE] + [500] * 10_000
    service.restart_etny_swift_stream_and_reconnect = lambda: bool(seen.append(1) or store.answers.pop("make"))
    with within(service, seconds):
        assert service.create_bucket(NEW) == MADE
    assert NEW in store.buckets and seen == [1]


@BOUNDS
def test_a_bucket_that_stood_before_its_creation_is_refused_at_once(standing, seconds):
    store, service, seen = standing
    with within(service, seconds):
        assert service.create_bucket(BUCKET) == (False, f"Bucket, {BUCKET} already exists!")
    assert store.count("exists") <= 1 and store.count("make") == 0 and store.buckets[BUCKET] == {OBJECT: BYTES}


@BOUNDS
@pytest.mark.parametrize("name", [OBJECT, "another"])
def test_an_objects_removal_answered_and_not_done_is_made_again_once_the_bucket_is_refused_as_not_empty(
        standing, seconds, name):
    store, service, seen = standing
    store.buckets[BUCKET]["another"] = b"b"
    store.answers["delete"] = [None, ENDING] if name == max(OBJECT, "another") else [ENDING]
    with within(service, seconds):
        assert service.delete_bucket(BUCKET) == REMOVED
    assert BUCKET not in store.buckets and seen == []
    assert (store.count("list"), store.count("delete"), store.count("remove")) == (2, 3, 2)


@BOUNDS
def test_a_bucket_that_stands_after_its_removal_is_removed_again(standing, seconds):
    store, service, seen = standing
    store.answers["remove"] = [ENDING, ENDING]
    with within(service, seconds):
        assert service.delete_bucket(BUCKET) == REMOVED
    assert BUCKET not in store.buckets and (store.count("list"), store.count("remove")) == (3, 3) and seen == []


# Each step of a bucket an ending store answers and does not do, with the
# requests counted and the text of the call that made the last one.
UNDONE = pytest.mark.parametrize("ask, kind, counted, said", [
    (lambda service: service.create_bucket(NEW), "make", "make",
     f"create_bucket failed: {NEW} does not stand after its creation"),
    (lambda service: service.delete_bucket(BUCKET), "remove", "remove",
     f"delete_bucket failed: {BUCKET} exists after its removal"),
    (lambda service: service.delete_bucket(BUCKET), "delete", "remove", "delete_bucket failed: S3 operation failed")],
    ids=["a creation", "a removal", "an object's removal"])


@UNDONE
def test_a_step_of_a_bucket_never_done_is_not_ok_after_three_where_no_deadline_bounds_it(standing, ask, kind, counted,
                                                                                         said):
    store, service, seen = standing
    store.answers[kind] = [ENDING] * 100
    done, why = ask(service)
    assert done is False and why.startswith(said) and ("BucketNotEmpty" in why) is (kind == "delete")
    assert store.count(counted) == swift_stream_service.STORE_TRIES == 3 and seen == []


@UNDONE
def test_a_step_of_a_bucket_never_done_is_not_ok_at_the_bound_of_its_call(standing, monkeypatch, ask, kind, counted,
                                                                          said):
    store, service, seen = standing
    monkeypatch.setattr(swift_stream_service, "STORE_RETRY_WAIT_SECONDS", 0.5)
    store.answers[kind] = [ENDING] * 10_000
    begun = time.monotonic()
    with within(service, 1):
        done, why = ask(service)
    assert done is False and why.startswith(said)
    assert 0.4 < time.monotonic() - begun < 1 and store.count(counted) > swift_stream_service.STORE_TRIES


# ------------------------------------------------------------------ the reads

def read(service, name):
    return service.read_object(BUCKET, name, 1024)


def size(service, name):
    return service.object_size(BUCKET, name)


def look(service, name):
    return service.is_object_in_bucket(BUCKET, name)[0]


# Each read with a request of it, and its answer on the object and on a name
# that is not there.
READS = pytest.mark.parametrize("ask, kind, held, absent", [
    (read, "stat", (True, BYTES), (False, "is not in the bucket")),
    (read, "get", (True, BYTES), None),
    (size, "stat", len(BYTES), None),
    (look, "stat", True, False)], ids=["a read's stat", "a read's get", "a size", "a look"])


@READS
@BOUNDS
def test_a_read_answered_without_an_etag_is_made_again_and_gives_what_the_store_then_answers(
        standing, ask, kind, held, absent, seconds):
    store, service, seen = standing
    store.answers[kind] = [ENDING]
    with within(service, seconds):
        assert ask(service, OBJECT) == held
    assert seen == [1]
    if kind == "stat":
        store.answers[kind] = [ENDING]
        with within(service, seconds):
            assert ask(service, "another") == absent
        assert seen == [1, 1]


@READS
@BOUNDS
def test_a_read_the_store_does_not_answer_says_nothing_of_the_object(standing, ask, kind, held, absent, seconds):
    store, service, seen = standing
    service.mended = False
    store.answers[kind] = [ENDING] * 100
    for name in (OBJECT, "another") if kind == "stat" else (OBJECT,):
        with within(service, seconds), pytest.raises(StoreUnanswered):
            ask(service, name)


@BOUNDS
def test_a_body_cut_short_is_read_again_and_leaves_no_file(standing, tmp_path, seconds):
    store, service, seen = standing
    path = tmp_path / "result.txt"
    store.answers["get"] = [CUT]
    with within(service, seconds):
        assert service.read_object(BUCKET, OBJECT, 1024, str(path)) == (True, len(BYTES))
    assert path.read_bytes() == BYTES and seen == [1]
    service.mended, store.answers["get"] = False, [CUT] * 10
    with within(service, seconds), pytest.raises(swift_stream_service.UNANSWERED):
        service.read_object(BUCKET, OBJECT, 1024, str(path))
    assert not path.exists()


@BOUNDS
def test_a_listing_of_no_body_is_no_answer(standing, seconds):
    store, service, seen = standing
    store.answers["list"] = [ENDING]
    with within(service, seconds):
        assert service.object_names(BUCKET, "trans", 10) == [OBJECT]
    assert seen == [1] and service.object_names("another-bucket", "", 10) == []
    service.mended, store.answers["list"] = False, [ENDING] * 10
    with within(service, seconds), pytest.raises(swift_stream_service.UNANSWERED):
        service.object_names(BUCKET, "trans", 10)


# ------------------------------------------------------- the statuses, each call

def put_new(service, name):
    return service.put_file_content(BUCKET, "new", "", io.BytesIO(b"new bytes"))


def upload_this(service, name):
    return service.upload_file(BUCKET, "new", __file__)


# Each method of the service with the kinds of its requests.
CALLS = [(read, "stat"), (read, "get"), (size, "stat"), (look, "stat"),
         (lambda service, name: service.object_names(BUCKET, "", 10), "list"),
         (put_new, "put"), (upload_this, "exists"), (upload_this, "put"),
         (lambda service, name: service.create_bucket("new-bucket"), "exists"),
         (lambda service, name: service.create_bucket("new-bucket"), "make"),
         (lambda service, name: service.delete_file(BUCKET, OBJECT), "delete"),
         (lambda service, name: service.delete_bucket(BUCKET), "exists"),
         (lambda service, name: service.delete_bucket(BUCKET), "list"),
         (lambda service, name: service.delete_bucket(BUCKET), "delete"),
         (lambda service, name: service.delete_bucket(BUCKET), "remove")]
EACH = pytest.mark.parametrize("ask, kind", CALLS, ids=[
    "read_object, its stat", "read_object, its get", "object_size", "is_object_in_bucket", "object_names",
    "put_file_content", "upload_file, its bucket", "upload_file, its put", "create_bucket, its look", "create_bucket",
    "delete_file", "delete_bucket, its look", "delete_bucket, its listing", "delete_bucket, an object",
    "delete_bucket"])


def told(answer):
    """Whether a method told its caller that what it was asked is not done."""
    return isinstance(answer, tuple) and answer[0] is False and " failed: " in answer[1]


@EACH
@pytest.mark.parametrize("status", [499, 500, 503, Bare(499), Bare(500), Bare(503)],
                         ids=lambda status: f"{int(status)}{' bare' if isinstance(status, Bare) else ''}")
def test_an_answer_of_499_or_of_500_and_above_is_the_store_not_having_answered(standing, ask, kind, status):
    """With no deadline: the request is sent again, then once more where the
    store's container was seen to, and the call gives what it gives
    otherwise; where that does not help, it says that it was not
    answered."""
    store, service, seen = standing
    store.answers[kind] = [status] * 7
    answer = ask(service, OBJECT)
    assert seen == [1] and not told(answer) and store.answers[kind] == []
    store.buckets[BUCKET] = {OBJECT: BYTES}
    store.buckets.pop("new-bucket", None)
    assert ask(service, OBJECT) == answer
    store.buckets[BUCKET] = {OBJECT: BYTES}
    store.buckets.pop("new-bucket", None)
    service.mended, store.answers[kind] = False, [status] * 100
    try:
        assert told(ask(service, OBJECT))
    except swift_stream_service.UNANSWERED:
        assert ask in (read, size, look) or kind == "list"
    assert seen == [1, 1]


@EACH
def test_a_store_that_answers_500_to_the_deadline_was_not_reached(standing, ask, kind):
    store, service, seen = standing
    service.mended, store.answers[kind] = False, [500] * 10_000
    with within(service, 0.3), pytest.raises(utils.DeadlinePassed) as ended:
        ask(service, OBJECT)
    assert isinstance(ended.value.__cause__, swift_stream_service.StoreNotReached) and seen == [1]


@pytest.mark.parametrize("least, reached", [(0.1, False), (60, True)], ids=["over the constant", "under it"])
def test_a_store_that_takes_the_connection_and_answers_nothing(loopback, short, monkeypatch, least,  # noqa: F811
                                                               reached):
    """The deadline cuts the one read: of a store that was not reached where
    the read had waited STORE_REPAIR_SECONDS, which says nothing of the store
    otherwise."""
    monkeypatch.setattr(swift_stream_service, "STORE_REPAIR_SECONDS", least)
    listener = Listener(loopback, "hold")
    service = store_at(listener.port)
    commands = real_restart(monkeypatch, service, lambda: None)
    try:
        with within(service, 0.3), pytest.raises(utils.DeadlinePassed) as ended:
            size(service, OBJECT)
    finally:
        listener.close()
    assert isinstance(ended.value.__cause__, swift_stream_service.StoreDeadlinePassed)
    assert isinstance(ended.value.__cause__, swift_stream_service.StoreNotReached) is not reached
    assert listener.taken == 1 and commands == []


@EACH
def test_a_refusal_of_the_root_sees_to_no_container_and_is_said_as_another_root(standing, ask, kind):
    store, service, seen = standing
    store.answers[kind] = [403]
    refusal = "the object store refused the agent's root (AccessDenied): the store there stands under another root"
    try:
        answer = ask(service, OBJECT)
    except StoreRefused as refused:
        assert str(refused) == refusal and (ask in (read, size, look) or kind == "list")
    else:
        assert told(answer) and answer[1].endswith(f"failed: {refusal}")
    assert seen == [] and store.count(kind) == 1


# ---------------------------------------------------------- the store's container

def real_restart(monkeypatch, service, started):
    """The service's own restart of the store, its docker command recorded
    and answered by `started()`."""
    del service.restart_etny_swift_stream_and_reconnect
    commands = []
    monkeypatch.setattr(swift_stream_service, "run_subprocess_status",
                        lambda args, seconds, logger: commands.append((args, seconds)) or started() or (0, ""))
    return commands


@BOUNDS
def test_where_no_connection_is_had_the_container_is_started_and_the_call_made_again(loopback, short,  # noqa: F811
                                                                                    monkeypatch, seconds):
    store = Store(loopback)
    store.buckets[BUCKET] = {OBJECT: BYTES}
    service = store_at(store.port)
    commands = real_restart(monkeypatch, service, lambda: store.serve() and None)
    try:
        with within(service, seconds):
            assert read(service, OBJECT) == (True, BYTES)
    finally:
        store.close()
    assert [args for args, _ in commands] == [["docker", "start", swift_stream_service.STORE_CONTAINER]]
    assert commands[0][1] <= (swift_stream_service.STORE_REPAIR_SECONDS if seconds is None else seconds) == 60


@pytest.fixture
def silent(loopback, short):  # noqa: F811
    """The service at a store that resets each connection it takes."""
    listener = Listener(loopback, reset)
    yield store_at(listener.port)
    listener.close()


def test_a_store_that_does_not_come_up_ends_the_call_at_the_bound_of_its_start_where_no_deadline_bounds_it(
        silent, monkeypatch):
    monkeypatch.setattr(swift_stream_service, "STORE_REPAIR_SECONDS", 0.05)
    commands = real_restart(monkeypatch, silent, lambda: None)
    for ask in (lambda: put_new(silent, OBJECT)[0], lambda: size(silent, OBJECT)):
        begun, before = time.monotonic(), len(commands)
        try:
            assert ask() is False
        except swift_stream_service.UNANSWERED:
            pass
        assert time.monotonic() - begun < 5 and before < len(commands) < before + 10


def test_a_store_that_does_not_come_up_is_asked_to_the_deadline(silent, monkeypatch):
    commands = real_restart(monkeypatch, silent, lambda: (1, ""))
    begun = time.monotonic()
    with within(silent, 1.5), pytest.raises(utils.DeadlinePassed) as ended:
        put_new(silent, OBJECT)
    assert isinstance(ended.value.__cause__, swift_stream_service.StoreNotReached) and len(commands) == 10
    assert time.monotonic() - begun >= 1.5


def test_the_service_is_not_made_on_a_store_that_refuses_the_root(loopback, short, monkeypatch):  # noqa: F811
    store = Store(loopback).serve()
    monkeypatch.setattr(swift_stream_service, "run_subprocess_status", lambda *args: pytest.fail("a docker command"))
    try:
        store.answers["buckets"] = [403]
        with pytest.raises(StoreRefused):
            SwiftStreamService(logging.getLogger("store-answers"), f"127.0.0.1:{store.port}")
        assert store.requests == ["buckets"]
        service = SwiftStreamService(logging.getLogger("store-answers"), f"127.0.0.1:{store.port}")
        assert service.root == store_access.store_root(service.logger)
    finally:
        store.close()
