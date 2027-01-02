"""The start of the node's object store (swift_stream_service.py
object_store_up, object_store_start, the construction of a
SwiftStreamService; etny-node.py store_may_start and the places that start
the store): the container brought to the agent's form, each command of it and
its bound, the wait for the root's answer, one start at a time, the first
start of a process with its removal of every user, no start of the store
while a run's enclaves stand, and the root's file written back with the
process's root by a start and before a run's users (store_access.py
keep_root_file, make_users). Docker, docker-compose and the store's admin
calls are stand-ins (store_standin.py)."""
import errno
import importlib.util
import logging
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import urllib3

import compose_form
import store_access
import swift_stream_service
import utils
from store_standin import STORE, AdminStore, Clock, StoreDocker, admin_answer, no_connection
from test_order_bucket import s3_error

NODE = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("store-start")
LEFT = "0123456789ab_" + STORE
LIST, UP = "docker ps", "docker-compose up -d swift-stream"
STOP, REMOVE, REMOVE_LEFT = f"docker stop {STORE}", f"docker rm -f {STORE}", f"docker rm -f {LEFT}"
OTHER_FORM = (f"The object store's container {STORE} stands in another form than this agent's: it is stopped and "
              f"removed, and made anew on its data")
LEFTOVER = (f"The object store's container {LEFT}, which an ended docker-compose up left under that name, is removed")


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def own_process(monkeypatch, caplog):
    """A process that has started no store: no form met, no first start
    passed."""
    monkeypatch.setattr(swift_stream_service, "_forms_not_taken", set())
    monkeypatch.setattr(swift_stream_service, "_store_started", False)
    caplog.set_level(logging.INFO)


def own_form():
    return store_access.store_form(swift_stream_service.SWIFT_STREAM_COMPOSE, store_access.store_root(LOG))


def standings():
    """{what stands: (the containers, the commands the start runs)}."""
    form, other = own_form(), "0" * 64
    return {
        "none": ({}, [LIST, UP]),
        "this form, running": ({STORE: [form, True]}, [LIST, UP]),
        "this form, stopped": ({STORE: [form, False]}, [LIST, UP]),
        "another label": ({STORE: [other, True]}, [LIST, STOP, REMOVE, UP, LIST]),
        "no label": ({STORE: ["", True]}, [LIST, STOP, REMOVE, UP, LIST]),
        "a leftover alone": ({LEFT: [form, False]}, [LIST, REMOVE_LEFT, UP, LIST]),
        "a leftover and no label": ({LEFT: ["", False], STORE: ["", True]},
                                    [LIST, REMOVE_LEFT, STOP, REMOVE, UP, LIST]),
        "a leftover and this form": ({LEFT: ["", False], STORE: [form, True]}, [LIST, REMOVE_LEFT, UP, LIST]),
    }


@pytest.mark.parametrize("what", ["none", "this form, running", "this form, stopped", "another label", "no label",
                                  "a leftover alone", "a leftover and no label", "a leftover and this form"])
def test_the_store_is_brought_to_this_agents_form_by_the_commands_of_what_stands(monkeypatch, caplog, what):
    containers, commands = standings()[what]
    docker, admin = StoreDocker(monkeypatch, containers), AdminStore(monkeypatch)
    assert swift_stream_service.object_store_up(LOG, 600) is True
    assert docker.commands == commands
    assert docker.containers == {STORE: [own_form(), True]}
    assert docker.made == ([] if what in ("this form, running", "this form, stopped", "a leftover and this form")
                           else [own_form()])
    assert admin.calls == [("user_list", None)]
    lines = [LEFTOVER] * (LEFT in containers) + [OTHER_FORM] * (STOP in commands)
    assert caplog.messages == lines
    docker.commands.clear()
    assert swift_stream_service.object_store_up(LOG, 600) is True
    assert docker.commands == [LIST, UP] and docker.made == docker.made[:1] and caplog.messages == lines


def test_the_listing_takes_the_stores_name_and_a_leftovers_alone(monkeypatch):
    docker, _ = StoreDocker(monkeypatch), AdminStore(monkeypatch)
    docker.listing = (f"{STORE}-data\t\nmy_{STORE}\t\n{'A' * 12}_{STORE}\t\n{'a' * 11}_{STORE}\t\n"
                      f"{LEFT}_2\t\nother\tx\n\n")
    assert swift_stream_service._store_containers(float("inf")) == {}
    docker.listing = f"{LEFT}\ta form\nweb/link,{STORE}\tits form\n"
    assert swift_stream_service._store_containers(float("inf")) == {LEFT: "a form", STORE: "its form"}


@pytest.mark.parametrize("code", [1, None], ids=["exit 1", "its bound"])
@pytest.mark.parametrize("failing, words", [
    (f"docker rm -f {LEFT}", "docker rm"), ("docker stop", "docker stop"), ("docker rm -f", "docker rm"),
    ("compose up", "docker-compose up")])
