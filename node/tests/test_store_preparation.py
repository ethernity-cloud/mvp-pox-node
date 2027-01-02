"""The object store's preparation of an order's or an integration test's
bucket and what it holds back (etny-node.py record_bucket_preparation,
__store_holds_back, build_prerequisites_v3, build_prerequisites_integration_test;
SwiftStreamService.upload_file, restart_etny_swift_stream_and_reconnect,
one_call).

A preparation whose step does not answer Ok holds back the orders of its
bucket's trustedzone, of every trustedzone for the integration bucket: no
order of it is placed or approved, the state is logged once, and the
bucket is cleaned again with no order, under the task slot, by the idle loop
(resume_processing, __retry_holds) once
STORE_PREPARATION_RETRY_SECONDS have passed; an Ok releases it. An
integration test's preparation reads every answer, and a test whose bucket
is not prepared fails and starts no enclave. An upload makes no bucket.
The store's restarts are at most STORE_RESTARTS_PER_CALL for one call of
the service, the calls it makes included, and each call counts its own.

A deadline is the thread's that holds it, and an upload sends its parts
from that thread; past it the store's pool raises an Exception and the
service's call raises DeadlinePassed in the caller. A request the store did
not take is sent again while the deadline lets it, and the log tells that
from a step the store answered. A step the deadline ends holds its bucket
back where a request of it was not taken, or got no byte of an answer for
STORE_REPAIR_SECONDS or more, and was not answered since; any other holds
none back. The clean-up removes a bucket's versions, each by the version ID
the listing gives ('null' among them) and by its name where it gives none,
over a stand-in that answers as the node's MinIO image does (a bucket never
versioned, one whose versioning is
enabled, one where it is suspended); the try of a held bucket
makes the step that did not answer Ok, and each try past the third that
does not end the hold is logged as an error. While an environment's removal
does not read back that nothing stands, no order is placed or approved, and
the idle loop makes it again at the same pace; neither is tried while an
order of the node is live or a network's orders are not read.
Driven on EtnyPoXNode objects built without __init__ (the harnesses of
test_order_bucket, test_request_cids and test_enclave_compose_runs), the
agent's SwiftStreamService over the MinIO client's stand-in and its pool
over a stand-in of urllib3's; the same on Windows and on POSIX."""
import importlib.util
import io
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import urllib3

import swift_stream_service
import utils
from test_order_bucket import NOT_PREPARED, Client, bucket_node, s3_error, store_at, store_over
from test_order_run import CHALLENGE_TEXT, ORDER, TRUSTEDZONE, order_node, run

NODE = Path(__file__).resolve().parents[1]
INTEGRATION = "etny-bucket-integration"
BUCKET = f"{TRUSTEDZONE}-v3"


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def no_bucket_held(agent, monkeypatch):
    monkeypatch.setattr(agent, "_buckets_unprepared", {})
    monkeypatch.setattr(agent, "_environment_standing", None)
    # The store a hold's try brings up first (test_store_start.py).
    monkeypatch.setattr(agent, "object_store_up", lambda logger, timeout: True)


def held_lines(caplog):
    return [r.getMessage() for r in caplog.records if "did not prepare the bucket" in r.getMessage()]


def test_an_upload_into_no_bucket_makes_none():
    client = Client()
    path = Path(__file__)
    assert swift_stream_service.SwiftStreamService.upload_file(store_over(client), BUCKET, "o", str(path)) == (
        False, f"upload_file failed: no bucket {BUCKET}")
    assert client.calls == [("bucket_exists", BUCKET, None)]


