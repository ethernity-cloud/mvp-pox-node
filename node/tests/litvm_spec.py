"""The specification of pox-smart-contract-litvm the tests read: spec/<file>
at SPEC_COMMIT. A file is read from its local copy (copy_path: node/tests/spec,
the matching files in node/tests/spec/matching), else with `git show
<commit>:spec/<file>` from a checkout of that repository
(POX_SMART_CONTRACT_LITVM, else the first pox-smart-contract-litvm beside this
repository or beside a directory above it), never from a checkout's working
tree, and then written to its local copy. A file is held to its line of
spec/MANIFEST.sha256 at the same commit, read the same way; a file that does
not hash to its line raises ValueError. Where neither a local copy nor a
checkout holds the commit, the tests that read the file skip, naming the
commit and POX_SMART_CONTRACT_LITVM. The local copies are ignored by git
(.gitignore) and never committed."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

LITVM_ENV = "POX_SMART_CONTRACT_LITVM"
# The commit of pox-smart-contract-litvm whose spec/ files the tests read.
SPEC_COMMIT = "8c985f84"
MANIFEST = "MANIFEST.sha256"
REPO = Path(__file__).resolve().parents[2]
# The directory of the local copies of SPEC_COMMIT's spec/ files, and the
# files of the matching rules held in its subdirectory matching.
COPY_DIR = Path(__file__).resolve().parent / "spec"
MATCHING_FILES = ("matching-rank.json", "ranking.json", "matching.md", "result-fields.json")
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


def copy_path(name):
    """The path of the local copy of spec/<name> at SPEC_COMMIT."""
    return COPY_DIR / "matching" / name if name in MATCHING_FILES else COPY_DIR / name


def _found(name, commit):
    """spec/<name> at `commit` as (bytes, path, local): its local copy, else
    the checkout's; None where neither holds it."""
    path = copy_path(name)
    if path.is_file():
        return path.read_bytes(), path, True
    checkout = litvm_checkout()
    data = None if checkout is None else shown_at(checkout, f"spec/{name}", commit)
    return None if data is None else (data, path, False)


def _keep(found):
    """Writes the bytes the checkout answered to their local copy."""
    data, path, local = found
    if not local:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


_manifests = {}


def spec_manifest(commit=SPEC_COMMIT):
    """The entries {name: sha256} of spec/MANIFEST.sha256 at `commit`, its
    local copy else the checkout's (then written to the local copy); None
    where neither holds it. The manifest is sha256sum text: LF lines, the last
    one ended, each '<sha256>  <name>'."""
    if commit not in _manifests:
        found = _found(MANIFEST, commit)
        entries = None
        if found is not None:
            data = found[0]
            if b"\r" in data or not data.endswith(b"\n"):
                raise ValueError(f"spec/{MANIFEST} at {commit} is not LF-terminated lines")
            entries = {}
            for line in data.decode("ascii").rstrip("\n").split("\n"):
                m = LINE.match(line)
                if not m:
                    raise ValueError(f"a line of spec/{MANIFEST} at {commit} is not '<sha256>  <name>': {line!r}")
                entries[m.group(2)] = m.group(1)
            _keep(found)
        _manifests[commit] = entries
    return _manifests[commit]


_loaded = {}


def spec_bytes(name, commit=SPEC_COMMIT):
    """The bytes of spec/<name> at `commit`, its local copy else the
    checkout's (then written to the local copy), held to its line of
    spec/MANIFEST.sha256 at that commit; None where neither holds it. Bytes
    that do not hash to their line raise ValueError."""
    key = (commit, name)
    if key not in _loaded:
        found = _found(name, commit)
        if found is not None:
            entries = spec_manifest(commit)
            if entries is None or hashlib.sha256(found[0]).hexdigest() != entries.get(name):
                where = found[1] if found[2] else f"spec/{name}"
                raise ValueError(f"{where} does not hash to its line of spec/{MANIFEST} at {commit}")
            _keep(found)
        _loaded[key] = None if found is None else found[0]
    return _loaded[key]


def not_held(commit=SPEC_COMMIT):
    """The skip reason of a test that reads spec/ at `commit` where neither a
    local copy nor a checkout holds it."""
    return f"no local copy and no pox-smart-contract-litvm checkout holding {commit} (set {LITVM_ENV})"


def spec_text(name, commit=SPEC_COMMIT):
    """The text of spec/<name> at `commit`; the calling test skips where
    neither a local copy nor a checkout holds the commit."""
    data = spec_bytes(name, commit)
    if data is None:
        pytest.skip(not_held(commit))
    return data.decode("utf-8")


def spec_json(name, commit=SPEC_COMMIT):
    """The parsed spec/<name> at `commit`; the calling test skips where
    neither a local copy nor a checkout holds the commit."""
    return json.loads(spec_text(name, commit))


def module_specs(*names, commit=SPEC_COMMIT):
    """The parsed spec/<name> of each name at `commit`, one value for one
    name; where neither a local copy nor a checkout holds the commit the
    calling test module skips."""
    data = [spec_bytes(name, commit) for name in names]
    if any(item is None for item in data):
        pytest.skip(not_held(commit), allow_module_level=True)
    values = [json.loads(item.decode("utf-8")) for item in data]
    return values[0] if len(values) == 1 else values
