"""An order runs only on a bucket the object store prepared for it
(etny-node.py build_prerequisites_v3, __run_order; utils.result_transaction;
swift_stream_service.SwiftStreamService.delete_bucket, create_bucket).

Each call of the object store that prepares an order's bucket answers Ok or
ends the run as one whose environment did not start, before any enclave
starts and with nothing after it asked of the store: the clean-up of the
order's bucket and of the integration bucket (the bucket gone, read back),
the creation of the order's bucket (a bucket that call made), the uploads of
payload.etny, input.txt and .env. A transaction.txt utils.result_transaction
does not take ends the run as one whose enclave delivered no result; one it
takes, with result.txt copied into the order's folder, ends it with no line
at ERROR. Driven on an EtnyPoXNode built without __init__ (test_order_run's
order_node, whose `results` are the run's lines at ERROR) whose object store
is the agent's SwiftStreamService over a stand-in of the MinIO client, whose
restarts of the store answer False (the store past the restarts' cap), and
whose enclave environment's start writes what the enclaves would write. What
these tests show is the same on Windows and on POSIX."""
import hashlib
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_abi import encode
from eth_account import Account
from minio.error import S3Error
from web3 import Web3

import order_run
import sends
import store_access
import swift_stream_service
import utils
from test_order_run import CHALLENGE_TEXT, ORDER, TRUSTEDZONE, order_node, run

NODE = Path(__file__).resolve().parents[1]
ABI = (NODE / "docker" / "pox.abi").read_text()
BUCKET = f"{TRUSTEDZONE}-v3"
INTEGRATION = "etny-bucket-integration"
# The PoX of test_order_run's network, and another address.
POX = "0x" + "aa" * 20
OTHER = "0x" + "bb" * 20
EARLIER = ORDER - 1
# The line at ERROR a run ends with whose environment did not start, or whose
# enclave delivered no result the node takes: "Order <id>: Task execution
# failed, <why>".
NOT_PREPARED = (f"Order {ORDER}: Task execution failed, the object store did not prepare the order's bucket ({{}} "
                f"did not answer Ok)")


def failed(why):
    return f"Order {ORDER}: Task execution failed, {why}"


def missing(why):
    """The line of a run whose object was not taken by the end of its wait."""
    return failed(f"{why} by the end of the wait for it, 300 s before the order's result deadline")


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def s3_error(code):
    """An S3Error of `code`, made by keyword as minio 7.2.13 and 7.2.20 take
    it."""
    return S3Error(code=code, message="the stand-in's error", resource=None, request_id=None, host_id=None,
                   response=None)


class Response:
    """The answer to a get as minio's get_object gives it: the object's body
    and the headers of a right one, or the `headers` given."""

    def __init__(self, data, headers=None):
        self.data = data
        self.headers = {"ETag": '"etag"', "Content-Length": str(len(data))} if headers is None else headers

    def stream(self, amt, decode_content):
        assert decode_content is False
        yield self.data

    def close(self):
        pass

    def release_conn(self):
        pass


