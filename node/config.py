import os, sys, signal
import argparse
import logging.handlers
from os.path import expanduser
from dataclasses import dataclass, fields, replace, MISSING
from typing import List
from pathlib import Path
import dependency_manager
from distutils.util import strtobool

dependency_manager.check_dependencies()

import psutil
from utils import HardwareInfoProvider, UNSAFE_TRUSTEDZONE_SUFFIX
from minio import Minio
from dotenv import load_dotenv

# Load variables from .env if it exists
if os.path.exists('.env'):
    load_dotenv('.env')

# logger
logger = logging.getLogger("ETNY NODE")
handler = logging.handlers.RotatingFileHandler('/var/log/etny-node.log', maxBytes=2048000, backupCount=5)
formatter = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')
handler.setFormatter(formatter)
logger.addHandler(handler)
logger.setLevel(logging.DEBUG if os.environ.get('LOG_LEVEL') == 'debug' else logging.INFO)

version = os.environ.get('VERSION', "LEGACY")
ipfs_swarm_default = os.environ.get('IPFS_SWARM', "/dns4/ipfs.ethernity.cloud/tcp/4001/p2p/QmRBc1eBt4hpJQUqHqn6eA8ixQPD3LFcUDsn6coKBQtia5")
ipfs_connect_url_default = os.environ.get('IPFS_CONNECT_URL', "/ip4/127.0.0.1/tcp/5001/http")
ipfs_timeout_default = int(os.environ.get('IPFS_TIMEOUT', 30))
# The HTTP gateway a download falls back to when the local Kubo cannot fetch
# a CID (utils.Storage.download): the bootnode's, which serves /ipfs/<cid>
# from its Kubo's gateway port and holds every artefact the network pins.
ipfs_gateway_url_default=os.environ.get('IPFS_GATEWAY_URL', 'https://ipfs.ethernity.cloud')
# How long a locally pinned IPFS object is kept before the periodic cleanup
# unpins and removes it. Objects the node still needs are exempt regardless of
# age: the trustedzone images, and any CID that is still the CURRENT ESR state
# for some enclave/key (only superseded state versions expire).
# 0 disables age-based cleanup entirely.
ipfs_pin_retention_days_default = float(os.environ.get('IPFS_PIN_RETENTION_DAYS', 7))
# Minimum minutes between cleanup runs. The cleanup is triggered from the
# order-processing loop (the same place that calls the heartbeat), so this
# throttles it to at most once per interval.
ipfs_cleanup_interval_minutes_default = float(os.environ.get('IPFS_CLEANUP_INTERVAL_MINUTES', 60))
# How long an enclave image tree extracted under node/<network>/<cid>/ (a
# securelock or trustedzone Docker registry) is kept after an order or
# integration test on this node last downloaded or reused it. The
# latest trustedzone of each configured name is kept regardless. 0 disables the
# removal, as IPFS_PIN_RETENTION_DAYS=0 does: the sweep runs with the pin
# cleanup.
image_tree_retention_days_default = float(os.environ.get('IMAGE_TREE_RETENTION_DAYS', 2))
skip_integration_test = strtobool(os.environ.get('SKIP_INTEGRATION_TEST', "False"))
kubo_url_default = os.environ.get('KUBO_URL')
kubo_version_default =  os.environ.get('KUBO_VERSION')
# ESR relay: the enclave signs each state commit (commitFor) and the NODE
# submits it and pays gas, so no enclave wallet needs funding. To stop a
# malicious payload from draining the operator, the node caps the CUMULATIVE
# gas it spends relaying commits and session rows for ONE order, in wei of the
# native gas token; a transaction that would push the order's total over the
# cap is refused (an ESR refusal is surfaced to the trustedzone as evidence,
# which terminates the order). <NETWORK>_ESR_RELAY_GAS_BUDGET_WEI sets a
# network's cap; ESR_RELAY_GAS_BUDGET_WEI (0.1 of the native token) is the cap
# of the networks without one. At Amoy's gas price a metadata row costs about
# 0.012 POL, so its .env sets 1 POL.
esr_relay_gas_budget_wei_default = int(os.environ.get('ESR_RELAY_GAS_BUDGET_WEI', 10**17))
# eth_getLogs: the widest block range one scan of the agent requests from a
# network's RPC (utils.block_ranges, an inclusive range of at most this many
# blocks). <NETWORK>_LOGS_CHUNK_BLOCKS sets a network's; without the variable
# a network takes its network_field_defaults entry, else 9000. The LiteForge
# RPC (rpc.testnet.liteforge.zeeve.net) refuses a range of more than 3000
# blocks ("eth_getLogs range exceeds 3000 blocks; split the range"), so the
# LitVM pair's is 3000.
logs_chunk_blocks_default = 9000
# A DO request created more than this many seconds before the timestamp of
# the chain's latest block takes no order from the agent (etny-node.py
# __do_request_age_boundary). <NETWORK>_DO_REQUEST_MAX_AGE_SECONDS sets a
# network's; DO_REQUEST_MAX_AGE_SECONDS (node/.env: 86400) every other's.
do_request_max_age_seconds_default = int(os.environ.get('DO_REQUEST_MAX_AGE_SECONDS', 86400))
# The values of a network's defaulted NetworkConfig fields when their
# variables are unset, {<PREFIX>: {field: value}}; parse_networks applies
# them.
network_field_defaults = {
    "LITVM_LITEFORGE": {"logs_chunk_blocks": 3000},
    "LITVM_LITEFORGE_UNSAFE": {"logs_chunk_blocks": 3000},
}

