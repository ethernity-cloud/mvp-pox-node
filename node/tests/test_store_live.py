"""The users the agent makes of its object store (store_access.py), on a store
that runs: each of the four policies is taken as written and read back, and
what each enclave's user is given and refused on every name the enclaves and
the agent put is the store's own answer, not a stand-in's.

Skipped without ECLD_TEST_STORE_ENDPOINT (host:port), the one address these
tests connect to. The store's root is that of ECLD_TEST_STORE_ROOT_USER and
ECLD_TEST_STORE_ROOT_PASSWORD. The store serves no node: each test removes
every user of it, and the buckets of BUCKETS with what they hold, before it
runs and after it.

Where ECLD_TEST_STORE_FILES names a directory, the last test of this file
makes a user of each role (ROLES) and writes its credential there as
<role>.json, in the form of an enclave's own file, for the live tests of the
enclaves, and leaves the users and their buckets standing."""
import io
import json
import logging
import os
import secrets
import socket
from collections import namedtuple
from datetime import timedelta
from urllib.parse import urlsplit
from xml.etree import ElementTree

import pytest
import urllib3
from minio import Minio
from minio.deleteobjects import DeleteObject
from minio.error import MinioAdminException, S3Error
from minio.minioadmin import MinioAdmin
from minio.credentials import StaticProvider

import store_access
import utils
from store_access import Credential
from test_order_bucket import store_over
from test_store_users import INTEGRATION_TEST_POLICY, PROBE_POLICY, SECURELOCK_POLICY, TRUSTEDZONE_POLICY, literal

ENDPOINT = os.environ.get("ECLD_TEST_STORE_ENDPOINT")
FILES = os.environ.get("ECLD_TEST_STORE_FILES")
pytestmark = pytest.mark.skipif(not ENDPOINT, reason="ECLD_TEST_STORE_ENDPOINT names no store")

LOG = logging.getLogger("store-live")
REGION = "us-east-1"
SECONDS = 30
BUCKET, INTEGRATION, MADE = "ecld-store-test-v3", "etny-bucket-integration", "ecld-store-test-made"
BUCKETS = (BUCKET, INTEGRATION, MADE)
STATE = utils.unixfs_cid(b"a state")
# An object of two parts (minio's least part is 5 MiB), and one part of it.
LONG = bytes(range(256)) * (6 * 4096)
PART = LONG[:5 * 1024 ** 2]

# The names each writer puts, those of both stacks' enclaves. The agent's row
# is what its trustedzone's does not hold.
TRUSTEDZONE_ROW = (
    "session.wallet.proof", "task.securelock", "task.clock.securelock", "session.config.securelock",
    "session.control.securelock", "payload.etny.securelock", "payload.securelock", "input.txt.securelock",
    "input.securelock", "session.input.0.securelock", "session.input.511.securelock", f"state.{STATE}.enc",
    "session.output.0.bin", "session.output.0.commits", "session.output.0.proof", "session.output.511.bin",
    "session.output.511.commits", "session.output.511.proof", "transaction.txt", "transaction.call", "result.txt")
SECURELOCK_ROW = (
    "securelock.ready.securelock", "securelock.ready", "securelock.heartbeat.securelock", "securelock.heartbeat",
    "run.started.securelock", "run.started", "session.ready.securelock", "session.ready", "result.txt.securelock",
    "result.trustedzone", "result_code.txt.securelock", "result_code.trustedzone", "session.output.0.securelock",
    "session.output.511.securelock", "session.output.0", "session.output.42", "session.output.511",
    "session.output.1234", f"state.want.{STATE}")
AGENT_ROW = (".env", "payload.etny", "input.txt", "session.input.1." + "5" * 64, "session.replay.0")
TEST_ROW = ("capability.etny", "capability.time.etny", "context_test.etny")
PROBE_ROW = ("probe.4.etny", "probe.time.4.etny", "probe.32.etny", "probe.time.32.etny")
# Names no writer puts.
NO_ROW = ("cert.pem", "any.name", "session.output.12345", "session.output.", "probe.etny")
ROWS = {BUCKET: TRUSTEDZONE_ROW + SECURELOCK_ROW + AGENT_ROW, INTEGRATION: (".env",) + TEST_ROW + PROBE_ROW}

