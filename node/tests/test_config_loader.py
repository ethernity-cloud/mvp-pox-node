"""The loader of the networks, held to the configuration of the agent 3.8.23
(config_3823.json): config.parse_arguments, config.parse_command_line and
config.parse_networks over config.network_table, the table networks.ini. A
field of config.RELEASE_FIELDS is the table's alone: the parser defines no
argument for it and its variable is not read; an option of one is named in
the warning of the options the parser does not define, a variable of one or
of an address (config.RELEASE_VARIABLES) in one warning of the variables
passed over, by their names alone, and neither stops the start. Every other
field, an operator's setting, is its argument's value, else its variable's,
else the table's, else the field's default. The settings of no network are
their variable's or argument's value, else the value 3.8.23 ran with. The
parser takes no abbreviation of an option. The fields PoX 2.0 matching adds
stand at their defaults beside 3.8.23's values; an operator's setting of
them (config.MATCHING_SETTINGS) that is no value of its type, or a number
below 0, is read as its default with one warning, as an offer reserve of no
network is (config.reserve_gib_from)."""
import json
import logging
import os
import subprocess
import sys
from dataclasses import asdict, fields
from pathlib import Path

import pytest

import config

NODE = Path(__file__).resolve().parents[1]
RECORD = json.loads((Path(__file__).resolve().parent / "config_3823.json").read_text(encoding="utf-8"))
# The fields of PoX 2.0 matching a NetworkConfig holds beside those of
# 3.8.23 (config_3823.json), at their defaults: the code's, and the table's
# where a network has its own.
MATCHING_DEFAULTS = dict(payout_address="", claim_ahead_blocks=0, claim_spread_nodes=8, claim_stand_limit=2,
                         claim_hold_back=False, claim_marked_images=False, tip_keep_percent=10,
                         fee_ceiling_pause_percent=80, minimum_score_hold=True, beat_gas_allowance=1200000,
                         matching_page_entries=800, matching_lag_blocks=1, enclave_memory_gib=0, epc_mib=0,
                         probe_image="")
BLOXBERG_TESTNET_OWN = dict(claim_ahead_blocks=2, beat_gas_allowance=690000, matching_page_entries=650)
LITVM_OWN = dict(matching_page_entries=1450)
OWN_DEFAULTS = {"bloxberg_testnet": BLOXBERG_TESTNET_OWN, "bloxberg_testnet_unsafe": BLOXBERG_TESTNET_OWN,
                "litvm_liteforge": LITVM_OWN, "litvm_liteforge_unsafe": LITVM_OWN}
# What the loader gives each network with nothing set: 3.8.23's values and
# the matching fields' defaults.
EXPECTED = {name: {**recorded, **MATCHING_DEFAULTS, **OWN_DEFAULTS.get(name, {})}
            for name, recorded in RECORD["networks"].items()}
FAMILIES = list(config.NETWORKS.keys())
# A network of each kind: a mainnet, a testnet copy of PoX 1.0, an -unsafe
# twin and the IoTeX testnet.
KINDS = ["polygon_mainnet", "bloxberg_testnet_pox10", "bloxberg_testnet_pox10_unsafe", "iotex_testnet"]
FIELD_TYPES = {f.name: f.type for f in fields(config.NetworkConfig)}
SETTINGS = [name for name in FIELD_TYPES if name != "name" and name not in config.RELEASE_FIELDS]
ADDRESS_TABLES = {"ESR_CONTRACT_ADDRESS": "esr_contract_addresses",
                  "CAS_SESSION_REGISTRY_ADDRESS": "cas_session_registry_addresses",
                  "VALIDATOR_REGISTRY_ADDRESS": "validator_registry_addresses",
                  "IPFS_ENDPOINTS_ADDRESS": "ipfs_endpoints_addresses"}
