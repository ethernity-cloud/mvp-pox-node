"""The users of the node's object store (store_access.py): the four policies,
statement for statement, as literals and as etny-nodenithy's own tests build
three of them; the names of buckets a policy is made for; the users of each
kind of run with the order of the admin calls that make them and read them
back, each of them failing in turn or answered and not done; the removal of
every user; and that no line and no error
holds a value of a login. The admin calls are stand-ins (store_standin.py),
and minio's own client once over a stand-in of its pool. Each login here is
drawn by the code under test."""
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.parse
from pathlib import Path

import pytest
import urllib3
from minio.crypto import decrypt, encrypt

import store_access
import swift_stream_service
import utils
from store_standin import STORE, AdminStore, Clock, StoreDocker, admin_answer, no_connection

REPOSITORY = Path(__file__).resolve().parents[2]
LOG = logging.getLogger("store-users")
BUCKET, INTEGRATION = "etny-pynithy-testnet-v3", "etny-bucket-integration"
TRUSTEDZONE, SECURELOCK = "etny-trustedzone", "etny-securelock"
ORDER, TEST, PROBE = store_access.ORDER_RUN, store_access.INTEGRATION_TEST_RUN, store_access.PROBE_RUN

TRUSTEDZONE_POLICY = """
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetBucketLocation","s3:ListBucket","s3:ListBucketMultipartUploads"],
  "Resource":["arn:aws:s3:::<B>"]},
 {"Effect":"Allow","Action":["s3:GetObject"],"Resource":["arn:aws:s3:::<B>/*"]},
 {"Effect":"Allow","Action":["s3:PutObject","s3:ListMultipartUploadParts"],"Resource":[
  "arn:aws:s3:::<B>/session.wallet.proof","arn:aws:s3:::<B>/task.securelock","arn:aws:s3:::<B>/task.clock.securelock",
  "arn:aws:s3:::<B>/session.config.securelock","arn:aws:s3:::<B>/session.control.securelock",
  "arn:aws:s3:::<B>/payload.etny.securelock","arn:aws:s3:::<B>/payload.securelock",
  "arn:aws:s3:::<B>/input.txt.securelock","arn:aws:s3:::<B>/input.securelock",
  "arn:aws:s3:::<B>/session.input.*.securelock","arn:aws:s3:::<B>/state.*.enc",
  "arn:aws:s3:::<B>/session.output.*.proof","arn:aws:s3:::<B>/session.output.*.bin",
  "arn:aws:s3:::<B>/session.output.*.commits",
  "arn:aws:s3:::<B>/transaction.txt","arn:aws:s3:::<B>/transaction.call","arn:aws:s3:::<B>/result.txt"]},
 {"Effect":"Deny","Action":["admin:*"]}
]}"""
SECURELOCK_POLICY = """
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetBucketLocation","s3:ListBucket","s3:ListBucketMultipartUploads"],
  "Resource":["arn:aws:s3:::<B>"]},
 {"Effect":"Allow","Action":["s3:GetObject"],"Resource":["arn:aws:s3:::<B>/*"]},
 {"Effect":"Allow","Action":["s3:PutObject"],"Resource":[
  "arn:aws:s3:::<B>/securelock.ready.securelock","arn:aws:s3:::<B>/securelock.ready",
  "arn:aws:s3:::<B>/securelock.heartbeat.securelock","arn:aws:s3:::<B>/securelock.heartbeat",
  "arn:aws:s3:::<B>/run.started.securelock","arn:aws:s3:::<B>/run.started",
  "arn:aws:s3:::<B>/session.ready.securelock","arn:aws:s3:::<B>/session.ready",
  "arn:aws:s3:::<B>/result_code.txt.securelock","arn:aws:s3:::<B>/result_code.trustedzone",
  "arn:aws:s3:::<B>/state.want.*"]},
 {"Effect":"Allow","Action":["s3:PutObject","s3:ListMultipartUploadParts","s3:AbortMultipartUpload"],"Resource":[
  "arn:aws:s3:::<B>/session.output.*.securelock",
  "arn:aws:s3:::<B>/session.output.?","arn:aws:s3:::<B>/session.output.??",
  "arn:aws:s3:::<B>/session.output.???","arn:aws:s3:::<B>/session.output.????",
  "arn:aws:s3:::<B>/result.txt.securelock","arn:aws:s3:::<B>/result.trustedzone"]},
 {"Effect":"Deny","Action":["admin:*"]}
]}"""
INTEGRATION_TEST_POLICY = """
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetBucketLocation","s3:ListBucket"],"Resource":["arn:aws:s3:::<B>"]},
 {"Effect":"Allow","Action":["s3:GetObject"],"Resource":["arn:aws:s3:::<B>/*"]},
 {"Effect":"Allow","Action":["s3:PutObject"],"Resource":["arn:aws:s3:::<B>/capability.etny",
  "arn:aws:s3:::<B>/capability.time.etny","arn:aws:s3:::<B>/context_test.etny"]},
 {"Effect":"Deny","Action":["admin:*"]}
]}"""
PROBE_POLICY = """
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetBucketLocation","s3:ListBucket"],"Resource":["arn:aws:s3:::<B>"]},
 {"Effect":"Allow","Action":["s3:GetObject"],"Resource":["arn:aws:s3:::<B>/*"]},
 {"Effect":"Allow","Action":["s3:PutObject"],"Resource":["arn:aws:s3:::<B>/probe.*.etny"]},
 {"Effect":"Deny","Action":["admin:*"]}
]}"""
# {kind of run: (its bucket, {service: (its user's letters, its policy)})}.
USERS = {ORDER: (BUCKET, {TRUSTEDZONE: ("ecldtz", TRUSTEDZONE_POLICY), SECURELOCK: ("ecldsl", SECURELOCK_POLICY)}),
         TEST: (INTEGRATION, {TRUSTEDZONE: ("ecldit", INTEGRATION_TEST_POLICY)}),
         PROBE: (INTEGRATION, {TRUSTEDZONE: ("ecldpb", PROBE_POLICY)})}


