"""The access to the node's object store (the MinIO container
etny-swift-stream, swift_stream_service.py).

The store's root is the agent's alone: one credential it draws once, keeps in
STORE_ROOT_FILE, reads once in a process (store_root) and writes back where
the file holds it no more (keep_root_file), handed to the store's own compose
run (compose_environment) and to no other process the agent starts. The calls of
this module are the root's, by the store's admin calls (_admin): its list of
users, which shows that the store answers its root (await_root), the removal
of every user of the store and of the policies made for them (sweep), and the
users of a run, one for each of its enclaves that uses the store, each with a
policy of its own on the run's bucket (create_users).

Each user's credential stands in a file of its own, RUN_DIRECTORY/<service>/
STORE_FILE, whose directory the agent's compose mounts read-only into that
service's container alone, at MOUNT_TARGET (KIND_MOUNTS). make_users makes
the users of a run and their files, sweep removes the files with the users;
both run under the process's task slot, or where no run stands.

No text of this module shows a value of a login, a user's access key among
them: an error is said as its class and the code of the store's answer
(shown)."""
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import stat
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
# The directory of the users' files: one directory in it for each enclave
# service, named as the service, with STORE_FILE in it and nothing else. Its
# owner is the agent's own uid and its mode BASE_MODE. An agent of uid 0
# gives the services' directories and files ROOT_MODES, which a container's
# root with no capability reads as their owner; an agent of another uid gives
# them OTHER_MODES, which that root reads as anybody, the base keeping the
# host's other users out.
RUN_DIRECTORY = '/run/ecld-store'
STORE_FILE = 'store.json'
BASE_MODE = 0o700
ROOT_MODES = (0o700, 0o400)
OTHER_MODES = (0o755, 0o444)
# The name a file is written under in RUN_DIRECTORY before it is moved to its
# own, so that a service's directory holds one entry at most.
WRITTEN_FILE = f'{STORE_FILE}.writing'
# The services that are given a user in a run of any kind (KIND_USERS).
SERVICES = (TRUSTEDZONE, SECURELOCK)
# Where an enclave's container holds its service's directory.
MOUNT_TARGET = '/run/ecld'
# The lines of a systemd unit that give RUN_DIRECTORY to an agent that is not
# root, and keep it while the unit is stopped.
UNIT_LINES = ('RuntimeDirectory=ecld-store', 'RuntimeDirectoryMode=0700', 'RuntimeDirectoryPreserve=yes')

_root_lock = threading.Lock()
# The store's root credential of the process, None before the first one that
# was read or drawn (store_root).
_root = None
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
    """The store's root credential, one for every network of the process and
    to the process's end: the one STORE_ROOT_FILE holds at the first call,
    else one drawn then (_root_read), whatever becomes of the file after it
    (keep_root_file writes it back). A file that stands and is not read
    raises its OSError, as a write that fails does, and the next call reads
    the file again."""
    global _root
    with _root_lock:
        if _root is None:
            _root = _root_read(logger)
        return _root


def keep_root_file(logger):
    """Writes the process's root into STORE_ROOT_FILE where the file holds
    another credential, none of the form or does not stand (_root_written),
    which one line says: the next process finds in it the root the store's
    container was made with. Nothing where the process has read no root yet.
    A read or a write that fails is said in one line and stops nothing. The
    store's start calls it (swift_stream_service.object_store_up,
    object_store_start), and make_users before a run's users."""
    with _root_lock:
        if _root is None:
            return
        try:
            held = _root_held()
            if held is not None and _root_of(held) == _root:
                return
            _root_written(_root)
        except OSError as error:
            logger.warning(f"The object store's root credential {STORE_ROOT_FILE} was not read or not written back "
                           f"({shown(error)}): this process keeps the root, and one started while a run's enclaves "
                           f"stand needs it from that file")
            return
    logger.warning(f"The object store's root credential {STORE_ROOT_FILE} "
                   f"{'did not stand' if held is None else 'was not the one of this process'}; it is written back")


