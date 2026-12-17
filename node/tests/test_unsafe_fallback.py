"""The selection of 3.8.21 and the -unsafe fallback. "all", "auto", no
--network select the mainnets and the testnet copies of PoX 1.0
(config.DEFAULT_NETWORKS), each copy with its -unsafe twin
(config.with_unsafe_twins), joined into one handle (config.join_unsafe_twins)
that sends its heartbeat to the copy's heartbeat contract; the legacy name
"testnet" selects bloxberg_testnet_pox10 with its twin. A twin whose chain,
protocol contract or heartbeat contract is not its network's is left out
there with a warning, and stops the start when the list of network names
names both. The PoX 2.0 testnets, their -unsafe twins and iotex_testnet run
only when named; a list of network names, "openbeta" and the legacy mainnet
names select what they selected in 3.8.20. On a platform that runs the
-unsafe trustedzones alone (utils.unsafe_only_platform, over the test images
of the handles past their gas wait) a handle without an -unsafe trustedzone
stops: no heartbeat, no DP request, no integration test, until the decision
is made again at the next start of the threads; the joined copies run their
-unsafe trustedzones, place the requests naming them and send their
heartbeat to the copies' heartbeat contracts. A joined handle waits for its
network's minimum gas on its network's chain and wallet, and a network that
ends its handle is restarted on its own thread. The installer's AUTO menu
says what the agent's AUTO runs and its gas check reads those networks."""
import argparse
import importlib.util
import logging
import os
import subprocess
import sys
import threading
import time
from dataclasses import MISSING, fields
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

import config
from utils import unsafe_only_platform
from test_installer_network_line import bash  # noqa: F401 (the fixture)
from test_pox10_testnets import AMOY_COPY_STORAGE, NOW, Chain, Sent, serving

NODE = Path(__file__).resolve().parents[1]
REPOSITORY = NODE.parent
GWEI = 10**9
NODE_ADDRESS = Web3.to_checksum_address("0x" + "11" * 20)
# A private key of no wallet, for the -k argument of a handle built in a test.
TEST_KEY = "11" * 32

# Each network with an -unsafe twin, and the twin.
TWINS = {"polygon_amoy": "polygon_amoy_unsafe", "polygon_amoy_pox10": "polygon_amoy_pox10_unsafe",
         "bloxberg_testnet": "bloxberg_testnet_unsafe", "bloxberg_testnet_pox10": "bloxberg_testnet_pox10_unsafe",
         "ethereum_sepolia": "ethereum_sepolia_unsafe", "litvm_liteforge": "litvm_liteforge_unsafe"}
# The testnet copies of PoX 1.0 and their twins, which the automatic
# selections join.
COPY_TWINS = {"polygon_amoy_pox10": "polygon_amoy_pox10_unsafe",
              "bloxberg_testnet_pox10": "bloxberg_testnet_pox10_unsafe"}
# The networks "all", "auto" and no --network select, by the name of their
# handle.
HANDLES_DEFAULT = ["polygon_mainnet", "polygon_amoy_pox10", "bloxberg_mainnet", "bloxberg_testnet_pox10"]
# The networks run only when a list of network names names them: the PoX 2.0
# testnets, their -unsafe twins and iotex_testnet.
NAMED_ONLY = ["polygon_amoy", "polygon_amoy_unsafe", "bloxberg_testnet", "bloxberg_testnet_unsafe", "iotex_testnet",
              "ethereum_sepolia", "ethereum_sepolia_unsafe", "litvm_liteforge", "litvm_liteforge_unsafe"]
# Each copy's heartbeat contract and chain.
COPY_HEARTBEATS = {"bloxberg_testnet_pox10": "0x4426C87484038F9B720a6012A1191DA73bDa0ad3",
                   "polygon_amoy_pox10": "0x937F74419E31c1200e86B6D2439D9f12b3Fa12c9"}
COPY_CHAINS = {"bloxberg_testnet_pox10": 8995, "polygon_amoy_pox10": 80002}
# bloxberg_testnet_pox10 joined with bloxberg_testnet_pox10_unsafe.
JOINED_TRUSTEDZONES = ("etny-pynithy-testnet-pox10,etny-nodenithy-testnet-pox10,"
                       "etny-pynithy-testnet-pox10-unsafe:sgx,etny-nodenithy-testnet-pox10-unsafe:sgx")
JOINED_TESTS = "etny-pynithy-testnet-pox10,etny-pynithy-testnet-pox10-unsafe,etny-nodenithy-testnet-pox10-unsafe"
# polygon_amoy_pox10 joined with polygon_amoy_pox10_unsafe.
JOINED_AMOY_TRUSTEDZONES = ("ecld-pynithy-amoy-pox10,ecld-nodenithy-amoy-pox10,"
                            "ecld-pynithy-amoy-pox10-unsafe:sgx,ecld-nodenithy-amoy-pox10-unsafe:sgx")