UNKNOWN_OPTIONS = "Ignored unrecognized arguments: "
RELEASE_VARIABLES = "Ignored environment variables of values networks.ini sets: "
# The variables of the nine settings of no network.
SETTING_VARIABLES = ("IPFS_SWARM", "IPFS_CONNECT_URL", "IPFS_TIMEOUT", "IPFS_GATEWAY_URL", "KUBO_URL",
                     "KUBO_VERSION", "LOG_LEVEL", "SKIP_INTEGRATION_TEST", "DO_REQUEST_MAX_AGE_SECONDS")
# A process started in node/ with the agent's arguments after its -k: it
# prints the nine settings of no network, the logger's level, the values
# the agent's parser gives the IPFS and Kubo arguments (converted as
# EtnyPoXNode.parse_arguments converts them) and the four address tables.
SETTINGS_PROGRAM = """
import sys, types, json, logging
sys.modules["dependency_manager"] = types.SimpleNamespace(check_dependencies=lambda: None)
import config
parsed, _ = config.parser.parse_known_args(["-k", "none", *sys.argv[1:]])
print(json.dumps({
    "settings": {"IPFS_SWARM": config.ipfs_swarm_default, "IPFS_CONNECT_URL": config.ipfs_connect_url_default,
                 "IPFS_TIMEOUT": config.ipfs_timeout_default, "IPFS_GATEWAY_URL": config.ipfs_gateway_url_default,
                 "KUBO_URL": config.kubo_url_default, "KUBO_VERSION": config.kubo_version_default,
                 "LOG_LEVEL": config.log_level, "SKIP_INTEGRATION_TEST": config.skip_integration_test,
                 "DO_REQUEST_MAX_AGE_SECONDS": config.do_request_max_age_seconds_default},
    "logger_level": logging.getLevelName(config.logger.level),
    "arguments": {name: kind(getattr(parsed, name)) for kind, names in config.arguments.items() for name in names
                  if name in ("ipfs_swarm", "ipfs_connect_url", "ipfs_gateway_url", "ipfs_timeout", "kubo_url",
                              "kubo_version")},
    "address_tables": {"esr_contract_addresses": config.esr_contract_addresses,
                       "cas_session_registry_addresses": config.cas_session_registry_addresses,
                       "validator_registry_addresses": config.validator_registry_addresses,
                       "ipfs_endpoints_addresses": config.ipfs_endpoints_addresses}}))
"""


def started(monkeypatch, caplog, environment, *words):
    """({name: NetworkConfig}, [warning]) of the agent's start from the
    command line -k none `words` in the process environment `environment`:
    the networks config.parse_networks loads from config.parse_command_line's
    arguments of the agent's parser, and the warnings logged."""
    monkeypatch.setattr(os, "environ", dict(environment))
    caplog.set_level(logging.INFO)
    caplog.clear()
    parser = config.parse_arguments(FAMILIES)
    arguments = config.parse_command_line(parser, ["-k", "none", *words])
    networks = {network.name: network for network in config.parse_networks(arguments, parser, FAMILIES)}
    return networks, [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]