def _root_held():
    """The bytes STORE_ROOT_FILE holds, CREDENTIAL_MAX_BYTES and one at most;
    None where no file stands."""
    try:
        with open(STORE_ROOT_FILE, 'rb') as file:
            return file.read(CREDENTIAL_MAX_BYTES + 1)
    except FileNotFoundError:
        return None


def _root_written(root):
    """Writes `root` into STORE_ROOT_FILE by utils.write_beside (mode 0600
    before any byte, synced, renamed), its directory made with mode 0700
    where it does not stand."""
    os.makedirs(os.path.dirname(STORE_ROOT_FILE), mode=0o700, exist_ok=True)
    write_beside(STORE_ROOT_FILE, root.text())


def _root_read(logger):
    """The root credential STORE_ROOT_FILE holds, else one drawn here
    (`ecldroot` and 12 hex digits, a secret of 40) and written there
    (_root_written). A file that holds no credential of that form is
    replaced, which one line says."""
    held = _root_held()
    root = None if held is None else _root_of(held)
    if root is not None:
        return root
    root = Credential('ecldroot' + secrets.token_hex(6), secrets.token_hex(20))
    _root_written(root)
    if held is not None:
        logger.warning(f"The object store's root credential {STORE_ROOT_FILE} was not of its form; it is replaced by a "
                       f"new one")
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


class AccessFailed(Exception):
    """A step of the store's users or of their files failed; str() names the
    step and the class of its failure (shown), and no value of a login."""


def shown(error):
    """What a line says of `error`: an AccessFailed's text; of any other its
    class, and the code of the store's answer where it is one (an S3 error's
    code, an admin call's status) or the system's text of an OSError's
    number. The texts of both answers may name an access key."""
    if isinstance(error, AccessFailed):
        return str(error)
    code = error.code if isinstance(error, S3Error) else \
        f'status {error._code}' if isinstance(error, MinioAdminException) else \
        os.strerror(error.errno) if isinstance(error, OSError) and error.errno else None
    return type(error).__name__ if code is None else f'{type(error).__name__}, {code}'


def _listed(text):
    """A list of the store's users or policies, the JSON object `text` keyed
    by their names ({} for `null`); ValueError for any other text."""
    held = json.loads(text)
    if held is not None and not isinstance(held, dict):
        raise ValueError("a list of the store that is no object")
    return held or {}


def _user_names(admin):
    """The access keys of the store's users, which the root is none of."""
    return list(_listed(admin.user_list()))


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
    """Removes every entry of the enclave services' directories
    (_remove_files), then every user of the store, the root being none, and
    every policy whose name begins with POLICY_PREFIX, each call by
    `deadline` (time.monotonic(), None for none; utils.DeadlinePassed past
    it). One line says how many users and policies it removed, where there
    were any, and names none. A call the store does not answer, or answers
    another status than a success, is raised; a user or a policy it answers
    as not there (status 404) counts as removed. Files that are not removed
    raise AccessFailed once the store's users were asked for."""
    try:
        _remove_files()
    finally:
        users, policies = waited(lambda: _swept(_admin(logger, deadline)))
        if users or policies:
            logger.info(f"The object store's users are removed: {users} users, {policies} policies")


def _swept(admin):
    """sweep's calls: (how many users, how many policies) it removed."""
    users = _user_names(admin)
    for name in users:
        _remove(admin.user_remove, name)
    policies = [name for name in _listed(admin.policy_list()) if name.startswith(POLICY_PREFIX)]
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
# {kind of run: {the service of its compose that is given a user: the item of
# its `volumes` (compose_form.compose_file_text)}}.
KIND_MOUNTS = {kind: {service: f'{RUN_DIRECTORY}/{service}:{MOUNT_TARGET}:ro' for service in services}
               for kind, services in KIND_USERS.items()}