@dataclass(frozen=True)
class NetworkConfig:
    name: str
    network_type: str
    rpc_url: str
    rpc_delay: int
    chain_id: int
    block_time: int
    contract_address: str
    heartbeat_contract_address: str
    image_registry_contract_address: str
    token_name: str
    gas_price_measure: str
    minimum_gas_at_start: int
    task_execution_price: int
    # The trustedzones the node tests (comma-separated names from
    # trustedzone_images); a tested trustedzone runs once its own test passed.
    integration_test_images: str
    # The network's trustedzones, comma-separated "name:requirement" (see
    # trustedzone_requirements); the node runs an untested one once a passed
    # integration test covers its requirement.
    trustedzone_images: str
    eip1559: bool
    middleware: str
    gas_price: int
    gas_limit: int
    max_priority_fee_per_gas: int
    max_fee_per_gas: int
    reward_type: int
    network_fee: int
    enclave_fee: int
    # Set from <NETWORK>_ESR_RELAY_GAS_BUDGET_WEI when the variable exists.
    esr_relay_gas_budget_wei: int = esr_relay_gas_budget_wei_default
    # The widest eth_getLogs block range of one scan on this network
    # (<NETWORK>_LOGS_CHUNK_BLOCKS, else network_field_defaults, else 9000).
    logs_chunk_blocks: int = logs_chunk_blocks_default
    # The age, in seconds before the latest block's timestamp, beyond which a
    # DO request takes no order on this network
    # (<NETWORK>_DO_REQUEST_MAX_AGE_SECONDS, else DO_REQUEST_MAX_AGE_SECONDS).
    do_request_max_age_seconds: int = do_request_max_age_seconds_default
    # The operator's tip in token weis per CU-hour, added to the gas tip of a
    # 1.2 DP request (<NETWORK>_TIP_PER_CU_HOUR_WEI).
    tip_per_cu_hour_wei: int = 0
    # Whether the node's 1.2 DP request accepts reserved orders placed by the
    # reservation broker (<NETWORK>_ACCEPT_RESERVED).
    accept_reserved: bool = True
    # A farm invitation "<farm>:<expiresAt>:<signature>" the node joins on a
    # broker network (<NETWORK>_FARM_INVITE); empty for none.
    farm_invite: str = ''
    # Whether the node accepts the handovers its farm's members announce
    # (<NETWORK>_FARM_ACCEPT).
    farm_accept: bool = True

# Platform requirements a trustedzone names in <NETWORK>_TRUSTEDZONE_IMAGES:
#   dcap  provisioned by a CAS, which admits the enclave on a DCAP quote: the
#         platform must produce one.
#   sgx   runs without a CAS (the -unsafe testnet variants): any platform with
#         hardware SGX.
TRUSTEDZONE_REQUIREMENTS = ("dcap", "sgx")


def trustedzone_requirements(spec: str) -> dict:
    """{trustedzone name: platform requirement} from a TRUSTEDZONE_IMAGES
    value: comma-separated "name:requirement", where a bare name is "dcap"."""
    requirements = {}
    for item in spec.split(','):
        name, _, requirement = item.strip().partition(':')
        if not name:
            continue
        requirement = requirement.strip() or "dcap"
        if requirement not in TRUSTEDZONE_REQUIREMENTS:
            raise EnvironmentError(
                f"trustedzone {name}: unknown platform requirement {requirement!r} "
                f"(one of {', '.join(TRUSTEDZONE_REQUIREMENTS)})")
        requirements[name.strip()] = requirement
    return requirements


def integration_test_images(network_config) -> list:
    """The trustedzones a network's integration tests run, in order."""
    return [name.strip() for name in network_config.integration_test_images.split(',') if name.strip()]


NETWORKS = {
    "POLYGON": ["MAINNET", "AMOY", "AMOY_UNSAFE", "AMOY_POX10", "AMOY_POX10_UNSAFE"],
    "BLOXBERG": ["MAINNET", "TESTNET", "TESTNET_UNSAFE", "TESTNET_POX10", "TESTNET_POX10_UNSAFE"],
    "IOTEX": ["TESTNET"],
    "ETHEREUM": ["SEPOLIA", "SEPOLIA_UNSAFE"],
    "LITVM": ["LITEFORGE", "LITEFORGE_UNSAFE"],
}

# An -unsafe network has the chain, contracts, heartbeat and wallet of the
# network it is named after and runs only that network's -unsafe
# trustedzones: the ones that run without a CAS, for hardware SGX platforms
# the CAS cannot attest. "all", "auto", no --network and the legacy name
# "testnet" select each selected network's -unsafe twin with it, but one
# whose chain or contracts differ (with_unsafe_twins), and join_unsafe_twins
# joins the two; a list of network names selects one only when it names it.
# The trustedzones' suffix, UNSAFE_TRUSTEDZONE_SUFFIX, is defined in utils.
UNSAFE_NETWORK_SUFFIX = "_unsafe"
# The NetworkConfig fields in which an -unsafe twin holds its network's value
# (twin_mismatch), each with what it names.
TWIN_SHARED_FIELDS = (("chain_id", "chain"), ("contract_address", "protocol contract"),
                      ("heartbeat_contract_address", "heartbeat contract"))


def available_networks() -> list:
    """Every network NETWORKS defines, lowercase, as --network takes them."""
    return [f"{network}_{suffix}".lower() for network, suffixes in NETWORKS.items()
            for suffix in suffixes]


def is_unsafe_network(name: str) -> bool:
    return name.lower().endswith(UNSAFE_NETWORK_SUFFIX)


def unsafe_twin(name: str):
    """The -unsafe network named after `name`, if NETWORKS defines one."""
    twin = f"{name.lower()}{UNSAFE_NETWORK_SUFFIX}"
    return twin if twin in available_networks() else None


def twin_mismatch(network, twin):
    """The first (field, what it names) of TWIN_SHARED_FIELDS in which the
    -unsafe `twin` does not hold `network`'s value, addresses compared in any
    letter case; None when it holds every one."""
    for field, what in TWIN_SHARED_FIELDS:
        if str(getattr(twin, field)).lower() != str(getattr(network, field)).lower():
            return field, what
    return None


def with_unsafe_twins(networks: list, load) -> list:
    """`networks` (NetworkConfigs) with, after each one that has an -unsafe
    twin (unsafe_twin) not among them, the twin's NetworkConfig as
    load(name) gives it. A twin whose chain, protocol contract or heartbeat
    contract is not its network's (twin_mismatch) is left out, and a
    warning names the field."""
    names = {network.name for network in networks}
    selected = []
    for network in networks:
        selected.append(network)
        name = unsafe_twin(network.name)
        if name is None or name in names:
            continue
        twin = load(name)
        mismatch = twin_mismatch(network, twin)
        if mismatch is not None:
            field, what = mismatch
            logger.warning(f"{name} does not run with {network.name}: its {what} ({name.upper()}_{field.upper()} "
                           f"{getattr(twin, field)}) is not {network.name}'s ({getattr(network, field)})")
            continue
        selected.append(twin)
    return selected


