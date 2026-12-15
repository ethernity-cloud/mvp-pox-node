"""The shared fixtures of pox-smart-contract-litvm/spec/ the agent is held to
(PHASE-E-PLAN.md section 11), at SPEC_COMMIT (tests/litvm_spec.py):
spec/MANIFEST.sha256 at that commit names each of them in bytewise name
order, and each file hashes to its line there; where neither a local copy nor
a checkout holds the commit those tests skip. The local copies are ignored by
git and none is tracked."""
import subprocess

import pytest

from litvm_spec import COPY_DIR, MANIFEST, REPO, SPEC_COMMIT, copy_path, not_held, spec_bytes, spec_manifest

SPEC_FILES = [
    "capability-record.json",
    "metadata-keys.md",
    "session-commits.json",
    "session-fence.json",
    "result-v5.json",
    "farm-invite.json",
    "broker-interface-id.json",
]
# The repository's own file in the directory of the local copies.
OWN_FILES = ["node/tests/spec/.gitattributes"]


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=False)


@pytest.fixture
def entries():
    found = spec_manifest()
    if found is None:
        pytest.skip(not_held())
    return found


def test_the_manifest_names_every_spec_file_in_bytewise_order(entries):
    names = list(entries)
    assert names == sorted(names, key=lambda n: n.encode())
    for name in SPEC_FILES:
        assert name in entries, f"{name} is not in spec/{MANIFEST} at {SPEC_COMMIT}"


@pytest.mark.parametrize("name", SPEC_FILES)
def test_each_spec_file_hashes_to_its_manifest_line(entries, name):
    assert spec_bytes(name) is not None, f"spec/{name} is not readable at {SPEC_COMMIT}"


def test_git_ignores_the_local_copy_of_every_spec_file_and_of_the_manifest():
    for name in [MANIFEST] + SPEC_FILES:
        path = copy_path(name).relative_to(REPO).as_posix()
        assert git("check-ignore", "-q", "--no-index", path).returncode == 0, f"{path} is not ignored"


def test_git_tracks_no_file_in_the_directory_of_the_local_copies_but_the_repositorys_own():
    listed = git("ls-files", "--", COPY_DIR.relative_to(REPO).as_posix())
    assert listed.returncode == 0
    assert [f for f in listed.stdout.splitlines() if f not in OWN_FILES] == []