# Of each user: the kind of its run and its service there, its policy's text,
# its bucket, the names it puts, the one of them an upload of these tests is
# opened under, and what of an upload of its own it is given beside its start,
# its parts and its end: the list of its bucket's uploads, of the upload's
# parts, and its removal.
Role = namedtuple("Role", "kind service policy bucket row opened uploads parts abort")
ROLES = {
    "trustedzone": Role(store_access.ORDER_RUN, store_access.TRUSTEDZONE, TRUSTEDZONE_POLICY, BUCKET, TRUSTEDZONE_ROW,
                        "payload.etny.securelock", True, True, False),
    "securelock": Role(store_access.ORDER_RUN, store_access.SECURELOCK, SECURELOCK_POLICY, BUCKET, SECURELOCK_ROW,
                       "result.txt.securelock", True, True, True),
    "integration-test": Role(store_access.INTEGRATION_TEST_RUN, store_access.TRUSTEDZONE, INTEGRATION_TEST_POLICY,
                             INTEGRATION, TEST_ROW, "context_test.etny", False, False, False),
    "probe": Role(store_access.PROBE_RUN, store_access.TRUSTEDZONE, PROBE_POLICY, INTEGRATION, PROBE_ROW,
                  "probe.4.etny", False, False, False)}
EACH_ROLE = pytest.mark.parametrize("name", list(ROLES))

DONE, REFUSED, ABSENT = (200, None), (403, "AccessDenied"), (404, "NoSuchKey")
GONE = (403, "InvalidAccessKeyId")


def pool():
    return urllib3.PoolManager(timeout=SECONDS, retries=False)


class User:
    """The calls of `credential` on the store, each sent once: `client` and
    `admin` minio's own, and a request of any method by an address the client
    signs (ask)."""

    def __init__(self, credential, region=REGION):
        self.credential = credential
        self.client = Minio(ENDPOINT, access_key=credential.access, secret_key=credential.secret, secure=False,
                            region=region, http_client=pool())
        self.admin = MinioAdmin(endpoint=ENDPOINT, credentials=StaticProvider(credential.access, credential.secret),
                                secure=False, http_client=pool())
        self.pool = pool()

    def answer(self, method, bucket, name, body=None, **query):
        """The store's answer to a request on the object `name`. The address
        names the access key: an error shows its class alone."""
        url = self.client.get_presigned_url(method, bucket, name, expires=timedelta(minutes=5),
                                            extra_query_params=query)
        try:
            return self.pool.request(method, url, body=body)
        except urllib3.exceptions.HTTPError as error:
            failed = type(error).__name__
        raise AssertionError(f"the store did not answer a {method} of {bucket}/{name}: {failed}")

    def ask(self, *args, **query):
        """(the answer's status, the code its document of an error names)."""
        answer = self.answer(*args, **query)
        return answer.status, field(answer.data, "Code") if answer.status >= 300 and answer.data else None

    def put(self, bucket, name, data):
        return self.ask("PUT", bucket, name, data)

    def begin(self, bucket, name):
        """The id of an upload in parts of `name`, its start asked for."""
        answer = self.answer("POST", bucket, name, uploads="")
        assert answer.status == 200
        return field(answer.data, "UploadId")

    def part(self, bucket, name, upload, number, data):
        """The ETag of the part `number` of `upload`, put."""
        answer = self.answer("PUT", bucket, name, data, partNumber=str(number), uploadId=upload)
        assert answer.status == 200
        return answer.headers["ETag"]

    def end(self, bucket, name, upload, tags):
        """Asks for the end of `upload`, of the parts of `tags` in turn."""
        parts = "".join(f"<Part><PartNumber>{number}</PartNumber><ETag>{tag}</ETag></Part>"
                        for number, tag in enumerate(tags, 1))
        return self.ask("POST", bucket, name, f'<CompleteMultipartUpload xmlns="http://s3.amazonaws.com/doc/'
                                              f'2006-03-01/">{parts}</CompleteMultipartUpload>'.encode(),
                        uploadId=upload)

    def parts(self, bucket, name, upload):
        """What the list of the parts of `upload` answers, and how many it
        holds."""
        answer = self.answer("GET", bucket, name, uploadId=upload)
        if answer.status != 200:
            return (answer.status, field(answer.data, "Code")), None
        return DONE, sum(tag(element) == "Part" for element in ElementTree.fromstring(answer.data).iter())


