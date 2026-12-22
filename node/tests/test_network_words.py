"""The names of the networks (config.NETWORKS, config.LINE_ENDING): every
network of this agent is a network of PoX 2.0, named with the ending _pox20,
an -unsafe twin with _unsafe before it. A name is the network's
NetworkConfig name, the prefix of its variables and arguments, its directory
under node/ (CacheConfig) and the directory of the --handover command, and
its key in gas_profile_seed.json; the runners name the network without the
ending, and the payload intake takes its requests under those names. A list
of names selects each name at each place it is given; a word of
config.SELECT_ALL_WORDS selects every network; a word that names no network
of the table is passed over with one line. The trustedzones of a network
carry -pox20, an -unsafe twin's -pox20-unsafe. networks.ini ends each menu
name with the network's name, and the installer writes the shortnames, the
networks' names, as the NETWORK value."""
import configparser
import importlib.util
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import config

NODE = Path(__file__).resolve().parents[1]
REPOSITORY = NODE.parent
NAMES = ["polygon_amoy_pox20", "polygon_amoy_unsafe_pox20", "bloxberg_testnet_pox20", "bloxberg_testnet_unsafe_pox20",
         "litvm_liteforge_pox20", "litvm_liteforge_unsafe_pox20"]
# The handles every network selected gives.
ALL = ["polygon_amoy_pox20", "bloxberg_testnet_pox20", "litvm_liteforge_pox20"]
# (--network words, the handles selected): None for no --network.
SELECTIONS = [([name], [name]) for name in NAMES] + [([name.upper()], [name]) for name in NAMES] + [
    (None, ALL), (["pox20"], ALL), (["POX20"], ALL), (["all"], ALL), (["auto"], ALL), (["testnet"], ALL),
    (["all", "bloxberg_testnet_unsafe_pox20"], ALL), (["polygon_amoy_pox20", "pox20"], ALL),
    (["bloxberg_testnet_pox20", "polygon_amoy_pox20"], ["bloxberg_testnet_pox20", "polygon_amoy_pox20"]),
    # A name is selected at each place it is given.
    (["bloxberg_testnet_pox20", "BLOXBERG_TESTNET_POX20"], ["bloxberg_testnet_pox20", "bloxberg_testnet_pox20"]),
    # An -unsafe network named with the network it is named after joins it;
    # alone it runs under its own name.
    (["bloxberg_testnet_pox20", "bloxberg_testnet_unsafe_pox20"], ["bloxberg_testnet_pox20"]),
    (["polygon_amoy_unsafe_pox20", "polygon_amoy_pox20"], ["polygon_amoy_pox20"]),
    (["polygon_amoy_unsafe_pox20", "litvm_liteforge_pox20"], ["polygon_amoy_unsafe_pox20", "litvm_liteforge_pox20"]),
    # A word that names no network of the table is passed over.
    (["bloxberg_testnet", "polygon_amoy_pox20"], ["polygon_amoy_pox20"]),
    (["polygon_mainnet"], []),
]
# Words that name no network of this agent: the names and selection words of
# the PoX 1.0 networks and of networks the table does not hold.
NOT_HELD = ["polygon_mainnet", "bloxberg_mainnet", "polygon_pox10", "bloxberg_pox10", "openbeta", "bloxberg",
            "polygon", "bloxberg_testnet", "polygon_amoy", "litvm_liteforge", "bloxberg_testnet_unsafe",
            "bloxberg_testnet_pox10", "polygon_amoy_pox10_unsafe", "iotex_testnet", "ethereum_sepolia",
            "ethereum_sepolia_unsafe_pox20", "bloxberg_testnet_pox20_unsafe", "bloxberg_pox20"]


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def loaded(monkeypatch, words, environment=None, arguments=()):
    """The NetworkConfigs config.parse_networks gives for the agent's
    arguments -k, -n `words` unless `words` is None, and `arguments`, from
    config.network_table and an environment holding `environment`."""
    monkeypatch.setattr(os, "environ", dict(environment or {}))
    families = list(config.NETWORKS.keys())
    parser = config.parse_arguments(families)
    parsed = parser.parse_args(["-k", "none"] + ([] if words is None else ["-n", *words]) + list(arguments))
    return config.parse_networks(parsed, families)


