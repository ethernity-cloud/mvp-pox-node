"""The delay between an agent's chain calls (config.NetworkConfig rpc_delay,
<NETWORK>_RPC_DELAY in milliseconds): etny-node.py sleeps rpc_delay / 1000
seconds in its loops, before most of their chain calls. networks.ini, the
release's table, gives polygon_mainnet 200 ms, the delay of every network
but the bloxberg testnet pair (0). A variable the process's environment
carries stands before the table's value, and the --<network>_rpc_delay
argument before both (config.parse_networks); a variable or an argument
that is no integer is refused.

The loops run on an EtnyPoXNode built without __init__ whose chain records
each read and whose sleeps are recorded, not slept. On polygon_mainnet, a legacy PoX without an Enclave State Registry, a
CAS session registry or a broker, a round of run_esr_replication_loop reads
the newest 200 orders for their results, the newest 200 DO requests and 200
orders for their inputs, and 200 orders, each with its DO request's metadata,
for their session rows, sleeping the delay before each order or request, then
the registered-image scan's head block and logs, and sleeps
ESR_REPLICATION_INTERVAL_SECONDS. On a PoX of 241 DO requests and n orders,
none of them OPEN, PROCESSING or AVAILABLE, a round reads the contract
204 + 4 min(n, 200) times after 200 + 3 min(n, 200) sleeps: 1,004 times after
800 sleeps from 200 orders, 160 s of sleep at 200 ms where 10 ms gives 8 s.
web3 posts three requests for a contract read (eth_chainId, eth_call,
eth_chainId) and one for a balance, the block number or logs: 3,014 requests a
round from 200 orders."""
import argparse
import importlib.util
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware
from web3.providers.rpc.utils import ExceptionRetryConfiguration

import config
from models import OrderStatus, RequestStatus
from utils import Cache, ListCacheWithTimestamp, unixfs_cid

NODE = Path(__file__).resolve().parents[1]
# Metadata 1 to 3 of every DO request: v3, naming the trustedzone
# ecld-pynithy, each string an order of it fetches a CID in canonical text
# (utils.request_cids), no input.
REQUEST_METADATA = (f"v3:{unixfs_cid(b'tree')}:ecld-pynithy:{unixfs_cid(b'compose')}:{unixfs_cid(b'challenge')}:"
                    f"certificate", f"v3:{unixfs_cid(b'code')}", "v3:")
VARIABLE = "POLYGON_MAINNET_RPC_DELAY"
ARGUMENT = "--polygon_mainnet_rpc_delay"
ADDRESS = "0x" + "11" * 20
# The storage ethStorageAddress() of the recorded PoX names.
STORAGE_CHECKSUM = Web3.to_checksum_address("0x" + "44" * 20)
# RPC_DELAY of each network in networks.ini, in milliseconds.
DELAYS = {
    "polygon_mainnet": 200,
    "polygon_amoy": 200,
    "polygon_amoy_unsafe": 200,
    "polygon_amoy_pox10": 200,
    "polygon_amoy_pox10_unsafe": 200,
    "bloxberg_mainnet": 200,
    "bloxberg_testnet": 0,
    "bloxberg_testnet_unsafe": 0,
    "bloxberg_testnet_pox10": 200,
    "bloxberg_testnet_pox10_unsafe": 200,
    "iotex_testnet": 200,
    "ethereum_sepolia": 200,
    "ethereum_sepolia_unsafe": 200,
    "litvm_liteforge": 200,
    "litvm_liteforge_unsafe": 200,
}
# The DO requests of the recorded PoX and, unless a test gives another count,
# its orders: more than the 200 a scan of the replication reads
# (config.do_request_scan_requests, config.esr_result_scan_orders).
ITEMS = 241
SCANNED = 200
# This node's standing DP request on the recorded PoX.
DP_REQUEST = 7
# The recorded chain's head, and the block the registered-image scan of the
# round before stopped at: within one range of logs_chunk_blocks (9000).
HEAD = 97_700_000
SCANNED_TO = HEAD - 300
# The head's timestamp, 2026-11-20T12:40:00Z, and every DO request's
# createdAt, a minute before it.
HEAD_TIMESTAMP = 1795178400
CREATED_AT = HEAD_TIMESTAMP - 60
# The lines of etny-node.py's entry point that load the networks, after
# conftest.py's stand-in for dependency_manager: the program of a process
# started in node/ with the agent's arguments, which prints the delay of the
# one network they name.
START = """
import sys, types
sys.modules["dependency_manager"] = types.SimpleNamespace(check_dependencies=lambda: None)
import config
network_names = list(config.NETWORKS.keys())
parser = config.parse_arguments(network_names)
args, unknown_args = parser.parse_known_args()
(network,) = config.parse_networks(args, parser, network_names)
print(network.rpc_delay)
"""