# The testnet copies of the mainnets' PoX 1.0: bloxberg mainnet's 1.0
# contracts on chain 8995 beside bloxberg_testnet, Polygon mainnet's on Amoy
# beside polygon_amoy. Each has a PoX, an image registry and a heartbeat of
# its own and trustedzones signed --production and provisioned by Scontain's
# CAS, as its mainnet's; its -unsafe twin (bloxberg_testnet_pox10_unsafe,
# polygon_amoy_pox10_unsafe) runs the copy's -unsafe trustedzones on the
# copy's contracts.
POX10_TESTNETS = ("bloxberg_testnet_pox10", "polygon_amoy_pox10")
# The networks "all", "auto" (the installer's AUTO) and an agent started
# without --network select, each with its -unsafe twin (with_unsafe_twins):
# the mainnets, which run PoX 1.0, and the testnet copies of their PoX 1.0.
# The PoX 2.0 testnets (bloxberg_testnet, polygon_amoy, ethereum_sepolia,
# litvm_liteforge), their -unsafe twins and iotex_testnet run when named.
DEFAULT_NETWORKS = ("polygon_mainnet", "bloxberg_mainnet") + POX10_TESTNETS


def check_trustedzone_names(network_config) -> None:
    """An -unsafe network's trustedzones all end in -unsafe and no other
    network's does, so a CAS-less trustedzone runs only where it was chosen."""
    unsafe = is_unsafe_network(network_config.name)
    for name in trustedzone_requirements(network_config.trustedzone_images):
        if name.endswith(UNSAFE_TRUSTEDZONE_SUFFIX) != unsafe:
            raise EnvironmentError(
                f"{network_config.name}: trustedzone {name} "
                + (f"does not end in {UNSAFE_TRUSTEDZONE_SUFFIX}; an -unsafe network runs "
                   f"only -unsafe trustedzones" if unsafe else
                   f"runs without a CAS; it belongs to "
                   f"{network_config.name}{UNSAFE_NETWORK_SUFFIX}"))


def join_unsafe_twins(networks: list) -> list:
    """One configuration per protocol contract. An -unsafe network selected
    together with the network it is named after joins that network: one agent
    handle on their shared contract, running both networks' trustedzones and
    integration tests and sending its heartbeat to that network's heartbeat
    contract. Selected alone, it runs under its own name. A twin whose chain,
    protocol contract or heartbeat contract is not its network's raises
    EnvironmentError."""
    by_name = {n.name: n for n in networks}
    joined = []
    for n in networks:
        if is_unsafe_network(n.name) and n.name[:-len(UNSAFE_NETWORK_SUFFIX)] in by_name:
            continue
        twin = by_name.get(f"{n.name}{UNSAFE_NETWORK_SUFFIX}")
        if twin is not None:
            mismatch = twin_mismatch(n, twin)
            if mismatch is not None:
                field, what = mismatch
                raise EnvironmentError(
                    f"{twin.name} must name the {what} of {n.name} ({getattr(n, field)}), "
                    f"not {getattr(twin, field)}")
            n = replace(n,
                        trustedzone_images=f"{n.trustedzone_images},{twin.trustedzone_images}",
                        integration_test_images=f"{n.integration_test_images},{twin.integration_test_images}")
        joined.append(n)
    return joined


def parse_bool(value: str) -> bool:
    """The bool of a NetworkConfig bool field's text ("0", "false", "no",
    "1", "true", "yes", ...): strtobool's 0/1 as a bool, which web3 takes
    for an ABI bool argument (setAcceptsReserved) where an int is refused.
    A text that is no boolean raises ValueError."""
    return bool(strtobool(value))


# The table of the networks, networks.ini at the repository's root, found
# from this file's place: etny-node-installer.sh reads its numbered sections
# for its menu, load_table every section.
NETWORKS_TABLE = Path(__file__).resolve().parents[1] / "networks.ini"
# The NetworkConfig fields whose value is the table's alone: no command-line
# argument is defined for them and no variable of the environment is read
# for them.
RELEASE_FIELDS = ("network_type", "chain_id", "block_time", "contract_address", "heartbeat_contract_address",
                  "image_registry_contract_address", "token_name", "gas_price_measure", "eip1559", "middleware",
                  "reward_type", "network_fee", "enclave_fee", "integration_test_images", "trustedzone_images")
# The keys of the addresses the table holds for a network beside its
# NetworkConfig fields; a network without such an address has no key.
ADDRESS_KEYS = ("ESR_CONTRACT_ADDRESS", "CAS_SESSION_REGISTRY_ADDRESS", "VALIDATOR_REGISTRY_ADDRESS",
                "IPFS_ENDPOINTS_ADDRESS")
# The keys of the installer's menu: they name no setting.
MENU_KEYS = ("name", "shortname", "description")
# The characters no line of the table holds but a comment: the installer cuts
# a line at ';' and '#' and passes it through xargs, which stops at an
# unmatched quote and takes a backslash as an escape.
TABLE_REFUSED_CHARACTERS = "#;'\"\\"


@dataclass(frozen=True)
class NetworkRow:
    """A network's section of the table: its NetworkConfig fields by name,
    each a value of the field's type, and its addresses by key
    (ADDRESS_KEYS)."""
    fields: dict
    addresses: dict


def table_value(field, text: str):
    """`text` as a value of the NetworkConfig `field`'s type; ValueError
    when it is none."""
    if field.type == bool:
        return parse_bool(text)
    if field.type == int:
        return int(text)
    return text