JOINED_AMOY_TESTS = "ecld-pynithy-amoy-pox10,ecld-pynithy-amoy-pox10-unsafe,ecld-nodenithy-amoy-pox10-unsafe"


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path."""
    spec = importlib.util.spec_from_file_location("etny_node_unsafe_fallback", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def handles(monkeypatch, words, environment=None):
    """{name: NetworkConfig} config.parse_networks gives for the agent's
    arguments -k and, unless `words` is None, -n `words`, from
    config.network_table and an environment holding `environment`."""
    monkeypatch.setattr(os, "environ", dict(environment or {}))
    families = list(config.NETWORKS.keys())
    parser = config.parse_arguments(families)
    arguments, _ = parser.parse_known_args(["-k", "none"] + ([] if words is None else ["-n", *words]))
    return {network.name: network for network in config.parse_networks(arguments, parser, families)}


def file_value(network, field):
    """The value networks.ini gives `network`'s NetworkConfig field `field`
    (its key)."""
    return config.network_table[network.upper()].fields[field.lower()]


def unsafe_trustedzones(network):
    return [name for name in config.trustedzone_requirements(network.trustedzone_images) if name.endswith("-unsafe")]


# --- selection -------------------------------------------------------------

def network_named(name, **values):
    """A NetworkConfig of `name` holding the shared fields `values` (chain
    8995, protocol contract 0x..01 and heartbeat 0x..02 by default)."""
    return SimpleNamespace(name=name, chain_id=values.get("chain_id", 8995),
                           contract_address=values.get("contract_address", "0x" + "01" * 20),
                           heartbeat_contract_address=values.get("heartbeat_contract_address", "0x" + "02" * 20))


def test_with_unsafe_twins_adds_each_twin_after_its_network_once():
    def names(networks):
        return [network.name for network in config.with_unsafe_twins(
            [network_named(name) for name in networks], network_named)]

    assert names(["polygon_mainnet", "polygon_amoy_pox10", "bloxberg_mainnet", "bloxberg_testnet_pox10"]) == [
        "polygon_mainnet", "polygon_amoy_pox10", "polygon_amoy_pox10_unsafe", "bloxberg_mainnet",
        "bloxberg_testnet_pox10", "bloxberg_testnet_pox10_unsafe"]
    assert names(["bloxberg_testnet_pox10", "bloxberg_testnet_pox10_unsafe"]) == [
        "bloxberg_testnet_pox10", "bloxberg_testnet_pox10_unsafe"]
    assert names(["polygon_amoy", "iotex_testnet"]) == ["polygon_amoy", "polygon_amoy_unsafe", "iotex_testnet"]
    assert names([]) == []


@pytest.mark.parametrize("field, value, what", [
    ("chain_id", 8996, "chain"),
    ("contract_address", "0x" + "ab" * 20, "protocol contract"),
    ("heartbeat_contract_address", "0x" + "ab" * 20, "heartbeat contract"),
])
def test_with_unsafe_twins_leaves_out_a_twin_of_another_chain_or_contract_and_warns(caplog, field, value, what):
    caplog.set_level(logging.WARNING)
    copy = network_named("bloxberg_testnet_pox10")

    def load(name):
        return network_named(name, **{field: value})

    assert [n.name for n in config.with_unsafe_twins([copy], load)] == ["bloxberg_testnet_pox10"]
    assert caplog.messages == [
        f"bloxberg_testnet_pox10_unsafe does not run with bloxberg_testnet_pox10: its {what} "
        f"(BLOXBERG_TESTNET_POX10_UNSAFE_{field.upper()} {value}) is not bloxberg_testnet_pox10's "
        f"({getattr(copy, field)})"]
    # An address in another letter case is the same address.
    upper = network_named("bloxberg_testnet_pox10", contract_address="0x" + "AB" * 20,
                          heartbeat_contract_address="0x" + "CD" * 20)
    lower = network_named("bloxberg_testnet_pox10_unsafe", contract_address="0x" + "ab" * 20,
                          heartbeat_contract_address="0x" + "cd" * 20)
    assert config.twin_mismatch(upper, lower) is None
    assert config.twin_mismatch(copy, load("bloxberg_testnet_pox10_unsafe")) == (field, what)


def test_the_default_networks_are_the_mainnets_and_the_copies_of_pox_10():
    assert config.DEFAULT_NETWORKS == ("polygon_mainnet", "bloxberg_mainnet", "bloxberg_testnet_pox10",
                                       "polygon_amoy_pox10")
    assert set(config.DEFAULT_NETWORKS) <= set(config.available_networks())
    for name in config.DEFAULT_NETWORKS:
        assert not config.is_unsafe_network(name)
    assert {config.unsafe_twin(name) for name in config.DEFAULT_NETWORKS} == {None, *COPY_TWINS.values()}


@pytest.mark.parametrize("words", [None, ["all"], ["ALL"], ["auto"], ["AUTO"]],
                         ids=["none", "all", "ALL", "auto", "AUTO"])
def test_all_auto_and_the_default_select_the_mainnets_and_the_copies_each_joined_with_its_twin(monkeypatch, words):
    selected = handles(monkeypatch, words)
    assert list(selected) == HANDLES_DEFAULT
    for name, network in selected.items():
        twin = COPY_TWINS.get(name)
        if twin is None:
            assert unsafe_trustedzones(network) == [], name
            assert network.trustedzone_images == file_value(name, "TRUSTEDZONE_IMAGES"), name
            continue
        assert network.trustedzone_images == (f"{file_value(name, 'TRUSTEDZONE_IMAGES')},"
                                              f"{file_value(twin, 'TRUSTEDZONE_IMAGES')}"), name
        assert network.integration_test_images == (f"{file_value(name, 'INTEGRATION_TEST_IMAGES')},"
                                                   f"{file_value(twin, 'INTEGRATION_TEST_IMAGES')}"), name
        assert unsafe_trustedzones(network), name
    assert selected["bloxberg_testnet_pox10"].trustedzone_images == JOINED_TRUSTEDZONES
    assert selected["bloxberg_testnet_pox10"].integration_test_images == JOINED_TESTS
    assert selected["polygon_amoy_pox10"].trustedzone_images == JOINED_AMOY_TRUSTEDZONES
    assert selected["polygon_amoy_pox10"].integration_test_images == JOINED_AMOY_TESTS


@pytest.mark.parametrize("words", [None, ["all"], ["auto"], ["testnet"], ["openbeta"], ["bloxberg"], ["polygon"]],
                         ids=lambda value: " ".join(value) if value else "none")
def test_no_word_selects_a_pox_20_testnet_its_twin_or_iotex(monkeypatch, words):
    selected = handles(monkeypatch, words)
    assert not set(selected) & set(NAMED_ONLY), words
    # Each trustedzone a word's handles run is a mainnet's or a copy's.
    for network in selected.values():
        for image in config.trustedzone_requirements(network.trustedzone_images):
            assert "pox10" in image or network.name.endswith("_mainnet"), (network.name, image)


def test_the_legacy_name_testnet_joins_bloxberg_testnet_pox10_unsafe(monkeypatch):
    selected = handles(monkeypatch, ["testnet"])
    assert list(selected) == ["bloxberg_testnet_pox10"]
    assert selected["bloxberg_testnet_pox10"].trustedzone_images == JOINED_TRUSTEDZONES
    assert selected["bloxberg_testnet_pox10"].integration_test_images == JOINED_TESTS
    assert selected["bloxberg_testnet_pox10"].heartbeat_contract_address == COPY_HEARTBEATS["bloxberg_testnet_pox10"]


@pytest.mark.parametrize("words, names", [
    (["openbeta"], ["polygon_mainnet", "bloxberg_mainnet"]),
    (["bloxberg"], ["bloxberg_mainnet"]),
    (["polygon"], ["polygon_mainnet"]),
    (["bloxberg_mainnet", "polygon_mainnet"], ["bloxberg_mainnet", "polygon_mainnet"]),
    (["bloxberg_testnet_pox10", "polygon_amoy_pox10"], ["bloxberg_testnet_pox10", "polygon_amoy_pox10"]),
], ids=" ".join)
def test_the_mainnet_selections_and_the_copies_named_alone_hold_no_unsafe_trustedzone(monkeypatch, words, names):
    selected = handles(monkeypatch, words)
    assert list(selected) == names
    for name, network in selected.items():
        assert unsafe_trustedzones(network) == [], name


@pytest.mark.parametrize("name", NAMED_ONLY)
def test_a_network_run_only_when_named_runs_under_its_own_name(monkeypatch, name):
    network = handles(monkeypatch, [name])[name]
    assert network.trustedzone_images == file_value(name, "TRUSTEDZONE_IMAGES")
    assert network.integration_test_images == file_value(name, "INTEGRATION_TEST_IMAGES")


@pytest.mark.parametrize("name", list(TWINS) + ["iotex_testnet"])
def test_a_list_of_names_selects_no_twin_it_does_not_name(monkeypatch, name):
    network = handles(monkeypatch, [name])[name]
    assert network.trustedzone_images == file_value(name, "TRUSTEDZONE_IMAGES")
    assert network.integration_test_images == file_value(name, "INTEGRATION_TEST_IMAGES")
    assert unsafe_trustedzones(network) == []


@pytest.mark.parametrize("name, twin", TWINS.items())
def test_a_list_naming_a_twin_runs_it_alone_or_joined(monkeypatch, name, twin):
    alone = handles(monkeypatch, [twin])
    assert list(alone) == [twin]
    assert alone[twin].trustedzone_images == file_value(twin, "TRUSTEDZONE_IMAGES")
    together = handles(monkeypatch, [name, twin])
    assert list(together) == [name]
    assert together[name].trustedzone_images == (f"{file_value(name, 'TRUSTEDZONE_IMAGES')},"
                                                 f"{file_value(twin, 'TRUSTEDZONE_IMAGES')}")


# --- the twins of the copies of PoX 1.0 ------------------------------------

@pytest.mark.parametrize("copy, twin, trustedzones", [
    ("bloxberg_testnet_pox10", "bloxberg_testnet_pox10_unsafe",
     ["etny-pynithy-testnet-pox10-unsafe", "etny-nodenithy-testnet-pox10-unsafe"]),
    ("polygon_amoy_pox10", "polygon_amoy_pox10_unsafe",
     ["ecld-pynithy-amoy-pox10-unsafe", "ecld-nodenithy-amoy-pox10-unsafe"]),
])
def test_a_copys_twin_loads_from_the_release_file_with_the_copys_values_but_its_trustedzones(monkeypatch, copy, twin,
                                                                                              trustedzones):
    copy_row, twin_row = config.network_table[copy.upper()], config.network_table[twin.upper()]
    assert set(twin_row.fields) == set(copy_row.fields)
    assert {key for key in twin_row.fields if twin_row.fields[key] != copy_row.fields[key]} == {
        "trustedzone_images", "integration_test_images"}
    assert twin_row.addresses == copy_row.addresses
    loaded = handles(monkeypatch, [twin])[twin]
    alone = handles(monkeypatch, [copy])[copy]
    differing = {field for field in vars(loaded) if getattr(loaded, field) != getattr(alone, field)}
    assert differing == {"name", "trustedzone_images", "integration_test_images"}
    assert config.trustedzone_requirements(loaded.trustedzone_images) == {name: "sgx" for name in trustedzones}
    assert config.integration_test_images(loaded) == trustedzones
    config.check_trustedzone_names(loaded)
    assert config.twin_mismatch(alone, loaded) is None
    assert loaded.heartbeat_contract_address == COPY_HEARTBEATS[copy]
    assert loaded.network_type == "MAINNET"


def test_the_twins_registries_are_their_copies():
    for table in (config.cas_session_registry_addresses, config.validator_registry_addresses,
                  config.ipfs_endpoints_addresses):
        for prefix in ("BLOXBERG_TESTNET_POX10_UNSAFE", "POLYGON_AMOY_POX10_UNSAFE"):
            assert prefix not in table
    # Neither twin has a default of its own for a defaulted field.
    defaulted = {f.name for f in fields(config.NetworkConfig) if f.default is not MISSING}
    for prefix in ("BLOXBERG_TESTNET_POX10_UNSAFE", "POLYGON_AMOY_POX10_UNSAFE"):
        assert not defaulted & set(config.network_table[prefix].fields)
    assert (config.esr_contract_addresses["BLOXBERG_TESTNET_POX10_UNSAFE"]
            == config.esr_contract_addresses["BLOXBERG_TESTNET_POX10"] == "0x0Ea1728EAE108FD3B9340ae91451348E2Cc6b4E4")
    assert "POLYGON_AMOY_POX10_UNSAFE" not in config.esr_contract_addresses


# --- the twins' heartbeat --------------------------------------------------

@pytest.mark.parametrize("name, twin", TWINS.items())
def test_each_twin_names_its_networks_heartbeat_contract_in_the_release_file(name, twin):
    assert file_value(twin, "HEARTBEAT_CONTRACT_ADDRESS") == file_value(name, "HEARTBEAT_CONTRACT_ADDRESS")


OTHER_ADDRESS = "0x" + "ab" * 20
# (key of bloxberg_testnet_pox10_unsafe in networks.ini, its value in a table
# of the test's, what it names, bloxberg_testnet_pox10's value).
DIFFERING = [
    ("CHAIN_ID", "8996", "chain", "8995"),
    ("CONTRACT_ADDRESS", OTHER_ADDRESS, "protocol contract", "0x69A7bEB5Da2d3dA711d52E491D71e51296b08745"),
    ("HEARTBEAT_CONTRACT_ADDRESS", OTHER_ADDRESS, "heartbeat contract", COPY_HEARTBEATS["bloxberg_testnet_pox10"]),
]


def twin_table(monkeypatch, tmp_path, key, value):
    """config.network_table in place of the release's: networks.ini with
    bloxberg_testnet_pox10_unsafe's `key` at `value`, read by
    config.load_table."""
    text = config.NETWORKS_TABLE.read_text(encoding="utf-8")
    start = text.index("shortname=BLOXBERG_TESTNET_POX10_UNSAFE\n")
    end = text.index("\n\n", start)
    section = text[start:end].split("\n")
    changed = [f"{key}={value}" if line.startswith(f"{key}=") else line for line in section]
    assert changed != section, key
    path = tmp_path / "networks.ini"
    path.write_text(text[:start] + "\n".join(changed) + text[end:], encoding="utf-8", newline="\n")
    monkeypatch.setattr(config, "network_table", config.load_table(path))


@pytest.mark.parametrize("variable, value, what, own", DIFFERING, ids=[row[0] for row in DIFFERING])
def test_naming_both_networks_with_a_differing_twin_stops_the_start(monkeypatch, tmp_path, variable, value, what,
                                                                    own):
    twin_table(monkeypatch, tmp_path, variable, value)
    with pytest.raises(EnvironmentError, match=f"bloxberg_testnet_pox10_unsafe must name the {what} of "
                                               f"bloxberg_testnet_pox10 \\({own}\\), not {value}"):
        handles(monkeypatch, ["bloxberg_testnet_pox10", "bloxberg_testnet_pox10_unsafe"])


@pytest.mark.parametrize("words", [None, ["all"], ["auto"], ["testnet"]],
                         ids=lambda value: " ".join(value) if value else "none")
@pytest.mark.parametrize("variable, value, what, own", DIFFERING, ids=[row[0] for row in DIFFERING])
def test_a_differing_twin_is_left_out_of_the_automatic_selections_with_a_warning(monkeypatch, caplog, tmp_path, words,
                                                                                 variable, value, what, own):
    caplog.set_level(logging.WARNING)
    twin_table(monkeypatch, tmp_path, variable, value)
    selected = handles(monkeypatch, words)
    copy = selected["bloxberg_testnet_pox10"]
    assert copy.trustedzone_images == file_value("bloxberg_testnet_pox10", "TRUSTEDZONE_IMAGES")
    assert unsafe_trustedzones(copy) == []
    assert caplog.messages == [f"bloxberg_testnet_pox10_unsafe does not run with bloxberg_testnet_pox10: its {what} "
                               f"(BLOXBERG_TESTNET_POX10_UNSAFE_{variable} {value}) is not bloxberg_testnet_pox10's "
                               f"({own})"]
    # The other copy keeps its twin.
    if "polygon_amoy_pox10" in selected:
        assert unsafe_trustedzones(selected["polygon_amoy_pox10"])


def test_a_twin_selected_alone_keeps_its_own_heartbeat_contract(monkeypatch, tmp_path):
    twin_table(monkeypatch, tmp_path, "HEARTBEAT_CONTRACT_ADDRESS", OTHER_ADDRESS)
    alone = handles(monkeypatch, ["bloxberg_testnet_pox10_unsafe"])
    assert alone["bloxberg_testnet_pox10_unsafe"].heartbeat_contract_address == OTHER_ADDRESS


# --- the unsafe-only rule --------------------------------------------------

CAS_MAINNET = "etny-pynithy"
CAS_COPY = "etny-pynithy-testnet-pox10"
UNSAFE = "etny-pynithy-testnet-pox10-unsafe"
IMAGES = [CAS_MAINNET, CAS_COPY, UNSAFE]
FAILED = (1, 200.0)


def test_unsafe_only_when_every_cas_test_failed_and_an_unsafe_one_passed():
    assert unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_MAINNET: FAILED, CAS_COPY: (3, 150.0)}, 100.0)


def test_not_unsafe_only_while_a_cas_test_passes():
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm", CAS_COPY: "Qm"}, {CAS_MAINNET: FAILED}, 100.0)
    # A pass stands over an earlier failure count.
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm", CAS_MAINNET: "Qm"},
                                    {CAS_MAINNET: FAILED, CAS_COPY: FAILED}, 100.0)


def test_not_unsafe_only_while_a_cas_test_has_not_completed():
    # Never run (an unfunded network's handle runs none), or marked to run
    # again with no failure (a stale pass).
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_COPY: FAILED}, 100.0)
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_MAINNET: (0, 0.0), CAS_COPY: FAILED}, 100.0)


def test_not_unsafe_only_while_a_failed_cas_test_is_due_again():
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_MAINNET: (2, 100.0), CAS_COPY: FAILED}, 100.0)
    assert unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_MAINNET: (2, 100.5), CAS_COPY: FAILED}, 100.0)


def test_not_unsafe_only_without_a_passed_unsafe_test():
    retry = {CAS_MAINNET: FAILED, CAS_COPY: FAILED, UNSAFE: FAILED}
    assert not unsafe_only_platform(IMAGES, {}, retry, 100.0)
    assert not unsafe_only_platform([CAS_MAINNET, CAS_COPY], {}, retry, 100.0)
    # A pass of an image no handle tests does not count.
    assert not unsafe_only_platform([CAS_MAINNET, CAS_COPY], {UNSAFE: "Qm"}, retry, 100.0)


def test_a_platform_of_unsafe_tests_alone_is_unsafe_only_once_one_passed():
    assert unsafe_only_platform([UNSAFE, "etny-nodenithy-testnet-pox10-unsafe"], {UNSAFE: "Qm"}, {}, 100.0)
    assert not unsafe_only_platform([UNSAFE], {}, {UNSAFE: FAILED}, 100.0)


@pytest.fixture
def platform(agent, monkeypatch):
    """The agent's integration test state, empty, and the unsafe-only
    decision, cleared, for one test; the tests run (no
    SKIP_INTEGRATION_TEST)."""
    state = SimpleNamespace(passed={}, retry={})
    monkeypatch.setattr(agent, "integration_test_passed", state.passed)
    monkeypatch.setattr(agent, "integration_test_retry", state.retry)
    monkeypatch.setattr(agent, "integration_tests_settled", {})
    monkeypatch.setattr(agent, "platform_test_images", {})
    monkeypatch.setattr(agent, "unsafe_only_decided", threading.Event())
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    return state


def fail(state, *images):
    for image in images:
        state.retry[image] = (1, time.monotonic() + 600)


def counted(agent, networks):
    """The decision cleared and the handles of `networks` past their gas
    wait; the images the rule reads."""
    agent.reset_unsafe_only_decision()
    for network in networks:
        agent.count_test_images(network)
    return [image for images in agent.platform_test_images.values() for image in images]


def test_the_decision_is_made_once_and_again_at_each_start_of_the_threads(agent, monkeypatch, platform, caplog):
    caplog.set_level(logging.WARNING)
    selected = handles(monkeypatch, ["all"])
    images = counted(agent, selected.values())
    assert agent.platform_test_images == {name: config.integration_test_images(network)
                                          for name, network in selected.items()}
    provisioned = [image for image in images if not image.endswith("-unsafe")]
    assert sorted(provisioned) == ["ecld-pynithy", "ecld-pynithy-amoy-pox10", "etny-pynithy",
                                   "etny-pynithy-testnet-pox10"]
    fail(platform, *provisioned[:-1])
    platform.passed["ecld-pynithy-amoy-pox10-unsafe"] = "Qm"
    assert not agent.platform_is_unsafe_only()
    fail(platform, provisioned[-1])
    assert agent.platform_is_unsafe_only()
    assert caplog.messages.count(
        "Every integration test of a CAS-provisioned trustedzone failed and an -unsafe one passed: the platform runs "
        "the -unsafe trustedzones alone; the networks without one stop until the agent's next start or scheduler "
        "restart") == 1
    # Made, the decision holds through a later pass of a CAS test until the
    # threads start again, which makes it again.
    platform.passed[CAS_COPY] = "Qm"
    assert agent.platform_is_unsafe_only()
    counted(agent, selected.values())
    assert not agent.platform_is_unsafe_only()
    del platform.passed[CAS_COPY]
    assert agent.platform_is_unsafe_only()


def test_the_rule_reads_the_handles_past_their_gas_wait_alone(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])
    copy, mainnet = selected["bloxberg_testnet_pox10"], selected["bloxberg_mainnet"]
    fail(platform, CAS_COPY)
    platform.passed[UNSAFE] = "Qm"
    # Before any handle is past its gas wait the rule reads no image.
    counted(agent, [])
    assert agent.platform_test_images == {}
    assert not agent.platform_is_unsafe_only()
    # The mainnet waiting for gas: the copy decides alone.
    counted(agent, [copy])
    assert agent.platform_is_unsafe_only()
    # The mainnet past its gas wait with its test not run yet holds the
    # decision back; failed, it no longer does.
    counted(agent, [copy, mainnet])
    assert not agent.platform_is_unsafe_only()
    fail(platform, CAS_MAINNET)
    assert agent.platform_is_unsafe_only()
    # A handle whose construction raised leaves the rule.
    counted(agent, [copy, mainnet])
    del platform.retry[CAS_MAINNET]
    assert not agent.platform_is_unsafe_only()
    agent.forget_test_images("bloxberg_mainnet")
    assert list(agent.platform_test_images) == ["bloxberg_testnet_pox10"]
    assert agent.platform_is_unsafe_only()


def test_skip_integration_test_is_never_unsafe_only(agent, monkeypatch, platform):
    counted(agent, handles(monkeypatch, ["testnet"]).values())
    fail(platform, CAS_COPY)
    platform.passed[UNSAFE] = "Qm"
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    assert not agent.platform_is_unsafe_only()


def test_start_threads_makes_the_decision_again(agent, monkeypatch, platform):
    selected = list(handles(monkeypatch, ["testnet"]).values())
    counted(agent, selected)
    agent.unsafe_only_decided.set()
    manager = agent.TaskManager()
    monkeypatch.setattr(manager, "resilient_process", lambda network: None)
    manager.start_threads(selected)
    manager.executor.shutdown(wait=True)
    assert not agent.unsafe_only_decided.is_set()
    assert agent.platform_test_images == {}


# --- handles on an unsafe-only platform -----------------------------------

class StopOnWait(threading.Event):
    """A stop_event whose wait() records the wait and sets it, as the
    scheduler's restart does."""

    def __init__(self):
        super().__init__()
        self.waits = 0

    def wait(self, timeout=None):
        self.waits += 1
        self.set()
        return True


