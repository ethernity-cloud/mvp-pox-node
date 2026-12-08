"""The -unsafe fallback of 3.8.20. "all", "auto", no --network and the legacy
name "testnet" select each selected network's -unsafe twin with it
(config.with_unsafe_twins), joined into one handle (config.join_unsafe_twins)
that sends its heartbeat to the network's heartbeat contract; a list of
network names, "openbeta" and the legacy mainnet names select what they
selected in 3.8.19. A twin whose heartbeat contract is not its network's
stops the start. On a platform that runs the -unsafe trustedzones alone
(utils.unsafe_only_platform) a handle without an -unsafe trustedzone stops:
no heartbeat, no DP request, no integration test, until the decision is made
again at the next start of the threads. A joined handle waits for its
network's minimum gas on its network's chain and wallet, and a network that
ends its handle is restarted on its own thread."""
import argparse
import importlib.util
import logging
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from dotenv import dotenv_values
from web3 import Web3

import config
from utils import unsafe_only_platform
from test_pox10_testnets import AMOY_COPY_STORAGE, NOW, Chain, serving

NODE = Path(__file__).resolve().parents[1]
NODE_ADDRESS = Web3.to_checksum_address("0x" + "11" * 20)

# Each network with an -unsafe twin, and the twin.
TWINS = {"polygon_amoy": "polygon_amoy_unsafe", "bloxberg_testnet": "bloxberg_testnet_unsafe",
         "ethereum_sepolia": "ethereum_sepolia_unsafe", "litvm_liteforge": "litvm_liteforge_unsafe"}
# The networks "all" and no --network select, by the name of their handle.
HANDLES_ALL = ["polygon_mainnet", "polygon_amoy", "polygon_amoy_pox10", "bloxberg_mainnet", "bloxberg_testnet",
               "bloxberg_testnet_pox10", "iotex_testnet", "ethereum_sepolia", "litvm_liteforge"]
HANDLES_AUTO = ["polygon_mainnet", "polygon_amoy", "bloxberg_mainnet", "bloxberg_testnet", "iotex_testnet",
                "ethereum_sepolia", "litvm_liteforge"]
BLOXBERG_TESTNET_HEARTBEAT = "0x9B105aefF69Cd26050798d575db17ffc2eAC4E4d"
# bloxberg_testnet joined with bloxberg_testnet_unsafe.
JOINED_TRUSTEDZONES = ("etny-pynithy-testnet,etny-nodenithy-testnet,"
                       "etny-pynithy-testnet-unsafe:sgx,etny-nodenithy-testnet-unsafe:sgx")
