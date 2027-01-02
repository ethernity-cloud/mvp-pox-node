"""The files of the object store's users (store_access.make_users, try_users,
sweep): the directory each enclave's container is given, the owners and the
modes of an agent of uid 0 and of another uid, the write in the base and the
move, what stands there from before, each step failing in turn, the removal,
and that no line and no error holds a value of a login. The os module is
host_os.HostOs over pytest's temporary folder, the store's admin calls
store_standin.AdminStore. Each login here is drawn by the code under test."""
import errno
import json
import logging
import os

import pytest

import store_access
import utils
from host_os import HostOs
from store_standin import AdminStore, Clock, admin_answer

LOG = logging.getLogger("store-files")
BUCKET, INTEGRATION = "etny-pynithy-testnet-v3", "etny-bucket-integration"
TRUSTEDZONE, SECURELOCK = "etny-trustedzone", "etny-securelock"
ORDER, TEST, PROBE = store_access.ORDER_RUN, store_access.INTEGRATION_TEST_RUN, store_access.PROBE_RUN
KINDS = {ORDER: (BUCKET, [TRUSTEDZONE, SECURELOCK]), TEST: (INTEGRATION, [TRUSTEDZONE]),
         PROBE: (INTEGRATION, [TRUSTEDZONE])}
AGENT = 1000
BASE_REFUSED = ("the directory {base} is not the agent's own, of uid {uid} and mode 0700 ({why}); the unit of an "
                "agent that is not root gives it with the lines RuntimeDirectory=ecld-store, "
                "RuntimeDirectoryMode=0700, RuntimeDirectoryPreserve=yes")


class Host:
    """The directories of the users' files on a host whose agent is of
    `uid`: `os` the host's (HostOs), `admin` the store's users, `seen` what
    each service's directory held after each change."""

    def __init__(self, monkeypatch, uid=0, umask=0o022, given=True):
        self.os = HostOs(uid, umask)
        self.admin = AdminStore(monkeypatch)
        self.base = store_access.RUN_DIRECTORY
        self.seen = {}
        self.os.watch = self.look
        monkeypatch.setattr(store_access, "os", self.os)
        # /run is root's: an agent of another uid is given the base by its
        # unit.
        self.os.stand(os.path.dirname(self.base), 0, 0o755)
        if uid != 0 and given:
            self.os.stand(self.base, uid, 0o700)

    def path(self, *names):
        return os.path.join(self.base, *names)

    def look(self):
        for service in (TRUSTEDZONE, SECURELOCK):
            if os.path.isdir(self.path(service)):
                self.seen.setdefault(service, []).append(sorted(os.listdir(self.path(service))))

    def held(self, service):
        """The credential of the file of `service`."""
        with open(self.path(service, "store.json"), encoding="utf-8") as file:
            return json.load(file)

    def standing(self):
        """{path under the base: (its owner, its mode)} of every entry."""
        found = {}
        for folder, folders, files in os.walk(self.base):
            for name in folders + files:
                path = os.path.join(folder, name)
                held = self.os.lstat(path)
                found[os.path.relpath(path, self.base).replace(os.sep, "/")] = (held.st_uid, held.st_mode & 0o7777)
        return found

    def users_of_files(self, services):
        """Whether each of `services` has the file of a user the store
        holds, each of another."""
        held = [self.held(service) for service in services]
        assert all(set(user) == {"accessKey", "secretKey"} for user in held)
        assert {user["accessKey"]: user["secretKey"] for user in held} == {
            access: secret for access, (secret, _) in self.admin.users.items()}
        return len({user["accessKey"] for user in held}) == len(services)


# ----------------------------------------------------------------- the files

@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("uid, umask, directory, file", [(0, 0o022, 0o700, 0o400), (0, 0o077, 0o700, 0o400),
                                                         (AGENT, 0o022, 0o755, 0o444), (AGENT, 0o077, 0o755, 0o444)])