class Proceeded(BaseException):
    """Raised by a duty the loop reaches past the stop."""


def bare(agent, network, replication_only=False):
    """An EtnyPoXNode of `network` built without __init__."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("unsafe-fallback")
    node._EtnyPoXNode__network_config = network
    node._EtnyPoXNode__network = network.name
    node._EtnyPoXNode__address = NODE_ADDRESS
    node._EtnyPoXNode__replication_only = replication_only
    node._EtnyPoXNode__trustedzones = config.trustedzone_requirements(network.trustedzone_images)
    node._EtnyPoXNode__integration_images = config.integration_test_images(network)
    node._EtnyPoXNode__unsafe_only_stop_logged = False
    node._EtnyPoXNode__handover_drain = False
    return node


def unsafe_only(agent, monkeypatch, platform, selected):
    """The platform of `selected` made unsafe-only: every CAS test failed,
    the bloxberg copy's -unsafe pynithy passed."""
    fail(platform, *[image for image in counted(agent, selected.values()) if not image.endswith("-unsafe")])
    platform.passed[UNSAFE] = "Qm"
    assert agent.platform_is_unsafe_only()


def test_on_an_unsafe_only_platform_the_mainnets_stop_and_log_it_once(agent, monkeypatch, platform, caplog):
    caplog.set_level(logging.WARNING)
    selected = handles(monkeypatch, ["all"])
    unsafe_only(agent, monkeypatch, platform, selected)
    stopped = {name for name, network in selected.items()
               if bare(agent, network)._EtnyPoXNode__stopped_on_unsafe_only_platform()}
    assert stopped == {"polygon_mainnet", "bloxberg_mainnet"}
    mainnet = bare(agent, selected["bloxberg_mainnet"])
    for _ in range(3):
        assert mainnet._EtnyPoXNode__stopped_on_unsafe_only_platform()
    line = ("The platform runs the -unsafe trustedzones alone and this network has none: no heartbeat, DP request "
            "or integration test on it until the agent's next start or scheduler restart")
    assert caplog.messages.count(line) == len(stopped) + 1
    assert not bare(agent, selected["bloxberg_mainnet"], replication_only=True)._EtnyPoXNode__stopped_on_unsafe_only_platform()