class RoundEnded(BaseException):
    """Raised by the recorded sleep of the replication interval: it ends
    run_esr_replication_loop after its first round."""


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def posts():
    """The JSON-RPC methods web3 posts for one read of the PoX
    (_getDORequestsCount, under 'read') and for one read of a balance, of
    the block number, of logs, of a storage word and of the latest block
    (under their methods): on an HTTPProvider
    with the retry configuration and the POA middleware
    EtnyPoXNode.__init__ gives its Web3 (a copy of that construction), whose
    posts are answered here and not sent. The web3 is the one installed
    where the suite runs; dependency_manager pins the agent's at 7.6.1."""
    w3 = Web3(Web3.HTTPProvider(
        "https://rpc.invalid", request_kwargs={"timeout": (3, 30)},
        exception_retry_configuration=ExceptionRetryConfiguration(
            errors=(ConnectionError, requests.ConnectionError, requests.HTTPError, requests.Timeout))))
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    pox = w3.eth.contract(address=Web3.to_checksum_address(ADDRESS), abi=config.abi_filepath.read_text())
    answers = {"eth_chainId": hex(137), "eth_call": "0x" + ITEMS.to_bytes(32, "big").hex(),
               "eth_getBalance": hex(10**18), "eth_blockNumber": hex(HEAD), "eth_getLogs": [],
               "eth_getStorageAt": "0x" + CREATED_AT.to_bytes(32, "big").hex(),
               "eth_getBlockByNumber": {"number": hex(HEAD), "timestamp": hex(HEAD_TIMESTAMP), "hash": "0x" + "00" * 32,
                                        "parentHash": "0x" + "00" * 32, "extraData": "0x", "transactions": []}}
    posted = []

    def post(endpoint_uri, data, **kwargs):
        request = json.loads(data)
        posted.append(request["method"])
        return json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": answers[request["method"]]}).encode()

    w3.provider._request_session_manager.make_post_request = post

    def methods(call, answer):
        del posted[:]
        assert call() == answer
        return list(posted)

    return {"read": methods(lambda: pox.caller()._getDORequestsCount(), ITEMS),
            "eth_getBalance": methods(lambda: w3.eth.get_balance(ADDRESS), 10**18),
            "eth_blockNumber": methods(lambda: w3.eth.block_number, HEAD),
            "eth_getLogs": methods(lambda: w3.eth.get_logs({"address": ADDRESS, "fromBlock": SCANNED_TO,
                                                            "toBlock": HEAD}), []),
            "eth_getStorageAt": methods(lambda: int.from_bytes(w3.eth.get_storage_at(STORAGE_CHECKSUM, 3), "big"),
                                        CREATED_AT),
            "eth_getBlockByNumber": methods(lambda: w3.eth.get_block("latest").timestamp, HEAD_TIMESTAMP)}


def load(monkeypatch, network, environment=None, arguments=()):
    """The NetworkConfig of `network` that config.parse_networks gives from
    the command line's `arguments`, an environment holding the variables
    `environment` and config.network_table."""
    monkeypatch.setattr(os, "environ", dict(environment or {}))
    family = network.split("_")[0].upper()
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", nargs="+")
    config.add_network_override_arguments(parser, [family])
    parsed = parser.parse_args(["--network", network, *arguments])
    (loaded,) = config.parse_networks(parsed, parser, [family])
    return loaded


