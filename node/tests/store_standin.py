"""Stand-ins of the tests of the node's object store: a clock its waits move
(Clock), docker and docker-compose with the store's containers
(StoreDocker), and the store's admin calls with its users and policies
(AdminStore). No login stands here: what the code under test hands over is
kept as it came."""
import json
import time
from types import SimpleNamespace

from minio.error import MinioAdminException
from urllib3.exceptions import NewConnectionError

import store_access
import swift_stream_service

STORE = "etny-swift-stream"
# What an order's run, an integration test's and a probe's have of the store
# (store_access.StoreRun), with nothing staged.
ORDER_STORE = store_access.StoreRun(store_access.ORDER_RUN, "etny-pynithy-testnet-v3", {})
TEST_STORE = store_access.StoreRun(store_access.INTEGRATION_TEST_RUN, "etny-bucket-integration", {})
PROBE_STORE = store_access.StoreRun(store_access.PROBE_RUN, "etny-bucket-integration", {})


def without_users(node):
    """`node`, whose starts make no users of the store: of a test of what a
    start does otherwise."""
    node._EtnyPoXNode__make_store_users = lambda deadline: None
    return node


class Clock:
    """time.monotonic and time.sleep of the process: a sleep moves the clock
    by its seconds and returns at once. `waits` are the sleeps asked for."""

    def __init__(self, monkeypatch, at=10_000.0):
        self.now = at
        self.waits = []
        monkeypatch.setattr(time, "monotonic", lambda: self.now)
        monkeypatch.setattr(time, "sleep", self.sleep)

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


class StoreDocker:
    """docker and docker-compose as swift_stream_service runs them: the
    containers `containers` {name: [form, running]}, in the order they were
    made, each command appended to `commands` as its words and to `runs` as
    (words, time limit, environment). `up -d` makes a container of the
    environment's form where none of the store's name stands, `writes` in
    its place where that is not None, starts one that stopped and leaves one
    that runs alone; `outcomes` {the first two words of a command, joined:
    [the exit codes of its next runs]}, None among them an end at the
    command's bound, in place of its work. `takes` {the same: the seconds the
    command moves `clock`}."""

    def __init__(self, monkeypatch, containers=None, clock=None):
        self.containers = {name: list(held) for name, held in (containers or {}).items()}
        self.commands, self.runs, self.made = [], [], []
        self.outcomes, self.takes = {}, {}
        self.clock = clock
        self.writes = None
        self.listing = None
        monkeypatch.setattr(swift_stream_service, "run_subprocess_status", self.status)
        monkeypatch.setattr(swift_stream_service, "run_subprocess_bounded", self.bounded)

    def words(self, args):
        return ["docker-compose", *args[3:]] if args[0] == "docker-compose" else list(args)

    def ran(self, args, timeout, env):
        words = self.words(args)
        self.runs.append((words, timeout, env))
        if timeout <= 0:
            return None, False
        self.commands.append(" ".join(words[:2]) if words[1] == "ps" else " ".join(words))
        key = " ".join(words[:2])
        if self.clock is not None:
            self.clock.now += min(timeout, self.takes.get(key, 0))
        codes = self.outcomes.get(key)
        if codes:
            return codes.pop(0), False
        return 0, True

    def bounded(self, args, timeout):
        code, works = self.ran(args, timeout, None)
        assert args[:3] == ["docker", "ps", "-a"] and args[3:5] == ["--filter", f"name={STORE}"]
        assert args[5:] == ["--format", '{{.Names}}\t{{.Label "cloud.ethernity.store.form"}}']
        if not works:
            return code, ""
        return 0, "".join(f"{name}\t{held[0]}\n" for name, held in self.containers.items()) \
            if self.listing is None else self.listing

    def status(self, args, timeout, logger, env=None):
        code, works = self.ran(args, timeout, env)
        if works:
            words = self.words(args)
            if words[:2] == ["docker", "stop"]:
                self.containers[words[2]][1] = False
            elif words[:3] == ["docker", "rm", "-f"]:
                del self.containers[words[3]]
            elif words[:2] == ["docker", "start"]:
                if words[2] not in self.containers:
                    return 1, ""
                self.containers[words[2]][1] = True
            else:
                assert words == ["docker-compose", "up", "-d", "swift-stream"]
                assert args[1:3] == ["-f", swift_stream_service.SWIFT_STREAM_COMPOSE]
                if STORE not in self.containers:
                    form = env[store_access.FORM_VARIABLE] if self.writes is None else self.writes
                    self.containers[STORE] = [form, True]
                    self.made.append(form)
                self.containers[STORE][1] = True
        return code, ""


