"""utils.regular_members at each unpack of an archive the node fetched: the
answer of Kubo's API get (Storage._download_from_local_ipfs), of its get with
archive=true (_download_directory_as_tar), of the gateway's ?format=tar
(fetch_ipfs_content) and Kubo's release archive (_perform_ipfs_upgrade).
An archive whose members are regular files and directories is unpacked to
those files and directories under the CID's name; one with a member of any
other type is content the node refuses (ArchiveRefused): nothing of it is
written, no link is made, the archive and the temporary directory are
removed, no other attempt or source is asked for it, no IPFS restart is run,
and its order is closed by one result naming the field whose content it is.
The image tree is the field of a refusal at Kubo's two gets, the first file
an order fetches; the challenge at the gateway's, the first file the gateway
is asked for once the tree and the compose are reused. A gateway answer of
the media type inode/symlink, to the probe or to the fetch, is refused the
same way before anything is written: no file, no cache flag, no add and no
pin; an answer of another content type, or of none, is written as a file.
An entry under
the base path is reused only as a regular file or a directory
(utils.reusable_entry). The archives are built in memory by tarfile; Kubo's
API, the gateway and the commands utils runs are stand-ins, and every
archive is unpacked under the test's temporary directory. A case that needs
a symbolic link or a FIFO is skipped where the platform refuses to make
one."""
import gzip
import io
import logging
import os
import shutil
import stat
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

import utils
from utils import ArchiveRefused, Storage
from test_order_run import agent  # noqa: F401 (the fixture)
from test_order_run import (order_node, reference_env, run, symlink_or_skip, BUCKET, CHALLENGE, CODE, CODE_BYTES,
                            COMPOSE, COMPOSE_TEXT, DP_REQUEST, INPUT, INPUT_BYTES, ORDER, TREE, TRUSTEDZONE, VALID)

GATEWAY = "https://gateway.example"
MTIME = 1765500000
TYPES = {"file": tarfile.REGTYPE, "dir": tarfile.DIRTYPE, "symlink": tarfile.SYMTYPE, "hardlink": tarfile.LNKTYPE,
         "fifo": tarfile.FIFOTYPE, "chardev": tarfile.CHRTYPE}
# The archives the node refuses, each with its members under the name `root`
# and a link's name `target` (an absolute path), and whether each member
# follows a PAX header, as Kubo's API get writes them, or none, as its
# gateway's ?format=tar writes them.
CASES = ["a symlink named by the CID after a PAX header", "a symlink named by the CID with no PAX header",
         "a directory holding a, a symlink b and c", "a hard link", "a FIFO", "a character device"]
PLACES = ["Kubo's get", "Kubo's get with archive=true", "the gateway's ?format=tar"]
# A tree three directories deep and the regular file at its bottom.
TREE_DIRS = ["docker", "docker/registry", "docker/registry/v2"]
TREE_FILE = ("docker/registry/v2/data", b"a layer")
KUBO_URL = "https://dist.example/kubo/v0.43.1/kubo_v0.43.1_linux-amd64.tar.gz"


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


def archive(members, pax=True, gz=False):
    """The bytes of a tar archive of `members`: each after a PAX header that
    carries its mtime where `pax`, in the GNU format with no PAX header
    otherwise; gzip-compressed where `gz`."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT if pax else tarfile.GNU_FORMAT) as tar:
        for info, data in members:
            if pax:
                info.pax_headers = {"mtime": str(MTIME)}
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(buf.getvalue()) if gz else buf.getvalue()


def refused(case, root, target, gz=False):
    """The archive of CASES `case`, its members under `root`."""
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
    return archive(members, pax=case != CASES[1], gz=gz)


def tree(root, gz=False):
    """The archive of a tree three directories deep, its members under
    `root`, each parent before its children."""
    return archive([member(root, "dir")] + [member(f"{root}/{d}", "dir") for d in TREE_DIRS]
                   + [member(f"{root}/{TREE_FILE[0]}", "file", TREE_FILE[1])], gz=gz)


def one_file(cid, data):
    """Kubo's get of a file: one regular member named by its CID."""
    return archive([member(cid, "file", data)])