def load_table(path) -> dict:
    """{<NETWORK>: NetworkRow} of every network of NETWORKS, read from the
    table at `path`. A blank line, and a line whose first character but
    white space is '#' or ';', is passed over; every other line is a section
    "[<name>]" or "KEY=value" in a section, each without the white space at
    its ends. A section is the network its shortname names; a key is one of
    MENU_KEYS, the name of a NetworkConfig field but name in capitals, or one
    of ADDRESS_KEYS. Raises EnvironmentError, naming the file and the line,
    the section or the network, when the file cannot be read; when a line is
    none of these, or holds a character of TABLE_REFUSED_CHARACTERS; when a
    section, a key of a section or a shortname stands twice; when a section
    has no shortname or one that names no network of NETWORKS; when a value
    is no value of its field's type; when a network of NETWORKS has no
    section; and when a section lacks a field of RELEASE_FIELDS or a field
    without a default."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise EnvironmentError(f"{path}: the table of networks cannot be read: {error}") from error
    field_of = {field.name.upper(): field for field in fields(NetworkConfig) if field.name != "name"}
    sections = {}
    section = None
    for number, line in enumerate(lines, start=1):
        text = line.strip()
        if not text or text[0] in "#;":
            continue
        where = f"{path} line {number}"
        if any(character in text for character in TABLE_REFUSED_CHARACTERS):
            raise EnvironmentError(f"{where}: holds one of {' '.join(TABLE_REFUSED_CHARACTERS)} outside a comment, "
                                   f"which etny-node-installer.sh cuts the line at or breaks on")
        if text.startswith("[") and text.endswith("]"):
            name = text[1:-1].strip()
            if name in sections:
                raise EnvironmentError(f"{where}: section [{name}] stands twice")
            section = sections[name] = {}
            continue
        key, equals, value = text.partition("=")
        key = key.strip()
        if section is None or not equals or not key:
            raise EnvironmentError(f"{where}: neither a section nor KEY=value in a section")
        if key not in MENU_KEYS and key not in field_of and key not in ADDRESS_KEYS:
            raise EnvironmentError(f"{where}: unknown key {key}")
        if key in section:
            raise EnvironmentError(f"{where}: key {key} stands twice in its section")
        section[key] = (value.strip(), where)
    networks = {name.upper() for name in available_networks()}
    rows = {}
    for name, keys in sections.items():
        shortname = keys.get("shortname", ("", None))[0]
        if shortname not in networks:
            raise EnvironmentError(f"{path} section [{name}]: its shortname {shortname!r} names no network of "
                                   f"config.NETWORKS")
        if shortname in rows:
            raise EnvironmentError(f"{path} section [{name}]: another section names {shortname}")
        values, addresses = {}, {}
        for key, (text, where) in keys.items():
            if key in ADDRESS_KEYS:
                addresses[key] = text
            elif key in field_of:
                field = field_of[key]
                try:
                    values[field.name] = table_value(field, text)
                except ValueError:
                    raise EnvironmentError(f"{where}: {key} {text!r} is no {field.type.__name__}") from None
        lacking = [key for key, field in field_of.items() if field.name not in values
                   and (field.name in RELEASE_FIELDS or field.default is MISSING)]
        if lacking:
            raise EnvironmentError(f"{path} section [{name}]: {shortname} lacks {', '.join(lacking)}")
        rows[shortname] = NetworkRow(values, addresses)
    absent = sorted(networks - set(rows))
    if absent:
        raise EnvironmentError(f"{path}: no section names {', '.join(absent)}")
    return rows


try:
    network_table = load_table(NETWORKS_TABLE)
except EnvironmentError as error:
    logger.error(f"Environment configuration error: {error}")
    raise


task_price_default = 3
network = None
heart_beat_address = None
gas_price_measure = None
image_registry_address = None

base_path = Path(__file__).parent

# The PoX ABI is the 1.2 union (pox-smart-contract-litvm
# abi/EthernityImplementationV2_1_2.json): the 1.0/1.1 entries are a subset
# of it, so one file binds a legacy and a 1.2 contract alike.
abi_filepath = base_path / 'docker/pox.abi'
image_registry_abi_filepath = base_path / 'image_registry.abi'
heart_beat_abi_filepath = base_path / 'heart_beat.abi'
# The contracts a 1.2 PoX names (readerAddress, pricingAddress,
# reservationBrokerAddress), the broker's token and the resolver interface a
# reserved request's owner answers; copied from pox-smart-contract-litvm abi/
# (IPoxReader, IPoxPricing, IReservationBroker, IReservationResolver,
# IEthernityCloudERC20).
reader_abi_filepath = base_path / 'reader.abi'
pricing_abi_filepath = base_path / 'pricing.abi'
broker_abi_filepath = base_path / 'broker.abi'
resolver_abi_filepath = base_path / 'resolver.abi'
erc20_abi_filepath = base_path / 'erc20.abi'
# The first sample of each network's gas profile (gas_profile.load_seed).
gas_profile_seed_filepath = base_path / 'gas_profile_seed.json'
uuid_filepath = Path(expanduser("~")) / "opt/etny/node/UUID"

# --- Enclave State Registry (ESR) ------------------------------------------
# Enclaves publish an IPFS CID of their encrypted state to this registry. Nodes
# replicate that state by pinning the CIDs locally, so a dApp's state survives
# any single node going away.
esr_abi_filepath = base_path / 'esr.abi'
# Canonical deployments, keyed by network name as it appears in networks.ini.
# "" (or an absent entry) means ESR is not deployed on that network and state
# replication is skipped there.
#
# Bloxberg mainnet and testnet are the SAME CHAIN (both chainId 8995), separated
# by different protocol contracts, so both use the one deployment.
esr_contract_addresses = {
    # Each registry offers the commitFor relay, the enumeration API
    # (entryCount/getEntriesFrom) and a public per-(enclave, key) nonce that
    # advances by exactly 1 on every commit: a wire nonce of 0 is assigned by
    # the registry, any other value must be the stored nonce + 1.
    "BLOXBERG_MAINNET": os.environ.get('ESR_CONTRACT_ADDRESS', "0x4Bf5cDE3BFD73dd10B707f8B123Ba631D2EBEAD2"),
    "BLOXBERG_TESTNET": os.environ.get('ESR_CONTRACT_ADDRESS', "0x0Ea1728EAE108FD3B9340ae91451348E2Cc6b4E4"),
    "BLOXBERG_TESTNET_UNSAFE": os.environ.get('ESR_CONTRACT_ADDRESS', "0x0Ea1728EAE108FD3B9340ae91451348E2Cc6b4E4"),
    # bloxberg_testnet_pox10's trustedzones and its twin's bake bloxberg
    # testnet's registry; polygon_amoy_pox10's and its twin's bake none, as
    # polygon_mainnet's.
    "BLOXBERG_TESTNET_POX10": os.environ.get('BLOXBERG_TESTNET_POX10_ESR_CONTRACT_ADDRESS', "0x0Ea1728EAE108FD3B9340ae91451348E2Cc6b4E4"),
    "BLOXBERG_TESTNET_POX10_UNSAFE": os.environ.get('BLOXBERG_TESTNET_POX10_ESR_CONTRACT_ADDRESS', "0x0Ea1728EAE108FD3B9340ae91451348E2Cc6b4E4"),
    "LITVM_LITEFORGE": os.environ.get('ESR_CONTRACT_ADDRESS', "0x709052Fe77Af543d3d9FE2Ac06a15c635c8D4Be5"),
    "LITVM_LITEFORGE_UNSAFE": os.environ.get('ESR_CONTRACT_ADDRESS', "0x709052Fe77Af543d3d9FE2Ac06a15c635c8D4Be5"),
    "ETHEREUM_SEPOLIA": os.environ.get('ESR_CONTRACT_ADDRESS', "0x9927809B61122B2af3f3b3A3303875e0687b8eE3"),
    "ETHEREUM_SEPOLIA_UNSAFE": os.environ.get('ESR_CONTRACT_ADDRESS', "0x9927809B61122B2af3f3b3A3303875e0687b8eE3"),
    "POLYGON_AMOY": os.environ.get('POLYGON_AMOY_ESR_CONTRACT_ADDRESS', "0x1DC58496ed1cA66FD1E0b51fA28A9E7451970843"),
    "POLYGON_AMOY_UNSAFE": os.environ.get('POLYGON_AMOY_ESR_CONTRACT_ADDRESS', "0x1DC58496ed1cA66FD1E0b51fA28A9E7451970843"),
}
# ethernity-cas SessionRegistry (CAS sessions, distinct from the ESR
# interactive-session rows replicated above): CAS sessions registered on
# chain, bodies on IPFS as CIDv1/raw/sha2-256 (the ESR blob recipe). The
# replication loop pins every registered session body, so a session a
# pipeline deploys distributes across the operator nodes. "" / absent = not
# deployed there, replication skipped. An -unsafe network has no CAS, so no
# sessions.
cas_session_registry_addresses = {
    "BLOXBERG_TESTNET": os.environ.get('CAS_SESSION_REGISTRY_ADDRESS', "0x78f0c5E92E7A9Ec2f2A36A4509ED4a75D0f9463B"),
    "LITVM_LITEFORGE": os.environ.get('LITVM_LITEFORGE_CAS_SESSION_REGISTRY_ADDRESS', "0xfA70B5Df7C773A21164cAc5413704117e4dEaB76"),
    "ETHEREUM_SEPOLIA": os.environ.get('ETHEREUM_SEPOLIA_CAS_SESSION_REGISTRY_ADDRESS', "0xDbB249E108d19fC1691483Bf897bA8BA0dA99c06"),
    "POLYGON_AMOY": os.environ.get('POLYGON_AMOY_CAS_SESSION_REGISTRY_ADDRESS', "0x059662030fEeB4Ea8Fc7b05951A578d527a827e5"),
}
# How far back the FIRST SessionRegistered scan reaches (later rounds continue
# incrementally from where the previous one stopped).
cas_session_registry_scan_blocks = int(os.environ.get('CAS_SESSION_REGISTRY_SCAN_BLOCKS', 200000))
# Registered images (ECImageRegistryV2 ImageRegistered / TrustedZoneImageRegistered):
# the replication loop pins each registered image that scone_image.py verifies,
# with its compose, from the publisher's IPFS node. How far back the first scan
# reaches, how long one pin attempt of an image tree (about 1.3 GB) may take,
# and how long it may go on without a block arriving (a source that holds the
# root block alone, or left, is what stalls it).
image_registry_scan_blocks = int(os.environ.get('IMAGE_REGISTRY_SCAN_BLOCKS', 200000))
registered_image_pin_timeout_seconds = int(os.environ.get('REGISTERED_IMAGE_PIN_TIMEOUT_SECONDS', 3600))
registered_image_pin_stall_seconds = int(os.environ.get('REGISTERED_IMAGE_PIN_STALL_SECONDS', 300))
# A registered image is pinned only when its tree declares at most
# REGISTERED_IMAGE_MAX_BYTES and its compose at most REGISTERED_COMPOSE_MAX_BYTES,
# and scone_image.py finds the enclave's SCONE binary-fs within the first
# REGISTERED_IMAGE_SCAN_MAX_BYTES of its layers, newest first, decompressing at
# most REGISTERED_IMAGE_INFLATE_MAX_BYTES of them. A securelock image tree is
# about 1.3 GB, its binary-fs layer about 175 MB and the library in it about
# 441 MB. A pin that grows the repository by more than twice what the tree
# declares, plus 2 GiB, is ended and tried again later.
registered_image_max_bytes = int(os.environ.get('REGISTERED_IMAGE_MAX_BYTES', 3 * 1024 ** 3))
registered_compose_max_bytes = int(os.environ.get('REGISTERED_COMPOSE_MAX_BYTES', 1024 ** 2))
registered_image_scan_max_bytes = int(os.environ.get('REGISTERED_IMAGE_SCAN_MAX_BYTES', 1024 ** 3))
registered_image_inflate_max_bytes = int(os.environ.get('REGISTERED_IMAGE_INFLATE_MAX_BYTES', 2 * 1024 ** 3))
# How long one verification may read a registered image before it is ended and
# tried again on a later round; an SDK image's verification reads about 200 MB.
registered_image_verify_timeout_seconds = int(os.environ.get('REGISTERED_IMAGE_VERIFY_TIMEOUT_SECONDS', 900))

# ethernity-cas ValidatorRegistry (validator identity + governance + endpoints).
# When set for a network, the node RESOLVES its CAS from chain before each v3
# task: enumerate active validators, dial their published multiaddrs (onion
# first), attest the answerer against its on-chain record, and rewrite
# SCONE_CAS_ADDR in the order's compose. "" / absent = keep the compose's
# baked-in CAS address. An -unsafe network's entry only enumerates the
# validators for IPFS peering: its trustedzones' composes name no CAS, so
# none is resolved.
validator_registry_addresses = {
    "BLOXBERG_TESTNET": os.environ.get('VALIDATOR_REGISTRY_ADDRESS', "0xc346BfFC83f318FbbC34987cEF85716a3f7dCcB0"),
    "BLOXBERG_TESTNET_UNSAFE": os.environ.get('VALIDATOR_REGISTRY_ADDRESS', "0xc346BfFC83f318FbbC34987cEF85716a3f7dCcB0"),
    "LITVM_LITEFORGE": os.environ.get('LITVM_LITEFORGE_VALIDATOR_REGISTRY_ADDRESS', "0xbE3759f327e8643fC5A1717fb2072A0dAcBAD29E"),
    "LITVM_LITEFORGE_UNSAFE": os.environ.get('LITVM_LITEFORGE_VALIDATOR_REGISTRY_ADDRESS', "0xbE3759f327e8643fC5A1717fb2072A0dAcBAD29E"),
    "ETHEREUM_SEPOLIA": os.environ.get('ETHEREUM_SEPOLIA_VALIDATOR_REGISTRY_ADDRESS', "0x8ad24b3F406A41a0F8D3440021792EB203957F43"),
    "ETHEREUM_SEPOLIA_UNSAFE": os.environ.get('ETHEREUM_SEPOLIA_VALIDATOR_REGISTRY_ADDRESS', "0x8ad24b3F406A41a0F8D3440021792EB203957F43"),
    "POLYGON_AMOY": os.environ.get('POLYGON_AMOY_VALIDATOR_REGISTRY_ADDRESS', "0x48079D66B39cD3213587d3b5300BCEc401df6676"),
    "POLYGON_AMOY_UNSAFE": os.environ.get('POLYGON_AMOY_VALIDATOR_REGISTRY_ADDRESS', "0x48079D66B39cD3213587d3b5300BCEc401df6676"),
}
# ethernity-cas ValidatorIpfsEndpoints: where each validator's IPFS node is
# reached (multiaddrs with peer id). When set for a network, the node keeps
# every active validator's IPFS node in its Kubo peering list, refreshed every
# IPFS_PEER_SYNC_SECONDS, so task artefacts and results travel directly between
# the node and the validators. "" / absent = peer only with IPFS_SWARM. The
# validators judge an -unsafe network's orders too, so it peers with them.
ipfs_endpoints_addresses = {
    "BLOXBERG_TESTNET": os.environ.get('IPFS_ENDPOINTS_ADDRESS', "0x935c2AD8C402DB922131a48D9d92ceeD02e74720"),
    "BLOXBERG_TESTNET_UNSAFE": os.environ.get('IPFS_ENDPOINTS_ADDRESS', "0x935c2AD8C402DB922131a48D9d92ceeD02e74720"),
    "LITVM_LITEFORGE": os.environ.get('LITVM_LITEFORGE_IPFS_ENDPOINTS_ADDRESS', "0x145E7eb7aa06F616b04Dca1ad6DE834d80a35270"),
    "LITVM_LITEFORGE_UNSAFE": os.environ.get('LITVM_LITEFORGE_IPFS_ENDPOINTS_ADDRESS', "0x145E7eb7aa06F616b04Dca1ad6DE834d80a35270"),
    "ETHEREUM_SEPOLIA": os.environ.get('ETHEREUM_SEPOLIA_IPFS_ENDPOINTS_ADDRESS', "0x70bfdf41D4061592DF509b9b46F91a8457F88483"),
    "ETHEREUM_SEPOLIA_UNSAFE": os.environ.get('ETHEREUM_SEPOLIA_IPFS_ENDPOINTS_ADDRESS', "0x70bfdf41D4061592DF509b9b46F91a8457F88483"),
    "POLYGON_AMOY": os.environ.get('POLYGON_AMOY_IPFS_ENDPOINTS_ADDRESS', "0x510172C5Ca277fF1291c83cD772a27D801a79d62"),
    "POLYGON_AMOY_UNSAFE": os.environ.get('POLYGON_AMOY_IPFS_ENDPOINTS_ADDRESS', "0x510172C5Ca277fF1291c83cD772a27D801a79d62"),
}
ipfs_peer_sync_seconds = int(os.environ.get('IPFS_PEER_SYNC_SECONDS', 300))

# REPLICATION_ONLY=True runs the agent as a mirror: no SGX, no DP requests, no
# task execution. For every configured network it pins recent results, ESR
# state and CAS session bodies from chain into the local Kubo, and keeps that
# Kubo peered with the validators' IPFS nodes. The bootnode runs this mode. A
# private key is still required for the chain reads' account context; it
# sends no transaction.
replication_only = strtobool(os.environ.get('REPLICATION_ONLY', "False"))
# IPFS_INTAKE_BIND=host:port starts the payload intake (ipfs_intake.py) in a
# replication-only agent: runners deliver task artefacts to
# POST /payload/<network>/<doRequestId>/<cid>, accepted only when the DO
# request on chain names the CID and the bytes hash to it. "" = no intake.
ipfs_intake_bind = os.environ.get('IPFS_INTAKE_BIND', '')
ipfs_intake_max_bytes = int(os.environ.get('IPFS_INTAKE_MAX_BYTES', 100 * 1024 * 1024))
ipfs_intake_retention_seconds = int(os.environ.get('IPFS_INTAKE_RETENTION_SECONDS', 24 * 3600))
# Probe timeout per endpoint, seconds.
cas_resolver_probe_timeout = int(os.environ.get('CAS_RESOLVER_PROBE_TIMEOUT', 10))

# How far back to scan for StateCommitted events on the first pass, in blocks.
# After that the node continues from the last block it processed.
esr_scan_lookback_blocks = int(os.environ.get('ESR_SCAN_LOOKBACK_BLOCKS', 50_000))
# Keep pinning replicated state only while at least this much free disk (in GB)
# remains, so replication can never fill the disk the node needs to run tasks.
esr_min_free_storage_gb = float(os.environ.get('ESR_MIN_FREE_STORAGE_GB', 10))
# Before an order runs, the current state objects not yet pinned here (one
# committed on another node moments ago) are fetched from the network for at
# most this many seconds in all, so a CID no node provides cannot stall the order.
esr_stage_fetch_seconds = float(os.environ.get('ESR_STAGE_FETCH_SECONDS', 120))
# A session input whose bytes are not on IPFS yet is fetched for at most this
# many seconds per tick of the enclave wait, and tried again on the next tick.
session_input_fetch_seconds = float(os.environ.get('SESSION_INPUT_FETCH_SECONDS', 30))
# How often (seconds) the replication thread pins current ESR state and
# recent protocol-contract result CIDs into the node's IPFS.
esr_replication_interval_seconds = int(os.environ.get('ESR_REPLICATION_INTERVAL_SECONDS', 300))
# How many of the most recent protocol orders the replication thread scans for
# result CIDs each round.
esr_result_scan_orders = int(os.environ.get('ESR_RESULT_SCAN_ORDERS', 200))
# How many of the most recent DO requests the replication thread scans for
# payload/input/challenge/image CIDs to pin network-wide (0 disables).
do_request_scan_requests = int(os.environ.get('DO_REQUEST_SCAN_REQUESTS', 200))
# An ESR state CID that is not fetchable yet is tried up to
# ESR_PIN_ATTEMPTS_PER_CYCLE times per replication cycle; the attempt count
# persists across cycles, and after ESR_PIN_MAX_ATTEMPTS in all the CID is
# marked failed and not tried again.
esr_pin_attempts_per_cycle = int(os.environ.get('ESR_PIN_ATTEMPTS_PER_CYCLE', 2))
esr_pin_max_attempts = int(os.environ.get('ESR_PIN_MAX_ATTEMPTS', 10))
# Per-attempt timeout (seconds) of a replication pin_add. Pinning a CID no
# peer provides yet blocks for the whole timeout, and the replication threads
# share the local daemon with the order-processing threads' own pins, so a
# short timeout ends the attempt (counted against ESR_PIN_MAX_ATTEMPTS) and
# frees the daemon.
esr_pin_attempt_timeout_seconds = int(os.environ.get('ESR_PIN_ATTEMPT_TIMEOUT_SECONDS', 30))

# How many image trees' enclave images docker keeps: those of the trees run
# most recently (EtnyPoXNode.__start_enclave_environment). The integration
# tests' trees count among them, one per trustedzone the node runs, so a node
# serving two dApps alternately needs four; a tree's images take up to some
# 8 GB of disk, less where trees share layers.
enclave_image_trees_kept = int(os.environ.get('ENCLAVE_IMAGE_TREES_KEPT', 5))

# An order's securelock container is started once the trustedzone's enclave
# is created (utils.ENCLAVE_RUNTIME_UP_MARKERS in its output), or after this
# many seconds, whichever comes first; 0 starts every container of the
# compose at once. Two enclaves created at the same time share the EPC: on a
# 1 GiB EPC with two 1.3 GB enclaves the trustedzone takes 35 s to create and
# 105 s to reach its application, against 5.9 s and 18 s alone.
enclave_start_stagger_seconds = float(os.environ.get('ENCLAVE_START_STAGGER_SECONDS', 90))

contract_call_frequency = int(os.environ.get('CONTRACT_CALL_FREQUENCY', 43200))


def add_network_override_arguments(parser: argparse.ArgumentParser, network_names: list):
    """
    Dynamically add command-line arguments to override environment variables
    based on the fields defined in the NetworkConfig data class.
    """
    for network in network_names:
        suffixes = NETWORKS.get(network, [])
        for suffix in suffixes:
            network_suffix = f"{network}_{suffix}" if suffix else network
            prefix = network_suffix.upper()

            for field in fields(NetworkConfig):
                if field.name == "name":
                    continue  # Skip the 'name' field as it's already specified

                # Construct environment variable name
                env_var = f"{prefix}_{field.name.upper()}"

                # Construct command-line argument name
                arg_name = f"--{network_suffix.lower()}_{field.name.lower()}"
                
                # Determine the argument type based on the field type

                if field.type == bool:
                    arg_type = parse_bool
                else:
                    arg_type = field.type if field.type != int else int

                # Add the argument to the parser
                parser.add_argument(
                    arg_name,
                    help=f"Override for {env_var}",
                    type=arg_type,
                    required=False,
                )

def parse_networks(arguments: argparse.Namespace, parser: argparse.ArgumentParser, network_names: list) -> List[NetworkConfig]:
    """
    Parse and construct network configurations based on command-line arguments and environment variables.

    Args:
        arguments (argparse.Namespace): Parsed command-line arguments.
        parser (argparse.ArgumentParser): The argument parser instance.
        network_names (list): List of available network names.

    Returns:
        List[NetworkConfig]: A list of network configurations, an -unsafe
        network joined to the network it is named after when both are
        selected (join_unsafe_twins).
    """
    AVAILABLE_NETWORKS = [n for n in available_networks()
                          if n.split('_')[0].upper() in network_names]

    DEFAULT_WORDS = ["all", "auto"]
    CURRENT_NETWORKS = ["openbeta"]
    LEGACY_NETWORKS = ["bloxberg", "testnet", "polygon"]

    lower_networks = [n.lower() for n in arguments.network]
    # Determine which networks to load; adds_twins: whether each selected
    # network's -unsafe twin is selected with it (with_unsafe_twins).
    adds_twins = False
    if any(n in DEFAULT_WORDS for n in lower_networks):
        # DEFAULT_NETWORKS, each testnet copy of PoX 1.0 with its -unsafe twin.
        selected_networks = [n for n in AVAILABLE_NETWORKS if n in DEFAULT_NETWORKS]
        adds_twins = True
    elif any(n in CURRENT_NETWORKS for n in lower_networks):
        # "openbeta" selects the mainnets
        selected_networks = [ "polygon_mainnet", "bloxberg_mainnet" ]
    elif len(lower_networks) == 1 and lower_networks[0] in LEGACY_NETWORKS:
        # A single legacy name selects the network it stands for, "testnet"
        # bloxberg testnet's copy of PoX 1.0 with its -unsafe twin.
        single_network = lower_networks[0]
        if single_network == "bloxberg":
            selected_networks = ["bloxberg_mainnet"]
        elif single_network == "testnet":
            selected_networks = ["bloxberg_testnet_pox10"]
            adds_twins = True
        elif single_network == "polygon":
            selected_networks = ["polygon_mainnet"]
    else:
        # Otherwise, load only the specified networks
        selected_networks = [network.lower() for network in arguments.network]
        # Validate selected networks
        invalid_networks = set(selected_networks) - set(AVAILABLE_NETWORKS)
        if invalid_networks:
            parser.error(
                f"Invalid network(s) specified: {', '.join(invalid_networks)}. "
                f"Available networks are: {', '.join(AVAILABLE_NETWORKS)}."
           )

    def load(network_suffix):
        """The NetworkConfig of `network_suffix` from its command-line
        arguments and environment variables."""
        prefix = network_suffix.upper()

        config_kwargs = {}
        missing_vars = []

        # Iterate through NetworkConfig fields to fetch values
        for field in fields(NetworkConfig):
            if field.name == "name":
                config_kwargs["name"] = network_suffix
                continue  # Skip the 'name' field as it's already specified

            # Construct environment variable name
            env_var = f"{prefix}_{field.name.upper()}"

            # Construct command-line argument name
            arg_name = f"{network_suffix}-{field.name}".replace('_', '-').lower()

            # Fetch the override value from command-line arguments
            cli_value = getattr(arguments, arg_name.replace("-", "_"), None)

            if cli_value is not None:
                config_kwargs[field.name] = cli_value
            else:
                # Fetch the value from environment variables
                value = os.environ.get(env_var)
                if value is None:
                    # A field with a default keeps it when the variable is not
                    # set, the network's own from network_field_defaults when
                    # that holds one.
                    if field.default is MISSING:
                        missing_vars.append(env_var)
                    elif field.name in network_field_defaults.get(prefix, {}):
                        config_kwargs[field.name] = network_field_defaults[prefix][field.name]
                else:
                    # Convert the type if necessary
                    if field.type == bool:
                        try:
                            value = parse_bool(value)
                        except ValueError as e:
                            logger.error(f"Invalid boolean for {env_var}: {value}")
                            raise EnvironmentError(f"Invalid boolean value for {env_var}: {value}") from e
                    elif field.type == int:
                        try:
                            value = int(value)
                        except ValueError:
                            logger.error(f"Invalid integer for {env_var}: {value}")
                            raise EnvironmentError(f"Invalid integer value for {env_var}: {value}")
                    config_kwargs[field.name] = value

        if missing_vars:
            logger.error(
                f"Missing environment variables for network '{network_suffix}': {', '.join(missing_vars)}"
            )
            raise EnvironmentError(
                f"Required environment variables are missing for network '{network_suffix}'. "
                f"Please set: {', '.join(missing_vars)}"
            )

        # Create a NetworkConfig instance
        network_config = NetworkConfig(**config_kwargs)
        if network_config.logs_chunk_blocks < 1:
            raise EnvironmentError(
                f"{prefix}_LOGS_CHUNK_BLOCKS must be at least 1 block, not {network_config.logs_chunk_blocks}")
        if network_config.do_request_max_age_seconds < 1:
            raise EnvironmentError(
                f"{prefix}_DO_REQUEST_MAX_AGE_SECONDS must be at least 1 second, "
                f"not {network_config.do_request_max_age_seconds}")
        trustedzones = trustedzone_requirements(network_config.trustedzone_images)
        for image in integration_test_images(network_config):
            if image not in trustedzones:
                raise EnvironmentError(
                    f"{prefix}_INTEGRATION_TEST_IMAGES names {image}, which "
                    f"{prefix}_TRUSTEDZONE_IMAGES does not list")
        check_trustedzone_names(network_config)
        logger.info(f"Loaded configuration for network: {network_suffix}")
        return network_config

    networks = [load(network_suffix) for network_suffix in selected_networks]
    if adds_twins:
        networks = with_unsafe_twins(networks, load)
    return join_unsafe_twins(networks)

def parse_arguments(network_names: list) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Ethernity PoX request")
    parser.add_argument(
        "-k",
        "--privatekey",
        help="Etherem DP privatekey (AE6AE8E5CCBFB04590405997EE2D52D2B330726137B875053C36D94E974D162F)",
        required=True
    )
    parser.add_argument(
        "-c",
        "--cpu",
        help="Number of CPUs (count)",
        type=int,
        required=False,
        default=HardwareInfoProvider.get_number_of_cpus()
    )
    parser.add_argument(
        "-m",
        "--memory",
        help="Amount of memory (GB)",
        type=int,
        required=False,
        default=HardwareInfoProvider.get_free_memory()
    )
    parser.add_argument(
        "-s",
        "--storage",
        help="Amount of storage (GB)",
        type=int,
        required=False,
        default=HardwareInfoProvider.get_free_storage()
    )
    parser.add_argument(
        "-b",
        "--bandwidth",
        help="Amount of bandwidth (GB)",
        type=int,
        required=False,
        default=1
    )
    parser.add_argument(
        "-t",
        "--duration",
        help="Amount of time allocated for task (minutes)",
        type=int,
        required=False,
        default=60
    )
    parser.add_argument(
        "-e",
        "--endpoint",
        help="Hostname of a S3 service",
        type=str,
        required=False,
        default="localhost:9000"
    )
    parser.add_argument(
        "-u",
        "--access_key",
        help="Access key (aka user ID) of your account in S3 service.",
        type=str,
        default="swiftstreamadmin",
        required=False
    )
    parser.add_argument(
        "-p",
        "--secret_key",
        help="Secret Key (aka password) of your account in S3 service.",
        type=str,
        default="swiftstreamadmin",
        required=False
    )
    parser.add_argument(
        "-v",
        "--price",
        help="Task price(per hour).",
        type=float,
        default=str(task_price_default),
        required=False
    )
    parser.add_argument(
        "-n",
        "--network",
        help="Networks the node runs on. Specify multiple networks separated by space (e.g., polygon_mainnet bloxberg_mainnet bloxberg_testnet_pox10 polygon_amoy_pox10). If not specified, or with 'all' or 'auto', the mainnets (polygon_mainnet, bloxberg_mainnet) and the testnet copies of their PoX 1.0 (bloxberg_testnet_pox10, polygon_amoy_pox10) are loaded, each copy with its -unsafe twin (bloxberg_testnet_pox10_unsafe, polygon_amoy_pox10_unsafe), which runs trustedzones without a CAS, joined to it; 'testnet' loads bloxberg_testnet_pox10 with bloxberg_testnet_pox10_unsafe. The PoX 2.0 testnets (bloxberg_testnet, polygon_amoy, ethereum_sepolia, litvm_liteforge), their -unsafe twins and iotex_testnet are loaded only when named. A list of network names loads exactly the networks it names, an -unsafe network joined to the network it is named after when it names both.",
        nargs='+',
        default=["all"],
        required=False
    )
    parser.add_argument(
        "--ipfs_swarm",
        help="IPFS swarm peers list",
        type=str,
        default=str(ipfs_swarm_default),
        required=False
    )
    parser.add_argument(
        "-o",
        "--kubo_url",
        help="Kubo download url",
        type=str,
        default=str(kubo_url_default),
        required=False
    )
    parser.add_argument(
        "-f",
        "--kubo_version",
        help="kubo minimum version",
        type=str,
        default=str(kubo_version_default),
        required=False
    )
    parser.add_argument(
        "-l",
        "--ipfs_connect_url",
        help="IPFS connect URL",
        type=str,
        default=str(ipfs_connect_url_default),
        required=False
    )
    parser.add_argument(
        "--ipfs_gateway_url",
        help="IPFS gateway URL",
        type=str,
        default=str(ipfs_gateway_url_default),
        required=False
    )
    parser.add_argument(
        "-d",
        "--ipfs_timeout",
        help="IPFS timeout",
        type=int,
        default=str(ipfs_timeout_default),
        required=False
    )
    # The handover command (etny-node.py --handover --network <name>
    # [--appoint <node>]): asks the agent running that network to announce a
    # handover of the reserved order it runs, through node/<network>/
    # handover.json, and prints its answer. Parsed by broker.
    # handover_command_arguments before this parser runs; listed here for
    # --help.
    parser.add_argument(
        "--handover",
        help="Ask the running agent to announce a handover of the reserved order it runs on --network, and print "
             "its answer; the agent then serves the order to the announced window, posts the result and adds no "
             "next DP request",
        action="store_true",
        required=False
    )
    parser.add_argument(
        "--appoint",
        help="With --handover: the committed node appointed as the successor (needed when the node is of no farm)",
        type=str,
        default="",
        required=False
    )
    add_network_override_arguments(parser, network_names)

    return parser

parser = parse_arguments(list(NETWORKS.keys()))

arguments = {
    str: [
       'privatekey', 'endpoint', 'access_key', 'secret_key', 'network',  'ipfs_connect_url', 'ipfs_gateway_url', 'ipfs_swarm', 'kubo_url', 'kubo_version'
    ],
    int: ['cpu', 'memory', 'storage', 'bandwidth', 'duration', 'ipfs_timeout'],
    float: ['price']
}
