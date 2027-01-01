"""The access to the node's object store (the MinIO container
etny-swift-stream, swift_stream_service.py).

The store's root is the agent's alone: one credential it draws once and keeps
in STORE_ROOT_FILE (store_root), handed to the store's own compose run
(compose_environment) and to no other process the agent starts. The calls of
this module are the root's, by the store's admin calls (_admin): its list of
users, which shows that the store answers its root (await_root), the removal
of every user of the store and of the policies made for them (sweep), and the
users of a run, one for each of its enclaves that uses the store, each with a
policy of its own on the run's bucket (create_users).

No text of this module shows a value of a login, a user's access key among
them: an error is said as its class and the code of the store's answer
(shown)."""
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
from collections import namedtuple

import urllib3
from minio.credentials import StaticProvider
from minio.error import MinioAdminException, S3Error
from minio.minioadmin import MinioAdmin
from urllib3.exceptions import ConnectTimeoutError, HTTPError, NewConnectionError, ProtocolError
from urllib3.util import Timeout

from compose_form import SECURELOCK, TRUSTEDZONE
from utils import DeadlinePassed, ask_meanwhile, enclave_compose_env, time_left, waited, write_beside

# The file of the store's root credential, outside the agent's checkout, a
# JSON object of the two members of CREDENTIAL_MEMBERS, read and written by
# the agent alone (mode 0600), and the most bytes of it that are read.
STORE_ROOT_FILE = os.path.join(os.path.expanduser('~'), 'opt', 'etny', 'store-root.json')
CREDENTIAL_MAX_BYTES = 4096
# The members of a credential's file: the access key and the secret key.
CREDENTIAL_MEMBERS = ('accessKey', 'secretKey')
# The forms of the root's access key and secret key.
ROOT_ACCESS = re.compile(r'ecldroot[0-9a-f]{12}')
ROOT_SECRET = re.compile(r'[0-9a-f]{40}')

# The variables docker/docker-compose-swift-stream.yml takes with no default:
# the root's access key, its secret key and the form of the container
# (store_form).
ROOT_USER_VARIABLE = 'ECLD_STORE_ROOT_USER'
ROOT_PASSWORD_VARIABLE = 'ECLD_STORE_ROOT_PASSWORD'
FORM_VARIABLE = 'ECLD_STORE_FORM'

# The seconds an admin call waits for its connection and for each read, a
# chosen value; no admin call is sent twice.
ADMIN_CALL_SECONDS = 10
# The wait between two asks of await_root, a chosen value.
ROOT_ASK_SECONDS = 1
# The first letters of the name of each policy the agent makes: this and the
# access key of its user.
POLICY_PREFIX = 'ecld-'
# The kinds of a run of enclaves, each of whose enclaves named in KIND_USERS
# is given a user of the store.
ORDER_RUN = 'order'
INTEGRATION_TEST_RUN = 'integration test'
PROBE_RUN = 'probe'
# The names of buckets a user's policy is made for, in full: none holds a
# character a policy reads as a pattern (`*`, `?`).
BUCKET_NAME = re.compile(r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]')

_root_lock = threading.Lock()
# The store's address, host:port (use_endpoint).
_endpoint = None


class Credential(namedtuple('Credential', 'access secret')):
    """An access key of the store and its secret key; its repr shows
    neither."""
    __slots__ = ()

    def __repr__(self):
        return 'Credential(...)'

    def text(self):
        """The JSON object a credential's file holds."""
        return json.dumps(dict(zip(CREDENTIAL_MEMBERS, self)), separators=(',', ':'))


def store_root(logger):
    """The store's root credential, one for every network of the process: the
    one STORE_ROOT_FILE holds, else one drawn here (`ecldroot` and 12 hex
    digits, a secret of 40) and written there by utils.write_beside (mode
    0600 before any byte, synced, renamed), its directory made with mode 0700
    where it does not stand. A file that holds no credential of that form is
    replaced, which one line says; a file that stands and is not read raises
    its OSError, as a write that fails does."""
    with _root_lock:
        try:
            with open(STORE_ROOT_FILE, 'rb') as file:
                held = file.read(CREDENTIAL_MAX_BYTES + 1)
        except FileNotFoundError:
            held = None
        root = None if held is None else _root_of(held)
        if root is not None:
            return root
        root = Credential('ecldroot' + secrets.token_hex(6), secrets.token_hex(20))
        os.makedirs(os.path.dirname(STORE_ROOT_FILE), mode=0o700, exist_ok=True)
        write_beside(STORE_ROOT_FILE, root.text())
        if held is not None:
            logger.warning(f"The object store's root credential {STORE_ROOT_FILE} was not of its form; it is replaced "
                           f"by a new one")
        return root