def tree_listing(cid):
    """The entries a tree of tree() makes under the name `cid` (listing)."""
    return ([(cid, "dir", None)] + [(f"{cid}/{d}", "dir", None) for d in TREE_DIRS]
            + [(f"{cid}/{TREE_FILE[0]}", "file", TREE_FILE[1])])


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


class Response:
    """A requests.Response of `status` whose body is `body` (raw and
    iter_content), whose text is `text` and whose Content-Type is
    `content_type`, none where it is None."""

    def __init__(self, status=200, body=b"", text="", content_type=None):
        self.status_code = status
        self.ok = status < 400
        self.text = text
        self.raw = io.BytesIO(body)
        self.body = body
        self.headers = requests.structures.CaseInsensitiveDict(
            {} if content_type is None else {"Content-Type": content_type})
        self.closed = False

    def raise_for_status(self):
        if not self.ok:
            raise requests.HTTPError(f"{self.status_code} from the gateway")

    def iter_content(self, chunk_size=1):
        for start in range(0, len(self.body), chunk_size):
            yield self.body[start:start + chunk_size]

    def close(self):
        self.closed = True


class Network:
    """Kubo's API and the gateway. `kubo` maps a CID to the archive Kubo's get
    answers; a CID of `kubo_archive` answers the plain get with Kubo's error
    for a directory and the get with archive=true with its gzip archive; a
    CID of `unpinned` is answered by pin/ls as one Kubo does not pin.
    `gateway` maps a CID to ("folder", its ?format=tar archive) or ("file",
    its bytes[, its Content-Type]), a CID it does not map answered 404; the
    probe of a file is answered with its bytes and its Content-Type. Every
    request is appended to `calls` as (source, request, cid)."""

    def __init__(self, kubo=None, kubo_archive=None, gateway=None, unpinned=()):
        self.kubo = kubo or {}
        self.kubo_archive = kubo_archive or {}
        self.gateway = gateway or {}
        self.unpinned = set(unpinned)
        self.calls = []

    def api_call(self, command, params=None, files=None, data=None, stream=False, timeout=None):
        cid = params["arg"]
        if command == "pin/ls":
            self.calls.append(("kubo", "pin/ls", cid))
            if cid in self.unpinned:
                raise Exception(f"IPFS API error: http://127.0.0.1:5001/api/v0/pin/ls 500 - path '{cid}' is not pinned")
            return {"Keys": {cid: {"Type": "recursive"}}}
        assert command == "get"
        if params.get("archive") == "true":
            self.calls.append(("kubo", "get archive", cid))
            return Response(body=self.kubo_archive[cid])
        self.calls.append(("kubo", "get", cid))
        if cid in self.kubo_archive:
            raise Exception("IPFS API error: http://127.0.0.1:5001/api/v0/get 500 - this dag node is a directory")
        return Response(body=self.kubo[cid])

    def get(self, url, timeout=None, stream=False, **kwargs):
        path = url[len(f"{GATEWAY}/ipfs/"):]
        if path.endswith("/"):
            request, cid = "probe", path[:-1]
        elif path.endswith("?format=tar"):
            request, cid = "tar", path[:-len("?format=tar")]
        else:
            request, cid = "get", path
        self.calls.append(("gateway", request, cid))
        served = self.gateway.get(cid)
        if served is None:
            return Response(text="") if request == "probe" else Response(404)
        content_type = served[2] if len(served) > 2 else None
        if request == "probe":
            if served[0] == "folder":
                return Response(text=f'<a href="/ipfs/{cid}/a">a</a>')
            return Response(text=served[1].decode("latin-1"), content_type=content_type)
        return Response(body=served[1], content_type=content_type)


class Cache:
    def __init__(self):
        self.held = set()

    def contains(self, cid):
        return cid in self.held

    def add(self, cid):
        self.held.add(cid)


