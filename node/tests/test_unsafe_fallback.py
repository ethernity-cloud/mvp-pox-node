"""The selection and the -unsafe fallback. A word of
config.SELECT_ALL_WORDS ("pox20", "all", "auto", "testnet") and no
--network select every network of the table, each -unsafe twin joined into
the network it is named after (config.join_unsafe_twins): one handle on
their shared chain and protocol contract. A list of network names selects
what it names: a twin named alone runs under its own name, named with its
network it is joined to it. A twin that names no protocol contract beside
its network that names one (bloxberg_testnet_unsafe_pox20 beside
bloxberg_testnet_pox20) is not joined and runs under its own name; a twin
whose chain or protocol contract is otherwise not its network's stops the
start. On a platform that runs the -unsafe
trustedzones alone (utils.unsafe_only_platform, over the test images of the
handles bound to their PoX, a wallet under its minimum gas among them) a
handle without an -unsafe trustedzone stops: no DP request, no integration
test, while the rule holds, which it reads again every 60 s; a test of a
CAS-provisioned trustedzone counts as failed once its retry failed too. A
joined handle takes its network's minimum gas, chain and wallet; no handle
waits for gas; and a network that ends its handle is restarted on its own
thread."""
import importlib.util
import logging
import os
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

import config
from utils import unsafe_only_platform

NODE = Path(__file__).resolve().parents[1]
REPOSITORY = NODE.parent
NODE_ADDRESS = Web3.to_checksum_address("0x" + "11" * 20)
# A private key of no wallet, for the -k argument of a handle built in a test.
TEST_KEY = "11" * 32
# A protocol contract for a handle built in a test: the table names none.
CONTRACT = "0x" + "01" * 20

# Each network and its -unsafe twin.
TWINS = {"polygon_amoy_pox20": "polygon_amoy_unsafe_pox20", "bloxberg_testnet_pox20": "bloxberg_testnet_unsafe_pox20",
         "litvm_liteforge_pox20": "litvm_liteforge_unsafe_pox20"}
# The network whose table names a PoX and whose twin names none.
NAMED = "bloxberg_testnet_pox20"
# The handles every network selected gives, by name: the twin of NAMED
# beside it.
HANDLES_ALL = ["polygon_amoy_pox20", NAMED, TWINS[NAMED], "litvm_liteforge_pox20"]
# polygon_amoy_pox20 joined with polygon_amoy_unsafe_pox20.
JOINED_TRUSTEDZONES = ("ecld-pynithy-amoy-pox20,ecld-nodenithy-amoy-pox20,"
                       "ecld-pynithy-amoy-pox20-unsafe:sgx,ecld-nodenithy-amoy-pox20-unsafe:sgx")
JOINED_TESTS = "ecld-pynithy-amoy-pox20,ecld-pynithy-amoy-pox20-unsafe,ecld-nodenithy-amoy-pox20-unsafe"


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
    return {network.name: network for network in config.parse_networks(arguments, families)}


def file_value(network, field):
    """The value networks.ini gives `network`'s NetworkConfig field `field`
    (its key)."""
    return config.network_table[network.upper()].fields[field.lower()]


def unsafe_trustedzones(network):
    return [name for name in config.trustedzone_requirements(network.trustedzone_images) if name.endswith("-unsafe")]


# --- selection -------------------------------------------------------------

@pytest.mark.parametrize("words", [None, ["pox20"], ["POX20"], ["all"], ["ALL"], ["auto"], ["AUTO"], ["testnet"]],
                         ids=lambda value: " ".join(value) if value else "none")