class StoreRun(namedtuple('StoreRun', 'kind bucket staged')):
    """What a run of enclaves has of the store: its kind (a key of
    KIND_USERS), its bucket and what its preparation put into that bucket for
    it, {object: the bytes put}."""
    __slots__ = ()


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
    policy set on it, and all of them read back once (_read_back), each call
    by `deadline` (time.monotonic(), None for none; utils.DeadlinePassed past
    it). AccessFailed names the call that did not answer, what the store does
    not hold, or a bucket whose name is not of BUCKET_NAME, for which nothing
    is made."""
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
    _read_back(admin, made)
    return made


def _read_back(admin, made):
    """Holds the users `made`, {service: Credential}, to the store's list of
    users and its list of policies, each asked for once: a store can answer a
    call with a success and not do it. The user of each service stands, is
    enabled and names its own policy, and that policy stands; AccessFailed
    names the service and what the store does not hold, and no access key."""
    users = _step("the users made, read back", lambda: _listed(admin.user_list()))
    policies = _step("the policies made, read back", lambda: _listed(admin.policy_list()))
    for service, user in made.items():
        name, held = POLICY_PREFIX + user.access, users.get(user.access)
        missing = (f"{service}'s user" if not isinstance(held, dict)
                   else f"{service}'s user enabled" if held.get('status') != 'enabled'
                   else f"the policy set on {service}'s user" if held.get('policyName') != name
                   else f"the policy of {service}'s user" if name not in policies else None)
        if missing is not None:
            raise AccessFailed(f"the store answered the making of the users and does not hold {missing}")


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


# --------------------------------------------------------- the users' files

def make_users(logger, kind, bucket, deadline=None):
    """The users of a run of `kind` on its bucket `bucket`, each call of the
    store by `deadline` (time.monotonic(), None for none;
    utils.DeadlinePassed past it): the root's file looked at
    (keep_root_file), since a run that stands keeps the store's container
    over a start of the agent, every earlier user and file removed (sweep),
    the run's users made (create_users) and the credential of each written
    as its service's file (_write_file). AccessFailed names the step that
    failed."""
    keep_root_file(logger)
    _step("the removal of the earlier users", sweep, logger, deadline)
    users = create_users(logger, kind, bucket, deadline)
    uid = os.geteuid()
    _own_base(uid)
    for service, user in users.items():
        _own_directory(service, uid)
        _step(f"the file of {service}'s user", _write_file, service, user, uid)


def try_users(logger, bucket, deadline):
    """Makes the user and the file of an integration test on `bucket`
    (make_users) and removes them (sweep), by `deadline`; what does not pass
    raises as make_users."""
    make_users(logger, INTEGRATION_TEST_RUN, bucket, deadline)
    _step("the removal of the user made", sweep, logger, deadline)


def mounted_services(path):
    """The services of an order's compose file `path` whose container is
    given its service's directory: those whose item of KIND_MOUNTS stands in
    it as compose_form.compose_file_text writes it. None of them where the
    file is not read."""
    try:
        with open(path, encoding='utf-8') as file:
            lines = set(file.read().splitlines())
    except (OSError, ValueError):
        return []
    return [service for service, item in KIND_MOUNTS[ORDER_RUN].items() if f'      - "{item}"' in lines]


def file_stands(service):
    """Whether the file of `service`'s user stands."""
    return os.path.isfile(os.path.join(RUN_DIRECTORY, service, STORE_FILE))