def _root_of(data):
    """The root credential the bytes `data` of STORE_ROOT_FILE hold: a JSON
    object of CREDENTIAL_MEMBERS alone, of ROOT_ACCESS's and ROOT_SECRET's
    forms; None for any other bytes."""
    try:
        held = json.loads(data.decode('utf-8')) if len(data) <= CREDENTIAL_MAX_BYTES else None
    except ValueError:
        return None
    if not isinstance(held, dict) or set(held) != set(CREDENTIAL_MEMBERS):
        return None
    access, secret = (held[member] for member in CREDENTIAL_MEMBERS)
    if not (isinstance(access, str) and isinstance(secret, str) and ROOT_ACCESS.fullmatch(access)
            and ROOT_SECRET.fullmatch(secret)):
        return None
    return Credential(access, secret)


def store_form(compose_path, root):
    """The form of the store's container: the HMAC-SHA-256, in hex, under the
    secret key of `root`, of the bytes of the compose file `compose_path` and
    the access key after them. It changes with the file and with either key
    and shows none of them."""
    with open(compose_path, 'rb') as file:
        compose = file.read()
    return hmac.new(root.secret.encode(), compose + root.access.encode(), hashlib.sha256).hexdigest()


def compose_environment(root, form):
    """The environment of docker-compose's run on the store's compose: that
    of a run on an enclave compose (utils.enclave_compose_env) and the three
    variables the file takes, of `root` and `form` (store_form)."""
    return {**enclave_compose_env(), ROOT_USER_VARIABLE: root.access, ROOT_PASSWORD_VARIABLE: root.secret,
            FORM_VARIABLE: form}


def use_endpoint(endpoint):
    """Names the store's address `endpoint` (host:port), the one of the
    agent's command line, for the calls of this module: one store for every
    network of the process."""
    global _endpoint
    _endpoint = endpoint


class _AdminPool(urllib3.PoolManager):
    """The pool of an admin client: each request sent once, its connection
    and each of its reads waited for at most ADMIN_CALL_SECONDS and what is
    left before `deadline` (time.monotonic(), None for none), past which none
    is sent (utils.DeadlinePassed)."""

    def __init__(self, deadline):
        super().__init__()
        self.deadline = deadline

    def urlopen(self, method, url, redirect=True, **kw):
        left = min(ADMIN_CALL_SECONDS, time_left(self.deadline, "a call of the object store's root"))
        return super().urlopen(method, url, redirect=redirect,
                               **dict(kw, timeout=Timeout(connect=left, read=left), retries=False))


def _admin(logger, deadline):
    """The store's admin client of its root (minio's MinioAdmin), whose
    requests end by `deadline` (_AdminPool)."""
    root = store_root(logger)
    return MinioAdmin(endpoint=_endpoint, credentials=StaticProvider(root.access, root.secret), secure=False,
                      http_client=_AdminPool(deadline))


def shown(error):
    """What a line says of `error`: its class, and the code of the store's
    answer where it is one (an S3 error's code, an admin call's status). The
    texts of both may name an access key."""
    code = error.code if isinstance(error, S3Error) else \
        f'status {error._code}' if isinstance(error, MinioAdminException) else None
    return type(error).__name__ if code is None else f'{type(error).__name__}, {code}'


def _names(text):
    """The names of a list of the store's users or policies, the JSON object
    `text` keyed by them (`null` for none); ValueError for any other text."""
    held = json.loads(text)
    if held is not None and not isinstance(held, dict):
        raise ValueError("a list of the store that is no object")
    return list(held or {})


def _user_names(admin):
    """The access keys of the store's users, which the root is none of."""
    return _names(admin.user_list())