def test_every_word_that_selects_all_and_no_word_select_every_network_each_joined_with_its_twin(monkeypatch, words):
    selected = handles(monkeypatch, words)
    assert list(selected) == HANDLES_ALL
    for name, network in selected.items():
        if name in (NAMED, TWINS[NAMED]):
            assert network.trustedzone_images == file_value(name, "TRUSTEDZONE_IMAGES"), name
            assert network.integration_test_images == file_value(name, "INTEGRATION_TEST_IMAGES"), name
            continue
        twin = TWINS[name]
        assert network.trustedzone_images == (f"{file_value(name, 'TRUSTEDZONE_IMAGES')},"
                                              f"{file_value(twin, 'TRUSTEDZONE_IMAGES')}"), name
        assert network.integration_test_images == (f"{file_value(name, 'INTEGRATION_TEST_IMAGES')},"
                                                   f"{file_value(twin, 'INTEGRATION_TEST_IMAGES')}"), name
        assert unsafe_trustedzones(network), name
    assert selected["polygon_amoy_pox20"].trustedzone_images == JOINED_TRUSTEDZONES
    assert selected["polygon_amoy_pox20"].integration_test_images == JOINED_TESTS
    assert unsafe_trustedzones(selected[NAMED]) == []
    assert selected[TWINS[NAMED]].contract_address == "" != selected[NAMED].contract_address


@pytest.mark.parametrize("name", TWINS)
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
    if name == NAMED:
        # The twin names no PoX, its network one: each runs under its own
        # name.
        assert list(together) == [name, twin]
        assert together[name].trustedzone_images == file_value(name, "TRUSTEDZONE_IMAGES")
        return
    assert list(together) == [name]
    assert together[name].trustedzone_images == (f"{file_value(name, 'TRUSTEDZONE_IMAGES')},"
                                                 f"{file_value(twin, 'TRUSTEDZONE_IMAGES')}")


def test_a_twin_that_names_its_networks_pox_joins_it(monkeypatch, tmp_path):
    twin_table(monkeypatch, tmp_path, {"CONTRACT_ADDRESS": POX})
    together = handles(monkeypatch, [NAMED, TWINS[NAMED]])
    assert list(together) == [NAMED]
    assert together[NAMED].trustedzone_images == (f"{file_value(NAMED, 'TRUSTEDZONE_IMAGES')},"
                                                  f"{file_value(TWINS[NAMED], 'TRUSTEDZONE_IMAGES')}")


# The fields a twin holds apart from its network: its name, its
# trustedzones, the probe's name (none: no probe runs without a CAS), and on
# the twin of NAMED the PoX and the image registry it does not name.
TWIN_OWN = {"name", "trustedzone_images", "integration_test_images", "probe_image"}


@pytest.mark.parametrize("name, twin", TWINS.items())
def test_a_twin_loads_from_the_table_with_its_networks_values_but_its_trustedzones(monkeypatch, name, twin):
    loaded = handles(monkeypatch, [twin])[twin]
    alone = handles(monkeypatch, [name])[name]
    differing = {field for field in vars(loaded) if getattr(loaded, field) != getattr(alone, field)}
    named = {"contract_address", "image_registry_contract_address"} if name == NAMED else set()
    assert differing == TWIN_OWN | named
    assert loaded.probe_image == "" and all(getattr(loaded, field) == "" for field in named)
    assert all(image.endswith("-unsafe") for image in config.trustedzone_requirements(loaded.trustedzone_images))
    config.check_trustedzone_names(loaded)
    assert config.twin_mismatch(alone, loaded) == (("contract_address", "protocol contract") if named else None)


def test_the_twins_mismatch_is_read_in_its_chain_and_its_protocol_contract_in_any_letter_case():
    network = SimpleNamespace(name="bloxberg_testnet_pox20", chain_id=8995, contract_address="0x" + "AB" * 20)
    twin = SimpleNamespace(name="bloxberg_testnet_unsafe_pox20", chain_id=8995, contract_address="0x" + "ab" * 20)
    assert config.twin_mismatch(network, twin) is None
    assert config.twin_mismatch(network, replace_namespace(twin, chain_id=8996)) == ("chain_id", "chain")
    assert config.twin_mismatch(network, replace_namespace(twin, contract_address="0x" + "cd" * 20)) == (
        "contract_address", "protocol contract")


def replace_namespace(namespace, **values):
    return SimpleNamespace(**{**vars(namespace), **values})


OTHER_ADDRESS = "0x" + "ab" * 20
POX = config.network_table["BLOXBERG_TESTNET_POX20"].fields["contract_address"]
# (the keys of bloxberg_testnet_unsafe_pox20 in networks.ini and their values
# in a table of the test's, the differing one, what it names,
# bloxberg_testnet_pox20's value).
DIFFERING = [
    ({"CHAIN_ID": "8996", "CONTRACT_ADDRESS": POX}, "8996", "chain", "8995"),
    ({"CONTRACT_ADDRESS": OTHER_ADDRESS}, OTHER_ADDRESS, "protocol contract", POX),
]


