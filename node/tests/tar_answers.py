"""Archives built in memory as IPFS's answers for utils.unpack_archive, and
the place they are unpacked to: a destination under a temporary directory,
with a sentinel file beside it that no case may change. Test code, imported
by the unpack tests."""
import io
import logging
import os
import tarfile

import utils
from utils import Storage

CID = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
SENTINEL = b"the sentinel beside the destination"
LOGGER = logging.getLogger("unpack")


def unpack(answer, destination, kind=utils.DIRECTORY_KIND):
    """utils.unpack_archive of the answer `answer` (a BytesIO) for CID to
    `destination`, read in chunks of 64 KiB, the caller expecting a `kind`,
    logging on LOGGER."""
    return utils.unpack_archive(iter(lambda: answer.read(1 << 16), b""), CID, str(destination), kind, LOGGER)


def archive(*members, tar_format=tarfile.PAX_FORMAT):
    """A tar archive of `members`, each (name, kind, value): a 'file' of the
    bytes `value`, a 'dir', a 'symlink' or 'hardlink' to `value`, a 'device'
    or a 'fifo'. A name holding NUL is written as a pax path record, which
    carries it whole. A readable BytesIO at its start."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tar_format) as tar:
        for name, kind, value in members:
            info = tarfile.TarInfo(name)
            if "\0" in name:
                info.pax_headers = {"path": name}
            info.mode = 0o4777 if kind == "file" else 0o777
            if kind == "file":
                info.size = len(value)
                tar.addfile(info, io.BytesIO(value))
                continue
            info.type = {"dir": tarfile.DIRTYPE, "symlink": tarfile.SYMTYPE, "hardlink": tarfile.LNKTYPE,
                         "device": tarfile.CHRTYPE, "fifo": tarfile.FIFOTYPE}[kind]
            if kind in ("symlink", "hardlink"):
                info.linkname = value
            tar.addfile(info)
    buffer.seek(0)
    return buffer


def place(tmp_path):
    """(destination, sentinel, outside): the destination tmp_path/base/<CID>,
    the sentinel file beside it, and the directory tmp_path/outside a link
    names."""
    base = tmp_path / "base"
    base.mkdir()
    sentinel = base / "sentinel"
    sentinel.write_bytes(SENTINEL)
    outside = tmp_path / "outside"
    outside.mkdir()
    return base / CID, sentinel, outside


def contents(path):
    """{relative path: bytes of a file, None for a directory} under `path`."""
    found = {}
    for directory, dirs, files in os.walk(path):
        for name in dirs:
            found[os.path.relpath(os.path.join(directory, name), path).replace(os.sep, "/")] = None
        for name in files:
            full = os.path.join(directory, name)
            with open(full, "rb") as fh:
                found[os.path.relpath(full, path).replace(os.sep, "/")] = fh.read()
    return found


class Response:
    """A streamed HTTP answer whose body is `body`."""

    def __init__(self, body, headers=None):
        self.raw = io.BytesIO(body)
        self.raw.decode_content = False
        self.status_code = 200
        self.headers = dict(headers or {})

    def iter_content(self, chunk_size):
        return iter(lambda: self.raw.read(chunk_size), b"")

    def raise_for_status(self):
        pass

    def close(self):
        pass


LINKED = [(CID, "dir", None), (f"{CID}/a", "symlink", "OUTSIDE"), (f"{CID}/a", "dir", None),
          (f"{CID}/a/f.txt", "file", b"f.txt below the link's name\n")]


def linked(outside):
    """The bytes of an archive that holds a link to `outside` and a directory
    of the link's name holding a file."""
    members = [(name, kind, str(outside) if value == "OUTSIDE" else value) for name, kind, value in LINKED]
    return archive(*members).getvalue()


def answering_storage(base, plain=None, gateway=None):
    """(Storage on `base`, calls): its connected Kubo pins every CID and
    answers `get` with the body `plain`, or with the error status a
    UnixFS Metadata root over a directory gets when `plain` is None; its
    gateway answers ?format=tar with `gateway`. Restarts of the IPFS
    service, drains of the pending pins, garbage collections, adds, pins and
    gateway asks are appended to calls."""
    calls = []
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.target = str(base)
    s.gateway = "https://gw.example"
    s.connected = True
    s.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"

    class Cache:
        def contains(self, cid):
            return False

        def add(self, cid):
            calls.append("cache.add")

    def api_call(command, params=None, stream=False, **kwargs):
        if plain is None:
            raise Exception("IPFS API error: get 500 - this dag node is a directory")
        return Response(plain)

    def http_request(method, url, **kwargs):
        calls.append(f"gateway {url.rsplit('/', 1)[-1]}")
        return Response(gateway)

    s.cache = Cache()
    s._api_call = api_call
    s._http_request_with_retry = http_request
    s.pin_state = lambda cid: True
    s.restart_ipfs_service = lambda: calls.append("restart")
    s.drain_pending_pins = lambda: calls.append("drain")
    s.collect_garbage = lambda: calls.append("collect")
    s.add_path = lambda path: calls.append("add_path")
    s.pin_add = lambda cid, timeout=None: calls.append("pin_add")
    return s, calls


def named_tree(destination):
    """The tree `destination` as this agent extracted it: its directory, and
    its name in the file of extracted trees beside it."""
    (destination / "docker").mkdir(parents=True)
    (destination / "docker" / "blob").write_bytes(b"extracted before")
    utils.record_extracted_image_tree(str(destination.parent), destination.name)


def assert_nothing_left(destination, sentinel, outside, before):
    """The destination absent, the sentinel unchanged (its bytes and its
    modification time `before`), no other entry beside it, and nothing in
    the directory a link names."""
    assert not os.path.lexists(destination)
    assert sorted(os.listdir(destination.parent)) == ["sentinel"]
    assert sentinel.read_bytes() == SENTINEL and os.stat(sentinel).st_mtime_ns == before
    assert os.listdir(outside) == []