def test_each_enclaves_file_stands_alone_in_its_directory_with_the_owner_and_the_modes_of_the_agent(
        monkeypatch, kind, uid, umask, directory, file):
    host = Host(monkeypatch, uid, umask)
    bucket, services = KINDS[kind]
    store_access.make_users(LOG, kind, bucket)
    expected = {}
    for service in services:
        expected.update({service: (uid, directory), f"{service}/store.json": (uid, file)})
    assert host.standing() == expected and host.users_of_files(services)
    held = host.os.lstat(host.base)
    assert (held.st_uid, held.st_mode & 0o7777) == (uid, 0o700)
    assert set(host.admin.policies) == {f"ecld-{access}" for access in host.admin.users}


def test_the_mounts_name_each_services_own_directory_read_only():
    mount = {name: f"/run/ecld-store/{name}:/run/ecld:ro" for name in (TRUSTEDZONE, SECURELOCK)}
    assert store_access.KIND_MOUNTS == {ORDER: mount, TEST: {TRUSTEDZONE: mount[TRUSTEDZONE]},
                                        PROBE: {TRUSTEDZONE: mount[TRUSTEDZONE]}}
    assert set(store_access.SERVICES) == {name for services in store_access.KIND_USERS.values() for name in services}


@pytest.mark.parametrize("uid", [0, AGENT])
def test_a_file_is_written_whole_in_the_base_and_moved_and_its_directory_holds_no_second_entry_at_any_moment(
        monkeypatch, uid):
    host = Host(monkeypatch, uid)
    mode = 0o400 if uid == 0 else 0o444
    for _ in range(2):
        host.os.calls.clear()
        store_access.make_users(LOG, ORDER, BUCKET)
        writes = [call for call in host.os.calls if call[1] in ("store.json.writing", "") and call[0] != "unlink"]
        assert writes == [("open", "store.json.writing", mode), ("chmod", "store.json.writing", mode),
                          ("fsync", "", None), ("replace", "store.json.writing", "store.json")] * 2
    assert all(entries in ([], ["store.json"]) for seen in host.seen.values() for entries in seen)
    assert {service: seen[-1] for service, seen in host.seen.items()} == {TRUSTEDZONE: ["store.json"],
                                                                          SECURELOCK: ["store.json"]}


def test_the_mode_of_a_file_is_set_before_any_byte_of_it(monkeypatch):
    host, sizes = Host(monkeypatch), []
    chmod = host.os.chmod

    def measured(path, mode):
        if os.path.isfile(path):
            sizes.append(os.path.getsize(path))
        chmod(path, mode)
    monkeypatch.setattr(host.os, "chmod", measured, raising=False)
    store_access.make_users(LOG, ORDER, BUCKET)
    assert sizes == [0, 0]


def test_no_directory_of_an_agent_of_another_uid_is_made_for_its_owner_alone_but_the_base(monkeypatch):
    host = Host(monkeypatch, AGENT)
    store_access.make_users(LOG, ORDER, BUCKET)
    made = [(name, mode) for call, name, mode in host.os.calls if call in ("mkdir", "chmod") and "json" not in name]
    assert made == [("ecld-store", 0o700), (TRUSTEDZONE, 0o755), (TRUSTEDZONE, 0o755), (SECURELOCK, 0o755),
                    (SECURELOCK, 0o755)]


def test_a_file_an_ended_write_left_in_the_base_is_replaced(monkeypatch):
    host = Host(monkeypatch)
    host.os.stand(host.path("store.json.writing"), 0, 0o400, directory=False)
    store_access.make_users(LOG, TEST, INTEGRATION)
    assert sorted(os.listdir(host.base)) == [TRUSTEDZONE] and host.users_of_files([TRUSTEDZONE])


@pytest.mark.parametrize("uid, base, directory", [(0, 0o755, 0o755), (0, 0o711, 0o711), (AGENT, 0o755, 0o700)])
def test_directories_of_the_agent_under_other_modes_are_brought_to_theirs(monkeypatch, uid, base, directory):
    host = Host(monkeypatch, uid)
    host.os.stand(host.base, uid, base)
    for service in (TRUSTEDZONE, SECURELOCK):
        host.os.stand(host.path(service), uid, directory)
    store_access.make_users(LOG, ORDER, BUCKET)
    standing = host.standing()
    assert host.os.lstat(host.base).st_mode & 0o7777 == 0o700
    assert standing[TRUSTEDZONE] == standing[SECURELOCK] == (uid, 0o700 if uid == 0 else 0o755)