def twin_table(monkeypatch, tmp_path, changes):
    """config.network_table in place of the release's: networks.ini with
    each key of bloxberg_testnet_unsafe_pox20 that `changes` names at its
    value there, read by config.load_table."""
    text = config.NETWORKS_TABLE.read_text(encoding="utf-8")
    start = text.index("shortname=BLOXBERG_TESTNET_UNSAFE_POX20\n")
    end = text.index("\n\n", start)
    section = text[start:end].split("\n")
    changed = [next((f"{k}={v}" for k, v in changes.items() if line.startswith(f"{k}=")), line) for line in section]
    assert sum(a != b for a, b in zip(changed, section)) == len(changes), changes
    path = tmp_path / "networks.ini"
    path.write_text(text[:start] + "\n".join(changed) + text[end:], encoding="utf-8", newline="\n")
    monkeypatch.setattr(config, "network_table", config.load_table(path))


@pytest.mark.parametrize("words", [["bloxberg_testnet_pox20", "bloxberg_testnet_unsafe_pox20"], None, ["all"]],
                         ids=lambda value: " ".join(value) if value else "none")
@pytest.mark.parametrize("changes, value, what, own", DIFFERING, ids=["CHAIN_ID", "CONTRACT_ADDRESS"])
def test_a_differing_twin_stops_the_start(monkeypatch, tmp_path, words, changes, value, what, own):
    twin_table(monkeypatch, tmp_path, changes)
    with pytest.raises(EnvironmentError, match=f"bloxberg_testnet_unsafe_pox20 must name the {what} of "
                                               f"bloxberg_testnet_pox20 \\({own}\\), not {value}"):
        handles(monkeypatch, words)


# --- the unsafe-only rule --------------------------------------------------

CAS_BLOXBERG = ["etny-pynithy-testnet-pox20", "etny-nodenithy-testnet-pox20"]
CAS_AMOY = "ecld-pynithy-amoy-pox20"
UNSAFE = "etny-pynithy-testnet-pox20-unsafe"
IMAGES = [CAS_AMOY, CAS_BLOXBERG[0], UNSAFE]
FAILED = (2, 200.0)


def test_unsafe_only_when_every_cas_test_failed_and_an_unsafe_one_passed():
    assert unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_AMOY: FAILED, CAS_BLOXBERG[0]: (3, 150.0)}, 100.0)


def test_not_unsafe_only_while_a_failed_cas_tests_retry_has_not_run():
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_AMOY: FAILED, CAS_BLOXBERG[0]: (1, 150.0)}, 100.0)
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_AMOY: (1, 200.0), CAS_BLOXBERG[0]: FAILED}, 100.0)


def test_not_unsafe_only_while_a_cas_test_passes():
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm", CAS_BLOXBERG[0]: "Qm"}, {CAS_AMOY: FAILED}, 100.0)
    # A pass stands over an earlier failure count.
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm", CAS_AMOY: "Qm"},
                                    {CAS_AMOY: FAILED, CAS_BLOXBERG[0]: FAILED}, 100.0)


def test_not_unsafe_only_while_a_cas_test_has_not_completed():
    # Never run (an unfunded network's handle runs none), or marked to run
    # again with no failure (a stale pass).
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_BLOXBERG[0]: FAILED}, 100.0)
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_AMOY: (0, 0.0), CAS_BLOXBERG[0]: FAILED}, 100.0)


def test_not_unsafe_only_while_a_failed_cas_test_is_due_again():
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_AMOY: (2, 100.0), CAS_BLOXBERG[0]: FAILED}, 100.0)
    assert unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_AMOY: (2, 100.5), CAS_BLOXBERG[0]: FAILED}, 100.0)


