"""The object store's users in an environment's start and the hold they leave
(etny-node.py __make_store_users, __start_enclave_environment,
record_store_users, __users_hold_back): where in a start the users, their
files and the read-back of what was staged stand, in each of its tries; the
step failing in each of its calls, once and twice, of an order, an
integration test and a probe; the deadline inside it; the hold it leaves,
which no order passes and its own try alone ends; and that the users are
reached by these steps alone. Driven on test_order_start_tries' harness: an
order run by process_order on a model of docker, the agent's own
SwiftStreamService over a stand-in of the MinIO client, the store's admin
calls a stand-in (store_standin.AdminStore) and the users' files under
pytest's temporary folder (host_os.HostOs)."""
import ast
import contextlib
import errno
import json
import logging
import os
import time
from pathlib import Path

import pytest

import compose_form
import matching_rules
import store_access
import swift_stream_service
import utils
from placement_net import Net
from store_standin import ORDER_STORE, PROBE_STORE, TEST_STORE, admin_answer, no_connection
from test_order_bucket import BUCKET, INTEGRATION
from test_order_run import COMPOSE_TEXT, ORDER, TREE, agent, service_lines  # noqa: F401
from test_order_start_tries import NETWORK, SL, TZ, Order
from test_placement_orders import handed, placed

NODE = Path(__file__).resolve().parents[1]
NOT_MADE = "the object store's users of its enclaves were not made"
CLOSED = f"Order {ORDER}: Task execution failed, {NOT_MADE}"
REASON = "the object store's users of the enclaves are not made"
HELD = ("The object store's users of the enclaves were not made ({}); no order is placed or approved until a try "
        "between orders makes them, every 300 s")
STAGED = ["payload.etny", "input.txt", ".env"]


@pytest.fixture(autouse=True)
def no_hold(agent, monkeypatch):
    monkeypatch.setattr(agent, "_store_users_unmade", None)
    monkeypatch.setattr(agent, "_environment_standing", None)
    monkeypatch.setattr(agent, "_buckets_unprepared", {})
    monkeypatch.setattr(agent, "_hold_tries_put_off", set())


class Steps(Order):
    """Order, with what each service's container found in its file as it
    started in `started`, (service, the access key, whether the store held
    the user with that secret), and every command of docker, call of the
    store's root and stat of an object in the order they came, `all`. Each
    run stands under the task slot, and a making of the users outside it
    fails the test."""

    def __init__(self, agent, monkeypatch, tmp_path, **rest):
        super().__init__(agent, monkeypatch, tmp_path, **rest)
        self.agent, self.monkeypatch = agent, monkeypatch
        self.started, self.all = [], self.docker.commands
        self.admin.calls = self.all
        stat = self.client.stat_object

        def stat_object(bucket, name):
            self.all.append(("stat", name))
            return stat(bucket, name)
        self.client.stat_object = stat_object
        trustedzone_starts = self.docker.at_start[TZ]
        self.docker.at_start[TZ] = lambda docker: (self.looked(TZ), trustedzone_starts(docker))
        self.docker.at_start[SL] = lambda docker: self.looked(SL)
        # The calls of the store's root of each making of the users, and
        # whether one stands: every other call is a removal's alone.
        self.makings, self.making = [], False
        make = store_access.make_users

        def make_users(*args, **rest):
            if agent.get_task_running_on() != NETWORK:
                pytest.fail("the users of the object store are made outside the task slot")
            self.makings.append([])
            self.making = True
            try:
                return make(*args, **rest)
            finally:
                self.making = False
        monkeypatch.setattr(store_access, "make_users", make_users)

    @contextlib.contextmanager
    def slot(self):
        """The task slot held by the order's network, as by what runs an
        order, a test or a probe."""
        assert self.agent.try_acquire_task_slot(NETWORK)
        try:
            yield
        finally:
            assert self.agent.release_task_slot(NETWORK)

    def run(self):
        with self.slot():
            return super().run()

    def looked(self, service):
        with open(os.path.join(store_access.RUN_DIRECTORY, service, "store.json"), encoding="utf-8") as file:
            held = json.load(file)
        self.started.append((service, held["accessKey"],
                             self.admin.users.get(held["accessKey"], [None])[0] == held["secretKey"]))

    def made(self):
        """The access keys of the users made, in order."""
        return [name for call, name in (entry[:2] for entry in self.all) if call == "user_add"]

    def fail(self, call, nth, times=1, error=None):
        """The `nth` call of the store's root named `call`, from 0, of a
        making of the users fails, and the same one of each further making
        for `times` in all."""
        called, error = self.admin.called, error or admin_answer(500)

        def failing(name, *args):
            if self.making:
                self.makings[-1].append(name)
                if name == call and self.makings[-1].count(call) == nth + 1 and len(self.makings) <= times:
                    called(name, *args)
                    raise error
            return called(name, *args)
        self.admin.called = failing

    def started_as(self, run, compose=COMPOSE_TEXT, seconds=900, **prepare):
        """A start of an environment whose compose was written for `run`."""
        values, refusal = compose_form.compose_values(compose.encode())
        assert refusal is None
        self.client.buckets.setdefault(BUCKET, {})
        probe = 2 if run.kind == store_access.PROBE_RUN else None
        self.node._EtnyPoXNode__write_order_compose(ORDER, values, run, probe_size=probe)
        with self.slot():
            return self.node._EtnyPoXNode__start_enclave_environment(TREE, values, time.monotonic() + seconds,
                                                                     **prepare)

    def reasons(self):
        """What the hold adds to the reasons the node takes no order."""
        matching = self.node._EtnyPoXNode__matching
        self.node._EtnyPoXNode__network_config.eip1559 = False
        self.node._EtnyPoXNode__network_config.minimum_gas_at_start = 0
        self.node._EtnyPoXNode__network_config.fee_ceiling_pause_percent = 80
        self.node._EtnyPoXNode__w3 = type("W3", (), {"eth": type("Eth", (), {
            "get_balance": staticmethod(lambda address: 1)})})
        self.node._EtnyPoXNode__matching = type("Matching", (), {"hold_reasons": staticmethod(
            lambda slot, fee, ceiling, percent, short, **flags: matching_rules.hold_reasons(slot, False, False, short,
                                                                                            **flags))})
        self.node._EtnyPoXNode__runnable_trustedzones = lambda: {BUCKET[:-3]}
        self.node._EtnyPoXNode__without_tested_las = lambda: None
        self.node._EtnyPoXNode__tested_las_unanswered = (0, 0.0)
        self.node._EtnyPoXNode__standing = None
        held = self.node._EtnyPoXNode__matching_hold_reasons()
        self.node._EtnyPoXNode__matching = matching
        return held