class Client:
    """A stand-in of the MinIO client: `buckets` {bucket: {object name:
    bytes}}. A call whose (method, name) is in `failing`, the name its
    object's where it names one and its bucket's otherwise, raises what
    `failing` maps it to: an S3Error of that code for a text, the exception
    itself otherwise. `after` {(method, name): function} runs once such a call
    has done its work. Every call is appended to `calls` as (method, bucket,
    object or None). A removal of a bucket that holds an object answers
    BucketNotEmpty and a creation of one that exists BucketAlreadyOwnedByYou,
    as MinIO does; a listing that is not recursive names the
    first segment of a name holding '/' with its '/'. `versions` {bucket:
    [(object name, version ID)]} holds a versioned bucket's versions and
    delete markers beside its objects: a listing with include_version names
    them, the objects with the version ID 'null', a removal by version ID
    removes one (the version ID 'null' an object, as the node's MinIO image
    removes an object of a bucket never versioned), and a bucket that holds
    one is not removed. The parts an
    upload sends at once are appended to `parallel_uploads`. Of a put, a
    stat and a get whose (method, name) is in `ending`, {(method, name): how
    many}, the next so many are answered as an ending store answers them: no
    ETag, a size of 0, an empty body, whether or not the object stands, and a
    put stores nothing."""

    def __init__(self, buckets=None):
        self.buckets = buckets if buckets is not None else {}
        self.failing = {}
        self.after = {}
        self.calls = []
        self.versions = {}
        self.parallel_uploads = []
        self.ending = {}

    def _ends(self, method, name):
        """Whether the store answers this call as an ending one."""
        left = self.ending.get((method, name), 0)
        self.ending[(method, name)] = left - 1
        return left > 0

    def _call(self, method, bucket, name=None):
        self.calls.append((method, bucket, name))
        failure = self.failing.get((method, name if name is not None else bucket))
        if failure is not None:
            raise s3_error(failure) if isinstance(failure, str) else failure

    def _done(self, method, bucket, name=None):
        hook = self.after.get((method, name if name is not None else bucket))
        if hook is not None:
            hook()

    def _objects(self, bucket):
        if bucket not in self.buckets:
            raise s3_error("NoSuchBucket")
        return self.buckets[bucket]

    def bucket_exists(self, bucket):
        self._call("bucket_exists", bucket)
        return bucket in self.buckets

    def make_bucket(self, bucket):
        self._call("make_bucket", bucket)
        if bucket in self.buckets:
            raise s3_error("BucketAlreadyOwnedByYou")
        self.buckets[bucket] = {}
        self._done("make_bucket", bucket)

    def list_objects(self, bucket, recursive=False, include_version=False):
        self._call("list_objects", bucket)
        names = sorted(self._objects(bucket))
        if not recursive:
            names = sorted({name.split("/")[0] + ("/" if "/" in name else "") for name in names})
        listed = [SimpleNamespace(object_name=name, version_id="null" if include_version else None)
                  for name in names]
        if include_version:
            listed += [SimpleNamespace(object_name=name, version_id=version)
                       for name, version in self.versions.get(bucket, [])]
        return listed

    def remove_object(self, bucket, name, version_id=None):
        self._call("remove_object", bucket, name)
        if version_id is None or (version_id == "null" and name in self._objects(bucket)):
            self._objects(bucket).pop(name, None)
        else:
            self.versions[bucket].remove((name, version_id))
        self._done("remove_object", bucket, name)

    def remove_bucket(self, bucket):
        self._call("remove_bucket", bucket)
        if self._objects(bucket) or self.versions.get(bucket):
            raise s3_error("BucketNotEmpty")
        del self.buckets[bucket]
        self._done("remove_bucket", bucket)

    def fput_object(self, bucket, name, path, num_parallel_uploads=3):
        self._call("fput_object", bucket, name)
        self.parallel_uploads.append(num_parallel_uploads)
        if self._ends("fput_object", name):
            return SimpleNamespace(etag="")
        self._objects(bucket)[name] = Path(path).read_bytes()
        return SimpleNamespace(etag="etag")

    def put_object(self, bucket, name, data, length, num_parallel_uploads=3):
        self._call("put_object", bucket, name)
        self.parallel_uploads.append(num_parallel_uploads)
        if self._ends("put_object", name):
            return SimpleNamespace(etag="")
        self._objects(bucket)[name] = data.read(length)
        return SimpleNamespace(etag="etag")

    def stat_object(self, bucket, name):
        self._call("stat_object", bucket, name)
        if self._ends("stat_object", name):
            return SimpleNamespace(object_name=name, size=0, etag="")
        if name not in self._objects(bucket):
            raise s3_error("NoSuchKey")
        return SimpleNamespace(object_name=name, size=len(self._objects(bucket)[name]), etag="etag")

    def get_object(self, bucket, name):
        self._call("get_object", bucket, name)
        if self._ends("get_object", name):
            return Response(b"", {"Content-Length": "0"})
        objects = self._objects(bucket)
        if name not in objects:
            raise s3_error("NoSuchKey")
        return Response(objects[name])


def store_over(client):
    """The agent's SwiftStreamService over `client`, built without
    __init__ (which starts the store's compose); its restart of the store
    answers False, as past the restarts' cap."""
    store = object.__new__(swift_stream_service.SwiftStreamService)
    store.client = client
    store.logger = logging.getLogger("order-bucket")
    store.restart_etny_swift_stream_and_reconnect = lambda: False
    return store