def test_not_unsafe_only_without_a_passed_unsafe_test():
    retry = {CAS_AMOY: FAILED, CAS_BLOXBERG[0]: FAILED, UNSAFE: FAILED}
    assert not unsafe_only_platform(IMAGES, {}, retry, 100.0)
    assert not unsafe_only_platform([CAS_AMOY, CAS_BLOXBERG[0]], {}, retry, 100.0)
    # A pass of an image no handle tests does not count.
    assert not unsafe_only_platform([CAS_AMOY, CAS_BLOXBERG[0]], {UNSAFE: "Qm"}, retry, 100.0)


def test_a_platform_of_unsafe_tests_alone_is_unsafe_only_once_one_passed():
    assert unsafe_only_platform([UNSAFE, "etny-nodenithy-testnet-pox20-unsafe"], {UNSAFE: "Qm"}, {}, 100.0)
    assert not unsafe_only_platform([UNSAFE], {}, {UNSAFE: FAILED}, 100.0)


@pytest.fixture
def platform(agent, monkeypatch, tmp_path):
    """The agent's integration test state, empty, for one test; the tests run (no
    SKIP_INTEGRATION_TEST); the table's bloxberg testnet twin names its
    network's PoX, so that the two join (twin_table)."""
    twin_table(monkeypatch, tmp_path, {"CONTRACT_ADDRESS": POX})
    state = SimpleNamespace(passed={}, retry={})
    monkeypatch.setattr(agent, "integration_test_passed", state.passed)
    monkeypatch.setattr(agent, "integration_test_retry", state.retry)
    monkeypatch.setattr(agent, "integration_tests_settled", {})
    monkeypatch.setattr(agent, "platform_test_images", {})
    monkeypatch.setattr(agent, "unsafe_only_said", threading.Event())
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    return state


def fail(state, *images, failures=2):
    """Each test of `images` failed `failures` times in a row, due again in
    600 s."""
    for image in images:
        state.retry[image] = (failures, time.monotonic() + 600)


def counted(agent, networks):
    """The handles of `networks` alone bound to their PoX; the images the
    rule reads."""
    agent.forget_every_test_image()
    for network in networks:
        agent.count_test_images(network)
    return [image for images in agent.platform_test_images.values() for image in images]


# Polygon Amoy and LiteForge alone, bloxberg joined with its twin.
MIXED = ["polygon_amoy_pox20", "litvm_liteforge_pox20", "bloxberg_testnet_pox20", "bloxberg_testnet_unsafe_pox20"]


def test_the_rule_is_read_at_each_look_and_said_where_it_begins_and_ends_to_hold(agent, monkeypatch, platform, caplog):
    selected = handles(monkeypatch, ["all"])
    caplog.set_level(logging.INFO)
    caplog.clear()
    images = counted(agent, selected.values())
    assert agent.platform_test_images == {name: config.integration_test_images(network)
                                          for name, network in selected.items()}
    provisioned = [image for image in images if not image.endswith("-unsafe")]
    assert sorted(provisioned) == ["ecld-pynithy-amoy-pox20", "ecld-pynithy-litvm-testnet-pox20",
                                   "etny-pynithy-testnet-pox20"]
    fail(platform, *provisioned[:-1])
    platform.passed["ecld-pynithy-amoy-pox20-unsafe"] = "Qm"
    assert not agent.platform_is_unsafe_only()
    # The last one failed once: its retry has not run.
    fail(platform, provisioned[-1], failures=1)
    assert not agent.platform_is_unsafe_only() and caplog.messages == []
    fail(platform, provisioned[-1])
    assert agent.platform_is_unsafe_only() and agent.platform_is_unsafe_only()
    holds = ("Every integration test of a CAS-provisioned trustedzone and its retry failed and an -unsafe one passed: "
             "the platform runs the -unsafe trustedzones alone; the networks without one stop until such a test is "
             "due again or passes")
    ends = ("The platform is not taken to run the -unsafe trustedzones alone at this look: the networks without one "
            "go on")
    assert caplog.messages == [holds]
    # A later pass of a CAS test ends it at the next look, and so does one
    # due again.
    platform.passed[CAS_BLOXBERG[0]] = "Qm"
    assert not agent.platform_is_unsafe_only() and not agent.platform_is_unsafe_only()
    assert caplog.messages == [holds, ends]
    del platform.passed[CAS_BLOXBERG[0]]
    assert agent.platform_is_unsafe_only()
    platform.retry[CAS_BLOXBERG[0]] = (3, time.monotonic() - 1)
    assert not agent.platform_is_unsafe_only()
    assert caplog.messages == [holds, ends] * 2


