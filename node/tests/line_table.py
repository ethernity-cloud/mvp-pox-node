"""The networks of this agent as networks.ini holds them and config loads them
with nothing set, the settings of no network and the address tables: the
figures the table's and the loader's tests hold the code to. Every network is
a network of PoX 2.0 named with the ending _pox20; bloxberg_testnet_pox20
holds the addresses of the PoX 2.0 contracts deployed on the bloxberg
testnet (DEPLOYED), every other network none. The networks of trustedzones
provisioned by a CAS name the memory probe ecld-probe-{size}g."""

# The fields of PoX 2.0 matching and of the operator a network takes at the
# code's defaults where the table states none.
DEFAULTS = dict(logs_chunk_blocks=9000, do_request_max_age_seconds=86400, tip_per_cu_hour_wei=0,
                accept_reserved=False, post_bond=True, farm_invite="", farm_accept=False, appoint_accept="",
                payout_address="",
                withdraw_above_wei=0, claim_ahead_blocks=0,
                claim_spread_nodes=8, claim_stand_limit=2, claim_hold_back=False, claim_marked_images=False,
                tip_keep_percent=10, fee_ceiling_pause_percent=80, minimum_score_hold=True,
                beat_gas_allowance=1200000, matching_page_entries=800, matching_lag_blocks=1, enclave_memory_gib=0,
                epc_mib=0, probe_image="")
AMOY = dict(network_type="TESTNET", rpc_url="https://polygon-amoy-bor-rpc.publicnode.com", rpc_delay=200,
            chain_id=80002, block_time=2, contract_address="", image_registry_contract_address="",
            token_name="tECLD", gas_price_measure="gwei", minimum_gas_at_start=100000000000000000, eip1559=True,
            middleware="POA", gas_price=0, gas_limit=0, max_priority_fee_per_gas=32, max_fee_per_gas=500,
            block_numbers="own")
BLOXBERG = dict(network_type="TESTNET", rpc_url="https://bloxberg.ethernity.cloud", rpc_delay=0, chain_id=8995,
                block_time=5, contract_address="", image_registry_contract_address="", token_name="tETNY",
                gas_price_measure="wei", minimum_gas_at_start=100000000000, eip1559=False, middleware="POA",
                gas_price=2000000, gas_limit=2000000, max_priority_fee_per_gas=0, max_fee_per_gas=128000000,
                block_numbers="own", claim_ahead_blocks=2, beat_gas_allowance=690000, matching_page_entries=650)
LITVM = dict(network_type="TESTNET", rpc_url="https://rpc.testnet.liteforge.zeeve.net/", rpc_delay=200,
             chain_id=4441, block_time=2, contract_address="", image_registry_contract_address="",
             token_name="tECLD", gas_price_measure="gwei", minimum_gas_at_start=10000000000000000, eip1559=True,
             middleware="", gas_price=0, gas_limit=0, max_priority_fee_per_gas=0, max_fee_per_gas=2,
             block_numbers="parent", logs_chunk_blocks=3000, matching_page_entries=1450)
# The registry name of the memory probe of each size on the networks of
# trustedzones provisioned by a CAS.
PROBE = dict(probe_image="ecld-probe-{size}g")
# The PoX 2.0 contracts deployed on the bloxberg testnet (chain 8995) that
# bloxberg_testnet_pox20 names: the PoX (PoxEntry) and its ECImageRegistryV4
# by their fields, the EnclaveStateRegistry, the SessionRegistry, the
# ValidatorRegistry and the ValidatorIpfsEndpoints by their keys.
DEPLOYED = {"contract_address": "0x692De5b4AB4f782a97CCBf795903824710D4DB71",
            "image_registry_contract_address": "0xB7542D799ACcC15b9d30254213C5FCB785402EBD",
            "ESR_CONTRACT_ADDRESS": "0x375C4812Da3E13eE62F09bf3B12AB6067DbD238e",
            "CAS_SESSION_REGISTRY_ADDRESS": "0xD072e75294549d4b0b418B72fFe08Edc659896c4",
            "VALIDATOR_REGISTRY_ADDRESS": "0xb45C727484870C93Df477f1C6e93F6449f3ad76A",
            "IPFS_ENDPOINTS_ADDRESS": "0x5C20C297ee26F88498B7a78d64543cf1a2A2Cb06"}
BLOXBERG_DEPLOYED = dict(BLOXBERG, contract_address=DEPLOYED["contract_address"],
                         image_registry_contract_address=DEPLOYED["image_registry_contract_address"], **PROBE)


