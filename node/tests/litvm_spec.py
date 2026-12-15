"""The specification of pox-smart-contract-litvm the tests read: spec/<file>
at SPEC_COMMIT, read with `git show <commit>:spec/<file>` from a checkout of
that repository (POX_SMART_CONTRACT_LITVM, else the first
pox-smart-contract-litvm beside this repository or beside a directory above
it), never from a checkout's working tree. A file read at a commit is held to
its line of spec/MANIFEST.sha256 at the same commit. Where no checkout holds
the commit, the tests that read the file skip, naming the commit and
POX_SMART_CONTRACT_LITVM."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

LITVM_ENV = "POX_SMART_CONTRACT_LITVM"
# The commit of pox-smart-contract-litvm whose spec/ files the tests read.
SPEC_COMMIT = "4ec996e6"
MANIFEST = "MANIFEST.sha256"
REPO = Path(__file__).resolve().parents[2]
LINE = re.compile(r"^([0-9a-f]{64})  (\S+)$")


def litvm_checkout():
    """POX_SMART_CONTRACT_LITVM, else the first pox-smart-contract-litvm
    beside this repository or beside a directory above it; None when none
    holds a .git."""
    candidates = [Path(os.environ[LITVM_ENV]).resolve()] if os.environ.get(LITVM_ENV) else []
    candidates += [base.parent / "pox-smart-contract-litvm" for base in [REPO] + list(REPO.parents)]
    return next((c for c in candidates if (c / ".git").exists()), None)


def shown_at(checkout, path, commit=SPEC_COMMIT):
    """The bytes of `git show <commit>:<path>` in `checkout`; None when the
    checkout holds no such object."""
    shown = subprocess.run(["git", "-C", str(checkout), "show", f"{commit}:{path}"], capture_output=True)
    return shown.stdout if shown.returncode == 0 else None


def manifest_at(checkout, commit=SPEC_COMMIT):
    """The entries {name: sha256} of spec/MANIFEST.sha256 at `commit` in
    `checkout`, or None when the checkout holds no such object. The manifest
    is sha256sum text: LF lines, the last one ended, each '<sha256>  <name>'."""
    data = shown_at(checkout, f"spec/{MANIFEST}", commit)
    if data is None:
        return None
    if b"\r" in data or not data.endswith(b"\n"):
        raise ValueError(f"spec/{MANIFEST} at {commit} is not LF-terminated lines")
    entries = {}
    for line in data.decode("ascii").rstrip("\n").split("\n"):
        m = LINE.match(line)
        if not m:
            raise ValueError(f"a line of spec/{MANIFEST} at {commit} is not '<sha256>  <name>': {line!r}")
        entries[m.group(2)] = m.group(1)
    return entries


_loaded = {}


def spec_bytes(name, commit=SPEC_COMMIT):
    """The bytes of spec/<name> at `commit`, held to its line of
    spec/MANIFEST.sha256 at that commit; None where no checkout holds the
    commit. Bytes that do not hash to their line raise ValueError."""
    key = (commit, name)
    if key not in _loaded:
        checkout = litvm_checkout()
        data = None if checkout is None else shown_at(checkout, f"spec/{name}", commit)
        if data is not None:
            entries = manifest_at(checkout, commit)
            if entries is None or hashlib.sha256(data).hexdigest() != entries.get(name):
                raise ValueError(f"spec/{name} at {commit} does not hash to its line of spec/{MANIFEST} at {commit}")
        _loaded[key] = data
    return _loaded[key]


def not_held(commit=SPEC_COMMIT):
    """The skip reason of a test that reads spec/ at `commit` where no
    checkout holds the commit."""
    return f"no pox-smart-contract-litvm checkout holding {commit} (set {LITVM_ENV})"


def spec_text(name, commit=SPEC_COMMIT):
    """The text of spec/<name> at `commit`; the calling test skips where no
    checkout holds the commit."""
    data = spec_bytes(name, commit)
    if data is None:
        pytest.skip(not_held(commit))
    return data.decode("utf-8")


def spec_json(name, commit=SPEC_COMMIT):
    """The parsed spec/<name> at `commit`; the calling test skips where no
    checkout holds the commit."""
    return json.loads(spec_text(name, commit))


def module_specs(*names, commit=SPEC_COMMIT):
    """The parsed spec/<name> of each name at `commit`, one value for one
    name; where no checkout holds the commit the calling test module skips."""
    data = [spec_bytes(name, commit) for name in names]
    if any(item is None for item in data):
        pytest.skip(not_held(commit), allow_module_level=True)
    values = [json.loads(item.decode("utf-8")) for item in data]
    return values[0] if len(values) == 1 else values