def test_a_command_that_fails_or_passes_its_bound_is_said_and_decides_nothing(monkeypatch, caplog, failing, words,
                                                                              code):
    containers, commands = standings()["a leftover and no label"]
    docker, admin = StoreDocker(monkeypatch, containers), AdminStore(monkeypatch)
    docker.outcomes[words] = [0, code] if failing == "docker rm -f" else [code]
    if failing == "docker rm -f":
        docker.containers.pop(LEFT)
        docker.outcomes[words] = [code]
        commands = [command for command in commands if command != REMOVE_LEFT]
    assert swift_stream_service.object_store_up(LOG, 600) is True
    assert docker.commands == commands and admin.calls == [("user_list", None)]
    ended = "was not started or was ended at its bound" if code is None else "exited 1"
    assert f"The object store's {failing} {ended}" in caplog.messages


@pytest.mark.parametrize("code", [1, 125, None])
def test_after_a_listing_docker_did_not_answer_no_command_follows_and_the_wait_decides(monkeypatch, caplog, code):
    docker, admin = StoreDocker(monkeypatch, {STORE: ["", True]}), AdminStore(monkeypatch)
    docker.outcomes[LIST] = [code, code]
    assert swift_stream_service.object_store_up(LOG, 600) is True
    Clock(monkeypatch)
    admin.down = no_connection()
    assert swift_stream_service.object_store_up(LOG, 600) is False
    assert docker.commands == [LIST, LIST] and docker.containers == {STORE: ["", True]}
    assert caplog.messages[0] == ("Docker did not answer the listing of the object store's containers: none of them is "
                                  "started or removed")


@pytest.mark.parametrize("writes", ["", "1" * 64], ids=["no label", "another label"])
def test_a_form_the_compose_up_does_not_give_is_removed_once_in_the_process(monkeypatch, caplog, writes):
    docker, admin = StoreDocker(monkeypatch, {STORE: ["", True]}), AdminStore(monkeypatch)
    docker.writes = writes
    assert swift_stream_service.object_store_up(LOG, 600) is True
    assert docker.commands == [LIST, STOP, REMOVE, UP, LIST]
    again = (f"The object store's container {STORE} stands in another form again after its compose up: "
             f"{swift_stream_service.SWIFT_STREAM_COMPOSE} gives it none or another, and this agent removes it no more "
             f"until it is started again")
    assert caplog.messages == [OTHER_FORM, again]
    for left in (False, True):
        docker.commands.clear()
        if left:
            docker.containers[LEFT] = ["", False]
        assert swift_stream_service.object_store_up(LOG, 600) is True
        assert docker.commands == ([LIST, REMOVE_LEFT, UP] if left else [LIST, UP])
    assert len(docker.made) == 1 and caplog.messages == [OTHER_FORM, again, LEFTOVER]


def test_two_starts_at_once_run_one_after_the_other(monkeypatch):
    docker, _ = StoreDocker(monkeypatch, {STORE: ["", True]}), AdminStore(monkeypatch)
    inside, go_on, ended = threading.Event(), threading.Event(), []
    bounded = swift_stream_service.run_subprocess_bounded

    def held(args, timeout):
        if not inside.is_set():
            inside.set()
            assert go_on.wait(20)
        return bounded(args, timeout)
    monkeypatch.setattr(swift_stream_service, "run_subprocess_bounded", held)
    threads = [threading.Thread(target=lambda: ended.append(swift_stream_service.object_store_up(LOG, 60)))
               for _ in range(2)]
    threads[0].start()
    assert inside.wait(20)
    threads[1].start()
    threads[1].join(0.2)
    assert threads[1].is_alive() and docker.commands == []
    go_on.set()
    for thread in threads:
        thread.join(20)
    assert ended == [True, True] and docker.commands == [LIST, STOP, REMOVE, UP, LIST, LIST, UP]


def test_a_start_between_the_runs_waits_for_an_up_and_runs_nothing_where_it_is_not_allowed_by_then(monkeypatch):
    docker, admin = StoreDocker(monkeypatch, {STORE: ["", True]}), AdminStore(monkeypatch)
    inside, go_on, ended, stands, asked = threading.Event(), threading.Event(), [], [], []
    bounded = swift_stream_service.run_subprocess_bounded

    def held(args, timeout):
        if not inside.is_set():
            inside.set()
            assert go_on.wait(20)
        return bounded(args, timeout)
    monkeypatch.setattr(swift_stream_service, "run_subprocess_bounded", held)

    def allowed():
        asked.append(not stands)
        return not stands
    up = threading.Thread(target=lambda: ended.append(swift_stream_service.object_store_up(LOG, 60)))
    start = threading.Thread(target=lambda: swift_stream_service.object_store_start(LOG, allowed))
    up.start()
    assert inside.wait(20)
    start.start()
    start.join(0.2)
    assert start.is_alive() and docker.commands == [] and admin.calls == [] and asked == [True]
    stands.append("an enclave of a run")
    go_on.set()
    for thread in (up, start):
        thread.join(20)
        assert not thread.is_alive()
    assert ended == [True] and docker.commands == [LIST, STOP, REMOVE, UP, LIST] and asked == [True, False]
    assert not swift_stream_service._store_started