def positions(order, *names):
    """Where the first entry of `all` of each of `names` stands."""
    return [next(at for at, entry in enumerate(order.all) if entry[0] == name) for name in names]


# --------------------------------------------------------- where the step is

def test_the_users_are_made_once_the_images_are_in_place_and_before_the_first_up(agent, monkeypatch, tmp_path):
    order = Steps(agent, monkeypatch, tmp_path)
    order.run()
    assert order.posted() and order.docker.tries == [[TZ], [SL]]
    assert [(service, key[:6], held) for service, key, held in order.started] == [(TZ, "ecldtz", True),
                                                                                  (SL, "ecldsl", True)]
    assert order.made() == [key for _, key, _ in order.started]
    first = positions(order, "user_list")[0]
    images = [at for at, entry in enumerate(order.all) if entry[:2] in (["docker", "pull"], ["docker", "tag"])
              or entry[0] == "docker" and "registry" in entry]
    up = next(at for at, entry in enumerate(order.all) if entry[0] == "docker-compose" and "up" in entry and TZ in entry)
    assert images and max(images) < first < up
    step = [entry for entry in order.all[first:up] if entry[0] not in ("docker", "docker-compose")]
    assert [entry[0] for entry in step] == ["user_list", "policy_list"] + ["policy_add", "user_add", "policy_set"] * 2 + [
        "user_list", "policy_list"] + ["stat"] * 3
    assert [entry[1] for entry in step[-3:]] == STAGED
    assert agent._store_users_unmade is None


def test_an_orders_second_try_removes_the_firsts_users_and_makes_its_own(agent, monkeypatch, tmp_path):
    order = Steps(agent, monkeypatch, tmp_path)
    order.docker.fails, order.docker.started_first = {TZ: 1}, True
    order.run()
    assert order.posted() and order.docker.tries == [[TZ], [TZ], [SL]]
    assert len(set(order.made())) == 4 and [key for _, key, _ in order.started][-2:] == order.made()[2:]
    assert all(held for _, _, held in order.started)
    calls = [tuple(entry[:2]) for entry in order.all if entry[0] in ("user_add", "user_remove")]
    first, second = order.made()[:2], order.made()[2:]
    assert set(calls[2:4]) == {("user_remove", key) for key in first}
    assert calls[4:6] == [("user_add", key) for key in second] and order.prepared() == 2