def started(variable=None):
    """polygon_mainnet's delay in a process started in node/: the process
    runs START with the agent's arguments -k (required; the text given is no
    key) and -n, in this process's environment with POLYGON_MAINNET_RPC_DELAY
    at `variable`, without the variable for None."""
    environment = {name: value for name, value in os.environ.items() if name != VARIABLE}
    if variable is not None:
        environment[VARIABLE] = variable
    done = subprocess.run([sys.executable, "-c", START, "-k", "none", "-n", "polygon_mainnet"], cwd=NODE,
                          env=environment, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return int(done.stdout)


class Chain:
    """What an agent reads and sends on a legacy PoX: `requests` DO requests,
    BOOKED but those in `available`, unpinned, naming the trustedzone
    ecld-pynithy and created at CREATED_AT; `orders` CLOSED orders (order i
    of DO request i), none of them this node's; this node's AVAILABLE DP
    request; the heartbeat contract; the node's wallet; the head block HEAD
    at HEAD_TIMESTAMP and no logs; the storage ethStorageAddress() names,
    whose doRequestsList length slot (3) holds `requests` and whose every
    other word CREATED_AT. It stands for the PoX contract and for web3's eth
    namespace. Each read appends its name to `events`, with the order or
    request it reads, and `counted` is called at each read of the DO request
    count."""

    def __init__(self, requests=ITEMS, available=(), counted=lambda: None, orders=ITEMS):
        self.events = []
        self.requests = requests
        self.available = set(available)
        self.counted = counted
        self.orders = orders
        self.address = Web3.to_checksum_address(ADDRESS)
        self.functions = SimpleNamespace(
            _getMyDOOrders=lambda: SimpleNamespace(call=lambda transaction: self.read("_getMyDOOrders", [])),
            _placeOrder=self.placement,
            ethStorageAddress=lambda: SimpleNamespace(call=lambda: self.read("ethStorageAddress", STORAGE_CHECKSUM)),
            logCall=lambda version: SimpleNamespace(build_transaction=lambda fields: self.read("logCall built", {})))

    def read(self, name, answer):
        self.events.append(name)
        return answer

    def caller(self):
        return self

    @property
    def block_number(self):
        return self.read("eth_blockNumber", HEAD)

    def get_logs(self, filter_params):
        return self.read("eth_getLogs", [])

    def get_balance(self, address):
        return self.read("eth_getBalance", 10**18)

    def get_transaction_count(self, address):
        return self.read("eth_getTransactionCount", 3)

    def get_block(self, block):
        return self.read("eth_getBlockByNumber", SimpleNamespace(number=HEAD, timestamp=HEAD_TIMESTAMP,
                                                                 baseFeePerGas=100 * 10**9))

    def _getOrdersCount(self):
        return self.read("_getOrdersCount", self.orders)

    def _getOrder(self, order):
        return self.read(f"_getOrder({order})", (ADDRESS, ADDRESS, order, order, OrderStatus.CLOSED))

    def _getDORequestsCount(self):
        self.counted()
        return self.read("_getDORequestsCount", self.requests)

    def _getDORequest(self, request):
        status = RequestStatus.AVAILABLE if request in self.available else RequestStatus.BOOKED
        return self.read(f"_getDORequest({request})", (ADDRESS, 1, 1, 1, 1, 60, 3, status))

    def _getDORequestMetadata(self, request):
        return self.read(f"_getDORequestMetadata({request})", (ADDRESS, *REQUEST_METADATA, ""))

    def _getDPRequest(self, request):
        return self.read(f"_getDPRequest({request})", (ADDRESS, 1, 1, 1, 1, 60, 3, RequestStatus.AVAILABLE))

    def placement(self, do_request, dp_request):
        name = f"_placeOrder({do_request}, {dp_request})"
        return SimpleNamespace(call=lambda transaction: self.read(f"{name} simulated", None),
                               build_transaction=lambda fields: self.read(f"{name} built", {}))

    def getNodesCount(self):
        return self.read("getNodesCount", 1)


def node_on(agent, monkeypatch, network, chain, sleep=None):
    """An EtnyPoXNode of `network` (a NetworkConfig) built without __init__
    on the recorded `chain`, its PoX and its web3, whose sleeps go to
    `sleep`, by default appended to the chain's events in seconds, and are
    not slept: no RPC, no key."""
    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=sleep or chain.events.append, time=time.time,
                                                       monotonic=time.monotonic))
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    node._EtnyPoXNode__network_config = network
    node._EtnyPoXNode__network = network.name
    node._EtnyPoXNode__etny = chain
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=chain, to_wei=Web3.to_wei, from_wei=Web3.from_wei)
    return node