@pytest.mark.parametrize("uid, owner", [(AGENT, 0), (0, AGENT)])
def test_a_services_directory_of_another_owner_is_removed_and_made_anew(monkeypatch, uid, owner):
    """Docker makes the source of a mount that does not stand as a directory
    of root's."""
    host = Host(monkeypatch, uid)
    host.os.stand(host.base, uid, 0o700)
    host.os.stand(host.path(SECURELOCK), owner, 0o755)
    store_access.make_users(LOG, ORDER, BUCKET)
    assert host.standing()[SECURELOCK] == (uid, 0o700 if uid == 0 else 0o755)
    assert host.users_of_files([TRUSTEDZONE, SECURELOCK])


def test_a_file_under_a_services_name_is_replaced_by_its_directory(monkeypatch):
    host = Host(monkeypatch)
    host.os.stand(host.path(TRUSTEDZONE), AGENT, 0o644, directory=False)
    store_access.make_users(LOG, TEST, INTEGRATION)
    assert host.standing() == {TRUSTEDZONE: (0, 0o700), f"{TRUSTEDZONE}/store.json": (0, 0o400)}


def test_a_directory_of_root_that_holds_something_ends_the_step_of_another_uid_and_is_named(monkeypatch):
    host = Host(monkeypatch, AGENT)
    host.os.stand(host.path(SECURELOCK), 0, 0o755)
    host.os.stand(host.path(SECURELOCK, "store.json"), 0, 0o400, directory=False)
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.make_users(LOG, ORDER, BUCKET)
    assert str(failed.value) == (f"the removal of the earlier users (what the directory {host.path(SECURELOCK)} holds "
                                 f"was not removed (PermissionError, {os.strerror(errno.EACCES)}))")
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access._own_directory(SECURELOCK, AGENT)
    assert str(failed.value) == (f"the directory {host.path(SECURELOCK)} is not the agent's own, of uid {AGENT} and "
                                 f"mode 0755 (PermissionError, {os.strerror(errno.EACCES)})")


@pytest.mark.parametrize("uid, stands, why", [
    (AGENT, None, f"PermissionError, {os.strerror(errno.EACCES)}"), (AGENT, 0, "its owner is uid 0"),
    (0, AGENT, f"its owner is uid {AGENT}"), (0, "a file", "it is no directory")],
    ids=["not made by an agent that is not root", "root's", "another's under root", "a file"])
def test_a_base_that_is_not_the_agents_own_ends_the_step_with_the_lines_of_its_unit(monkeypatch, uid, stands, why):
    host = Host(monkeypatch, uid, given=False)
    if stands is not None:
        host.os.stand(host.base, stands if isinstance(stands, int) else 0, 0o755, directory=isinstance(stands, int))
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.make_users(LOG, ORDER, BUCKET)
    refused = BASE_REFUSED.format(base=host.base, uid=uid, why=why)
    assert str(failed.value) in (refused, f"the removal of the earlier users ({refused})")
    assert host.standing() == {}


@pytest.mark.parametrize("uid", [0, AGENT])
@pytest.mark.parametrize("call, name, number, text", [
    ("mkdir", TRUSTEDZONE, errno.ENOSPC, "the directory {path} is not the agent's own, of uid {uid} and mode {mode}"),
    ("chmod", SECURELOCK, errno.EROFS, "the directory {path} is not the agent's own, of uid {uid} and mode {mode}"),
    ("open", "store.json.writing", errno.ENOSPC, "the file of etny-trustedzone's user"),
    ("chmod", "store.json.writing", errno.EPERM, "the file of etny-trustedzone's user"),
    ("replace", "store.json.writing", errno.EIO, "the file of etny-trustedzone's user")])
