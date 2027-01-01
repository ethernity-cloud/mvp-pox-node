"""The os module of a host as the agent's module store_access reads it: the
files stand for real in pytest's temporary folder, their owners and modes
beside them, since the machine the tests run on may keep neither."""
import errno
import os
import stat
from types import SimpleNamespace


class HostOs:
    """os for an agent of `uid`: each name this class does not hold is the
    real module's. `owners` {path: uid}, the agent's own for a path it does
    not name; `modes` {path: mode}, held to `umask` at a making alone;
    `calls`, (name, the path's last part, the mode or the name moved to) of
    each call that changes something; `failing` {(name, the path's last
    part): an errno} of calls that fail in place of their work; `watch`, run
    after each call that changes something. An agent of a uid other than 0
    changes what stands in its own directories alone and lists those and the
    ones of a mode that lets it."""

    def __init__(self, uid=0, umask=0o022):
        self.uid, self.umask = uid, umask
        self.owners, self.modes, self.calls, self.failing = {}, {}, [], {}
        self.watch = lambda: None

    def __getattr__(self, name):
        return getattr(os, name)

    def geteuid(self):
        return self.uid

    def owner(self, path):
        return self.owners.get(path, self.uid)

    def may(self, allowed, number=errno.EACCES):
        if self.uid != 0 and not allowed:
            raise PermissionError(number, os.strerror(number))

    def called(self, name, path, detail=None):
        last = os.path.basename(path)
        self.calls.append((name, last, detail))
        if (name, last) in self.failing:
            number = self.failing[name, last]
            raise OSError(number, os.strerror(number))

    def changed(self, path, owner=None, mode=None):
        for held, value in ((self.owners, owner), (self.modes, mode)):
            held.pop(path, None)
            if value is not None:
                held[path] = value
        self.watch()

    def stand(self, path, owner, mode, directory=True):
        """Makes `path` of `owner` and `mode`, past the agent's hands."""
        os.makedirs(path if directory else os.path.dirname(path), exist_ok=True)
        if not directory:
            with open(path, "w", encoding="utf-8") as file:
                file.write("a file of another")
        self.owners[path], self.modes[path] = owner, mode

    def mkdir(self, path, mode=0o777):
        self.called("mkdir", path, mode)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.lexists(path):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST))
        self.may(self.owner(os.path.dirname(path)) == self.uid)
        os.mkdir(path)
        self.changed(path, self.uid, mode & ~self.umask)

    def chmod(self, path, mode):
        self.called("chmod", path, mode)
        self.may(self.owner(path) == self.uid, errno.EPERM)
        self.modes[path] = mode
        self.watch()

    def lstat(self, path):
        held = os.lstat(path)
        kind = stat.S_IFMT(held.st_mode)
        return SimpleNamespace(st_mode=kind | self.modes.get(path, 0o755 if kind == stat.S_IFDIR else 0o644),
                               st_uid=self.owner(path))

    def listdir(self, path):
        self.may(self.owner(path) == self.uid or self.modes.get(path, 0o755) & 0o005 == 0o005)
        return os.listdir(path)

    def open(self, path, flags, mode=0o777):
        self.called("open", path, mode)
        self.may(self.owner(os.path.dirname(path)) == self.uid)
        descriptor = os.open(path, flags, 0o600)
        self.changed(path, self.uid, mode & ~self.umask)
        return descriptor

    def fsync(self, descriptor):
        self.calls.append(("fsync", "", None))
        os.fsync(descriptor)

    def unlink(self, path):
        os.lstat(path)
        self.called("unlink", path)
        self.may(self.owner(os.path.dirname(path)) == self.uid)
        os.unlink(path)
        self.changed(path)

    def rmdir(self, path):
        self.called("rmdir", path)
        self.may(self.owner(os.path.dirname(path)) == self.uid)
        os.rmdir(path)
        self.changed(path)

    def replace(self, path, to):
        self.called("replace", path, os.path.basename(to))
        self.may(self.owner(os.path.dirname(path)) == self.uid == self.owner(os.path.dirname(to)))
        os.replace(path, to)
        owner, mode = self.owners.get(path), self.modes.get(path)
        self.changed(path)
        self.changed(to, owner, mode)