def literal(text, bucket):
    return json.loads(text.replace("<B>", bucket))


# ---------------------------------------------------------------- the policies

@pytest.mark.parametrize("policy, text, bucket", [
    (store_access.trustedzone_policy, TRUSTEDZONE_POLICY, BUCKET),
    (store_access.securelock_policy, SECURELOCK_POLICY, BUCKET),
    (store_access.integration_test_policy, INTEGRATION_TEST_POLICY, INTEGRATION),
    (store_access.probe_policy, PROBE_POLICY, INTEGRATION)], ids=lambda value: getattr(value, "__name__", ""))
def test_each_policy_is_its_document_member_for_member(policy, text, bucket):
    document = policy(bucket)
    assert json.loads(json.dumps(document)) == literal(text, bucket)
    other = policy("another.bucket-1")
    assert other == literal(text, "another.bucket-1") and bucket not in json.dumps(other)


# The commit of etny-nodenithy whose tests build the policies of its enclaves'
# users, and the module that does.
NODENITHY_COMMIT = "616bc0e69ee74b7fdbe868d61f4e08cee8dd1b65"
NODENITHY_POLICIES = "v3/build/trustedzone/test/store_policies.js"


def nodenithy_policies():
    """The text of NODENITHY_POLICIES at NODENITHY_COMMIT; the test skips
    where no checkout of etny-nodenithy holds it, or node is not installed."""
    from test_probe_compose import NODENITHY_ENV, nodenithy_checkout
    checkout = nodenithy_checkout()
    shown = None if checkout is None else subprocess.run(
        ["git", "-C", str(checkout), "show", f"{NODENITHY_COMMIT}:{NODENITHY_POLICIES}"], capture_output=True)
    if shown is None or shown.returncode != 0:
        pytest.skip(f"no checkout of etny-nodenithy holds {NODENITHY_COMMIT} ({NODENITHY_ENV})")
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    return shown.stdout.decode("utf-8")