def network(name, values, tested, trustedzones):
    return {"name": name, **DEFAULTS, **values, "integration_test_images": tested, "trustedzone_images": trustedzones}


# {name: the NetworkConfig's fields as dataclasses.asdict gives them}.
NETWORKS = {
    "polygon_amoy_pox20": network("polygon_amoy_pox20", dict(AMOY, **PROBE), "ecld-pynithy-amoy-pox20",
                                  "ecld-pynithy-amoy-pox20,ecld-nodenithy-amoy-pox20"),
    "polygon_amoy_unsafe_pox20": network(
        "polygon_amoy_unsafe_pox20", AMOY, "ecld-pynithy-amoy-pox20-unsafe,ecld-nodenithy-amoy-pox20-unsafe",
        "ecld-pynithy-amoy-pox20-unsafe:sgx,ecld-nodenithy-amoy-pox20-unsafe:sgx"),
    "bloxberg_testnet_pox20": network("bloxberg_testnet_pox20", BLOXBERG_DEPLOYED, "etny-pynithy-testnet-pox20",
                                      "etny-pynithy-testnet-pox20,etny-nodenithy-testnet-pox20"),
    "bloxberg_testnet_unsafe_pox20": network(
        "bloxberg_testnet_unsafe_pox20", BLOXBERG,
        "etny-pynithy-testnet-pox20-unsafe,etny-nodenithy-testnet-pox20-unsafe",
        "etny-pynithy-testnet-pox20-unsafe:sgx,etny-nodenithy-testnet-pox20-unsafe:sgx"),
    "litvm_liteforge_pox20": network("litvm_liteforge_pox20", dict(LITVM, **PROBE), "ecld-pynithy-litvm-testnet-pox20",
                                     "ecld-pynithy-litvm-testnet-pox20,ecld-nodenithy-litvm-testnet-pox20"),
    "litvm_liteforge_unsafe_pox20": network(
        "litvm_liteforge_unsafe_pox20", LITVM, "ecld-pynithy-litvm-testnet-pox20-unsafe",
        "ecld-pynithy-litvm-testnet-pox20-unsafe:sgx,ecld-nodenithy-litvm-testnet-pox20-unsafe:sgx"),
}
ALL = [name.upper() for name in NETWORKS]
CAS = ["POLYGON_AMOY_POX20", "BLOXBERG_TESTNET_POX20", "LITVM_LITEFORGE_POX20"]


def addresses(key):
    """{network: address} of the address key `key` the table holds:
    bloxberg_testnet_pox20's deployed one, every other network's empty."""
    names = CAS if key == "CAS_SESSION_REGISTRY_ADDRESS" else ALL
    return {name: DEPLOYED[key] if name == "BLOXBERG_TESTNET_POX20" else "" for name in names}


# The address tables config loads (config.table_addresses): every key the
# table holds.
ADDRESS_TABLES = {"esr_contract_addresses": addresses("ESR_CONTRACT_ADDRESS"),
                  "cas_session_registry_addresses": addresses("CAS_SESSION_REGISTRY_ADDRESS"),
                  "validator_registry_addresses": addresses("VALIDATOR_REGISTRY_ADDRESS"),
                  "ipfs_endpoints_addresses": addresses("IPFS_ENDPOINTS_ADDRESS")}
# The settings of no network with nothing set.
SETTINGS = {"IPFS_SWARM": "\n/dns4/ipfs.ethernity.cloud/tcp/4001/p2p/QmRBc1eBt4hpJQUqHqn6eA8ixQPD3LFcUDsn6coKBQtia5\n",
            "IPFS_CONNECT_URL": "/ip4/127.0.0.1/tcp/5001/http", "IPFS_TIMEOUT": 600,
            "IPFS_GATEWAY_URL": "https://ipfs.ethernity.cloud",
            "KUBO_URL": "https://github.com/ipfs/kubo/releases/download/v0.37.0/kubo_v0.37.0_linux-amd64.tar.gz",
            "KUBO_VERSION": "0.36.0", "LOG_LEVEL": "info", "SKIP_INTEGRATION_TEST": 0,
            "DO_REQUEST_MAX_AGE_SECONDS": 86400}
LOGGER_LEVEL = "INFO"
ARGUMENTS = {"ipfs_connect_url": SETTINGS["IPFS_CONNECT_URL"], "ipfs_gateway_url": SETTINGS["IPFS_GATEWAY_URL"],
             "ipfs_swarm": SETTINGS["IPFS_SWARM"], "kubo_url": SETTINGS["KUBO_URL"],
             "kubo_version": SETTINGS["KUBO_VERSION"], "ipfs_timeout": 600}