def test_a_securelock_started_again_and_a_trustedzone_started_for_the_next_member_keep_the_starts_users(
        agent, monkeypatch, tmp_path):
    order = Steps(agent, monkeypatch, tmp_path)
    order.docker.fails = {SL: 1}
    assert order.started_as(ORDER_STORE, prepare=lambda: None) is None
    assert order.docker.tries == [[TZ], [SL], [SL]] and len(order.made()) == 2
    written = Path(order.node.order_docker_compose_file).read_text()
    called = len([entry for entry in order.all if entry[0] in ("user_list", "user_add", "user_remove")])
    values = compose_form.compose_values(COMPOSE_TEXT.encode())[0]
    order.node._EtnyPoXNode__cas_selection = None
    assert order.node._EtnyPoXNode__restart_trustedzone(ORDER, values, time.monotonic() + 60) is True
    assert order.docker.tries[-1] == [TZ] and order.docker.anew[-1] is True
    assert len([entry for entry in order.all if entry[0] in ("user_list", "user_add", "user_remove")]) == called
    assert Path(order.node.order_docker_compose_file).read_text() == written
    assert f'      - "/run/ecld-store/{TZ}:/run/ecld:ro"' in service_lines(written, TZ)
    assert [key for service, key, _ in order.started if service == TZ] == [order.made()[0]] * 2
    assert all(held for _, _, held in order.started)


@pytest.mark.parametrize("run, letters", [(TEST_STORE, "ecldit"), (PROBE_STORE, "ecldpb")],
                         ids=["an integration test", "a probe"])
def test_a_tests_and_a_probes_start_gives_its_trustedzone_alone_a_user(agent, monkeypatch, tmp_path, run, letters):
    """A test's compose that holds the securelock too: its container is
    given none."""
    order = Steps(agent, monkeypatch, tmp_path)
    del order.docker.at_start[SL]
    assert order.started_as(run) is None
    assert [(service, key[:6], held) for service, key, held in order.started] == [(TZ, letters, True)]
    assert len(order.made()) == 1 and os.listdir(store_access.RUN_DIRECTORY) == [TZ]
    assert "volumes:" not in "\n".join(service_lines(Path(order.node.order_docker_compose_file).read_text(), SL))


# ------------------------------------------------------ the step that fails

CALLS = [("user_list", 0), ("policy_list", 0), ("policy_add", 0), ("user_add", 0), ("policy_set", 0),
         ("policy_add", 1), ("user_add", 1), ("policy_set", 1), ("user_list", 1), ("policy_list", 1)]


@pytest.mark.parametrize("call, missing", [
    ("user_add", f"{TZ}'s user"), ("policy_set", f"the policy set on {TZ}'s user"),
    ("policy_add", f"the policy of {TZ}'s user")])
@pytest.mark.parametrize("times", [1, 2])
def test_a_call_the_store_answers_and_does_not_do_fails_the_step_before_any_enclave_starts(
        agent, monkeypatch, tmp_path, caplog, call, missing, times):
    """Once: the second try makes the users. At both tries: the order is
    closed and the users are held back."""
    order, make = Steps(agent, monkeypatch, tmp_path), store_access.create_users

    def create_users(*args):
        order.admin.undone = {call: int(len(order.makings) <= times)}
        return make(*args)
    monkeypatch.setattr(store_access, "create_users", create_users)
    order.run()
    why = f"the store answered the making of the users and does not hold {missing}"
    assert f"The object store's users of the order's enclaves were not made: {why}" in caplog.messages
    assert order.prepared() == 2
    if times == 1:
        assert order.posted() and order.docker.tries == [[TZ], [SL]] and agent._store_users_unmade is None
        assert all(held for _, _, held in order.started)
    else:
        assert order.results == [(ORDER, CLOSED)] and order.docker.tries == []
        assert agent._store_users_unmade[0] == why and order.reasons() == [REASON]


@pytest.mark.parametrize("call, nth", CALLS)
def test_a_step_that_fails_once_earns_the_second_try_and_no_hold(agent, monkeypatch, tmp_path, caplog, call, nth):
    caplog.set_level(logging.INFO)
    order = Steps(agent, monkeypatch, tmp_path)
    order.fail(call, nth)
    order.run()
    assert order.posted() and order.prepared() == 2 and order.docker.tries == [[TZ], [SL]]
    assert all(held for _, _, held in order.started) and agent._store_users_unmade is None
    lines = [line for line in caplog.messages if line.startswith("The object store's users of the order's enclaves")]
    assert len(lines) == 1 and lines[0].endswith("(MinioAdminException, status 500)")
    assert (f"The enclave environment did not start ({NOT_MADE}); it is removed, the order's bucket is prepared again "
            f"and it is started once more") in caplog.messages


