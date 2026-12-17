"""networks.ini, the table of the networks (config.NETWORKS_TABLE, at the
repository's root): one section a network. etny-node-installer.sh reads its
numbered sections for its menu; config.load_table reads every section, and
config.py runs it at import on the file beside node/, whatever the working
directory. The table holds every network of config.NETWORKS with the values
the agent 3.8.23 ran with (config_3823.json): each NetworkConfig field
without a default in code, every field of config.RELEASE_FIELDS of 3.8.23
among them, each defaulted field whose value on the network is not the
code's (the defaults of PoX 2.0 matching's fields of the bloxberg testnet
and LiteForge pairs among them), and the network's addresses. The installer's reading gives what it gave at 7e46eaa;
a table that cannot be read, holds a line the installer cuts or breaks on, or
lacks a network or a value of one raises EnvironmentError naming the file
and what is wrong."""
import json
import subprocess
import sys
from dataclasses import MISSING, fields
from pathlib import Path

import pytest

import config
from test_installer_network_line import bash  # noqa: F401 (the fixture)

NODE = Path(__file__).resolve().parents[1]
REPOSITORY = NODE.parent
INSTALLER = REPOSITORY / "etny-node-installer.sh"
RECORD = json.loads((Path(__file__).resolve().parent / "config_3823.json").read_text(encoding="utf-8"))
# The address keys of the table and the address tables of config_3823.json.
ADDRESS_TABLES = {"ESR_CONTRACT_ADDRESS": "esr_contract_addresses",
                  "CAS_SESSION_REGISTRY_ADDRESS": "cas_session_registry_addresses",
                  "VALIDATOR_REGISTRY_ADDRESS": "validator_registry_addresses",
                  "IPFS_ENDPOINTS_ADDRESS": "ipfs_endpoints_addresses"}
