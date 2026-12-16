"""What the agent adds to Kubo is streamed from disk: Storage.add_path hands
`add` a utils.AddBody, which reads one file at a time in blocks of at most
ADD_READ_BYTES, and the bytes it sends are those requests builds for the
same files with the same boundary (requests' own body, its boundary fixed
through urllib3.filepost.choose_boundary). With a file of 8 MiB the memory
the reading holds stays under a bound, and no more than one file of a tree
is open at a time. The same on Windows and on POSIX; the names of a tree's
files hold os.sep below its directory, as os.walk and os.path.relpath give
them on each."""
import logging
import os
import tracemalloc

import pytest
import requests
import urllib3.filepost

import utils
from utils import AddBody, Storage

BOUNDARY = "0123456789abcdef0123456789abcdef"


def requests_body(files, monkeypatch):
    """The body requests builds for `files`, its argument files=, with the
    boundary BOUNDARY."""
    monkeypatch.setattr(urllib3.filepost, "choose_boundary", lambda: BOUNDARY)
    try:
        return requests.Request("POST", "http://127.0.0.1:5001/api/v0/add", files=files).prepare().body
    finally:
        for value in (files.values() if isinstance(files, dict) else (value for _, value in files)):
            value[1].close()


def read_through(body, size=8192):
    """The bytes of `body`, read as http.client reads a body: read(size)
    until it gives none."""
    parts = []
    for block in iter(lambda: body.read(size), b""):
        parts.append(block)
    return b"".join(parts)


def adding_storage():
    """(Storage, sent): a connected Storage whose `add` call records what it
    is given in `sent` and answers one Hash."""
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("add-body")
    s.connected = True
    sent = {}

    def api_call(command, params=None, data=None, headers=None, files=None, **kwargs):
        sent.update(command=command, params=params, headers=headers, files=files,
                    body=read_through(data) if data is not None else None, length=len(data) if data else None)
        return '{"Name":"x","Hash":"bafkreihash"}\n'

    s._api_call = api_call
    return s, sent


def a_tree(tmp_path):
    """A directory tmp_path/<tree> of files below directories, and [(name,
    path)] of its files in os.walk's order, named as add_path names them."""
    tree = tmp_path / "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
    for relative, data in (("manifest", b"{}"), ("docker/registry/blob", b"layer bytes" * 1000),
                           ("docker/registry/link", b"sha256:" + b"0" * 64), ("docker/empty", b""),
                           ("a name with spaces and é", b"q")):
        path = tree.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    files = []
    for root, _, names in os.walk(tree):
        for name in names:
            full = os.path.join(root, name)
            files.append((f"{tree.name}/{os.path.relpath(full, tree)}", full))
    return tree, files


def test_the_streamed_body_of_a_file_is_the_body_requests_builds(tmp_path, monkeypatch):
    path = tmp_path / "bafkreichallenge"
    path.write_bytes(b"the sealed challenge\r\n--not a boundary--\r\n")
    monkeypatch.setattr(utils, "choose_boundary", lambda: BOUNDARY)
    s, sent = adding_storage()
    assert s.add_path(str(path)) == "bafkreihash"
    expected = requests_body({"file": (path.name, open(path, "rb"))}, monkeypatch)
    assert sent["body"] == expected and sent["length"] == len(expected)
    assert sent["headers"] == {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
    assert sent["command"] == "add" and sent["params"] == {"pin": "false"} and sent["files"] is None


def test_the_streamed_body_of_a_tree_is_the_body_requests_builds(tmp_path, monkeypatch):
    tree, files = a_tree(tmp_path)
    monkeypatch.setattr(utils, "choose_boundary", lambda: BOUNDARY)
    s, sent = adding_storage()
    s.add_path(str(tree))
    expected = requests_body([("file", (name, open(path, "rb"))) for name, path in files], monkeypatch)
    assert sent["body"] == expected and sent["length"] == len(expected)


def test_requests_sends_the_streamed_body_with_its_length_and_the_headers_it_sends_for_files(tmp_path, monkeypatch):
    tree, files = a_tree(tmp_path)
    body = AddBody([(name, path, os.path.getsize(path)) for name, path in files], BOUNDARY)
    monkeypatch.setattr(urllib3.filepost, "choose_boundary", lambda: BOUNDARY)
    url = "http://127.0.0.1:5001/api/v0/add"
    streamed = requests.Request("POST", url, data=body,
                                headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}).prepare()
    opened = [("file", (name, open(path, "rb"))) for name, path in files]
    try:
        built = requests.Request("POST", url, files=opened).prepare()
    finally:
        for _, (_, fh) in opened:
            fh.close()
    # The body requests sends is the stream itself, read by the connection.
    assert streamed.body is body and "Transfer-Encoding" not in streamed.headers
    assert {name: streamed.headers[name] for name in ("Content-Type", "Content-Length")} == {
        name: built.headers[name] for name in ("Content-Type", "Content-Length")}
    assert read_through(body) == built.body


def test_a_directory_without_files_is_added_with_no_body(tmp_path):
    (tmp_path / "empty" / "below").mkdir(parents=True)
    s, sent = adding_storage()
    s.add_path(str(tmp_path / "empty"))
    assert sent["body"] is None and sent["headers"] is None and sent["files"] is None


def test_the_memory_the_body_of_a_large_file_holds_stays_under_a_bound(tmp_path):
    path = tmp_path / "bafkreiinput"
    with open(path, "wb") as fh:
        for _ in range(8):
            fh.write(os.urandom(1 << 20))
    body = AddBody([(path.name, str(path), os.path.getsize(path))], BOUNDARY)
    tracemalloc.start()
    try:
        total = 0
        for block in iter(lambda: body.read(8192), b""):
            total += len(block)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert total == len(body) > 8 << 20
    # The block being sent and the next one read, of ADD_READ_BYTES each,
    # whatever the file's size; requests' own body holds the file twice (its
    # bytes, then the body built of them).
    assert peak < 2 * utils.ADD_READ_BYTES + (1 << 20)


def test_no_more_than_one_file_of_a_tree_is_open_at_a_time(tmp_path, monkeypatch):
    tree, files = a_tree(tmp_path)
    state = {"open": 0, "most": 0, "opened": 0, "closed": 0}
    real_open = open

    class Counted:
        def __init__(self, path, mode):
            self.file = real_open(path, mode)
            state["open"] += 1
            state["opened"] += 1
            state["most"] = max(state["most"], state["open"])

        def read(self, size):
            return self.file.read(size)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.file.close()
            state["open"] -= 1
            state["closed"] += 1

    monkeypatch.setattr(utils, "open", Counted, raising=False)
    s, sent = adding_storage()
    s.add_path(str(tree))
    assert state == {"open": 0, "most": 1, "opened": len(files), "closed": len(files)}


def test_a_file_that_ends_before_its_size_fails_the_add(tmp_path):
    path = tmp_path / "bafkreishort"
    path.write_bytes(b"short")
    body = AddBody([(path.name, str(path), 10)], BOUNDARY)
    with pytest.raises(OSError, match="ended before its 10 bytes were read"):
        read_through(body)