def tag(element):
    return element.tag.rpartition("}")[2]


def field(document, name):
    """The text of the first element `name` of the XML `document`."""
    return next((element.text for element in ElementTree.fromstring(document).iter() if tag(element) == name), None)


def refused(call, *args, **kwargs):
    """The code `call` of minio's client is answered with, None where it is
    not refused."""
    try:
        call(*args, **kwargs)
    except S3Error as error:
        return error.code
    return None


class LiveStore:
    """The store of ENDPOINT to its root: `root` its User, `service` the
    agent's own over it. Its users are removed and its BUCKETS made anew,
    each name of ROWS in them, its own name its bytes (clean, fill)."""

    def __init__(self):
        root = store_access.store_root(LOG)
        self.root, self.service, self.kept = User(root), store_over(None), False
        self.service.endpoint, self.service.root = ENDPOINT, root
        self.service._connect_client()

    def clean(self):
        store_access.sweep(LOG)
        for bucket in BUCKETS:
            if self.root.client.bucket_exists(bucket):
                assert self.service.delete_bucket(bucket)[0] is True

    def fill(self):
        for bucket, names in ROWS.items():
            self.root.client.make_bucket(bucket)
            for name in names:
                assert self.root.put(bucket, name, name.encode()) == DONE

    def held(self, bucket):
        """{name: bytes} of `bucket`, to the root."""
        return {found.object_name: self.root.answer("GET", bucket, found.object_name).data
                for found in self.root.client.list_objects(bucket, recursive=True)}

    def users(self):
        return sorted(json.loads(self.root.admin.user_list()) or {})

    def policies(self):
        return sorted(name for name in json.loads(self.root.admin.policy_list())
                      if name.startswith(store_access.POLICY_PREFIX))


def made(name):
    """A user of the role `name`, made as a start of its run makes it."""
    role = ROLES[name]
    return store_access.create_users(LOG, role.kind, role.bucket)[role.service]


def credential_of(path):
    """The credential the file `path` holds, in the two members of its
    form."""
    with open(path, encoding="utf-8") as file:
        held = json.load(file)
    assert list(held) == list(store_access.CREDENTIAL_MEMBERS)
    return Credential(**dict(zip(Credential._fields, held.values())))


@pytest.fixture
def store(monkeypatch):
    address = urlsplit(f"//{ENDPOINT}")
    addresses = {found[4] for found in socket.getaddrinfo(address.hostname, address.port, type=socket.SOCK_STREAM)}
    guard, connect = socket.socket.connect, socket.socket.__mro__[1].connect
    monkeypatch.setattr(socket.socket, "connect", lambda sock, to, *args: (
        connect(sock, to) if to in addresses else guard(sock, to, *args)))
    monkeypatch.setattr(store_access, "_endpoint", ENDPOINT)
    root = Credential(os.environ["ECLD_TEST_STORE_ROOT_USER"], os.environ["ECLD_TEST_STORE_ROOT_PASSWORD"])
    monkeypatch.setattr(store_access, "store_root", lambda logger: root)
    live = LiveStore()
    live.clean()
    live.fill()
    yield live
    if not live.kept:
        live.clean()


def statements(document):
    """The statements of a policy's document, without the order of theirs or
    of what each lists."""
    return {(statement["Effect"], frozenset(statement["Action"]), frozenset(statement.get("Resource") or ()))
            for statement in document["Statement"]}


@EACH_ROLE
def test_each_policy_is_taken_as_written_and_set_on_its_user_alone(store, name):
    user, role = made(name), ROLES[name]
    policy = store_access.POLICY_PREFIX + user.access
    held = json.loads(store.root.admin.policy_info(policy))
    assert statements(held.get("Policy", held)) == statements(literal(role.policy, role.bucket))
    assert json.loads(store.root.admin.user_info(user.access))["policyName"] == policy


def test_the_lists_the_making_is_read_back_from_hold_each_user_and_its_policy(store):
    """The store's list of users, one object keyed by the access keys, and
    its list of policies, one keyed by their names, its own five beside the
    agent's."""
    users = store_access.create_users(LOG, store_access.ORDER_RUN, BUCKET).values()
    held, policies = json.loads(store.root.admin.user_list()), json.loads(store.root.admin.policy_list())
    names = {user.access: store_access.POLICY_PREFIX + user.access for user in users}
    assert {access: (entry["status"], entry["policyName"]) for access, entry in held.items()} == {
        access: ("enabled", name) for access, name in names.items()}
    assert set(policies) == {*names.values(), "consoleAdmin", "diagnostics", "readonly", "readwrite", "writeonly"}


