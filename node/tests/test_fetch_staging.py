"""Everything a fetch writes stands inside one staging directory beside its
destination, <name>.<8 random characters>.unpacking, until it is complete:
IPFS's answer and the result made of it (utils.unpack_archive), the
gateway's archive of a file's CID among them, whose file is renamed in once
the archive is whole. A fetch the process stops in (a stop runs no
clean-up; here a stand-in raises and the staging directory's removal does
nothing) leaves that directory alone, which utils.removal_leftovers gives
once it is an hour old. The leftover pass removes, older than an hour, the
names this agent makes beside a CID's entry (<cid>.<8 random
characters>.removing, a directory, a file or a link; <cid>.<8 random
characters>.unpacking, a directory), the files the released agent wrote
its answers under (<cid>.tar.gz, temp_<cid>.tar) and the files a stopped
write_beside leaves (<name>.<random>.writing), and no other entry; it runs
with either retention switch at 0. The same on Windows and on POSIX: the
link of the .removing name is made where the platform makes one."""
import contextlib
import importlib.util
import io
import logging
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from tar_answers import CID, LOGGER, Response, answering_storage, archive, assert_nothing_left, contents, place

NODE = Path(__file__).resolve().parents[1]
TREE = archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/a", "file", b"a" * 3000),
               (f"{CID}/docker/b", "file", b"b" * 3000), (f"{CID}/manifest", "file", b"{}")).getvalue()