def test_the_trustedzones_and_the_probes_policies_are_those_etny_nodenithy_tests_its_enclaves_under(tmp_path):
    (tmp_path / "store_policies.js").write_text(nodenithy_policies(), encoding="utf-8")
    script = ("const p = require('./store_policies.js'); process.stdout.write(JSON.stringify("
              f"[p.trustedzone('{BUCKET}'), p.integrationTest(), p.probe(), p.INTEGRATION_BUCKET]))")
    ran = subprocess.run([shutil.which("node"), "-e", script], cwd=tmp_path, capture_output=True, timeout=60)
    assert ran.returncode == 0, ran.stderr.decode(errors="replace")
    trustedzone, integration_test, probe, bucket = json.loads(ran.stdout.decode("utf-8"))
    assert bucket == INTEGRATION
    assert store_access.trustedzone_policy(BUCKET) == trustedzone
    assert store_access.integration_test_policy(INTEGRATION) == integration_test
    assert store_access.probe_policy(INTEGRATION) == probe


@pytest.mark.parametrize("bucket", ["*", "etny-*-v3", "etny-?-v3", "ab", "Etny-v3", "etny_v3", "-etny-v3", "etny-v3-",
                                    "etny v3", "etny/v3", "etny-v3\n", "", "a" * 64, "etny-é-v3", ".etny-v3"])
def test_for_a_bucket_of_another_name_nothing_is_made(monkeypatch, bucket):
    admin = AdminStore(monkeypatch)
    for kind in USERS:
        with pytest.raises(store_access.AccessFailed) as failed:
            store_access.create_users(LOG, kind, bucket)
        assert str(failed.value) == "the bucket's name is not one a user's policy is made for"
    assert admin.clients == [] and admin.calls == []


@pytest.mark.parametrize("bucket", ["abc", "a" * 63, "etny-pynithy-v3", "a.b-c", "0a0"])
def test_a_bucket_of_the_form_is_given_its_users(monkeypatch, bucket):
    admin = AdminStore(monkeypatch)
    assert len(store_access.create_users(LOG, ORDER, bucket)) == 2 == len(admin.policies)


# ------------------------------------------------------------------- the users

@pytest.mark.parametrize("kind", list(USERS))
def test_each_enclave_of_a_run_is_given_a_user_of_its_own_policy(monkeypatch, kind):
    admin = AdminStore(monkeypatch)
    bucket, services = USERS[kind]
    made = store_access.create_users(LOG, kind, bucket)
    assert list(made) == list(services)
    calls = []
    for service, (letters, policy) in services.items():
        user = made[service]
        assert re.fullmatch(letters + "[0-9a-f]{14}", user.access) and re.fullmatch("[0-9a-f]{40}", user.secret)
        assert admin.users[user.access] == [user.secret, f"ecld-{user.access}"]
        assert admin.policies[f"ecld-{user.access}"] == literal(policy, bucket)
        calls += [("policy_add", f"ecld-{user.access}"), ("user_add", user.access),
                  ("policy_set", f"ecld-{user.access}")]
    calls += [("user_list", None), ("policy_list", None)]
    assert admin.calls == calls and len(admin.users) == len(admin.policies) == len(services)
    again = store_access.create_users(LOG, kind, bucket)
    values = [value for users in (made, again) for user in users.values() for value in user]
    assert len(set(values)) == len(values)


CALLS = [("policy_add", "the policy of {}'s user"), ("user_add", "{}'s user"),
         ("policy_set", "the policy set on {}'s user")]


@pytest.mark.parametrize("kind, at", [(kind, at) for kind in USERS for at in range(3 * len(USERS[kind][1]))])
@pytest.mark.parametrize("error, said", [
    (admin_answer(500), "MinioAdminException, status 500"), (admin_answer(403), "MinioAdminException, status 403"),
    (no_connection(), "NewConnectionError")], ids=["500", "403", "no connection"])