def test_a_start_waits_for_another_at_most_its_own_bound_and_then_runs_nothing(monkeypatch, caplog):
    docker, admin = StoreDocker(monkeypatch), AdminStore(monkeypatch)
    with swift_stream_service._up_lock:
        other = []
        thread = threading.Thread(target=lambda: other.append(swift_stream_service.object_store_up(LOG, 0.2)))
        thread.start()
        thread.join(20)
    assert other == [False] and docker.commands == [] and admin.calls == []
    assert caplog.messages == ["The object store was not started within 0 s: another start of it runs"]


def test_one_bound_holds_the_look_the_commands_and_the_wait_together(monkeypatch, caplog):
    clock = Clock(monkeypatch)
    docker, admin = StoreDocker(monkeypatch, {STORE: ["", True]}, clock), AdminStore(monkeypatch)
    docker.takes = {LIST: 10, "docker stop": 11, "docker rm": 2, "docker-compose up": 40}
    admin.down = no_connection()
    assert swift_stream_service.object_store_up(LOG, 100) is False
    assert [(" ".join(words[:2]), timeout) for words, timeout, _ in docker.runs] == [
        (LIST, 15), ("docker stop", 90), ("docker rm", 79), ("docker-compose up", 77), (LIST, 15)]
    assert clock.now == 10_000 + 100 and len(admin.calls) == 27
    assert caplog.messages[-1] == ("The object store did not answer its root within 27 s; the last try met no "
                                   "connection (NewConnectionError)")


def test_a_start_whose_bound_an_earlier_command_used_starts_no_further_one_and_asks_nothing(monkeypatch, caplog):
    clock = Clock(monkeypatch)
    docker, admin = StoreDocker(monkeypatch, {STORE: ["", True]}, clock), AdminStore(monkeypatch)
    docker.takes = {"docker stop": 60}
    assert swift_stream_service.object_store_up(LOG, 50) is False
    assert docker.commands == [LIST, STOP] and admin.calls == []
    assert caplog.messages[-1] == "The object store's compose up was not started or was ended at its bound"


def test_the_three_variables_are_in_the_environment_of_the_compose_run_alone(monkeypatch):
    docker, _ = StoreDocker(monkeypatch, {LEFT: ["", False], STORE: ["", True]}), AdminStore(monkeypatch)
    swift_stream_service.object_store_up(LOG, 600)
    root = store_access.store_root(LOG)
    for words, _, env in docker.runs:
        assert (env is not None) == (words[0] == "docker-compose")
        assert not [word for word in words for value in root if value in word]
    (env,) = [env for words, _, env in docker.runs if env is not None]
    assert (env["ECLD_STORE_ROOT_USER"], env["ECLD_STORE_ROOT_PASSWORD"], env["ECLD_STORE_FORM"]) == (*root, own_form())


def test_a_file_of_the_store_that_is_not_read_ends_the_start_with_one_line(monkeypatch, caplog, tmp_path):
    docker, admin = StoreDocker(monkeypatch), AdminStore(monkeypatch)
    monkeypatch.setattr(swift_stream_service, "SWIFT_STREAM_COMPOSE", str(tmp_path / "none.yml"))
    assert swift_stream_service.object_store_up(LOG, 600) is False
    assert docker.runs == [] and admin.calls == [] and len(caplog.messages) == 1
    assert caplog.messages[0].startswith("The object store was not started: a file of it was not read or written (")


# ------------------------------------------------------------------ the wait

def unread():
    return urllib3.exceptions.ReadTimeoutError(None, "/", "Read timed out.")


REFUSED = "a refusal of the agent's root (status 403): the store there stands under another root"


@pytest.mark.parametrize("answer, met", [
    (no_connection(), "no connection (NewConnectionError)"),
    (urllib3.exceptions.ProtocolError("Connection aborted."), "no connection (ProtocolError)"),
    (unread(), "no answer (ReadTimeoutError)"),
    (admin_answer(403, "InvalidAccessKeyId"), REFUSED),
    (admin_answer(500), "an answer of status 500"), (admin_answer(503), "an answer of status 503"),
    ("", "an answer that holds no list of users (JSONDecodeError)"),
    ("[]", "an answer that holds no list of users (ValueError)")],
    ids=["refused connection", "reset", "silence", "403", "500", "503", "an empty 200", "another list"])
def test_the_root_is_asked_again_each_second_until_it_is_answered_its_list_of_users(monkeypatch, caplog, answer, met):
    clock, docker, admin = Clock(monkeypatch), StoreDocker(monkeypatch), AdminStore(monkeypatch)
    admin.answers = [answer] * 3
    assert swift_stream_service.object_store_up(LOG, 600) is True
    assert admin.calls == [("user_list", None)] * 4 and clock.waits == [1, 1, 1] and caplog.messages == []
    root = store_access.store_root(LOG)
    assert {(client.access, client.secret) for client in admin.clients} == {root}
    admin.answers = [answer] * 200
    clock.waits.clear()
    assert swift_stream_service.object_store_up(LOG, 600) is False
    assert clock.waits == [1] * 60
    assert caplog.messages == [f"The object store did not answer its root within 60 s; the last try met {met}"]