def test_the_rule_reads_the_handles_counted_alone(agent, monkeypatch, platform):
    selected = handles(monkeypatch, MIXED)
    joined, other = selected["bloxberg_testnet_pox20"], selected["polygon_amoy_pox20"]
    fail(platform, *CAS_BLOXBERG)
    platform.passed[UNSAFE] = "Qm"
    # Before any handle is bound the rule reads no image.
    counted(agent, [])
    assert agent.platform_test_images == {}
    assert not agent.platform_is_unsafe_only()
    # The other network not bound: the joined handle decides alone.
    counted(agent, [joined])
    assert agent.platform_is_unsafe_only()
    # The other network bound with its test not run yet holds the decision
    # back; failed, it does not.
    counted(agent, [joined, other])
    assert not agent.platform_is_unsafe_only()
    fail(platform, CAS_AMOY)
    assert agent.platform_is_unsafe_only()
    # A handle whose construction raised leaves the rule.
    counted(agent, [joined, other])
    del platform.retry[CAS_AMOY]
    assert not agent.platform_is_unsafe_only()
    agent.forget_test_images("polygon_amoy_pox20")
    assert list(agent.platform_test_images) == ["bloxberg_testnet_pox20"]
    assert agent.platform_is_unsafe_only()


def test_skip_integration_test_is_never_unsafe_only(agent, monkeypatch, platform):
    counted(agent, handles(monkeypatch, ["bloxberg_testnet_pox20", "bloxberg_testnet_unsafe_pox20"]).values())
    fail(platform, *CAS_BLOXBERG)
    platform.passed[UNSAFE] = "Qm"
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    assert not agent.platform_is_unsafe_only()


def test_start_threads_empties_the_rules_images(agent, monkeypatch, platform):
    selected = list(handles(monkeypatch, ["testnet"]).values())
    counted(agent, selected)
    agent.unsafe_only_said.set()
    manager = agent.TaskManager()
    monkeypatch.setattr(manager, "resilient_process", lambda network: None)
    manager.start_threads(selected)
    manager.executor.shutdown(wait=True)
    assert not agent.unsafe_only_said.is_set()
    assert agent.platform_test_images == {}


# --- handles on an unsafe-only platform -----------------------------------

class StopOnWait(threading.Event):
    """A network's stop (stop_of) whose wait() records the wait and sets
    it, as the scheduler's restart does."""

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
    node._EtnyPoXNode__record_step = None
    return node


def unsafe_only(agent, monkeypatch, platform, selected):
    """The platform of `selected` made unsafe-only: every CAS test failed,
    the bloxberg testnet's -unsafe pynithy passed."""
    fail(platform, *[image for image in counted(agent, selected.values()) if not image.endswith("-unsafe")])
    platform.passed[UNSAFE] = "Qm"
    assert agent.platform_is_unsafe_only()


def test_on_an_unsafe_only_platform_a_network_without_its_twin_stops_and_logs_it_once(agent, monkeypatch, platform,
                                                                                       caplog):
    caplog.set_level(logging.WARNING)
    selected = handles(monkeypatch, MIXED)
    assert list(selected) == ["polygon_amoy_pox20", "litvm_liteforge_pox20", "bloxberg_testnet_pox20"]
    unsafe_only(agent, monkeypatch, platform, selected)
    stopped = {name for name, network in selected.items()
               if bare(agent, network)._EtnyPoXNode__stopped_on_unsafe_only_platform()}
    assert stopped == {"polygon_amoy_pox20", "litvm_liteforge_pox20"}
    alone = bare(agent, selected["polygon_amoy_pox20"])
    for _ in range(3):
        assert alone._EtnyPoXNode__stopped_on_unsafe_only_platform()
    line = ("The platform runs the -unsafe trustedzones alone and this network has none: no heartbeat or "
            "integration test on it until a test of a CAS-provisioned trustedzone is due again or passes")
    assert caplog.messages.count(line) == len(stopped) + 1
    # Stopped again after it went on, it says so again.
    platform.passed[CAS_BLOXBERG[0]] = "Qm"
    assert not alone._EtnyPoXNode__stopped_on_unsafe_only_platform()
    del platform.passed[CAS_BLOXBERG[0]]
    assert alone._EtnyPoXNode__stopped_on_unsafe_only_platform()
    assert caplog.messages.count(line) == len(stopped) + 2
    assert not bare(agent, selected["polygon_amoy_pox20"],
                    replication_only=True)._EtnyPoXNode__stopped_on_unsafe_only_platform()