@pytest.mark.parametrize("call, nth", CALLS)
def test_a_step_that_fails_twice_closes_the_order_and_holds_the_users_back(agent, monkeypatch, tmp_path, caplog, call,
                                                                           nth):
    caplog.set_level(logging.INFO)
    order = Steps(agent, monkeypatch, tmp_path)
    order.fail(call, nth, times=2)
    order.run()
    assert order.results == [(ORDER, CLOSED)] and order.sent() == [f"close:{ORDER}"]
    assert order.docker.tries == [] and order.prepared() == 2 and order.left() == []
    why = agent._store_users_unmade[0]
    assert why.endswith("(MinioAdminException, status 500)") and HELD.format(why) in caplog.messages
    assert order.reasons() == [REASON]


@pytest.mark.parametrize("times, posted", [(1, True), (2, False)])
def test_a_file_that_is_not_written_fails_the_step_as_a_call_does(agent, monkeypatch, tmp_path, times, posted):
    order = Steps(agent, monkeypatch, tmp_path)
    replace, failed = store_access.os.replace, []

    def failing(path, to):
        if len(failed) < times and SL in str(to):
            failed.append(1)
            raise OSError(errno.ENOSPC, "")
        replace(path, to)
    monkeypatch.setattr(store_access.os, "replace", failing, raising=False)
    order.run()
    assert len(failed) == times and (order.results == []) is posted
    if posted:
        assert order.posted() and agent._store_users_unmade is None
    else:
        assert order.results == [(ORDER, CLOSED)]
        assert agent._store_users_unmade[0] == f"the file of {SL}'s user (OSError, {os.strerror(errno.ENOSPC)})"


@pytest.mark.parametrize("name", STAGED)
@pytest.mark.parametrize("found", ["nothing", "another size"])
def test_an_object_staged_for_the_run_that_does_not_read_back_as_put_fails_the_step(agent, monkeypatch, tmp_path,
                                                                                    name, found):
    order = Steps(agent, monkeypatch, tmp_path)
    upload, counts = order.client.fput_object, []

    def fput_object(bucket, put, path, **rest):
        answer = upload(bucket, put, path, **rest)
        if put == name:
            counts.append(len(order.client.buckets[bucket][put]))
            if found == "nothing":
                del order.client.buckets[bucket][put]
            else:
                order.client.buckets[bucket][put] += b"."
        return answer
    order.client.fput_object = fput_object
    order.run()
    assert order.results == [(ORDER, CLOSED)] and order.docker.tries == [] and len(counts) == 2
    held = "nothing" if found == "nothing" else f"{counts[0] + 1} bytes"
    assert agent._store_users_unmade[0] == f"{name} of the run's bucket holds {held}, not the {counts[0]} bytes put"


def test_an_order_with_no_input_reads_back_an_empty_one(agent, monkeypatch, tmp_path):
    order = Steps(agent, monkeypatch, tmp_path)
    payload = tmp_path / "payload"
    payload.write_bytes(b"the payload")
    node = order.node
    assert node.build_prerequisites_v3(BUCKET, ORDER, str(payload), None, compose_form.compose_values(
        COMPOSE_TEXT.encode())[0], "QUJD", time.monotonic() + 60) is None
    run = node._EtnyPoXNode__store_run
    assert (run.kind, run.bucket) == (store_access.ORDER_RUN, BUCKET)
    assert run.staged == {"payload.etny": 11, "input.txt": 0,
                          ".env": len(order.client.buckets[BUCKET][".env"])}
    with order.slot():
        node._EtnyPoXNode__make_store_users(time.monotonic() + 60)
    assert agent._store_users_unmade is None and len(order.admin.users) == 2


def test_a_read_back_the_store_does_not_answer_fails_the_step(agent, monkeypatch, tmp_path):
    order = Steps(agent, monkeypatch, tmp_path)
    order.client.failing[("stat_object", "input.txt")] = "InternalError"
    order.run()
    assert order.results == [(ORDER, CLOSED)] and order.docker.tries == []
    assert agent._store_users_unmade[0] == "S3Error, InternalError"