# The installer's reading of networks.ini at 7e46eaa: for each section it
# kept, the section, name, shortname, description, the RPC key and its value,
# the gas key and its value.
MENU_7E46EAA = [
    ("1", "Polygon Mainnet (ECLD)", "POLYGON_MAINNET", "You can buy POLYGON (POL) on major exchanges",
     "RPC_URL", "https://polygon-bor-rpc.publicnode.com", "MINIMUM_GAS_AT_START", "100000000000000000"),
    ("2", "Polygon Amoy", "POLYGON_AMOY", "Faucet URL: https://faucet.polygon.technology",
     "RPC_URL", "https://polygon-amoy-bor-rpc.publicnode.com", "MINIMUM_GAS_AT_START", "100000000000000000"),
    ("3", "bloxberg Mainnet (ETNY)", "BLOXBERG_MAINNET", "Faucet URL: https://faucet.bloxberg.org",
     "RPC_URL", "https://bloxberg.ethernity.cloud", "MINIMUM_GAS_AT_START", "100000000000"),
    ("4", "bloxberg Testnet", "BLOXBERG_TESTNET", "Faucet URL: https://faucet.bloxberg.org",
     "RPC_URL", "https://bloxberg.ethernity.cloud", "MINIMUM_GAS_AT_START", "100000000000"),
    ("5", "IoTeX Testnet", "IOTEX_TESTNET", "Faucet URL: https://developers.iotex.io/faucet",
     "RPC_URL", "https://babel-api.testnet.iotex.io", "MINIMUM_GAS_AT_START", "2000000000000000000"),
    ("6", "Ethereum Sepolia", "ETHEREUM_SEPOLIA", "Faucet URL: https://sepolia-faucet.pk910.de",
     "RPC_URL", "https://sepolia.gateway.tenderly.co", "MINIMUM_GAS_AT_START", "2000000000000000000"),
    ("7", "LitVM LiteForge Testnet", "LITVM_LITEFORGE", "Gas token zkLTC",
     "RPC_URL", "https://rpc.testnet.liteforge.zeeve.net/", "MINIMUM_GAS_AT_START", "10000000000000000"),
    ("8", "bloxberg Testnet UNSAFE (no CAS: for EPID-only and SGX1 platforms)", "BLOXBERG_TESTNET_UNSAFE",
     "Runs the bloxberg Testnet trustedzones that need no CAS, never selected by AUTO",
     "RPC_URL", "https://bloxberg.ethernity.cloud", "MINIMUM_GAS_AT_START", "100000000000"),
    ("9", "LitVM LiteForge Testnet UNSAFE (no CAS: for EPID-only and SGX1 platforms)", "LITVM_LITEFORGE_UNSAFE",
     "Runs the LitVM trustedzones that need no CAS, never selected by AUTO",
     "RPC_URL", "https://rpc.testnet.liteforge.zeeve.net/", "MINIMUM_GAS_AT_START", "10000000000000000"),
    ("10", "Ethereum Sepolia UNSAFE (no CAS: for EPID-only and SGX1 platforms)", "ETHEREUM_SEPOLIA_UNSAFE",
     "Runs the Sepolia trustedzones that need no CAS, never selected by AUTO",
     "RPC_URL", "https://sepolia.gateway.tenderly.co", "MINIMUM_GAS_AT_START", "2000000000000000000"),
    ("11", "bloxberg Testnet PoX 1.0 (testnet copy of the bloxberg Mainnet PoX 1.0 contracts)",
     "BLOXBERG_TESTNET_POX10",
     "Token tE10, gas faucet URL: https://faucet.bloxberg.org, selected by AUTO with its UNSAFE twin",
     "RPC_URL", "https://bloxberg.ethernity.cloud", "MINIMUM_GAS_AT_START", "100000000000"),
    ("12", "Polygon Amoy PoX 1.0 (testnet copy of the Polygon Mainnet PoX 1.0 contracts)", "POLYGON_AMOY_POX10",
     "Token tECLD, gas faucet URL: https://faucet.polygon.technology, selected by AUTO with its UNSAFE twin",
     "RPC_URL", "https://polygon-amoy-bor-rpc.publicnode.com", "MINIMUM_GAS_AT_START", "100000000000000000"),
    ("13", "bloxberg Testnet PoX 1.0 UNSAFE (no CAS: for EPID-only and SGX1 platforms)",
     "BLOXBERG_TESTNET_POX10_UNSAFE",
     "Runs the bloxberg Testnet PoX 1.0 trustedzones that need no CAS, run by AUTO with bloxberg Testnet PoX 1.0",
     "RPC_URL", "https://bloxberg.ethernity.cloud", "MINIMUM_GAS_AT_START", "100000000000"),
    ("14", "Polygon Amoy PoX 1.0 UNSAFE (no CAS: for EPID-only and SGX1 platforms)", "POLYGON_AMOY_POX10_UNSAFE",
     "Runs the Polygon Amoy PoX 1.0 trustedzones that need no CAS, run by AUTO with Polygon Amoy PoX 1.0",
     "RPC_URL", "https://polygon-amoy-bor-rpc.publicnode.com", "MINIMUM_GAS_AT_START", "100000000000000000"),
]
# The installer's reading of a networks.ini in the working directory, run in
# a function with the arrays choose_network declares: it prints, for each
# section the arrays hold, its section and their values.
MENU_PROGRAM = """read_menu() {{
    local ini_file="networks.ini"
    declare -A networks shortnames descriptions rpc_vars rpc_defaults gas_vars gas_defaults
{reading}
    for key in $(printf '%s\\n' "${{!networks[@]}}" "${{!shortnames[@]}}" "${{!descriptions[@]}}" \\
                 "${{!rpc_vars[@]}}" "${{!gas_vars[@]}}" | sort -nu); do
        printf '%s|%s|%s|%s|%s|%s|%s|%s\\n' "$key" "${{networks[$key]}}" "${{shortnames[$key]}}" \\
            "${{descriptions[$key]}}" "${{rpc_vars[$key]}}" "${{rpc_defaults[$key]}}" "${{gas_vars[$key]}}" \\
            "${{gas_defaults[$key]}}"
    done
}}
read_menu
"""
# A section of the table: IoTeX's, from its header to its blank line.
IOTEX_SECTION_START = "[5]\n"


def installer_reading() -> str:
    """The lines of etny-node-installer.sh choose_network that read
    networks.ini: its loop over the file's lines."""
    lines = INSTALLER.read_text(encoding="utf-8").splitlines()
    start = [index for index, line in enumerate(lines) if line.startswith("    # Parse the ini file")][0]
    end = lines.index('    done < "$ini_file"', start)
    return "\n".join(lines[start:end + 1])


def table_text() -> str:
    return config.NETWORKS_TABLE.read_text(encoding="utf-8")