def store_at(port):
    """store_over the service's own client (_connect_client) of the store at
    `port` of 127.0.0.1."""
    store = store_over(None)
    store.endpoint, store.root = f"127.0.0.1:{port}", store_access.store_root(store.logger)
    store._connect_client()
    return store


def signed_transaction(order_id, to=POX, function="_addResultToOrder", args=None, chain_id=8995):
    """The hex text, with 0x, of a legacy transaction calling `function` on
    `to` (by default _addResultToOrder(order_id, a v4 result), its selector
    and its two arguments ABI-encoded, as utils.result_transaction reads it;
    another function of the PoX's ABI) on the chain `chain_id`, signed by a
    test key, as a trustedzone writes transaction.txt."""
    account = Account.from_key("0x" + "ab" * 32)
    args = args or [order_id, f"v4:0:{order_id}:challenge"]
    if function == "_addResultToOrder":
        data = "0x" + (utils.ADD_RESULT_SELECTOR + encode(["uint256", "string"], args)).hex()
    else:
        data = Web3().eth.contract(abi=ABI).encode_abi(function, args=args)
    signed = account.sign_transaction({"nonce": 0, "gasPrice": 10 ** 9, "gas": 400000, "value": 0,
                                       "chainId": chain_id, "to": Web3.to_checksum_address(to), "data": data})
    return Web3.to_hex(signed.raw_transaction)


def written_by_the_enclave(order_id=ORDER, transaction=None, result=None):
    """What the enclaves write into the order's bucket at the end of a run:
    result.txt (`result`, a text of this order by default), transaction.txt
    and, last, transaction.call of the grammar, whose pointer is result.txt's
    (kind 2, its SHA-256), this order's by default."""
    result = f"the result of order {order_id}".encode() if result is None else result
    zero = "0x" + "00" * 32
    return {"result.txt": result,
            "transaction.txt": (transaction if transaction is not None else signed_transaction(order_id)).encode(),
            "transaction.call": f"v3:{order_id}:0:0:{zero}:{zero}:2:{hashlib.sha256(result).hexdigest()}".encode()}


class Mined:
    """The wallet's queue as the PoX takes each send at once: each want
    recorded in `wanted` as test_order_run's Closings records it (key, the
    call's second and third arguments, kind, gas figure); a start mined
    records the start of its task wallet in the chain's session, a result or
    a closing mined makes the chain hold the order CLOSED. `on_want(key)` is
    called at each want."""

    def __init__(self, chain, on_want=None):
        self.chain = chain
        self.on_want = on_want
        self.wanted = []
        self.statuses = {}

    def want(self, key, call, kind, test, fees=None, gas=None, urgent=False, percent=0, after=None):
        self.wanted.append((key, call.args[1], call.args[2], kind, gas.figure))
        if self.on_want is not None:
            self.on_want(key)
        if kind == "start":
            self.chain.session = started(call.args[1])
        else:
            self.chain.status = order_run.CLOSED
        self.statuses[key] = sends.Status(sends.MINED, len(self.wanted), "0x01", 1000, None, None)
        return self.statuses[key]

    def status(self, key):
        return self.statuses.get(key)


def started(wallet):
    """A session of a start of `wallet` and no row, its heads zero."""
    return SimpleNamespace(taskWallet=wallet, startedAt=1, startBlock=990, status=1, outputs=0, inputs=0,
                           lastOutputBlock=0, lastInputBlock=0, lastOutputAt=0, admitted=0, outputHead=bytes(32),
                           inputHead=bytes(32), node="0x" + "00" * 20, requester="0x" + "00" * 20)