def test_a_call_that_fails_ends_the_making_and_is_named_with_its_class_alone(monkeypatch, tmp_path, kind, at, error,
                                                                             said):
    """The file a policy is handed to minio's client in is gone by then."""
    monkeypatch.setattr(store_access.tempfile, "tempdir", str(tmp_path))
    admin = AdminStore(monkeypatch)
    bucket, services = USERS[kind]
    call, text = CALLS[at % 3]
    service = list(services)[at // 3]
    called, made = admin.called, []

    def failing(name, *args):
        made.append(name)
        if len(made) == at + 1:
            raise error
        return called(name, *args)
    admin.called = failing
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.create_users(LOG, kind, bucket)
    assert str(failed.value) == f"{text.format(service)} ({said})" and made[-1] == call and len(made) == at + 1
    assert failed.value.__cause__ is None and failed.value.__suppress_context__
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("call, text", [("user_list", "the users made, read back"),
                                        ("policy_list", "the policies made, read back")])
@pytest.mark.parametrize("error, said", [(admin_answer(500), "MinioAdminException, status 500"),
                                         (no_connection(), "NewConnectionError")], ids=["500", "no connection"])
def test_a_list_of_the_read_back_that_fails_ends_the_making(monkeypatch, call, text, error, said):
    admin = AdminStore(monkeypatch)
    admin.failing[call, None] = error
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.create_users(LOG, ORDER, BUCKET)
    assert str(failed.value) == f"{text} ({said})"


@pytest.mark.parametrize("kind, service", [(kind, service) for kind in USERS for service in USERS[kind][1]])
@pytest.mark.parametrize("call, missing", [
    ("user_add", "{}'s user"), ("policy_set", "the policy set on {}'s user"), ("policy_add", "the policy of {}'s user")])
def test_a_call_answered_and_not_done_is_found_by_the_read_back(monkeypatch, kind, service, call, missing):
    """Each call of each service of a run: what the store does not hold is
    named with its service and with no access key."""
    admin = AdminStore(monkeypatch)
    bucket, services = USERS[kind]
    works, before = admin.called, []

    def called(name, *args):
        works(name, *args)
        if name == call:
            before.append(name)
            admin.undone = {call: int(len(before) == list(services).index(service) + 1)}
    admin.called = called
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.create_users(LOG, kind, bucket)
    assert str(failed.value) == (f"the store answered the making of the users and does not hold "
                                 f"{missing.format(service)}")
    assert [name for name, _ in admin.calls[-2:]] == ["user_list", "policy_list"]
    assert [name for name, _ in admin.calls].count("user_list") == 1 and len(admin.calls) == 3 * len(services) + 2


@pytest.mark.parametrize("held, missing", [
    (None, "{}'s user"), ("enabled", "{}'s user"), ({"policyName": "its own", "status": "disabled"}, "{}'s user enabled"),
    ({"policyName": "its own"}, "{}'s user enabled"), ({"status": "enabled"}, "the policy set on {}'s user"),
    ({"policyName": "readwrite", "status": "enabled"}, "the policy set on {}'s user"),
    ({"policyName": "its own,readwrite", "status": "enabled"}, "the policy set on {}'s user")],
    ids=["null", "a text", "disabled", "no status", "no policy", "another policy", "a second policy"])
def test_a_user_that_is_not_enabled_or_names_another_policy_is_not_held(monkeypatch, held, missing):
    admin = AdminStore(monkeypatch)

    def user_list():
        (access,) = admin.users
        return json.dumps({access: {**held, **({"policyName": held["policyName"].replace("its own", f"ecld-{access}")}
                                               if "policyName" in held else {})} if isinstance(held, dict) else held})
    admin.user_list = user_list
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.create_users(LOG, TEST, INTEGRATION)
    assert str(failed.value).endswith(f"does not hold {missing.format(TRUSTEDZONE)}")


def test_the_making_ends_at_its_deadline_as_one(monkeypatch):
    clock, sent = Clock(monkeypatch), []
    monkeypatch.setattr(store_access, "_endpoint", "127.0.0.1:9000")

    def urlopen(pool, method, url, redirect=True, **kw):
        sent.append(kw["timeout"].read_timeout)
        clock.now += 4
        return Answer(200, b"")
    monkeypatch.setattr(urllib3.PoolManager, "urlopen", urlopen)
    with pytest.raises(utils.DeadlinePassed):
        store_access.create_users(LOG, ORDER, BUCKET, clock.now + 15)
    assert sent == [10, 10, 7, 3]


class Answer:
    """An answer of urllib3's pool as minio's admin client reads it."""

    def __init__(self, status, data):
        self.status, self.data, self.headers = status, data, {}
        self.at = 0

    def read(self, amt=None, **kw):
        piece = self.data[self.at:] if amt is None else self.data[self.at:self.at + amt]
        self.at += len(piece)
        return piece

    def stream(self, amt=None, **kw):
        while self.at < len(self.data):
            yield self.read(amt)

    def close(self):
        pass

    def release_conn(self):
        pass


def test_minios_own_client_sends_the_calls_and_reads_the_lists(monkeypatch):
    """The requests MinioAdmin makes of a run's users and of their removal,
    its bodies and answers encrypted under the root's secret."""
    root, sent, users, policies = store_access.store_root(LOG), [], {}, {}
    monkeypatch.setattr(store_access, "_endpoint", "127.0.0.1:9000")

    def urlopen(pool, method, url, redirect=True, **kw):
        parts = urllib.parse.urlsplit(url)
        call, query = parts.path.rsplit("/", 1)[1], dict(urllib.parse.parse_qsl(parts.query))
        assert parts.netloc == "127.0.0.1:9000" and root.access in kw["headers"]["Authorization"]
        sent.append((method, call))
        if call == "list-users":
            return Answer(200, encrypt(json.dumps(users).encode(), root.secret))
        if call == "list-canned-policies":
            return Answer(200, json.dumps(policies).encode())
        if call == "add-canned-policy":
            policies[query["name"]] = json.loads(kw["body"])
        elif call == "add-user":
            users[query["accessKey"]] = json.loads(decrypt(Answer(200, kw["body"]), root.secret))
        elif call == "remove-user":
            del users[query["accessKey"]]
        elif call == "remove-canned-policy":
            del policies[query["name"]]
        else:
            assert (query["policyName"], query["isGroup"]) == (f"ecld-{query['userOrGroup']}", "false")
            users[query["userOrGroup"]]["policyName"] = query["policyName"]
        return Answer(200, b"")
    monkeypatch.setattr(urllib3.PoolManager, "urlopen", urlopen)
    made = store_access.create_users(LOG, TEST, INTEGRATION)
    (user,) = made.values()
    assert users == {user.access: {"status": "enabled", "secretKey": user.secret,
                                   "policyName": f"ecld-{user.access}"}}
    assert policies == {f"ecld-{user.access}": literal(INTEGRATION_TEST_POLICY, INTEGRATION)}
    store_access.sweep(LOG)
    assert users == {} and policies == {}
    assert [method for method, _ in sent] == ["PUT"] * 3 + ["GET"] * 2 + ["GET", "DELETE", "GET", "DELETE"]


# ------------------------------------------------------------------- the sweep

def test_the_sweep_removes_every_user_and_the_agents_policies_and_says_how_many(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    admin = AdminStore(monkeypatch)
    store_access.create_users(LOG, ORDER, BUCKET)
    admin.users["of another name"] = ["a secret", None]
    admin.policies["readwrite"] = {}
    store_access.sweep(LOG)
    assert admin.users == {} and list(admin.policies) == ["readwrite"]
    assert caplog.messages == ["The object store's users are removed: 3 users, 2 policies"]
    store_access.sweep(LOG)
    assert len(caplog.messages) == 1


def test_a_user_or_a_policy_that_is_gone_by_then_counts_as_removed(monkeypatch):
    admin = AdminStore(monkeypatch)
    store_access.create_users(LOG, ORDER, BUCKET)
    admin.failing = {("user_remove", None): admin_answer(404), ("policy_remove", None): admin_answer(404)}
    store_access.sweep(LOG)
    assert [call for call, _ in admin.calls[8:]] == ["user_list", "user_remove", "user_remove", "policy_list",
                                                     "policy_remove", "policy_remove"]


@pytest.mark.parametrize("call", ["user_list", "user_remove", "policy_list", "policy_remove"])
@pytest.mark.parametrize("error", [admin_answer(500), admin_answer(403), no_connection()],
                         ids=["500", "403", "no connection"])
def test_a_call_of_the_sweep_that_fails_is_raised(monkeypatch, call, error):
    admin = AdminStore(monkeypatch)
    store_access.create_users(LOG, TEST, INTEGRATION)
    admin.failing[(call, None)] = error
    with pytest.raises(type(error)):
        store_access.sweep(LOG)
    assert admin.calls[-1][0] == call


@pytest.mark.parametrize("text", ["", "[]", "7", '"a"'])
def test_a_list_of_another_form_is_no_list(monkeypatch, text):
    admin = AdminStore(monkeypatch)
    admin.answers = [text]
    with pytest.raises(ValueError):
        store_access.sweep(LOG)
    assert [call for call, _ in admin.calls] == ["user_list"]


def test_an_empty_list_written_as_null_holds_no_user(monkeypatch):
    admin = AdminStore(monkeypatch)
    admin.answers = ["null"]
    store_access.sweep(LOG)
    assert [call for call, _ in admin.calls] == ["user_list", "policy_list"]


# ------------------------------------------------------------------- the lines

def test_no_line_of_the_agents_own_at_any_level_holds_a_value_of_a_login(monkeypatch, caplog):
    """A start of the store that replaces its container, the users of each
    kind of run and the sweep, each call once answered and once refused with
    a body that names the access key. The store's client is a stand-in: no
    line of minio's or urllib3's is among them."""
    caplog.set_level(0)
    Clock(monkeypatch)
    docker, admin = StoreDocker(monkeypatch, {STORE: ["", True]}), AdminStore(monkeypatch)
    monkeypatch.setattr(swift_stream_service, "_store_started", False)
    monkeypatch.setattr(swift_stream_service, "_forms_not_taken", set())
    root = store_access.store_root(LOG)
    values, texts = list(root), []
    admin.answers = [admin_answer(403), admin_answer(503)]
    add = admin.user_add

    def user_add(access, secret):
        values.extend((access, secret))
        return add(access, secret)
    admin.user_add = user_add
    swift_stream_service.object_store_start(LOG, lambda: True)
    for kind, (bucket, _) in USERS.items():
        store_access.create_users(LOG, kind, bucket)
        for call in ("policy_add", "user_add", "policy_set"):
            admin.failing = {(call, None): admin_answer(403)}
            with pytest.raises(store_access.AccessFailed) as failed:
                store_access.create_users(LOG, kind, bucket)
            texts += [str(failed.value), repr(failed.value)]
        admin.failing = {}
        store_access.sweep(LOG)
    monkeypatch.setattr(swift_stream_service, "_store_started", False)
    admin.failing = {("user_list", None): admin_answer(403)}
    swift_stream_service.object_store_start(LOG, lambda: True)
    admin.failing = {("policy_list", None): admin_answer(403)}
    swift_stream_service.object_store_start(LOG, lambda: True)
    lines = [record.getMessage() for record in caplog.records] + texts
    assert len(values) > 10 and len(lines) > 10
    for value in values:
        assert not [line for line in lines if value in line]