def table_with(tmp_path, text, name="networks.ini") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def replaced(old, new) -> str:
    """The table's text with its first `old` replaced by `new`."""
    text = table_text()
    assert old in text, old
    return text.replace(old, new, 1)


def line_number(text, line) -> int:
    return text.splitlines().index(line) + 1


def iotex_without(key) -> str:
    """The table's text without the line of `key` in IoTeX's section."""
    text = table_text()
    start = text.index(IOTEX_SECTION_START)
    end = text.index("\n\n", start)
    section = text[start:end].split("\n")
    kept = [line for line in section if not line.startswith(f"{key}=")]
    assert len(kept) == len(section) - 1, key
    return text[:start] + "\n".join(kept) + text[end:]


def test_the_table_holds_every_network_with_the_values_of_3823():
    assert config.network_table == config.load_table(config.NETWORKS_TABLE)
    assert sorted(config.network_table) == sorted(name.upper() for name in RECORD["networks"])
    for name, recorded in RECORD["networks"].items():
        row = config.network_table[name.upper()].fields
        for field in fields(config.NetworkConfig):
            if field.name == "name" or field.name not in recorded:
                continue
            if field.name in config.RELEASE_FIELDS or field.default is MISSING:
                assert row[field.name] == recorded[field.name], (name, field.name)
            elif field.name in row:
                assert row[field.name] == recorded[field.name] != field.default, (name, field.name)
            else:
                assert recorded[field.name] == field.default, (name, field.name)


# The network defaults of PoX 2.0 matching's fields the table holds, each
# beside the code's default it differs from.
MATCHING_OWN = {
    ("BLOXBERG_TESTNET", "claim_ahead_blocks"): 2, ("BLOXBERG_TESTNET_UNSAFE", "claim_ahead_blocks"): 2,
    ("BLOXBERG_TESTNET", "beat_gas_allowance"): 690000, ("BLOXBERG_TESTNET_UNSAFE", "beat_gas_allowance"): 690000,
    ("BLOXBERG_TESTNET", "matching_page_entries"): 650, ("BLOXBERG_TESTNET_UNSAFE", "matching_page_entries"): 650,
    ("LITVM_LITEFORGE", "matching_page_entries"): 1450, ("LITVM_LITEFORGE_UNSAFE", "matching_page_entries"): 1450,
}


def test_the_networks_own_defaults_are_the_relay_budget_of_amoy_and_the_logs_chunk_of_liteforge():
    defaults = {f.name: f.default for f in fields(config.NetworkConfig)}
    own = {(name, field) for name, row in config.network_table.items() for field in row.fields
           if defaults[field] is not MISSING}
    assert own == {("POLYGON_AMOY", "esr_relay_gas_budget_wei"), ("POLYGON_AMOY_UNSAFE", "esr_relay_gas_budget_wei"),
                   ("LITVM_LITEFORGE", "logs_chunk_blocks"), ("LITVM_LITEFORGE_UNSAFE", "logs_chunk_blocks"),
                   *MATCHING_OWN}
    for (name, field), value in MATCHING_OWN.items():
        assert config.network_table[name].fields[field] == value != defaults[field], (name, field)


def test_a_release_fact_with_a_default_in_code_takes_it_where_a_section_states_none(tmp_path):
    """beat_gas_allowance, matching_page_entries and probe_image: a section
    without their line loads, and the field takes the code's default; every
    other release fact has no default in code, so a section must state it."""
    defaults = {f.name: f.default for f in fields(config.NetworkConfig)}
    defaulted = [name for name in config.RELEASE_FIELDS if defaults[name] is not MISSING]
    assert defaulted == ["beat_gas_allowance", "matching_page_entries", "probe_image"]
    text = replaced("BEAT_GAS_ALLOWANCE=690000\nMATCHING_PAGE_ENTRIES=650\n", "")
    row = config.load_table(table_with(tmp_path, text))["BLOXBERG_TESTNET"].fields
    assert "beat_gas_allowance" not in row and "matching_page_entries" not in row
    assert config.network_table["BLOXBERG_TESTNET_UNSAFE"].fields["beat_gas_allowance"] == 690000


def test_the_tables_addresses_are_those_of_3823():
    for key, table in ADDRESS_TABLES.items():
        held = {name: row.addresses[key] for name, row in config.network_table.items() if key in row.addresses}
        assert held == RECORD["address_tables"][table], key


