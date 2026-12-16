"""What a fetch wrote is on disk before it is renamed in: utils.unpack_archive
syncs (os.fsync) every file it writes before it closes it and, on POSIX,
every directory it made once every member is written, before the result's
rename; the file of a file's archive, Kubo's or the gateway's, is synced
before its rename. Stand-ins for os.open, os.fsync, os.rename and
os.replace record the order of the calls. On Windows no directory is opened as a file, so the run there shows
the files' syncs alone; the directories' syncs are shown by a POSIX run."""
import io
import os

import pytest

import utils
from tar_answers import CID, LOGGER, archive, place

TREE = [(CID, "dir", None), (f"{CID}/docker", "dir", None), (f"{CID}/docker/registry", "dir", None),
        (f"{CID}/docker/registry/blob", "file", b"layer"), (f"{CID}/manifest", "file", b"{}"),
        (f"{CID}/named", "dir", None), (f"{CID}/named/file", "file", b"x")]


@pytest.fixture
def calls(monkeypatch):
    """The calls of os.fsync, os.rename and os.replace in order, each
    ('fsync', path the descriptor was opened on) or (name, source,
    target)."""
    recorded, opened = [], {}
    os_open, os_fsync, os_rename, os_replace = os.open, os.fsync, os.rename, os.replace

    def recording_open(path, flags, mode=0o777, *args, **kwargs):
        descriptor = os_open(path, flags, mode, *args, **kwargs)
        opened[descriptor] = os.fspath(path)
        return descriptor

    def recording_fsync(descriptor):
        recorded.append(("fsync", opened.get(descriptor)))
        return os_fsync(descriptor)

    def recording(name, call):
        def record(source, target, *args, **kwargs):
            recorded.append((name, os.fspath(source), os.fspath(target)))
            return call(source, target, *args, **kwargs)
        return record

    monkeypatch.setattr(utils.os, "open", recording_open)
    monkeypatch.setattr(utils.os, "fsync", recording_fsync)
    monkeypatch.setattr(utils.os, "rename", recording("rename", os_rename))
    monkeypatch.setattr(utils.os, "replace", recording("replace", os_replace))
    return recorded


def test_every_file_and_directory_an_unpack_writes_is_synced_before_the_rename(tmp_path, calls):
    destination, sentinel, outside = place(tmp_path)
    utils.unpack_archive([archive(*TREE).getvalue()], CID, str(destination), utils.DIRECTORY_KIND, LOGGER)
    renames = [index for index, call in enumerate(calls) if call[0] in ("rename", "replace")]
    assert len(renames) == 1 and calls[renames[0]][2] == str(destination)
    result = calls[renames[0]][1]
    assert os.path.basename(result) == utils.STAGED_RESULT
    synced = [call[1] for call in calls[:renames[0]] if call[0] == "fsync"]
    files = [os.path.join(result, *name.split("/")) for name in ("docker/registry/blob", "manifest", "named/file")]
    assert [path for path in synced if path in files] == files
    directories = [result] + [os.path.join(result, *name.split("/"))
                              for name in ("docker", "docker/registry", "named")]
    if os.name == "posix":
        assert sorted(path for path in synced if path not in files) == sorted(directories)
    else:
        assert [path for path in synced if path not in files] == []
    assert not [call for call in calls[renames[0] + 1:] if call[0] == "fsync"]


def test_the_file_of_a_files_archive_is_synced_before_its_rename(tmp_path, calls):
    destination, sentinel, outside = place(tmp_path)
    utils.unpack_archive([archive((CID, "file", b"compose text")).getvalue()], CID, str(destination),
                         utils.FILE_KIND, LOGGER)
    assert [call[0] for call in calls] == ["fsync", "rename"]
    assert calls[0][1] == calls[1][1] and os.path.basename(calls[0][1]) == utils.STAGED_RESULT
    assert destination.read_bytes() == b"compose text"