JOINED_TESTS = "etny-pynithy-testnet,etny-nodenithy-testnet,etny-pynithy-testnet-unsafe,etny-nodenithy-testnet-unsafe"


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path."""
    spec = importlib.util.spec_from_file_location("etny_node_unsafe_fallback", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def handles(monkeypatch, words, environment=None):
    """{name: NetworkConfig} config.parse_networks gives for the agent's
    arguments -k and, unless `words` is None, -n `words`, from an environment
    holding `environment` and node/.env."""
    monkeypatch.setattr(os, "environ", dict(environment or {}))
    config.load_dotenv(NODE / ".env")
    families = list(config.NETWORKS.keys())
    parser = config.parse_arguments(families)
    arguments, _ = parser.parse_known_args(["-k", "none"] + ([] if words is None else ["-n", *words]))
    return {network.name: network for network in config.parse_networks(arguments, parser, families)}


def file_value(network, field):
    return dotenv_values(NODE / ".env")[f"{network.upper()}_{field}"]


def unsafe_trustedzones(network):
    return [name for name in config.trustedzone_requirements(network.trustedzone_images) if name.endswith("-unsafe")]


# --- selection -------------------------------------------------------------

def test_with_unsafe_twins_adds_each_twin_after_its_network_once():
    assert config.with_unsafe_twins(["polygon_mainnet", "polygon_amoy", "iotex_testnet"]) == [
        "polygon_mainnet", "polygon_amoy", "polygon_amoy_unsafe", "iotex_testnet"]
    assert config.with_unsafe_twins(["bloxberg_testnet", "bloxberg_testnet_unsafe"]) == [
        "bloxberg_testnet", "bloxberg_testnet_unsafe"]
    assert config.with_unsafe_twins(["bloxberg_testnet_pox10", "bloxberg_mainnet"]) == [
        "bloxberg_testnet_pox10", "bloxberg_mainnet"]
    assert config.with_unsafe_twins([]) == []


@pytest.mark.parametrize("words, names", [(None, HANDLES_ALL), (["all"], HANDLES_ALL), (["ALL"], HANDLES_ALL),
                                          (["auto"], HANDLES_AUTO), (["AUTO"], HANDLES_AUTO)],
                         ids=["none", "all", "ALL", "auto", "AUTO"])
def test_all_auto_and_the_default_join_each_twin_to_its_network(monkeypatch, words, names):
    selected = handles(monkeypatch, words)
    assert list(selected) == names
    for name, network in selected.items():
        twin = TWINS.get(name)
        if twin is None:
            assert unsafe_trustedzones(network) == [], name
            assert network.trustedzone_images == file_value(name, "TRUSTEDZONE_IMAGES"), name
            continue
        assert network.trustedzone_images == (f"{file_value(name, 'TRUSTEDZONE_IMAGES')},"
                                              f"{file_value(twin, 'TRUSTEDZONE_IMAGES')}"), name
        assert network.integration_test_images == (f"{file_value(name, 'INTEGRATION_TEST_IMAGES')},"
                                                   f"{file_value(twin, 'INTEGRATION_TEST_IMAGES')}"), name
        assert unsafe_trustedzones(network), name


def test_the_legacy_name_testnet_joins_bloxberg_testnet_unsafe(monkeypatch):
    selected = handles(monkeypatch, ["testnet"])
    assert list(selected) == ["bloxberg_testnet"]
    assert selected["bloxberg_testnet"].trustedzone_images == JOINED_TRUSTEDZONES
    assert selected["bloxberg_testnet"].integration_test_images == JOINED_TESTS


@pytest.mark.parametrize("words, names", [
    (["openbeta"], ["polygon_mainnet", "bloxberg_mainnet"]),
    (["bloxberg"], ["bloxberg_mainnet"]),
    (["polygon"], ["polygon_mainnet"]),
    (["bloxberg_mainnet", "polygon_mainnet"], ["bloxberg_mainnet", "polygon_mainnet"]),
    (["bloxberg_testnet_pox10", "polygon_amoy_pox10"], ["bloxberg_testnet_pox10", "polygon_amoy_pox10"]),
], ids=" ".join)
def test_the_mainnet_selections_and_the_copies_hold_no_unsafe_trustedzone(monkeypatch, words, names):
    selected = handles(monkeypatch, words)
    assert list(selected) == names
    for name, network in selected.items():
        assert unsafe_trustedzones(network) == [], name


@pytest.mark.parametrize("name", list(TWINS) + ["iotex_testnet"])
def test_a_list_of_names_selects_no_twin_it_does_not_name(monkeypatch, name):
    network = handles(monkeypatch, [name])[name]
    assert network.trustedzone_images == file_value(name, "TRUSTEDZONE_IMAGES")
    assert network.integration_test_images == file_value(name, "INTEGRATION_TEST_IMAGES")
    assert unsafe_trustedzones(network) == []


@pytest.mark.parametrize("name, twin", TWINS.items())
def test_a_list_naming_a_twin_runs_it_as_in_3819(monkeypatch, name, twin):
    alone = handles(monkeypatch, [twin])
    assert list(alone) == [twin]
    assert alone[twin].trustedzone_images == file_value(twin, "TRUSTEDZONE_IMAGES")
    together = handles(monkeypatch, [name, twin])
    assert list(together) == [name]
    assert together[name].trustedzone_images == (f"{file_value(name, 'TRUSTEDZONE_IMAGES')},"
                                                 f"{file_value(twin, 'TRUSTEDZONE_IMAGES')}")


# --- the twins' heartbeat --------------------------------------------------

@pytest.mark.parametrize("name, twin", TWINS.items())
def test_each_twin_names_its_networks_heartbeat_contract_in_the_release_file(name, twin):
    assert file_value(twin, "HEARTBEAT_CONTRACT_ADDRESS") == file_value(name, "HEARTBEAT_CONTRACT_ADDRESS")


@pytest.mark.parametrize("words", [None, ["testnet"], ["bloxberg_testnet", "bloxberg_testnet_unsafe"]],
                         ids=lambda value: " ".join(value) if value else "none")
def test_a_twin_naming_another_heartbeat_contract_stops_the_start(monkeypatch, words):
    other = "0x" + "ab" * 20
    with pytest.raises(EnvironmentError, match=f"bloxberg_testnet_unsafe must name the heartbeat contract of "
                                               f"bloxberg_testnet \\({BLOXBERG_TESTNET_HEARTBEAT}\\), not {other}"):
        handles(monkeypatch, words, {"BLOXBERG_TESTNET_UNSAFE_HEARTBEAT_CONTRACT_ADDRESS": other})


def test_a_twin_selected_alone_keeps_its_own_heartbeat_contract(monkeypatch):
    other = "0x" + "ab" * 20
    alone = handles(monkeypatch, ["bloxberg_testnet_unsafe"], {"BLOXBERG_TESTNET_UNSAFE_HEARTBEAT_CONTRACT_ADDRESS": other})
    assert alone["bloxberg_testnet_unsafe"].heartbeat_contract_address == other


# --- the unsafe-only rule --------------------------------------------------

CAS_MAINNET = "etny-pynithy"
CAS_TESTNET = "etny-pynithy-testnet"
UNSAFE = "etny-pynithy-testnet-unsafe"
IMAGES = [CAS_MAINNET, CAS_TESTNET, UNSAFE]
FAILED = (1, 200.0)


def test_unsafe_only_when_every_cas_test_failed_and_an_unsafe_one_passed():
    assert unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_MAINNET: FAILED, CAS_TESTNET: (3, 150.0)}, 100.0)


def test_not_unsafe_only_while_a_cas_test_passes():
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm", CAS_TESTNET: "Qm"}, {CAS_MAINNET: FAILED}, 100.0)
    # A pass stands over an earlier failure count.
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm", CAS_MAINNET: "Qm"},
                                    {CAS_MAINNET: FAILED, CAS_TESTNET: FAILED}, 100.0)


def test_not_unsafe_only_while_a_cas_test_has_not_completed():
    # Never run (an unfunded network's handle runs none), or marked to run
    # again with no failure (a stale pass).
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_TESTNET: FAILED}, 100.0)
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_MAINNET: (0, 0.0), CAS_TESTNET: FAILED}, 100.0)


def test_not_unsafe_only_while_a_failed_cas_test_is_due_again():
    assert not unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_MAINNET: (2, 100.0), CAS_TESTNET: FAILED}, 100.0)
    assert unsafe_only_platform(IMAGES, {UNSAFE: "Qm"}, {CAS_MAINNET: (2, 100.5), CAS_TESTNET: FAILED}, 100.0)


def test_not_unsafe_only_without_a_passed_unsafe_test():
    retry = {CAS_MAINNET: FAILED, CAS_TESTNET: FAILED, UNSAFE: FAILED}
    assert not unsafe_only_platform(IMAGES, {}, retry, 100.0)
    assert not unsafe_only_platform([CAS_MAINNET, CAS_TESTNET], {}, retry, 100.0)
    # A pass of an image no handle tests does not count.
    assert not unsafe_only_platform([CAS_MAINNET, CAS_TESTNET], {UNSAFE: "Qm"}, retry, 100.0)


def test_a_platform_of_unsafe_tests_alone_is_unsafe_only_once_one_passed():
    assert unsafe_only_platform([UNSAFE, "etny-nodenithy-testnet-unsafe"], {UNSAFE: "Qm"}, {}, 100.0)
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
    monkeypatch.setattr(agent, "platform_test_images", [])
    monkeypatch.setattr(agent, "unsafe_only_decided", threading.Event())
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    return state


def fail(state, *images):
    for image in images:
        state.retry[image] = (1, time.monotonic() + 600)


def test_the_decision_is_made_once_and_again_at_each_start_of_the_threads(agent, monkeypatch, platform, caplog):
    caplog.set_level(logging.WARNING)
    selected = handles(monkeypatch, ["all"])
    agent.reset_unsafe_only_decision(selected.values())
    assert agent.platform_test_images == [image for network in selected.values()
                                          for image in config.integration_test_images(network)]
    provisioned = [image for image in agent.platform_test_images if not image.endswith("-unsafe")]
    assert {"etny-pynithy", "ecld-pynithy", "etny-pynithy-testnet", "etny-pynithy-testnet-pox10"} <= set(provisioned)
    fail(platform, *provisioned[:-1])
    platform.passed["ecld-pynithy-amoy-unsafe"] = "Qm"
    assert not agent.platform_is_unsafe_only()
    fail(platform, provisioned[-1])
    assert agent.platform_is_unsafe_only()
    assert caplog.messages.count(
        "Every integration test of a CAS-provisioned trustedzone failed and an -unsafe one passed: the platform runs "
        "the -unsafe trustedzones alone; the networks without one stop until the agent's next start or scheduler "
        "restart") == 1
    # Made, the decision holds through a later pass of a CAS test until the
    # threads start again, which makes it again.
    platform.passed["etny-pynithy-testnet"] = "Qm"
    assert agent.platform_is_unsafe_only()
    agent.reset_unsafe_only_decision(selected.values())
    assert not agent.platform_is_unsafe_only()
    del platform.passed["etny-pynithy-testnet"]
    assert agent.platform_is_unsafe_only()


def test_skip_integration_test_is_never_unsafe_only(agent, monkeypatch, platform):
    agent.reset_unsafe_only_decision(handles(monkeypatch, ["testnet"]).values())
    fail(platform, "etny-pynithy-testnet", "etny-nodenithy-testnet")
    platform.passed[UNSAFE] = "Qm"
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    assert not agent.platform_is_unsafe_only()


def test_start_threads_makes_the_decision_again(agent, monkeypatch, platform):
    selected = list(handles(monkeypatch, ["testnet"]).values())
    agent.unsafe_only_decided.set()
    manager = agent.TaskManager()
    monkeypatch.setattr(manager, "resilient_process", lambda network: None)
    manager.start_threads(selected)
    manager.executor.shutdown(wait=True)
    assert not agent.unsafe_only_decided.is_set()
    assert agent.platform_test_images == config.integration_test_images(selected[0])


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
    bloxberg testnet's -unsafe pynithy passed."""
    agent.reset_unsafe_only_decision(selected.values())
    fail(platform, *[image for image in agent.platform_test_images if not image.endswith("-unsafe")])
    platform.passed[UNSAFE] = "Qm"
    assert agent.platform_is_unsafe_only()