def test_the_table_is_the_file_beside_node_whatever_the_working_directory(tmp_path):
    assert config.NETWORKS_TABLE == REPOSITORY / "networks.ini"
    # A networks.ini in the working directory is not read.
    table_with(tmp_path, "[1]\nshortname=NONE\n")
    program = ("import sys, types\n"
               "sys.modules['dependency_manager'] = types.SimpleNamespace(check_dependencies=lambda: None)\n"
               "sys.path.insert(0, sys.argv[1])\n"
               "import config\n"
               "print(config.NETWORKS_TABLE)\n"
               "print(len(config.network_table))\n")
    done = subprocess.run([sys.executable, "-c", program, str(NODE)], cwd=tmp_path, capture_output=True, text=True,
                          timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [str(REPOSITORY / "networks.ini"), "15"]


def test_an_import_with_a_table_that_lacks_a_network_stops_naming_the_file_and_the_network(tmp_path):
    # config.py at node/ of a directory whose networks.ini has no section of
    # POLYGON_AMOY_UNSAFE; its other modules are this checkout's.
    (tmp_path / "node").mkdir()
    (tmp_path / "node" / "config.py").write_bytes((NODE / "config.py").read_bytes())
    text = table_text()
    table_with(tmp_path, text[:text.index("[POLYGON_AMOY_UNSAFE]")])
    program = ("import sys, types\n"
               "sys.modules['dependency_manager'] = types.SimpleNamespace(check_dependencies=lambda: None)\n"
               "sys.path[0:0] = [sys.argv[1], sys.argv[2]]\n"
               "import config\n")
    done = subprocess.run([sys.executable, "-c", program, str(tmp_path / "node"), str(NODE)], cwd=tmp_path,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode != 0
    assert f"{tmp_path / 'networks.ini'}: no section names POLYGON_AMOY_UNSAFE" in done.stderr


@pytest.mark.parametrize("character", list(config.TABLE_REFUSED_CHARACTERS))
def test_a_line_holding_a_character_the_installer_cuts_or_breaks_on_is_refused(tmp_path, character):
    text = replaced("TOKEN_NAME=ECLD\n", f"TOKEN_NAME=EC{character}LD\n")
    path = table_with(tmp_path, text)
    number = line_number(text, f"TOKEN_NAME=EC{character}LD")
    with pytest.raises(EnvironmentError, match=f"line {number}: holds one of"):
        config.load_table(path)


def test_a_comment_may_hold_those_characters(tmp_path):
    path = table_with(tmp_path, replaced("[1]\n", "; a # b ' c \" d \\ e\n  # f ; g\n[1]\n"))
    assert config.load_table(path) == config.network_table


def test_a_table_that_cannot_be_read_is_refused(tmp_path):
    with pytest.raises(EnvironmentError, match="absent.ini: the table of networks cannot be read"):
        config.load_table(tmp_path / "absent.ini")


@pytest.mark.parametrize("old, new, offset, message", [
    ("CHAIN_ID=137\n", "CHAIN_ID 137\n", 0, "neither a section nor KEY=value in a section"),
    ("CHAIN_ID=137\n", "=137\n", 0, "neither a section nor KEY=value in a section"),
    ("[1]\n", "CHAIN_ID=137\n[1]\n", 0, "neither a section nor KEY=value in a section"),
    ("[2]\n", "[1]\n", 0, "section \\[1\\] stands twice"),
    ("CHAIN_ID=137\n", "CHAIN_ID=137\nCHAIN_ID=137\n", 1, "key CHAIN_ID stands twice in its section"),
    ("CHAIN_ID=137\n", "CHAIN=137\n", 0, "unknown key CHAIN"),
    ("CHAIN_ID=137\n", "NAME=137\n", 0, "unknown key NAME"),
    ("CHAIN_ID=137\n", "chain_id=137\n", 0, "unknown key chain_id"),
    ("CHAIN_ID=137\n", "CHAIN_ID=13x7\n", 0, "CHAIN_ID '13x7' is no int"),
    ("EIP1559=True\n", "EIP1559=maybe\n", 0, "EIP1559 'maybe' is no bool"),
])
def test_a_malformed_line_is_refused_naming_it(tmp_path, old, new, offset, message):
    """`new` in place of the table's first `old`; the line refused is the
    `offset`-th of `new`."""
    path = table_with(tmp_path, replaced(old, new))
    number = table_text()[:table_text().index(old)].count("\n") + 1 + offset
    with pytest.raises(EnvironmentError, match=f"{path.name} line {number}: {message}"):
        config.load_table(path)


@pytest.mark.parametrize("old, new, message", [
    ("shortname=POLYGON_MAINNET\n", "shortname=POLYGON_MAINNET_X\n",
     "section \\[1\\]: its shortname 'POLYGON_MAINNET_X' names no network of config.NETWORKS"),
    ("shortname=POLYGON_MAINNET\n", "", "section \\[1\\]: its shortname '' names no network of config.NETWORKS"),
    ("shortname=POLYGON_AMOY_UNSAFE\n", "shortname=POLYGON_AMOY\n",
     "section \\[POLYGON_AMOY_UNSAFE\\]: another section names POLYGON_AMOY"),
])
def test_a_section_naming_no_network_or_another_sections_is_refused(tmp_path, old, new, message):
    path = table_with(tmp_path, replaced(old, new))
    with pytest.raises(EnvironmentError, match=f"{path.name} {message}"):
        config.load_table(path)


def test_a_table_without_a_networks_section_is_refused(tmp_path):
    text = table_text()
    path = table_with(tmp_path, text[:text.index("# Polygon Amoy UNSAFE")])
    with pytest.raises(EnvironmentError, match="networks.ini: no section names POLYGON_AMOY_UNSAFE"):
        config.load_table(path)


@pytest.mark.parametrize("field", [f.name for f in fields(config.NetworkConfig) if f.name != "name"
                                   and f.default is MISSING])
def test_a_section_lacking_a_release_fact_or_a_field_without_a_default_is_refused(tmp_path, field):
    path = table_with(tmp_path, iotex_without(field.upper()))
    with pytest.raises(EnvironmentError, match=f"section \\[5\\]: IOTEX_TESTNET lacks {field.upper()}$"):
        config.load_table(path)


def test_the_installer_reads_the_menu_it_read_at_7e46eaa(bash, tmp_path):
    reading = installer_reading()
    # The installer's rule: the section lines and the five keys alone, each
    # cut at ';' or '#' and passed through xargs; the numbered sections alone.
    for line in ("""\\[*|name=*|shortname=*|description=*|RPC_URL=*|MINIMUM_GAS_AT_START=*) ;;""",
                 """line=$(echo "$line" | sed 's/[;#].*$//' | xargs)""",
                 """if [[ "$current_section" =~ ^[0-9]+$ ]]; then""",
                 """if [[ "$key" == "name" ]]; then""", """elif [[ "$key" == "shortname" ]]; then""",
                 """elif [[ "$key" == "description" ]]; then""", """elif [[ "$key" == "RPC_URL" ]]; then""",
                 """elif [[ "$key" == "MINIMUM_GAS_AT_START" ]]; then"""):
        assert line in reading, line
    table_with(tmp_path, table_text())
    program = MENU_PROGRAM.format(reading=reading).encode("utf-8")
    done = subprocess.run([bash, "-s"], input=program, cwd=tmp_path, capture_output=True, timeout=120)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    menu = [tuple(line.split("|")) for line in done.stdout.decode("utf-8").splitlines()]
    # The menu of 7e46eaa but for the names of the seven networks that end in
    # their generation words.
    assert menu == [(choice, NAMED.get(choice, name), *others) for choice, name, *others in MENU_7E46EAA]


# The menu's names that end in a generation word, by choice.
NAMED = {
    "1": "Polygon Mainnet (ECLD) PoX 1.0, polygon_pox10",
    "2": "Polygon Amoy PoX 2.0, polygon_amoy_pox20",
    "3": "bloxberg Mainnet (ETNY) PoX 1.0, bloxberg_pox10",
    "4": "bloxberg Testnet PoX 2.0, bloxberg_testnet_pox20",
    "8": "bloxberg Testnet PoX 2.0 UNSAFE (no CAS: for EPID-only and SGX1 platforms), bloxberg_testnet_unsafe_pox20",
    "11": "bloxberg Testnet PoX 1.0 (testnet copy of the bloxberg Mainnet PoX 1.0 contracts), bloxberg_testnet_pox10",
    "12": "Polygon Amoy PoX 1.0 (testnet copy of the Polygon Mainnet PoX 1.0 contracts), polygon_amoy_pox10",
}