@EACH_ROLE
def test_each_user_puts_every_name_of_its_row_and_reads_every_object_of_its_bucket(store, name):
    role, user = ROLES[name], User(made(name))
    expected = store.held(role.bucket)
    for object_name in role.row:
        assert user.put(role.bucket, object_name, b"of its own") == DONE, object_name
        expected[object_name] = b"of its own"
    assert store.held(role.bucket) == expected
    for object_name, data in expected.items():
        answer = user.answer("GET", role.bucket, object_name)
        assert (answer.status, answer.data) == (200, data), object_name
        assert user.ask("HEAD", role.bucket, object_name) == DONE, object_name
    assert user.ask("GET", role.bucket, "not.there") == ABSENT
    assert {found.object_name for found in user.client.list_objects(role.bucket, recursive=True)} == set(expected)


@EACH_ROLE
def test_each_user_is_refused_every_other_name_and_every_other_call(store, name):
    role, user = ROLES[name], User(made(name))
    before = {bucket: store.held(bucket) for bucket in ROWS}
    for object_name in (*ROWS[BUCKET], *ROWS[INTEGRATION], *NO_ROW):
        if object_name not in role.row:
            assert user.put(role.bucket, object_name, b"of another") == REFUSED, object_name
            assert user.ask("POST", role.bucket, object_name, uploads="") == REFUSED, object_name
    for object_name in before[role.bucket]:
        assert user.ask("DELETE", role.bucket, object_name) == REFUSED, object_name
    # The removal of a list is answered for each name of it.
    errors = list(user.client.remove_objects(role.bucket, [DeleteObject(held) for held in before[role.bucket]]))
    assert {(error.name, error.code) for error in errors} == {(held, "AccessDenied") for held in before[role.bucket]}
    assert refused(user.client.make_bucket, MADE) == "AccessDenied"
    assert refused(user.client.remove_bucket, role.bucket) == "AccessDenied"
    for bucket in set(ROWS) - {role.bucket}:
        for object_name in (*before[bucket], "not.there", role.row[0]):
            answer = user.answer("GET", bucket, object_name)
            assert (answer.status, field(answer.data, "Code")) == REFUSED, object_name
            assert user.ask("HEAD", bucket, object_name)[0] == 403, object_name
            assert user.put(bucket, object_name, b"of another") == REFUSED, object_name
        assert refused(lambda: list(user.client.list_objects(bucket))) == "AccessDenied"
        # A client given no region asks for the bucket's first.
        assert refused(User(user.credential, region=None).client.get_object, bucket, ".env") == "AccessDenied"
    for call in (user.admin.user_list, user.admin.policy_list, user.admin.info):
        with pytest.raises(MinioAdminException) as error:
            call()
        assert error.value._code == "403"
    assert {bucket: store.held(bucket) for bucket in ROWS} == before
    assert not store.root.client.bucket_exists(MADE)


@EACH_ROLE
def test_an_upload_each_user_opens_under_a_name_of_its_own(store, name):
    role, user = ROLES[name], User(made(name))
    upload = user.begin(role.bucket, role.opened)
    first = user.part(role.bucket, role.opened, upload, 1, PART)
    assert refused(user.client._list_multipart_uploads, role.bucket, prefix=role.opened) == (
        None if role.uploads else "AccessDenied")
    assert user.parts(role.bucket, role.opened, upload) == ((DONE, 1) if role.parts else (REFUSED, None))
    second = user.part(role.bucket, role.opened, upload, 2, LONG[len(PART):])
    assert user.end(role.bucket, role.opened, upload, [first, second]) == DONE
    assert store.held(role.bucket)[role.opened] == LONG
    upload = user.begin(role.bucket, role.opened)
    user.part(role.bucket, role.opened, upload, 1, PART)
    assert user.ask("DELETE", role.bucket, role.opened, uploadId=upload) == ((204, None) if role.abort else REFUSED)
    assert store.root.parts(role.bucket, role.opened, upload)[1] == (None if role.abort else 1)
    if not role.abort:
        assert store.root.ask("DELETE", role.bucket, role.opened, uploadId=upload) == (204, None)