class Stopped(BaseException):
    """The process stops: raised by a stand-in at the point the test names."""


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("point", ["the answer half written", "the unpack half done", "before the rename"])
def test_a_fetch_stopped_at_a_point_leaves_its_staging_directory_alone_which_is_a_leftover(
        tmp_path, monkeypatch, point):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    # A stop runs no clean-up.
    monkeypatch.setattr(utils.shutil, "rmtree", lambda path, *args, **kwargs: None)
    chunks = [TREE[:len(TREE) // 2], TREE[len(TREE) // 2:]]
    if point == "the answer half written":
        def stopping():
            yield chunks[0]
            raise Stopped
        source = stopping()
    else:
        source = iter(chunks)
    if point == "the unpack half done":
        opened, os_open = [], os.open

        def stopping_open(path, flags, mode=0o777, *args, **kwargs):
            if f"{os.sep}{utils.STAGED_RESULT}{os.sep}" in str(path):
                opened.append(path)
                if len(opened) == 2:
                    raise Stopped
            return os_open(path, flags, mode, *args, **kwargs)

        monkeypatch.setattr(utils.os, "open", stopping_open)
    if point == "before the rename":
        def stopping_replace(source_path, target, logger):
            raise Stopped
        monkeypatch.setattr(utils, "_replace_path", stopping_replace)
    with pytest.raises(Stopped):
        utils.unpack_archive(source, CID, str(destination), utils.DIRECTORY_KIND, LOGGER)
    # The leftover pass takes it once it is an hour old, and not before.
    assert utils.removal_leftovers(str(destination.parent), time.time()) == []
    leftovers = utils.removal_leftovers(str(destination.parent), time.time() + 2 * 3600)
    assert len(leftovers) == 1
    staging = Path(leftovers[0])
    assert staging.name.startswith(f"{CID}.") and staging.name.endswith(utils.UNPACKING_SUFFIX)
    assert len(staging.name) == len(CID) + 1 + 8 + len(utils.UNPACKING_SUFFIX)
    assert sorted(os.listdir(destination.parent)) == sorted(["sentinel", staging.name])
    assert not os.path.lexists(destination)
    assert sentinel.read_bytes() == b"the sentinel beside the destination" and os.stat(sentinel).st_mtime_ns == before
    # The answer, whole or in part, and what was made of it stand inside.
    expected = [utils.STAGED_ANSWER] if point == "the answer half written" else [utils.STAGED_ANSWER,
                                                                                 utils.STAGED_RESULT]
    assert sorted(os.listdir(staging)) == expected
    assert (staging / utils.STAGED_ANSWER).read_bytes() == (chunks[0] if point == "the answer half written" else TREE)
    if point == "before the rename":
        assert contents(staging / utils.STAGED_RESULT) == {"docker": None, "docker/a": b"a" * 3000,
                                                           "docker/b": b"b" * 3000, "manifest": b"{}"}


class Raw:
    """The body of a streamed answer, read in the parts `parts`; `seen` is
    called before each read."""

    def __init__(self, parts, seen):
        self.parts, self.seen = list(parts), seen
        self.decode_content = False

    def read(self, size):
        self.seen()
        return self.parts.pop(0) if self.parts else b""


def gateway_storage(base, response):
    """A Storage on `base` whose gateway answers every URL with
    `response`."""
    s, calls = answering_storage(base)
    s._http_request_with_retry = lambda method, url, **kwargs: response
    return s


def test_the_gateways_file_is_not_at_its_destination_until_its_archive_is_whole(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    states = []

    def seen():
        stagings = [name for name in os.listdir(destination.parent) if name.endswith(utils.UNPACKING_SUFFIX)]
        part = destination.parent / stagings[0] / utils.STAGED_ANSWER if stagings else None
        states.append((os.path.lexists(destination), part.stat().st_size if part and part.exists() else None))

    answer = archive((CID, "file", b"compose text")).getvalue()
    response = Response(b"")
    response.raw = Raw([answer[:1024], answer[1024:]], seen)
    gateway_storage(destination.parent, response).fetch_ipfs_content(CID, str(destination), utils.FILE_KIND)
    assert states == [(False, 0), (False, 1024), (False, len(answer))]
    assert destination.read_bytes() == b"compose text"
    assert sorted(os.listdir(destination.parent)) == sorted([CID, "sentinel"])


OTHER = utils.unixfs_cid(b"another fetched file")
OLD, YOUNG = time.time() - 2 * 3600, time.time() - 10 * 60
REMOVED_WHEN_OLD = [f"{CID}.tar.gz", f"temp_{OTHER}.tar", ".extracted-image-trees.ab12cd34.writing",
                    ".enclave-images.a_b2c3d4.writing", "ipfs_cache.txt.zzzzzzzz.writing",
                    "capability.json.c4p4b1l1.writing", "bench.json.b3nchb3n.writing",
                    "esr_progress.json.pr0gr3ss.writing", "ipfs_version.txt.v3rs10n_.writing",
                    "las-tested-etny-pynithy-testnet.id.q9w8e7r6.writing",
                    "las-tested-etny-pynithy-testnet.yml.00000000.writing"]
KEPT = [CID.upper() + ".tar.gz", f"temp_{CID[:-1]}.tar", f"{CID}.k3j2h1g0.tar", f"{CID}.k3j2h1g0.tar.gz",
        f"{CID}.tar", f"temp_{CID}.tar.gz", "notes.txt.ab12cd34.writing", ".extracted-image-trees.ab12.writing",
        ".extracted-image-trees.AB12CD34.writing", "ipfs_cache.txt", "las-tested-etny-pynithy-testnet.id", OTHER,
        "heartbeat.etny"]


def entries(base):
    """{name: (kind, bytes of a file or a link's target, modification
    time)} under `base`, whole."""
    found = {}
    for directory, dirs, files in os.walk(base):
        for name in dirs + files:
            path = os.path.join(directory, name)
            relative = os.path.relpath(path, base)
            if os.path.islink(path):
                found[relative] = ("link", os.readlink(path), None)
            elif os.path.isdir(path):
                found[relative] = ("directory", None, None)
            else:
                found[relative] = ("file", Path(path).read_bytes(), os.stat(path).st_mtime_ns)
    return found


def aged(path, when):
    """Sets the modification time of `path` and of everything below it to
    `when`, the deepest first."""
    for directory, dirs, files in os.walk(path, topdown=False):
        for name in dirs + files:
            os.utime(os.path.join(directory, name), (when, when))
    os.utime(path, (when, when))


def directory(base, name, when, inside=(), fresh=()):
    """The directory base/name holding the directories `inside` and the
    files `fresh`, every entry aged `when` but the files `fresh`, written
    YOUNG (an answer a fetch in flight is writing)."""
    (base / name).mkdir()
    for below in inside:
        (base / name / below).mkdir()
    aged(base / name, when)
    for below in fresh:
        (base / name / below).write_bytes(b"part")
        os.utime(base / name / below, (YOUNG, YOUNG))
    os.utime(base / name, (when, when))


# Leftovers of a removal, a replacement and a fetch, older than an hour.
LEFTOVERS_WHEN_OLD = [f"{CID}.ab12cd34.removing", f"{CID}.ab12cd34.unpacking", f"{OTHER}.zz_9yy88.removing"]


def leftover_base(tmp_path):
    """(base, removed): a base path holding the leftovers the pass removes,
    the same names younger, names of the same suffixes that are not the
    agent's, the earlier files and the agent's own entries; `removed` the
    entries the pass removes."""
    base = tmp_path / "base"
    base.mkdir()
    for name in REMOVED_WHEN_OLD + KEPT:
        (base / name).write_bytes(name.encode())
        os.utime(base / name, (OLD, OLD))
    # The same patterns, younger than an hour.
    young = [f"{OTHER}.tar.gz", f"temp_{CID}.tar", ".enclave-images.yyyyyyyy.writing"]
    for name in young:
        (base / name).write_bytes(b"young")
        os.utime(base / name, (YOUNG, YOUNG))
    # Directories of a removed pattern's name, and the agent's own entries.
    named = utils.unixfs_cid(b"a directory's name")
    (base / f"temp_{named}.tar").mkdir()
    (base / f"{named}.tar.gz").mkdir()
    os.utime(base / f"{named}.tar.gz", (OLD, OLD))
    (base / "orders" / "41").mkdir(parents=True)
    (base / utils.EXTRACTED_TREES_MARKER).write_text("[]")
    # The leftovers: a tree moved aside, a staging directory, a file moved
    # aside.
    directory(base, f"{CID}.ab12cd34.removing", OLD, inside=["docker"])
    directory(base, f"{CID}.ab12cd34.unpacking", OLD)
    (base / f"{CID}.ab12cd34.unpacking" / utils.STAGED_ANSWER).write_bytes(b"part")
    aged(base / f"{CID}.ab12cd34.unpacking", OLD)
    (base / f"{OTHER}.zz_9yy88.removing").write_bytes(b"a file moved aside")
    os.utime(base / f"{OTHER}.zz_9yy88.removing", (OLD, OLD))
    removed = set(LEFTOVERS_WHEN_OLD)
    if os.name == "posix":
        os.symlink(str(tmp_path / "nowhere"), base / f"{OTHER}.l1nk0000.removing")
        os.utime(base / f"{OTHER}.l1nk0000.removing", (OLD, OLD), follow_symlinks=False)
        removed.add(f"{OTHER}.l1nk0000.removing")
    # Younger than an hour: a staging directory whose answer is being
    # written, and a directory moved aside a moment ago.
    directory(base, f"{CID}.yy11zz22.unpacking", OLD, fresh=[utils.STAGED_ANSWER])
    directory(base, f"{OTHER}.young123.removing", YOUNG, inside=["docker"])
    # Of the same suffixes, old, and no name of the agent's: no CID in
    # canonical text, no random part of 8 of its characters, or a staging
    # name that is a file.
    for name in (f"{CID.upper()}.cc33dd44.removing", f"notacid.ab12cd34.unpacking", f"{CID}.removing",
                 f"{CID}.ab12.unpacking", f"{CID}.EF56GH78.unpacking", f"{CID}.ab12cd34.x.removing",
                 f"orders.ab12cd34.removing"):
        directory(base, name, OLD, inside=["docker"])
    (base / f"{OTHER}.ab12cd34.unpacking").write_bytes(b"a file of a staging name")
    os.utime(base / f"{OTHER}.ab12cd34.unpacking", (OLD, OLD))
    return base, removed | set(REMOVED_WHEN_OLD)


def gone_from(before, removed):
    """The entries of `before` that are not below an entry of `removed`."""
    return {name: entry for name, entry in before.items() if name.split(os.sep)[0] not in removed}


def test_the_leftover_pass_removes_the_named_patterns_when_old_and_no_other_entry(agent, tmp_path, monkeypatch):
    base, removed = leftover_base(tmp_path)
    before = entries(base)
    assert sorted(os.path.basename(path) for path in utils.removal_leftovers(str(base), time.time())) == sorted(
        name for name in removed if name.endswith((utils.REMOVING_SUFFIX, utils.UNPACKING_SUFFIX)))
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("leftovers")
    node.cache_config = SimpleNamespace(base_path=base)
    node._EtnyPoXNode__remove_leftovers()
    assert entries(base) == gone_from(before, removed)


@pytest.mark.parametrize("switch", ["ipfs_pin_retention_days_default", "image_tree_retention_days_default"],
                         ids=["IPFS_PIN_RETENTION_DAYS=0", "IMAGE_TREE_RETENTION_DAYS=0"])
def test_the_cleanup_runs_the_leftover_pass_with_either_retention_switch_at_0(agent, tmp_path, monkeypatch, switch):
    base, removed = leftover_base(tmp_path)
    before = entries(base)
    monkeypatch.setattr(agent.config, "ipfs_pin_retention_days_default", 7, raising=False)
    monkeypatch.setattr(agent.config, "image_tree_retention_days_default", 2, raising=False)
    monkeypatch.setattr(agent.config, switch, 0, raising=False)
    monkeypatch.setenv("IPFS_PERIODIC_GC", "0")
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("leftovers")
    node.cache_config = SimpleNamespace(base_path=base)
    node.storage = SimpleNamespace(api_up=True, drain_pending_pins=lambda: 0)
    node.esr_progress = {}
    node.ipfs_cache = SimpleNamespace(get_values=[], contains=lambda cid: False, batch=contextlib.nullcontext)
    node._EtnyPoXNode__trustedzones = {}
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__esr = None
    node._EtnyPoXNode__clear_ipfs_cache()
    assert entries(base) == gone_from(before, removed)