def bucket_node(agent, monkeypatch, tmp_path, client, enclave=None, wait_over=False, start=True):
    """(node, events, results): test_order_run's order_node whose object
    store is store_over(`client`) and whose environment's start writes the
    objects `enclave` ({name: bytes}) into the order's bucket, as the
    enclaves would, and returns, and whose look at the trustedzone's
    container answers that it runs; the waits and the reads of the
    enclave's objects then run as the agent runs them, the ticks and the
    reads of the chain with no pause between. Where `wait_over`, the order
    was placed two hours before (its hours one), so that the wait for the
    enclave's objects is over at the run's first tick, which reads each once.
    Where `start`, the chain holds a start of the order recorded. The queue
    is Mined; the pin of result.txt is recorded at once (its files
    node.storage.pins); a hold of Kubo's collection is a stand-in of its own
    (Hold, each in node.holds), which holds no collection of the process."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    node.swift_stream_service = store_over(client)
    node._EtnyPoXNode__trustedzone_look = lambda: order_run.Trustedzone(True, False)
    monkeypatch.setattr(order_run, "TICK_SECONDS", 0)
    monkeypatch.setattr(order_run, "READ_SECONDS", 0)
    chain = node._EtnyPoXNode__etny
    if wait_over:
        chain.placed_ago = 7200
    if start:
        chain.session = started("0x" + "56" * 20)
    node._EtnyPoXNode__sender = Mined(chain)
    node.storage.pins = []
    node.storage.pin_file_deferred = lambda path, name, attempts, delay: node.storage.pins.append(path)
    node.storage.pinning = lambda cid: False
    node.storage.spooled_files = lambda: []
    node.storage.cache = SimpleNamespace(contains=lambda cid: bool(node.storage.pins))
    node.holds = []

    class Hold:
        def __init__(self):
            self.held = False
            node.holds.append(self)

        def take(self):
            self.held = True

        def give(self):
            self.held = False

    monkeypatch.setattr(agent, "CollectionHold", Hold)

    def start(tree, compose, deadline, trustedzones=(), prepare=None):
        events.append(("start", tree))
        client.buckets[BUCKET].update(enclave if enclave is not None else written_by_the_enclave())

    node._EtnyPoXNode__start_enclave_environment = start
    node._EtnyPoXNode__contract_abi = ABI
    node._EtnyPoXNode__enclave_up = False
    return node, events, results


def taken(node, results, objects):
    """Whether the run took the enclave's objects `objects` and posted its
    result: it ended with no line at ERROR, result.txt stands in the order's
    folder with its bytes, and the queue was asked for the result once, the
    stored result v3:, transaction.txt, a colon and result.txt's CID."""
    stored = f"v3:{objects['transaction.txt'].decode()}:{utils.unixfs_cid(objects['result.txt'])}"
    return (results == [] and (Path(node.order_folder) / "result.txt").read_bytes() == objects["result.txt"]
            and [(key, text) for key, text, *rest in node._EtnyPoXNode__sender.wanted
                 if key.startswith("result:")] == [(f"result:{ORDER}", stored)])


def test_this_orders_transaction_from_a_bucket_made_for_it_is_taken(agent, monkeypatch, tmp_path):
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert taken(node, results, written_by_the_enclave())
    assert ("make_bucket", BUCKET, None) in client.calls


def test_an_order_whose_clean_up_answers_an_error_closes_and_the_next_one_runs(agent, monkeypatch, tmp_path):
    """The store answers the removal of an object of the order's bucket with
    an error, past its restarts' cap: the run ends before any enclave
    starts. The store then answers again: the next order run on the same
    store (a node of its own folder) makes the bucket and takes its
    transaction."""
    earlier = {**written_by_the_enclave(EARLIER), ".env": f"ETNY_ORDER_ID={EARLIER}\n".encode(), "payload.etny": b"p"}
    client = Client({BUCKET: dict(earlier)})
    client.failing[("remove_object", "payload.etny")] = "InternalError"
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert results[-1] == (ORDER, NOT_PREPARED.format("the clean-up of the order's bucket"))
    assert [event for event in events if event[0] == "start"] == []
    assert not [call for call in client.calls if call[0] in ("get_object", "stat_object", "make_bucket")]
    assert client.buckets[BUCKET]["transaction.txt"] == earlier["transaction.txt"]
    del client.failing[("remove_object", "payload.etny")]
    (tmp_path / "next").mkdir()
    node, events, next_results = bucket_node(agent, monkeypatch, tmp_path / "next", client)
    run(node)
    assert taken(node, next_results, written_by_the_enclave())
    assert not [result for _, result in results + next_results if earlier["transaction.txt"].decode() in result]