@pytest.mark.parametrize("name", STAGED)
def test_a_read_back_answered_as_by_an_ending_store_is_asked_again_and_never_the_object(agent, monkeypatch, tmp_path,
                                                                                        name):
    order = Steps(agent, monkeypatch, tmp_path)
    order.client.ending[("stat_object", name)] = 1
    order.run()
    assert order.posted() and agent._store_users_unmade is None
    (tmp_path / "next").mkdir()
    order = Steps(agent, monkeypatch, tmp_path / "next")
    order.client.ending[("stat_object", name)] = 100
    order.run()
    assert order.results == [(ORDER, CLOSED)] and order.docker.tries == []
    assert agent._store_users_unmade[0] == "StoreUnanswered"


@pytest.mark.parametrize("bucket", ["etny-*-v3", "etny-?-v3", "Etny-v3"])
def test_a_bucket_of_another_name_has_no_user_and_no_enclave(agent, monkeypatch, tmp_path, bucket):
    order = Steps(agent, monkeypatch, tmp_path)
    with pytest.raises(agent.EnclaveFailed, match=f"^{NOT_MADE}$") as failed:
        order.started_as(ORDER_STORE._replace(bucket=bucket))
    assert failed.value.kind == agent.STORE_USERS_FAILURE
    assert order.made() == [] and order.admin.policies == {} and order.docker.tries == []


# ------------------------------------------------- the deadline inside the step

def passing_the_deadline(monkeypatch, name, times=(1,)):
    """store_access's `name` raises DeadlinePassed at the calls `times`."""
    real, calls = getattr(store_access, name), []

    def call(*args, **rest):
        calls.append(name)
        if len(calls) in times:
            raise utils.DeadlinePassed("a call of the object store's root: the deadline passed")
        return real(*args, **rest)
    monkeypatch.setattr(store_access, name, call)
    return calls


@pytest.mark.parametrize("name", ["sweep", "create_users"])
def test_a_deadline_that_passes_in_the_step_is_the_starts_and_earns_no_second_try(agent, monkeypatch, tmp_path, name):
    order = Steps(agent, monkeypatch, tmp_path)
    calls = passing_the_deadline(monkeypatch, name)
    order.run()
    assert order.results == [(ORDER, f"Order {ORDER}: Task execution failed, the enclave environment did not start by "
                                     f"its deadline")]
    assert len([call for call in calls]) >= 1 and order.prepared() == 1 and order.docker.tries == []
    assert agent._store_users_unmade is None


def test_a_deadline_that_passes_in_the_read_back_is_the_starts(agent, monkeypatch, tmp_path):
    order = Steps(agent, monkeypatch, tmp_path)
    order.client.failing[("stat_object", ".env")] = utils.DeadlinePassed("the deadline passed")
    order.run()
    assert order.results == [(ORDER, f"Order {ORDER}: Task execution failed, the enclave environment did not start by "
                                     f"its deadline")]
    assert order.prepared() == 1 and agent._store_users_unmade is None


AT_ITS_DEADLINE = "the enclave environment did not start by its deadline"
READ_BACK_ENDED = "the read-back of what the run's bucket holds was ended at the deadline"


@pytest.mark.parametrize("name", STAGED)
@pytest.mark.parametrize("ended, held", [(swift_stream_service.StoreNotReached, True),
                                         (swift_stream_service.StoreDeadlinePassed, False)],
                         ids=["took none", "was answering"])
def test_a_deadline_in_the_read_back_holds_the_users_back_where_the_store_took_no_request(
        agent, monkeypatch, tmp_path, caplog, ended, held, name):
    order = Steps(agent, monkeypatch, tmp_path)
    order.client.failing[("stat_object", name)] = ended("the deadline passed")
    order.run()
    assert order.results == [(ORDER, f"Order {ORDER}: Task execution failed, {AT_ITS_DEADLINE}")]
    assert order.prepared() == 1 and len(order.makings) == 1 and order.docker.tries == []
    unmade = f"The object store's users of the order's enclaves were not made: {READ_BACK_ENDED}"
    assert caplog.messages.count(unmade) == caplog.messages.count(HELD.format(READ_BACK_ENDED)) == held
    assert (agent._store_users_unmade or [None])[0] == (READ_BACK_ENDED if held else None)
    assert order.reasons() == [REASON] * held