def test_what_the_last_try_met_is_said(monkeypatch, caplog):
    Clock(monkeypatch), StoreDocker(monkeypatch)
    admin = AdminStore(monkeypatch)
    admin.answers = [no_connection()] * 59 + [admin_answer(403)] * 5
    assert swift_stream_service.object_store_up(LOG, 600) is False
    assert caplog.messages == [f"The object store did not answer its root within 60 s; the last try met {REFUSED}"]


def test_an_admin_call_is_sent_once_within_ten_seconds_and_what_is_left(monkeypatch):
    clock, sent = Clock(monkeypatch), []
    monkeypatch.setattr(urllib3.PoolManager, "urlopen",
                        lambda pool, method, url, redirect=True, **kw: sent.append(kw) or "answered")
    pool = store_access._AdminPool(clock.now + 12)
    assert pool.urlopen("GET", "http://127.0.0.1:9000/", body=None) == "answered"
    clock.now += 5
    pool.urlopen("GET", "http://127.0.0.1:9000/")
    store_access._AdminPool(None).urlopen("GET", "http://127.0.0.1:9000/")
    assert [(kw["timeout"].connect_timeout, kw["timeout"].read_timeout, kw["retries"]) for kw in sent] == [
        (10, 10, False), (7, 7, False), (10, 10, False)]
    clock.now += 7
    with pytest.raises(utils.DeadlinePassed):
        pool.urlopen("GET", "http://127.0.0.1:9000/")
    assert len(sent) == 3


def test_what_a_wait_asks_meanwhile_ends_the_wait_for_the_store(monkeypatch):
    clock, docker, admin = Clock(monkeypatch), StoreDocker(monkeypatch), AdminStore(monkeypatch)
    admin.down = no_connection()
    asked = []

    def meanwhile():
        asked.append(clock.now)
        if clock.now >= 10_005:
            raise utils.WaitGaveWay("an order appeared")
    with utils.asking(meanwhile):
        with pytest.raises(utils.WaitGaveWay):
            swift_stream_service.object_store_up(LOG, 600)
    assert len(asked) == 6 and clock.waits == [1] * 5
    assert not swift_stream_service._up_lock.locked()


# ------------------------------------------------------- the first start

def users_of(admin, *names):
    for name in names:
        admin.users[name] = ["a secret", None]
    admin.policies.update({"ecld-one": {}, "ecld-two": {}, "readonly": {}})


def test_the_first_start_of_a_process_removes_every_user_and_a_later_one_none(monkeypatch, caplog):
    docker, admin = StoreDocker(monkeypatch), AdminStore(monkeypatch)
    users_of(admin, "ecldtz" + "0" * 14, "someone")
    swift_stream_service.object_store_start(LOG, lambda: True)
    assert admin.users == {} and list(admin.policies) == ["readonly"]
    assert caplog.messages == ["The object store's users are removed: 2 users, 2 policies"]
    users_of(admin, "someone")
    swift_stream_service.object_store_start(LOG, lambda: True)
    assert list(admin.users) == ["someone"] and docker.commands == [LIST, UP] * 2


def test_a_first_start_that_does_not_pass_is_said_once_and_made_again_with_its_removal(monkeypatch, caplog):
    Clock(monkeypatch)
    docker, admin = StoreDocker(monkeypatch), AdminStore(monkeypatch)
    users_of(admin, "someone")
    admin.down = no_connection()
    swift_stream_service.object_store_start(LOG, lambda: True)
    assert caplog.messages == ["The object store did not answer its root within 60 s; the last try met no connection "
                               "(NewConnectionError)"]
    admin.down, admin.failing = None, {("user_remove", None): admin_answer(500)}
    swift_stream_service.object_store_start(LOG, lambda: True)
    assert caplog.messages[1:] == ["The object store's users were not removed at its first start (MinioAdminException, "
                                   "status 500); the next start of the store removes them"]
    admin.failing = {}
    swift_stream_service.object_store_start(LOG, lambda: True)
    assert admin.users == {} and len(caplog.messages) == 3


def test_a_start_that_is_not_allowed_runs_nothing_asked_before_and_after_it_waits_for_the_others(monkeypatch):
    docker, admin = StoreDocker(monkeypatch), AdminStore(monkeypatch)
    swift_stream_service.object_store_start(LOG, lambda: False)
    answers = [True, False]
    swift_stream_service.object_store_start(LOG, lambda: answers.pop(0))
    assert docker.runs == [] and admin.calls == [] and answers == []
    answers = [True, True, False]
    users_of(admin, "someone")
    swift_stream_service.object_store_start(LOG, lambda: answers.pop(0))
    assert docker.commands == [LIST, UP] and list(admin.users) == ["someone"] and answers == []


# --------------------------------------------- where the store may be started