def test_a_step_of_a_file_that_fails_is_named_and_leaves_no_half_written_file(monkeypatch, uid, call, name, number,
                                                                              text):
    host = Host(monkeypatch, uid)
    host.os.failing[call, name] = number
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.make_users(LOG, ORDER, BUCKET)
    shown = type(OSError(number, "")).__name__
    named = text.format(path=host.path(name), uid=uid, mode="0700" if uid == 0 else "0755")
    assert str(failed.value) == f"{named} ({shown}, {os.strerror(number)})"
    assert not os.path.exists(host.path("store.json.writing"))
    assert failed.value.__cause__ is None and failed.value.__suppress_context__


@pytest.mark.parametrize("failing", ["write", "fsync"])
def test_a_write_that_fails_leaves_no_file(monkeypatch, failing):
    host = Host(monkeypatch)
    error = OSError(errno.ENOSPC, "No space left")
    if failing == "fsync":
        monkeypatch.setattr(host.os, "fsync", lambda descriptor: (_ for _ in ()).throw(error), raising=False)
    else:
        monkeypatch.setattr(store_access.Credential, "text", lambda user: (_ for _ in ()).throw(error))
        monkeypatch.setattr(store_access, "store_root", lambda logger: store_access.Credential("root", "of the test"))
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.make_users(LOG, TEST, INTEGRATION)
    assert str(failed.value) == f"the file of etny-trustedzone's user (OSError, {os.strerror(errno.ENOSPC)})"
    assert host.standing() == {TRUSTEDZONE: (0, 0o700)}


# --------------------------------------------------------------- the removal