def storage(base, network, connected=True, gateway=GATEWAY):
    """A Storage on `base` whose Kubo API and gateway are `network`, a local
    Kubo when `connected` (pinning every CID) and unreachable otherwise; an
    add or a pin after a gateway fetch is recorded."""
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("archive-members")
    s.target = str(base)
    s.cache = Cache()
    s.connected = connected
    s.gateway = gateway
    s.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    s.ARTEFACT_GATEWAY_DELAY_SECONDS = 0
    s.session = network
    s._api_call = network.api_call
    s.connect = lambda attempts=3: network.calls.append(("kubo", "connect", None)) or False
    s.add_path = lambda path: network.calls.append(("kubo", "add", os.path.basename(path)))
    s.pin_add = lambda cid, timeout=None: network.calls.append(("kubo", "pin/add", cid))
    return s


@pytest.fixture
def commands(monkeypatch):
    """The commands utils is asked to run (subprocess.run, run_subprocess),
    recorded and not run. The IPFS restart cooldown is cleared, so that a
    restart would be run, not skipped."""
    ran = []
    monkeypatch.setattr(utils.subprocess, "run",
                        lambda args, **kwargs: ran.append(list(args)) or SimpleNamespace(returncode=0, stdout=b"",
                                                                                         stderr=b""))
    monkeypatch.setattr(utils, "run_subprocess", lambda args, logger, env=None: ran.append(list(args)))
    monkeypatch.setattr(utils, "_ipfs_last_restart", [0.0])
    return ran


def refused_at(place, case, cid, target):
    """The Network that answers `cid` with the archive of `case` at `place`."""
    if place == PLACES[0]:
        return Network(kubo={cid: refused(case, cid, target)})
    if place == PLACES[1]:
        return Network(kubo_archive={cid: refused(case, cid, target, gz=True)})
    return Network(gateway={cid: ("folder", refused(case, cid, target))})


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("place", PLACES)
def test_an_archive_with_a_member_of_another_type_is_refused_and_its_order_closed_by_one_result(
        agent, monkeypatch, tmp_path, commands, place, case):
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    target = tmp_path / "t"
    target.write_bytes(b"the link's target")
    cid, field = (CHALLENGE, "challenge (metadata1 field 4)") if place == PLACES[2] else (
        TREE, "image tree (metadata1 field 1)")
    network = refused_at(place, case, cid, target)
    node.storage = storage(base, network)
    if place == PLACES[2]:
        (base / TREE).mkdir()
        (base / COMPOSE).write_bytes(COMPOSE_TEXT.encode())
        node.storage.cache.held = {TREE, COMPOSE}
    before = listing(base)
    run(node)
    assert listing(base) == before
    assert all(kind != "other" for _, kind, _ in listing(tmp_path))
    assert target.read_bytes() == b"the link's target"
    assert commands == []
    assert network.calls == {
        PLACES[0]: [("kubo", "pin/ls", TREE), ("kubo", "get", TREE)],
        PLACES[1]: [("kubo", "pin/ls", TREE), ("kubo", "get", TREE), ("kubo", "get archive", TREE)],
        PLACES[2]: [("gateway", "probe", CHALLENGE), ("gateway", "tar", CHALLENGE)],
    }[place]
    assert events == [("started", ORDER),
                      ("_addResultToOrder", ORDER, f"[Warn] Order refused by the node: its {field} names content "
                                                   f"the node refuses"),
                      ("send_transaction",), ("dpreq_cache", DP_REQUEST)]
    assert node.process_order_data["process_order_retry_counter"] == 1


@pytest.mark.parametrize("cid, field", [(TREE, "image tree (metadata1 field 1)"), (COMPOSE, "compose (metadata1 field 3)"),
                                        (CHALLENGE, "challenge (metadata1 field 4)"), (CODE, "code (metadata2 field 1)"),
                                        (INPUT, "input (metadata3 field 1)")],
                         ids=["the image tree", "the compose", "the challenge", "the code", "the input"])