def no_connection():
    return NewConnectionError(None, "Connection refused")


def admin_answer(status, code="AnError"):
    """An admin call's failure as minio raises it: the status as text and the
    body, which names the access key it was asked with."""
    return MinioAdminException(str(status), json.dumps({"Code": code, "AccessKeyId": "an access key"}))


class AdminStore:
    """The store's admin calls as store_access makes them through minio's
    MinioAdmin, in place of it: `users` {access key: [secret, the policy set
    on it]} and `policies` {name: document}, each call appended to `calls` as
    (call, name). `answers`, the outcomes of the next lists of users (an
    exception raised, a text answered), and `failing` {(call, name or None
    for any): an exception}, in place of the call's work. `down`, an
    exception every call raises while it is set. `undone` {call: how many of
    its next ones are answered with a success and not done}; a policy set on
    a user that was not made so is answered with one too."""

    def __init__(self, monkeypatch):
        self.users, self.policies = {}, {}
        self.calls, self.answers, self.failing = [], [], {}
        self.undone, self.lost = {}, set()
        self.down = None
        self.clients = []
        monkeypatch.setattr(store_access, "MinioAdmin", self.client)
        monkeypatch.setattr(store_access, "_endpoint", "127.0.0.1:9000")

    def client(self, endpoint, credentials, secure, http_client):
        assert secure is False and endpoint == "127.0.0.1:9000"
        held = credentials.retrieve()
        self.clients.append(SimpleNamespace(access=held.access_key, secret=held.secret_key, pool=http_client))
        return self

    def called(self, call, name=None):
        self.calls.append((call, name))
        if self.down is not None:
            raise self.down
        for key in ((call, name), (call, None)):
            if key in self.failing:
                raise self.failing[key]

    def user_list(self):
        self.called("user_list")
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        return json.dumps({name: {"status": "enabled", "policyName": held[1]} for name, held in self.users.items()})

    def skips(self, call, name):
        """Whether the store answers `call` of `name` and does not do it
        (`undone`); `lost` are the names of those."""
        left = self.undone.get(call, 0)
        if left > 0:
            self.undone[call] = left - 1
            self.lost.add(name)
        return left > 0

    def user_add(self, access, secret):
        self.called("user_add", access)
        if not self.skips("user_add", access):
            self.users[access] = [secret, None]
        return ""

    def user_remove(self, access):
        self.called("user_remove", access)
        if access not in self.users:
            raise admin_answer(404, "XMinioAdminNoSuchUser")
        del self.users[access]
        return ""

    def policy_list(self):
        self.called("policy_list")
        return json.dumps(self.policies)

    def policy_add(self, name, path):
        self.called("policy_add", name)
        with open(path, encoding="utf-8") as file:
            document = json.load(file)
        if not self.skips("policy_add", name):
            self.policies[name] = document
        return ""

    def policy_set(self, name, user=None):
        self.called("policy_set", name)
        assert name in self.policies or name in self.lost
        if user not in self.lost and not self.skips("policy_set", user):
            self.users[user][1] = name
        return ""

    def policy_remove(self, name):
        self.called("policy_remove", name)
        if name not in self.policies:
            raise admin_answer(404, "XMinioAdminNoSuchPolicy")
        assert not [user for user, held in self.users.items() if held[1] == name]
        del self.policies[name]
        return ""