def test_a_start_removes_every_earlier_user_and_file_before_it_makes_its_own(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    host = Host(monkeypatch)
    store_access.make_users(LOG, ORDER, BUCKET)
    earlier = set(host.admin.users)
    host.os.stand(host.path(SECURELOCK, "another"), 0, 0o600, directory=False)
    host.os.stand(host.path(TRUSTEDZONE, "a folder", "in it"), 0, 0o600, directory=False)
    host.admin.calls.clear()
    store_access.make_users(LOG, TEST, INTEGRATION)
    assert host.standing() == {TRUSTEDZONE: (0, 0o700), f"{TRUSTEDZONE}/store.json": (0, 0o400),
                               SECURELOCK: (0, 0o700)}
    assert host.users_of_files([TRUSTEDZONE]) and not earlier & set(host.admin.users)
    kinds = [call for call, _ in host.admin.calls]
    assert kinds == ["user_list", "user_remove", "user_remove", "policy_list", "policy_remove", "policy_remove",
                     "policy_add", "user_add", "policy_set", "user_list", "policy_list"]
    assert caplog.messages == ["The object store's users are removed: 2 users, 2 policies"]


def test_the_files_go_before_the_users_and_a_host_without_the_directory_is_given_none(monkeypatch):
    host = Host(monkeypatch)
    store_access.sweep(LOG)
    assert host.standing() == {} and not os.path.exists(host.base)
    store_access.make_users(LOG, ORDER, BUCKET)
    called, files = host.admin.called, []
    host.admin.called = lambda *args: (files.append(sorted(host.standing())), called(*args))
    store_access.sweep(LOG)
    assert files[0] == [SECURELOCK, TRUSTEDZONE] and host.admin.users == {}


@pytest.mark.parametrize("first", [TRUSTEDZONE, SECURELOCK])
def test_a_file_that_is_not_removed_is_raised_once_the_other_and_every_user_is_gone(monkeypatch, caplog, first):
    caplog.set_level(logging.DEBUG)
    host = Host(monkeypatch)
    store_access.make_users(LOG, ORDER, BUCKET)
    unlink = host.os.unlink

    def failing(path):
        if os.path.dirname(path) == host.path(first):
            raise OSError(errno.EIO, "")
        unlink(path)
    monkeypatch.setattr(host.os, "unlink", failing, raising=False)
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.sweep(LOG)
    assert str(failed.value) == (f"what the directory {host.path(first)} holds was not removed (OSError, "
                                 f"{os.strerror(errno.EIO)})")
    assert [name for name in host.standing() if name.endswith("json")] == [f"{first}/store.json"]
    assert host.admin.users == {} == host.admin.policies
    assert caplog.messages == ["The object store's users are removed: 2 users, 2 policies"]


def test_a_removal_whose_store_gives_no_answer_has_removed_the_files(monkeypatch):
    host = Host(monkeypatch)
    store_access.make_users(LOG, ORDER, BUCKET)
    host.admin.down = admin_answer(503)
    with pytest.raises(type(host.admin.down)):
        store_access.sweep(LOG)
    assert set(host.standing()) == {TRUSTEDZONE, SECURELOCK}
    with pytest.raises(store_access.AccessFailed) as failed:
        store_access.make_users(LOG, ORDER, BUCKET)
    assert str(failed.value) == "the removal of the earlier users (MinioAdminException, status 503)"


# ------------------------------------------------- the try between two orders

def test_the_try_makes_the_user_of_a_test_and_its_file_and_removes_both(monkeypatch):
    host = Host(monkeypatch)
    store_access.make_users(LOG, ORDER, BUCKET)
    host.admin.calls.clear()
    host.seen.clear()
    store_access.try_users(LOG, INTEGRATION, None)
    assert host.admin.users == {} == host.admin.policies and set(host.standing()) == {TRUSTEDZONE, SECURELOCK}
    made = [name for call, name in host.admin.calls if call == "user_add"]
    assert len(made) == 1 and made[0].startswith("ecldit")
    assert [call for call, _ in host.admin.calls][-4:] == ["user_list", "user_remove", "policy_list", "policy_remove"]
    assert ["store.json"] in host.seen[TRUSTEDZONE] and host.seen[TRUSTEDZONE][-1] == []


def test_the_try_ends_at_its_deadline(monkeypatch):
    clock = Clock(monkeypatch)
    Host(monkeypatch)
    with pytest.raises(utils.DeadlinePassed):
        store_access._AdminPool(clock.now).urlopen("GET", "http://127.0.0.1:9000/")
    seen = []
    monkeypatch.setattr(store_access, "_admin", lambda logger, deadline: seen.append(deadline) or (
        _ for _ in ()).throw(utils.DeadlinePassed("a call of the object store's root: the deadline passed")))
    with pytest.raises(utils.DeadlinePassed):
        store_access.try_users(LOG, INTEGRATION, clock.now + 5)
    assert seen == [clock.now + 5]


# ------------------------------------------------------- no value in any line

@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("failing", [None, "user_add", "file", "user_remove"])
def test_no_line_of_the_agents_own_and_no_error_of_a_start_and_a_removal_holds_a_value_of_a_login(
        monkeypatch, caplog, kind, failing):
    """The store's client is a stand-in: no line of minio's or urllib3's is
    among the lines searched."""
    caplog.set_level(1)
    host, texts = Host(monkeypatch), []
    drawn = []
    token_hex = store_access.secrets.token_hex
    monkeypatch.setattr(store_access.secrets, "token_hex", lambda count: drawn.append(token_hex(count)) or drawn[-1])
    bucket, services = KINDS[kind]
    if failing == "file":
        host.os.failing["replace", "store.json.writing"] = errno.EIO
    elif failing is not None:
        host.admin.failing[failing, None] = admin_answer(500)
    for _ in range(2):
        for step in (lambda: store_access.make_users(LOG, kind, bucket), lambda: store_access.sweep(LOG)):
            try:
                step()
            except Exception as error:
                texts += [str(error), repr(error)] if isinstance(error, store_access.AccessFailed) else [
                    store_access.shown(error)]
    assert len(drawn) >= 2 + 2 * len(services) and (texts != []) == (failing is not None)
    said = "\n".join(texts + [record.getMessage() for record in caplog.records]
                     + [str(record.exc_info) for record in caplog.records])
    assert [value for value in drawn if value in said] == []