def test_every_network_is_named_with_the_line_ending():
    assert config.available_networks() == NAMES
    assert config.LINE_ENDING == "_pox20" and config.UNSAFE_ENDING == "_unsafe_pox20"
    for name in NAMES:
        assert name.endswith(config.LINE_ENDING), name
        twin = config.unsafe_twin(name)
        if config.is_unsafe_network(name):
            assert twin is None
            assert config.network_of_twin(name) in NAMES
            assert config.unsafe_twin(config.network_of_twin(name)) == name
        else:
            assert twin == name[:-len("_pox20")] + "_unsafe_pox20"
    assert [config.runner_name(name) for name in NAMES] == [
        "polygon_amoy", "polygon_amoy_unsafe", "bloxberg_testnet", "bloxberg_testnet_unsafe", "litvm_liteforge",
        "litvm_liteforge_unsafe"]


@pytest.mark.parametrize("words, networks", SELECTIONS, ids=lambda value: " ".join(value) if value else "none")
def test_a_selection_selects(monkeypatch, words, networks):
    assert [network.name for network in loaded(monkeypatch, words)] == networks


@pytest.mark.parametrize("word", NOT_HELD)
def test_a_word_that_names_no_network_of_this_agent_is_passed_over_with_one_line(monkeypatch, caplog, word):
    caplog.set_level(logging.WARNING)
    assert [network.name for network in loaded(monkeypatch, [word, "litvm_liteforge_pox20"])] == [
        "litvm_liteforge_pox20"]
    assert caplog.messages == [config.not_held_line(word)]
    assert caplog.messages[0].startswith(f"{word} is no network of this agent, which runs the PoX 2.0 networks (")


def test_the_variables_and_arguments_of_a_network_are_those_of_its_name(monkeypatch):
    """A network reads <NAME>_<FIELD> and --<name>_<field>; the name without
    its ending is no prefix: a variable under it sets nothing and the parser
    holds no argument under it."""
    name = "bloxberg_testnet_pox20"
    (plain,) = loaded(monkeypatch, [name])
    assert loaded(monkeypatch, [name], {"BLOXBERG_TESTNET_POX20_RPC_DELAY": "70"})[0].rpc_delay == 70
    assert loaded(monkeypatch, [name], arguments=("--bloxberg_testnet_pox20_rpc_delay", "50"))[0].rpc_delay == 50
    assert loaded(monkeypatch, [name], {"BLOXBERG_TESTNET_RPC_DELAY": "70"})[0] == plain
    options = [option for action in config.parse_arguments(list(config.NETWORKS))._actions
               for option in action.option_strings]
    assert "--bloxberg_testnet_pox20_rpc_delay" in options
    assert not [option for option in options if option.startswith("--bloxberg_testnet_rpc")]
    for option in options:
        if option.startswith(("--polygon", "--bloxberg", "--litvm")):
            assert any(option.startswith(f"--{name}_") for name in NAMES), option


def test_the_help_of_network_names_every_network_and_the_words_that_select_all():
    (action,) = [action for action in config.parse_arguments(list(config.NETWORKS))._actions
                 if action.dest == "network"]
    for name in NAMES:
        assert name in action.help
    for word in config.SELECT_ALL_WORDS:
        assert f"'{word}'" in action.help
    assert action.default == ["all"]


def test_the_gas_seed_is_kept_by_the_networks_names():
    seed = json.loads(Path(config.gas_profile_seed_filepath).read_text(encoding="utf-8"))
    assert set(seed) <= set(NAMES)