def test_the_refusal_names_the_field_whose_content_is_refused(agent, monkeypatch, tmp_path, commands, cid, field):
    """Each file through Kubo's get (no gateway), the ones before it in the
    order of the fetches regular files and a directory."""
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    answers = {TREE: tree(TREE), COMPOSE: one_file(COMPOSE, COMPOSE_TEXT.encode()), CHALLENGE: one_file(CHALLENGE, VALID),
               CODE: one_file(CODE, CODE_BYTES), INPUT: one_file(INPUT, INPUT_BYTES)}
    answers[cid] = refused(CASES[2], cid, tmp_path / "t")
    node.storage = storage(base, Network(kubo=answers), gateway=None)
    run(node)
    assert events == [("started", ORDER),
                      ("_addResultToOrder", ORDER, f"[Warn] Order refused by the node: its {field} names content "
                                                   f"the node refuses"),
                      ("send_transaction",), ("dpreq_cache", DP_REQUEST)]
    assert not os.path.lexists(base / cid)
    assert commands == []


@pytest.mark.parametrize("place", PLACES)
def test_a_tree_three_directories_deep_is_unpacked_to_its_directories_and_file(tmp_path, commands, place):
    base = tmp_path / "base"
    base.mkdir()
    network = {PLACES[0]: Network(kubo={TREE: tree(TREE)}),
               PLACES[1]: Network(kubo_archive={TREE: tree(TREE, gz=True)}),
               PLACES[2]: Network(gateway={TREE: ("folder", tree(TREE))})}[place]
    storage(base, network, connected=place != PLACES[2]).download(TREE)
    assert listing(base) == tree_listing(TREE)
    assert commands == []


def test_a_files_archive_of_one_regular_member_is_unpacked_to_the_file(tmp_path, commands):
    base = tmp_path / "base"
    base.mkdir()
    network = Network(kubo={COMPOSE: one_file(COMPOSE, COMPOSE_TEXT.encode())})
    storage(base, network).download(COMPOSE)
    assert listing(base) == [(COMPOSE, "file", COMPOSE_TEXT.encode())]
    assert network.calls == [("kubo", "pin/ls", COMPOSE), ("kubo", "get", COMPOSE)]
    assert commands == []


def test_an_order_of_regular_files_and_a_directory_runs_to_the_start_of_its_environment_with_these_calls(
        agent, monkeypatch, tmp_path, commands):
    """The tree and the compose through Kubo's get, the challenge, the code
    and the input from the gateway, each added and pinned to Kubo."""
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    network = Network(kubo={TREE: tree(TREE), COMPOSE: one_file(COMPOSE, COMPOSE_TEXT.encode())},
                      gateway={CHALLENGE: ("file", VALID), CODE: ("file", CODE_BYTES), INPUT: ("file", INPUT_BYTES)})
    node.storage = storage(base, network)
    run(node)
    env = f"./orders/{ORDER}/etny-order-{ORDER}/.env"
    assert events == [
        ("started", ORDER),
        ("run", ["docker-compose", "-f", "../docker/docker-compose-swift-stream.yml", "up", "-d", "swift-stream"]),
        ("delete_bucket", BUCKET),
        ("delete_bucket", "etny-bucket-integration"),
        ("create_bucket", BUCKET),
        ("upload_file", BUCKET, "payload.etny", f"{base}/{CODE}", CODE_BYTES),
        ("upload_file", BUCKET, "input.txt", f"{base}/{INPUT}", INPUT_BYTES),
        ("upload_file", BUCKET, ".env", env, reference_env(tmp_path, VALID)),
        ("ledger", ORDER),
        ("handover", ORDER),
        ("start", TREE, (TRUSTEDZONE,)),
        ("confirmed",),
    ]
    artefacts = [call for cid in (CHALLENGE, CODE, INPUT)
                 for call in [("gateway", "probe", cid), ("gateway", "get", cid), ("kubo", "add", cid),
                              ("kubo", "pin/add", cid)]]
    assert network.calls == [("kubo", "pin/ls", TREE), ("kubo", "get", TREE), ("kubo", "pin/ls", COMPOSE),
                             ("kubo", "get", COMPOSE)] + artefacts
    assert [entry for entry in listing(base) if not entry[0].startswith("orders")] == sorted(
        tree_listing(TREE) + [(COMPOSE, "file", COMPOSE_TEXT.encode()), (CHALLENGE, "file", VALID),
                              (CODE, "file", CODE_BYTES), (INPUT, "file", INPUT_BYTES)])
    assert commands == []