def test_on_an_unsafe_only_platform_a_network_loaded_without_its_twin_stops(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["bloxberg_testnet_pox10", "polygon_amoy", "iotex_testnet", "polygon_amoy_pox10",
                                     "polygon_amoy_pox10_unsafe"])
    assert list(selected) == ["bloxberg_testnet_pox10", "polygon_amoy", "iotex_testnet", "polygon_amoy_pox10"]
    fail(platform, *[image for image in counted(agent, selected.values()) if not image.endswith("-unsafe")])
    platform.passed["ecld-pynithy-amoy-pox10-unsafe"] = "Qm"
    assert agent.platform_is_unsafe_only()
    stopped = {name for name, network in selected.items()
               if bare(agent, network)._EtnyPoXNode__stopped_on_unsafe_only_platform()}
    assert stopped == {"bloxberg_testnet_pox10", "polygon_amoy", "iotex_testnet"}


def test_no_handle_stops_until_the_platform_is_unsafe_only(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])
    counted(agent, selected.values())
    fail(platform, "etny-pynithy", "ecld-pynithy")
    platform.passed[UNSAFE] = "Qm"
    for network in selected.values():
        assert not bare(agent, network)._EtnyPoXNode__stopped_on_unsafe_only_platform(), network.name


def resume(agent, monkeypatch, node):
    """resume_processing of `node` under a StopOnWait stop_event; its duties
    past the stop raise Proceeded. The stop_event."""
    stop = StopOnWait()
    monkeypatch.setattr(agent, "stop_event", stop)

    def proceeded(*args, **kwargs):
        raise Proceeded

    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(get_balance=proceeded))
    node._EtnyPoXNode__scan_dp_request_cancellations = proceeded
    node._EtnyPoXNode__maybe_retry_integration_tests = proceeded
    node.add_dp_request = proceeded
    node._EtnyPoXNode__call_heart_beat = proceeded
    node.resume_processing()
    return stop