@EACH_ROLE
@pytest.mark.parametrize("data", [b"new bytes", LONG], ids=["one request", "in parts"])
def test_a_put_of_the_next_user_over_an_upload_left_open_stores_its_bytes(store, name, data):
    role, left = ROLES[name], User(made(name))
    upload = left.begin(role.bucket, role.opened)
    left.part(role.bucket, role.opened, upload, 1, bytes(len(PART)))
    store_access.sweep(LOG)
    user = User(made(name))
    user.client.put_object(role.bucket, role.opened, io.BytesIO(data), len(data))
    assert store.held(role.bucket)[role.opened] == data
    assert store.root.parts(role.bucket, role.opened, upload) == (DONE, 1)
    assert store.root.ask("DELETE", role.bucket, role.opened, uploadId=upload) == (204, None)


@pytest.mark.parametrize("object_name", AGENT_ROW)
@pytest.mark.parametrize("data", [b"new bytes", LONG], ids=["one request", "in parts"])
def test_a_put_of_the_agent_over_an_open_upload_of_the_same_name_stores_the_files_bytes(store, tmp_path, object_name,
                                                                                         data):
    upload = store.root.begin(BUCKET, object_name)
    store.root.part(BUCKET, object_name, upload, 1, bytes(len(PART)))
    (tmp_path / "staged").write_bytes(data)
    assert store.service.put_file_content(BUCKET, object_name, str(tmp_path / "staged"))[0] is True
    assert store.service.object_size(BUCKET, object_name) == len(data)
    assert store.held(BUCKET)[object_name] == data
    assert store.root.parts(BUCKET, object_name, upload) == (DONE, 1)
    assert store.root.ask("DELETE", BUCKET, object_name, uploadId=upload) == (204, None)


def test_the_sweep_leaves_no_user_and_the_root_answers_after_it(store, caplog):
    caplog.set_level(logging.INFO, LOG.name)
    users = {name: made(name) for name in ROLES}
    other = Credential("another-user", secrets.token_hex(20))
    store.root.admin.user_add(other.access, other.secret)
    store.root.admin.policy_set("readwrite", other.access)
    every = [*users.values(), other]
    assert set(store.users()) >= {user.access for user in every}
    buckets = [ROLES[name].bucket for name in users] + [BUCKET]
    for user, bucket in zip(every, buckets):
        assert User(user).ask("GET", bucket, ".env") == DONE
    made_users, made_policies = len(store.users()), len(store.policies())
    store_access.sweep(LOG)
    assert store.users() == [] and store.policies() == []
    for user, bucket in zip(every, buckets):
        assert User(user).ask("GET", bucket, ".env") == GONE
    assert store.root.ask("GET", BUCKET, ".env") == DONE and store.service.try_connect_minio() is True
    assert store_access.await_root(LOG, SECONDS) is None
    assert [message for message in caplog.messages if "users are removed" in message] == [
        f"The object store's users are removed: {made_users} users, {made_policies} policies"]


@pytest.mark.parametrize("kind", list(store_access.KIND_USERS))
def test_a_start_of_each_run_makes_its_users_and_their_files_in_place_of_every_earlier_one(store, kind):
    bucket = next(role.bucket for role in ROLES.values() if role.kind == kind)
    for _ in range(2):
        store_access.make_users(LOG, kind, bucket)
        users = [credential_of(os.path.join(store_access.RUN_DIRECTORY, service, store_access.STORE_FILE))
                 for service in store_access.KIND_USERS[kind]]
        assert store.users() == sorted(user.access for user in users)
        assert [User(user).ask("GET", bucket, ".env") for user in users] == [DONE] * len(users)


def test_the_try_of_the_users_leaves_none(store):
    store_access.try_users(LOG, INTEGRATION, None)
    assert store.users() == [] and store.policies() == []


@pytest.mark.skipif(not FILES, reason="ECLD_TEST_STORE_FILES names no directory")
def test_a_credential_file_of_each_role_is_written_for_the_enclaves_tests(store):
    store.kept = True
    for name, role in ROLES.items():
        path = os.path.join(FILES, f"{name}.json")
        utils.write_beside(path, made(name).text())
        assert User(credential_of(path)).ask("GET", role.bucket, ".env") == DONE