def test_a_handle_without_an_unsafe_trustedzone_stops_and_logs_it_once(agent, monkeypatch, platform, caplog):
    caplog.set_level(logging.WARNING)
    selected = handles(monkeypatch, ["all"])
    unsafe_only(agent, monkeypatch, platform, selected)
    stopped = {name for name, network in selected.items()
               if bare(agent, network)._EtnyPoXNode__stopped_on_unsafe_only_platform()}
    assert stopped == {"polygon_mainnet", "polygon_amoy_pox10", "bloxberg_mainnet", "bloxberg_testnet_pox10",
                       "iotex_testnet"}
    mainnet = bare(agent, selected["bloxberg_mainnet"])
    for _ in range(3):
        assert mainnet._EtnyPoXNode__stopped_on_unsafe_only_platform()
    line = ("The platform runs the -unsafe trustedzones alone and this network has none: no heartbeat, DP request "
            "or integration test on it until the agent's next start or scheduler restart")
    assert caplog.messages.count(line) == len(stopped) + 1
    assert not bare(agent, selected["bloxberg_mainnet"], replication_only=True)._EtnyPoXNode__stopped_on_unsafe_only_platform()


def test_no_handle_stops_until_the_platform_is_unsafe_only(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])
    agent.reset_unsafe_only_decision(selected.values())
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
    platform.passed["etny-pynithy-testnet"] = "Qm"
    agent.reset_unsafe_only_decision(selected.values())
    with pytest.raises(Proceeded):
        resume(agent, monkeypatch, bare(agent, selected["polygon_mainnet"]))
    # Without a CAS pass the restart's decision stops it again.
    del platform.passed["etny-pynithy-testnet"]
    agent.reset_unsafe_only_decision(selected.values())
    assert resume(agent, monkeypatch, bare(agent, selected["polygon_mainnet"])).waits == 1