def test_the_intake_takes_a_networks_requests_under_the_runners_names(agent):
    assert agent.intake_names("bloxberg_testnet_pox20") == ["bloxberg_testnet", "bloxberg_testnet_unsafe"]
    assert agent.intake_names("bloxberg_testnet_unsafe_pox20") == ["bloxberg_testnet_unsafe"]
    assert agent.intake_names("litvm_liteforge_pox20") == ["litvm_liteforge", "litvm_liteforge_unsafe"]


def test_the_trustedzones_of_a_network_carry_the_line(monkeypatch):
    for network in loaded(monkeypatch, NAMES[:1] + NAMES[2:3] + NAMES[4:5]) + loaded(monkeypatch, NAMES[1:2]):
        for image in config.trustedzone_requirements(network.trustedzone_images):
            assert image.endswith(("-pox20", "-pox20-unsafe")), (network.name, image)


def handover(agent, monkeypatch, tmp_path, network, answer):
    """(the exit code of `--handover --network <network>`, the directories
    CacheConfig was asked for): the agent's answer is `answer`."""
    asked = []

    def cache_config(directory):
        asked.append(directory)
        return SimpleNamespace(base_path=tmp_path)

    monkeypatch.setattr(agent, "CacheConfig", cache_config)
    monkeypatch.setattr(agent.broker, "await_handover_answer", lambda path: answer)
    return agent.handover_command(["--handover", "--network", network]), asked


@pytest.mark.parametrize("network", ["bloxberg_testnet_pox20", "BLOXBERG_TESTNET_POX20"])
def test_the_handover_command_writes_into_the_directory_of_the_networks_name(agent, monkeypatch, tmp_path, capsys,
                                                                             network):
    answer = {"announced": True, "fromBlock": 10, "toBlock": 20, "slot": 3, "tx": "0xab"}
    assert handover(agent, monkeypatch, tmp_path, network, answer) == (0, ["bloxberg_testnet_pox20"])
    assert Path(agent.broker.handover_request_path(tmp_path)).exists()
    assert "handover requested for the order running on bloxberg_testnet_pox20;" in capsys.readouterr().out


@pytest.mark.parametrize("network", ["bloxberg_testnet", "bloxberg_pox10", "testnet"])
def test_the_handover_command_refuses_a_word_that_names_no_network(agent, monkeypatch, tmp_path, capsys, network):
    assert handover(agent, monkeypatch, tmp_path, network, None) == (2, [])
    message = capsys.readouterr().out
    assert message == f"unknown network {network!r}; one of: {', '.join(sorted(config.available_networks()))}\n"


def test_the_installers_list_ends_a_networks_name_with_its_name():
    listed = configparser.ConfigParser(interpolation=None)
    listed.read(REPOSITORY / "networks.ini", encoding="utf-8")
    for section in listed.sections():
        entry = listed[section]
        # A section outside the installer's menu holds no name.
        if "name" not in entry:
            assert not section.isdigit(), section
            continue
        # The shortname is the network's name: the prefix of the lines the
        # installer writes into the node's config, and its NETWORK word.
        name = entry["shortname"].lower()
        assert name in config.available_networks(), section
        assert entry["name"].endswith(f", {name}"), section
        assert "PoX 2.0" in entry["name"], section
        # The installer cuts a line at ';' or '#' and passes it through
        # xargs, which refuses an apostrophe.
        assert not set(entry["name"]) & set(";#'\""), section


def test_the_installer_shows_the_names_and_writes_the_shortnames():
    installer = (REPOSITORY / "etny-node-installer.sh").read_text(encoding="utf-8")
    assert 'echo "$key. ${networks[$key]}"' in installer
    assert 'networks["$current_section"]="$value"' in installer
    assert 'selected_shortnames+=("${shortnames[$choice]}")' in installer
    assert 'export NETWORK="${selected_shortnames[*]}"' in installer