@pytest.fixture
def process(agent, monkeypatch):
    """The state of the process that store_may_start reads, a process with no
    run taken up and the task slot free."""
    monkeypatch.setattr(agent, "_slot_taken_up", {})
    monkeypatch.setattr(agent, "_run_containers_kept", False)
    monkeypatch.setattr(agent, "_environment_standing", None)
    assert agent.get_task_running_on() is None
    yield agent
    for name in ("A", "B"):
        agent.release_task_slot(name)
    assert agent.get_task_running_on() is None and not utils.collection_held()


def test_the_store_may_start_while_no_runs_enclaves_stand(process):
    assert process.store_may_start() is True
    # The slot held since the process's start for an order whose run has not
    # taken it over; then an order, a test or a probe under it.
    process.take_up_task_slot("A")
    assert process.store_may_start() is True
    process.take_over_task_slot("A").give()
    assert process.store_may_start() is False
    process.release_task_slot("A")
    assert process.store_may_start() is True
    assert process.try_acquire_task_slot("B") is True
    assert process.store_may_start() is False


def order_found(process, monkeypatch, tmp_path, look, **members):
    """Order 7 of network B as the process's start finds it: its run file of
    `members`, its compose, its placement.json, and its trustedzone's
    container at the status `look`. Its folder, and the list of what docker
    holds of its containers."""
    from test_run_file import placement_names, run_file_of
    monkeypatch.setattr(process, "_runs_taken_up", {})
    monkeypatch.setattr(process, "CacheConfig", lambda name: SimpleNamespace(
        base_path=tmp_path / name, placement_filepath=tmp_path / name / "placement.json",
        acceptance_filepath=tmp_path / name / "acceptance.json"))
    monkeypatch.setattr(process.acceptance, "_accepted", {})
    folder = run_file_of(tmp_path, "B", 7, **members)
    placement_names(tmp_path, "B", 7)
    standing = ["a" * 12]

    def bounded(args, timeout):
        if args[:3] == ["docker", "container", "inspect"]:
            return 0, "\t".join((look, process.ENCLAVE_COMPOSE_PROJECT, str(folder))) + "\n"
        return 0, standing[0] + "\n" if standing and args[:2] == ["docker", "ps"] else ""
    monkeypatch.setattr(process, "run_subprocess_bounded", bounded)
    monkeypatch.setattr(process, "run_subprocess_status", lambda args, timeout, logger, env=None: (0, ""))
    return folder, standing


@pytest.mark.parametrize("stored_call", [True, False], ids=["its call stored", "no call"])
def test_a_run_whose_compose_gives_no_store_user_leaves_the_store_to_be_brought_to_its_form_by_the_start(
        process, monkeypatch, tmp_path, stored_call):
    from test_run_file import CALL, NETWORKS, order_compose
    folder, _ = order_found(process, monkeypatch, tmp_path, "running", **{"call": CALL} if stored_call else {})
    order_compose(folder, {})
    assert process.take_up_runs(NETWORKS) is None
    assert process.slot_taken_up("B") and process._runs_taken_up == {}
    docker, admin = StoreDocker(monkeypatch, {STORE: ["", True]}), AdminStore(monkeypatch)
    users_of(admin, "another")
    swift_stream_service.object_store_start(LOG, process.store_may_start)
    assert docker.commands == [LIST, STOP, REMOVE, UP, LIST] and docker.containers == {STORE: [own_form(), True]}
    assert admin.users == {}


def test_a_run_taken_up_with_its_containers_keeps_the_stores_users_and_their_files_at_the_process_start(
        process, monkeypatch, tmp_path):
    from test_run_file import NETWORKS, users_files
    from test_order_run import MOUNTS
    order_found(process, monkeypatch, tmp_path, "running")
    users_files(*MOUNTS)
    assert process.take_up_runs(NETWORKS) == process.ENCLAVE_COMPOSE_PROJECT
    docker, admin = StoreDocker(monkeypatch, {STORE: ["", True]}), AdminStore(monkeypatch)
    users_of(admin, "one")
    swift_stream_service.object_store_start(LOG, process.store_may_start)
    assert docker.runs == [] and admin.calls == [] and list(admin.users) == ["one"]
    assert all(store_access.file_stands(service) for service in MOUNTS)


@pytest.mark.parametrize("look, kept", [("running", True), ("exited", False)])
def test_a_run_taken_up_with_its_containers_holds_the_store_back_until_they_are_removed(process, monkeypatch, tmp_path,
                                                                                       look, kept):
    from test_run_file import CALL, NETWORKS
    _, standing = order_found(process, monkeypatch, tmp_path, look, call=CALL)
    process.take_up_runs(NETWORKS)
    assert process.slot_taken_up("B") and process._run_containers_kept is kept
    # A run taken up by its stored call alone holds the store back at no
    # place.
    assert process.store_may_start() is not kept
    process.take_over_task_slot("B").give()
    process.release_task_slot("B")
    assert process.store_may_start() is not kept
    # A removal that reads back that something stands leaves the mark.
    assert process.remove_enclave_environment(LOG) is not None
    assert process.store_may_start() is not kept
    standing.clear()
    assert process.remove_enclave_environment(LOG) is None
    assert process.store_may_start() is True


