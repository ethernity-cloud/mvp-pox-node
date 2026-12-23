"""The row of bloxberg_testnet_pox20 in networks.ini, the network of the PoX
2.0 contracts deployed on the bloxberg testnet (chain 8995): the PoX
(PoxEntry, VERSION() "2.0") and its ECImageRegistryV4, the
EnclaveStateRegistry, the SessionRegistry, the ValidatorRegistry and the
ValidatorIpfsEndpoints at the addresses of line_table.DEPLOYED, no key of
the row empty, the trustedzones etny-pynithy-testnet-pox20 (tested) and
etny-nodenithy-testnet-pox20, the probe ecld-probe-{size}g and the network's
own blocks. Its -unsafe twin names none of those contracts and no
SessionRegistry. With its addresses the network binds its PoX on the chain
stand-in and finds the probe of a size in the newest ECImageRegistryV4
release that lists it, a release of probes alone among them."""
import importlib.util
import logging
import os
from pathlib import Path

import pytest
from eth_utils import is_checksum_address
from web3 import Web3

import bench_record
import config
import line_table
import probe_run
from chain_stand_in import Chain, Revert

NODE = Path(__file__).resolve().parents[1]
NAME = "bloxberg_testnet_pox20"
TWIN = "bloxberg_testnet_unsafe_pox20"
# The PoX's answers the bind reads: the contracts it names.
NAMED = {"matchingAddress": "0x" + "a2" * 20, "pricingAddress": "0x" + "a4" * 20, "readerAddress": "0x" + "a5" * 20,
         "reservationBrokerAddress": "0x" + "a3" * 20, "erc20Address": "0x" + "a6" * 20,
         "approvalsAddress": "0x" + "a7" * 20}


def section(shortname):
    """[(key, value)] of the lines KEY=value of the table's section whose
    shortname is `shortname`, from its header to its blank line."""
    text = config.NETWORKS_TABLE.read_text(encoding="utf-8")
    at = text.index(f"shortname={shortname}\n")
    start, end = text.rindex("\n[", 0, at) + 1, text.index("\n\n", at)
    lines = [line for line in text[start:end].split("\n")[1:] if line and not line.startswith("#")]
    return [tuple(line.split("=", 1)) for line in lines]


def test_the_rows_addresses_are_the_deployed_contracts_each_a_checksummed_address():
    row = config.network_table[NAME.upper()]
    held = {**{field: row.fields[field] for field in ("contract_address", "image_registry_contract_address")},
            **row.addresses}
    assert held == line_table.DEPLOYED
    assert all(is_checksum_address(address) for address in held.values())
    assert len(set(map(str.lower, held.values()))) == len(held)


def test_no_key_of_the_row_is_empty():
    keys = section(NAME.upper())
    assert [key for key, value in keys if value == ""] == []
    values = dict(keys)
    assert values["PROBE_IMAGE"] == "ecld-probe-{size}g" and values["BLOCK_NUMBERS"] == "own"
    assert values["TRUSTEDZONE_IMAGES"] == "etny-pynithy-testnet-pox20,etny-nodenithy-testnet-pox20"
    assert values["INTEGRATION_TEST_IMAGES"] == "etny-pynithy-testnet-pox20"
    assert set(line_table.DEPLOYED) - {"contract_address", "image_registry_contract_address"} <= set(values)


def test_the_twin_names_no_contract_and_no_session_registry():
    values = dict(section(TWIN.upper()))
    assert "CAS_SESSION_REGISTRY_ADDRESS" not in values
    for key in ("CONTRACT_ADDRESS", "IMAGE_REGISTRY_CONTRACT_ADDRESS", "ESR_CONTRACT_ADDRESS",
                "VALIDATOR_REGISTRY_ADDRESS", "IPFS_ENDPOINTS_ADDRESS"):
        assert values[key] == "", key
    assert config.network_table[TWIN.upper()].fields.get("probe_image", "") == ""