def await_root(logger, seconds):
    """Asks the store for its root's list of users once every
    ROOT_ASK_SECONDS until it answers it, for at most `seconds`; what the
    thread's waits ask (utils.asking) is asked between two asks. None at the
    first answer that holds the list; else what the last try met: no
    connection, no answer, a refusal of the root, which a store under another
    root gives, or an answer of another status or form."""
    until = time.monotonic() + seconds
    met = "no call was made"
    while time.monotonic() < until:
        try:
            waited(lambda: _user_names(_admin(logger, until)))
            return None
        except DeadlinePassed:
            break
        except Exception as error:
            met = _met(error)
        ask_meanwhile()
        time.sleep(max(0.0, min(ROOT_ASK_SECONDS, until - time.monotonic())))
    return met


def _met(error):
    """What a try of await_root that raised `error` met, in words."""
    if isinstance(error, MinioAdminException):
        if error._code in ('401', '403'):
            return f"a refusal of the agent's root (status {error._code}): the store there stands under another root"
        return f"an answer of status {error._code}"
    if isinstance(error, (NewConnectionError, ConnectTimeoutError, ProtocolError)):
        return f"no connection ({shown(error)})"
    if isinstance(error, HTTPError):
        return f"no answer ({shown(error)})"
    return f"an answer that holds no list of users ({shown(error)})"


def sweep(logger, deadline=None):
    """Removes every user of the store, the root being none, and every policy
    whose name begins with POLICY_PREFIX, each call by `deadline`
    (time.monotonic(), None for none; utils.DeadlinePassed past it). One line
    says how many of each it removed, where there were any, and names none. A
    call the store does not answer, or answers another status than a
    success, is raised; a user or a policy it answers as not there (status
    404) counts as removed."""
    users, policies = waited(lambda: _swept(_admin(logger, deadline)))
    if users or policies:
        logger.info(f"The object store's users are removed: {users} users, {policies} policies")


def _swept(admin):
    """sweep's calls: (how many users, how many policies) it removed."""
    users = _user_names(admin)
    for name in users:
        _remove(admin.user_remove, name)
    policies = [name for name in _names(admin.policy_list()) if name.startswith(POLICY_PREFIX)]
    for name in policies:
        _remove(admin.policy_remove, name)
    return len(users), len(policies)


def _remove(removal, name):
    """Calls `removal(name)`, an admin call; an answer that nothing of the
    name is there ends it too."""
    try:
        removal(name)
    except MinioAdminException as error:
        if error._code != '404':
            raise


# --------------------------------------------------- the users and their policies

def _statement(actions, resources):
    return {'Effect': 'Allow', 'Action': actions, 'Resource': resources}


def _document(*statements):
    """A policy's document: `statements`, and no admin call of the store."""
    return {'Version': '2012-10-17', 'Statement': [*statements, {'Effect': 'Deny', 'Action': ['admin:*']}]}


def _of(bucket, *names):
    """The resources of the objects `names` of `bucket`."""
    return [f'arn:aws:s3:::{bucket}/{name}' for name in names]


# The store's calls that answer where a bucket stands and what it lists, and
# those and its open uploads.
BUCKET_READS = ['s3:GetBucketLocation', 's3:ListBucket']
BUCKET_READS_OF_AN_ORDER = [*BUCKET_READS, 's3:ListBucketMultipartUploads']


def trustedzone_policy(bucket):
    """The policy of an order's trustedzone on the order's bucket `bucket`:
    it reads every object of it and puts those the trustedzones of both
    stacks write."""
    return _document(
        _statement(BUCKET_READS_OF_AN_ORDER, [f'arn:aws:s3:::{bucket}']),
        _statement(['s3:GetObject'], _of(bucket, '*')),
        _statement(['s3:PutObject', 's3:ListMultipartUploadParts'], _of(
            bucket, 'session.wallet.proof', 'task.securelock', 'task.clock.securelock', 'session.config.securelock',
            'session.control.securelock', 'payload.etny.securelock', 'payload.securelock', 'input.txt.securelock',
            'input.securelock', 'session.input.*.securelock', 'state.*.enc', 'session.output.*.proof',
            'session.output.*.bin', 'session.output.*.commits', 'transaction.txt', 'transaction.call', 'result.txt')))