def process_settings(environment, *arguments):
    """SETTINGS_PROGRAM's answer in a process started in node/ with
    `arguments`, in this process's environment without the variables of the
    settings of no network and of the addresses, and with `environment`."""
    names = set(SETTING_VARIABLES) | config.RELEASE_VARIABLES
    variables = {name: value for name, value in os.environ.items() if name not in names}
    variables.update(environment)
    done = subprocess.run([sys.executable, "-c", SETTINGS_PROGRAM, *arguments], cwd=NODE, env=variables,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def text(field, value) -> str:
    """`value` of the NetworkConfig `field` as an argument's or a variable's
    text."""
    return ("true" if value else "false") if FIELD_TYPES[field] == bool else str(value)


def chosen(field, recorded):
    """Two values of the setting `field`, each other than the other and the
    first other than `recorded`."""
    if FIELD_TYPES[field] == bool:
        return not recorded, recorded
    if FIELD_TYPES[field] == int:
        return recorded + 7, recorded + 11
    return "choice-a", "choice-b"


@pytest.mark.parametrize("name", sorted(RECORD["networks"]))
def test_every_network_loads_the_values_of_3823_with_nothing_set(monkeypatch, caplog, name):
    networks, warnings = started(monkeypatch, caplog, {}, "-n", name)
    assert list(networks) == [name]
    assert asdict(networks[name]) == EXPECTED[name]
    assert {field: value for field, value in asdict(networks[name]).items()
            if field in RECORD["networks"][name]} == RECORD["networks"][name]
    assert warnings == []


def test_the_address_tables_are_those_of_3823():
    for table in ADDRESS_TABLES.values():
        assert getattr(config, table) == RECORD["address_tables"][table], table


def test_the_settings_of_no_network_are_those_of_3823_and_their_variables_and_arguments_set_them():
    answer = process_settings({})
    assert answer["settings"] == RECORD["settings"]
    assert answer["logger_level"] == RECORD["logger_level"]
    assert answer["arguments"] == RECORD["arguments"]
    assert answer["address_tables"] == RECORD["address_tables"]
    variables = {"IPFS_SWARM": "/dns4/a/tcp/4001/p2p/QmA", "IPFS_CONNECT_URL": "/ip4/10.0.0.1/tcp/5001/http",
                 "IPFS_TIMEOUT": "45", "IPFS_GATEWAY_URL": "https://gateway.example", "KUBO_URL": "https://kubo.example",
                 "KUBO_VERSION": "0.40.0", "LOG_LEVEL": "debug", "SKIP_INTEGRATION_TEST": "True",
                 "DO_REQUEST_MAX_AGE_SECONDS": "3600"}
    answer = process_settings(variables)
    assert answer["settings"] == {**{name: variables[name] for name in variables}, "IPFS_TIMEOUT": 45,
                                  "SKIP_INTEGRATION_TEST": 1, "DO_REQUEST_MAX_AGE_SECONDS": 3600}
    assert answer["logger_level"] == "DEBUG"
    assert answer["arguments"] == {"ipfs_swarm": "/dns4/a/tcp/4001/p2p/QmA",
                                   "ipfs_connect_url": "/ip4/10.0.0.1/tcp/5001/http",
                                   "ipfs_gateway_url": "https://gateway.example", "ipfs_timeout": 45,
                                   "kubo_url": "https://kubo.example", "kubo_version": "0.40.0"}
    # The arguments stand before the variables.
    answer = process_settings(variables, "--ipfs_swarm", "/dns4/b/tcp/4001/p2p/QmB", "-l", "/ip4/10.0.0.2/tcp/5001/http",
                              "--ipfs_gateway_url", "https://other.example", "-d", "77", "-o", "https://kubo.other",
                              "-f", "0.41.0")
    assert answer["arguments"] == {"ipfs_swarm": "/dns4/b/tcp/4001/p2p/QmB",
                                   "ipfs_connect_url": "/ip4/10.0.0.2/tcp/5001/http",
                                   "ipfs_gateway_url": "https://other.example", "ipfs_timeout": 77,
                                   "kubo_url": "https://kubo.other", "kubo_version": "0.41.0"}


def test_no_variable_moves_an_address():
    other = "0x" + "ab" * 20
    variables = {name: other for name in config.RELEASE_VARIABLES
                 if any(name.endswith(key) for key in config.ADDRESS_KEYS)}
    assert {"ESR_CONTRACT_ADDRESS", "BLOXBERG_TESTNET_POX10_ESR_CONTRACT_ADDRESS", "POLYGON_AMOY_ESR_CONTRACT_ADDRESS",
            "CAS_SESSION_REGISTRY_ADDRESS", "LITVM_LITEFORGE_VALIDATOR_REGISTRY_ADDRESS",
            "IPFS_ENDPOINTS_ADDRESS"} <= set(variables)
    assert process_settings(variables)["address_tables"] == RECORD["address_tables"]


def test_the_parser_defines_an_argument_of_each_setting_and_none_of_a_release_fact():
    options = config.parse_arguments(FAMILIES)._option_string_actions
    for name in config.available_networks():
        for field in SETTINGS:
            assert f"--{name}_{field}" in options, (name, field)
        for field in config.RELEASE_FIELDS:
            assert f"--{name}_{field}" not in options, (name, field)


@pytest.mark.parametrize("name", KINDS)
@pytest.mark.parametrize("field", SETTINGS)
def test_a_setting_is_read_from_its_argument_and_its_variable_the_argument_first(monkeypatch, caplog, name, field):
    recorded = EXPECTED[name]
    first, second = chosen(field, recorded[field])
    option = (f"--{name}_{field}", text(field, first))
    variable = f"{name.upper()}_{field.upper()}"
    by_argument, warnings = started(monkeypatch, caplog, {}, "-n", name, *option)
    assert (asdict(by_argument[name]), warnings) == ({**recorded, field: first}, [])
    by_variable, warnings = started(monkeypatch, caplog, {variable: text(field, first)}, "-n", name)
    assert (asdict(by_variable[name]), warnings) == ({**recorded, field: first}, [])
    by_both, warnings = started(monkeypatch, caplog, {variable: text(field, second)}, "-n", name, *option)
    assert (asdict(by_both[name]), warnings) == ({**recorded, field: first}, [])
    by_both, warnings = started(monkeypatch, caplog, {variable: text(field, first)}, "-n", name,
                                f"--{name}_{field}", text(field, second))
    assert (asdict(by_both[name]), warnings) == ({**recorded, field: second}, [])


@pytest.mark.parametrize("name", KINDS)
@pytest.mark.parametrize("field", config.RELEASE_FIELDS)
def test_a_release_fact_set_by_an_argument_or_a_variable_is_named_in_a_warning_and_changes_nothing(
        monkeypatch, caplog, name, field):
    recorded = EXPECTED[name]
    value = text(field, not recorded[field]) if FIELD_TYPES[field] == bool else "4242"
    option = f"--{name}_{field}"
    variable = f"{name.upper()}_{field.upper()}"
    by_argument, warnings = started(monkeypatch, caplog, {}, "-n", name, option, value)
    assert (asdict(by_argument[name]), warnings) == (recorded, [UNKNOWN_OPTIONS + option])
    by_variable, warnings = started(monkeypatch, caplog, {variable: value}, "-n", name)
    assert (asdict(by_variable[name]), warnings) == (recorded, [RELEASE_VARIABLES + variable])


def test_every_release_variable_of_the_environment_is_named_in_one_warning_by_its_name_alone(monkeypatch, caplog):
    environment = {name: "secret-value" for name in config.RELEASE_VARIABLES}
    environment["POLYGON_MAINNET_RPC_DELAY"] = "50"
    networks, warnings = started(monkeypatch, caplog, environment, "-n", "polygon_mainnet")
    assert asdict(networks["polygon_mainnet"]) == {**EXPECTED["polygon_mainnet"], "rpc_delay": 50}
    assert warnings == [RELEASE_VARIABLES + " ".join(sorted(config.RELEASE_VARIABLES))]
    assert len(config.RELEASE_VARIABLES) == 15 * (len(config.RELEASE_FIELDS) + 4) + 4
    for name in config.available_networks():
        assert f"{name.upper()}_RPC_DELAY" not in config.RELEASE_VARIABLES


def test_an_option_the_parser_does_not_define_is_named_by_its_name_alone(monkeypatch, caplog):
    networks, warnings = started(monkeypatch, caplog, {}, "-n", "polygon_mainnet", "--polygon_mainnet_chain_id=5",
                                 "--ipfs_host", "10.0.0.1")
    assert asdict(networks["polygon_mainnet"]) == EXPECTED["polygon_mainnet"]
    assert warnings == [UNKNOWN_OPTIONS + "--polygon_mainnet_chain_id --ipfs_host"]


def test_the_readme_documents_the_table_the_settings_their_order_and_the_warnings():
    repository = NODE.parent
    readme = (repository / "README.md").read_text(encoding="utf-8")
    section = readme[readme.index("## Configuration"):readme.index("## Networks and platforms")]
    for name in [field.upper() for field in config.RELEASE_FIELDS] + list(config.ADDRESS_KEYS) + [
            field.upper() for field in SETTINGS]:
        assert f"`{name}`" in section, name
    for text in ("its command-line arguments, the environment of its service, the table `networks.ini`, and its code",
                 "`--<network>_<setting>`", "`<NETWORK>_<SETTING>`", "`Ignored unrecognized arguments:",
                 "`Ignored environment variables of values networks.ini sets:", "never their values",
                 "`node/version.py`", "IPFS_TIMEOUT` (seconds) | `-d`, `--ipfs_timeout` | 600"):
        assert text in " ".join(section.split()), text
    assert "node/.env" not in readme
    assert not (NODE / ".env.example").exists()


def test_an_option_that_is_a_prefix_of_a_defined_one_is_not_taken_as_it(monkeypatch, caplog):
    networks, warnings = started(monkeypatch, caplog, {}, "-n", "polygon_mainnet", "--polygon_mainnet_rpc_del", "5",
                                 "--polygon_mainnet_max_fee", "7")
    assert asdict(networks["polygon_mainnet"]) == EXPECTED["polygon_mainnet"]
    assert warnings == [UNKNOWN_OPTIONS + "--polygon_mainnet_rpc_del --polygon_mainnet_max_fee"]
    parser = config.parse_arguments(FAMILIES)
    arguments = config.parse_command_line(parser, ["-k", "none", "--netw", "polygon_amoy", "--ipfs_time", "5"])
    assert (arguments.network, arguments.ipfs_timeout) == (["all"], RECORD["settings"]["IPFS_TIMEOUT"])


# ------------------------------------------------- the settings of PoX 2.0 matching

def test_every_network_holds_3823s_values_and_the_matching_fields_at_their_defaults(monkeypatch, caplog):
    """Every network of the table with nothing set: each field of
    config_3823.json's record as 3.8.23 loaded it, and each field PoX 2.0
    matching adds at its default, the table's where the network has its own
    (claim_ahead_blocks, beat_gas_allowance and matching_page_entries of the
    bloxberg testnet pair, matching_page_entries of the LiteForge pair)."""
    assert sorted(RECORD["networks"]) == sorted(config.available_networks())
    added = [f.name for f in fields(config.NetworkConfig) if f.name not in RECORD["networks"]["polygon_mainnet"]]
    assert added == list(MATCHING_DEFAULTS)
    for name in sorted(RECORD["networks"]):
        networks, warnings = started(monkeypatch, caplog, {}, "-n", name)
        loaded = asdict(networks[name])
        assert {field: loaded[field] for field in RECORD["networks"][name]} == RECORD["networks"][name], name
        assert {field: loaded[field] for field in added} == {**MATCHING_DEFAULTS, **OWN_DEFAULTS.get(name, {})}, name
        assert warnings == []


def test_the_matching_settings_are_the_operators_and_their_release_facts_the_tables():
    assert set(config.MATCHING_SETTINGS) <= set(SETTINGS)
    assert {"beat_gas_allowance", "matching_page_entries", "probe_image"} <= set(config.RELEASE_FIELDS)
    assert set(MATCHING_DEFAULTS) == set(config.MATCHING_SETTINGS) | {"beat_gas_allowance", "matching_page_entries",
                                                                      "probe_image"}


# (setting, a text that is no value of it): a word for an integer, a number
# below 0, a word for a boolean.
BAD_TEXTS = [("claim_spread_nodes", "eight"), ("claim_ahead_blocks", "-1"), ("matching_lag_blocks", "1.5"),
             ("epc_mib", "-128"), ("claim_hold_back", "maybe"), ("minimum_score_hold", "2")]


@pytest.mark.parametrize("name", ["bloxberg_testnet", "polygon_mainnet"])
@pytest.mark.parametrize("field, bad", BAD_TEXTS)
def test_a_matching_setting_that_is_no_value_of_its_type_is_read_as_its_default_with_one_warning(
        monkeypatch, caplog, name, field, bad):
    """By its argument and by its variable: the network's default, one
    warning naming the variable and not the text, and the start goes on."""
    variable = f"{name.upper()}_{field.upper()}"
    default = EXPECTED[name][field]
    warning = (f"{variable} is not {'a boolean' if FIELD_TYPES[field] == bool else 'a whole number of at least 0'}; "
               f"it is read as {default}")
    by_argument, warnings = started(monkeypatch, caplog, {}, "-n", name, f"--{name}_{field}", bad)
    assert (asdict(by_argument[name]), warnings) == (EXPECTED[name], [warning])
    by_variable, warnings = started(monkeypatch, caplog, {variable: bad}, "-n", name)
    assert (asdict(by_variable[name]), warnings) == (EXPECTED[name], [warning])
    assert all(bad not in text for text in warnings)


def test_a_release_fact_of_matching_given_by_the_operator_is_ignored_with_the_one_warning(monkeypatch, caplog):
    environment = {"BLOXBERG_TESTNET_BEAT_GAS_ALLOWANCE": "1", "BLOXBERG_TESTNET_MATCHING_PAGE_ENTRIES": "2",
                   "BLOXBERG_TESTNET_PROBE_IMAGE": "probe-{size}"}
    networks, warnings = started(monkeypatch, caplog, environment, "-n", "bloxberg_testnet",
                                 "--bloxberg_testnet_beat_gas_allowance", "5")
    assert asdict(networks["bloxberg_testnet"]) == EXPECTED["bloxberg_testnet"]
    assert warnings == [UNKNOWN_OPTIONS + "--bloxberg_testnet_beat_gas_allowance",
                        RELEASE_VARIABLES + " ".join(sorted(environment))]


@pytest.mark.parametrize("text, gib, warned", [("0", 0, False), ("7", 7, False), ("-1", 20, True),
                                               ("1.5", 20, True), ("much", 20, True)])
def test_an_offer_reserve_that_is_no_whole_number_of_at_least_0_is_read_as_its_default(caplog, text, gib, warned):
    caplog.set_level(logging.INFO)
    caplog.clear()
    assert config.reserve_gib_from("OFFER_STORAGE_RESERVE_GIB", text, 20) == gib
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert warnings == (["OFFER_STORAGE_RESERVE_GIB is not a whole number of at least 0; the offer keeps 20 GiB back"]
                        if warned else [])


def test_the_offer_reserves_are_read_from_their_variables_with_their_defaults():
    program = ("import sys, types, json\n"
               "sys.modules['dependency_manager'] = types.SimpleNamespace(check_dependencies=lambda: None)\n"
               "import config\n"
               "print(json.dumps([config.offer_memory_reserve_gib, config.offer_storage_reserve_gib]))\n")
    names = {"OFFER_MEMORY_RESERVE_GIB", "OFFER_STORAGE_RESERVE_GIB"}
    variables = {name: value for name, value in os.environ.items() if name not in names}
    for environment, answer in (({}, [1, 20]), ({"OFFER_MEMORY_RESERVE_GIB": "3", "OFFER_STORAGE_RESERVE_GIB": "40"},
                                                [3, 40]),
                                ({"OFFER_MEMORY_RESERVE_GIB": "-3", "OFFER_STORAGE_RESERVE_GIB": "lots"}, [1, 20])):
        done = subprocess.run([sys.executable, "-c", program], cwd=NODE, env={**variables, **environment},
                              capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout) == answer