@pytest.mark.parametrize("run", [ORDER_STORE, TEST_STORE, PROBE_STORE], ids=["an order", "a test", "a probe"])
@pytest.mark.parametrize("call", ["user_list", "policy_add", "user_add", "policy_set"])
def test_a_deadline_that_passes_in_a_call_of_the_root_the_store_does_not_take_holds_the_users_back(
        agent, monkeypatch, tmp_path, run, call):
    order = Steps(agent, monkeypatch, tmp_path)
    order.client.buckets[INTEGRATION] = {}
    clock, past = time.monotonic, [0]
    monkeypatch.setattr(time, "monotonic", lambda: clock() + past[0])
    called = order.admin.called

    def failing(name, *args):
        if name == call and order.making:
            past[0] = 900
            raise no_connection()
        return called(name, *args)
    order.admin.called = failing
    prepared = []
    with pytest.raises(agent.EnclaveFailed, match=f"^{AT_ITS_DEADLINE}$") as failed:
        order.started_as(run, **({"prepare": lambda: prepared.append(1)} if run == ORDER_STORE else {}))
    assert failed.value.kind == agent.DEADLINE_FAILURE and prepared == [] and order.docker.tries == []
    assert "NewConnectionError" in agent._store_users_unmade[0] and order.reasons() == [REASON]


def test_users_not_made_at_the_first_try_and_a_deadline_in_the_second_hold_the_users_back(agent, monkeypatch,
                                                                                         tmp_path):
    order = Steps(agent, monkeypatch, tmp_path)
    order.fail("user_add", 0)
    passing_the_deadline(monkeypatch, "create_users", times=(2,))
    order.run()
    assert order.results == [(ORDER, f"Order {ORDER}: Task execution failed, the enclave environment did not start by "
                                     f"its deadline")]
    assert agent._store_users_unmade[0] == f"{TZ}'s user (MinioAdminException, status 500)"


# --------------------------------------------------------------- the hold

@pytest.mark.parametrize("run", [TEST_STORE, PROBE_STORE], ids=["an integration test", "a probe"])
def test_a_tests_and_a_probes_step_that_fails_sets_the_hold_at_its_one_try(agent, monkeypatch, tmp_path, caplog, run):
    order = Steps(agent, monkeypatch, tmp_path)
    order.fail("user_add", 0, times=9)
    with pytest.raises(agent.EnclaveFailed, match=f"^{NOT_MADE}$") as failed:
        order.started_as(run)
    assert failed.value.kind == agent.STORE_USERS_FAILURE and order.docker.tries == [] and len(order.made()) == 1
    assert agent._store_users_unmade[0] == f"{TZ}'s user (MinioAdminException, status 500)"
    assert order.reasons() == [REASON]
    assert (f"The object store's users of the {run.kind}'s enclaves were not made: {TZ}'s user (MinioAdminException, "
            f"status 500)") in caplog.messages


@pytest.fixture
def held(agent, monkeypatch, tmp_path):
    """Steps whose users are held back, the last try 300 s old; `ups` what
    the slot and the calls of the store's root were at each bringing up of
    the store."""
    order = Steps(agent, monkeypatch, tmp_path)
    order.ups = []
    monkeypatch.setattr(agent, "object_store_up", lambda logger, timeout: order.ups.append(
        (timeout, agent.get_task_running_on(), len(order.all))) or True)
    monkeypatch.setattr(agent, "_order_looks", {})
    agent.record_store_users(order.node.logger, "a step")
    agent._store_users_unmade[1] -= agent.STORE_PREPARATION_RETRY_SECONDS
    order.all.clear()
    return order


def test_the_first_try_that_passes_ends_the_hold(agent, monkeypatch, held, caplog):
    caplog.set_level(logging.INFO)
    assert held.reasons() == [REASON]
    held.node._EtnyPoXNode__retry_holds()
    assert agent._store_users_unmade is None and held.reasons() == []
    assert held.ups == [(agent.STORE_PREPARATION_TRY_SECONDS, "bloxberg_testnet", 0)]
    assert [entry[0] for entry in held.all] == [
        "user_list", "policy_list", "policy_add", "user_add", "policy_set", "user_list", "policy_list", "user_list",
        "user_remove", "policy_list", "policy_remove"]
    assert held.made()[0].startswith("ecldit") and held.admin.users == {} == held.admin.policies
    policy = store_access.integration_test_policy(INTEGRATION)
    assert json.dumps(policy).count(INTEGRATION) == 5
    assert os.listdir(os.path.join(store_access.RUN_DIRECTORY, TZ)) == []
    assert "The object store's users of the enclaves are made again; the orders held back are placed again" in (
        caplog.messages)
    assert agent.get_task_running_on() is None