def replication_round(agent, monkeypatch, directory, network, orders=ITEMS):
    """The events of the first round of run_esr_replication_loop on
    `network`, ended by the sleep of its interval, the last event: a handle
    of a legacy PoX (no broker) of ITEMS DO requests and `orders` orders
    without an Enclave State Registry or a CAS session registry, whose
    registered-image scan continues from SCANNED_TO, its progress in
    `directory`; Kubo holds no pin, the disk 100 GB free (above
    config.esr_min_free_storage_gb), and no scan finds anything to pin."""
    chain = Chain(orders=orders)
    interval = config.esr_replication_interval_seconds

    def sleep(seconds):
        chain.events.append(seconds)
        if seconds == interval:
            raise RoundEnded

    node = node_on(agent, monkeypatch, network, chain, sleep)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 100))
    node._EtnyPoXNode__esr = None
    node._EtnyPoXNode__cas_session_registry = None
    node._EtnyPoXNode__broker = None
    node._EtnyPoXNode__image_registry_v2 = Web3().eth.contract(
        address=Web3.to_checksum_address(network.image_registry_contract_address), abi=agent.IMAGE_REGISTRY_V2_ABI)
    node._EtnyPoXNode__image_registry_last_block = SCANNED_TO
    node._EtnyPoXNode__image_pin_thread = None
    node._EtnyPoXNode__peerings_checked = False
    node.esr_progress = Cache(10_000_000, directory / "esr_progress.json")
    node.ipfs_cache = ListCacheWithTimestamp(10_000_000, directory / "ipfs_cache.txt", logging.getLogger("test"))
    node.storage = SimpleNamespace(connected=True, recursive_pins=set, reprovide_recent=lambda: None,
                                   sync_chain_peers=lambda multiaddrs: None)
    with pytest.raises(RoundEnded):
        node.run_esr_replication_loop()
    return chain.events


def scan(delay, *reads):
    """The events of a scan of the SCANNED newest of ITEMS orders or DO
    requests, the newest first: a sleep of `delay` seconds before each, then
    its `reads`."""
    return [event for item in range(ITEMS - 1, ITEMS - 1 - SCANNED, -1)
            for event in (delay, *(f"{read}({item})" for read in reads))]


def reads(events):
    return [event for event in events if isinstance(event, str)]


def sleeps(events):
    return [event for event in events if not isinstance(event, str)]


def posted(read, posts):
    """The requests web3 posts for a recorded read: those of its method for
    a read of web3's eth namespace, those of a contract read otherwise."""
    return len(posts[read] if read in posts else posts["read"])


def test_the_releases_file_gives_each_network_its_delay(monkeypatch):
    delays = {name: load(monkeypatch, name).rpc_delay for name in config.available_networks()}
    assert delays == DELAYS


def test_polygon_mainnet_takes_200_ms_on_a_block_time_of_2_s_as_polygon_amoy(monkeypatch):
    mainnet = load(monkeypatch, "polygon_mainnet")
    amoy = load(monkeypatch, "polygon_amoy")
    assert (mainnet.rpc_delay, mainnet.block_time) == (200, 2)
    assert (amoy.rpc_delay, amoy.block_time) == (200, 2)


def test_a_variable_of_the_environment_stands_before_the_files(monkeypatch):
    delays = [load(monkeypatch, "polygon_mainnet", environment).rpc_delay
              for environment in ({}, {VARIABLE: "50"}, {VARIABLE: "0"})]
    assert delays == [200, 50, 0]
    # A variable that is no integer is refused: the table's 200 does not stand
    # in for it.
    for text in ("abc", "", "0.2"):
        with pytest.raises(EnvironmentError, match="Invalid integer value for POLYGON_MAINNET_RPC_DELAY"):
            load(monkeypatch, "polygon_mainnet", {VARIABLE: text})