def test_the_process_starts_the_store_once_its_containers_are_removed_and_before_any_handle():
    """The order of the calls of etny-node.py's entry point, which no test
    runs."""
    text = (NODE / "etny-node.py").read_text(encoding="utf-8").split("if __name__ == '__main__':")[1]
    calls = ["terminate_stale_enclave_containers([", "read_compose_up(config.logger)",
             "store_access.use_endpoint(args.endpoint)", "object_store_start(config.logger, store_may_start)",
             "task_manager.start_threads(network_configs)"]
    assert [text.count(call) for call in calls] == [1] * 5
    assert sorted(calls, key=text.index) == calls


def network_with_a_store(agent, monkeypatch, tmp_path, service):
    """The network of test_pin_cache_of_handles, whose handle that runs
    orders EtnyPoXNode.__init__ builds up to its object store's service,
    `service` in place of SwiftStreamService."""
    from test_pin_cache_of_handles import network_of_handles
    network = network_of_handles(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "SwiftStreamService", service)
    for name in ("bind_record", "bind_file_windows"):
        monkeypatch.setattr(agent.EtnyPoXNode, f"_EtnyPoXNode__{name}", lambda node: None)
    monkeypatch.setattr(agent.sends, "queue_of", lambda *args: None)
    monkeypatch.setattr(agent.sends, "Sender", lambda *args: SimpleNamespace(
        queue=SimpleNamespace(attach=lambda *args: None)))
    return network


def constructed(agent, monkeypatch, tmp_path):
    """The service a network's handle builds over its object store, its
    construction (network_with_a_store) ended once the service is built."""
    class Built(BaseException):
        pass

    def built(logger, endpoint):
        assert endpoint is None
        raise Built(swift_stream_service.SwiftStreamService(logger, "127.0.0.1:9000"))
    network = network_with_a_store(agent, monkeypatch, tmp_path, built)
    with pytest.raises(Built) as service:
        agent.EtnyPoXNode(network)
    return service.value.args[0]


@pytest.mark.parametrize("held", ["the slot free", "the slot of the process's start", "an order's slot",
                                  "a run's containers"])
def test_a_construction_starts_the_store_where_no_runs_enclaves_stand_and_connects_in_each_case(
        process, monkeypatch, tmp_path, held):
    docker, admin = StoreDocker(monkeypatch, {STORE: [own_form(), True]}), AdminStore(monkeypatch)
    users_of(admin, "someone")
    if held == "the slot of the process's start":
        process.take_up_task_slot("A")
    elif held == "an order's slot":
        process.try_acquire_task_slot("A")
    elif held == "a run's containers":
        monkeypatch.setattr(process, "_run_containers_kept", True)
    monkeypatch.setattr(swift_stream_service, "Minio", answering(monkeypatch, [True]))
    service = constructed(process, monkeypatch, tmp_path)
    assert service.client.listed == 1
    starts = held in ("the slot free", "the slot of the process's start")
    assert docker.commands == ([LIST, UP] if starts else []) and (admin.users == {}) is starts
    assert docker.containers == {STORE: [own_form(), True]}


def answering(monkeypatch, outcomes):
    """A class in place of minio's client whose lists of buckets end as
    `outcomes` says in turn: True an answer, an exception raised."""
    class Client:
        def __init__(self, endpoint, access_key, secret_key, secure, http_client):
            assert (access_key, secret_key) == store_access.store_root(LOG)
            self.listed, self.pool = 0, http_client

        def list_buckets(self):
            self.listed += 1
            outcome = outcomes.pop(0)
            if outcome is not True:
                raise outcome
            return []
    return Client


def another_root():
    return store_access.Credential("ecldroot" + "0" * 12, "0" * 40).text().encode()


def become(content):
    """Leaves STORE_ROOT_FILE with `content` in it; None: with no directory
    of it."""
    file = Path(store_access.STORE_ROOT_FILE)
    if content is None:
        file.unlink()
        file.parent.rmdir()
    else:
        file.write_bytes(content)


def written_back(content):
    """The line of a root's file that held `content`, written back."""
    return (f"The object store's root credential {store_access.STORE_ROOT_FILE} "
            f"{'did not stand' if content is None else 'was not the one of this process'}; it is written back")


becomes_of_it = pytest.mark.parametrize("becomes", [None, b"{}", another_root()],
                                        ids=["removed", "another form", "another root"])


