"""The record of the configuration the agent 3.8.23 (7e46eaa) runs with when
its operator sets nothing (config_3823.json, printed by 3.8.23's own config
run in node/, where it loaded node/.env): for each of the 15 networks every
NetworkConfig field config.parse_networks built, the four address tables,
the nine settings of no network at their effective values, the logger's
level and the values the agent's parser gave the IPFS and Kubo arguments."""
import json
from dataclasses import fields
from pathlib import Path

import config

RECORD = json.loads((Path(__file__).resolve().parent / "config_3823.json").read_text(encoding="utf-8"))
SETTINGS = ("IPFS_SWARM", "IPFS_CONNECT_URL", "IPFS_TIMEOUT", "IPFS_GATEWAY_URL", "KUBO_URL", "KUBO_VERSION",
            "LOG_LEVEL", "SKIP_INTEGRATION_TEST", "DO_REQUEST_MAX_AGE_SECONDS")
ADDRESS_TABLES = ("esr_contract_addresses", "cas_session_registry_addresses", "validator_registry_addresses",
                  "ipfs_endpoints_addresses")


def test_the_record_holds_the_15_networks_each_with_the_fields_of_network_config():
    names = [field.name for field in fields(config.NetworkConfig)]
    assert RECORD["network_config_fields"] == names
    assert len(RECORD["networks"]) == 15
    assert sorted(RECORD["networks"]) == sorted(config.available_networks())
    for name, network in RECORD["networks"].items():
        assert list(network) == names, name
        assert network["name"] == name


def test_the_record_holds_the_address_tables_and_the_nine_settings():
    assert tuple(RECORD["address_tables"]) == ADDRESS_TABLES
    networks = {name.upper() for name in RECORD["networks"]}
    for table in RECORD["address_tables"].values():
        assert set(table) <= networks
    assert tuple(RECORD["settings"]) == SETTINGS
    assert set(RECORD["arguments"]) == {"ipfs_swarm", "ipfs_connect_url", "ipfs_gateway_url", "ipfs_timeout",
                                        "kubo_url", "kubo_version"}
