"""gas_profile.GasProfile: the one kind kept is the node's placement. The
seed is the first sample, a status-1 receipt moves the average by
GAS_PROFILE_ALPHA (the EIP-1559 and legacy receipt shapes alike, only
gasUsed read), a status-0 receipt and a receipt of another kind are
ignored, the file round-trips and wins over the seed, a zero or absent seed
is an empty kind that the first receipt fills, and a file the profile wrote
with other kinds beside the placement is read for the placement alone and
written back with it alone. node/gas_profile_seed.json seeds 246,589 gas,
the gasUsed of a node's _placeOrder on the release's contracts under
bloxberg's rules, for the bloxberg testnet and its twin, and no other
network. The queue's sends mined are folded in by their kind: the
placement alone."""
import importlib.util
import json
import logging
from pathlib import Path

import pytest

import config
import gas_profile
from constants import GAS_PROFILE_ALPHA

SEED = {"placement": 246589}


def receipt_1559(gas_used, status=1):
    return {"status": status, "gasUsed": gas_used, "effectiveGasPrice": 30_000_000_000, "type": 2}


def receipt_legacy(gas_used, status=1):
    return {"status": status, "gasUsed": gas_used, "gasPrice": 20_000_000_000}


def test_the_one_kind_is_the_placement():
    assert gas_profile.KINDS == ("placement",) == (gas_profile.PLACEMENT,)


def test_the_seed_is_the_first_sample(tmp_path):
    profile = gas_profile.GasProfile.load(tmp_path / "gas_profile.json", SEED)
    assert profile.entries == {"placement": {"gas": 246589, "samples": 1}}
    assert profile.gas() == profile.gas("placement") == 246589


def test_two_receipts_move_the_average_by_a_quarter(tmp_path):
    profile = gas_profile.GasProfile.load(tmp_path / "gas_profile.json", SEED)
    assert profile.record("placement", receipt_1559(300_000)) is True
    first = int(246589 + GAS_PROFILE_ALPHA * (300_000 - 246589))
    assert profile.gas() == first
    assert profile.record("placement", receipt_legacy(200_000)) is True
    assert profile.gas() == int(first + GAS_PROFILE_ALPHA * (200_000 - first))
    assert profile.entries["placement"]["samples"] == 3


def test_a_status_zero_receipt_and_another_kind_are_ignored(tmp_path):
    path = tmp_path / "gas_profile.json"
    profile = gas_profile.GasProfile.load(path, SEED)
    assert profile.record("placement", receipt_1559(900_000, status=0)) is False
    for kind in ("reject", "start", "result", "beat", "announce", "pause", "claim", "dpRequest", "startedRow"):
        assert profile.record(kind, receipt_1559(900_000)) is False, kind
    assert profile.record("placement", None) is False
    assert profile.entries == {"placement": {"gas": 246589, "samples": 1}}
    assert not path.exists()


def test_the_file_round_trips_and_wins_over_the_seed(tmp_path):
    path = tmp_path / "net" / "gas_profile.json"
    profile = gas_profile.GasProfile.load(path, SEED)
    profile.record("placement", receipt_1559(250_000))
    on_disk = json.loads(path.read_text())
    assert on_disk == {"placement": {"gas": int(246589 + GAS_PROFILE_ALPHA * (250_000 - 246589)), "samples": 2}}
    assert not path.with_name("gas_profile.json.tmp").exists()
    assert gas_profile.GasProfile.load(path, {"placement": 1}).entries == on_disk


def test_a_zero_or_absent_seed_is_an_empty_kind_the_first_receipt_fills(tmp_path):
    for seed in ({"placement": 0}, {}, None):
        profile = gas_profile.GasProfile.load(tmp_path / "gas_profile.json", seed)
        assert profile.entries == {"placement": {"gas": 0, "samples": 0}} and profile.gas() == 0
    assert profile.record("placement", receipt_1559(260_000)) is True
    assert profile.entries == {"placement": {"gas": 260_000, "samples": 1}}


def test_an_unreadable_file_starts_from_the_seed(tmp_path):
    path = tmp_path / "gas_profile.json"
    path.write_text("{not json")
    assert gas_profile.GasProfile.load(path, SEED).gas() == 246589


def test_a_file_of_the_kinds_before_is_read_for_its_placement_alone(tmp_path):
    path = tmp_path / "gas_profile.json"
    path.write_text(json.dumps({"dpRequest": {"gas": 1657180, "samples": 4}, "placement": {"gas": 681380, "samples": 2},
                                "startedRow": {"gas": 110101, "samples": 1}, "beat": {"gas": 90000, "samples": 9},
                                "claimsPerOrder": {"sent": 5, "won": 2}}))
    profile = gas_profile.GasProfile.load(path, SEED)
    assert profile.entries == {"placement": {"gas": 681380, "samples": 2}}
    profile.record("placement", receipt_1559(281380))
    assert json.loads(path.read_text()) == {"placement": {"gas": int(681380 + GAS_PROFILE_ALPHA * -400000),
                                                          "samples": 3}}
    # One whose placement holds no sample takes the seed.
    path.write_text(json.dumps({"dpRequest": {"gas": 1657180, "samples": 4}, "placement": {"gas": 0, "samples": 0}}))
    assert gas_profile.GasProfile.load(path, SEED).entries == {"placement": {"gas": 246589, "samples": 1}}


def test_the_seed_file_seeds_the_placement_of_the_bloxberg_testnet_and_its_twin_alone():
    assert Path(config.gas_profile_seed_filepath).name == "gas_profile_seed.json"
    seeds = json.loads(Path(config.gas_profile_seed_filepath).read_text())
    assert seeds == {"bloxberg_testnet_pox20": SEED, "bloxberg_testnet_unsafe_pox20": SEED}
    assert set(seeds) <= set(config.available_networks())
    for network in config.available_networks():
        expected = SEED if network.startswith("bloxberg_testnet") else {"placement": 0}
        assert gas_profile.load_seed(config.gas_profile_seed_filepath, network) == expected, network
    assert gas_profile.load_seed("/nowhere/seed.json", "bloxberg_testnet_pox20") == {}


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", Path(__file__).resolve().parents[1] / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_sends_mined_are_recorded_by_their_kind_the_placement_alone(agent, tmp_path):
    # The queue calls the handle's __record_send_gas for each send mined
    # with a receipt (sends.Sends.attach).
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    node._EtnyPoXNode__gas_profile = gas_profile.GasProfile.load(tmp_path / "gas_profile.json", {})
    for kind in ("beat", "announce", "pause", "reject", "start", "result", "bond", "offer", "tip", "record"):
        node._EtnyPoXNode__record_send_gas(kind, receipt_1559(90_000))
    assert node._EtnyPoXNode__gas_profile.entries == {"placement": {"gas": 0, "samples": 0}}
    node._EtnyPoXNode__record_send_gas("placement", receipt_1559(246589))
    assert node._EtnyPoXNode__gas_profile.entries == {"placement": {"gas": 246589, "samples": 1}}