def test_no_handle_stops_until_the_platform_is_unsafe_only(agent, monkeypatch, platform):
    selected = handles(monkeypatch, MIXED)
    counted(agent, selected.values())
    fail(platform, CAS_AMOY, *CAS_BLOXBERG)
    platform.passed[UNSAFE] = "Qm"
    for network in selected.values():
        assert not bare(agent, network)._EtnyPoXNode__stopped_on_unsafe_only_platform(), network.name


def resume(agent, monkeypatch, node):
    """resume_processing of `node` under a StopOnWait stop of its network;
    its first duty past the stop, the IPFS cleanup, raises Proceeded. The
    stop."""
    stop = StopOnWait()
    monkeypatch.setattr(agent, "stop_of", lambda name: stop)

    def proceeded(*args, **kwargs):
        raise Proceeded

    node._EtnyPoXNode__maybe_clear_ipfs_cache = proceeded
    node.resume_processing()
    return stop


def test_a_stopped_handle_looks_again_every_60_s_and_goes_on_once_a_cas_test_passed_or_is_due(agent, monkeypatch,
                                                                                             platform):
    selected = handles(monkeypatch, MIXED)
    unsafe_only(agent, monkeypatch, platform, selected)
    # Stopped: no duty runs up to its network's stop.
    assert resume(agent, monkeypatch, bare(agent, selected["polygon_amoy_pox20"])).waits == 1
    assert agent.UNSAFE_ONLY_LOOK_SECONDS == 60

    def lifted(change):
        """The waits of a stopped handle whose third ends with `change`
        made, before it goes on to its duties with no restart."""
        waits = []

        class Stop(threading.Event):
            def wait(self, timeout=None):
                waits.append(timeout)
                if len(waits) == 3:
                    change()

        def proceeded():
            raise Proceeded
        node = bare(agent, selected["polygon_amoy_pox20"])
        node._EtnyPoXNode__maybe_clear_ipfs_cache = proceeded
        stop = Stop()
        monkeypatch.setattr(agent, "stop_of", lambda name: stop)
        with pytest.raises(Proceeded):
            node.resume_processing()
        return waits

    # A CAS test of another network passed since.
    assert lifted(lambda: platform.passed.update({CAS_BLOXBERG[0]: "Qm"})) == [60, 60, 60]
    del platform.passed[CAS_BLOXBERG[0]]
    assert resume(agent, monkeypatch, bare(agent, selected["polygon_amoy_pox20"])).waits == 1
    # The network's own failed test is due again.
    assert lifted(lambda: platform.retry.update({CAS_AMOY: (2, time.monotonic())})) == [60, 60, 60]


