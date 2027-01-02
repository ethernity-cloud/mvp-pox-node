"""The shared fixtures of pox-smart-contract-litvm spec/ the agent is held to,
at SPEC_COMMIT (tests/litvm_spec.py; spec/README.md "Pinning a copy"):
spec/MANIFEST.sha256 at that commit names each of them in bytewise name
order, each file hashes to its line there, and spec/README.md at that commit
lists exactly them for mvp-pox-node (the names in backquotes of its row that
end in .json or .md); where neither a local copy nor a checkout holds the
commit those tests skip (the README's without a checkout holding it). The
local copies are ignored by git and none is tracked."""
import re
import subprocess

import pytest

from litvm_spec import (COPY_DIR, MANIFEST, REPO, SPEC_COMMIT, copy_path, litvm_checkout, not_held, shown_at,
                        spec_bytes, spec_manifest)

SPEC_FILES = [
    "matching-rank.json", "ranking.json", "claim-stands.json", "matching.md", "result-fields.json",
    "metadata-keys.md", "broker-interface-id.json", "capability-record.json", "farm-invite.json", "result-v5.json",
    "session-commits.json", "bench-record.json", "time-statement.json", "abi-selectors.json",
    "reserved-prefixes.json", "words.json", "records.json", "ledger.json", "image-terms.json", "output-seal.json",
    "agent-objects.json", "session-rows.json", "contract-blocks.json", "challenge-line.json", "record-request.json",
    "approvals.json", "gas-table.json", "verdict-word.json", "suite2-envelope.json", "challenge-blob.json",
]
# A name in backquotes that ends in .json or .md.
LISTED = re.compile(r"`([^`\s]+\.(?:json|md))`")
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


def test_the_readme_lists_these_files_for_this_repository():
    checkout = litvm_checkout()
    readme = None if checkout is None else shown_at(checkout, "spec/README.md")
    if readme is None:
        pytest.skip(not_held())
    rows = [line for line in readme.decode("utf-8").splitlines() if line.startswith("| mvp-pox-node |")]
    assert len(rows) == 1
    listed = LISTED.findall(rows[0].split("|", 2)[2])
    assert len(listed) == len(set(listed))
    assert sorted(listed) == sorted(SPEC_FILES)


def test_git_ignores_the_local_copy_of_every_spec_file_and_of_the_manifest():
    for name in [MANIFEST] + SPEC_FILES:
        path = copy_path(name).relative_to(REPO).as_posix()
        assert git("check-ignore", "-q", "--no-index", path).returncode == 0, f"{path} is not ignored"


def test_git_tracks_no_file_in_the_directory_of_the_local_copies_but_the_repositorys_own():
    listed = git("ls-files", "--", COPY_DIR.relative_to(REPO).as_posix())
    assert listed.returncode == 0
    assert [f for f in listed.stdout.splitlines() if f not in OWN_FILES] == []