def test_a_stopped_handle_idles_until_the_restart_and_comes_back_after_a_cas_pass(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])
    unsafe_only(agent, monkeypatch, platform, selected)
    mainnet = bare(agent, selected["polygon_mainnet"])
    # Stopped: no balance read, no cancellation scan, no test, no DP request.
    stop = resume(agent, monkeypatch, mainnet)
    assert stop.waits == 1
    # The restart makes the decision again: with a CAS test passed since, the
    # platform is not unsafe-only and the handle goes on to its duties.
    platform.passed[CAS_COPY] = "Qm"
    counted(agent, selected.values())
    with pytest.raises(Proceeded):
        resume(agent, monkeypatch, bare(agent, selected["polygon_mainnet"]))
    # Without a CAS pass the restart's decision stops it again.
    del platform.passed[CAS_COPY]
    counted(agent, selected.values())
    assert resume(agent, monkeypatch, bare(agent, selected["polygon_mainnet"])).waits == 1


@pytest.mark.parametrize("copy", list(COPY_TWINS))
def test_a_joined_copy_goes_on_on_an_unsafe_only_platform(agent, monkeypatch, platform, copy):
    selected = handles(monkeypatch, ["all"])
    unsafe_only(agent, monkeypatch, platform, selected)
    with pytest.raises(Proceeded):
        resume(agent, monkeypatch, bare(agent, selected[copy]))