@becomes_of_it
def test_the_root_first_read_is_the_processs_whatever_becomes_of_its_file(monkeypatch, caplog, becomes):
    """Between two starts of the store: the container's form is the same, no
    container is removed, the store, which takes the login its container
    was made with alone, answers a service built before and one built after,
    and the file holds that login again."""
    docker, admin = StoreDocker(monkeypatch), AdminStore(monkeypatch)

    class Client:
        def __init__(self, endpoint, access_key, secret_key, secure, http_client):
            self.login = [access_key, secret_key]

        def list_buckets(self):
            made = next(env for words, _, env in docker.runs if words[0] == "docker-compose")
            if self.login != [made[store_access.ROOT_USER_VARIABLE], made[store_access.ROOT_PASSWORD_VARIABLE]]:
                raise s3_error("InvalidAccessKeyId")
            return []
    monkeypatch.setattr(swift_stream_service, "Minio", Client)
    assert swift_stream_service.object_store_up(LOG, 600) is True
    before = swift_stream_service.SwiftStreamService(LOG, "127.0.0.1:9000")
    become(becomes)
    docker.commands.clear()
    assert swift_stream_service.object_store_up(LOG, 600) is True
    assert docker.commands == [LIST, UP] and docker.made == [own_form()]
    assert before.try_connect_minio() is True
    assert swift_stream_service.SwiftStreamService(LOG, "127.0.0.1:9000").root == before.root
    assert {(client.access, client.secret) for client in admin.clients} == {before.root}
    assert Path(store_access.STORE_ROOT_FILE).read_text() == before.root.text()
    assert caplog.messages == [written_back(becomes)]


@becomes_of_it
def test_a_process_started_while_a_run_stands_finds_the_root_the_container_was_made_with(monkeypatch, caplog, becomes):
    """The file lost after the store's start and before the run's users are
    made: the next process, which starts no store while the run stands,
    reads the container's login."""
    docker, admin = StoreDocker(monkeypatch), AdminStore(monkeypatch)
    assert swift_stream_service.object_store_up(LOG, 600) is True
    (made,) = [env for words, _, env in docker.runs if words[0] == "docker-compose"]
    become(becomes)
    store_access.make_users(LOG, store_access.ORDER_RUN, "etny-pynithy-testnet-v3")
    assert caplog.messages.count(written_back(becomes)) == 1 and len(admin.users) == 2
    monkeypatch.setattr(store_access, "_root", None)
    assert store_access.store_root(LOG) == (made[store_access.ROOT_USER_VARIABLE],
                                            made[store_access.ROOT_PASSWORD_VARIABLE])
    store_access.make_users(LOG, store_access.ORDER_RUN, "etny-pynithy-testnet-v3")
    assert caplog.messages.count(written_back(becomes)) == 1


@pytest.mark.parametrize("fails", ["the write", "the read"])
def test_a_roots_file_that_is_not_written_back_is_said_and_stops_neither_the_start_nor_the_users(
        monkeypatch, caplog, fails):
    docker, admin = StoreDocker(monkeypatch), AdminStore(monkeypatch)
    root, file = store_access.store_root(LOG), Path(store_access.STORE_ROOT_FILE)
    file.unlink()
    if fails == "the read":
        file.mkdir()
    else:
        def write_beside(path, text):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        monkeypatch.setattr(store_access, "write_beside", write_beside)
    assert swift_stream_service.object_store_up(LOG, 600) is True and docker.commands == [LIST, UP]
    store_access.make_users(LOG, store_access.ORDER_RUN, "etny-pynithy-testnet-v3")
    said = [line for line in caplog.messages if "was not read or not written back" in line]
    assert len(said) == 2 and said[0].startswith(f"The object store's root credential {file} was not read or not ")
    assert said[0].endswith("this process keeps the root, and one started while a run's enclaves stand needs it from "
                            "that file")
    assert not [line for line in caplog.messages if root.access in line or root.secret in line]
    assert len(admin.users) == 2 and store_access.store_root(LOG) == root and not file.is_file()


def test_a_construction_whose_first_call_is_not_answered_starts_the_container_that_stopped(monkeypatch):
    """After the host's restart the store's container stands stopped, and a
    run taken up with its containers lets no start of its compose run: the
    service's own `docker start` brings it up."""
    clock, docker = Clock(monkeypatch), StoreDocker(monkeypatch, {STORE: ["any", False]})
    monkeypatch.setattr(swift_stream_service, "Minio", answering(monkeypatch, [no_connection(), True]))
    swift_stream_service.SwiftStreamService(LOG, "127.0.0.1:9000")
    assert docker.commands == [f"docker start {STORE}"] and docker.containers == {STORE: ["any", True]}
    assert clock.waits == [35]


def test_a_construction_whose_store_stays_away_fails_within_its_bound(monkeypatch):
    clock, docker = Clock(monkeypatch), StoreDocker(monkeypatch)
    monkeypatch.setattr(swift_stream_service, "Minio", answering(monkeypatch, [no_connection()] * 50))
    with pytest.raises(RuntimeError) as failed:
        swift_stream_service.SwiftStreamService(LOG, "127.0.0.1:9000")
    assert str(failed.value) == "Failed to connect to MinIO after restarting etny-swift-stream."
    assert set(docker.commands) == {f"docker start {STORE}"} and len(docker.commands) == 10
    assert clock.now - 10_000 <= swift_stream_service.STORE_CONNECT_SECONDS


