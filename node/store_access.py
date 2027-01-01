"""The access to the node's object store (the MinIO container
etny-swift-stream, swift_stream_service.py).

The store's root is the agent's alone: one credential it draws once and keeps
in STORE_ROOT_FILE (store_root), handed to the store's own compose run
(compose_environment) and to no other process the agent starts.

No text of this module shows a value of a login."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from collections import namedtuple

from utils import enclave_compose_env, write_beside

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

_root_lock = threading.Lock()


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