# A UnixFS symbolic link as Kubo's gateway answers it, plainly and with a
# trailing '/': status 200, the media type inode/symlink and the link's
# target path as the body.
LINK_TARGET_TEXT = b"/tmp/m6-targets/f"
SYMLINK_TYPES = ["inode/symlink", "Inode/Symlink; charset=utf-8"]


def refused_text(field):
    return f"[Warn] Order refused by the node: its {field} names content the node refuses"


@pytest.mark.parametrize("content_type", SYMLINK_TYPES)
@pytest.mark.parametrize("cid, field", [(CHALLENGE, "challenge (metadata1 field 4)"), (CODE, "code (metadata2 field 1)"),
                                        (INPUT, "input (metadata3 field 1)")],
                         ids=["the challenge", "the code", "the input"])
def test_a_gateway_answer_of_a_symbolic_link_is_refused_and_its_order_closed_on_its_first_run(
        agent, monkeypatch, tmp_path, commands, cid, field, content_type):
    """The tree and the compose are reused from the cache; the artefacts
    before `cid` are files the gateway serves. The probe's answer carries
    the media type, so the gateway is asked nothing more for `cid`."""
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    answers = {CHALLENGE: ("file", VALID), CODE: ("file", CODE_BYTES), INPUT: ("file", INPUT_BYTES)}
    answers[cid] = ("file", LINK_TARGET_TEXT, content_type)
    network = Network(gateway=answers)
    node.storage = storage(base, network)
    (base / TREE).mkdir()
    (base / COMPOSE).write_bytes(COMPOSE_TEXT.encode())
    node.storage.cache.held = {TREE, COMPOSE}
    run(node)
    assert events == [("started", ORDER), ("_addResultToOrder", ORDER, refused_text(field)), ("send_transaction",),
                      ("dpreq_cache", DP_REQUEST)]
    assert node.process_order_data["process_order_retry_counter"] == 1
    assert [name for name in os.listdir(base) if cid in name] == []
    assert not node.storage.cache.contains(cid)
    assert [call for call in network.calls if call[2] == cid] == [("gateway", "probe", cid)]
    assert commands == []


@pytest.mark.parametrize("content_type", SYMLINK_TYPES)
def test_a_gateway_answer_of_a_symbolic_link_after_kubo_fails_is_refused_the_same_way(
        agent, monkeypatch, tmp_path, commands, content_type):
    """The compose, fetched by download(): Kubo does not pin it and its swarm
    pin fails, so download() falls back to the gateway."""
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    network = Network(gateway={COMPOSE: ("file", LINK_TARGET_TEXT, content_type)}, unpinned=[COMPOSE])
    s = storage(base, network)
    s._ensure_provider_path = lambda suspect=False: network.calls.append(("kubo", f"providers (suspect={suspect})",
                                                                          None))

    def pin_add_watched(cid, timeout, watch, interval=10, stall=None):
        network.calls.append(("kubo", "pin", cid))
        raise utils.PinAborted("no block fetched for 120 s")

    s.pin_add_watched = pin_add_watched
    node.storage = s
    (base / TREE).mkdir()
    s.cache.held = {TREE}
    run(node)
    assert events == [("started", ORDER), ("_addResultToOrder", ORDER, refused_text("compose (metadata1 field 3)")),
                      ("send_transaction",), ("dpreq_cache", DP_REQUEST)]
    assert network.calls == [("kubo", "pin/ls", COMPOSE), ("kubo", "providers (suspect=False)", None),
                             ("kubo", "pin", COMPOSE), ("kubo", "providers (suspect=True)", None),
                             ("gateway", "probe", COMPOSE)]
    assert [name for name in os.listdir(base) if COMPOSE in name] == []
    assert not s.cache.contains(COMPOSE)
    assert commands == []


