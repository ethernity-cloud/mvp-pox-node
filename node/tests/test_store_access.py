"""The agent's access to the node's object store (store_access.py): the root
credential's file and its first write, the variables of the store's compose
(docker/docker-compose-swift-stream.yml) and the environment of its run, the
form of its container, and the command line, which holds no login of the
store. No login stands in this file: each test draws the ones it names. What
these tests show is the same on Windows and on POSIX but for a file's mode,
which Windows does not hold."""
import errno
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import stat
import threading
from pathlib import Path

import pytest

import config
import store_access
import swift_stream_service
from store_standin import AdminStore, StoreDocker

LOG = logging.getLogger("store-access")
COMPOSE = Path(swift_stream_service.SWIFT_STREAM_COMPOSE)
VARIABLES = ("ECLD_STORE_ROOT_USER", "ECLD_STORE_ROOT_PASSWORD", "ECLD_STORE_FORM")


def root_file():
    return Path(store_access.STORE_ROOT_FILE)


def drawn_root():
    """A root credential of the form, drawn by the test."""
    return store_access.Credential("ecldroot" + secrets.token_hex(6), secrets.token_hex(20))


def write_root(text):
    root_file().parent.mkdir(parents=True)
    root_file().write_bytes(text if isinstance(text, bytes) else text.encode())


def another_process(monkeypatch):
    """What the module holds of the root in a process that has read none."""
    monkeypatch.setattr(store_access, "_root", None)


# ------------------------------------------------------------- the root's file

def test_the_root_is_drawn_once_and_kept_in_one_file_of_the_agents_user(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    made, written = [], []
    makedirs, write_beside = os.makedirs, store_access.write_beside
    monkeypatch.setattr(store_access.os, "makedirs",
                        lambda path, mode=0o777, exist_ok=False: made.append((path, mode)) or makedirs(
                            path, mode, exist_ok))
    monkeypatch.setattr(store_access, "write_beside", lambda path, text: written.append(path) or write_beside(path, text))
    root = store_access.store_root(LOG)
    assert re.fullmatch("ecldroot[0-9a-f]{12}", root.access) and re.fullmatch("[0-9a-f]{40}", root.secret)
    assert json.loads(root_file().read_text()) == {"accessKey": root.access, "secretKey": root.secret}
    assert made == [(str(root_file().parent), 0o700)] and written == [str(root_file())]
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(root_file()).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(root_file().parent).st_mode) == 0o700
    held = root_file().read_bytes(), os.stat(root_file()).st_mtime_ns
    assert store_access.store_root(LOG) == root
    another_process(monkeypatch)
    assert store_access.store_root(LOG) == root
    assert (root_file().read_bytes(), os.stat(root_file()).st_mtime_ns) == held
    assert os.listdir(root_file().parent) == ["store-root.json"] and written == [str(root_file())]
    assert caplog.messages == []