def test_a_removal_of_the_bucket_the_store_answers_without_removing_it_closes_the_order(agent, monkeypatch, tmp_path):
    """The store answers the bucket's removal and still holds the bucket
    with the earlier order's objects: the read-back finds it."""
    client = Client({BUCKET: written_by_the_enclave(EARLIER)})
    client.remove_bucket = lambda bucket: client.calls.append(("remove_bucket", bucket, None))
    client.remove_object = lambda bucket, name: client.calls.append(("remove_object", bucket, name))
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert results[-1] == (ORDER, NOT_PREPARED.format("the clean-up of the order's bucket"))
    assert [event for event in events if event[0] == "start"] == []


def bucket_made_meanwhile(client):
    """A bucket of the order's name stands at its creation."""
    client.after[("remove_bucket", INTEGRATION)] = lambda: client.buckets.setdefault(
        BUCKET, written_by_the_enclave(EARLIER))


# Each call of the preparation that does not answer Ok, with the step its
# order closes with: an S3 error past the restarts' cap, a removal the store
# does not make, a bucket of the order's name made by another writer, and an
# exception of the client other than an S3 error.
FAILURES = [
    ("the clean-up of the order's bucket", lambda client: client.failing.update({("remove_bucket", BUCKET): "X"})),
    ("the clean-up of the order's bucket",
     lambda client: client.failing.update({("bucket_exists", BUCKET): ConnectionError("no answer")})),
    ("the clean-up of the integration bucket",
     lambda client: client.failing.update({("remove_object", ".env"): "InternalError"})),
    ("the creation of the order's bucket", lambda client: client.failing.update({("make_bucket", BUCKET): "X"})),
    ("the creation of the order's bucket", bucket_made_meanwhile),
    ("the upload of payload.etny", lambda client: client.failing.update({("fput_object", "payload.etny"): "X"})),
    ("the upload of input.txt", lambda client: client.failing.update({("fput_object", "input.txt"): "X"})),
    ("the upload of .env", lambda client: client.failing.update({("fput_object", ".env"): "X"})),
]


@pytest.mark.parametrize("step, fail", FAILURES, ids=["order bucket's removal", "no answer", "integration bucket",
                                                      "creation", "a bucket that stands", "payload",
                                                      "input", ".env"])
def test_each_call_of_the_preparation_that_does_not_answer_ok_closes_the_order_before_any_enclave_starts(
        agent, monkeypatch, tmp_path, step, fail):
    """Both buckets hold objects before the order: its own an earlier
    order's, the integration bucket a test's .env."""
    client = Client({BUCKET: written_by_the_enclave(EARLIER), INTEGRATION: {".env": b"ETNY_RUN_INTEGRATION_TEST=1\n"}})
    fail(client)
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert results[-1] == (ORDER, NOT_PREPARED.format(step))
    assert [event for event in events if event[0] == "start"] == []
    assert ("fput_object", BUCKET, ".env") not in client.calls or step == "the upload of .env"
    assert not [call for call in client.calls if call[0] in ("get_object", "stat_object")]


def test_an_order_without_an_input_uploads_an_empty_input_and_its_failure_closes_it(agent, monkeypatch, tmp_path):
    client = Client()
    client.failing[("put_object", "input.txt")] = "X"
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    order_metadata = node._EtnyPoXNode__etny.metadata(3)
    without_input = (*order_metadata[:3], "v3:", order_metadata[4])
    monkeypatch.setattr(type(node._EtnyPoXNode__etny), "metadata", lambda chain, request: without_input)
    run(node)
    assert results[-1] == (ORDER, NOT_PREPARED.format("the upload of input.txt"))
    assert ("put_object", BUCKET, "input.txt") in client.calls


# Texts utils.result_transaction refuses, with the text the order closes with.
NOT_OWN = [
    (lambda: signed_transaction(EARLIER), "its transaction.txt names another order"),
    (lambda: signed_transaction(ORDER, to=OTHER), "its transaction.txt is not addressed to this network's PoX"),
    (lambda: signed_transaction(ORDER, function="_getOrder", args=[ORDER]),
     "its transaction.txt does not call _addResultToOrder in the strict form of its calldata"),
    (lambda: "not a transaction",
     "its transaction.txt is not 0x and the lower-case hex of a transaction, with nothing around it"),
]