def test_a_gateway_answer_of_a_symbolic_link_to_the_fetch_alone_is_refused_before_anything_is_written(
        tmp_path, commands):
    """The probe's answer carries no Content-Type; the fetch's answer is
    of inode/symlink, and is closed unread."""
    base = tmp_path / "base"
    base.mkdir()
    network = Network(gateway={CODE: ("file", LINK_TARGET_TEXT, "inode/symlink")})
    answer, answers = network.get, []

    def get(url, timeout=None, stream=False, **kwargs):
        response = answer(url, timeout, stream, **kwargs)
        if url.endswith("/"):
            response.headers.clear()
        answers.append(response)
        return response

    network.get = get
    s = storage(base, network)
    with pytest.raises(ArchiveRefused):
        s.download_artefact(CODE)
    assert listing(base) == []
    assert not s.cache.contains(CODE)
    assert network.calls == [("gateway", "probe", CODE), ("gateway", "get", CODE)]
    assert answers[1].closed and answers[1].raw.tell() == 0
    assert commands == []


@pytest.mark.parametrize("content_type", ["text/plain", "application/octet-stream", None],
                         ids=["text/plain", "application/octet-stream", "no content type"])
def test_a_gateway_answer_of_a_file_of_another_content_type_is_written_as_the_file(tmp_path, commands, content_type):
    base = tmp_path / "base"
    base.mkdir()
    network = Network(gateway={CODE: ("file", CODE_BYTES, content_type)})
    s = storage(base, network)
    s.download_artefact(CODE)
    assert listing(base) == [(CODE, "file", CODE_BYTES)]
    assert s.cache.contains(CODE)
    assert network.calls == [("gateway", "probe", CODE), ("gateway", "get", CODE), ("kubo", "add", CODE),
                             ("kubo", "pin/add", CODE)]
    assert commands == []


@pytest.mark.parametrize("kind", ["file", "dir"])
def test_a_cached_regular_file_or_directory_is_reused_without_a_fetch(tmp_path, commands, kind):
    base = tmp_path / "base"
    base.mkdir()
    if kind == "dir":
        (base / TREE).mkdir()
    else:
        (base / TREE).write_bytes(b"cached")
    network = Network()
    s = storage(base, network)
    s.cache.add(TREE)
    s.download(TREE)
    s.download_artefact(TREE)
    assert network.calls == []


def link_target(tmp_path, kind):
    """(target, its listing) of a link of `kind`: a file, a directory holding
    a file, or no entry."""
    target = tmp_path / "outside" / "target"
    target.parent.mkdir()
    if kind == "a file":
        target.write_bytes(b"the link's target")
    elif kind == "a directory":
        target.mkdir()
        (target / "inside").write_bytes(b"the link's target")
    return target, listing(tmp_path / "outside")


@pytest.mark.parametrize("cached", [True, False], ids=["cached", "not cached"])
@pytest.mark.parametrize("kind", ["a file", "a directory", "no entry"])
@pytest.mark.parametrize("fetch", ["download", "download_artefact"])
def test_a_link_at_a_cids_name_is_removed_as_itself_and_the_cid_fetched_again(
        tmp_path, commands, fetch, kind, cached):
    """The link points at `kind`; download() reads the CID from Kubo,
    download_artefact() from the gateway."""
    base = tmp_path / "base"
    base.mkdir()
    target, outside = link_target(tmp_path, kind)
    symlink_or_skip(base / CODE, target)
    network = Network(kubo={CODE: one_file(CODE, CODE_BYTES)}, gateway={CODE: ("file", CODE_BYTES)})
    s = storage(base, network)
    if cached:
        s.cache.add(CODE)
    getattr(s, fetch)(CODE)
    assert listing(base) == [(CODE, "file", CODE_BYTES)]
    assert listing(tmp_path / "outside") == outside
    assert network.calls == ([("kubo", "pin/ls", CODE), ("kubo", "get", CODE)] if fetch == "download" else
                             [("gateway", "probe", CODE), ("gateway", "get", CODE), ("kubo", "add", CODE),
                              ("kubo", "pin/add", CODE)])
    assert commands == []