def test_a_joined_testnet_handle_goes_on_on_an_unsafe_only_platform(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])
    unsafe_only(agent, monkeypatch, platform, selected)
    with pytest.raises(Proceeded):
        resume(agent, monkeypatch, bare(agent, selected["bloxberg_testnet"]))


def test_a_stopped_handle_runs_no_integration_test_at_its_start(agent, monkeypatch, platform):
    selected = handles(monkeypatch, ["all"])

    def started(name):
        node = bare(agent, selected[name])
        ran = []
        node._EtnyPoXNode__load_passed_integration_tests = lambda: None
        node._EtnyPoXNode__run_integration_test_if_due = ran.append
        node._EtnyPoXNode__run_start_integration_tests()
        assert agent.tests_settled(name).is_set()
        return ran

    agent.reset_unsafe_only_decision(selected.values())
    assert started("bloxberg_mainnet") == ["etny-pynithy"]
    unsafe_only(agent, monkeypatch, platform, selected)
    assert started("polygon_mainnet") == []
    assert started("bloxberg_testnet") == config.integration_test_images(selected["bloxberg_testnet"])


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
    agent.reset_unsafe_only_decision(selected.values())
    platform.passed["etny-pynithy"] = "Qm"
    with pytest.raises(Proceeded):
        node.process_dp_request()


