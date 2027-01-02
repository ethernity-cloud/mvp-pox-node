"""config.NetworkConfig's defaulted fields: a network loaded from the
required variables alone carries tip_per_cu_hour_wei 0, accept_reserved
False, farm_invite '', farm_accept False, appoint_accept '',
payout_address '' and withdraw_above_wei 0; <NETWORK>_<FIELD> sets each, a
bool through strtobool, appoint_accept and payout_address as their text."""
import argparse
import logging
from dataclasses import MISSING, fields

import pytest

import config

NETWORK = "bloxberg_testnet_pox20"
PREFIX = NETWORK.upper()


def required_values(prefix):
    """{<PREFIX>_<FIELD>: value} for every field without a default, in the
    environment, where parse_networks reads those of the operator's settings
    and passes over those of RELEASE_FIELDS."""
    values = {}
    for f in fields(config.NetworkConfig):
        if f.default is not MISSING or f.name == "name":
            continue
        if f.type == int:
            value = "1"
        elif f.type == bool:
            value = "0"
        elif f.name == "trustedzone_images":
            value = "etny-pynithy-testnet-pox20:dcap"
        elif f.name == "integration_test_images":
            value = "etny-pynithy-testnet-pox20"
        elif f.name == "middleware":
            value = "geth_poa"
        else:
            value = "x"
        values[f"{prefix}_{f.name.upper()}"] = value
    return values


def load(monkeypatch, extra=None):
    for name, value in {**required_values(PREFIX), **(extra or {})}.items():
        monkeypatch.setenv(name, value)
    for f in fields(config.NetworkConfig):
        if f.default is not MISSING and f"{PREFIX}_{f.name.upper()}" not in (extra or {}):
            monkeypatch.delenv(f"{PREFIX}_{f.name.upper()}", raising=False)
    arguments = argparse.Namespace(network=[NETWORK])
    (network,) = config.parse_networks(arguments, ["BLOXBERG"])
    return network


def test_the_fields_from_the_required_values_alone_take_their_defaults():
    network = config.NetworkConfig(**{f.name: "" for f in fields(config.NetworkConfig) if f.default is MISSING})
    assert network.tip_per_cu_hour_wei == 0
    assert network.accept_reserved is False
    assert network.farm_invite == ""
    assert network.farm_accept is False
    assert network.appoint_accept == ""
    assert network.withdraw_above_wei == 0
    assert network.payout_address == ""


def test_a_network_without_the_variables_keeps_the_defaults(monkeypatch):
    network = load(monkeypatch)
    assert network.tip_per_cu_hour_wei == 0
    assert network.accept_reserved is False
    assert network.farm_invite == ""
    assert network.farm_accept is False
    assert network.appoint_accept == ""
    assert network.withdraw_above_wei == 0
    assert network.payout_address == ""


def test_the_variables_set_the_fields(monkeypatch):
    network = load(monkeypatch, {
        f"{PREFIX}_TIP_PER_CU_HOUR_WEI": "25000000000000000",
        f"{PREFIX}_ACCEPT_RESERVED": "1",
        f"{PREFIX}_FARM_INVITE": "0x" + "ab" * 20 + ":1800000000:0x" + "cd" * 65,
        f"{PREFIX}_FARM_ACCEPT": "true",
        f"{PREFIX}_APPOINT_ACCEPT": " 0x" + "AB" * 20 + ", 0x" + "cd" * 20,
        f"{PREFIX}_WITHDRAW_ABOVE_WEI": "2500000000000000000000",
        f"{PREFIX}_PAYOUT_ADDRESS": "0x" + "AB" * 20,
    })
    assert network.tip_per_cu_hour_wei == 25 * 10**15
    assert network.accept_reserved is True
    assert network.farm_invite == "0x" + "ab" * 20 + ":1800000000:0x" + "cd" * 65
    assert network.farm_accept is True
    assert network.appoint_accept == " 0x" + "AB" * 20 + ", 0x" + "cd" * 20
    assert network.withdraw_above_wei == 2500 * 10**18
    assert network.payout_address == "0x" + "AB" * 20


@pytest.mark.parametrize("text", ["-1", "1e18", "lots", "1.5"])
def test_a_withdrawal_setting_that_is_no_whole_number_of_at_least_0_is_read_as_0_with_one_warning(monkeypatch,
                                                                                                   caplog, text):
    caplog.set_level(logging.INFO)
    caplog.clear()
    network = load(monkeypatch, {f"{PREFIX}_WITHDRAW_ABOVE_WEI": text})
    assert network.withdraw_above_wei == 0
    assert [r.getMessage() for r in caplog.records if "WITHDRAW_ABOVE_WEI" in r.getMessage()] == [
        f"{PREFIX}_WITHDRAW_ABOVE_WEI is not a whole number of at least 0; it is read as 0"]


def test_a_bad_boolean_is_refused(monkeypatch):
    with pytest.raises(EnvironmentError):
        load(monkeypatch, {f"{PREFIX}_ACCEPT_RESERVED": "maybe"})


def test_the_command_line_arguments_set_the_fields_as_bools(monkeypatch):
    """The start script maps the operator's config to the --<network>_<field>
    arguments; a bool field parsed there is a bool, as the environment's."""
    for name, value in required_values(PREFIX).items():
        monkeypatch.setenv(name, value)
    for f in fields(config.NetworkConfig):
        if f.default is not MISSING:
            monkeypatch.delenv(f"{PREFIX}_{f.name.upper()}", raising=False)
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", nargs="+")
    config.add_network_override_arguments(parser, ["BLOXBERG"])
    arguments = parser.parse_args([
        "--network", NETWORK,
        f"--{NETWORK}_accept_reserved", "1",
        f"--{NETWORK}_farm_accept", "true",
        f"--{NETWORK}_tip_per_cu_hour_wei", "7",
        f"--{NETWORK}_withdraw_above_wei", "9",
    ])
    (network,) = config.parse_networks(arguments, ["BLOXBERG"])
    assert network.accept_reserved is True
    assert network.farm_accept is True
    assert network.tip_per_cu_hour_wei == 7
    assert network.withdraw_above_wei == 9


def test_a_bad_boolean_argument_is_refused():
    parser = argparse.ArgumentParser()
    config.add_network_override_arguments(parser, ["BLOXBERG"])
    with pytest.raises(SystemExit):
        parser.parse_args([f"--{NETWORK}_accept_reserved", "maybe"])