def securelock_policy(bucket):
    """The policy of an order's securelock on the order's bucket `bucket`: it
    reads every object of it and puts those the securelocks of both stacks
    write, the ones that pass a part's size in parts it may list and end."""
    return _document(
        _statement(BUCKET_READS_OF_AN_ORDER, [f'arn:aws:s3:::{bucket}']),
        _statement(['s3:GetObject'], _of(bucket, '*')),
        _statement(['s3:PutObject'], _of(
            bucket, 'securelock.ready.securelock', 'securelock.ready', 'securelock.heartbeat.securelock',
            'securelock.heartbeat', 'run.started.securelock', 'run.started', 'session.ready.securelock',
            'session.ready', 'result_code.txt.securelock', 'result_code.trustedzone', 'state.want.*')),
        _statement(['s3:PutObject', 's3:ListMultipartUploadParts', 's3:AbortMultipartUpload'], _of(
            bucket, 'session.output.*.securelock', 'session.output.?', 'session.output.??', 'session.output.???',
            'session.output.????', 'result.txt.securelock', 'result.trustedzone')))


def _integration_policy(bucket, *names):
    """The policy of an enclave whose bucket is the integration bucket
    `bucket`: it reads every object of it and puts `names`."""
    return _document(_statement(BUCKET_READS, [f'arn:aws:s3:::{bucket}']),
                     _statement(['s3:GetObject'], _of(bucket, '*')),
                     _statement(['s3:PutObject'], _of(bucket, *names)))


def integration_test_policy(bucket):
    """The policy of an integration test's trustedzone on `bucket`."""
    return _integration_policy(bucket, 'capability.etny', 'capability.time.etny', 'context_test.etny')


def probe_policy(bucket):
    """The policy of a memory probe's enclave on `bucket`."""
    return _integration_policy(bucket, 'probe.*.etny')


# {kind of run: {the service of its compose that is given a user: (the first
# letters of the user's access key, its policy)}}.
KIND_USERS = {
    ORDER_RUN: {TRUSTEDZONE: ('ecldtz', trustedzone_policy), SECURELOCK: ('ecldsl', securelock_policy)},
    INTEGRATION_TEST_RUN: {TRUSTEDZONE: ('ecldit', integration_test_policy)},
    PROBE_RUN: {TRUSTEDZONE: ('ecldpb', probe_policy)},
}


class AccessFailed(Exception):
    """A step of the store's users or of their files failed; str() names the
    step and the class of its failure (shown), and no value of a login."""


def _step(what, call, *args):
    """What `call(*args)` returns; AccessFailed naming `what` where it
    raises."""
    try:
        return call(*args)
    except Exception as error:
        raise AccessFailed(f"{what} ({shown(error)})") from None


def create_users(logger, kind, bucket, deadline=None):
    """{service: Credential}: a user of the store drawn and made for each
    service of a run of `kind` (KIND_USERS) on its bucket `bucket`: the
    service's letters and 14 hex digits, a secret of 40, its policy made
    first under POLICY_PREFIX and its access key, then the user, then the
    policy set on it, each call by `deadline` (time.monotonic(), None for
    none; utils.DeadlinePassed past it). AccessFailed names the call that
    did not answer, or a bucket whose name is not of BUCKET_NAME, for which
    nothing is made."""
    if BUCKET_NAME.fullmatch(bucket) is None:
        raise AccessFailed("the bucket's name is not one a user's policy is made for")
    return waited(lambda: _created(_step("the object store's root", _admin, logger, deadline), kind, bucket))


def _created(admin, kind, bucket):
    """create_users' calls."""
    made = {}
    for service, (letters, policy) in KIND_USERS[kind].items():
        user = Credential(letters + secrets.token_hex(7), secrets.token_hex(20))
        name = POLICY_PREFIX + user.access
        _step(f"the policy of {service}'s user", _policy_add, admin, name, policy(bucket))
        _step(f"{service}'s user", admin.user_add, user.access, user.secret)
        _step(f"the policy set on {service}'s user", admin.policy_set, name, user.access)
        made[service] = user
    return made


def _policy_add(admin, name, document):
    """Makes the policy `name` of `document`, which minio's admin client
    takes from a file."""
    handle, path = tempfile.mkstemp(suffix='.json')
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as file:
            json.dump(document, file)
        admin.policy_add(name, path)
    finally:
        os.remove(path)
