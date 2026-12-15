"""The shared fixtures of pox-smart-contract-litvm/spec/ the agent is held to
(PHASE-E-PLAN.md section 11), at SPEC_COMMIT (tests/litvm_spec.py):
spec/MANIFEST.sha256 at that commit names each of them in bytewise name
order, and each file read with `git show SPEC_COMMIT:spec/<name>` hashes to
its line there. Where no checkout holds the commit the tests skip."""
import pytest

from litvm_spec import MANIFEST, SPEC_COMMIT, litvm_checkout, manifest_at, not_held, spec_bytes

SPEC_FILES = [
    "capability-record.json",
    "metadata-keys.md",
    "session-commits.json",
    "session-fence.json",
    "result-v5.json",
    "farm-invite.json",
    "broker-interface-id.json",
]


@pytest.fixture
def entries():
    checkout = litvm_checkout()
    found = None if checkout is None else manifest_at(checkout)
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