def silent_store(monkeypatch, clock, silent):
    """urllib3's pool over a store that takes each connection and, while
    `silent` holds one entry, answers nothing: a request ends at its read's
    time-out, the clock moved by it. The time-outs asked for are returned."""
    bounds = []

    class Listed:
        status, headers, data = 200, {}, (b'<?xml version="1.0"?><ListAllMyBucketsResult xmlns="http://s3.amazonaws.com/'
                                          b'doc/2006-03-01/"><Buckets></Buckets></ListAllMyBucketsResult>')

    def urlopen(pool, method, url, redirect=True, **kw):
        bounds.append(kw["timeout"].read_timeout)
        if silent:
            clock.now += kw["timeout"].read_timeout
            raise urllib3.exceptions.ReadTimeoutError(None, url, "Read timed out.")
        return Listed()
    monkeypatch.setattr(urllib3.PoolManager, "urlopen", urlopen)
    return bounds


def test_a_construction_over_a_store_that_answers_nothing_fails_within_its_bound_and_binds_once_it_answers(monkeypatch):
    clock, docker, silent = Clock(monkeypatch), StoreDocker(monkeypatch), [True]
    bounds = silent_store(monkeypatch, clock, silent)
    for _ in range(2):
        began = clock.now
        with pytest.raises(RuntimeError) as failed:
            swift_stream_service.SwiftStreamService(LOG, "127.0.0.1:9000")
        assert isinstance(failed.value.__cause__, utils.DeadlinePassed)
        assert str(failed.value) == "Failed to connect to MinIO within 300 s."
        assert clock.now - began <= swift_stream_service.STORE_CONNECT_SECONDS
    silent.clear()
    service = swift_stream_service.SwiftStreamService(LOG, "127.0.0.1:9000")
    assert service.deadline is None and bounds == [300, 300, 300] and docker.commands == []


# ------------------------------------------------- a start the store missed

def test_an_orders_preparation_follows_a_start_of_the_store_that_was_not_answered(agent, monkeypatch, tmp_path):
    from test_order_bucket import Client, bucket_node
    from test_order_run import ORDER, run
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    monkeypatch.setattr(agent, "object_store_up", lambda logger, timeout: events.append("not answered") or False)
    monkeypatch.setattr(agent, "_buckets_unprepared", {})
    run(node)
    assert "not answered" in events and [call[0] for call in client.calls][:2] == ["bucket_exists", "bucket_exists"]
    assert not [result for result in results if result[0] == ORDER and "did not prepare" in str(result[1])]


def test_a_tests_preparation_follows_a_start_of_the_store_that_was_not_answered(agent, monkeypatch, tmp_path):
    from test_enclave_compose_runs import COMPOSE, IMAGE, TREE, TREE_COMPOSE, recorded_node
    node, calls = recorded_node(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "object_store_up", lambda logger, timeout: calls.append("not answered") or False)

    def download_many(hashes, kind, attempts, delay, **bounds):
        if hashes == [TREE_COMPOSE]:
            (tmp_path / TREE_COMPOSE).write_text(COMPOSE)
        return True
    node.build_prerequisites_integration_test = lambda *args: calls.append("prepared") or "a step that failed"
    node._EtnyPoXNode__clean_up_integration_test = lambda: calls.append("removed")
    node.storage = SimpleNamespace(download_many=download_many)
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (TREE, TREE_COMPOSE)
    assert node._EtnyPoXNode__run_integration_test(IMAGE) is None
    assert [call for call in calls if isinstance(call, str)] == ["not answered", "prepared", "removed"]


def test_a_probes_preparation_follows_a_start_of_the_store_that_was_not_answered(agent, monkeypatch, tmp_path):
    from test_probe_run import FETCHES, probe, run_node
    objects = {"probe.2.etny": b"line\nsig\nplatform\n", "probe.time.2.etny": b"a\nb\n"}
    node, events = run_node(agent, monkeypatch, tmp_path, objects=objects)
    monkeypatch.setattr(agent, "object_store_up", lambda logger, timeout: events.append(("not answered",)) or False)
    assert node._EtnyPoXNode__run_probe(probe(2), 1024, FETCHES) == ("line\nsig\nplatform\n", "a\nb\n")
    names = [event[0] for event in events]
    assert names.index("not answered") < names.index("delete_bucket") < names.index("start")


def test_the_try_of_a_held_bucket_brings_the_store_up_first_within_its_own_time(agent, monkeypatch):
    from test_order_bucket import Client, store_over
    clock, client, events = Clock(monkeypatch), Client({"b-v3": {"left": b"x"}}), []
    node = object.__new__(agent.EtnyPoXNode)
    node.logger, node.swift_stream_service = LOG, store_over(client)

    def up(logger, timeout):
        events.append((timeout, list(client.calls)))
        clock.now += 60
        return False
    monkeypatch.setattr(agent, "object_store_up", up)
    delete_bucket = node.swift_stream_service.delete_bucket

    def deleted(bucket):
        events.append(node.swift_stream_service.deadline)
        return delete_bucket(bucket)
    node.swift_stream_service.delete_bucket = deleted
    assert node._EtnyPoXNode__retry_bucket_preparation("b-v3", agent.STEP_CLEAN_UP) is None
    assert events == [(120, []), 10_000 + 120] and "b-v3" not in client.buckets