def _own_base(uid, make=True):
    """Whether RUN_DIRECTORY stands as the directory of `uid`, the agent's
    own, made where it does not stand and `make`, and brought to BASE_MODE.
    AccessFailed where it stands otherwise or is not made, naming the owner
    and the mode it takes and the unit's lines that give it (UNIT_LINES):
    the files stand in no other place."""
    try:
        if make:
            with contextlib.suppress(FileExistsError):
                os.mkdir(RUN_DIRECTORY, BASE_MODE)
        try:
            held = os.lstat(RUN_DIRECTORY)
        except FileNotFoundError:
            if make:
                raise
            return False
        why = "it is no directory" if not stat.S_ISDIR(held.st_mode) else \
            f"its owner is uid {held.st_uid}" if held.st_uid != uid else None
        if why is None and stat.S_IMODE(held.st_mode) != BASE_MODE:
            os.chmod(RUN_DIRECTORY, BASE_MODE)
    except OSError as error:
        why = shown(error)
    if why is not None:
        raise AccessFailed(f"the directory {RUN_DIRECTORY} is not the agent's own, of uid {uid} and mode "
                           f"{BASE_MODE:04o} ({why}); the unit of an agent that is not root gives it with the lines "
                           f"{', '.join(UNIT_LINES)}")
    return True


def _own_directory(service, uid):
    """Brings the directory of `service` in RUN_DIRECTORY to the agent's
    `uid` and its mode (ROOT_MODES, OTHER_MODES): made where it does not
    stand, and in place of one of another owner, which docker makes for a
    mount whose source does not stand. AccessFailed names a directory that is
    not removed or not made."""
    path, mode = os.path.join(RUN_DIRECTORY, service), _modes(uid)[0]
    try:
        if not _stands_as_own(path, uid):
            os.mkdir(path, mode)
        os.chmod(path, mode)
    except OSError as error:
        raise AccessFailed(f"the directory {path} is not the agent's own, of uid {uid} and mode {mode:04o} "
                           f"({shown(error)})") from None


def _modes(uid):
    """(the mode of a service's directory, the mode of its file) of an agent
    of `uid`."""
    return ROOT_MODES if uid == 0 else OTHER_MODES


def _stands_as_own(path, uid):
    """Whether `path` is a directory of `uid`; what stands there otherwise,
    a directory of another owner with what it holds or a file, is removed."""
    try:
        held = os.lstat(path)
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(held.st_mode):
        os.unlink(path)
        return False
    if held.st_uid == uid:
        return True
    try:
        os.rmdir(path)
    except OSError:
        _empty(path)
        os.rmdir(path)
    return False


def _empty(path):
    """Removes every entry of the directory `path`."""
    for name in os.listdir(path):
        entry = os.path.join(path, name)
        if stat.S_ISDIR(os.lstat(entry).st_mode):
            shutil.rmtree(entry)
        else:
            os.unlink(entry)


def _write_file(service, user, uid):
    """Writes the credential `user` as the file of `service`, whose directory
    stands (_own_directory): as WRITTEN_FILE in RUN_DIRECTORY, its mode
    (_modes) set before any byte, flushed and synced, then moved into the
    service's directory, which holds no second entry at any moment. What a
    process that ended left under WRITTEN_FILE is removed first. A write that
    raises leaves no file."""
    written, mode = os.path.join(RUN_DIRECTORY, WRITTEN_FILE), _modes(uid)[1]
    with contextlib.suppress(FileNotFoundError):
        os.unlink(written)
    descriptor = os.open(written, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as file:
            os.chmod(written, mode)
            file.write(user.text())
            file.flush()
            os.fsync(file.fileno())
        os.replace(written, os.path.join(RUN_DIRECTORY, service, STORE_FILE))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(written)
        raise


def _remove_files():
    """Removes every entry of the directories of SERVICES, where
    RUN_DIRECTORY stands, and such a directory that is another owner's with
    it (_stands_as_own); AccessFailed names the first that was not emptied,
    the others emptied all the same."""
    uid = os.geteuid()
    if not _own_base(uid, make=False):
        return
    failed = None
    for service in SERVICES:
        path = os.path.join(RUN_DIRECTORY, service)
        try:
            if _stands_as_own(path, uid):
                _empty(path)
        except OSError as error:
            failed = failed or AccessFailed(f"what the directory {path} holds was not removed ({shown(error)})")
    if failed is not None:
        raise failed