@pytest.mark.parametrize("transaction, refusal", NOT_OWN,
                         ids=["another order", "another address", "another function", "no transaction"])
def test_a_transaction_txt_the_rule_refuses_closes_the_order(
        agent, monkeypatch, tmp_path, transaction, refusal):
    text = transaction()
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client,
                                        enclave=written_by_the_enclave(transaction=text))
    run(node)
    assert results == [(ORDER, failed(refusal))]
    assert ":" not in refusal


def test_a_transaction_txt_of_bytes_that_are_no_text_closes_the_order(agent, monkeypatch, tmp_path):
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client,
                                        enclave={**written_by_the_enclave(), "transaction.txt": b"\xff\xfe"})
    run(node)
    assert results == [(ORDER, failed("its transaction.txt is not 0x and the lower-case hex of a transaction, with "
                                      "nothing around it"))]


def test_a_transaction_txt_the_store_does_not_answer_by_the_end_of_the_wait_closes_the_order(
        agent, monkeypatch, tmp_path):
    client = Client()
    client.failing[("get_object", "transaction.txt")] = RuntimeError("the store's connection ended")
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, wait_over=True)
    run(node)
    assert results == [(ORDER, missing("its transaction.txt was not read"))]


@pytest.mark.parametrize("name", ["transaction.call", "transaction.txt", "result.txt"])
@pytest.mark.parametrize("method", ["stat_object", "get_object"])
def test_an_object_of_the_enclave_read_from_an_ending_store_closes_no_order_and_is_read_again(
        agent, monkeypatch, tmp_path, method, name):
    """Three reads of the object in turn are answered without an ETag, a
    size of 0 and an empty body: none is taken as the object, and none as one
    that is not there."""
    client = Client()
    client.ending[(method, name)] = 3
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert taken(node, results, written_by_the_enclave())
    assert not [key for key, *_ in node._EtnyPoXNode__sender.wanted if key.startswith("close:")]
    assert client.calls.count((method, BUCKET, name)) >= 4


def test_what_an_ending_store_answers_to_the_preparations_puts_is_put_again_before_any_enclave_starts(
        agent, monkeypatch, tmp_path):
    client = Client()
    client.ending.update({("fput_object", name): 2 for name in ("payload.etny", "input.txt", ".env")})
    monkeypatch.setattr(swift_stream_service, "STORE_RETRY_WAIT_SECONDS", 0)
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    start, staged = node._EtnyPoXNode__start_enclave_environment, []
    node._EtnyPoXNode__start_enclave_environment = lambda *args, **rest: (
        staged.append(sorted(client.buckets[BUCKET])), start(*args, **rest))
    run(node)
    assert staged == [[".env", "input.txt", "payload.etny"]] and taken(node, results, written_by_the_enclave())


def test_the_buckets_removal_removes_every_object_listed_recursively_and_reads_the_bucket_back():
    client = Client({BUCKET: {"a/b": b"1", "c": b"2"}})
    assert store_over(client).delete_bucket(BUCKET)[0] is True
    assert BUCKET not in client.buckets
    assert ("bucket_exists", BUCKET, None) == client.calls[-1]


def test_the_removal_of_no_bucket_answers_ok_and_a_failed_removal_of_an_object_answers_not_ok():
    client = Client()
    assert store_over(client).delete_bucket(BUCKET) == (True, f"Bucket, {BUCKET} does not exist")
    client.buckets[BUCKET] = {"a": b"1", "b": b"2"}
    client.failing[("remove_object", "b")] = "InternalError"
    status, _ = store_over(client).delete_bucket(BUCKET)
    assert status is False and client.buckets[BUCKET] == {"b": b"2"}
    assert ("remove_bucket", BUCKET, None) not in client.calls


def test_the_creation_answers_ok_only_for_a_bucket_it_made():
    client = Client({BUCKET: {"result.txt": b"r"}})
    assert store_over(client).create_bucket(BUCKET)[0] is False
    assert store_over(Client()).create_bucket(BUCKET)[0] is True