def test_a_stopped_handle_runs_no_integration_test_at_its_start(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])

    def started(name):
        node = bare(agent, selected[name])
        ran = []
        node._EtnyPoXNode__load_passed_integration_tests = lambda: None
        node._EtnyPoXNode__run_integration_test_if_due = lambda image: ran.append(image) or True
        node._EtnyPoXNode__run_start_integration_tests()
        assert agent.tests_settled(name).is_set()
        return ran

    counted(agent, selected.values())
    assert started("bloxberg_mainnet") == ["etny-pynithy"]
    unsafe_only(agent, monkeypatch, platform, selected)
    assert started("polygon_mainnet") == []
    assert started("bloxberg_testnet_pox10") == config.integration_test_images(selected["bloxberg_testnet_pox10"])
    assert started("bloxberg_testnet_pox10") == JOINED_TESTS.split(",")


def test_the_dp_request_loop_of_a_stopped_handle_ends_before_its_heartbeat(agent, monkeypatch, platform, tmp_path):
    selected = handles(monkeypatch, ["all"])
    mainnet = selected["bloxberg_mainnet"]
    chain = Chain(Web3.to_checksum_address(mainnet.contract_address), "v05", AMOY_COPY_STORAGE, [NOW - 60],
                  ["etny-pynithy"])
    node = serving(agent, monkeypatch, tmp_path, mainnet, chain)
    node._EtnyPoXNode__unsafe_only_stop_logged = False
    monkeypatch.setattr(agent.config, "skip_integration_test", False)

    def beat():
        raise Proceeded

    node._EtnyPoXNode__call_heart_beat = beat
    unsafe_only(agent, monkeypatch, platform, selected)
    node.process_dp_request()
    assert "sent" not in chain.events and "_getDORequestsCount" not in chain.events
    # Not stopped, the pass begins with the heartbeat.
    counted(agent, selected.values())
    platform.passed["etny-pynithy"] = "Qm"
    with pytest.raises(Proceeded):
        node.process_dp_request()


def test_a_joined_copy_places_the_request_naming_its_unsafe_trustedzone_on_an_unsafe_only_platform(
        agent, monkeypatch, platform, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    selected = handles(monkeypatch, ["all"])
    copy = selected["bloxberg_testnet_pox10"]
    # Request 0 is older than the limit, request 1 names the copy's -unsafe
    # pynithy, request 2 its CAS-provisioned nodenithy; the loop judges the
    # newest first.
    chain = Chain(Web3.to_checksum_address(copy.contract_address), "v05", AMOY_COPY_STORAGE,
                  [NOW - 2 * 86400, NOW - 3600, NOW - 60], ["x", UNSAFE, "etny-nodenithy-testnet-pox10"])
    node = serving(agent, monkeypatch, tmp_path, copy, chain)
    node._EtnyPoXNode__unsafe_only_stop_logged = False
    node._EtnyPoXNode__maybe_retry_integration_tests = lambda: None
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    unsafe_only(agent, monkeypatch, platform, selected)
    assert node._EtnyPoXNode__runnable_trustedzones() == {UNSAFE}
    with pytest.raises(Sent):
        node.process_dp_request()
    assert ("Skipping DO Request 2: etny-nodenithy-testnet-pox10 needs dcap and no dcap integration test passed on "
            "this platform") in caplog.messages
    assert chain.events[-2:] == ["_placeOrder(1, 7) built", "sent"]
    assert chain.built[0]["chainId"] == 8995


# --- the joined copies' heartbeat ------------------------------------------

@pytest.mark.parametrize("copy, fees", [
    ("bloxberg_testnet_pox10", {"gasPrice": 2_000_000, "gas": 2_000_000}),
    ("polygon_amoy_pox10", {"type": "0x2", "maxFeePerGas": 65 * GWEI, "maxPriorityFeePerGas": 32 * GWEI}),
])
def test_a_joined_copy_running_its_unsafe_trustedzones_alone_beats_on_the_copys_heartbeat_contract(
        agent, monkeypatch, platform, tmp_path, copy, fees):
    selected = handles(monkeypatch, ["all"])
    network = selected[copy]
    assert network.heartbeat_contract_address == COPY_HEARTBEATS[copy]
    assert file_value(COPY_TWINS[copy], "HEARTBEAT_CONTRACT_ADDRESS") == COPY_HEARTBEATS[copy]
    unsafe_only(agent, monkeypatch, platform, selected)
    tested_unsafe = [image for image in config.integration_test_images(network) if image.endswith("-unsafe")]
    for image in tested_unsafe:
        platform.passed[image] = "Qm"
    node = bare(agent, network)
    assert node._EtnyPoXNode__runnable_trustedzones() == set(tested_unsafe)
    assert not node._EtnyPoXNode__stopped_on_unsafe_only_platform()
    w3 = Web3()
    w3.eth.estimate_gas = lambda transaction, *args, **kwargs: 50_000
    node._EtnyPoXNode__heart_beat = w3.eth.contract(address=w3.to_checksum_address(network.heartbeat_contract_address),
                                                    abi=Path(config.heart_beat_abi_filepath).read_text())
    node._EtnyPoXNode__pox_is_20 = False
    node._EtnyPoXNode__acct = SimpleNamespace(address=NODE_ADDRESS)
    node._EtnyPoXNode__started_row_pending = None
    node.cache_config = SimpleNamespace(heart_beat_log_file_path=tmp_path / "heartbeat.etny")
    node._EtnyPoXNode__w3 = SimpleNamespace(
        eth=SimpleNamespace(get_transaction_count=lambda address: 3,
                            get_block=lambda block: SimpleNamespace(baseFeePerGas=30 * GWEI),
                            wait_for_transaction_receipt=lambda transaction, timeout: SimpleNamespace(status=1)),
        to_wei=Web3.to_wei, from_wei=Web3.from_wei)
    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=lambda seconds: None, time=time.time,
                                                       monotonic=time.monotonic))
    sent = []
    node.send_transaction = lambda transaction: sent.append(transaction) or "0xbeat"
    node._EtnyPoXNode__call_heart_beat()
    assert len(sent) == 1
    assert sent[0]["to"] == COPY_HEARTBEATS[copy]
    assert sent[0]["chainId"] == COPY_CHAINS[copy]
    assert sent[0]["from"] == NODE_ADDRESS
    assert {field: sent[0][field] for field in fees} == fees
    assert sent[0]["data"] == node._EtnyPoXNode__heart_beat.encode_abi("logCall", ["v" + config.version])
    assert (tmp_path / "heartbeat.etny").exists()