# --- the joined handle's heartbeat -----------------------------------------

def test_a_joined_testnet_handle_running_its_unsafe_trustedzone_alone_beats_on_the_testnets_contract(
        agent, monkeypatch, platform, tmp_path):
    network = handles(monkeypatch, ["all"])["bloxberg_testnet"]
    assert network.heartbeat_contract_address == BLOXBERG_TESTNET_HEARTBEAT
    agent.reset_unsafe_only_decision([network])
    fail(platform, "etny-pynithy-testnet", "etny-nodenithy-testnet")
    platform.passed[UNSAFE] = "Qm"
    node = bare(agent, network)
    assert node._EtnyPoXNode__runnable_trustedzones() == {UNSAFE}
    assert not node._EtnyPoXNode__stopped_on_unsafe_only_platform()
    w3 = Web3()
    node._EtnyPoXNode__heart_beat = w3.eth.contract(address=w3.to_checksum_address(network.heartbeat_contract_address),
                                                    abi=Path(config.heart_beat_abi_filepath).read_text())
    node._EtnyPoXNode__pox_is_12 = True
    node.cache_config = SimpleNamespace(heart_beat_log_file_path=tmp_path / "heartbeat.etny")
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(
        wait_for_transaction_receipt=lambda transaction, timeout: SimpleNamespace(status=1)))
    node.get_transaction_build = lambda: {"nonce": 3, "chainId": network.chain_id, "from": NODE_ADDRESS,
                                          "gasPrice": network.gas_price, "gas": network.gas_limit}
    sent = []
    node.send_transaction = lambda transaction: sent.append(transaction) or "0xbeat"
    node._EtnyPoXNode__call_heart_beat()
    assert len(sent) == 1
    assert sent[0]["to"] == BLOXBERG_TESTNET_HEARTBEAT
    assert sent[0]["chainId"] == 8995
    assert sent[0]["data"] == node._EtnyPoXNode__heart_beat.encode_abi("logCall", ["v" + config.version])
    assert (tmp_path / "heartbeat.etny").exists()


def test_a_handle_with_nothing_runnable_skips_its_heartbeat(agent, monkeypatch, platform, tmp_path):
    network = handles(monkeypatch, ["all"])["bloxberg_mainnet"]
    agent.reset_unsafe_only_decision([network])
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
    joined = handles(monkeypatch, ["all"])[name]
    alone = handles(monkeypatch, [name])[name]
    for field in GAS_FIELDS:
        assert getattr(joined, field) == getattr(alone, field), field
    # A minimum set on the twin alone does not move the joined handle's.
    raised = handles(monkeypatch, ["all"], {f"{TWINS[name].upper()}_MINIMUM_GAS_AT_START": str(10**30)})[name]
    assert raised.minimum_gas_at_start == alone.minimum_gas_at_start


def test_a_network_that_ends_its_handle_is_restarted_on_its_own_thread(agent, monkeypatch):
    """process_network ends when the wallet is below the network's minimum
    (resume_processing's break) or raises; resilient_process restarts it and
    never lets it end the agent."""
    network = handles(monkeypatch, ["testnet"])["bloxberg_testnet"]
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
    assert calls == ["bloxberg_testnet"] * 3
