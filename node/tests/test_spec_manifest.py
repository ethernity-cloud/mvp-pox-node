"""The shared fixtures of pox-smart-contract-litvm spec/ the agent is held to,
at SPEC_COMMIT (tests/litvm_spec.py; spec/README.md "Pinning a copy"):
spec/MANIFEST.sha256 at that commit names each of them in bytewise name
order, each file read with `git show SPEC_COMMIT:spec/<name>` hashes to its
line there, and spec/README.md at that commit lists exactly them for
mvp-pox-node. Where no checkout holds the commit the tests skip."""
import pytest

from litvm_spec import MANIFEST, SPEC_COMMIT, litvm_checkout, manifest_at, not_held, shown_at, spec_bytes

SPEC_FILES = [
    "matching-rank.json", "ranking.json", "matching.md", "result-fields.json", "metadata-keys.md",
    "broker-interface-id.json", "capability-record.json", "farm-invite.json", "result-v5.json",
    "session-commits.json", "session-fence.json", "bench-record.json", "time-statement.json",
    "abi-selectors.json", "reserved-prefixes.json", "words.json",
]


@pytest.fixture
def checkout():
    found = litvm_checkout()
    if found is None or manifest_at(found) is None:
        pytest.skip(not_held())
    return found


def test_the_manifest_names_every_spec_file_in_bytewise_order(checkout):
    entries = manifest_at(checkout)
    names = list(entries)
    assert names == sorted(names, key=lambda n: n.encode())
    for name in SPEC_FILES:
        assert name in entries, f"{name} is not in spec/{MANIFEST} at {SPEC_COMMIT}"


@pytest.mark.parametrize("name", SPEC_FILES)
def test_each_spec_file_hashes_to_its_manifest_line(checkout, name):
    assert spec_bytes(name) is not None, f"spec/{name} is not readable at {SPEC_COMMIT}"


def test_the_readme_lists_these_files_for_this_repository(checkout):
    readme = shown_at(checkout, "spec/README.md").decode("utf-8")
    rows = [line for line in readme.splitlines() if line.startswith("| mvp-pox-node |")]
    assert len(rows) == 1
    listed = [entry.strip(" `") for entry in rows[0].split("|")[2].split(",")]
    assert sorted(listed) == sorted(SPEC_FILES)