def test_a_handle_with_nothing_runnable_skips_its_heartbeat(agent, monkeypatch, platform, tmp_path):
    network = handles(monkeypatch, ["all"])["bloxberg_mainnet"]
    counted(agent, [network])
    fail(platform, "etny-pynithy")
    node = bare(agent, network)
    node.cache_config = SimpleNamespace(heart_beat_log_file_path=tmp_path / "heartbeat.etny")
    node.send_transaction = lambda transaction: pytest.fail("a heartbeat was sent")
    node._EtnyPoXNode__call_heart_beat()


# --- gas -------------------------------------------------------------------

GAS_FIELDS = ("rpc_url", "chain_id", "contract_address", "heartbeat_contract_address", "minimum_gas_at_start",
              "gas_price", "gas_limit", "max_fee_per_gas", "max_priority_fee_per_gas", "eip1559")


@pytest.mark.parametrize("name", TWINS)
def test_a_joined_handle_waits_for_its_networks_gas_on_its_networks_chain(monkeypatch, name):
    joined = handles(monkeypatch, [name, TWINS[name]])[name]
    alone = handles(monkeypatch, [name])[name]
    for field in GAS_FIELDS:
        assert getattr(joined, field) == getattr(alone, field), field
    # A minimum set on the twin alone does not move the joined handle's.
    raised = handles(monkeypatch, [name, TWINS[name]],
                     {f"{TWINS[name].upper()}_MINIMUM_GAS_AT_START": str(10**30)})[name]
    assert raised.minimum_gas_at_start == alone.minimum_gas_at_start


@pytest.mark.parametrize("copy", list(COPY_TWINS))
def test_a_joined_copy_of_the_default_selection_waits_for_the_copys_gas(monkeypatch, copy):
    joined = handles(monkeypatch, ["all"])[copy]
    alone = handles(monkeypatch, [copy])[copy]
    for field in GAS_FIELDS:
        assert getattr(joined, field) == getattr(alone, field), field


def test_a_network_that_ends_its_handle_is_restarted_on_its_own_thread(agent, monkeypatch):
    """process_network ends when the wallet is below the network's minimum
    (resume_processing's break) or raises; resilient_process restarts it and
    never lets it end the agent."""
    network = handles(monkeypatch, ["testnet"])["bloxberg_testnet_pox10"]
    stop = threading.Event()
    calls = []

    def process(selected):
        calls.append(selected.name)
        if len(calls) == 1:
            raise Exception("Not enough gas at the node's wallet")
        if len(calls) == 3:
            stop.set()

    monkeypatch.setattr(agent, "stop_event", stop)
    monkeypatch.setattr(agent, "process_network", process)
    monkeypatch.setattr(agent, "start_esr_replication_for_network", lambda selected: None)
    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=lambda seconds: None, time=time.time,
                                                       monotonic=time.monotonic))
    agent.TaskManager().resilient_process(network)
    assert calls == ["bloxberg_testnet_pox10"] * 3


class Built(BaseException):
    """Raised past the gas wait, where a test ends a handle's construction."""


def constructing(agent, monkeypatch, balance, after_gas_wait=Built):
    """Builds EtnyPoXNode with -k TEST_KEY over a web3 whose get_balance is
    `balance` (a function of the address); a gas wait's sleep sets
    stop_event, and get_node_geo, the first call past the gas wait, raises
    `after_gas_wait`. The stop_event."""
    stop = threading.Event()

    class FakeWeb3:
        def __init__(self, provider):
            self.middleware_onion = SimpleNamespace(inject=lambda *args, **kwargs: None)
            self.eth = SimpleNamespace(contract=lambda address, abi: SimpleNamespace(address=address),
                                       get_balance=balance)

        @staticmethod
        def HTTPProvider(url, **kwargs):
            return url

        @staticmethod
        def to_checksum_address(address):
            return Web3.to_checksum_address(address)

    def geo():
        raise after_gas_wait("past the gas wait")

    monkeypatch.setattr(sys, "argv", ["etny-node.py", "-k", TEST_KEY])
    monkeypatch.setattr(agent, "stop_event", stop)
    monkeypatch.setattr(agent, "Web3", FakeWeb3)
    monkeypatch.setattr(agent, "get_node_geo", geo)
    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=lambda seconds: stop.set(), time=time.time,
                                                       monotonic=time.monotonic))
    return stop


def test_a_mainnet_waiting_for_gas_does_not_hold_the_decision_back(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])
    counted(agent, [selected["bloxberg_testnet_pox10"]])
    fail(platform, CAS_COPY)
    platform.passed[UNSAFE] = "Qm"
    stop = constructing(agent, monkeypatch, lambda address: 0)
    agent.EtnyPoXNode(selected["bloxberg_mainnet"])
    assert stop.is_set()
    assert list(agent.platform_test_images) == ["bloxberg_testnet_pox10"]
    assert agent.platform_is_unsafe_only()


def test_a_funded_mainnet_whose_test_has_not_run_holds_the_decision_back(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])
    counted(agent, [selected["bloxberg_testnet_pox10"]])
    fail(platform, CAS_COPY)
    platform.passed[UNSAFE] = "Qm"
    constructing(agent, monkeypatch, lambda address: 10**30)
    with pytest.raises(Built):
        agent.EtnyPoXNode(selected["bloxberg_mainnet"])
    assert agent.platform_test_images["bloxberg_mainnet"] == ["etny-pynithy"]
    assert not agent.platform_is_unsafe_only()
    fail(platform, "etny-pynithy")
    assert agent.platform_is_unsafe_only()


