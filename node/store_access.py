"""The access to the node's object store (the MinIO container
etny-swift-stream, swift_stream_service.py).

The store's root is the agent's alone: one credential it draws once and keeps
in STORE_ROOT_FILE (store_root), handed to the store's own compose run
(compose_environment) and to no other process the agent starts. The calls of
this module are the root's, by the store's admin calls (_admin): its list of
users, which shows that the store answers its root (await_root), and the
removal of every user of the store and of the policies made for them (sweep).

No text of this module shows a value of a login, a user's access key among
them: an error is said as its class and the code of the store's answer
(shown)."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import namedtuple

import urllib3
from minio.credentials import StaticProvider
from minio.error import MinioAdminException, S3Error
from minio.minioadmin import MinioAdmin
from urllib3.exceptions import ConnectTimeoutError, HTTPError, NewConnectionError, ProtocolError
from urllib3.util import Timeout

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