def test_a_stopped_handle_looks_after_its_networks_open_windows_every_60_s_while_one_is_open(agent, monkeypatch,
                                                                                             platform):
    selected = handles(monkeypatch, MIXED)
    unsafe_only(agent, monkeypatch, platform, selected)
    alone = bare(agent, selected["polygon_amoy_pox20"])
    alone._EtnyPoXNode__file_windows = windows = ["the members' window of an order's files"]
    looks, waits = [], []

    def look():
        looks.append(len(windows))
        if len(looks) == 2:
            windows.clear()

    class Stop(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            if not windows and len(waits) == 3:
                self.set()

    stop = Stop()
    alone._EtnyPoXNode__maybe_sync_ipfs_peers = look
    monkeypatch.setattr(agent, "stop_of", lambda name: stop)
    alone.resume_processing()
    assert looks == [1, 1] and waits == [agent.order_run.PEERS_SECONDS] * 3


def test_a_joined_handle_goes_on_on_an_unsafe_only_platform(agent, monkeypatch, platform):
    selected = handles(monkeypatch, MIXED)
    unsafe_only(agent, monkeypatch, platform, selected)
    with pytest.raises(Proceeded):
        resume(agent, monkeypatch, bare(agent, selected["bloxberg_testnet_pox20"]))


def test_a_stopped_handle_runs_no_integration_test_at_its_start(agent, monkeypatch, platform):
    selected = handles(monkeypatch, MIXED)

    def started(name):
        node = bare(agent, selected[name])
        ran = []
        node._EtnyPoXNode__load_passed_integration_tests = lambda: None
        node._EtnyPoXNode__run_integration_test_if_due = lambda image, own_slot=False: ran.append(image) or True
        node._EtnyPoXNode__run_start_integration_tests()
        assert agent.tests_settled(name).is_set()
        return ran

    counted(agent, selected.values())
    assert started("polygon_amoy_pox20") == ["ecld-pynithy-amoy-pox20"]
    unsafe_only(agent, monkeypatch, platform, selected)
    assert started("litvm_liteforge_pox20") == []
    assert started("bloxberg_testnet_pox20") == config.integration_test_images(selected["bloxberg_testnet_pox20"])
    assert started("bloxberg_testnet_pox20") == ["etny-pynithy-testnet-pox20", "etny-pynithy-testnet-pox20-unsafe",
                                                 "etny-nodenithy-testnet-pox20-unsafe"]


# --- gas -------------------------------------------------------------------

GAS_FIELDS = ("rpc_url", "chain_id", "contract_address", "minimum_gas_at_start", "gas_price", "gas_limit",
              "max_fee_per_gas", "max_priority_fee_per_gas", "eip1559")


@pytest.mark.parametrize("name", TWINS)
def test_a_joined_handle_takes_its_networks_gas_settings_on_its_networks_chain(monkeypatch, name):
    joined = handles(monkeypatch, [name, TWINS[name]])[name]
    alone = handles(monkeypatch, [name])[name]
    for field in GAS_FIELDS:
        assert getattr(joined, field) == getattr(alone, field), field
    # A minimum set on the twin alone does not move the joined handle's.
    raised = handles(monkeypatch, [name, TWINS[name]],
                     {f"{TWINS[name].upper()}_MINIMUM_GAS_AT_START": str(10**30)})[name]
    assert raised.minimum_gas_at_start == alone.minimum_gas_at_start


@pytest.mark.parametrize("name", TWINS)
def test_a_joined_handle_of_every_network_selected_takes_its_networks_gas_settings(monkeypatch, name):
    joined = handles(monkeypatch, ["all"])[name]
    alone = handles(monkeypatch, [name])[name]
    for field in GAS_FIELDS:
        assert getattr(joined, field) == getattr(alone, field), field


def test_a_network_that_ends_its_handle_is_restarted_on_its_own_thread(agent, monkeypatch):
    """process_network ends or raises; resilient_process restarts it and
    never lets it end the agent."""
    network = handles(monkeypatch, ["testnet"])["bloxberg_testnet_pox20"]
    stop = threading.Event()
    calls = []

    def process(selected):
        calls.append(selected.name)
        if len(calls) == 1:
            raise Exception("Not enough gas at the node's wallet")
        if len(calls) == 3:
            stop.set()

    monkeypatch.setattr(agent, "stop_of", lambda name: stop)
    monkeypatch.setattr(agent, "process_network", process)
    monkeypatch.setattr(agent, "start_esr_replication_for_network", lambda selected: None)
    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=lambda seconds: None, time=time.time,
                                                       monotonic=time.monotonic))
    agent.TaskManager().resilient_process(network)
    assert calls == ["bloxberg_testnet_pox20"] * 3


class Built(BaseException):
    """Raised past the PoX's binding, where a test ends a handle's
    construction."""


