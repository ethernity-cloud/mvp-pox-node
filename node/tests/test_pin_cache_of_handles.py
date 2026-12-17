"""EtnyPoXNode.__init__ hands every handle of a network in one process the
one pin cache object of its file (ListCacheWithTimestamp.shared), and the
handle's Storage keeps that object as its cache. Two replication-only
handles of one network are built through __init__, with stand-ins for the
arguments, the chain client and the key, the hardware probe, the probe of
the PoX's generation, the node's UUID file and Storage, and the network's
folder under tmp_path: no RPC, no key, no Kubo, no file of the repository
written. The same on Windows and on POSIX."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

import cache_config
import utils

NODE = Path(__file__).resolve().parents[1]
ADDRESS = "0x" + "11" * 20


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Contract:
    def __init__(self, address, abi=None):
        self.address = address


class Web3:
    """The chain client's stand-in: contracts at their addresses, a funded
    wallet, no call to any node."""

    def __init__(self, provider):
        self.eth = SimpleNamespace(contract=Contract, get_balance=lambda address: 10 ** 30,
                                   get_transaction_count=lambda address: 0)
        self.middleware_onion = SimpleNamespace(inject=lambda *args, **kwargs: None)

    @staticmethod
    def HTTPProvider(url, **kwargs):
        return url

    @staticmethod
    def to_checksum_address(address):
        return address


class Storage:
    """Storage's stand-in, which keeps what it is made with."""

    def __init__(self, *args):
        self.cache = args[4]


def test_every_handle_of_a_network_holds_the_one_pin_cache_of_its_file_and_its_storage_keeps_it(
        agent, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    folder = cache_config.CacheConfig

    def config_of(name):
        made = folder(str(tmp_path / "node" / name))
        made.network_cache_filepath = tmp_path / "node" / "network_cache.txt"
        made.ipfs_version_filepath = tmp_path / "node" / "ipfs_version.txt"
        return made

    def bind(node):
        node._EtnyPoXNode__pox_is_20 = False
        node._EtnyPoXNode__reader = node._EtnyPoXNode__pricing = node._EtnyPoXNode__broker = None
        node._EtnyPoXNode__token = node._EtnyPoXNode__fee_percents = None

    monkeypatch.setattr(agent.EtnyPoXNode, "parse_arguments", lambda node, arguments, parser: None)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__bind_pox_generation", bind)
    monkeypatch.setattr(agent, "Web3", Web3)
    monkeypatch.setattr(agent.Account, "from_key", staticmethod(lambda key: SimpleNamespace(address=ADDRESS)))
    monkeypatch.setattr(agent, "get_node_geo", lambda: "geo")
    for probe in ("get_number_of_cpus", "get_free_memory", "get_free_storage"):
        monkeypatch.setattr(agent.HardwareInfoProvider, probe, staticmethod(lambda: 8))
    monkeypatch.setattr(agent, "CacheConfig", config_of)
    monkeypatch.setattr(agent, "get_or_generate_uuid", lambda path: "uuid")
    monkeypatch.setattr(agent, "Storage", Storage)
    network = SimpleNamespace(name="bloxberg_testnet", task_execution_price=1, rpc_url="http://rpc.invalid",
                              middleware=None, contract_address=ADDRESS, minimum_gas_at_start=0,
                              image_registry_contract_address=ADDRESS, heartbeat_contract_address=ADDRESS,
                              chain_id=8995, token_name="tETNY", trustedzone_images="etny-pynithy-testnet",
                              integration_test_images="etny-pynithy-testnet")
    first = agent.EtnyPoXNode(network, replication_only=True)
    second = agent.EtnyPoXNode(network, replication_only=True)
    path = tmp_path / "node" / "bloxberg_testnet" / "ipfs_cache.txt"
    assert first.ipfs_cache is second.ipfs_cache is utils.ListCacheWithTimestamp.shared(1, path, None)
    assert first.storage.cache is first.ipfs_cache and second.storage.cache is first.ipfs_cache
    cid = utils.unixfs_cid(b"recorded by one handle")
    first.ipfs_cache.add(cid)
    assert second.ipfs_cache.contains(cid) and path.exists()