@pytest.mark.parametrize("call, said", [
    ("user_list", "the removal of the earlier users (MinioAdminException, status 500)"),
    ("policy_add", f"the policy of {TZ}'s user (MinioAdminException, status 500)"),
    ("user_add", f"{TZ}'s user (MinioAdminException, status 500)"),
    ("policy_set", f"the policy set on {TZ}'s user (MinioAdminException, status 500)"),
    ("user_remove", "the removal of the user made (MinioAdminException, status 500)"),
    ("policy_remove", "the removal of the user made (MinioAdminException, status 500)"),
    ("open", f"the file of {TZ}'s user (OSError, {os.strerror(errno.EIO)})"),
    ("replace", f"the file of {TZ}'s user (OSError, {os.strerror(errno.EIO)})"),
    ("unlink", "the removal of the user made (what the directory {} holds was not removed (OSError, "
               f"{os.strerror(errno.EIO)}))"),
    ("undone", f"the store answered the making of the users and does not hold the policy set on {TZ}'s user"),
    ("deadline", "the store's admin calls: the deadline passed")])
def test_each_step_of_the_try_that_fails_leaves_the_hold(agent, monkeypatch, held, caplog, call, said):
    host = store_access.os
    if call == "deadline":
        monkeypatch.setattr(store_access, "_admin", lambda logger, deadline: (_ for _ in ()).throw(
            utils.DeadlinePassed(said)))
    elif call in ("open", "replace"):
        host.failing[call, "store.json.writing"] = errno.EIO
    elif call == "unlink":
        host.failing[call, "store.json"] = errno.EIO
    elif call == "undone":
        held.admin.undone = {"policy_set": 1}
    else:
        held.admin.failing[call, None] = admin_answer(500)
    assert held.node._EtnyPoXNode__users_hold_back() is True
    assert agent._store_users_unmade[0] == said.format(os.path.join(store_access.RUN_DIRECTORY, TZ))
    assert agent._store_users_unmade[2] == 1 and held.reasons() == [REASON] and agent.get_task_running_on() is None
    # Within 300 s of it no further try is made.
    asked = len(held.all)
    assert held.node._EtnyPoXNode__users_hold_back() is True and len(held.all) == asked and len(held.ups) == 1


def test_no_bucket_prepared_and_no_start_that_passes_ends_the_hold(agent, monkeypatch, held):
    agent._store_users_unmade[1] += agent.STORE_PREPARATION_RETRY_SECONDS
    for bucket in (BUCKET, INTEGRATION):
        agent.record_bucket_preparation(held.node.logger, bucket, None)
    securelock_starts = held.docker.at_start.pop(SL)
    assert held.started_as(TEST_STORE) is None and held.made()[0].startswith("ecldit")
    assert agent._store_users_unmade[0] == "a step" and held.reasons() == [REASON]
    held.docker.at_start[SL] = securelock_starts
    del held.wallets[:], held.client.buckets[BUCKET]
    held.run()
    assert held.posted() and agent._store_users_unmade[0] == "a step"


def no_answer():
    raise ConnectionError("no answer")


def put_off(network):
    return (f"The orders of the node on {network} were not read: what holds the node's orders back is not tried again "
            f"until the orders of every network were read")


@pytest.mark.parametrize("held_by", ["the slot", "an order of the node", "orders that are not read"])
def test_no_try_is_made_while_the_slot_is_taken_an_order_is_live_or_orders_are_not_read(agent, monkeypatch, held,
                                                                                       held_by, caplog):
    if held_by == "the slot":
        assert agent.try_acquire_task_slot("another")
    else:
        monkeypatch.setattr(agent, "_order_looks", {"another": (lambda: 7) if held_by == "an order of the node"
                                                    else no_answer})
    try:
        held.node._EtnyPoXNode__retry_holds()
    finally:
        agent.release_task_slot("another")
    assert held.all == [] and held.ups == [] and agent._store_users_unmade[2] == 0
    assert [line for line in caplog.messages if "were not read" in line] == (
        [put_off("another")] if held_by == "orders that are not read" else [])