def constructing(agent, monkeypatch, balance, after_binding=Built):
    """Builds EtnyPoXNode with -k TEST_KEY over a web3 whose get_balance is
    `balance` (a function of the address, each call recorded in the stop's
    `balances`), its PoX bound without a read (__bind_pox); a sleep sets
    the network's stop (stop_of), and get_node_geo, the first call past the
    binding, raises `after_binding`. The stop."""
    stop = threading.Event()
    stop.balances = []

    def read_balance(address):
        stop.balances.append(address)
        return balance(address)

    class FakeWeb3:
        def __init__(self, provider):
            self.middleware_onion = SimpleNamespace(inject=lambda *args, **kwargs: None)
            self.eth = SimpleNamespace(contract=lambda address, abi: SimpleNamespace(address=address),
                                       get_balance=read_balance)

        @staticmethod
        def HTTPProvider(url, **kwargs):
            return url

        @staticmethod
        def to_checksum_address(address):
            return Web3.to_checksum_address(address)

    def geo():
        raise after_binding("past the PoX's binding")

    monkeypatch.setattr(sys, "argv", ["etny-node.py", "-k", TEST_KEY])
    monkeypatch.setattr(agent, "stop_of", lambda name: stop)
    monkeypatch.setattr(agent, "Web3", FakeWeb3)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__bind_pox", lambda node: None)
    monkeypatch.setattr(agent, "get_node_geo", geo)
    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=lambda seconds: stop.set(), time=time.time,
                                                       monotonic=time.monotonic))
    return stop


def bound(network):
    """`network` naming CONTRACT as its protocol contract."""
    return replace(network, contract_address=CONTRACT)


def test_a_handle_whose_wallet_is_under_its_minimum_waits_for_no_gas_and_counts_in_the_rule(agent, monkeypatch,
                                                                                             platform):
    selected = handles(monkeypatch, MIXED)
    counted(agent, [selected["bloxberg_testnet_pox20"]])
    fail(platform, *CAS_BLOXBERG)
    platform.passed[UNSAFE] = "Qm"
    stop = constructing(agent, monkeypatch, lambda address: 0)
    with pytest.raises(Built):
        agent.EtnyPoXNode(bound(selected["polygon_amoy_pox20"]))
    assert not stop.is_set() and stop.balances == []
    assert agent.platform_test_images["polygon_amoy_pox20"] == [CAS_AMOY]
    assert not agent.platform_is_unsafe_only()


def test_a_funded_network_whose_test_has_not_run_holds_the_decision_back(agent, monkeypatch, platform):
    selected = handles(monkeypatch, MIXED)
    counted(agent, [selected["bloxberg_testnet_pox20"]])
    fail(platform, *CAS_BLOXBERG)
    platform.passed[UNSAFE] = "Qm"
    constructing(agent, monkeypatch, lambda address: 10**30)
    with pytest.raises(Built):
        agent.EtnyPoXNode(bound(selected["polygon_amoy_pox20"]))
    assert agent.platform_test_images["polygon_amoy_pox20"] == [CAS_AMOY]
    assert not agent.platform_is_unsafe_only()
    fail(platform, CAS_AMOY)
    assert agent.platform_is_unsafe_only()


def test_a_handle_that_fails_to_build_does_not_hold_the_decision_back(agent, monkeypatch, platform):
    selected = handles(monkeypatch, MIXED)
    counted(agent, [selected["bloxberg_testnet_pox20"]])
    fail(platform, *CAS_BLOXBERG)
    platform.passed[UNSAFE] = "Qm"
    # Past the PoX's binding a later step raises: process_network removes
    # the handle's images again.
    constructing(agent, monkeypatch, lambda address: 10**30, after_binding=RuntimeError)
    with pytest.raises(RuntimeError, match="past the PoX's binding"):
        agent.process_network(bound(selected["polygon_amoy_pox20"]))
    assert list(agent.platform_test_images) == ["bloxberg_testnet_pox20"]
    assert agent.platform_is_unsafe_only()


# --- the installer's gas check ---------------------------------------------

def test_the_gas_check_fails_only_when_no_selected_network_is_funded():
    tasks = (REPOSITORY / "roles" / "validate_config_file" / "tasks" / "main.yml").read_text(encoding="utf-8")
    assert 'loop: "{{ networks }}"' in tasks
    assert ("when: networks_with_enough_gas is not defined or networks_with_enough_gas | length == 0"
            in tasks.split("- name: Fail if no networks have enough gas")[1])