def test_every_network_of_trustedzones_a_cas_provisions_names_the_probe_and_no_twin_does():
    for name, row in config.network_table.items():
        assert row.fields.get("probe_image", "") == ("ecld-probe-{size}g" if name in line_table.CAS else ""), name


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node_bloxberg_row", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def loaded(monkeypatch):
    """The NetworkConfig of bloxberg_testnet_pox20 as config.parse_networks
    gives it with nothing set."""
    monkeypatch.setattr(os, "environ", {})
    families = list(config.NETWORKS.keys())
    arguments, _ = config.parse_arguments(families).parse_known_args(["-k", "none", "-n", NAME])
    (network,) = config.parse_networks(arguments, families)
    return network


# The releases of the registry stand-in, oldest first, {size: measurement}:
# a default securelock's release listing 1 and 2, then a release of probes
# alone listing 1, 2, 4 and 8.
RELEASES = [{1: b"\x01" * 32, 2: b"\x02" * 32}, {1: b"\x11" * 32, 2: b"\x12" * 32, 4: b"\x14" * 32, 8: b"\x18" * 32}]
CERT = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"


def bound(agent, monkeypatch, tmp_path):
    """(node, chain): an EtnyPoXNode built without __init__ on the network
    as the table loads it, its PoX and its image registry deployed on the
    chain stand-in at the row's addresses, its PoX bound (__bind_pox)."""
    network = loaded(monkeypatch)
    chain = Chain(chain_id=network.chain_id, head=1000)
    pox, registry = network.contract_address, network.image_registry_contract_address
    chain.deploy(pox, "pox")
    chain.answer(pox, "VERSION", "2.0")
    for function, address in NAMED.items():
        chain.answer(pox, function, address)
    chain.deploy(registry, "registry")
    chain.answer(registry, "defaultReleaseCount", len(RELEASES))
    chain.answer(registry, "probeMrenclave", lambda arguments, block: RELEASES[arguments[0]].get(arguments[1],
                                                                                                b"\x00" * 32))

    def latest(arguments, block):
        name, version = arguments
        size = name[len("ecld-probe-"):-1] if name.startswith("ecld-probe-") else None
        return (f"QmProbe{size}", CERT, f"QmCompose{size}") if version == "v3" and size else Revert()
    chain.answer(registry, "getLatestTrustedZoneImageCertPublicKey", latest)
    monkeypatch.setattr(agent, "retry", lambda fn, *args, **kwargs: (True, fn(*args)))
    w3 = Web3(chain)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    node._EtnyPoXNode__w3 = w3
    node._EtnyPoXNode__network_config = network
    node._EtnyPoXNode__address = "0x" + "11" * 20
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__etny = w3.eth.contract(address=pox, abi=Path(config.abi_filepath).read_text())
    node._EtnyPoXNode__image_registry = w3.eth.contract(address=registry,
                                                        abi=Path(config.image_registry_abi_filepath).read_text())
    node._EtnyPoXNode__bench_store = bench_record.BenchStore(tmp_path / "bench.json")
    node._EtnyPoXNode__probe_retry = (0, 0.0)
    node._EtnyPoXNode__bind_pox()
    return node, chain


def test_with_its_addresses_the_network_binds_on_the_chain_stand_in_and_finds_its_probe(agent, monkeypatch, tmp_path):
    import matching_node
    import pox_client
    node, chain = bound(agent, monkeypatch, tmp_path)
    assert isinstance(node._EtnyPoXNode__pox_client, pox_client.PoxClient)
    assert isinstance(node._EtnyPoXNode__matching, matching_node.MatchingNode)
    called = {Web3.to_checksum_address(params[0]["to"]) for method, params in chain.requests if method == "eth_call"}
    assert called == {line_table.DEPLOYED["contract_address"]}
    # The probe of each size of the test network's first release is the
    # newest release's that lists it, here the release of probes alone.
    for size in (1, 2, 4, 8):
        assert node._EtnyPoXNode__find_probe(size) == probe_run.ProbeImage(
            size, 1, RELEASES[1][size], f"ecld-probe-{size}g", f"QmProbe{size}", CERT, f"QmCompose{size}")
    assert node._EtnyPoXNode__find_probe(16) is None
    assert node._EtnyPoXNode__validator_registry_address() == line_table.DEPLOYED["VALIDATOR_REGISTRY_ADDRESS"]
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__advertised_record",
                        lambda self: ("etny-pynithy-testnet-pox20", {"gflops": 250}))
    assert node._EtnyPoXNode__probe_due(1_800_000_000, 0.0) is True