def test_the_argument_stands_before_the_environment_and_the_file(monkeypatch):
    delays = [load(monkeypatch, "polygon_mainnet", environment, arguments).rpc_delay
              for environment, arguments in (({}, ()), ({}, (ARGUMENT, "350")), ({VARIABLE: "50"}, (ARGUMENT, "350")),
                                             ({VARIABLE: "50"}, (ARGUMENT, "0")))]
    assert delays == [200, 350, 350, 0]
    # An argument that is no integer ends the parse: neither the
    # environment's 50 nor the table's 200 stands in for it.
    with pytest.raises(SystemExit):
        load(monkeypatch, "polygon_mainnet", {VARIABLE: "50"}, (ARGUMENT, "abc"))


def test_a_process_started_in_node_loads_the_files_delay_and_the_environments_before_it():
    assert [started(), started("50")] == [200, 50]


def test_a_replication_round_on_polygon_mainnet_posts_3014_requests_after_800_sleeps_of_the_delay(
        agent, monkeypatch, tmp_path, posts):
    # polygon_mainnet's configuration names no Enclave State Registry, CAS
    # session registry or validator registry: the round reads none of them,
    # and its peer sync reads no validator's IPFS endpoint from the chain.
    for addresses in (config.esr_contract_addresses, config.cas_session_registry_addresses,
                      config.validator_registry_addresses):
        assert "POLYGON_MAINNET" not in addresses
    assert posts == {"read": ["eth_chainId", "eth_call", "eth_chainId"], "eth_getBalance": ["eth_getBalance"],
                     "eth_blockNumber": ["eth_blockNumber"], "eth_getLogs": ["eth_getLogs"],
                     "eth_getStorageAt": ["eth_getStorageAt"], "eth_getBlockByNumber": ["eth_getBlockByNumber"]}
    events = replication_round(agent, monkeypatch, tmp_path, load(monkeypatch, "polygon_mainnet"))
    results = ["_getOrdersCount"] + scan(0.2, "_getOrder")
    inputs = ["_getDORequestsCount"] + scan(0.2, "_getDORequest") + ["_getOrdersCount"] + scan(0.2, "_getOrder")
    sessions = ["_getOrdersCount"] + scan(0.2, "_getOrder", "_getDORequestMetadata")
    assert events == (results + inputs + sessions + ["eth_blockNumber", "eth_getLogs"]
                      + [config.esr_replication_interval_seconds])
    work = events[:-1]
    assert len([read for read in reads(work) if read not in posts]) == 1004
    assert (sum(posted(read, posts) for read in reads(work)), len(sleeps(work))) == (3014, 800)
    assert sum(sleeps(work)) == pytest.approx(160)
    # The same round at 10 ms, given through the environment.
    work = replication_round(agent, monkeypatch, tmp_path, load(monkeypatch, "polygon_mainnet", {VARIABLE: "10"}))[:-1]
    assert len(sleeps(work)) == 800
    assert sum(sleeps(work)) == pytest.approx(8)


def test_a_round_sleeps_200_times_for_the_do_requests_and_3_times_for_each_order_up_to_200(
        agent, monkeypatch, tmp_path, posts):
    # Beside the newest 200 of the 241 DO requests, the round reads the newest
    # 200 orders, or all of fewer, in three scans: 204 + 4 min(n, 200)
    # contract reads after 200 + 3 min(n, 200) sleeps of the delay.
    network = load(monkeypatch, "polygon_mainnet")
    for orders in (0, 1, 150, 199, 200, ITEMS):
        work = replication_round(agent, monkeypatch, tmp_path, network, orders)[:-1]
        counted = min(orders, SCANNED)
        assert (len([read for read in reads(work) if read not in posts]), len(sleeps(work))) == (
            204 + 4 * counted, 200 + 3 * counted), orders
    # 150 orders: 650 sleeps, 130 s at 200 ms where 10 ms gives 6.5 s.
    assert sum(sleeps(replication_round(agent, monkeypatch, tmp_path, network, 150)[:-1])) == pytest.approx(130)
    network = load(monkeypatch, "polygon_mainnet", {VARIABLE: "10"})
    assert sum(sleeps(replication_round(agent, monkeypatch, tmp_path, network, 150)[:-1])) == pytest.approx(6.5)