def test_a_handle_that_fails_to_build_does_not_hold_the_decision_back(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])
    counted(agent, [selected["bloxberg_testnet_pox10"]])
    fail(platform, CAS_COPY)
    platform.passed[UNSAFE] = "Qm"
    # The RPC does not answer the balance read.
    def unanswered(address):
        raise ConnectionError("the RPC does not answer")

    constructing(agent, monkeypatch, unanswered)
    with pytest.raises(Exception, match="the RPC does not answer"):
        agent.process_network(selected["bloxberg_mainnet"])
    assert list(agent.platform_test_images) == ["bloxberg_testnet_pox10"]
    # Past the gas wait, a later step raises: process_network removes the
    # handle's images again.
    constructing(agent, monkeypatch, lambda address: 10**30, after_gas_wait=RuntimeError)
    with pytest.raises(RuntimeError, match="past the gas wait"):
        agent.process_network(selected["bloxberg_mainnet"])
    assert list(agent.platform_test_images) == ["bloxberg_testnet_pox10"]
    assert agent.platform_is_unsafe_only()


# --- the installer ---------------------------------------------------------

INSTALLER = REPOSITORY / "etny-node-installer.sh"
# The shortnames the installer's AUTO selects, in its menu's order, and the
# chain whose RPC its gas check reads for each.
AUTO_SHORTNAMES = ["POLYGON_MAINNET", "BLOXBERG_MAINNET", "BLOXBERG_TESTNET_POX10", "POLYGON_AMOY_POX10"]
AUTO_RPC = {"POLYGON_MAINNET": "https://polygon-bor-rpc.publicnode.com",
            "BLOXBERG_MAINNET": "https://bloxberg.ethernity.cloud",
            "BLOXBERG_TESTNET_POX10": "https://bloxberg.ethernity.cloud",
            "POLYGON_AMOY_POX10": "https://polygon-amoy-bor-rpc.publicnode.com"}


def test_the_installers_auto_menu_says_auto_runs_the_mainnets_and_the_copies_with_their_twins():
    installer = INSTALLER.read_text(encoding="utf-8")
    for line in ('echo "0. AUTO (Select the mainnets and the PoX 1.0 testnets; each PoX 1.0 testnet runs with its '
                 'UNSAFE twin)"',
                 'echo "   Polygon Mainnet, bloxberg Mainnet and the PoX 1.0"',
                 'echo "   CAS; under AUTO each PoX 1.0 testnet runs its"',
                 'echo "   RPC, wallet and gas. The other testnets run PoX"',
                 'echo "   2.0 and are run only when selected by their number."',
                 'echo "You selected: AUTO (The mainnets and the PoX 1.0 testnets; each PoX 1.0 testnet runs with '
                 'its UNSAFE twin)"'):
        assert line in installer, line
    for line in ("Select all networks except the PoX 1.0 testnet ones", "each testnet runs with its UNSAFE twin",
                 "is run only when selected by its number"):
        assert line not in installer, line
    assert "POLYGON_MAINNET|BLOXBERG_MAINNET|BLOXBERG_TESTNET_POX10|POLYGON_AMOY_POX10) echo \"$key\" ;;" in installer


def choose_network_program():
    """The installer's choose_network function, as bash source."""
    lines = INSTALLER.read_text(encoding="utf-8").splitlines()
    start = lines.index("choose_network() {")
    end = lines.index("}", start)
    return "\n".join(lines[start:end + 1]) + "\n"


def test_the_installers_auto_writes_the_networks_the_agents_auto_runs_and_the_gas_check_reads_them(
        bash, tmp_path, monkeypatch):
    (tmp_path / "networks.ini").write_text((REPOSITORY / "networks.ini").read_text(encoding="utf-8"),
                                           encoding="utf-8", newline="\n")
    (tmp_path / "choose_network.sh").write_text(choose_network_program(), encoding="utf-8", newline="\n")
    (tmp_path / "config").write_text("", encoding="utf-8")
    program = ("nodefolder=.\nconfigfile=config\nTASK_EXECUTION_PRICE=1\n. ./choose_network.sh\n"
               "choose_network < answers\necho \"NETWORK=$NETWORK\"\n")
    (tmp_path / "answers").write_text("0\n0\n", encoding="utf-8", newline="\n")
    done = subprocess.run([bash, "-s"], input=program.encode("utf-8"), cwd=tmp_path, capture_output=True, timeout=120)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    output = done.stdout.decode("utf-8")
    assert "NETWORK=AUTO" in output.splitlines()
    written = (tmp_path / "roles" / "validate_config_file" / "vars" / "main.yml").read_text(encoding="utf-8")
    # The release's vars file is the list AUTO writes, but for the networks'
    # display names: AUTO writes the name lines of networks.ini, which end
    # in the generation words, and the tracked file holds the names without
    # them.
    tracked = (REPOSITORY / "roles" / "validate_config_file" / "vars" / "main.yml").read_text(encoding="utf-8")

    def named(line):
        return line.strip().lstrip("-").strip().startswith("name:")

    def unnamed(text):
        return [line for line in text.splitlines() if not named(line)]

    def names(text):
        return [line.split('"')[1] for line in text.splitlines() if named(line)]
    assert unnamed(written) == unnamed(tracked)
    words = {"POLYGON_MAINNET": "polygon_pox10", "BLOXBERG_MAINNET": "bloxberg_pox10",
             "BLOXBERG_TESTNET_POX10": "bloxberg_testnet_pox10", "POLYGON_AMOY_POX10": "polygon_amoy_pox10"}
    auto = [line.split('"')[1] for line in written.splitlines() if line.strip().startswith("shortname:")]
    for shortname, name, tracked_name in zip(auto, names(written), names(tracked)):
        assert name.startswith(tracked_name) and name.endswith(f", {words[shortname]}"), shortname
    shortnames = [line.split('"')[1] for line in written.splitlines() if line.strip().startswith("shortname:")]
    rpcs = [line.split('"')[1] for line in written.splitlines() if line.strip().startswith("rpc_url:")]
    gas = [int(line.split(":")[1]) for line in written.splitlines() if line.strip().startswith("minimum_gas_at_start:")]
    assert shortnames == AUTO_SHORTNAMES
    assert dict(zip(shortnames, rpcs)) == AUTO_RPC
    for shortname, rpc, minimum in zip(shortnames, rpcs, gas):
        assert rpc == config.network_table[shortname].fields["rpc_url"], shortname
        assert minimum == config.network_table[shortname].fields["minimum_gas_at_start"], shortname
    # The agent's AUTO runs these networks, the copies with their twins, on
    # the copies' RPC and gas.
    selected = handles(monkeypatch, ["AUTO"])
    assert sorted(selected) == sorted(shortname.lower() for shortname in shortnames)
    for name in COPY_TWINS:
        assert unsafe_trustedzones(selected[name]), name


def test_the_gas_check_fails_only_when_no_selected_network_is_funded():
    tasks = (REPOSITORY / "roles" / "validate_config_file" / "tasks" / "main.yml").read_text(encoding="utf-8")
    assert 'loop: "{{ networks }}"' in tasks
    assert ("when: networks_with_enough_gas is not defined or networks_with_enough_gas | length == 0"
            in tasks.split("- name: Fail if no networks have enough gas")[1])
