"""The kinds of what a fetch writes, on the gateway's road and at the unpack
of Kubo's release archive. A gateway answer of the media type inode/symlink
(utils.refuse_symlink_answer), in any letter case and with parameters, is
content the node refuses (ArchiveRefused) before any byte of its body is
read: nothing is written under the base path, the CID is not flagged in the
cache, nothing is added or pinned and the answer is closed; on download()
with no Kubo connected and on download() after the fetch through Kubo failed
the gateway is asked once, and Storage.fetch_file asks it again up to its
deadline. An answer
of any other media type, or of none, is unpacked by its archive
(utils.unpack_archive). Kubo's release archive is unpacked into go-ipfs
only where every member is a regular file or a directory
(utils.regular_members); one with a member of another type is refused: none
of its members is written, the archive and the extraction directory are
removed, and the daemon is not started. The gateway, Kubo's API and the
commands utils runs are stand-ins; every path is under the test's temporary
directory. The same on Windows and on POSIX."""
import gzip
import io
import logging
import os
import shutil
import stat
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from tar_answers import CID, archive, assert_nothing_left, contents, place
from utils import ArchiveRefused, DIRECTORY_KIND, FILE_KIND, Storage

GATEWAY = "https://gw.example"
TREE = archive((CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/blob", "file", b"layer")).getvalue()
FILE = archive((CID, "file", b"the sealed code")).getvalue()
# The media types of a UnixFS symbolic link as a Kubo gateway answers it.
SYMLINK_TYPES = ["inode/symlink", "Inode/Symlink; charset=utf-8"]


class Answer:
    """A streamed answer of `body` whose Content-Type is `content_type`
    (none where it is None); `read` counts the reads of its body and
    `closed` its closes."""

    def __init__(self, body, content_type):
        self.status_code = 200
        self.headers = {} if content_type is None else {"Content-Type": content_type}
        self.raw = io.BytesIO(body)
        self.raw.decode_content = False
        self.reads = 0
        self.closed = 0
        read = self.raw.read

        def counted(size=-1):
            self.reads += 1
            return read(size)

        self.raw.read = counted

    def raise_for_status(self):
        pass

    def close(self):
        self.closed += 1


def gateway_storage(base, body, content_type, kubo_fails=False):
    """(Storage, answers, calls): a Storage on `base` whose gateway answers
    ?format=tar with `body` and `content_type`; with `kubo_fails` a Kubo is
    connected whose fetch raises, otherwise none is. Each answer is appended
    to `answers`; each cache flag, add and pin to `calls`."""
    answers, calls = [], []
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("archive-members")
    s.target = str(base)
    s.gateway = GATEWAY
    s.api_up = kubo_fails
    s.connect = lambda attempts=3, restart=True: False

    class Cache:
        def contains(self, cid):
            return False

        def add(self, cid):
            calls.append(("cache.add", cid))

    def http_request(method, url, **kwargs):
        assert url == f"{GATEWAY}/ipfs/{CID}?format=tar"
        answers.append(Answer(body, content_type))
        return answers[-1]

    def through_kubo(data, out_path, kind, made=None, timed_out=None, deadline=None, limit=None):
        calls.append(("kubo get", data))
        raise Exception("IPFS API error: get 500 - the fetch through Kubo failed")

    s.cache = Cache()
    s._http_request_with_retry = http_request
    s._download_through_kubo = through_kubo
    s.add_path = lambda path: calls.append(("add", os.path.basename(path)))
    s.pin_add = lambda cid, timeout=None: calls.append(("pin", cid)) or True
    return s, answers, calls


ROADS = ["download with no Kubo", "download after Kubo failed"]


@pytest.mark.parametrize("content_type", SYMLINK_TYPES)
@pytest.mark.parametrize("road", ROADS)
@pytest.mark.parametrize("kind", [FILE_KIND, DIRECTORY_KIND])
def test_a_gateway_answer_of_a_symbolic_link_is_refused_before_its_body_is_read_and_leaves_nothing(
        tmp_path, content_type, road, kind):
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, answers, calls = gateway_storage(destination.parent, FILE if kind == FILE_KIND else TREE, content_type,
                                        kubo_fails=road == ROADS[1])
    with pytest.raises(ArchiveRefused, match="inode/symlink"):
        s.download(CID, kind)
    assert_nothing_left(destination, sentinel, outside, before)
    assert len(answers) == 1 and answers[0].reads == 0 and answers[0].closed >= 1
    assert calls == ([("kubo get", CID)] if road == ROADS[1] else [])


@pytest.mark.parametrize("content_type", SYMLINK_TYPES)
def test_a_gateway_answer_of_a_symbolic_link_is_not_used_by_an_orders_file_fetch_and_leaves_nothing(tmp_path,
                                                                                                    content_type):
    """Storage.fetch_file with no Kubo connected: each gateway try is
    refused and the gateway asked again, up to the deadline."""
    destination, sentinel, outside = place(tmp_path)
    before = os.stat(sentinel).st_mtime_ns
    s, answers, calls = gateway_storage(destination.parent, FILE, content_type)
    s.FILE_GATEWAY_FROM_SECONDS = 0
    s.FILE_AGAIN_SECONDS = 0.2
    with pytest.raises(utils.DeadlinePassed):
        s.fetch_file(CID, time.monotonic() + 1, utils.FetchLimit(1000, "its code holds more than 1000 bytes"))
    assert_nothing_left(destination, sentinel, outside, before)
    assert len(answers) >= 2 and all(answer.reads == 0 and answer.closed >= 1 for answer in answers) and calls == []


@pytest.mark.parametrize("content_type", ["application/x-tar", "text/plain", "application/octet-stream", None],
                         ids=["application/x-tar", "text/plain", "application/octet-stream", "no content type"])
@pytest.mark.parametrize("kind", [FILE_KIND, DIRECTORY_KIND])
def test_a_gateway_answer_of_another_media_type_is_unpacked_by_its_archive(tmp_path, content_type, kind):
    destination, sentinel, outside = place(tmp_path)
    s, answers, calls = gateway_storage(destination.parent, FILE if kind == FILE_KIND else TREE, content_type)
    s.download(CID, kind)
    if kind == FILE_KIND:
        assert destination.read_bytes() == b"the sealed code"
    else:
        assert contents(destination) == {"docker": None, "docker/blob": b"layer"}
    assert calls == [("cache.add", CID)]


MTIME = 1765500000
TYPES = {"file": tarfile.REGTYPE, "dir": tarfile.DIRTYPE, "symlink": tarfile.SYMTYPE, "hardlink": tarfile.LNKTYPE,
         "fifo": tarfile.FIFOTYPE, "chardev": tarfile.CHRTYPE}
# The release archives the node refuses, each with its members under the
# name `root` and a link's name `target` (an absolute path), and whether each
# member follows a PAX header or none.
CASES = ["a symlink named by the root after a PAX header", "a symlink named by the root with no PAX header",
         "a directory holding a, a symlink b and c", "a hard link", "a FIFO", "a character device"]
KUBO_URL = "https://dist.example/kubo/v0.43.1/kubo_v0.43.1_linux-amd64.tar.gz"
GO_IPFS = "/home/vagrant/etny/node/go-ipfs"
# Where the upgrade writes the release archive and unpacks it.
RELEASE_FILES = ["/tmp/kubo_v0.43.1_linux-amd64.tar.gz", "/tmp/kubo_extract"]


def member(name, kind, data=b"", link=""):
    """A tar member named `name` of `kind` (a key of TYPES), holding `data`
    where it is a file, naming `link` where it is a link."""
    info = tarfile.TarInfo(name)
    info.type = TYPES[kind]
    info.mtime = MTIME
    info.mode = 0o755 if kind == "dir" else 0o644
    info.size = len(data)
    info.linkname = link
    if kind == "chardev":
        info.devmajor, info.devminor = 1, 3
    return info, data


def gz_archive(members, pax=True):
    """The gzip-compressed bytes of a tar archive of `members`: each after a
    PAX header that carries its mtime where `pax`, in the GNU format with no
    PAX header otherwise."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT if pax else tarfile.GNU_FORMAT) as tar:
        for info, data in members:
            if pax:
                info.pax_headers = {"mtime": str(MTIME)}
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(buf.getvalue())


def refused(case, root, target):
    """The release archive of CASES `case`, its members under `root`."""
    target = str(target)
    members = {
        CASES[0]: [member(root, "symlink", link=target)],
        CASES[1]: [member(root, "symlink", link=target)],
        CASES[2]: [member(root, "dir"), member(f"{root}/a", "file", b"a"), member(f"{root}/b", "symlink", link=target),
                   member(f"{root}/c", "file", b"c")],
        CASES[3]: [member(root, "dir"), member(f"{root}/a", "file", b"a"),
                   member(f"{root}/h", "hardlink", link=f"{root}/a")],
        CASES[4]: [member(root, "dir"), member(f"{root}/a", "file", b"a"), member(f"{root}/p", "fifo")],
        CASES[5]: [member(root, "dir"), member(f"{root}/a", "file", b"a"), member(f"{root}/d", "chardev")],
    }[case]
    return gz_archive(members, pax=case != CASES[1])


def listing(root):
    """Each entry under `root`: its path relative to it, its kind as os.lstat
    reads it ('file', 'dir' or 'other') and a file's bytes; no link is
    followed."""
    entries = []
    for directory, names, files in os.walk(root):
        for name in names + files:
            path = os.path.join(directory, name)
            mode = os.lstat(path).st_mode
            kind = "file" if stat.S_ISREG(mode) else "dir" if stat.S_ISDIR(mode) else "other"
            entries.append((os.path.relpath(path, root).replace(os.sep, "/"), kind,
                            Path(path).read_bytes() if kind == "file" else None))
    return sorted(entries)


def upgrade(monkeypatch, tmp_path, release):
    """(Storage, rooted, ran): a Storage whose _perform_ipfs_upgrade runs on
    stand-ins. Every path it names is taken under tmp_path/root by `rooted`
    (an absolute path P is root/P without its anchor); the download
    (utils.download_within, its bounds asserted) writes `release`; the
    commands it runs are recorded in `ran`, not run, and each is asserted to
    be bounded by IPFS_RESTART_COMMAND_SECONDS."""
    root = tmp_path / "root"

    def rooted(path):
        parts = Path(path).parts
        return str(root.joinpath(*parts[1:]) if Path(path).anchor else root.joinpath(*parts))

    def open_tar(name, mode):
        tar = tarfile.open(rooted(name), mode)
        extractall = tar.extractall
        tar.extractall = lambda path=".", members=None, **kwargs: extractall(rooted(path), members, **kwargs)
        return tar

    ran = []

    def bounded(args, timeout):
        assert timeout == utils.IPFS_RESTART_COMMAND_SECONDS
        ran.append(list(args))
        return 0, ''

    monkeypatch.setattr(utils, "run_subprocess_bounded", bounded)
    monkeypatch.setattr(utils, "shutil", SimpleNamespace(
        rmtree=lambda path, ignore_errors=False: shutil.rmtree(rooted(path), ignore_errors=ignore_errors),
        move=lambda source, destination: shutil.move(rooted(source), rooted(destination))))
    monkeypatch.setattr(utils, "os", SimpleNamespace(
        makedirs=lambda path, exist_ok=False: os.makedirs(rooted(path), exist_ok=exist_ok),
        remove=lambda path: os.remove(rooted(path)),
        listdir=lambda path: os.listdir(rooted(path)),
        path=SimpleNamespace(join=os.path.join, basename=os.path.basename, expanduser=os.path.expanduser,
                             exists=lambda path: os.path.exists(rooted(path)),
                             isdir=lambda path: os.path.isdir(rooted(path)))))
    def download_within(url, filename, read_seconds, total_seconds):
        assert (read_seconds, total_seconds) == (utils.UPGRADE_READ_SECONDS, utils.UPGRADE_DOWNLOAD_SECONDS)
        Path(rooted(filename)).write_bytes(release)

    monkeypatch.setattr(utils, "download_within", download_within)
    monkeypatch.setattr(utils, "tarfile", SimpleNamespace(open=open_tar))
    monkeypatch.setattr(utils, "time", SimpleNamespace(sleep=lambda seconds: None))
    for path in ("/tmp", "/node-target", os.path.dirname(utils.__file__)):
        os.makedirs(rooted(path))
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("archive-members")
    s.target = "/node-target"
    s.kubo_url = KUBO_URL
    s.cache = SimpleNamespace(wipe=lambda: None)
    return s, rooted, ran


@pytest.mark.parametrize("case", CASES)
def test_kubos_release_archive_with_a_member_of_another_type_is_refused(monkeypatch, tmp_path, case):
    """The upgrade fetches the archive and judges it before the daemon is
    stopped or anything of it removed; refused, the archive and the
    extraction directory are removed, and the daemon is neither stopped nor
    started."""
    target = tmp_path / "t"
    target.write_bytes(b"the link's target")
    s, rooted, ran = upgrade(monkeypatch, tmp_path, refused(case, "kubo", target))
    root = Path(rooted("/"))
    before = listing(root)
    with pytest.raises(ArchiveRefused):
        s._perform_ipfs_upgrade()
    assert set(listing(root)) == set(before)
    assert not any(os.path.lexists(rooted(path)) for path in RELEASE_FILES)
    assert all(kind != "other" for _, kind, _ in listing(tmp_path))
    assert target.read_bytes() == b"the link's target"
    assert ran == []


def test_kubos_release_archive_of_regular_files_is_unpacked_into_go_ipfs(monkeypatch, tmp_path):
    release = gz_archive([member("kubo", "dir"), member("kubo/ipfs", "file", b"the binary"),
                          member("kubo/install.sh", "file", b"#!/bin/sh\n")])
    s, rooted, ran = upgrade(monkeypatch, tmp_path, release)
    s._perform_ipfs_upgrade()
    assert listing(rooted(GO_IPFS)) == [("install.sh", "file", b"#!/bin/sh\n"), ("ipfs", "file", b"the binary")]
    assert not any(os.path.lexists(rooted(path)) for path in RELEASE_FILES)
    assert ran == [["systemctl", "stop", "ipfs"], ["systemctl", "start", "ipfs"]]