def test_a_fifo_at_a_cids_name_is_removed_and_the_cid_fetched_again(tmp_path, commands):
    if not hasattr(os, "mkfifo"):
        pytest.skip("the platform makes no FIFO (os.mkfifo)")
    base = tmp_path / "base"
    base.mkdir()
    os.mkfifo(base / CODE)
    network = Network(kubo={CODE: one_file(CODE, CODE_BYTES)})
    s = storage(base, network)
    s.cache.add(CODE)
    s.download(CODE)
    assert listing(base) == [(CODE, "file", CODE_BYTES)]
    assert network.calls == [("kubo", "pin/ls", CODE), ("kubo", "get", CODE)]


def upgrade(monkeypatch, tmp_path, release):
    """(Storage, rooted, ran): a Storage whose _perform_ipfs_upgrade runs on
    stand-ins. Every path it names is taken under tmp_path/root by `rooted`
    (an absolute path P is root/P without its anchor); urlretrieve writes
    `release`; the commands it runs are recorded in `ran`, not run."""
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
    monkeypatch.setattr(utils, "run_subprocess", lambda args, logger, env=None: ran.append(list(args)))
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
    monkeypatch.setattr(utils, "urllib", SimpleNamespace(request=SimpleNamespace(
        urlretrieve=lambda url, filename: Path(rooted(filename)).write_bytes(release))))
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


GO_IPFS = "/home/vagrant/etny/node/go-ipfs"
# Where the upgrade writes the release archive and unpacks it.
RELEASE_FILES = ["/tmp/kubo_v0.43.1_linux-amd64.tar.gz", "/tmp/kubo_extract"]


@pytest.mark.parametrize("case", CASES)
def test_kubos_release_archive_with_a_member_of_another_type_is_refused(monkeypatch, tmp_path, case):
    """The upgrade stops the daemon, empties go-ipfs and fetches the archive
    before it is judged; refused, the archive and the extraction directory
    are removed and the daemon is not started."""
    target = tmp_path / "t"
    target.write_bytes(b"the link's target")
    s, rooted, ran = upgrade(monkeypatch, tmp_path, refused(case, "kubo", target, gz=True))
    root = Path(rooted("/"))
    before = listing(root)
    with pytest.raises(ArchiveRefused):
        s._perform_ipfs_upgrade()
    go_ipfs = Path(rooted(GO_IPFS))
    made = {(Path(os.path.relpath(path, root)).as_posix(), "dir", None) for path in [go_ipfs, *go_ipfs.parents]
            if root in path.parents}
    assert set(listing(root)) == set(before) | made
    assert not any(os.path.lexists(rooted(path)) for path in RELEASE_FILES)
    assert all(kind != "other" for _, kind, _ in listing(tmp_path))
    assert target.read_bytes() == b"the link's target"
    assert ran == [["systemctl", "stop", "ipfs"]]


def test_kubos_release_archive_of_regular_files_is_unpacked_into_go_ipfs(monkeypatch, tmp_path):
    release = archive([member("kubo", "dir"), member("kubo/ipfs", "file", b"the binary"),
                       member("kubo/install.sh", "file", b"#!/bin/sh\n")], gz=True)
    s, rooted, ran = upgrade(monkeypatch, tmp_path, release)
    s._perform_ipfs_upgrade()
    assert listing(rooted(GO_IPFS)) == [("install.sh", "file", b"#!/bin/sh\n"), ("ipfs", "file", b"the binary")]
    assert not any(os.path.lexists(rooted(path)) for path in RELEASE_FILES)
    assert ran == [["systemctl", "stop", "ipfs"], ["systemctl", "start", "ipfs"]]