def test_a_network_whose_orders_are_not_read_is_named_once_while_it_puts_the_tries_off(agent, monkeypatch, held,
                                                                                     caplog):
    looks = {"one": no_answer, "two": lambda: None}
    monkeypatch.setattr(agent, "_order_looks", looks)
    said = lambda: [line for line in caplog.messages if "were not read" in line]
    for _ in range(3):
        held.node._EtnyPoXNode__retry_holds()
    assert said() == [put_off("one")] and held.ups == []
    # An order of another network meanwhile: the network that is not read
    # stays said.
    looks["two"] = lambda: 7
    held.node._EtnyPoXNode__retry_holds()
    looks["two"] = lambda: None
    held.node._EtnyPoXNode__retry_holds()
    assert said() == [put_off("one")]
    looks.update(one=lambda: None, two=no_answer)
    held.node._EtnyPoXNode__retry_holds()
    assert said() == [put_off("one"), put_off("two")] and held.ups == []
    looks["two"] = lambda: None
    held.admin.failing["user_list", None] = admin_answer(500)
    held.node._EtnyPoXNode__retry_holds()
    assert len(held.ups) == 1 and agent._store_users_unmade[2] == 1
    # Put off anew, said anew.
    agent._store_users_unmade[1] -= agent.STORE_PREPARATION_RETRY_SECONDS
    looks["one"] = no_answer
    held.node._EtnyPoXNode__retry_holds()
    assert said() == [put_off("one"), put_off("two"), put_off("one")] and len(held.ups) == 1


def test_a_hold_three_tries_did_not_end_is_an_error_at_each_further_one(agent, monkeypatch, held, caplog):
    caplog.set_level(logging.INFO)
    held.admin.failing["user_list", None] = admin_answer(503)
    errors = []
    for _ in range(5):
        assert held.node._EtnyPoXNode__users_hold_back() is True
        agent._store_users_unmade[1] -= agent.STORE_PREPARATION_RETRY_SECONDS
        errors.append([r.getMessage() for r in caplog.records if r.levelno == logging.ERROR])
    assert [len(said) for said in errors] == [0, 0, 0, 1, 2]
    assert errors[-1][-1] == ("The object store's users are held back after 5 tries (the removal of the earlier users "
                              "(MinioAdminException, status 503))")


def test_no_order_is_placed_while_the_users_are_held_back(agent, held, tmp_path_factory):
    net = Net(tmp_path_factory.mktemp("net"))
    net.add()
    net.chain.mine()
    net.ticks(3, holding=held.reasons())
    assert handed(net, "_placeOrder") == set() and net.slot.holder is None
    held.node._EtnyPoXNode__retry_holds()
    assert held.reasons() == [] and placed(net) == 0


def test_no_hand_over_is_accepted_and_one_accepted_is_withdrawn_while_the_users_are_held_back(held,
                                                                                              tmp_path_factory):
    from test_acceptance import accepted_net
    h = accepted_net(tmp_path_factory.mktemp("net"))
    h.holding = tuple(held.reasons())
    h.run(8)
    assert "withdrawAcceptance" in h.net.sent() and h.file.record is None
    accepted = h.net.sent().count("acceptHandover")
    h.run(8)
    assert h.net.sent().count("acceptHandover") == accepted


# ------------------------------------------------- who reaches the store's users

def calls_of(path, names):
    """{name: {the functions of `path` that call it}} of each of `names`, an
    attribute of store_access or of the handle."""
    found = {name: set() for name in names}
    for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(function, ast.FunctionDef):
            for call in ast.walk(function):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr in found:
                    found[call.func.attr].add(function.name)
    return found


def test_the_users_are_reached_by_a_start_its_removal_and_the_holds_try_alone_under_the_slot():
    """The start's step stands in the first services' start, and the removal
    at the end of what was started, which an order, a test and a probe make
    under the task slot; the try takes the slot itself
    (test_the_first_try_that_passes_ends_the_hold)."""
    found = calls_of(NODE / "etny-node.py", ["make_users", "try_users", "create_users", "sweep", "__make_store_users",
                                             "__retry_store_users", "__start_first_services",
                                             "__enclave_environment_down"])
    assert found == {"make_users": {"__make_store_users"}, "try_users": {"__retry_store_users"}, "create_users": set(),
                     "sweep": {"__enclave_environment_down"}, "__make_store_users": {"__start_first_services"},
                     "__retry_store_users": {"__users_hold_back"},
                     "__start_first_services": {"__start_environment_steps"},
                     "__enclave_environment_down": {
                         "__start_enclave_environment", "__prepare_again", "__run_enclaves", "__placement_run",
                         "__placement_ended", "__clean_up_integration_test"}}
    assert calls_of(NODE / "swift_stream_service.py", ["make_users", "try_users", "create_users", "sweep"]) == {
        "make_users": set(), "try_users": set(), "create_users": set(), "sweep": {"object_store_start"}}