def test_a_preparation_that_does_not_answer_ok_holds_back_its_trustedzone_and_logs_it_once(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    client = Client({INTEGRATION: {"left": b"x"}})
    client.failing[("remove_object", "left")] = "InternalError"
    for _ in range(2):
        node, events, results = bucket_node(agent, monkeypatch, tmp_path / str(_), client)
        run(node)
        assert results[-1] == (ORDER, NOT_PREPARED.format("the clean-up of the integration bucket"))
    assert list(agent._buckets_unprepared) == [INTEGRATION]
    assert len(held_lines(caplog)) == 1
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is True
    assert node._EtnyPoXNode__store_holds_back("another-trustedzone") is True


def test_a_bucket_held_back_is_cleaned_again_at_its_interval_and_released_by_an_ok(agent, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    client = Client({BUCKET: {"left": b"x"}})
    client.failing[("remove_object", "left")] = "InternalError"
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("store-preparation")
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node.swift_stream_service = store_over(client)
    agent.record_bucket_preparation(node.logger, BUCKET, "the clean-up of the order's bucket")
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is True
    assert ("bucket_exists", BUCKET, None) not in client.calls
    agent._buckets_unprepared[BUCKET][1] -= agent.STORE_PREPARATION_RETRY_SECONDS
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is True
    assert ("remove_object", BUCKET, "left") in client.calls
    del client.failing[("remove_object", "left")]
    agent._buckets_unprepared[BUCKET][1] -= agent.STORE_PREPARATION_RETRY_SECONDS
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is False
    assert BUCKET not in client.buckets and agent._buckets_unprepared == {}
    assert len(held_lines(caplog)) == 1
    assert [r.getMessage() for r in caplog.records if "prepared the bucket" in r.getMessage()] == [
        f"The object store prepared the bucket {BUCKET}; the orders it held back are placed again"]
    assert agent.get_task_running_on() is None


def test_a_bucket_held_back_is_not_cleaned_while_a_task_runs(agent, monkeypatch):
    client = Client({BUCKET: {}})
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("store-preparation")
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node.swift_stream_service = store_over(client)
    agent.record_bucket_preparation(node.logger, BUCKET, "the creation of the order's bucket")
    agent._buckets_unprepared[BUCKET][1] -= agent.STORE_PREPARATION_RETRY_SECONDS
    monkeypatch.setattr(agent, "try_acquire_task_slot", lambda name: False)
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is True
    assert client.calls == []


@pytest.mark.parametrize("failing, step", [
    (("bucket_exists", INTEGRATION), "the clean-up of the integration bucket"),
    (("make_bucket", INTEGRATION), "the creation of the integration bucket"),
    (("fput_object", ".env"), "the upload of .env")])
def test_an_integration_tests_preparation_reads_every_answer_and_records_it(agent, monkeypatch, tmp_path, failing,
                                                                            step):
    import compose_form
    from test_order_run import COMPOSE_TEXT
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    client = Client()
    client.failing[failing] = "InternalError"
    node.swift_stream_service = store_over(client)
    answer = node.build_prerequisites_integration_test(INTEGRATION, "integration_test",
                                                       compose_form.compose_values(COMPOSE_TEXT.encode())[0],
                                                       time.monotonic() + 60)
    assert answer == f"the object store did not prepare the order's bucket ({step} did not answer Ok)"
    assert agent._buckets_unprepared[INTEGRATION][0] == step
    del client.failing[failing]
    assert node.build_prerequisites_integration_test(INTEGRATION, "integration_test",
                                                     compose_form.compose_values(COMPOSE_TEXT.encode())[0],
                                                     time.monotonic() + 60) is None
    assert agent._buckets_unprepared == {}


def test_an_integration_test_whose_bucket_is_not_prepared_fails_and_starts_no_enclave(agent, monkeypatch, tmp_path):
    from test_enclave_compose_runs import IMAGE, TREE, TREE_COMPOSE, COMPOSE, recorded_node
    node, calls = recorded_node(agent, monkeypatch, tmp_path)

    def download_many(hashes, kind, attempts, delay, **bounds):
        if hashes == [TREE_COMPOSE]:
            (tmp_path / TREE_COMPOSE).write_text(COMPOSE)
        return True

    started, removed = [], []
    node.build_prerequisites_integration_test = lambda bucket, order_id, compose, deadline: (
        "the object store did not prepare the order's bucket (the upload of .env did not answer Ok)")
    node._EtnyPoXNode__start_enclave_environment = lambda *args: started.append(args)
    node._EtnyPoXNode__clean_up_integration_test = lambda: removed.append(True)
    node.storage = SimpleNamespace(download_many=download_many)
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (TREE, TREE_COMPOSE)
    assert node._EtnyPoXNode__run_integration_test(IMAGE) is None
    assert started == [] and removed == [True]


def restarting_store(monkeypatch, client):
    """The agent's SwiftStreamService over `client` whose restart of the
    store runs as the agent's (docker start, the waits, a connection that
    answers) on stand-ins; the count of `docker start` commands is
    returned in the list."""
    started = []
    store = object.__new__(swift_stream_service.SwiftStreamService)
    store.client = client
    store.logger = logging.getLogger("store-preparation")
    monkeypatch.setattr(swift_stream_service, "run_subprocess_status",
                        lambda args, timeout, logger: started.append(args) or (0, ""))
    monkeypatch.setattr(swift_stream_service.time, "sleep", lambda seconds: None)
    store.try_connect_minio = lambda: True
    return store, started


def no_answer():
    return swift_stream_service.StoreUnanswered("the object store answered status 503")


def test_the_restarts_of_one_call_are_bounded_and_each_call_counts_its_own(monkeypatch):
    client = Client({BUCKET: {}})
    client.failing[("bucket_exists", BUCKET)] = no_answer()
    store, started = restarting_store(monkeypatch, client)
    assert store.delete_bucket(BUCKET)[0] is False
    assert len(started) == swift_stream_service.STORE_RESTARTS_PER_CALL
    assert store.delete_bucket(BUCKET)[0] is False
    assert len(started) == 2 * swift_stream_service.STORE_RESTARTS_PER_CALL


def test_the_calls_one_call_makes_count_into_its_restarts(monkeypatch):
    client = Client({BUCKET: {"a": b"1"}})
    client.failing[("remove_object", "a")] = no_answer()
    store, started = restarting_store(monkeypatch, client)
    assert store.delete_bucket(BUCKET)[0] is False
    assert len(started) == swift_stream_service.STORE_RESTARTS_PER_CALL


def test_a_look_at_an_object_says_it_is_there_or_not_and_raises_no_answer_past_its_restarts(monkeypatch):
    client = Client({BUCKET: {"a": b"1"}})
    store, started = restarting_store(monkeypatch, client)
    assert store.is_object_in_bucket(BUCKET, "a")[0] is True
    assert store.is_object_in_bucket(BUCKET, "b")[0] is False
    assert store.is_object_in_bucket("another bucket", "a")[0] is False
    assert started == []
    client.failing[("stat_object", "a")] = no_answer()
    with pytest.raises(swift_stream_service.StoreUnanswered):
        store.is_object_in_bucket(BUCKET, "a")
    assert len(started) == swift_stream_service.STORE_RESTARTS_PER_CALL


def test_an_s3_error_of_the_store_restarts_nothing(monkeypatch):
    client = Client({BUCKET: {"a": b"1"}})
    store, started = restarting_store(monkeypatch, client)
    client.failing.update({("stat_object", "a"): "MethodNotAllowed", ("bucket_exists", BUCKET): "InvalidRequest"})
    with pytest.raises(swift_stream_service.S3Error):
        store.is_object_in_bucket(BUCKET, "a")
    assert store.delete_bucket(BUCKET)[0] is False and started == []


# ------------------------------------------------- the deadline of a thread

def test_an_orders_uploads_send_their_parts_from_the_thread_that_holds_the_deadline(agent, monkeypatch, tmp_path):
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert len(client.parallel_uploads) == 3
    assert set(client.parallel_uploads) == {swift_stream_service.STORE_PARALLEL_UPLOADS} == {1}


def test_a_deadline_is_the_threads_that_holds_it(monkeypatch):
    asked = []
    monkeypatch.setattr(swift_stream_service.urllib3.PoolManager, "urlopen",
                        lambda pool, method, url, redirect=True, **kw: asked.append(kw) or Answer(200))
    service = object.__new__(swift_stream_service.SwiftStreamService)
    pool = swift_stream_service._StorePool(service)
    seen = {}

    def other():
        seen["deadline"] = service.deadline
        pool.urlopen("GET", "http://127.0.0.1:9000/b")

    with service.within(time.monotonic() - 1):
        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
        assert service.deadline is not None
    assert seen == {"deadline": None} and asked == [{}]


def test_a_call_whose_request_passed_the_deadline_raises_deadline_passed_in_its_caller():
    client = Client({BUCKET: {}})
    client.failing[("bucket_exists", BUCKET)] = swift_stream_service.StoreDeadlinePassed("the deadline passed")
    store = store_over(client)
    with store.within(time.monotonic() + 60):
        with pytest.raises(utils.DeadlinePassed) as raised:
            store.delete_bucket(BUCKET)
    assert isinstance(raised.value.__cause__, swift_stream_service.StoreDeadlinePassed)
    assert store.create_bucket("another") == (True, "Bucket, another successfully created!")


class Answer:
    """An answer of urllib3's pool: `status` and its headers."""

    def __init__(self, status, headers=None):
        self.status = status
        self.headers = headers or {}
        self.released = False

    def drain_conn(self):
        pass

    def release_conn(self):
        self.released = True


def pool_over(monkeypatch, answers):
    """A _StorePool whose service holds no deadline, over a stand-in of
    urllib3's urlopen that gives `answers` in turn (an exception is raised,
    "silent" is a read that ends with no byte at its time-out), and a clock
    that its waits move; returns (pool, service, the requests' keywords, the
    waits, the clock)."""
    clock = [1_000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    waits = []
    monkeypatch.setattr(swift_stream_service.time, "sleep", lambda s: waits.append(s) or clock.__setitem__(
        0, clock[0] + s))
    asked = []

    def urlopen(pool, method, url, redirect=True, **kw):
        asked.append(kw)
        answer = answers.pop(0) if answers else Answer(200)
        if answer == "silent":
            clock[0] += kw["timeout"].read_timeout
            raise urllib3.exceptions.ReadTimeoutError(None, url, "Read timed out.")
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(swift_stream_service.urllib3.PoolManager, "urlopen", urlopen)
    service = object.__new__(swift_stream_service.SwiftStreamService)
    return swift_stream_service._StorePool(service), service, asked, waits, clock


def refused():
    return urllib3.exceptions.NewConnectionError(None, "Connection refused")


def test_a_request_the_store_did_not_take_is_sent_again_while_the_deadline_lets_it(monkeypatch):
    reset = urllib3.exceptions.ProtocolError("Connection aborted.", ConnectionResetError())
    unanswered = Answer(503)
    pool, service, asked, waits, clock = pool_over(monkeypatch, [refused(), reset, unanswered])
    with service.within(clock[0] + 60):
        answer = pool.urlopen("HEAD", "http://127.0.0.1:9000/b")
    assert answer.status == 200 and len(asked) == 4 and unanswered.released
    assert waits == [swift_stream_service.STORE_RETRY_WAIT_SECONDS] * 3
    assert all(kw["retries"] is False for kw in asked)


@pytest.mark.parametrize("status", [499, 500, 501, 503, 507])
@pytest.mark.parametrize("length", ["0", "220"])
def test_an_answer_of_499_or_of_500_and_above_is_never_the_requests_with_a_body_or_without(monkeypatch, status, length):
    passed_over = [Answer(status, {"Content-Length": length}) for _ in range(2)]
    pool, service, asked, waits, clock = pool_over(monkeypatch, passed_over[:1])
    with service.within(clock[0] + 60):
        assert pool.urlopen("GET", "http://127.0.0.1:9000/b").status == 200
    assert waits == [swift_stream_service.STORE_RETRY_WAIT_SECONDS] and passed_over[0].released
    with pytest.raises(swift_stream_service.StoreUnanswered, match=f"^the object store answered status {status}$"):
        pool_over(monkeypatch, [passed_over[1]])[0].urlopen("POST", "http://127.0.0.1:9000/b")
    assert passed_over[1].released


@pytest.mark.parametrize("status", [400, 403, 404, 409, 412])
def test_any_other_answer_of_the_store_is_the_requests(monkeypatch, status):
    pool, service, asked, waits, clock = pool_over(monkeypatch, [Answer(status), Answer(status)])
    with service.within(clock[0] + 60):
        assert pool.urlopen("GET", "http://127.0.0.1:9000/b").status == status
    assert pool.urlopen("GET", "http://127.0.0.1:9000/b").status == status
    assert waits == [] and len(asked) == 2


def test_a_request_the_store_takes_none_of_for_10_s_under_a_deadline_is_untaken(monkeypatch):
    pool, service, asked, waits, clock = pool_over(monkeypatch, [refused() for _ in range(100)])
    with service.within(clock[0] + 60):
        with pytest.raises(swift_stream_service.StoreUntaken):
            pool.urlopen("GET", "http://127.0.0.1:9000/b")
    assert clock[0] == 1_000.0 + swift_stream_service.STORE_UNTAKEN_SECONDS == 1_010.0


def test_a_store_that_takes_nothing_up_to_the_deadline_ends_as_not_reached(monkeypatch):
    pool, service, asked, waits, clock = pool_over(monkeypatch, [refused() for _ in range(100)])
    with service.within(clock[0] + 5):
        with pytest.raises(swift_stream_service.StoreNotReached):
            pool.urlopen("GET", "http://127.0.0.1:9000/b")
    assert len(asked) == 5


PUT_OF_A_PART = "http://127.0.0.1:9000/b/payload.etny?partNumber=2&uploadId="


@pytest.mark.parametrize("tries", [1, 4])
def test_a_read_the_deadline_cuts_after_a_try_that_was_not_taken_is_of_a_store_not_reached(monkeypatch, tries):
    pool, service, asked, waits, clock = pool_over(monkeypatch, [Answer(500) for _ in range(tries)] + ["silent"])
    with service.within(clock[0] + 5):
        with pytest.raises(swift_stream_service.StoreNotReached, match=r"up to the deadline \(status 500\)$"):
            pool.urlopen("PUT", "http://127.0.0.1:9000/b")
    assert len(asked) == tries + 1 and clock[0] == 1_005.0


@pytest.mark.parametrize("request_made, answers, reached", [
    (("PUT", "http://127.0.0.1:9000/b"), [], False),
    (("PUT", "http://127.0.0.1:9000/b"), [Answer(409)], True),
    (("PUT", PUT_OF_A_PART + "one"), [], False)], ids=["begun anew", "taken since", "a part of another upload"])
def test_a_try_that_was_not_taken_counts_for_the_call_begun_anew_until_the_store_takes_the_request(
        monkeypatch, request_made, answers, reached):
    method, url = request_made
    pool, service, asked, waits, clock = pool_over(monkeypatch, [Answer(500) for _ in range(10)] + answers + ["silent"])
    with service.within(clock[0] + 15):
        with pytest.raises(swift_stream_service.StoreUntaken):
            pool.urlopen(method, url)
        again = url.replace("uploadId=one", "uploadId=two")
        for _ in answers:
            assert pool.urlopen(method, again).status == 409
        with pytest.raises(swift_stream_service.StoreDeadlinePassed) as ended:
            pool.urlopen(method, again)
    assert isinstance(ended.value, swift_stream_service.StoreNotReached) is not reached and clock[0] == 1_015.0


@pytest.mark.parametrize("seconds, reached", [(0.5, True), (59, True), (60, False), (300, False)])
def test_a_read_the_deadline_cuts_is_of_a_store_not_reached_once_it_waited_60_s(monkeypatch, seconds, reached):
    pool, service, asked, waits, clock = pool_over(monkeypatch, ["silent"])
    with service.within(clock[0] + seconds):
        with pytest.raises(swift_stream_service.StoreDeadlinePassed) as ended:
            pool.urlopen("GET", "http://127.0.0.1:9000/b")
    assert isinstance(ended.value, swift_stream_service.StoreNotReached) is not reached
    assert len(asked) == 1 and waits == [] and swift_stream_service.STORE_REPAIR_SECONDS == 60


def test_a_read_that_ends_before_the_deadline_is_raised_as_it_came(monkeypatch):
    pool, service, asked, waits, clock = pool_over(monkeypatch, ["silent"])
    with service.within(clock[0] + 400):
        with pytest.raises(urllib3.exceptions.ReadTimeoutError):
            pool.urlopen("GET", "http://127.0.0.1:9000/b")
    assert clock[0] == 1_000.0 + swift_stream_service.STORE_REQUEST_SECONDS == 1_300.0


@pytest.mark.parametrize("answers, seconds, held", [
    ([500] * 3 + ["silent"], 5, True), (["silent"], 60, True), (["silent"], 30, False)],
    ids=["500 to each try before the cut", "60 s without a byte", "30 s without a byte"])
def test_the_bucket_is_held_back_by_a_read_the_deadline_cuts_of_a_store_that_was_not_reached(
        agent, monkeypatch, tmp_path, answers, seconds, held):
    monkeypatch.setattr(agent, "_buckets_unprepared", {})
    node, _, _ = bucket_node(agent, monkeypatch, tmp_path, Client())
    pool, service, asked, waits, clock = pool_over(
        monkeypatch, [Answer(answer) if isinstance(answer, int) else answer for answer in answers])
    store = store_over(SimpleNamespace(bucket_exists=lambda bucket: pool.urlopen(
        "HEAD", f"http://127.0.0.1:9000/{bucket}")))
    pool.service = store
    with store.within(clock[0] + seconds), pytest.raises(utils.DeadlinePassed):
        node._EtnyPoXNode__object_store_step(ORDER, "the clean-up of the order's bucket", BUCKET, agent.STEP_CLEAN_UP,
                                             lambda: store.delete_bucket(BUCKET))
    assert len(asked) == len(answers) and clock[0] == 1_000.0 + seconds
    assert list(agent._buckets_unprepared) == [BUCKET] * held


# The bytes of a part the MinIO client sends of an object of more.
PART = 5 * 1024 * 1024
# The steps of an upload of two parts, in the client's order, each by what
# its request is told by: its method and a name of its query.
STEPS = {("GET", "location"): "location", ("POST", "uploads"): "begin", ("PUT", "partNumber=1"): "part 1",
         ("PUT", "partNumber=2"): "part 2", ("POST", "uploadId"): "end", ("DELETE", "uploadId"): "abort"}
DOCUMENTS = {
    "location": "<LocationConstraint/>",
    "begin": "<InitiateMultipartUploadResult><UploadId>one</UploadId></InitiateMultipartUploadResult>",
    "end": "<CompleteMultipartUploadResult><Location>here</Location><Bucket>b</Bucket><Key>payload.etny</Key>"
           "<ETag>&quot;e&quot;</ETag></CompleteMultipartUploadResult>"}


def upload_in_parts(agent, monkeypatch, tmp_path, silent, seconds):
    """({step: how many of it were sent}, the exception) of the upload of
    payload.etny in two parts as a preparation's step under a deadline of
    `seconds`, which ends it: the service over the MinIO client and its pool,
    over a stand-in of urllib3's urlopen that answers each request but those
    of `silent` {step: the numbers of its requests, from 1}, whose read ends
    with no byte at its time-out, and a restart of the store that answers
    False."""
    monkeypatch.setattr(agent, "_buckets_unprepared", {})
    node, _, _ = bucket_node(agent, monkeypatch, tmp_path, Client())
    clock = pool_over(monkeypatch, [])[-1]
    sent = {}

    def urlopen(pool, method, url, redirect=True, **kw):
        step = next(name for (verb, part), name in STEPS.items() if verb == method and part in url)
        sent[step] = sent.get(step, 0) + 1
        if sent[step] in silent.get(step, ()):
            clock[0] += kw["timeout"].read_timeout
            raise urllib3.exceptions.ReadTimeoutError(None, url, "Read timed out.")
        return urllib3.HTTPResponse(DOCUMENTS.get(step, "").encode(), {"ETag": '"e"'}, 204 if step == "abort" else 200)

    monkeypatch.setattr(swift_stream_service.urllib3.PoolManager, "urlopen", urlopen)
    store = store_at(9000)
    with store.within(clock[0] + seconds), pytest.raises(utils.DeadlinePassed) as ended:
        node._EtnyPoXNode__object_store_step(
            ORDER, "the upload of payload.etny", BUCKET, agent.STEP_UPLOAD,
            lambda: store.put_file_content(BUCKET, "payload.etny", "", io.BytesIO(bytes(PART + 1))))
    assert clock[0] == 1_000.0 + seconds
    return sent, ended.value.__cause__


@pytest.mark.parametrize("step", ["part 2", "end"])
def test_an_upload_whose_last_part_or_end_got_no_byte_for_60_s_up_to_the_deadline_holds_its_bucket_back(
        agent, monkeypatch, tmp_path, step):
    sent, ended = upload_in_parts(agent, monkeypatch, tmp_path, {step: [1]}, 90)
    assert sent[step] == 1 and "abort" not in sent
    assert isinstance(ended, swift_stream_service.StoreNotReached) and "no answer for 90 s" in str(ended)
    assert list(agent._buckets_unprepared) == [BUCKET]


@pytest.mark.parametrize("silent", [{"part 2": [1], "abort": [1]}, {"part 2": [1], "begin": [2]}, {"part 2": [1, 2]}],
                         ids=["the abort", "the upload begun anew", "the part sent again"])
def test_an_upload_cut_while_a_part_that_got_no_byte_for_300_s_is_unanswered_holds_its_bucket_back(
        agent, monkeypatch, tmp_path, silent):
    sent, ended = upload_in_parts(agent, monkeypatch, tmp_path, silent, 340)
    assert all(sent[step] == numbers[-1] for step, numbers in silent.items())
    assert isinstance(ended, swift_stream_service.StoreNotReached) and "no answer for 300 s" in str(ended)
    assert list(agent._buckets_unprepared) == [BUCKET]


def test_an_upload_cut_at_its_end_once_the_part_was_answered_since_holds_no_bucket_back(agent, monkeypatch, tmp_path):
    sent, ended = upload_in_parts(agent, monkeypatch, tmp_path, {"part 2": [1], "end": [1]}, 340)
    assert sent["part 2"] == 2 and sent["end"] == 1
    assert not isinstance(ended, swift_stream_service.StoreNotReached) and agent._buckets_unprepared == {}


def not_reached():
    """What a call of the store raises whose requests it took none of up to
    the order's deadline."""
    return swift_stream_service.StoreNotReached(
        "the object store did not take a request up to the deadline (NewConnectionError)")


def ended_by(agent, monkeypatch, tmp_path, caplog, ended):
    """(the node, its store's client, the lines) of an order whose bucket's
    clean-up `ended` at the order's deadline: closed as one whose
    environment did not start."""
    caplog.set_level(logging.INFO)
    client = Client()
    client.failing[("bucket_exists", BUCKET)] = ended
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert results[-1] == (ORDER, f"Order {ORDER}: Task execution failed, the enclave environment did not start "
                                  f"within the order's start time-out of 900 s from its approval")
    return node, client, [r.getMessage() for r in caplog.records]


def test_a_preparation_step_the_store_did_not_take_is_logged_as_such_and_holds_its_bucket(
        agent, monkeypatch, tmp_path, caplog):
    node, client, lines = ended_by(agent, monkeypatch, tmp_path, caplog, not_reached())
    assert [line for line in lines if "did not take the requests of the clean-up of the order's bucket" in line]
    assert not [line for line in lines if "did not answer Ok" in line]
    assert agent._buckets_unprepared[BUCKET][0] == "the clean-up of the order's bucket was ended at the deadline"
    assert agent._buckets_unprepared[BUCKET][2] == agent.STEP_CLEAN_UP and len(held_lines(caplog)) == 1


def test_a_preparation_step_the_orders_deadline_ends_is_logged_as_such_and_holds_no_bucket(
        agent, monkeypatch, tmp_path, caplog):
    node, client, lines = ended_by(agent, monkeypatch, tmp_path, caplog, swift_stream_service.StoreDeadlinePassed(
        "a request of the object store: the deadline passed"))
    assert [line for line in lines if "the clean-up of the order's bucket was ended at the order's deadline" in line]
    assert not [line for line in lines if "did not answer Ok" in line]
    assert agent._buckets_unprepared == {} and held_lines(caplog) == []
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is False


def test_after_a_store_that_was_not_reached_no_order_is_taken_until_a_try_answers_ok_and_the_first_ends_the_hold(
        agent, monkeypatch, tmp_path, caplog):
    node, client, _ = ended_by(agent, monkeypatch, tmp_path, caplog, not_reached())
    for _ in range(2):
        assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is True
        agent._buckets_unprepared[BUCKET][1] -= agent.STORE_PREPARATION_RETRY_SECONDS
        assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is True
    assert agent._buckets_unprepared[BUCKET][3] == 2
    del client.failing[("bucket_exists", BUCKET)]
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is True
    agent._buckets_unprepared[BUCKET][1] -= agent.STORE_PREPARATION_RETRY_SECONDS
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is False and agent._buckets_unprepared == {}
    assert caplog.messages[-1] == (f"The object store prepared the bucket {BUCKET}; the orders it held back are placed "
                                   f"again")


# --------------------------------------------------------- the held buckets

def test_the_clean_up_removes_every_version_and_delete_marker_of_a_bucket():
    client = Client({BUCKET: {"a": b"1"}})
    client.versions[BUCKET] = [("a", "v1"), ("b", "v2"), ("b", "m3")]
    assert store_over(client).delete_bucket(BUCKET)[0] is True
    assert BUCKET not in client.buckets and client.versions[BUCKET] == []


class VersionedStore:
    """A stand-in of the MinIO client over one bucket whose versioning is
    `state` ("never", "enabled" or "suspended"), answering as the node's
    MinIO image does: `entries` [(object name,
    version ID, whether a delete marker)], listed with include_version as
    they stand, an object of a bucket never versioned with the version ID
    'null'. A removal by a version ID, 'null' among them, removes that
    entry; a removal with no version ID removes the object of a bucket never
    versioned, and in a bucket whose versioning is enabled or suspended
    removes nothing and adds a delete marker, a 'null' one where suspended
    (which stands in the place of the name's 'null' entry, the S3 rule of a
    suspended bucket); remove_bucket answers BucketNotEmpty while an entry
    stands. `listed_ids` replaces each listed version ID by None, as a store
    without versions gives an entry with no ID."""

    def __init__(self, state, entries, listed_ids=True):
        self.state = state
        self.entries = list(entries)
        self.listed_ids = listed_ids
        self.exists = True
        self.markers = 0
        self.calls = []

    def bucket_exists(self, bucket):
        return self.exists

    def list_objects(self, bucket, recursive=False, include_version=False):
        assert recursive and include_version
        return [SimpleNamespace(object_name=name, version_id=version if self.listed_ids else None,
                                is_delete_marker=marker) for name, version, marker in self.entries]

    def remove_object(self, bucket, name, version_id=None):
        self.calls.append((name, version_id))
        if version_id is not None:
            self.entries = [e for e in self.entries if (e[0], e[1]) != (name, version_id)]
        elif self.state == "never":
            self.entries = [e for e in self.entries if e[0] != name]
        elif self.state == "enabled":
            self.markers += 1
            self.entries.append((name, f"marker-{self.markers}", True))
        else:
            self.entries = [e for e in self.entries if (e[0], e[1]) != (name, "null")] + [(name, "null", True)]

    def remove_bucket(self, bucket):
        if self.entries:
            raise s3_error("BucketNotEmpty")
        self.exists = False


@pytest.mark.parametrize("state, entries", [
    ("never", [("a", "null", False), ("b/c", "null", False)]),
    ("enabled", [("a", "null", False), ("a", "v2", False), ("a", "v3", False), ("a", "m4", True),
                 ("b", "v5", False)]),
    ("suspended", [("a", "null", False), ("b", "v1", False), ("b", "null", True)])],
    ids=["never versioned", "versioning enabled after a null version", "versioning suspended"])
def test_the_clean_up_removes_each_entry_by_the_version_id_the_listing_gives(state, entries):
    store = VersionedStore(state, entries)
    assert store_over(store).delete_bucket(BUCKET) == (True, f"Bucket, {BUCKET} successfully deleted!")
    assert store.entries == [] and store.exists is False
    assert store.calls == [(name, version) for name, version, _ in entries]


@pytest.mark.parametrize("state", ["enabled", "suspended"])
def test_the_stand_in_keeps_a_versioned_bucket_whose_entries_are_removed_by_name(monkeypatch, state):
    """What the stand-in holds of the node's MinIO image: where the listing
    gives no version ID in a bucket whose versioning is enabled or
    suspended, each removal by name adds a delete marker and the bucket
    stands after the last try."""
    monkeypatch.setattr(swift_stream_service, "STORE_RETRY_WAIT_SECONDS", 0)
    store = VersionedStore(state, [("a", "v1", False)], listed_ids=False)
    assert store_over(store).delete_bucket(BUCKET)[0] is False
    assert store.exists is True and set(store.calls) == {("a", None)} and ("a", "v1", False) in store.entries
    assert ("a", "marker-1" if state == "enabled" else "null", True) in store.entries


def test_an_entry_the_listing_gives_no_version_id_is_removed_by_its_name():
    store = VersionedStore("never", [("a", "null", False)], listed_ids=False)
    assert store_over(store).delete_bucket(BUCKET)[0] is True
    assert store.calls == [("a", None)] and store.entries == [] and store.exists is False


def held_node(agent, client):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("store-preparation")
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node.swift_stream_service = store_over(client)
    return node


@pytest.mark.parametrize("kind, made", [
    ("clean-up", ["bucket_exists", "list_objects", "remove_bucket", "bucket_exists"]),
    ("creation", ["bucket_exists", "list_objects", "remove_bucket", "bucket_exists", "bucket_exists", "make_bucket",
                  "bucket_exists", "bucket_exists", "list_objects", "remove_bucket", "bucket_exists"]),
    ("upload", ["bucket_exists", "list_objects", "remove_bucket", "bucket_exists", "bucket_exists", "make_bucket",
                "bucket_exists", "put_object", "bucket_exists", "list_objects", "remove_object", "remove_bucket",
                "bucket_exists"])])
def test_the_try_of_a_held_bucket_makes_the_step_that_did_not_answer_ok(agent, kind, made):
    client = Client({BUCKET: {}})
    node = held_node(agent, client)
    agent.record_bucket_preparation(node.logger, BUCKET, "a step", kind)
    agent._buckets_unprepared[BUCKET][1] -= agent.STORE_PREPARATION_RETRY_SECONDS
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is False
    assert [call[0] for call in client.calls] == made


def test_a_held_upload_whose_upload_fails_stays_held(agent):
    client = Client({BUCKET: {}})
    client.failing[("put_object", agent.STORE_PROBE_OBJECT)] = "InternalError"
    node = held_node(agent, client)
    agent.record_bucket_preparation(node.logger, BUCKET, "the upload of input.txt", agent.STEP_UPLOAD)
    agent._buckets_unprepared[BUCKET][1] -= agent.STORE_PREPARATION_RETRY_SECONDS
    assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is True
    assert agent._buckets_unprepared[BUCKET][2] == agent.STEP_UPLOAD
    assert agent._buckets_unprepared[BUCKET][0].startswith(f"the upload of an empty object of {BUCKET}")


def test_a_hold_three_tries_did_not_end_is_logged_as_an_error_at_each_further_try(agent, caplog):
    caplog.set_level(logging.INFO)
    client = Client({BUCKET: {"left": b"x"}})
    client.versions[BUCKET] = []
    client.failing[("remove_object", "left")] = "InternalError"
    node = held_node(agent, client)
    agent.record_bucket_preparation(node.logger, BUCKET, "the clean-up of the order's bucket")
    errors = []
    for _ in range(5):
        agent._buckets_unprepared[BUCKET][1] -= agent.STORE_PREPARATION_RETRY_SECONDS
        assert node._EtnyPoXNode__store_holds_back(TRUSTEDZONE) is True
        errors.append(len([r for r in caplog.records if r.levelno == logging.ERROR]))
    assert errors == [0, 0, 0, 1, 2]
    assert agent._buckets_unprepared[BUCKET][3] == 5
    assert len(held_lines(caplog)) == 1


# ----------------------------------------------- an environment left standing

def test_the_environment_holds_back_while_its_removal_does_not_read_back_clean(agent, monkeypatch, tmp_path, caplog):
    from test_environment_removal import Docker, on
    caplog.set_level(logging.INFO)
    removal = agent.remove_enclave_environment
    with monkeypatch.context() as patched:
        on(patched, agent, Docker({"las": "a" * 12}))
        patched.setattr(agent, "run_subprocess_status", lambda args, timeout, logger, env=None: (1, "refused"))
        assert agent.remove_enclave_environment(logging.getLogger("store-preparation"), ("las",)) is not None
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    assert node._EtnyPoXNode__environment_holds_back() is True
    agent._environment_standing[1] -= agent.ENVIRONMENT_REMOVAL_RETRY_SECONDS
    slots = []
    monkeypatch.setattr(agent, "try_acquire_task_slot", lambda name: slots.append("taken") or True)
    monkeypatch.setattr(agent, "release_task_slot", lambda name: slots.append("released"))
    with monkeypatch.context() as patched:
        on(patched, agent, Docker())
        patched.setattr(agent, "remove_enclave_environment", removal)
        assert node._EtnyPoXNode__environment_holds_back() is False
    assert slots == ["taken", "released"]
    lines = [r.getMessage() for r in caplog.records if "enclave environment" in r.getMessage()]
    assert len([line for line in lines if line.startswith("The enclave environment was not removed")]) == 1
    assert lines[-1] == "The enclave environment is removed; the orders it held back are placed again"


# ------------------------------------------------ the idle loop tries them again

@pytest.fixture
def idle_node(agent, monkeypatch):
    """(node, client, docker): a node of the network of TRUSTEDZONE, which it
    runs, with a store over `client` whose bucket holds an object that is
    not removed, docker's commands over `docker`, whose container `las` is
    not removed; both held back, their last tries 300 s old. pass_() is a
    pass of its idle loop, whose every other duty is a stand-in."""
    from test_environment_removal import Docker, on
    client = Client({BUCKET: {"left": b"x"}})
    client.failing[("remove_object", "left")] = "InternalError"
    docker = Docker({"las": "a" * 12})
    on(monkeypatch, agent, docker)
    node = held_node(agent, client)
    for name, value in (("replication_only", False), ("trustedzones", {TRUSTEDZONE: "dcap"}),
                        ("integration_images", [TRUSTEDZONE]), ("matching", None),
                        ("network_config", SimpleNamespace(block_time=5)), ("verdicts", None),
                        ("start_tests_pending", False), ("stopped_on_unsafe_only_platform", lambda: False)):
        setattr(node, f"_EtnyPoXNode__{name}", value)
    for name in ("farm_tick", "verdicts_tick", "maybe_clear_ipfs_cache", "collect_asked_garbage",
                 "maybe_sync_ipfs_peers", "look_at_builds", "maybe_retry_integration_tests"):
        setattr(node, f"_EtnyPoXNode__{name}", lambda: None)
    node.storage = SimpleNamespace(connect=lambda attempts: True, api_up=False)
    monkeypatch.setattr(agent, "integration_test_passed", {TRUSTEDZONE: "a tree"})
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    monkeypatch.setattr(agent, "_order_looks", {})
    monkeypatch.setattr(agent, "_hold_tries_put_off", set())

    class OnePass(threading.Event):
        def wait(self, timeout=None):
            self.set()
            return True
    monkeypatch.setattr(agent, "stop_of", lambda name: OnePass())
    kept = docker.status
    monkeypatch.setattr(agent, "run_subprocess_status", lambda args, timeout, logger, env=None: (1, "refused"))
    assert agent.remove_enclave_environment(node.logger, ("las",)) is not None
    monkeypatch.setattr(agent, "run_subprocess_status", kept)
    agent.record_bucket_preparation(node.logger, BUCKET, "the clean-up of the order's bucket")
    agent.record_bucket_preparation(node.logger, "another-v3", "the clean-up of the order's bucket")
    client.calls.clear()
    docker.commands.clear()
    return node, client, docker


def aged(agent):
    """Each hold's last try STORE_PREPARATION_RETRY_SECONDS and more ago."""
    if agent._environment_standing is not None:
        agent._environment_standing[1] -= agent.ENVIRONMENT_REMOVAL_RETRY_SECONDS
    for entry in agent._buckets_unprepared.values():
        entry[1] -= agent.STORE_PREPARATION_RETRY_SECONDS


def test_the_idle_loop_tries_each_hold_again_at_its_pace_until_it_ends(agent, monkeypatch, idle_node, caplog):
    caplog.set_level(logging.INFO)
    node, client, docker = idle_node
    # Within 300 s of the last try nothing is tried.
    node.resume_processing()
    assert client.calls == [] and docker.commands == []
    aged(agent)
    node.resume_processing()
    # The environment is removed and read back; the bucket's object stays,
    # and the bucket of a trustedzone the node does not run is left.
    assert agent._environment_standing is None and docker.containers == {}
    assert ("remove_object", BUCKET, "left") in client.calls and BUCKET in agent._buckets_unprepared
    assert not [call for call in client.calls if "another-v3" in call]
    del client.failing[("remove_object", "left")]
    aged(agent)
    node.resume_processing()
    assert list(agent._buckets_unprepared) == ["another-v3"] and BUCKET not in client.buckets
    assert agent.get_task_running_on() is None
    lines = [r.getMessage() for r in caplog.records]
    assert "The enclave environment is removed; the orders it held back are placed again" in lines
    assert f"The object store prepared the bucket {BUCKET}; the orders it held back are placed again" in lines


@pytest.mark.parametrize("held_by", ["the slot", "an order of the node", "a look that raises"])
def test_no_hold_is_tried_while_the_slot_is_held_an_order_is_live_or_the_orders_are_not_read(
        agent, monkeypatch, idle_node, caplog, held_by):
    node, client, docker = idle_node
    aged(agent)
    if held_by == "an order of the node":
        monkeypatch.setattr(agent, "_order_looks", {"another": lambda: 7})
    elif held_by == "a look that raises":
        monkeypatch.setattr(agent, "_order_looks", {"another": lambda: (_ for _ in ()).throw(ConnectionError("no"))})
    else:
        assert agent.try_acquire_task_slot("another")
    try:
        node.resume_processing()
        assert node._EtnyPoXNode__environment_holds_back() and node._EtnyPoXNode__store_holds_back(TRUSTEDZONE)
    finally:
        agent.release_task_slot("another")
    assert client.calls == [] and docker.commands == [] and agent.get_task_running_on() is None
    assert [m for m in caplog.messages if "were not read" in m] == ([
        "The orders of the node on another were not read: what holds the node's orders back is not tried again until "
        "the orders of every network were read"] if held_by == "a look that raises" else [])


def test_the_lines_of_a_hold_say_that_it_is_tried_again_between_orders(agent, caplog):
    caplog.set_level(logging.WARNING)
    log = logging.getLogger("store-preparation")
    agent.record_bucket_preparation(log, BUCKET, "a step")
    agent.record_bucket_preparation(log, INTEGRATION, "a step")
    agent.record_environment_removal(log, "docker still holds a container")
    assert caplog.messages == [
        f"The object store did not prepare the bucket {BUCKET} (a step); no order of its trustedzone is placed or "
        f"approved until a preparation answers Ok, tried again between orders every 300 s",
        f"The object store did not prepare the bucket {INTEGRATION} (a step); no order of any trustedzone is placed or "
        f"approved until a preparation answers Ok, tried again between orders every 300 s",
        "The enclave environment was not removed (docker still holds a container); no order is placed or approved until "
        "a removal reads back that nothing stands, made again between orders every 300 s"]