def test_the_roots_file_stands_outside_the_checkout_in_the_users_home(monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("store_access_again", store_access.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.STORE_ROOT_FILE == os.path.join(os.path.expanduser("~"), "opt", "etny", "store-root.json")


def test_every_thread_that_asks_first_is_given_the_same_root():
    answers, gate = [], threading.Barrier(8)

    def ask():
        gate.wait(10)
        answers.append(store_access.store_root(LOG))
    threads = [threading.Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(answers) == 8 and len(set(answers)) == 1


def other_forms():
    access, secret = drawn_root()
    return {
        "no bytes": b"",
        "no UTF-8": b"\xff\xfe",
        "no JSON": f"{access}:{secret}",
        "a list": json.dumps([access, secret]),
        "another access key": json.dumps({"accessKey": "root" + access[8:], "secretKey": secret}),
        "a short secret": json.dumps({"accessKey": access, "secretKey": secret[1:]}),
        "a secret that is no text": json.dumps({"accessKey": access, "secretKey": 7}),
        "a third member": json.dumps({"accessKey": access, "secretKey": secret, "more": 1}),
        "one member": json.dumps({"accessKey": access}),
        "more than 4096 bytes": json.dumps({"accessKey": access, "secretKey": secret}) + " " * 4096,
    }


@pytest.mark.parametrize("form", list(other_forms()))
def test_a_file_of_another_form_is_replaced_and_the_line_names_the_file_and_no_value(form, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    text = other_forms()[form]
    write_root(text)
    root = store_access.store_root(LOG)
    assert json.loads(root_file().read_text()) == {"accessKey": root.access, "secretKey": root.secret}
    assert caplog.messages == [f"The object store's root credential {root_file()} was not of its form; it is replaced "
                               f"by a new one"]
    another_process(monkeypatch)
    assert store_access.store_root(LOG) == root and len(caplog.messages) == 1


def test_a_file_that_stands_and_is_not_read_is_left_its_error_raised_and_is_read_at_the_next_call():
    root_file().mkdir(parents=True)
    for _ in range(2):
        with pytest.raises(OSError):
            store_access.store_root(LOG)
    assert root_file().is_dir()
    root_file().rmdir()
    root = drawn_root()
    root_file().write_text(root.text())
    assert store_access.store_root(LOG) == root


def test_a_root_whose_file_is_not_written_is_none_and_the_next_call_draws_one(monkeypatch):
    write, tries = store_access.write_beside, []

    def write_beside(path, text):
        tries.append(text)
        if len(tries) == 1:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return write(path, text)
    monkeypatch.setattr(store_access, "write_beside", write_beside)
    with pytest.raises(OSError):
        store_access.store_root(LOG)
    assert not root_file().exists()
    root = store_access.store_root(LOG)
    assert root_file().read_text() == root.text() == tries[1] != tries[0]


@pytest.mark.parametrize("becomes", [None, b"no credential", "another root"])
def test_the_file_is_read_once_in_a_process(monkeypatch, caplog, becomes):
    root = store_access.store_root(LOG)
    root_file().unlink()
    if becomes is not None:
        root_file().write_bytes(drawn_root().text().encode() if becomes == "another root" else becomes)
    left = root_file().read_bytes() if root_file().exists() else None
    assert store_access.store_root(LOG) == root and caplog.messages == []
    assert (root_file().read_bytes() if root_file().exists() else None) == left


def test_no_text_of_a_credential_shows_its_values():
    root = drawn_root()
    for text in (repr(root), str(root), f"{root}", f"{(root,)}"):
        assert root.access not in text and root.secret not in text


# ------------------------------------------------------- the store's compose

def compose_items(key):
    """The items of the list `key` of the tracked compose's service, without
    their quotes."""
    lines = COMPOSE.read_text().splitlines()
    at = lines.index(f"    {key}:")
    items = []
    for line in lines[at + 1:]:
        found = re.fullmatch(r'      - "(.*)"', line)
        if found is None:
            break
        items.append(found.group(1))
    return items


def test_the_tracked_compose_takes_the_root_and_the_form_from_variables_with_no_default():
    """The container of a file whose `?` variable is unset is not made: the
    references are all the file holds of the three."""
    reference = r"=\$\{%s:\?%s is not set, the node agent sets it when it starts the object store\}"
    environment, labels = compose_items("environment"), compose_items("labels")
    assert re.fullmatch("MINIO_ROOT_USER" + reference % ((VARIABLES[0],) * 2), environment[0])
    assert re.fullmatch("MINIO_ROOT_PASSWORD" + reference % ((VARIABLES[1],) * 2), environment[1])
    assert environment[2:] == ["MINIO_API_STALE_UPLOADS_EXPIRY=2h", "MINIO_API_STALE_UPLOADS_CLEANUP_INTERVAL=1h"]
    assert len(labels) == 1
    assert re.fullmatch(r"cloud\.ethernity\.store\.form" + reference % ((VARIABLES[2],) * 2), labels[0])
    text = COMPOSE.read_text()
    assert text.count("${") == 3 and [text.count("${" + name) for name in VARIABLES] == [1, 1, 1]


def test_the_rest_of_the_tracked_compose_stands():
    lines = COMPOSE.read_text().splitlines()
    assert lines[0] == "version: '3.5'"
    for line in ("    container_name: etny-swift-stream", "    command: server /data/",
                 '      - "127.0.0.1:9000:9000"', "      - ./etny-swift-stream-data:/data", "    name: ethernity"):
        assert lines.count(line) == 1, line
    assert not [line for line in lines if line.strip().startswith("restart:")]


def test_the_run_of_the_stores_compose_is_handed_the_listed_names_and_the_three_variables(monkeypatch):
    monkeypatch.setenv("ETNY_TEST_KEPT", "kept")
    monkeypatch.setenv("HOME", "a home")
    monkeypatch.setenv("COMPOSE_API_VERSION", "auto")
    before = dict(os.environ)
    docker, _ = StoreDocker(monkeypatch), AdminStore(monkeypatch)
    swift_stream_service.object_store_up(LOG, 30)
    root = store_access.store_root(LOG)
    (env,) = [env for words, _, env in docker.runs if words[0] == "docker-compose"]
    listed = {name: before[name] for name in (*store_access_names(), "COMPOSE_API_VERSION") if name in before}
    assert sorted(env) == sorted([*listed, *VARIABLES]) and all(env[name] == listed[name] for name in listed)
    assert (env[VARIABLES[0]], env[VARIABLES[1]]) == root
    assert env[VARIABLES[2]] == store_access.store_form(COMPOSE, root)
    assert not [name for name in VARIABLES if name in os.environ] and dict(os.environ) == before


def store_access_names():
    from utils import ENCLAVE_COMPOSE_ENVIRONMENT
    return ENCLAVE_COMPOSE_ENVIRONMENT


def test_the_form_changes_with_the_file_and_with_either_key_and_shows_none(tmp_path):
    root, path = drawn_root(), tmp_path / "compose.yml"
    path.write_bytes(b"services:\n")
    form = store_access.store_form(path, root)
    assert form == hmac.new(root.secret.encode(), b"services:\n" + root.access.encode(), hashlib.sha256).hexdigest()
    other = drawn_root()
    assert store_access.store_form(path, root._replace(access=other.access)) != form
    assert store_access.store_form(path, root._replace(secret=other.secret)) != form
    assert hashlib.sha256(b"services:\n" + root.access.encode()).hexdigest() != form
    path.write_bytes(b"services: \n")
    assert store_access.store_form(path, root) != form
    assert root.access not in form and root.secret not in form and re.fullmatch("[0-9a-f]{64}", form)


# --------------------------------------------------------- the command line

def test_the_command_line_holds_no_login_and_the_warning_names_the_long_forms_alone(caplog):
    values = [secrets.token_hex(8) for _ in range(4)]
    caplog.set_level(logging.WARNING, logger="ETNY NODE")
    arguments = config.parse_command_line(config.parser, [
        "-k", "none", "-u", values[0], "-p", values[1], "--access_key", values[2], f"--secret_key={values[3]}"])
    assert caplog.messages == ["Ignored unrecognized arguments: --access_key --secret_key"]
    assert not [name for name in vars(arguments) if name in ("access_key", "secret_key")]
    assert not [name for names in config.arguments.values() for name in names if name in ("access_key", "secret_key")]
    assert arguments.endpoint == "localhost:9000"
