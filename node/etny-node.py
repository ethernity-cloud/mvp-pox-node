#!/usr/bin/python3

import io, os, re, stat, time, json, sys, argparse, threading
import hashlib
import signal
from types import SimpleNamespace
from collections import defaultdict
import concurrent.futures
import shutil
from pathlib import Path

import logging
import config

import requests
from eth_account import Account
from web3 import Web3
from web3 import exceptions
from web3.middleware import ExtraDataToPOAMiddleware
from web3.providers.rpc.utils import ExceptionRetryConfiguration
from web3 import middleware
from web3.gas_strategies.time_based import fast_gas_price_strategy
from web3.gas_strategies.rpc import rpc_gas_price_strategy

from utils import order_bucket_name, scone_queues, enclave_compose_env, get_or_generate_uuid, run_subprocess, run_subprocess_status, environment_failure, record_enclave_image_tree, compose_images, compose_services, await_enclave_runtime, tree_image_tag, las_image, passed_las_tag, candidate_las_names, compose_service_block, las_start_lines, las_start_to_apply, compose_with_las_start, revert_reason, wallet_covers, insufficient_funds, transaction_known, placement_block_of, block_ranges, WALLET_GAS_TRANSACTIONS, retry, holds_within, pinned_within, FetchDeferrals, staging_plan, remaining_order_seconds, record_order_placement, order_placed_at, pending_approvals, record_pending_approval, forget_pending_approval, ORDER_STARTED_KEY, order_started_row, ORDER_GRACE_SECONDS, session_wallet_attestation, Storage, Cache, ListCache, ListCacheWithTimestamp, MergedOrdersCache, subprocess, get_node_geo, HardwareInfoProvider, parse_transaction_bytes_ut, looks_like_cid, canonical_cid, PEER_MULTIADDR, next_registered_image, enclave_failure, enclave_may_have_failed, docker_container_states, docker_container_log_tail, stale_integration_tests, integration_tests_due, runnable_trustedzones, image_trees, stale_image_trees, directory_size, remove_tree, removal_leftovers, ArchiveRefused, reusable_entry, integration_env, order_challenge, CHALLENGE_MAX_BYTES, env_file_text, order_env, dp_terms, GFLOPS_PER_CU, tip_per_cu_hour_wei, dp_request_arguments, metadata_key, record_key, resume_admits, has_standing_dp_request, read_cursor, write_cursor, dp_request_disposition, bounded_cancel, do_request_verdict, refusal_cached, do_request_compare, resource_refusal_holds, ResourceRefusals, gas_with_headroom, placement_refusal_disposition, settlement_line, settlement_reward_wei, order_window, order_relay_ledger_path, ledger_rebuild, result_fields, result_end_fields, result_send_decision, SESSION_WALLET_KEY, SESSION_OUTPUT_KEY, canonical_transaction_text, stored_result_status
import scone_image
import pox20
import capability
import bench_record
import epc_claim
import probe_run
import gas_profile
import gas_ledger
import broker
import replay
import do_request_age
import matching_node
import matching_rules
import offer_shape
from constants import INTEGRATION_BUCKET, INTEGRATION_TEST_SECONDS, INTEGRATION_TEST_RETRY_MIN_SECONDS, INTEGRATION_TEST_RETRY_MAX_SECONDS, INTEGRATION_TEST_REGISTRY_CHECK_SECONDS, RPC_REPLICA_LAG_BLOCKS, DP_TERMS_POLL_SECONDS, CANCEL_ATTEMPTS, RELAY_BATCH_MIN, ESR_LEDGER_CAP, RESULT_SEND_GRACE_SECONDS, FENCE_STAGE_SECONDS, FENCE_STAGE_TICKS, HANDOVER_REQUEST_TIMEOUT_SECONDS, CU_VERSION_MIN
from models import *
from error_messages import errorMessages
from swift_stream_service import SwiftStreamService
from cache_config import CacheConfig

logger = config.logger 
task_running_on = None
task_lock = threading.Lock()
# Wraps task_lock so acquire_task_slot can wait for a release instead of
# polling. Sharing the lock keeps get_task_running_on and the acquire/release
# pair mutually exclusive.
task_cond = threading.Condition(task_lock)
# SGX integration tests, per trustedzone image. A network runs a trustedzone of
# its TRUSTEDZONE_IMAGES that is one of its INTEGRATION_TEST_IMAGES once that
# image's test passed on the registry's latest image of that name, and any
# other once a passed test of one of its INTEGRATION_TEST_IMAGES covers its
# platform requirement (config.TRUSTEDZONE_REQUIREMENTS). A passed test stands
# until the registry certifies another image as that name's latest, which the
# processing loop reads every INTEGRATION_TEST_REGISTRY_CHECK_SECONDS before it
# takes requests; a failed one runs again once its backoff has elapsed. Image
# names are per network (the SDKs name each network's images apart), so the
# state is keyed by name alone. It outlives the EtnyPoXNode handles, which
# process_network rebuilds.
#
#   integration_test_lock     Reentrant. Held across a whole test, so one test
#                             runs at a time: the tests share the docker and
#                             swift-stream scaffolding and the SGX device.
#   integration_test_passed   {image name: IPFS hash of the registry's latest
#                             trustedzone image of that name whose test
#                             passed}.
#   integration_test_retry    {image name: (failures, time.monotonic() at which
#                             it may run again)} for the images that failed.
#   integration_test_remeasure {image name} whose passed test runs again for a
#                             new capability record (capability.remeasure_due);
#                             the pass and its record stand until the new test
#                             passes.
#   integration_tests_settled {network name: Event}, set once each of that
#                             network's test images has run once; read through
#                             tests_settled().
integration_test_lock = threading.RLock()
integration_test_passed = {}
integration_test_retry = {}
integration_test_remeasure = set()
integration_tests_settled = {}
# Where an order's files live, under the network's working directory: its
# placement record (utils.record_order_placement) and its order folder.
ORDERS_DIR = './orders'
# The container names every published dApp compose gives its enclaves, polled
# while an order's result is awaited (wait_for_enclave_v2): the trustedzone
# writes the awaited result, the securelock writes its own for the trustedzone.
ENCLAVE_TRUSTEDZONE = 'etny-trustedzone'
ENCLAVE_SECURELOCK = 'etny-securelock'
ENCLAVE_CONTAINERS = (ENCLAVE_TRUSTEDZONE, ENCLAVE_SECURELOCK)
ENCLAVE_CONTAINER_POLL_SECONDS = 10
# The composes' local attestation service, and the registry an order's compose
# pulls its enclave images from (__start_enclave_environment).
ENCLAVE_LAS = 'las'
REGISTRY_CONTAINER = 'registry'
REGISTRY_IMAGE = 'registry:2'
# How many times a placement whose simulation reverts without a reason is
# simulated again, a block apart, and how many times the started row is sent
# when its transaction fails: an RPC replica behind the chain answers both for
# a DP request or an order created moments ago (utils.revert_reason).
PLACEMENT_SIMULATION_ATTEMPTS = 3
STARTED_ROW_ATTEMPTS = 3
# How often, at most, a wallet that cannot pay its transactions is logged
# (__wallet_covers_transactions, __await_funding, __session_broadcast_row).
WALLET_GAS_LOG_SECONDS = 600
# How often the wallet's balance is read while an order's result waits for
# the wallet to be funded (__await_funding).
RESULT_FUNDING_RETRY_SECONDS = 30
# How many blocks beyond an order's window and grace this node's placement of
# it is looked for on the chain (__placement_time_from_chain): the block time
# the window is converted with is the configured average.
PLACEMENT_LOOKBACK_MARGIN_BLOCKS = 20
# How long a transaction's receipt is waited for, in seconds. web3's default
# of 120 s is shorter than a receipt takes on the bloxberg testnet under load;
# a placement sent again after its receipt timed out matches as another
# node's.
RECEIPT_TIMEOUT_SECONDS = 600
# How long the CAS selected for a task is kept for the next tasks, as long as
# it answers and attests again before each (__resolve_cas_for_task).
CAS_SELECTION_TTL_SECONDS = 900
# The free disk, in GB, under which the ESR state objects an order reads are
# not staged into its bucket (stage_esr_state_for_read); the objects are
# kilobytes, so only a disk about to be full stops them.
ESR_STAGING_MIN_FREE_GB = 1
# How long a placed order waits for the data owner's approval (the runner's
# _approveOrder) before the node moves to a new DP request: at least
# ORDER_APPROVAL_WINDOW_SECONDS and at least ORDER_APPROVAL_WINDOW_BLOCKS new
# blocks (the runner needs one block to see the order and one to mine the
# approval), at most ORDER_APPROVAL_MAX_SECONDS. The order is read every block
# time and once more when the window ends. An order approved after the window
# is still this node's: it is recorded (utils.record_pending_approval) and run
# once the approval lands, while the order's window is open.
ORDER_APPROVAL_WINDOW_SECONDS = 60
ORDER_APPROVAL_WINDOW_BLOCKS = 8
ORDER_APPROVAL_MAX_SECONDS = 900
# On a matching network: how often an order's enclave wait runs the
# heartbeat (MATCHING-DESIGN.md 7.2), and how often a running integration
# test looks for an approved order on the node's offer, which ends it (7.7).
MATCHING_ORDER_TICK_SECONDS = 60
MATCHING_TEST_POLL_SECONDS = 15
# When this process started: an image tree extracted before it counts as last
# used then (__remove_stale_image_trees).
PROCESS_START = time.time()
# How often the running order's handoverOf window is read at the enclave
# wait's idle points (the trustedzones' TERMINATION_POLL_SECONDS).
HANDOVER_POLL_SECONDS = 15
# Set by the SIGHUP handler while a reserved order runs: the order's agent
# announces a handover, serves the order to the window, posts the result and
# exits (broker.signal_action 'drain'). {network: order id} of the reserved
# orders running, read by the handler; SIGHUP with none exits at once.
handover_signal = threading.Event()
reserved_orders_running = {}
# The networks whose running agent announced a handover (__announce_handover):
# no DP request is added on them for the rest of the process, through the
# daily restart's new handles, until the operator stops it (E28).
drained_networks = set()


class EnclaveFailed(Exception):
    """An enclave container of the running task will not finish it; str() is
    the reason (utils.enclave_failure)."""


def tests_settled(network_name):
    """The Event set once each of `network_name`'s test images has run once.
    dict.setdefault is atomic, so every thread gets the same Event."""
    return integration_tests_settled.setdefault(network_name, threading.Event())

# process_network re-creates EtnyPoXNode every processing-loop cycle; the ESR
# replication thread is launched once per network per process, guarded by a
# per-network flag under a lock.
_esr_replication_lock = threading.Lock()
_esr_replication_started = set()  # network names whose replication thread is running
_esr_replication_slots = [0]      # monotonically increasing stagger counter


def _esr_replication_stagger_slot(step_seconds=8):
    """Return an increasing per-launch delay so replication handles for the
    different networks do not all construct at the same instant."""
    with _esr_replication_lock:
        slot = _esr_replication_slots[0]
        _esr_replication_slots[0] += 1
    return slot * step_seconds

stop_event = threading.Event()

# What the registered-image replication reads from an ECImageRegistryV2: the
# two registration events and the two per-hash records (both tables share the
# Image struct). The node's image_registry.abi is the V1 one the task path
# reads with.
IMAGE_REGISTRY_V2_ABI = json.dumps([
    {"type": "event", "name": "ImageRegistered", "anonymous": False, "inputs": [
        {"name": "ipfsHash", "type": "string", "indexed": False},
        {"name": "imageName", "type": "string", "indexed": False},
        {"name": "version", "type": "string", "indexed": False},
        {"name": "owner", "type": "address", "indexed": True},
        {"name": "ipfsPeer", "type": "string", "indexed": False}]},
    {"type": "event", "name": "TrustedZoneImageRegistered", "anonymous": False, "inputs": [
        {"name": "ipfsHash", "type": "string", "indexed": False},
        {"name": "imageName", "type": "string", "indexed": False},
        {"name": "version", "type": "string", "indexed": False},
        {"name": "owner", "type": "address", "indexed": True},
        {"name": "ipfsPeer", "type": "string", "indexed": False}]},
] + [
    {"type": "function", "name": name, "stateMutability": "view",
     "inputs": [{"name": "", "type": "string"}],
     "outputs": [{"name": "owner", "type": "address"}, {"name": "ipfsHash", "type": "string"},
                 {"name": "version", "type": "string"}, {"name": "session", "type": "string"},
                 {"name": "fee", "type": "uint8"}, {"name": "rewardAddress", "type": "address"},
                 {"name": "validated", "type": "bool"}, {"name": "published", "type": "bool"},
                 {"name": "certPublicKey", "type": "string"}, {"name": "dockerComposeHash", "type": "string"},
                 {"name": "name", "type": "string"}]}
    for name in ("imageDetails", "trustedZoneImageDetails")
])
# One registered-image attempt at a time in the process, across networks: a
# pin's growth bound reads the repository every attempt writes, and a mirror's
# garbage collection waits for every pin in flight.
_registered_image_lock = threading.Lock()
_registered_image_gc = {'at': 0, 'due': False}
# How many times, how far apart, an attempt dials a registered image's
# publisher before calling it unreachable (__peer_publisher).
PUBLISHER_DIALS = 6
PUBLISHER_DIAL_WAIT = 10
# A pass whose DO request age boundary is not established
# (__do_request_age_boundary) logs it at most once every
# DO_REQUEST_AGE_LOG_SECONDS per network and level: {(network, level):
# time.monotonic() of the last line}, kept across the network's handles.
DO_REQUEST_AGE_LOG_SECONDS = 3600
do_request_age_logged = {}


def collect_garbage(storage, logger):
    """repo/gc, unless a registered-image attempt of this process holds
    _registered_image_lock: a collector queued behind that attempt's pin holds
    every later add and pin of the node until the pin ends. Skipped then; the
    next collection runs it."""
    if not _registered_image_lock.acquire(blocking=False):
        logger.info("IPFS garbage collection skipped: a registered-image attempt is in flight")
        return
    try:
        storage.repo_gc()
    finally:
        _registered_image_lock.release()

class NetworkLoggerAdapter(logging.LoggerAdapter):
    def __init__(self, logger, network):
        super().__init__(logger, {})
        self.network = network

    def process(self, msg, kwargs):
        """
        Prepend the network name to the log message.
        """
        return f"[{self.network}] {msg}", kwargs

class EtnyPoXNode:
    logger = None
    # The network's PoX 2.0 matching (matching_node.MatchingNode), None on a
    # network without it (__bind_matching).
    __matching = None
    # Whether the network's pricing names a PoxMatching (__bind_matching).
    __matching_network = False
    # The offer figures last logged as below what the PoX admits
    # (__dp_request_held), None while they are not.
    __offer_figures_logged = None

    def close(self):
        """Close the HTTP sessions this handle opened.

        A handle is built on every process_network iteration, each with its
        own HTTPProvider and connection pool; a dropped reference leaves the
        sockets the server closed first in CLOSE-WAIT until the process exits.
        web3 7.x keeps the sessions in provider._request_session_manager.
        session_cache and has no close-all, so the cache is drained here.
        Never raises.
        """
        provider = getattr(getattr(self, '_EtnyPoXNode__w3', None), 'provider', None)
        manager = getattr(provider, '_request_session_manager', None)
        cache = getattr(manager, 'session_cache', None)
        if cache is None:
            return
        try:
            for _, session in list(cache.items()):
                try:
                    session.close()
                except Exception:
                    pass
            cache.clear()
        except Exception as e:
            config.logger.debug(f"session cleanup: {e}")

    def __init__(self, network, replication_only=False):

        # replication_only: build what mirrors this network's results and ESR
        # state (contracts, storage, IPFS) and nothing that only the
        # task-executing instance needs; a replication handle neither runs nor
        # waits on the SGX integration test.
        self.__replication_only = replication_only

        self.__address = None
        self.__privatekey = None
        self.__resultaddress = None
        self.__resultprivatekey = None
        self.__cpu = None
        self.__memory = None
        self.__storage = None
        self.__bandwidth = None
        self.__duration = None
        self.__endpoint = None
        self.__access_key = None
        self.__secret_key = None
        self.__network = None
        self.__ipfs_swarm = None
        self.__ipfs_connect_url = None
        self.__ipfs_gateway_url = None
        self.__ipfs_timeout = None
        self.__kubo_url = None
        self.__kubo_version = None
        self.__price = None
        self.__orders = defaultdict(lambda: None)
        self.__do_requests_build_pending = True


        self.parse_arguments(config.arguments, config.parser)
        self.__network = network.name
        self.logger = NetworkLoggerAdapter(config.logger, self.__network)
        logger = self.logger

        if stop_event.is_set():
            return


        logger.info(f"Initializing Ethernity CLOUD Agent v{config.version}");

        logger.info(f"Configured network is: {self.__network}")
        self.__network_config = network
        self.__price = int(network.task_execution_price);

        try:
            with open(config.abi_filepath) as f:
                self.__contract_abi = f.read()

            # (connect, read): requests applies a bare timeout to both phases.
            # Each network has one processing thread, so a stalled RPC stalls
            # that network. Reads stay longer than connects because get_logs
            # and receipt polls do real server-side work.
            #
            # The RPC closes a keep-alive connection that sits idle, and the
            # next call on it fails with "Remote end closed connection without
            # response". web3's default retry catches the builtin
            # ConnectionError, which requests' ConnectionError does not
            # subclass, so the class is named here and such a call is retried
            # on a fresh connection.
            self.__w3 = Web3(Web3.HTTPProvider(
                self.__network_config.rpc_url,
                request_kwargs={'timeout': (3, 30)},
                exception_retry_configuration=ExceptionRetryConfiguration(
                    errors=(ConnectionError, requests.ConnectionError, requests.HTTPError, requests.Timeout))))

            if network.middleware is not None:
                self.__w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)

            self.__acct = Account.from_key(self.__privatekey)
            self.__address = self.__acct.address
            self.__etny = self.__w3.eth.contract(
                address=self.__w3.to_checksum_address(self.__network_config.contract_address),
                abi=self.__contract_abi
            )

            balance = self.__w3.eth.get_balance(self.__address)

            # A replication-only handle sends no transactions and does not wait
            # for gas: it mirrors state on a gas-starved network too.
            if not self.__replication_only and balance < int(network.minimum_gas_at_start):
               logger.error(f"Not enough gas at {self.__address} to run node agent, wating until enough balance is set")

               while not stop_event.is_set() and balance < int(network.minimum_gas_at_start):
                   balance = self.__w3.eth.get_balance(self.__address)
                   time.sleep(600)

               if stop_event.is_set():
                   return
               
        except Exception as e:
            logger.info(f"Error: {e}")
            raise Exception(e)


        self.__node_geo = get_node_geo();
        self.__number_of_cpus = int(HardwareInfoProvider.get_number_of_cpus());
        self.__free_memory = int(HardwareInfoProvider.get_free_memory());
        self.__free_storage = int(HardwareInfoProvider.get_free_storage());

        with open(config.image_registry_abi_filepath) as f:
            self.__image_registry_abi = f.read()

        with open(config.heart_beat_abi_filepath) as f:
            self.__heart_beat_abi = f.read()

        self.__image_registry = self.__w3.eth.contract(
            address=self.__w3.to_checksum_address(self.__network_config.image_registry_contract_address),
            abi=self.__image_registry_abi)
        self.__heart_beat = self.__w3.eth.contract(
            address=self.__w3.to_checksum_address(self.__network_config.heartbeat_contract_address),
            abi=self.__heart_beat_abi)

        # Enclave State Registry: wired when this network has a deployment;
        # without one, state replication is skipped.
        self.__esr = None
        self.__esr_last_block = 0
        # When each state object no node served is fetched again for an
        # order's staging (stage_esr_state_for_read).
        self.__esr_fetch_deferrals = FetchDeferrals()
        try:
            # Network names are lowercase at runtime ("bloxberg_testnet") and
            # the config keys uppercase, so the lookup is case-insensitive.
            esr_address = (config.esr_contract_addresses.get(
                (self.__network_config.name or "").upper()) or "").strip()
            if esr_address:
                with open(config.esr_abi_filepath) as f:
                    esr_abi = f.read()
                self.__esr = self.__w3.eth.contract(
                    address=self.__w3.to_checksum_address(esr_address),
                    abi=esr_abi)
                logger.info(f"Enclave State Registry: {esr_address}")
            else:
                logger.info(f"No Enclave State Registry deployed on {self.__network_config.name}; state replication disabled")
        except Exception as e:
            # A failure in the ESR wiring does not stop the node: the ESR
            # serves replication, not task execution.
            self.__esr = None
            logger.warning(f"Could not initialise the Enclave State Registry: {e}")

        self.__bind_pox_generation()
        # The count this network's enclave composes get as ETNY_SCONE_QUEUES
        # (__enclave_compose_env).
        logger.info("SCONE queues for the enclaves: "
                    f"{scone_queues(self.__number_of_cpus, legacy=not self.__pox_is_20)} "
                    f"({self.__number_of_cpus} CPUs, pox={'2.0' if self.__pox_is_20 else 'legacy'})")

        # ethernity-cas SessionRegistry -- same wiring pattern as the ESR
        # above: resolved per network, and never allowed to stop the node.
        self.__cas_session_registry = None
        self.__cas_sessreg_last_block = 0
        try:
            sr_address = (config.cas_session_registry_addresses.get(
                (self.__network_config.name or "").upper()) or "").strip()
            if sr_address:
                # Minimal inline ABI: the record(bytes32) auto-getter is all
                # replication needs (events are matched by topic, not ABI).
                sr_abi = ('[{"type":"function","name":"latest","stateMutability":"view",'
                          '"inputs":[{"name":"name","type":"string"}],'
                          '"outputs":[{"type":"bytes32"}]},'
                          '{"type":"function","name":"record","stateMutability":"view",'
                          '"inputs":[{"name":"sessionHash","type":"bytes32"}],'
                          '"outputs":[{"type":"bytes32"},{"type":"address"},'
                          '{"type":"string"},{"type":"uint32"},{"type":"string"},'
                          '{"type":"string"},{"type":"uint8"},{"type":"uint64"},'
                          '{"type":"bool"}]}]')
                self.__cas_session_registry = self.__w3.eth.contract(
                    address=self.__w3.to_checksum_address(sr_address), abi=sr_abi)
                logger.info(f"CAS Session Registry: {sr_address}")
            else:
                logger.info(f"No CAS Session Registry deployed on {self.__network_config.name}; session replication disabled")
        except Exception as e:
            self.__cas_session_registry = None
            logger.warning(f"Could not initialise the CAS Session Registry: {e}")

        # The image registry as an ECImageRegistryV2, for the registered-image
        # replication: the registration events and the per-hash records. A V1
        # registry emits neither event, so the replication finds nothing there.
        self.__image_registry_v2 = self.__w3.eth.contract(
            address=self.__w3.to_checksum_address(self.__network_config.image_registry_contract_address),
            abi=IMAGE_REGISTRY_V2_ABI)
        self.__image_registry_last_block = 0
        self.__image_pin_thread = None
        self.__peerings_checked = False

        self.__nonce = self.__w3.eth.get_transaction_count(self.__address)
        # The started row sent for the order in process and not confirmed yet
        # (__send_order_started), the DP request sent with an order's result
        # and not confirmed yet (__send_dp_request), and whether an order's
        # enclave compose is up (__start_enclave_environment).
        self.__started_row_pending = None
        self.__dp_request_pending = None
        self.__enclave_up = False
        # The CAS selected for this network's tasks and when (__resolve_cas_for_task).
        self.__cas_selection = None
        # The standing DP request's chain id, or None before one is adopted;
        # the first request on a storage has id 0 (utils.has_standing_dp_request).
        self.__dprequest = None
        # The block the current DP request was confirmed in, where the idle
        # tick's DPRequestCancelled scan starts without a persisted cursor.
        self.__cancel_scan_from = None
        # The capability record the current DP request carries on a 2.0
        # contract (utils.record_key of its metadata4), None for none.
        self.__dprequest_record_key = None
        # Whether this process recorded its accept_reserved flag on the 2.0
        # contract (__set_accepts_reserved_once).
        self.__accepts_reserved_set = False
        # The (DP request, reason) placement refusals of this node's offer
        # logged, each once.
        self.__placement_refusals_logged = set()
        # The reservation broker's side (broker.py): its params() read once
        # per handle; the running order's window state (__handover_tick); a
        # handover announced for the running order (no next DP request, the
        # process idle after the result; drained_networks keeps it past this
        # handle) and whether SIGHUP asked for the exit after it; the spot
        # placement held while an acceptance stands, logged once. The
        # HandoverRequested events whose acceptance is due later ({order id:
        # HandoverRequested}) and the started reservations without an order
        # since ({id: block}) are loaded from broker_cursor.json below.
        self.__broker_params_read = None
        self.__order_handover = None
        self.__handover_drain = False
        self.__handover_exit = False
        self.__placement_held_logged = False
        self.__order_id = 0
        self.__total_nodes_count = 0
        self.__is_first_cycle = defaultdict(lambda: True)
        # The contract and layout the DO requests' createdAt is read from
        # (__do_request_age_boundary), None until established; the lowest id
        # of a DO request created within the network's
        # do_request_max_age_seconds, as last established.
        self.__do_request_ages = None
        self.__do_request_boundary = 0
        # {trustedzone name: platform requirement} and the images whose
        # integration tests prove those requirements on this platform.
        self.__trustedzones = config.trustedzone_requirements(self.__network_config.trustedzone_images)
        self.__integration_images = config.integration_test_images(self.__network_config)

        logger.info(f"NodeID: {self.__address}");
        logger.info(f"Network: {self.__network}");
        logger.info(f"RPC URL: {self.__network_config.rpc_url}");
        logger.info(f"ChainID: {self.__network_config.chain_id}");
        logger.info(f"Protocol Contract Address: %s", self.__network_config.contract_address);
        logger.info(f"Heartbeat Contract Address: %s", self.__network_config.heartbeat_contract_address);
        logger.info(f"Image Registry Address: %s", self.__network_config.image_registry_contract_address);
        logger.info(f"Minimum reward for order processing: %d %s / hour", self.__price, self.__network_config.token_name);
        logger.info(f"IPFS Connect URL: %s", self.__ipfs_connect_url);
        logger.info(f"IPFS Gateway URL: %s", self.__ipfs_gateway_url);
        logger.info(f"Node number of cpus: %s", self.__number_of_cpus);
        logger.info(f"Node free memory: %s", self.__free_memory);
        logger.info(f"Node free storage: %s", self.__free_storage);
        logger.info(f"Node geo: %s", self.__node_geo);
        logger.info("Trustedzones: %s", ", ".join(
            f"{name} ({requirement})" for name, requirement in self.__trustedzones.items()))
        logger.info("Integration tests: %s", ", ".join(self.__integration_images))

        self.cache_config = CacheConfig(network.name)
        self.__reset_caches_of_another_contract(network)
        self.__pending_acceptances = broker.acceptances_from_record(self.__scan_cursor('pending_acceptances'))
        self.__started_reservations = broker.started_reservations_from_record(
            self.__scan_cursor('started_reservations'))
        # The passed integration tests and their capability records of this
        # network, kept across process starts (capability.RecordStore).
        self.__record_store = capability.RecordStore(self.cache_config.capability_filepath)
        # The bench record of this network's memory probe, kept across
        # process starts (bench_record.BenchStore), and whether the DP
        # request's want of one is logged (__advertised_bench).
        self.__bench_store = bench_record.BenchStore(self.cache_config.bench_filepath)
        self.__no_bench_logged = False
        # The probe runs that admitted no record in a row and when the next
        # may run (time.monotonic), on the integration test's backoff
        # (__run_probe_if_due; OD22 A).
        self.__probe_retry = (0, 0.0)
        # The RecordMissing hold of this network (capability.RecordMissingHold),
        # kept in broker_cursor.json across process starts, and whether the
        # hold's current state is logged (__dp_request_held).
        self.__record_missing_hold = capability.RecordMissingHold(self.cache_config.broker_cursor_filepath)
        self.__record_missing_hold_logged = False
        # The enclave memory, the storage, the EPC units and the GFLOPS each DP
        # request of this node stated and the figures a reason-10, 11, 12 or
        # 13 cancel refused, kept in broker_cursor.json
        # (capability.OfferFigureBook).
        self.__enclave_memory = capability.enclave_memory_book(self.cache_config.broker_cursor_filepath)
        self.__offer_storage = capability.storage_book(self.cache_config.broker_cursor_filepath)
        self.__offer_epc = capability.epc_book(self.cache_config.broker_cursor_filepath)
        self.__offer_gflops = capability.gflops_book(self.cache_config.broker_cursor_filepath)
        # The enclave memory, the storage, the EPC units and the GFLOPS the DP
        # request being sent states (__dp_request_params).
        self.__offer_enclave_memory_sent = 0
        self.__offer_storage_sent = 0
        self.__offer_epc_sent = 0
        self.__offer_gflops_sent = 0
        # The gas this node's own transactions use, priced into its tip
        # (gas_profile.GasProfile), seeded for the network at its first start.
        self.__gas_profile = gas_profile.GasProfile.load(
            self.cache_config.gas_profile_filepath,
            gas_profile.load_seed(config.gas_profile_seed_filepath, network.name))
        self.network_cache = Cache(self.cache_config.network_cache_limit, self.cache_config.network_cache_filepath)
        self.ipfs_version_cache = Cache(self.cache_config.ipfs_version_cache_limit, self.cache_config.ipfs_version_filepath)

        if self.network_cache.get("NETWORK") == "BLOXBERG" and self.__network == "bloxberg_mainnet":
           self.__migrate_cache()
           self.network_cache.add("NETWORK","MIGRATED_FROM_BLOXBERG")

        if self.network_cache.get("NETWORK") == "TESTNET" and self.__network == "bloxberg_testnet":
           self.__migrate_cache()
           self.network_cache.add("NETWORK","MIGRATED_FROM_TESTNET")

        if self.network_cache.get("NETWORK") == "POLYGON" and self.__network == "polygon_mainnet":
           self.__migrate_cache()
           self.network_cache.add("NETWORK","MIGRATED_FROM_POLYGON")

        # task_running_on is the process-wide mutex of the task-executing
        # instance; a replication-only handle executes no task and does not
        # take it.
        if not self.__replication_only:
            acquire_task_slot(self.__network)

        os.chdir(self.cache_config.base_path)


        # The object store is the enclaves' side channel; a replication-only
        # handle runs no enclave and starts no container for it.
        if self.__replication_only:
            self.swift_stream_service = None
        else:
            logger.info(f"Initializing swift-stream service")
            self.swift_stream_service = SwiftStreamService(logger, self.__endpoint,
                                                           self.__access_key,
                                                           self.__secret_key)

        self.orders_cache = Cache(self.cache_config.orders_cache_limit, self.cache_config.orders_cache_filepath)
        self.dpreq_cache = ListCache(self.cache_config.dpreq_cache_limit, self.cache_config.dpreq_filepath)
        self.doreq_cache = ListCache(self.cache_config.doreq_cache_limit, self.cache_config.doreq_filepath)
        self.resource_refusals = ResourceRefusals(self.cache_config.doreq_cache_limit,
                                                  self.cache_config.doreq_resources_filepath)
        self.ipfs_cache = ListCacheWithTimestamp(self.cache_config.ipfs_cache_limit, self.cache_config.ipfs_cache_filepath)
        # Resumable replication progress (per network): last scanned block/order
        # and last pinned version per (enclave,key). Loaded from disk so a
        # restart resumes at the right height instead of re-scanning from zero.
        self.esr_progress = Cache.shared(10_000_000, self.cache_config.esr_progress_filepath)
        self.__esr_last_block = int(self.esr_progress.get('esr_last_block') or 0)

        self.storage = Storage(self.__ipfs_swarm, self.__ipfs_timeout, self.__ipfs_connect_url, self.__ipfs_gateway_url,
                               self.ipfs_cache, self.ipfs_version_cache, logger, self.cache_config.base_path, self.__kubo_url,
                               self.__kubo_version, self.__network)

        self.merged_orders_cache = MergedOrdersCache(self.cache_config.merged_orders_cache_limit, self.cache_config.merged_orders_cache)
        self.process_order_data = {}
        # The running order's gas ledger (gas_ledger.OrderGasLedger), opened
        # by process_order (__open_order_ledger) and charged by the relays.
        self._order_ledger = None
        # When a result held by the operator's fee ceiling was last logged.
        self._result_ceiling_logged = 0


        self.__uuid = get_or_generate_uuid(config.uuid_filepath)

        # The platform is classified by what its integration tests show it
        # runs, not by its driver: each of this network's test images runs
        # here, under the task slot taken above, unless it passed already or
        # its retry is not yet due. A replication-only handle executes no task
        # and runs no test.
        self.__last_registry_check_at = time.monotonic()
        if self.__replication_only:
            pass
        elif config.skip_integration_test:
            logger.warning('Agent skipped SGX integration test, SGX capabilitties overwritten by configuration')
        else:
            self.__load_passed_integration_tests()
            for image in self.__integration_images:
                self.__run_integration_test_if_due(image)
            tests_settled(self.__network).set()
            self.__log_runnable_trustedzones()

        # The broker's start calls (the commitment, the farm) on a 2.0
        # contract with a reservation broker; a replication-only handle sends
        # nothing.
        if not self.__replication_only:
            self.__broker_start()
            self.__start_matching()


        # Tracks when the pin cleanup last ran, so __maybe_clear_ipfs_cache can
        # throttle the periodic sweep. Set before the first run so the attribute
        # always exists.
        self.__last_ipfs_cleanup_at = 0
        if not self.__replication_only:
            # The processing instance runs the cleanup/replication sweep at
            # startup. A replication-only handle skips it here (its own loop does
            # the replication) so construction stays fast and never blocks on an
            # IPFS download during startup.
            self.__clear_ipfs_cache()
            release_task_slot(self.__network)

          
    def __migrate_cache(self):
        logger = self.logger

        logger.info(f"Migrating cache from legacy cache {self.network_cache.get('NETWORK')} to network dir {self.__network}")
        self.cache_config_legacy = CacheConfig('./')
        self.ipfs_cache_legacy = ListCache(self.cache_config_legacy.ipfs_cache_limit, self.cache_config_legacy.ipfs_cache_filepath)

        self.storage_legacy = Storage(self.__ipfs_swarm, self.__ipfs_timeout, self.__ipfs_connect_url, self.__ipfs_gateway_url,
                               self.ipfs_cache_legacy, self.ipfs_version_cache, logger, self.cache_config_legacy.base_path,
                               self.__kubo_url, self.__kubo_version, self.__network)

        for hash in list(self.ipfs_cache_legacy.get_values):
            self.storage_legacy.mig(hash, self.cache_config.base_path)

        for attr in dir(self.cache_config_legacy):
            if attr.startswith('_'):
                continue

            if attr == 'base_path':
                continue

            if attr == 'network_cache_filepath':
                continue

            legacy_path = getattr(self.cache_config_legacy, attr, None)

            if isinstance(legacy_path, Path) and legacy_path.is_absolute():
                src = getattr(self.cache_config_legacy, attr)
                dest = getattr(self.cache_config, attr)

            try:
                shutil.copy2(src, dest)
                logger.debug(f"Copied '{src}' to '{dest}'")
            except FileNotFoundError:
                logger.warning(f"Source file '{src}' does not exist and was skipped.")
            except Exception as e:
                logger.error(f"Failed to copy '{src}' to '{dest}': {e}")
       

    @staticmethod
    def __looks_like_cid(value):
        """True for values shaped like IPFS CIDs: CIDv0 (46 characters
        starting "Qm") or CIDv1 (base32, starting "b"). The contract accepts
        any non-empty string as the pointer; a value of another shape is
        skipped and logged, never pinned.
        """
        return looks_like_cid(value)

    def __esr_current_state_cids(self):
        """The CIDs that are the current state of some enclave/key in the
        registry: StateCommitted events are scanned and each (enclave, key)
        confirmed against the contract's getState, since the newest event in
        the scan window is not necessarily the newest commit. Empty when the
        ESR is unavailable; an empty set protects nothing extra and unpins
        nothing.
        """
        # Records for every enclave/key in the registry, not only the enclaves
        # whose tasks run on this node: {enclave, key, cid, version}. enclave
        # is the ESR identity address the enclave signs its commits with, so
        # (enclave, key) identifies the progress (last pinned version).
        if self.__esr is None:
            return []
        # The registry is enumerated (entryCount/getEntriesFrom), one batched
        # call per page; a contract without the enumeration API is read from
        # its events.
        records = self.__esr_records_via_enumeration()
        if records is not None:
            return records
        return self.__esr_records_via_log_scan()

    def __esr_records_via_enumeration(self):
        """Full registry via entryCount()/getEntriesFrom(). None if unsupported."""
        try:
            total = int(self.__esr.caller().entryCount())
        except Exception:
            return None  # old contract: no enumeration API -> caller falls back
        records = []
        page = 200
        start = 0
        while start < total:
            try:
                time.sleep(self.__network_config.rpc_delay / 1000)
                enclaves, keys, cids, versions, updated_ats, _tot = \
                    self.__esr.caller().getEntriesFrom(start, page)
            except Exception as e:
                self.logger.warning(f"ESR getEntriesFrom({start}) failed: {e}")
                break
            got = len(enclaves)
            if got == 0:
                break
            for i in range(got):
                cid = cids[i]
                version = int(versions[i])
                if version and self.__looks_like_cid(cid):
                    key = keys[i]
                    records.append({
                        'enclave': enclaves[i],
                        'key': key.hex() if hasattr(key, 'hex') else str(key),
                        'cid': cid,
                        'version': version,
                    })
            start += got
        return records

    def __esr_records_via_log_scan(self):
        """Fallback for pre-enumeration contracts: reconstruct from events."""
        records = []
        try:
            latest_block = self.__w3.eth.block_number
            from_block = self.__esr_last_block or max(0, latest_block - config.esr_scan_lookback_blocks)
            logs = self.__esr_state_committed_logs(from_block, latest_block)

            pairs = {(l['args']['enclave'], l['args']['key']) for l in logs}
            for enclave, key in pairs:
                try:
                    time.sleep(self.__network_config.rpc_delay / 1000)
                    cid, version, _updated_at = self.__esr.caller().getState(enclave, key)
                    if version and self.__looks_like_cid(cid):
                        records.append({
                            'enclave': enclave,
                            'key': key.hex() if hasattr(key, 'hex') else str(key),
                            'cid': cid,
                            'version': int(version),
                        })
                    elif version and cid:
                        self.logger.warning(
                            f"ESR entry for {enclave}/{key.hex()[:10]}… is not a valid CID "
                            f"({cid[:24]}…); skipping.")
                except Exception as e:
                    self.logger.debug(f"ESR getState failed for {enclave}/{key.hex()}: {e}")

            self.__esr_last_block = latest_block
            try:
                self.esr_progress.add('esr_last_block', latest_block)
            except Exception:
                pass
        except Exception as e:
            self.logger.warning(f"ESR state scan failed: {e}")
            return []
        return records

    def __esr_state_committed_logs(self, from_block, to_block):
        """StateCommitted logs for [from_block, to_block], read one range of
        the network's logs_chunk_blocks at a time (utils.block_ranges): an
        RPC bounds the range of one eth_getLogs (the LiteForge RPC at 3000
        blocks) and times out on a wide one (-32002)."""
        out = []
        for start, stop in block_ranges(from_block, to_block, self.__network_config.logs_chunk_blocks):
            out.extend(self.__esr.events.StateCommitted().get_logs(
                from_block=start, to_block=stop))
        return out

    # Pin bookkeeping shared by the result, DO input, ESR session row and CAS
    # session replicators: esr_pin_max_attempts attempts across rounds, then
    # a persisted give-up set. The set is reset when the validator set
    # changes: a new validator is a new potential provider.

    def __repl_log_kept(self, kept, label):
        if kept:
            self.logger.info(f"Replicated {len(kept)} {label} object(s)")

    def __order_status(self, order_id):
        """OrderStatus for order_id, or None on any failure. Replication is
        scoped to live work by it: inputs and sessions while the task is open,
        results while validation is pending.
        """
        try:
            time.sleep(self.__network_config.rpc_delay / 1000)
            return Order(self.__etny.caller()._getOrder(order_id)).status
        except Exception:
            return None

    def __repl_pin(self, cid, label):
        """One bookkept pin attempt. Returns True when the CID is pinned. The
        attempt and give-up state is read from and persisted in esr_progress.
        A CID past its budget (esr_pin_max_attempts) lands in the give-up set
        and is skipped until a validator-set change resets it.
        """
        try:
            failed = set(self.esr_progress.get('repl_pin_failed') or [])
            if cid in failed:
                return False
            if self.storage.is_pinned(cid):
                return True
            attempts = self.esr_progress.get('repl_pin_attempts') or {}
            cap = int(getattr(config, 'esr_pin_max_attempts', 10))
            if attempts.get(cid, 0) >= cap:
                failed.add(cid)
                attempts.pop(cid, None)
                self.esr_progress.add('repl_pin_failed', list(failed))
                self.esr_progress.add('repl_pin_attempts', attempts)
                self.logger.warning(
                    f"{label}: {cid} not fetchable after {cap} attempts across "
                    f"rounds; marking failed and giving up")
                return False
            attempts[cid] = attempts.get(cid, 0) + 1
            self.esr_progress.add('repl_pin_attempts', attempts)
            try:
                self.storage.pin_add(
                    cid,
                    timeout=int(getattr(
                        config, 'esr_pin_attempt_timeout_seconds', 30)))
                attempts.pop(cid, None)
                self.esr_progress.add('repl_pin_attempts', attempts)
                return True
            except Exception as e:
                self.logger.info(
                    f"{label}: pin attempt {attempts.get(cid)}/{cap} for {cid} failed ({e})")
                return False
        except Exception as e:
            self.logger.debug(f"{label}: pin bookkeeping failed for {cid} ({e})")
            return False

    def __validator_set_fingerprint(self):
        """The fingerprint of the active CAS validator set, or None: the set
        is not read, so the give-up sets are never reset
        (__reset_giveups_if_validator_set_changed).
        """
        try:
            addr = (getattr(config, 'cas_validator_registry_addresses', {}) or {}).get(
                (self.__network_config.name or "").upper())
            if not addr:
                return None
            return None
        except Exception:
            return None

    def __reset_giveups_on_validator_change(self):
        """Clear every give-up set when the validator set changes.

        A new validator mirrors sessions and state, so CIDs that were
        unfetchable may now have a provider; keeping the old give-up
        decisions would ignore that new capacity forever.
        """
        try:
            fp = self.__validator_set_fingerprint()
            if fp is None:
                return
            if self.esr_progress.get('pin_failed_validator_fp') == fp:
                return
            self.logger.info(
                "[replication] validator set changed; resetting all pin "
                "give-up bookkeeping so new providers get a chance")
            self.esr_progress.add('repl_pin_attempts', {})
            self.esr_progress.add('repl_pin_failed', [])
            self.esr_progress.add('pin_attempts', {})
            self.esr_progress.add('pin_failed', [])
            self.esr_progress.add('pin_failed_validator_fp', fp)
        except Exception as e:
            self.logger.debug(f"validator-set reset check failed ({e})")

    def __replicate_esr_state(self):
        """Pin the current ESR state of every enclave, while disk allows.

        Any node holding a state CID keeps that dApp's state available, so a
        dApp does not depend on the single node that produced it. Bounded by
        free disk (ESR_MIN_FREE_STORAGE_GB) so replication can never crowd out
        the storage the node needs to run tasks -- the node stops pinning new
        state rather than filling up.

        Never raises: replication is best-effort and must not disturb order
        processing.
        """
        if self.__esr is None:
            return set()
        try:
            records = self.__esr_current_state_cids()
            if not records:
                return set()

            pinned_versions = self.esr_progress.get('pinned_versions') or {}
            # Per-CID pin attempts, persisted across cycles and restarts: up to
            # PINS_PER_CYCLE attempts per replication cycle, MAX_PIN_ATTEMPTS in
            # all, after which the CID is marked failed and not tried again.
            PINS_PER_CYCLE = int(getattr(config, 'esr_pin_attempts_per_cycle', 2))
            MAX_PIN_ATTEMPTS = int(getattr(config, 'esr_pin_max_attempts', 10))
            pin_attempts = self.esr_progress.get('pin_attempts') or {}
            pin_failed = set(self.esr_progress.get('pin_failed') or [])

            pinned = 0
            kept = set()
            for rec in records:
                cid = rec['cid']
                kept.add(cid)
                # Progress key: enclave ESR address + state key. Skip an entry
                # whose version we have already pinned -- the CID is
                # content-addressed and immutable, so an unchanged version means
                # nothing new to pin. This is the resumable "ESR height" per
                # (enclave, key).
                prog_key = f"{rec['enclave']}/{rec['key']}"
                if pinned_versions.get(prog_key) == rec['version'] and self.storage.is_pinned(cid):
                    self.ipfs_cache.add(cid)  # keep it fresh against retention
                    continue

                # Already pinned (e.g. by serve_esr_state_pins on the producing
                # node): record progress and clear any attempt bookkeeping.
                if self.storage.is_pinned(cid):
                    self.ipfs_cache.add(cid)
                    pinned_versions[prog_key] = rec['version']
                    pin_attempts.pop(cid, None)
                    continue

                # Given up on this CID already -> do not retry.
                if cid in pin_failed:
                    continue

                free_gb = HardwareInfoProvider.get_free_storage()
                if free_gb < config.esr_min_free_storage_gb:
                    self.logger.warning(
                        f"Free storage {free_gb}GB is below ESR_MIN_FREE_STORAGE_GB "
                        f"({config.esr_min_free_storage_gb}GB); stopping state replication for this round"
                    )
                    break

                # Up to PINS_PER_CYCLE attempts this cycle, within the persisted
                # MAX_PIN_ATTEMPTS in all.
                got = False
                for _ in range(PINS_PER_CYCLE):
                    if pin_attempts.get(cid, 0) >= MAX_PIN_ATTEMPTS:
                        break
                    pin_attempts[cid] = pin_attempts.get(cid, 0) + 1
                    try:
                        # Short per-attempt timeout: a not-yet-fetchable CID must
                        # fail fast rather than block the shared IPFS daemon for
                        # the full 600s and starve order-processing pins.
                        self.storage.pin_add(
                            cid,
                            timeout=int(getattr(config, 'esr_pin_attempt_timeout_seconds', 30)))
                        got = True
                        break
                    except Exception as e:
                        self.logger.debug(
                            f"ESR pin attempt {pin_attempts[cid]}/{MAX_PIN_ATTEMPTS} "
                            f"for {cid} failed: {e}")
                if got:
                    pinned += 1
                    self.ipfs_cache.add(cid)
                    pinned_versions[prog_key] = rec['version']
                    pin_attempts.pop(cid, None)
                elif pin_attempts.get(cid, 0) >= MAX_PIN_ATTEMPTS:
                    # Exhausted all retries across cycles -> mark failed, stop.
                    pin_failed.add(cid)
                    pin_attempts.pop(cid, None)
                    self.logger.warning(
                        f"ESR state {cid} not fetchable after {MAX_PIN_ATTEMPTS} "
                        f"attempts across cycles; marking failed and giving up.")

            try:
                self.esr_progress.add('pinned_versions', pinned_versions)
                self.esr_progress.add('pin_attempts', pin_attempts)
                self.esr_progress.add('pin_failed', list(pin_failed))
            except Exception:
                pass
            if pinned:
                self.logger.info(f"Replicated {pinned} ESR state object(s) across {len(records)} enclave/key entries")
            return kept
        except Exception as e:
            self.logger.warning(f"ESR state replication skipped: {e}")
            return set()

    def __replicate_protocol_results(self, scan_limit=None):
        """Pin the result CIDs of recent protocol-contract orders.

        Every completed order has a result recorded on-chain by
        _addResultToOrder in the form 'v<n>:<transaction_hex>:<result_cid>' (see
        build_result_format_v3). The result lives on IPFS at result_cid; one
        pinned only by the producing node disappears with that node, so recent
        result CIDs are replicated here.

        Best-effort and bounded (scan_limit recent orders, free-disk gated).
        Returns the set of CIDs it kept, so the caller can protect them from the
        retention sweep. Never raises.
        """
        kept = set()
        if self.__etny is None:
            return kept
        try:
            try:
                total = self.__etny.caller()._getOrdersCount()
                total = total.toNumber() if hasattr(total, 'toNumber') else int(total)
            except Exception as e:
                self.logger.debug(f"protocol replication: _getOrdersCount failed ({e})")
                return kept

            limit = scan_limit if scan_limit is not None else int(
                getattr(config, 'esr_result_scan_orders', 200))
            start = max(0, total - limit)
            for order_id in range(total - 1, start - 1, -1):
                free_gb = HardwareInfoProvider.get_free_storage()
                if free_gb < config.esr_min_free_storage_gb:
                    self.logger.warning(
                        f"Free storage {free_gb}GB below ESR_MIN_FREE_STORAGE_GB; "
                        f"stopping protocol-result replication for this round")
                    break
                # PENDING-VALIDATION ONLY: replicate a result while the order
                # is still PROCESSING (submitted, not yet validated). Once
                # CLOSED it is validated and done; CANCELLED never will be.
                if self.__order_status(order_id) != OrderStatus.PROCESSING:
                    continue
                try:
                    time.sleep(self.__network_config.rpc_delay / 1000)
                    result = self.__etny.caller()._getResultFromOrder(order_id)
                except Exception:
                    continue
                if not result:
                    continue
                # 'v<n>:<tx_hex>:<result_cid>' -- the CID is the last field.
                cid = result.rsplit(':', 1)[-1].strip()
                if not self.__looks_like_cid(cid):
                    continue
                try:
                    if self.__repl_pin(cid, "protocol result"):
                        self.ipfs_cache.add(cid)
                        kept.add(cid)
                except Exception as e:
                    self.logger.debug(f"Could not pin protocol result {cid}: {e}")
            if kept:
                self.logger.info(f"Replicated {len(kept)} protocol result object(s)")
            return kept
        except Exception as e:
            self.logger.warning(f"Protocol result replication skipped: {e}")
            return kept

    def __replicate_do_request_inputs(self, scan_limit=None):
        """Pin the IPFS objects referenced by recent DO requests.

        Every DO request carries colon-separated metadata whose fields
        reference the enclave image, docker-compose, encrypted challenge,
        encrypted payload and encrypted input CIDs. Only the wallet that
        created the request is guaranteed to have pinned them; if that
        runner's IPFS endpoint disappears, the task can no longer be
        reproduced or verified. Replicating recent requests keeps their
        objects available network-wide. All content is ciphertext and its
        integrity is bound by on-chain checksums, so pinning blindly is safe.

        Best-effort and bounded (scan_limit recent requests, free-disk
        gated). Returns the set of CIDs it kept so the caller can protect
        them from the retention sweep. Never raises.
        """
        kept = set()
        if self.__etny is None:
            return kept

        def pin_request_inputs(req_id):
            # (downer, metadata1..metadata4): every colon-separated token
            # that looks like a CID is an IPFS object the request needs.
            try:
                meta = self.__etny.caller()._getDORequestMetadata(req_id)
            except Exception:
                return
            for field in meta[1:]:
                for token in str(field or '').split(':'):
                    cid = token.strip()
                    if not self.__looks_like_cid(cid) or cid in kept:
                        continue
                    try:
                        if self.__repl_pin(cid, "DO input"):
                            self.ipfs_cache.add(cid)
                            kept.add(cid)
                    except Exception as e:
                        self.logger.debug(f"Could not pin do-request object {cid}: {e}")

        try:
            # 1. AVAILABLE requests, from the request scan. A request that is
            #    not yet booked has no order, but its inputs must already be
            #    replicated so ANY node can pick the task up. BOOKED requests
            #    are deliberately skipped here: they have an order, and the
            #    order scan below decides by ORDER STATUS -- the authoritative
            #    lifecycle -- instead of the request's stale BOOKED flag (which
            #    stays BOOKED forever after the order closes). CANCELED is
            #    finished work.
            try:
                total = self.__etny.caller()._getDORequestsCount()
                total = total.toNumber() if hasattr(total, 'toNumber') else int(total)
            except Exception as e:
                self.logger.debug(f"do-request replication: _getDORequestsCount failed ({e})")
                return kept

            limit = scan_limit if scan_limit is not None else int(
                getattr(config, 'do_request_scan_requests', 200))
            start = max(0, total - limit)
            for req_id in range(total - 1, start - 1, -1):
                free_gb = HardwareInfoProvider.get_free_storage()
                if free_gb < config.esr_min_free_storage_gb:
                    self.logger.warning(
                        f"Free storage {free_gb}GB below ESR_MIN_FREE_STORAGE_GB; "
                        f"stopping do-request replication for this round")
                    break
                try:
                    time.sleep(self.__network_config.rpc_delay / 1000)
                    dreq = DORequest(self.__etny.caller()._getDORequest(req_id))
                except Exception:
                    continue
                if dreq.status != RequestStatus.AVAILABLE:
                    continue
                pin_request_inputs(req_id)

            # 2. BOOKED work, from the ORDER scan: the order links to its
            #    do_req and carries the real lifecycle. Inputs are refreshed
            #    only while the order is OPEN or PROCESSING; CLOSED/CANCELLED
            #    is finished work whose inputs no longer need a fresh replica.
            try:
                ototal = self.__etny.caller()._getOrdersCount()
                ototal = ototal.toNumber() if hasattr(ototal, 'toNumber') else int(ototal)
            except Exception as e:
                self.logger.debug(f"do-request replication: _getOrdersCount failed ({e})")
                self.__repl_log_kept(kept, "DO-request")
                return kept
            ostart = max(0, ototal - limit)
            for order_id in range(ototal - 1, ostart - 1, -1):
                free_gb = HardwareInfoProvider.get_free_storage()
                if free_gb < config.esr_min_free_storage_gb:
                    self.logger.warning(
                        f"Free storage {free_gb}GB below ESR_MIN_FREE_STORAGE_GB; "
                        f"stopping do-request order scan for this round")
                    break
                try:
                    time.sleep(self.__network_config.rpc_delay / 1000)
                    order = Order(self.__etny.caller()._getOrder(order_id))
                except Exception:
                    continue
                if order.status not in (OrderStatus.OPEN, OrderStatus.PROCESSING):
                    continue
                pin_request_inputs(order.do_req)

            self.__repl_log_kept(kept, "DO-request")
            return kept
        except Exception as e:
            self.logger.warning(f"DO-request replication skipped: {e}")
            return kept

    def __replicate_session_rows(self, scan_limit=None):
        """Pin the IPFS objects referenced by recent interactive sessions.

        For every session-flagged order in the scan window, pin the input
        ciphertext CIDs from its DO request's etny-si rows and the output
        ciphertext CIDs from its DP request's etny-so rows, so a session
        transcript's data plane survives both the data owner's IPFS endpoint
        and the operator node that produced it. Everything is chain-anchored
        ciphertext with an on-chain digest, so pinning blindly is safe.
        Bounded: <=256 rows x 2 channels per session inside the window.
        Never raises.
        """
        kept = set()
        if self.__etny is None:
            return kept
        try:
            try:
                total = self.__etny.caller()._getOrdersCount()
                total = total.toNumber() if hasattr(total, 'toNumber') else int(total)
            except Exception as e:
                self.logger.debug(f"session replication: _getOrdersCount failed ({e})")
                return kept

            limit = scan_limit if scan_limit is not None else int(
                getattr(config, 'esr_result_scan_orders', 200))
            start = max(0, total - limit)

            def pin(cid):
                if not self.__looks_like_cid(cid) or cid in kept:
                    return
                try:
                    if self.__repl_pin(cid, "ESR session object"):
                        self.ipfs_cache.add(cid)
                        kept.add(cid)
                except Exception as e:
                    self.logger.debug(f"Could not pin session object {cid}: {e}")

            for order_id in range(total - 1, start - 1, -1):
                free_gb = HardwareInfoProvider.get_free_storage()
                if free_gb < config.esr_min_free_storage_gb:
                    self.logger.warning(
                        f"Free storage {free_gb}GB below ESR_MIN_FREE_STORAGE_GB; "
                        f"stopping session replication for this round")
                    break
                try:
                    time.sleep(self.__network_config.rpc_delay / 1000)
                    order = Order(self.__etny.caller()._getOrder(order_id))
                    meta = self.__etny.caller()._getDORequestMetadata(order.do_req)
                except Exception:
                    continue
                if str(meta[3] or '').split(':')[0] != 'v3s':
                    continue
                # OPEN-SESSION ONLY: a session transcript's data plane needs a
                # replica while the session/task is live. A CLOSED or CANCELLED
                # order is a finished session -- its rows no longer need
                # refreshing.
                if order.status in (OrderStatus.CLOSED, OrderStatus.CANCELLED):
                    continue
                # Input rows: v1:<seq>:<orderId>:<cid>:<sha256>
                try:
                    count = int(self.__etny.caller()._getMetadataCountForRequest(order.do_req))
                    for i in range(count):
                        key, value = self.__etny.caller()._getMetadataValueForRequest(order.do_req, i)
                        if key != 'etny-si':
                            continue
                        parts = str(value or '').split(':')
                        if len(parts) == 5 and parts[0] == 'v1':
                            pin(parts[3].strip())
                except Exception as e:
                    self.logger.debug(f"session replication: input rows for order {order_id} failed: {e}")
                # Output rows: v1:<seq>:<orderId>:<ack>:<status>:<code>:<cid>:<sha256>:<sig>
                # -- 'ok' and 'error' rows both carry a payload CID (reply or
                # encrypted explanation); 'late' rows have none.
                try:
                    count = int(self.__etny.caller()._getMetadataCountForDPRequest(order.dp_req))
                    for i in range(count):
                        key, value = self.__etny.caller()._getMetadataValueForDPRequest(order.dp_req, i)
                        if key != 'etny-so':
                            continue
                        parts = str(value or '').split(':')
                        if len(parts) == 9 and parts[0] == 'v1' and parts[6].strip():
                            pin(parts[6].strip())
                except Exception as e:
                    self.logger.debug(f"session replication: output rows for order {order_id} failed: {e}")
            if kept:
                self.logger.info(f"Replicated {len(kept)} session object(s)")
            return kept
        except Exception as e:
            self.logger.warning(f"Session replication skipped: {e}")
            return kept

    def __replicate_reservation_templates(self):
        """Pin the template artefacts of every reservation of this network's
        broker for its term (PHASE-E-PLAN.md F.8, E36).

        A reservation's template (templateOf) names, in its metadata1 to
        metadata3, the artefacts of every order the broker places for it: the
        enclave images and compose, the payload, the challenge and the
        session request; the holder lodges them once, under the first placed
        request, and every later order of the term reads them from the
        network. The round reads the reservations added since the last one
        (reservationCount, from the 'next_id' kept in esr_progress
        'reservation_templates', with each one's end), pins the current
        template's CIDs of every reservation whose term runs
        (broker.template_pins_due, which reads the end of a reservation
        again once the recorded one has passed, the term being extended by
        its lost seconds) and drops an ended one from the record; its
        artefacts then age out through the retention sweep. Nothing on a
        network without a broker. Returns the CIDs it kept. Never raises.
        """
        kept = set()
        if self.__broker is None:
            return kept
        try:
            state = self.esr_progress.get('reservation_templates') or {}
            ends = {int(rid): int(end) for rid, end in (state.get('ends') or {}).items()}
            next_id = int(state.get('next_id') or 0)
            count = int(self.__broker.caller().reservationCount())

            def read_end(rid):
                time.sleep(self.__network_config.rpc_delay / 1000)
                return broker.reservation_end(self.__broker.caller().reservationOf(rid))

            for rid in range(next_id, count):
                ends[rid] = read_end(rid)
            live, ended = broker.template_pins_due(ends, time.time(), read_end)
            for rid in ended:
                ends.pop(rid, None)
            for rid in live:
                free_gb = HardwareInfoProvider.get_free_storage()
                if free_gb < config.esr_min_free_storage_gb:
                    self.logger.warning(
                        f"Free storage {free_gb}GB below ESR_MIN_FREE_STORAGE_GB; "
                        f"stopping reservation template replication for this round")
                    break
                try:
                    time.sleep(self.__network_config.rpc_delay / 1000)
                    cids = broker.template_cids(self.__broker.caller().templateOf(rid))
                except Exception as e:
                    self.logger.debug(f"reservation {rid}: templateOf not read ({e})")
                    continue
                for cid in cids:
                    if cid in kept:
                        continue
                    try:
                        if self.__repl_pin(cid, "reservation template"):
                            self.ipfs_cache.add(cid)
                            kept.add(cid)
                    except Exception as e:
                        self.logger.debug(f"Could not pin reservation {rid} template object {cid}: {e}")
            self.esr_progress.add('reservation_templates',
                                  {'next_id': count, 'ends': {str(rid): end for rid, end in ends.items()}})
            self.__repl_log_kept(kept, "reservation template")
            return kept
        except Exception as e:
            self.logger.warning(f"Reservation template replication skipped: {e}")
            return kept

    def __replicate_cas_session_registry(self):
        """Pin the body of every session registered in the SessionRegistry.

        CAS sessions are registered ON-CHAIN with their body on IPFS as
        CIDv1/raw/sha2-256 (the ESR blob recipe), so the CID is the content
        digest and pinning by CID is safe without refetching or rehashing --
        the same chain-anchored reasoning as the other replicators here. Any
        node holding the body keeps the session fetchable for every CAS
        validator, so session material distributes across operator nodes
        after a pipeline deployment instead of depending on the pin node.

        Incremental: scans SessionRegistered logs from where the last round
        stopped (first round reaches back cas_session_registry_scan_blocks).
        Never raises.
        """
        kept = set()
        if self.__cas_session_registry is None:
            return kept
        # Names whose LATEST body this round should ensure. Persisted, so a
        # name discovered once keeps being checked for new versions even when
        # no new event lands inside the current scan window.
        try:
            names_seen = set(self.esr_progress.get('cas_session_names') or [])
        except Exception:
            names_seen = set()
        try:
            head = self.__w3.eth.block_number
            start = self.__cas_sessreg_last_block
            if start <= 0:
                window = int(getattr(config, 'cas_session_registry_scan_blocks', 200000))
                start = max(0, head - window)
            if start > head:
                self.__cas_sessreg_last_block = head
                return kept
            topic0 = self.__w3.keccak(
                text="SessionRegistered(bytes32,string,uint32,address,uint8)").hex()
            if not topic0.startswith('0x'):
                topic0 = '0x' + topic0
            chunk = self.__network_config.logs_chunk_blocks
            frm = start
            while frm <= head:
                to = min(frm + chunk - 1, head)
                try:
                    logs = self.__w3.eth.get_logs({
                        'address': self.__cas_session_registry.address,
                        'topics': [topic0],
                        'fromBlock': frm, 'toBlock': to,
                    })
                except Exception as e:
                    self.logger.debug(
                        f"cas-session-registry logs {frm}-{to} failed ({e})")
                    break
                for lg in logs:
                    try:
                        session_hash = lg['topics'][1]
                        rec = self.__cas_session_registry.functions.record(
                            session_hash).call()
                        # (hash, creator, name, version, bodyCid, imageCid,
                        #  hashAlgo, registeredAt, exists)
                        if not rec[8]:
                            continue
                        # A name's events discover the name; the body pinned is
                        # its latest version's, so a superseded session body is
                        # never fetched.
                        names_seen.add(rec[2])
                    except Exception as e:
                        self.logger.debug(
                            f"cas-session-registry record failed ({e})")
                frm = to + 1
            self.__cas_sessreg_last_block = head + 1

            # Resolve and pin the LATEST body per known name.
            try:
                self.esr_progress.add('cas_session_names', list(names_seen))
            except Exception:
                pass
            for name in sorted(names_seen):
                try:
                    latest_hash = self.__cas_session_registry.functions.latest(
                        name).call()
                    if not latest_hash or set(latest_hash) == {0}:
                        continue
                    rec = self.__cas_session_registry.functions.record(
                        latest_hash).call()
                    if not rec[8] or not rec[4]:
                        continue
                    body_cid = rec[4]
                    if self.__repl_pin(body_cid, "CAS session body"):
                        if body_cid not in kept:
                            self.logger.info(
                                f"[cas-session-registry] pinned {name} "
                                f"v{rec[3]} (latest) body {body_cid}")
                        kept.add(body_cid)
                except Exception as e:
                    self.logger.debug(
                        f"cas-session-registry latest({name}) failed ({e})")
        except Exception as e:
            self.logger.debug(f"cas-session-registry replication failed ({e})")
        return kept

    def __replicate_registered_images(self):
        """Pin the images registered on this network's ECImageRegistryV2 that
        scone_image recognizes as enclave images the Ethernity CLOUD SDK
        builds.

        A publisher registers an image's hash before its certificate exists
        (`registerImage` / `registerTrustedZoneImage`, with the multiaddr of
        the IPFS node that holds the image), so the image tree and its compose
        are pinned here from that node, and nodes and
        publickey.ethernity.cloud fetch them from this mirror as well as from
        the publisher. The registration events are scanned from where the last
        round stopped (the first round reaches back image_registry_scan_blocks)
        and every image whose hash is a canonical CID is kept, with its compose
        hash from the registry's record (when canonical), the publisher's peer
        (when its peer id is a canonical base58 one) and the registry table it
        is in, in esr_progress 'registered_images'; a V1 registry emits neither
        event.

        Each round, a verdict (verified, refused, unverifiable) recorded under
        other bounds than __registered_image_limits() is dropped, an entry
        whose image or compose Kubo no longer holds is no longer counted as
        pinned, and the publisher peerings an earlier run of this agent left
        are removed. Then one entry is handled, on its own thread
        (__pin_registered_image): one without a verdict under the current
        bounds, whose next attempt is due, the fewest attempts first and then
        the earliest registered. A failed attempt is tried again after a delay
        that doubles from 10 minutes to 6 hours. Never raises.
        """
        try:
            images = self.esr_progress.get('registered_images') or {}
            head = self.__w3.eth.block_number
            start = self.__image_registry_last_block
            if start <= 0:
                window = int(getattr(config, 'image_registry_scan_blocks', 200000))
                start = max(0, head - window)
            chunk = self.__network_config.logs_chunk_blocks
            frm = start
            # Each log is decoded on its own: a registration whose strings do not decode (V2 takes any bytes) is
            # skipped, rather than failing every later scan of its block range.
            events = {
                bytes(Web3.keccak(text="ImageRegistered(string,string,string,address,string)")):
                    self.__image_registry_v2.events.ImageRegistered(),
                bytes(Web3.keccak(text="TrustedZoneImageRegistered(string,string,string,address,string)")):
                    self.__image_registry_v2.events.TrustedZoneImageRegistered(),
            }
            while frm <= head:
                to = min(frm + chunk - 1, head)
                try:
                    raw_logs = self.__w3.eth.get_logs({'address': self.__image_registry_v2.address, 'fromBlock': frm,
                                                       'toBlock': to, 'topics': [list(events)]})
                except Exception as e:
                    self.logger.debug(f"image-registry logs {frm}-{to} failed ({e})")
                    break
                for raw in raw_logs:
                    try:
                        lg = events[bytes(raw['topics'][0])].process_log(raw)
                    except Exception as e:
                        self.logger.info(f"[image-registry] a registration in block {raw.get('blockNumber')} "
                                         f"does not decode ({str(e)[:120]}); skipped")
                        continue
                    args = lg['args']
                    ipfs_hash = str(args['ipfsHash'])
                    if ipfs_hash in images:
                        continue
                    if not canonical_cid(ipfs_hash):
                        self.logger.info(f"[image-registry] a registration names {ipfs_hash[:80]!r}, "
                                         f"not a canonical CID; skipped")
                        continue
                    table = 'trustedZoneImageDetails' if lg['event'] == 'TrustedZoneImageRegistered' else 'imageDetails'
                    try:
                        record = getattr(self.__image_registry_v2.functions, table)(ipfs_hash).call()
                    except Exception as e:
                        self.logger.debug(f"image-registry {table}({ipfs_hash}) failed ({e})")
                        continue
                    compose = str(record[9])
                    peer = str(args['ipfsPeer']).strip()
                    # Names and peers are whatever the registrant wrote: kept short in the record and the log. A peer
                    # id is taken only in its canonical base58 form, the form Kubo lists in swarm/peering/ls.
                    entry = {
                        'name': str(args['imageName'])[:128], 'version': str(args['version'])[:64],
                        'kind': 'trustedzone' if lg['event'] == 'TrustedZoneImageRegistered' else 'securelock',
                        'compose': compose if canonical_cid(compose) else '',
                        'peer': peer if len(peer) <= 256 and PEER_MULTIADDR.fullmatch(peer) else '',
                        'pinned': False, 'attempts': 0, 'next_at': 0,
                    }
                    images[ipfs_hash] = entry
                    self.logger.info(
                        f"[image-registry] {entry['name']!r} {entry['version']!r} registered as {ipfs_hash} "
                        f"(compose {entry['compose'] or 'none'}, peer {entry['peer'] or 'none'})")
                frm = to + 1
            self.__image_registry_last_block = frm

            if self.__image_pin_thread is not None and self.__image_pin_thread.is_alive():
                self.esr_progress.add('registered_images', images)
                return
            self.__remove_leftover_peerings()
            limits = self.__registered_image_limits()
            try:
                pins = self.storage.recursive_pins()
            except Exception as e:
                self.logger.debug(f"image-registry pin/ls failed ({e})")
                pins = None
            for ipfs_hash, entry in images.items():
                for verdict in ('verified', 'refused', 'unverifiable'):
                    if entry.get(f'{verdict}_under') not in (None, limits):
                        entry.pop(verdict, None)
                        entry.pop(f'{verdict}_under', None)
                        entry['attempts'] = 0
                        entry['next_at'] = 0
                # An entry whose hash or compose is not a canonical CID, or whose peer is not in canonical form:
                # the hash is refused here, under the current bounds, the compose and peer dropped.
                if not canonical_cid(ipfs_hash) and not entry.get('refused_under'):
                    entry.update(refused="its hash is not a canonical CID", refused_under=limits, pinned=False)
                if entry.get('compose') and not canonical_cid(entry['compose']):
                    entry['compose'] = ''
                if not (len(entry.get('peer') or '') <= 256 and PEER_MULTIADDR.fullmatch(entry.get('peer') or '')):
                    entry['peer'] = ''
                held = {ipfs_hash, entry['compose']} - {''}
                if pins is not None and entry['pinned'] and not held <= pins:
                    entry['pinned'] = False
            self.esr_progress.add('registered_images', images)
            chosen = next_registered_image(images, time.time())
            if chosen is None:
                return
            self.__image_pin_thread = threading.Thread(
                target=self.__pin_registered_image, args=(chosen,),
                name=f"image-pin-{self.__network_config.name}", daemon=True)
            self.__image_pin_thread.start()
        except Exception as e:
            self.logger.debug(f"image-registry replication failed ({e})")

    def __pin_registered_image(self, ipfs_hash):
        """One attempt at a registered image (__registered_image_attempt),
        when no other network of this process runs one; otherwise nothing this
        round. Never raises."""
        if not _registered_image_lock.acquire(blocking=False):
            return
        try:
            self.__registered_image_attempt(ipfs_hash)
            self.__collect_garbage_if_due()
        except Exception as e:
            self.logger.warning(f"[image-registry] {ipfs_hash}: {str(e)[:300]}")
        finally:
            _registered_image_lock.release()

    def __registered_image_attempt(self, ipfs_hash):
        """Reach a verdict on a registered image and keep it accordingly.

        An entry Kubo holds pinned without a verdict under the current bounds
        is judged in place. Any other is judged first by the sizes its tree
        and compose declare, then -- when the disk keeps esr_min_free_storage_gb
        free with the tree in, otherwise it waits 10 minutes without an
        attempt counted -- fetched and judged by scone_image (a verdict reached
        before under the same bounds is not reached again), and pinned with
        its compose, image first, while the disk keeps that floor and the
        repository grows less than twice what the tree declares, plus 2 GiB.
        The publisher's node is connected while the attempt runs
        (__peer_publisher); a named publisher that cannot be reached leaves
        the fetch to a provider that takes a connection
        (Storage.reachable_provider), and without one the attempt is counted
        and the image tried later, nothing fetched: a fetch of a tree nobody
        serves would otherwise run to its bounds. A refusal, and a layer scone_image cannot read
        (CannotVerify), are recorded under the current bounds; any other
        failure is tried again later (__retry_registered_image_later). The
        CIDs this path pinned are recorded with the entry (pinned_cids). What
        a refused, unreadable or unjudged fetch leaves unpinned is due for the
        mirror's collector."""
        images = self.esr_progress.get('registered_images') or {}
        entry = images.get(ipfs_hash)
        if entry is None:
            return
        limits = self.__registered_image_limits()
        if entry['pinned']:
            try:
                refusal = self.__registered_image_refusal(ipfs_hash, entry)
                if refusal is not None:
                    if self.__refuse_registered_image(ipfs_hash, entry, refusal):
                        _registered_image_gc['due'] = True
                    return
            except scone_image.CannotVerify as e:
                self.__record_registered_image(ipfs_hash, unverifiable=str(e)[:200], unverifiable_under=limits)
                return
            except Exception as e:
                self.__retry_registered_image_later(ipfs_hash, entry, e)
                return
            self.__record_registered_image(ipfs_hash, verified_under=limits, attempts=0, next_at=0)
            self.logger.info(f"[image-registry] kept {entry['name']!r} {entry['version']!r} ({ipfs_hash}): "
                             f"an enclave image the SDK builds")
            return
        floor = config.esr_min_free_storage_gb
        free_gb = HardwareInfoProvider.get_free_storage()
        if free_gb < floor:
            _registered_image_gc['due'] = True
            self.logger.info(f"[image-registry] {ipfs_hash}: {free_gb}GB free, under {floor}GB; not fetched")
            return
        judged = entry.get('verified_under') == limits
        peer_id, connected = self.__peer_publisher(entry['peer']) if entry['peer'] else (None, True)
        try:
            if not connected and not self.storage.reachable_provider(ipfs_hash):
                self.__retry_registered_image_later(
                    ipfs_hash, entry,
                    Exception(f"no source: its publisher {entry['peer']} is not reachable and no provider "
                              f"of the tree takes a connection"))
                return
            declared = self.storage.ipfs_cumulative_size(ipfs_hash)
            refusal = self.__registered_image_size_refusal(entry, declared)
            if refusal is not None:
                self.__refuse_registered_image(ipfs_hash, entry, refusal)
                return
            if free_gb - declared / 1024 ** 3 < floor:
                self.__record_registered_image(ipfs_hash, next_at=time.time() + 600)
                self.logger.info(f"[image-registry] {ipfs_hash}: {free_gb}GB free, under {floor}GB once its "
                                 f"{declared} bytes are in; not fetched for 10 minutes")
                return
            if not judged:
                refusal = self.__registered_image_content_refusal(ipfs_hash, entry)
                if refusal is not None:
                    _registered_image_gc['due'] = True
                    self.__refuse_registered_image(ipfs_hash, entry, refusal)
                    return
                judged = True
            self.__pin_registered_cids(ipfs_hash, entry, declared)
            self.__record_registered_image(ipfs_hash, pinned=True, verified_under=limits, attempts=0, next_at=0)
            self.storage.provide(ipfs_hash)
            if entry['compose']:
                self.storage.provide(entry['compose'])
            self.logger.info(f"[image-registry] pinned {entry['name']!r} {entry['version']!r} ({ipfs_hash})"
                             f"{' and its compose' if entry['compose'] else ''}: an enclave image the SDK builds")
        except scone_image.CannotVerify as e:
            _registered_image_gc['due'] = True
            self.__record_registered_image(ipfs_hash, unverifiable=str(e)[:200], unverifiable_under=limits)
            self.logger.info(f"[image-registry] {ipfs_hash} cannot be read by this agent ({str(e)[:200]})")
        except Exception as e:
            if not judged:
                _registered_image_gc['due'] = True
            self.__retry_registered_image_later(ipfs_hash, entry, e)
        finally:
            if peer_id:
                self.__unpeer_publisher(peer_id)

    def __pin_registered_cids(self, ipfs_hash, entry, declared):
        """Pin the image, then its compose, under a watch that ends the pin
        when the disk falls under esr_min_free_storage_gb, the repository
        grows past twice what the tree declares, plus 2 GiB, or no block has
        arrived for registered_image_pin_stall_seconds (a source that holds
        the root block alone, or left). Each CID this pins that Kubo did not
        hold before is added to the entry's pinned_cids as soon as it is
        pinned."""
        floor = config.esr_min_free_storage_gb
        before = self.storage.recursive_pins()
        # Read up to three times before the attempt fails, as the watch
        # below goes on through two failed reads in a row.
        start = self.storage.repo_size(attempts=3)
        limit = 2 * declared + 2 * 1024 ** 3

        def watch():
            if HardwareInfoProvider.get_free_storage() < floor:
                return f"the disk fell under {floor}GB free"
            grown = self.storage.repo_size() - start
            if grown > limit:
                return f"the pin grew the repository by {grown} bytes, for a tree that declares {declared}"
            return None

        timeout = int(getattr(config, 'registered_image_pin_timeout_seconds', 3600))
        stall = int(getattr(config, 'registered_image_pin_stall_seconds', 300))
        for cid, seconds in ((ipfs_hash, timeout), (entry['compose'], 120)):
            if not cid:
                continue
            self.storage.pin_add_watched(cid, seconds, watch, stall=stall)
            if cid not in before:
                held = (self.esr_progress.get('registered_images') or {}).get(ipfs_hash, {}).get('pinned_cids') or []
                self.__record_registered_image(ipfs_hash, pinned_cids=sorted(set(held) | {cid}))

    def __retry_registered_image_later(self, ipfs_hash, entry, error):
        """Count a failed attempt and set the next one after a delay that
        doubles from 10 minutes to 6 hours."""
        attempts = entry.get('attempts', 0) + 1
        delay = min(600 * 2 ** (attempts - 1), 6 * 3600)
        self.__record_registered_image(ipfs_hash, attempts=attempts, next_at=time.time() + delay)
        self.logger.warning(f"[image-registry] {ipfs_hash} not judged or pinned ({str(error)[:300]}); "
                            f"tried again in {delay}s")

    def __registered_image_refusal(self, ipfs_hash, entry):
        """Why this registered image is not kept on this node, or None: by the
        sizes it declares (__registered_image_size_refusal), then by its
        content (__registered_image_content_refusal). Raises when the image
        cannot be read now, or not by this agent (scone_image.CannotVerify),
        neither being a refusal."""
        refusal = self.__registered_image_size_refusal(entry, self.storage.ipfs_cumulative_size(ipfs_hash))
        return refusal if refusal is not None else self.__registered_image_content_refusal(ipfs_hash, entry)

    def __registered_image_size_refusal(self, entry, declared):
        """Why the sizes this registered image declares keep it off this node,
        or None: its tree must declare at most registered_image_max_bytes and
        its compose at most registered_compose_max_bytes."""
        if declared > config.registered_image_max_bytes:
            return f"its tree declares {declared} bytes, over the {config.registered_image_max_bytes}-byte limit"
        if entry['compose']:
            compose = self.storage.ipfs_cumulative_size(entry['compose'])
            if compose > config.registered_compose_max_bytes:
                return f"its compose declares {compose} bytes, over the {config.registered_compose_max_bytes}-byte limit"
        return None

    def __registered_image_content_refusal(self, ipfs_hash, entry):
        """Why scone_image does not find, within
        registered_image_verify_timeout_seconds, the enclave the Ethernity
        CLOUD SDK builds for the registry table the image was registered in
        (either table for an entry recorded without one), or None."""
        roles = [entry['kind']] if entry.get('kind') in scone_image.ROLES else list(scone_image.ROLES)
        reasons = []
        for role in roles:
            try:
                scone_image.verify(self.storage.open_ipfs_path, ipfs_hash, role,
                                   config.registered_image_scan_max_bytes,
                                   config.registered_image_inflate_max_bytes,
                                   config.registered_image_verify_timeout_seconds)
                return None
            except scone_image.NotAnEnclaveImage as e:
                reasons.append(str(e))
        return "; ".join(reasons)

    def __registered_image_limits(self):
        """The bounds a registered image is judged under. A verdict recorded
        under others is reached again."""
        return (f"v{scone_image.VERSION}/{config.registered_image_max_bytes}/{config.registered_compose_max_bytes}/"
                f"{config.registered_image_scan_max_bytes}/{config.registered_image_inflate_max_bytes}")

    def __record_registered_image(self, ipfs_hash, **fields):
        images = self.esr_progress.get('registered_images') or {}
        if ipfs_hash in images:
            images[ipfs_hash].update(fields)
            self.esr_progress.add('registered_images', images)

    def __refuse_registered_image(self, ipfs_hash, entry, refusal):
        """Unpin the CIDs this path pinned for the entry (pinned_cids), and
        record the refusal under the current bounds, keeping only what a later
        round reads. A CID another entry of this network that is not refused
        uses as its image or compose stays pinned, and is added to that
        entry's pinned_cids. An entry without pinned_cids keeps its pins: they
        cannot be told from another use of the same CIDs on this node.
        Returns whether anything was unpinned;
        raises when an unpin does not take, before the refusal is recorded."""
        refusal = str(refusal)[:200]
        images = self.esr_progress.get('registered_images') or {}
        users = {}
        for h, e in images.items():
            if h != ipfs_hash and not e.get('refused_under'):
                for cid in (h, e.get('compose')):
                    if cid:
                        users.setdefault(cid, h)
        unpinned = False
        for cid in entry.get('pinned_cids') or []:
            if cid in users:
                user = images[users[cid]]
                user['pinned_cids'] = sorted(set(user.get('pinned_cids') or []) | {cid})
            else:
                self.storage.unpin(cid)
                unpinned = True
        if ipfs_hash in images:
            images[ipfs_hash] = {
                'name': entry['name'][:40], 'version': entry['version'][:16], 'kind': entry.get('kind'),
                'compose': entry['compose'], 'peer': entry['peer'], 'pinned': False, 'attempts': 0, 'next_at': 0,
                'refused': refusal, 'refused_under': self.__registered_image_limits(),
            }
        self.esr_progress.add('registered_images', images)
        self.logger.warning(f"[image-registry] refused {entry['name']!r} {entry['version']!r} ({ipfs_hash}): "
                            f"{refusal!r}")
        return unpinned

    def __peer_publisher(self, multiaddr):
        """Connect to the publisher's IPFS node and keep it in the peering list
        while the attempt runs. Returns (peer id, True) when this attempt added
        the peering, which is recorded in esr_progress
        'registered_image_peerings' first and removed after
        (__unpeer_publisher); (None, True) when the peer was in the list
        already (Ethernity's IPFS node, a validator); (None, False) when it is
        unreachable. The dial is tried PUBLISHER_DIALS times, PUBLISHER_DIAL_WAIT
        seconds apart: a publisher behind NAT, registered as a bare
        `/p2p/<id>`, is reached only over a connection its own node keeps to
        this one, and that connection comes and goes in the minutes after a
        registration."""
        error = None
        for attempt in range(PUBLISHER_DIALS):
            if attempt:
                time.sleep(PUBLISHER_DIAL_WAIT)
            try:
                self.storage.connect_peer(multiaddr)
                error = None
                break
            except Exception as e:
                error = e
        if error is not None:
            self.logger.info(f"[image-registry] publisher {multiaddr} not reachable in {PUBLISHER_DIALS} dials "
                             f"({str(error)[:200]})")
            return None, False
        try:
            peer_id = multiaddr.rsplit('/p2p/', 1)[1]
            if peer_id in self.storage.peering_ids():
                return None, True
            added = set(self.esr_progress.get('registered_image_peerings') or []) | {peer_id}
            self.esr_progress.add('registered_image_peerings', sorted(added))
            return self.storage.peering_add(multiaddr), True
        except Exception as e:
            self.logger.info(f"[image-registry] publisher {multiaddr} connected but not peered ({str(e)[:200]})")
            return None, True

    def __unpeer_publisher(self, peer_id):
        """Remove a publisher peering __peer_publisher added, and its record."""
        self.storage.peering_rm(peer_id)
        added = set(self.esr_progress.get('registered_image_peerings') or []) - {peer_id}
        self.esr_progress.add('registered_image_peerings', sorted(added))

    def __remove_leftover_peerings(self):
        """Remove the publisher peerings recorded in esr_progress
        'registered_image_peerings' that no attempt of this run added: an
        earlier run of this agent stopped while they were in place. Runs once
        per replication handle."""
        if self.__peerings_checked:
            return
        self.__peerings_checked = True
        for peer_id in self.esr_progress.get('registered_image_peerings') or []:
            self.__unpeer_publisher(peer_id)

    def __collect_garbage_if_due(self):
        """On a replication-only agent, which runs no hourly cleanup, collect
        what refused, unreadable and failed attempts fetched, and what the
        disk floor stopped: at most once an hour in the process, under
        _registered_image_lock, so no registered-image pin holds Kubo's pin
        lock while the collector waits for it."""
        if (not config.replication_only or not _registered_image_gc['due']
                or time.time() - _registered_image_gc['at'] < 3600):
            return
        _registered_image_gc.update(at=time.time(), due=False)
        try:
            self.storage.repo_gc_streamed()
        except Exception as e:
            self.logger.warning(f"[image-registry] garbage collection failed ({str(e)[:200]})")

    def intake_backend(self):
        """What the payload intake needs from this network's handle: the PoX
        contract, the Kubo client and the network logger."""
        return self.__etny, self.storage, self.logger

    def run_esr_replication_loop(self):
        """Replication loop for THIS network, paired with its processing thread.

        Mirrors this network's on-chain results and ESR state hashes into the
        node's IPFS, using this network's own contracts/RPC. Runs on its own
        cadence (esr_replication_interval_seconds, default 300s) and covers BOTH
        registries: ESR StateCommitted current-version CIDs and protocol-contract
        order result CIDs, refreshing their cache timestamps so the retention
        sweep never ages out live content.

        Best-effort: any error is logged and the loop waits for the next tick.
        It runs for the life of the process: the daily restart of the
        order-processing threads (stop_event) does not stop it, and
        start_esr_replication_for_network starts it once per network.
        """
        interval = float(getattr(config, 'esr_replication_interval_seconds', 300))
        while True:
            try:
                self.__reset_giveups_on_validator_change()
                if self.__esr is not None:
                    self.__replicate_esr_state()
                self.__replicate_protocol_results()
                self.__replicate_do_request_inputs()
                self.__replicate_session_rows()
                self.__replicate_reservation_templates()
                self.__replicate_cas_session_registry()
                self.__replicate_registered_images()
                # A replication-only process has no order loop, so its peering
                # upkeep and re-announcing run from here; the throttle inside
                # keeps this to once per IPFS_PEER_SYNC_SECONDS.
                self.__maybe_sync_ipfs_peers()
            except Exception as e:
                self.logger.warning(f"[esr-replication] round failed: {e}")
            time.sleep(interval)

    def __maybe_clear_ipfs_cache(self):
        """Run the pin cleanup at most once per IPFS_CLEANUP_INTERVAL_MINUTES.
        Called from the order-processing loop beside the heartbeat; a call
        within the interval costs one timestamp comparison. Never raises:
        reclaiming disk does not interrupt order processing.
        """
        try:
            interval = float(getattr(config, 'ipfs_cleanup_interval_minutes_default', 60)) * 60
            if interval <= 0:
                return
            last = getattr(self, '_EtnyPoXNode__last_ipfs_cleanup_at', 0) or 0
            if (time.time() - last) < interval:
                return
            self.__clear_ipfs_cache()
        except Exception as e:
            self.logger.warning(f"Periodic IPFS cleanup skipped: {e}")
            self.__last_ipfs_cleanup_at = time.time()

    def __maybe_sync_ipfs_peers(self):
        """Keep Kubo peered with the configured IPFS_SWARM peers and every
        active validator's IPFS node (Storage.sync_chain_peers) and re-announce
        the blocks pinned in the last hour, at most once per
        IPFS_PEER_SYNC_SECONDS. The validators' multiaddrs come from the
        ValidatorIpfsEndpoints contract of this network; a network without one
        peers with the configured IPFS_SWARM peers only. A chain read that
        fails leaves the previous peer set in place.

        Never raises: peering upkeep must not be able to interrupt order
        processing.
        """
        try:
            interval = int(getattr(config, 'ipfs_peer_sync_seconds', 300))
            if interval <= 0:
                return
            last = getattr(self, '_EtnyPoXNode__last_ipfs_peer_sync_at', 0) or 0
            if (time.time() - last) < interval:
                return
            self.__last_ipfs_peer_sync_at = time.time()
            # Re-announcing is scheduled on the announce worker and does not
            # depend on the chain read below.
            self.storage.reprovide_recent()
            net = (self.__network_config.name or "").upper()
            registry = (config.validator_registry_addresses.get(net) or "").strip()
            endpoints = (config.ipfs_endpoints_addresses.get(net) or "").strip()
            addrs = []
            if registry and endpoints:
                import cas_resolver
                addrs = cas_resolver.validator_ipfs_multiaddrs(
                    self.__w3, registry, endpoints, self.logger)
            self.storage.sync_chain_peers(addrs)
        except Exception as e:
            self.logger.warning(f"IPFS peer sync skipped: {e}")

    def __clear_ipfs_cache(self):
        logger = self.logger

        logger.info(f"Cleaning up ipfs cache")

        # Before any retention work: retry results whose pin never landed.
        # Ahead of the retention early-return below, because a queued pin must
        # still drain when age-based cleanup is switched off.
        try:
            drained = self.storage.drain_pending_pins()
            if drained:
                logger.info(f"Pinned {drained} previously queued result(s)")
        except Exception as e:
            logger.warning(f"Pending-pin drain failed: {e}")

        # Retention is configurable (IPFS_PIN_RETENTION_DAYS, default 7 days).
        # 0 disables age-based cleanup entirely.
        retention_seconds = float(getattr(config, 'ipfs_pin_retention_days_default', 7)) * 24 * 60 * 60
        if retention_seconds <= 0:
            logger.info("IPFS pin retention is disabled (IPFS_PIN_RETENTION_DAYS=0); skipping cleanup")
            self.__last_ipfs_cleanup_at = time.time()
            return

        current_time = time.time()

        keep_hashes = []
        # The image trees of the latest trustedzones, kept whatever their age
        # (__remove_stale_image_trees).
        keep_trees = set()

        for image in self.__trustedzones:
            # Five attempts at the registry; a round that cannot read it is
            # skipped, so a transient RPC failure unpins nothing in use.
            for _attempt in range(5):
                try:
                    found = self.__latest_trustedzone_image(image)
                    if found is None:
                        logger.info(f"{image} is not in the image registry; nothing of it to keep")
                    else:
                        keep_hashes.extend(found)
                        keep_trees.add(found[0])
                    break
                except Exception:
                    continue
            else:
                logger.warning(
                    f"Could not resolve the current image hashes for {image}; skipping this cleanup "
                    f"round so a transient RPC failure cannot unpin an image that is still in use."
                )
                self.__last_ipfs_cleanup_at = time.time()
                return

        # Replicate current ESR state and protect it from expiry. Only the CIDs
        # that are STILL the current version for some enclave/key are kept --
        # superseded versions age out like anything else, so a dApp never loses
        # live state while stale revisions are still reclaimed.
        try:
            keep_hashes.extend(self.__replicate_esr_state())
        except Exception as e:
            logger.warning(f"ESR replication skipped during cleanup: {e}")

        # A registered image this node keeps as one the SDK builds stays pinned for the registered-image replication,
        # which shares this esr_progress.
        for ipfs_hash, entry in (self.esr_progress.get('registered_images') or {}).items():
            if entry.get('verified_under'):
                keep_hashes.extend(c for c in (ipfs_hash, entry.get('compose')) if c)

        self.__remove_stale_image_trees(keep_trees)

        retention_hours = retention_seconds / 3600
        removed = 0
        for hash in list(self.ipfs_cache.get_values):
          if not self.__looks_like_cid(hash):
            # The cache names pins, and pin/rm rejects anything that is not a
            # CID, so an entry that is not one is dropped from the cache.
            logger.warning(f"Dropping {hash!r} from the pin cache: not a CID")
            self.ipfs_cache.rem(hash)
            continue
          if hash not in keep_hashes:
            timestamp = self.ipfs_cache.get_timestamp(hash)
            if timestamp:
                age = current_time - timestamp
                if age > retention_seconds:
                    logger.debug(f"Deleting {hash} (Age: {age / 3600:.2f} hours)")
                    try:
                        self.storage.pin_rm(hash)
                        self.storage.rm(hash)
                        removed += 1
                        logger.debug(f"Successfully deleted {hash}")
                    except Exception as e:
                        logger.debug(f"Failed to delete {hash}: {e}")
                else:
                    logger.debug(f"Hash {hash} is within the {retention_hours:.0f}h retention (Age: {age / 3600:.2f} hours). Keeping pin.")
            else:
                logger.warning(f"No timestamp found for {hash}. Unable to determine age. Skipping deletion.")
          else:
            # A hash to keep (a current trustedzone image) is pinned if it is
            # not, and its cache entry refreshed so it does not age out.
            self.storage.pin_add(hash)
            self.ipfs_cache.add(hash)

        if removed:
            logger.info(f"IPFS cleanup removed {removed} expired pin(s) (retention {retention_hours:.0f}h)")

        # Unpinning removes pins only; the blocks are reclaimed by Kubo's
        # garbage collection, run here as part of the same throttled pass
        # (IPFS_PERIODIC_GC=0 disables it). A datastore that passes StorageMax
        # without it makes Kubo collect at every add, which drops pins in
        # flight. A GC failure does not disturb order processing.
        if str(os.environ.get('IPFS_PERIODIC_GC', '1')).strip() not in ('0', 'false', 'False'):
            try:
                logger.info("Running periodic IPFS garbage collection to reclaim unpinned data")
                collect_garbage(self.storage, logger)
            except Exception as gc_err:
                logger.warning(f"Periodic IPFS garbage collection skipped: {gc_err}")

        self.__last_ipfs_cleanup_at = time.time()

    def __remove_stale_image_trees(self, keep):
        """Remove the enclave image trees under this network's directory
        (utils.image_trees) that are not the latest trustedzone of a
        configured name (`keep`) and that no download or order on this node
        reused for IMAGE_TREE_RETENTION_DAYS (the directory's mtime, which
        Storage.download sets; a tree that predates this process counts as
        used at its start, PROCESS_START). Runs from __clear_ipfs_cache on the
        thread that processes this network's orders and tests, so no tree of
        this network is mounted while it runs; a replication-only handle never
        calls it, and the registered images it pins live in Kubo alone.
        Removes directories, never pins or pin-cache entries: a removed tree
        whose hash stays pinned is extracted again from the local Kubo by the
        next download. A tree is renamed before it is removed (utils.
        remove_tree), so a removal that fails part-way leaves no tree under
        its CID for a download to reuse; the leftovers are removed on the next
        pass. Never raises."""
        retention_seconds = float(getattr(config, 'image_tree_retention_days_default', 2)) * 24 * 60 * 60
        if retention_seconds <= 0:
            return
        base_path = str(self.cache_config.base_path)
        try:
            for leftover in removal_leftovers(base_path):
                shutil.rmtree(leftover, ignore_errors=True)
            trees = image_trees(base_path)
            stale = stale_image_trees(trees, keep, time.time(), retention_seconds, since=PROCESS_START)
        except Exception as e:
            self.logger.warning(f"Image tree cleanup skipped: {e}")
            return
        removed = freed = 0
        for cid in stale:
            path = os.path.join(base_path, cid)
            age_days = (time.time() - max(trees[cid], PROCESS_START)) / 86400
            try:
                size = directory_size(path)
                remove_tree(path)
            except Exception as e:
                self.logger.warning(f"Could not remove the image tree {cid}: {e}")
                continue
            removed += 1
            freed += size
            self.logger.info(f"Removed the image tree {cid}: {size / 1024 ** 3:.1f} GB, last used {age_days:.1f} days ago")
        if removed:
            self.logger.info(f"Image tree cleanup removed {removed} tree(s), {freed / 1024 ** 3:.1f} GB; "
                             f"{len(trees) - removed} kept, {len(keep & set(trees))} of them the latest trustedzones")

    def generate_process_order_data(self, write=False):

        if not os.path.exists(self.cache_config.process_orders_cache_filepath) or write == True:
            self.process_order_data = {"process_order_retry_counter": 0,
                                       "order_id": self.__order_id,
                                       "uuid": self.__uuid}

            json_object = json.dumps(self.process_order_data, indent=4)

            with open(self.cache_config.process_orders_cache_filepath, "w") as outfile:
                outfile.write(json_object)

        else:
            with open(self.cache_config.process_orders_cache_filepath, 'r') as openfile:
                self.process_order_data = json.load(openfile)

    def parse_arguments(self, arguments, parser):
        parser, unknown_args = parser.parse_known_args()
        for args_type, args in arguments.items():
            for arg in args:
                setattr(self, "_" + self.__class__.__name__ + "__" + arg, args_type(getattr(parser, arg)))

    def cache_dp_requests(self):
        logger = self.logger

        if not stop_event.is_set():
            try:
                time.sleep(self.__network_config.rpc_delay/1000)
                my_dp_requests = self.__etny.functions._getMyDPRequests().call({'from': self.__address})
                cached_ids = self.dpreq_cache.get_values
                req_to_process = sorted(set(my_dp_requests) - set(cached_ids))
       
                total_requests = len(req_to_process)
                threshold = 0

                for idx, req_id in enumerate(req_to_process, start=1):

                    self.__call_heart_beat()

                    if stop_event.is_set():
                        break

                    percent_complete = (idx * 100) // total_requests
                
                    if percent_complete >= threshold and total_requests > 1:
                        logger.info(f"Building DP requests cache [STAGE 1]: {percent_complete}% ({idx} / {total_requests})")
                        threshold += 10  # Increment to the next threshold
                  
                    logger.debug(f"Cleaning up DP request {req_id}")
                    time.sleep(self.__network_config.rpc_delay/1000)
                    req_uuid = self.__etny.caller()._getDPRequestMetadata(req_id)[1]
                    if req_uuid != self.__uuid:
                        logger.debug(f"Skipping DP request {req_id}, not mine")
                        self.__dprequest = req_id
                        order_details = self._getOrder()
                        self.dpreq_cache.add(req_id)
                        continue
                    time.sleep(self.__network_config.rpc_delay/1000)
                    req = DPRequest(self.__etny.caller()._getDPRequest(req_id))
                    if req.status == RequestStatus.CANCELED:
                        self.__dprequest = req_id
                        order_details = self._getOrder()
                        self.dpreq_cache.add(req_id)
                    elif req.status == RequestStatus.BOOKED:
                        logger.debug(f"DP Request {req_id} already assigned to order")
                        self.__dprequest = req_id
                        order_details = self._getOrder()
                        [order_id, order] = order_details
                        if order.status == OrderStatus.CLOSED:
                            logger.debug(f"DP request {self.__dprequest} completed successfully!")
                            self.dpreq_cache.add(self.__dprequest)
                        if order.status == OrderStatus.OPEN:
                            logger.debug("Order was never approved, skipping")

                if total_requests > 1 and not stop_event.is_set():
                    logger.info(f"Building DP requests cache [STAGE 1]: 100%")
                    logger.info(f"Finished building DP requests cache [STAGE 1]")
                        
            except Exception as e:
                logger.info(f'error = {e}, type = {type(e)}')

    def resume_pending_dp_requests(self):
        logger = self.logger

        if not stop_event.is_set():
            try:
                time.sleep(self.__network_config.rpc_delay/1000)
                my_dp_requests = self.__etny.functions._getMyDPRequests().call({'from': self.__address})
                cached_ids = self.dpreq_cache.get_values
                req_to_process = sorted(set(my_dp_requests) - set(cached_ids))

                total_requests = len(req_to_process)
                threshold = 0

                for idx, req_id in enumerate(req_to_process, start=1):

                    balance = self.__w3.eth.get_balance(self.__address)

                    if balance < int(self.__network_config.minimum_gas_at_start):
                        logger.error("Not enough gas to run on this network, exiting")
                        break

                    if stop_event.is_set():
                        break

                    percent_complete = (idx * 100) // total_requests

                    if percent_complete >= threshold and total_requests > 1:
                        logger.info(f"Building DP requests cache [STAGE 2]: {percent_complete}% ({idx} / {total_requests})")
                        threshold += 10  # Increment to the next threshold

                    time.sleep(self.__network_config.rpc_delay/1000)
                    req = DPRequest(self.__etny.caller()._getDPRequest(req_id))
                    if req.status == RequestStatus.BOOKED:
                        logger.debug(f"DP Request {req_id} already assigned to order")
                        self.__dprequest = req_id
                        self.process_dp_request()

                if total_requests > 1 and not stop_event.is_set():
                    logger.info(f"Building DP requests cache [STAGE 2]: 100%")
                    logger.info(f"Finished building DP requests cache [STAGE 2]")


            except Exception as e:
                logger.info(f'error = {e}, type = {type(e)}')

    def resume_available_dp_requests(self):
        logger = self.logger

        if not stop_event.is_set():
            try:
                time.sleep(self.__network_config.rpc_delay/1000)
                my_dp_requests = self.__etny.functions._getMyDPRequests().call({'from': self.__address})
                cached_ids = self.dpreq_cache.get_values
                req_to_process = sorted(set(my_dp_requests) - set(cached_ids))


                for idx, req_id in enumerate(req_to_process, start=1):
                    if stop_event.is_set():
                        break

                    time.sleep(self.__network_config.rpc_delay/1000)
                    req = DPRequest(self.__etny.caller()._getDPRequest(req_id))
                    if req.status == RequestStatus.AVAILABLE:
                        if self.__pox_is_20:
                            # The request's terms (utils.resume_admits): one
                            # added through a legacy call has none and is
                            # replaced; one about to expire is refreshed first.
                            terms = dp_terms(self.__etny.caller().dpTerms(req_id))
                            action = resume_admits(terms, time.time())
                            if action == 'cancel':
                                logger.info(f"DP Request {req_id} has no terms on the 2.0 contract; cancelled, a new one follows")
                                self.cancel_dp_request(req_id)
                                self.dpreq_cache.add(req_id)
                                continue
                            if action == 'refresh':
                                self.__refresh_dp_request(req_id, terms)
                        logger.info(f"DP Request {req_id} resumed. Unlocking the value of decentralization. ")
                        self.__adopt_dp_request(req_id, None)
                        self.process_dp_request()
                    else:
                        logger.debug(f"DP Request {req_id} should be in cache already with status {req.status}")

            except Exception as e:
                logger.info(f'error = {e}, type = {type(e)}')



    def _limited_arg(self, item, allowed_max=255):
        return allowed_max if item > allowed_max else item

    def __advertised_record(self):
        """(image, record) of the capability record this node's DP request
        carries (capability.RecordStore.advertised: the newest among the
        runnable trustedzones' admitted records), None without one and on a
        legacy contract, whose requests carry no capability keys."""
        if not self.__pox_is_20:
            return None
        return self.__record_store.advertised(self.__runnable_trustedzones(), time.time())

    def __advertised_bench(self, record):
        """The bench record this node's DP request carries beside the
        trustedzone record `record` (MATCHING-SYNC-PLAN.md B04; OD1 A): on a
        network whose pricing names a PoxMatching, the stored bench record
        (bench_record.BenchStore) younger than CU_TTL_SECONDS whose share and
        floor checks pass beside `record`'s GFLOPS (bench_record.share_holds);
        None otherwise, and always without `record` (a request never carries
        the bench record alone). A want of one on such a network is logged
        once until one is carried."""
        if not self.__matching_network or record is None:
            return None
        bench = self.__bench_store.record(time.time())
        if bench is not None and not bench_record.share_holds(bench, record['gflops']):
            bench = None
        if bench is None and not self.__no_bench_logged:
            self.__no_bench_logged = True
            self.logger.warning("The DP request carries no bench record: none is held, or the held one proves "
                                "nothing beside the trustedzone record; the offer states no enclave memory and no "
                                "EPC until the probe admits one")
        elif bench is not None:
            self.__no_bench_logged = False
        return bench

    def __unsafe_readings(self, record):
        """Whether the offer states the node's own readings as its enclave
        memory and EPC (MATCHING-SYNC-PLAN.md D05; OD9 (iii) A): a request
        without a trustedzone record whose trustedzones= list names only
        -unsafe trustedzones, which the validators pass over and judge on no
        reason of 10 to 12 (pox-smart-contract-litvm 2f600f6
        spec/metadata-keys.md)."""
        return record is None and capability.unsafe_only(self.__runnable_trustedzones())

    def __quote(self):
        """The reader's quote() on a 2.0 contract with a reader:
        (pricePerCuHourWei, tokenPerPol, avgGasPriceWei, smoothedUtilization,
        capacityGflops, loadGflops, epochIndex, params); None without a
        reader."""
        if self.__reader is None:
            return None
        return self.__reader.caller().quote()

    def __current_tip(self, gflops):
        """The tip of this node's 2.0 DP request for `gflops` GFLOPS (0: one
        CU) (utils.tip_per_cu_hour_wei): the configured tip plus its own gas
        (the gas profile's figures of the kinds the node sends on this
        network, gas_profile.kinds_for: the claim network's where the
        parameter set in force takes claims, MatchingNode.claims_on) at the
        quote's avgGasPriceWei and tokenPerPol; the configured tip alone
        without a reader."""
        quote = self.__quote()
        if quote is None:
            return tip_per_cu_hour_wei(self.__network_config.tip_per_cu_hour_wei, {}, 0, 0, gflops)
        kinds = gas_profile.kinds_for(self.__claim_network())
        return tip_per_cu_hour_wei(self.__network_config.tip_per_cu_hour_wei, self.__gas_profile.figures(kinds),
                                   quote[2], quote[1], gflops)

    def __claim_network(self):
        """Whether this network's PoxMatching holds a parameter set in force
        that takes claims; False without matching, and when the read fails
        (logged at debug)."""
        if self.__matching is None:
            return False
        try:
            return self.__matching.claims_on()
        except Exception as e:
            self.logger.debug(f"The parameter set in force was not read ({e}); the tip is priced as without claims")
            return False

    def __dp_request_params(self):
        """(function name, arguments) of this node's DP request
        (utils.dp_request_arguments): its hardware resources, read now,
        bandwidth, duration, then the legacy price or the advertised record's
        gflops (0 without one) and the tip (__current_tip), uuid, protocol
        version, geography with the trustedzone record's time statements
        (capability.metadata3) and capabilities (__dp_metadata4), each
        followed by the bench record's pb keys when the request carries one
        (__advertised_bench, bench_record.metadata3_keys and
        metadata4_keys)."""
        if self.__price is None:
            self.__price = 1
        self.__number_of_cpus = int(HardwareInfoProvider.get_number_of_cpus())
        self.__free_memory = int(HardwareInfoProvider.get_free_memory())
        self.__free_storage = int(HardwareInfoProvider.get_free_storage())
        advertised = self.__advertised_record()
        record = advertised[1] if advertised else None
        bench = self.__advertised_bench(record)
        resources = (self._limited_arg(self.__number_of_cpus), self._limited_arg(self.__free_memory),
                     self._limited_arg(self.__free_storage), self._limited_arg(self.__bandwidth))
        # On a network with matching the memory and the storage are the
        # host's totals less their reserves, at most what the bench record
        # shows (__offer_figures, 7.4).
        figures = self.__offer_figures(bench) if self.__matching is not None else None
        if figures is not None:
            resources = (resources[0], figures.memory_gib, figures.storage_gib, resources[3])
            self.__offer_storage_sent = figures.storage_gib
        # The record's GFLOPS, below a figure a reason-13 cancel refused under
        # it (capability.offer_gflops); 0 without a record.
        gflops = (capability.offer_gflops(record['gflops'], self.__offer_gflops.refused(record_key(record)))
                  if record is not None else 0)
        # While this node's acceptance of a handover stands, its offer is at
        # most the predecessor's gflops (broker.bounded_gflops).
        if gflops and self.__broker is not None:
            gflops = broker.bounded_gflops(gflops, self.__accepted_handover())
        self.__offer_gflops_sent = gflops
        tip = self.__current_tip(gflops) if self.__pox_is_20 else 0
        # On a network with matching the offer states the node's enclave
        # memory and EPC above its GFLOPS (7.24, D146, D167, D191): the
        # largest listed size the bench record states, the operator's setting
        # and a reason-10 refusal admit (capability.offer_enclave_memory), and
        # the EPC units it proves, lowered by the setting and below a reason-12
        # refusal (capability.offer_epc_units); 0 and 0 without one. An offer
        # of -unsafe trustedzones alone states the node's readings and
        # settings instead (__unsafe_readings): the largest listed size its
        # memory figure admits and its EPC claim (epc_claim.read_claim).
        argument = gflops
        self.__offer_epc_sent = 0
        if figures is not None:
            key = bench_record.bench_key(bench)
            size, units = capability.record_enclave_memory(bench), capability.record_epc_units(bench)
            if self.__unsafe_readings(record):
                listed = offer_shape.bench_sizes(figures.memory_gib, capability.ENCLAVE_SIZES_GIB)
                size = listed[-1] if listed else None
                claim, _ = epc_claim.read_claim(self.__network_config.epc_mib)
                units = claim // capability.EPC_UNIT_MIB if claim is not None else None
            self.__offer_enclave_memory_sent = capability.offer_enclave_memory(
                self.__network_config.enclave_memory_gib, size, self.__enclave_memory.refused(key),
                figures.memory_gib)
            self.__offer_epc_sent = capability.offer_epc_units(units, self.__network_config.epc_mib,
                                                               self.__offer_epc.refused(key))
            argument = matching_rules.gflops_argument(gflops, self.__offer_enclave_memory_sent, self.__offer_epc_sent)
        return dp_request_arguments(not self.__pox_is_20, resources, self.__duration, self.__price, argument, tip,
                                    self.__uuid,
                                    capability.metadata3(self.__node_geo, record) + bench_record.metadata3_keys(bench),
                                    self.__dp_metadata4(advertised) + bench_record.metadata4_keys(bench),
                                    epc_forms=self.__pox_epc_forms)

    def __offer_figures(self, bench):
        """The memory and storage of the offer on a network with matching
        (offer_shape, 7.4): the host's total memory less the larger of
        config.offer_memory_reserve_gib and the memory in use (MemAvailable),
        the total storage of the network's working filesystem less the larger
        of config.offer_storage_reserve_gib and the space in use, each at
        most the reading the bench record `bench` carries
        (capability.record_enclave_memory, capability.record_storage), which
        travels in the request's pb keys, the storage below a figure reason
        11 refused under that record."""
        total_storage, free_storage = HardwareInfoProvider.get_storage_bytes(self.cache_config.base_path)
        shape = offer_shape.offer_shape(HardwareInfoProvider.get_total_memory_bytes(),
                                        HardwareInfoProvider.get_available_memory_bytes(),
                                        config.offer_memory_reserve_gib, total_storage, free_storage,
                                        config.offer_storage_reserve_gib)
        return offer_shape.bounded(shape, capability.record_enclave_memory(bench), capability.record_storage(bench),
                                   self.__offer_storage.refused(bench_record.bench_key(bench)))

    def __dp_request_function(self):
        """The bound contract call adding this node's DP request, by the
        signature __dp_request_params names: the union ABI holds both V2
        adds under one name."""
        signature, arguments = self.__dp_request_params()
        return self.__etny.get_function_by_signature(signature)(*arguments), arguments

    def __adopt_dp_request(self, req_id, block):
        """Makes `req_id` this node's current DP request. Without a
        'dp_request_cancelled' cursor the DPRequestCancelled scan starts at
        `block` (None: the head at its first run). On a 2.0 contract the
        capability record the request carries is read from its metadata4
        (__dp_request_record_key) for the idle tick's comparison with the
        advertised record and for a validators' cancel; a metadata read the
        RPC does not answer in ten tries leaves the key None, and the tick
        replaces the request when a record is advertised."""
        self.__dprequest = req_id
        self.__cancel_scan_from = block
        self.__dprequest_record_key = None
        if self.__pox_is_20:
            self.__dprequest_record_key = self.__dp_request_record_key(req_id)

    def __dp_request_from_receipt(self, receipt):
        """Makes the DP request a confirmed add receipt created this node's
        current one, and records the receipt's gas in the profile."""
        processed_logs = self.__etny.events._addDPRequestEV().process_receipt(receipt)
        self.__record_gas('dpRequest', receipt)
        self.__adopt_dp_request(processed_logs[0].args._rowNumber, receipt.blockNumber)
        self.__offer_gflops.record_stated(self.__dprequest, self.__offer_gflops_sent)
        if self.__matching is not None:
            self.__enclave_memory.record_stated(self.__dprequest, self.__offer_enclave_memory_sent)
            self.__offer_storage.record_stated(self.__dprequest, self.__offer_storage_sent)
            self.__offer_epc.record_stated(self.__dprequest, self.__offer_epc_sent)
        self.logger.info(f"DP Request {self.__dprequest} initialized. Unlocking the value of decentralization.")

    def __record_gas(self, kind, receipt):
        """Folds a status-1 receipt of this node's `kind` transaction
        (gas_profile.KINDS) into the gas profile; a profile write that fails
        is logged and the receipt dropped."""
        try:
            self.__gas_profile.record(kind, receipt)
        except Exception as e:
            self.logger.debug(f"The gas profile did not record the {kind} receipt ({e})")

    def __set_accepts_reserved_once(self):
        """Records this node's accept_reserved setting on a 2.0 contract with a
        reservation broker (setAcceptsReserved, read into each DP request it
        adds), once per process start: the contract has no getter for it. The
        call is simulated, sent and awaited; a failure propagates and the
        setting is tried again before the next request."""
        if not self.__pox_is_20 or self.__broker is None or self.__accepts_reserved_set:
            return
        accepts = bool(self.__network_config.accept_reserved)
        fn = self.__etny.functions.setAcceptsReserved(accepts)
        fn.call({'from': self.__address})
        _hash = self.send_transaction(fn.build_transaction(self.get_transaction_build()))
        receipt = self.__w3.eth.wait_for_transaction_receipt(_hash, timeout=RECEIPT_TIMEOUT_SECONDS)
        if receipt.status != 1:
            raise Exception(f"setAcceptsReserved({accepts}) reverted (TXID {_hash})")
        self.__accepts_reserved_set = True
        self.logger.info(f"This node's DP requests {'accept' if accepts else 'do not accept'} reserved orders (TXID {_hash})")

    def __refresh_dp_request(self, req_id, terms):
        """Refreshes DP request `req_id` (refreshDPRequest: its expiry moves to
        now + the pricing's dpRequestTtl) with the current tip for the gflops of
        `terms` (utils.DPTerms), awaits the receipt and logs the new expiry and
        tip; True when the refresh landed. A failure is logged, and the next
        tick tries again."""
        logger = self.logger
        try:
            tip = self.__current_tip(terms.gflops)
            # On a network with matching the refresh keeps the open period's
            # tip while a claim of the node can be approved or it holds an
            # unanswered mandate, and while the tip computed is within
            # tip_keep_percent of it (7.3); a changed tip is announced at the
            # next tick.
            if self.__matching is not None:
                period = self.__matching.own_period()
                period_tip = (period.tip if period is not None and period.to == 0
                              and period.dp_request_id == int(req_id) else None)
                tip = matching_rules.refresh_tip(tip, period_tip, self.__matching.standing_claim_or_mandate(),
                                                 self.__network_config.tip_keep_percent)
            time.sleep(self.__network_config.rpc_delay / 1000)
            fn = self.__etny.functions.refreshDPRequest(int(req_id), int(tip))
            _hash = self.send_transaction(fn.build_transaction(self.get_transaction_build()))
            logger.info(f"TXID {_hash} pending (refresh of DP request {req_id})... ")
            receipt = self.__w3.eth.wait_for_transaction_receipt(_hash, timeout=RECEIPT_TIMEOUT_SECONDS)
            if receipt.status != 1:
                logger.warning(f"DP request {req_id}: the refresh reverted (TXID {_hash}); tried again next tick")
                return False
            refreshed = dp_terms(self.__etny.caller().dpTerms(int(req_id)))
        except Exception as e:
            logger.warning(f"DP request {req_id}: the refresh failed ({e}); tried again next tick")
            return False
        logger.info(f"DP request {req_id} refreshed: expires at {refreshed.expires_at}, tip {refreshed.tip}")
        return True

    def __dp_request_terms_tick(self):
        """The idle tick's read of the standing DP request's terms on a 2.0
        contract (utils.dp_request_disposition). A request without terms, one
        carrying another capability record than the advertised one, or one
        recording the other accept_reserved flag than this process set, is
        cancelled (cancel_dp_request) and a new one sent (__send_dp_request,
        whose receipt add_dp_request adopts; none while the RecordMissing
        hold keeps it back); the loop then ends, so the return is (True,
        terms). A request whose refresh is due is refreshed
        (__refresh_dp_request). Returns (False, terms) otherwise, terms None
        on a legacy contract or when the read failed."""
        if not self.__pox_is_20 or not has_standing_dp_request(self.__dprequest):
            return False, None
        logger = self.logger
        try:
            terms = dp_terms(self.__etny.caller().dpTerms(self.__dprequest))
        except Exception as e:
            logger.warning(f"DP request {self.__dprequest}: its terms were not read ({e}); next tick")
            return False, None
        advertised = self.__advertised_record()
        record = advertised[1] if advertised else None
        # The records the request would carry now, the trustedzone record and
        # the bench record beside it (bench_record.offer_key): a change of
        # either replaces the request.
        advertised_key = bench_record.offer_key(record_key(record),
                                                bench_record.bench_key(self.__advertised_bench(record)))
        accepts = bool(self.__network_config.accept_reserved) if self.__accepts_reserved_set else None
        disposition = dp_request_disposition(terms, time.time(), self.__dprequest_record_key, advertised_key, accepts)
        # A standing acceptance bounds the offer at the predecessor's gflops:
        # a request recorded above it is replaced.
        accepted = self.__accepted_handover() if self.__broker is not None else None
        gflops_bound = broker.bounded_gflops(terms.gflops, accepted) if terms.gflops else terms.gflops
        if disposition in ('keep', 'refresh') and gflops_bound < terms.gflops:
            disposition = 'readd'
        if disposition == 'refresh':
            self.__refresh_dp_request(self.__dprequest, terms)
            return False, terms
        if disposition != 'readd':
            return False, terms
        if not terms.recorded:
            why = 'it has no terms on the 2.0 contract'
        elif self.__dprequest_record_key != advertised_key:
            why = 'the advertised capability record or bench record changed'
        elif gflops_bound < terms.gflops:
            why = (f"its gflops {terms.gflops} is above the predecessor's {gflops_bound} of the handover this node "
                   f"accepted")
        else:
            why = 'its accept-reserved flag differs from the configuration'
        logger.info(f"DP request {self.__dprequest} is replaced: {why}")
        self.cancel_dp_request(self.__dprequest)
        self.dpreq_cache.add(self.__dprequest)
        try:
            self.__set_accepts_reserved_once()
            self.__send_dp_request(None)
        except Exception as e:
            logger.warning(f"The new DP request was not sent ({e}); it is sent after this one")
        return True, terms

    def __refresh_standing_dp_request(self):
        """The enclave wait's refresh check (every DP_TERMS_POLL_SECONDS): on a
        2.0 contract, while this node's current DP request is AVAILABLE and
        its refresh is due, it is refreshed; nothing is read for a request an
        order holds. A read that fails is logged at debug."""
        if not self.__pox_is_20 or not has_standing_dp_request(self.__dprequest):
            return
        try:
            request = DPRequest(self.__etny.caller()._getDPRequest(self.__dprequest))
            if request.status != RequestStatus.AVAILABLE:
                return
            terms = dp_terms(self.__etny.caller().dpTerms(self.__dprequest))
        except Exception as e:
            self.logger.debug(f"DP request {self.__dprequest}: its terms were not read during the enclave wait ({e})")
            return
        if terms.recorded and resume_admits(terms, time.time()) == 'refresh':
            self.__refresh_dp_request(self.__dprequest, terms)

    # ------------------------------------------------------------ the broker

    def __broker_params(self):
        """broker.BrokerParams of the reservation broker's params(), read
        once per handle; None without a broker."""
        if self.__broker is None:
            return None
        if self.__broker_params_read is None:
            self.__broker_params_read = broker.params_of(self.__broker.caller().params())
        return self.__broker_params_read

    def __broker_tx(self, label, fn, keeper=False):
        """Simulates the bound call `fn` from this node's wallet, sends it
        in the wallet's nonce sequence (get_transaction_build) and awaits
        its receipt; the receipt. A keeper call (`keeper`: supervise,
        superviseWith) carries its estimate plus the margin as its gas limit
        (broker.keeper_gas_limit). A simulation that reverts raises with the
        contract's reason (utils.revert_reason) and costs no gas; a
        reverted transaction raises too."""
        try:
            fn.call({'from': self.__address})
        except exceptions.ContractLogicError as refusal:
            raise Exception(revert_reason(refusal) or str(refusal))
        time.sleep(self.__network_config.rpc_delay / 1000)
        opts = self.get_transaction_build()
        if keeper:
            opts['gas'] = broker.keeper_gas_limit(fn.estimate_gas({'from': self.__address}))
        _hash = self.send_transaction(fn.build_transaction(opts))
        self.logger.info(f"TXID {_hash} pending ({label})... ")
        receipt = self.__w3.eth.wait_for_transaction_receipt(_hash, timeout=RECEIPT_TIMEOUT_SECONDS)
        if receipt.status != 1:
            raise Exception(f"{label} reverted (TXID {_hash})")
        self.logger.info(f"TXID {_hash} confirmed ({label})")
        return receipt

    def __broker_start(self):
        """The broker's start calls on a 2.0 contract with a reservation
        broker (PHASE-E-PLAN.md E27, E30): the commitment window committed or
        extended when accept_reserved is set (the flag itself is recorded by
        add_dp_request before the first request), the farm joined on the
        configured invitation, the payout address pointed at the farm's
        reward address. Each failure is logged; the idle tick extends the
        commitment again."""
        if self.__broker is None:
            return
        for step in (self.__extend_commitment, self.__join_farm_if_invited, self.__set_farm_payout):
            try:
                step()
            except Exception as e:
                self.logger.warning(f"Broker start: {step.__name__.replace('_EtnyPoXNode__', '')} failed ({e})")

    def __extend_commitment(self):
        """commitReserved(now + COMMIT_WINDOW_FACTOR x commitMinSeconds) when
        this node's commitment window reaches less than commitMinSeconds
        ahead and recommitAfter has passed (broker.commitment_extension),
        with accept_reserved set; True when a transaction was sent."""
        if self.__broker is None or not self.__network_config.accept_reserved:
            return False
        params = self.__broker_params()
        commitment = broker.commitment_of(self.__broker.caller().commitmentOf(self.__address))
        now = int(time.time())
        until = broker.commitment_extension(commitment, now, params.commit_min_seconds)
        if until is None:
            return False
        self.__broker_tx(f"commitReserved({until})", self.__broker.functions.commitReserved(int(until)))
        self.logger.info(f"Reserved commitment: window extended to {until} "
                         f"(was {commitment.until}, commitMinSeconds {params.commit_min_seconds})")
        return True

    def __join_farm_if_invited(self):
        """joinFarm once on the configured invitation (<NETWORK>_FARM_INVITE,
        broker.parse_farm_invite) when farmOf(self) is not the farm yet; a
        refusal is recorded in farm.json for this invitation and broker and
        never sent again (the node stays farmless until a fresh invitation);
        a malformed invitation is logged."""
        invite = self.__network_config.farm_invite
        if self.__broker is None or not invite:
            return
        parsed = broker.parse_farm_invite(invite)
        if parsed is None:
            self.logger.error(f"The farm invitation of {self.__network} is malformed (expected <farm>:<expiresAt>:<signature>); not joined")
            return
        farm, expires_at, signature = parsed
        if str(self.__broker.caller().farmOf(self.__address)).lower() == farm:
            return
        path = self.cache_config.farm_refusal_filepath
        if broker.farm_join_refused(path, invite, self.__broker.address):
            return
        join = self.__broker.functions.joinFarm(self.__w3.to_checksum_address(farm), int(expires_at),
                                                bytes.fromhex(signature[2:]))
        # On a network with matching a node whose wallet is another address
        # than its own joins only once that wallet's approveFarm names the
        # farm (D89, 7.13): the wallet is the payout stored at a join while
        # one is stored, else its stored payout (farmJoinOf, payoutAddressOf),
        # and its approval is read from farmApprovalOf; the join waits for it
        # and is not recorded as refused.
        if self.__matching is not None:
            ready, wallet = self.__matching.farm_join_ready(farm)
            if not ready:
                self.logger.warning(f"The join of farm {farm} waits for the rewards wallet {wallet} to send "
                                    f"approveFarm({self.__address}, {farm}) on the PoX")
                return
        try:
            self.__broker_tx("joinFarm", join)
        except Exception as e:
            broker.record_farm_join_refused(path, invite, self.__broker.address, str(e))
            self.logger.error(f"The farm invitation of {self.__network} was refused by the broker ({e}); "
                              f"the node stays farmless until a fresh invitation is configured")
            return
        self.logger.info(f"Joined farm {farm} on {self.__network}")

    def __set_farm_payout(self):
        """setPayoutAddress(farmRewardOf(farmOf(self))) on the PoX when the
        node's farm has a reward address and the payout address differs.
        Nothing on a network with matching, whose PoX sets the farm's reward
        address at the join (D89, 7.13)."""
        if self.__broker is None or self.__matching is not None:
            return
        farm = str(self.__broker.caller().farmOf(self.__address))
        if farm.lower() == broker.ZERO_ADDRESS:
            return
        reward = str(self.__broker.caller().farmRewardOf(farm))
        if reward.lower() == broker.ZERO_ADDRESS:
            return
        if str(self.__etny.caller().payoutAddressOf(self.__address)).lower() == reward.lower():
            return
        self.__broker_tx(f"setPayoutAddress({reward})", self.__etny.functions.setPayoutAddress(
            self.__w3.to_checksum_address(reward)))
        self.logger.info(f"Payout address set to the farm's reward address {reward}")

    def __accepted_handover(self):
        """The acceptance standing in accepted.json ({orderId,
        predecessor_gflops, reservation}), None for none."""
        try:
            with open(self.cache_config.accepted_handover_filepath) as f:
                record = json.load(f)
            return record if isinstance(record, dict) and 'orderId' in record else None
        except (OSError, ValueError):
            return None

    def __record_accepted_handover(self, order_id, predecessor_gflops, reservation):
        path = self.cache_config.accepted_handover_filepath
        temporary = f"{path}.tmp"
        with open(temporary, 'w') as f:
            json.dump({'orderId': int(order_id), 'predecessor_gflops': int(predecessor_gflops),
                       'reservation': int(reservation)}, f)
        os.replace(temporary, path)

    def __forget_accepted_handover(self):
        try:
            os.remove(self.cache_config.accepted_handover_filepath)
        except OSError:
            pass

    def __refresh_acceptance(self):
        """Drops the standing acceptance once the window's successor is
        placed or the window is gone (broker.acceptance_standing over
        handoverOf of the announced order); the acceptance that stands."""
        accepted = self.__accepted_handover()
        if not accepted or self.__broker is None:
            return None
        try:
            window = broker.handover_of(self.__broker.caller().handoverOf(int(accepted['orderId'])))
        except Exception as e:
            self.logger.debug(f"handoverOf({accepted['orderId']}) not read ({e}); the acceptance stands")
            return accepted
        if broker.acceptance_standing(accepted, window):
            return accepted
        self.logger.info(f"The acceptance of order {accepted['orderId']}'s handover no longer holds this node's offer "
                         f"({'successor placed' if window.successor_placed else 'window gone'})")
        self.__forget_accepted_handover()
        self.__placement_held_logged = False
        return None

    def __spot_placement_held(self):
        """Whether the DO-request scan skips the spot placement: while an
        acceptance stands, the offer is kept for the handover's successor
        order (logged once per acceptance)."""
        accepted = self.__refresh_acceptance()
        if not accepted:
            return False
        if not self.__placement_held_logged:
            self.__placement_held_logged = True
            self.logger.info(f"The offer is held for the handover of order {accepted['orderId']} this node accepted; "
                             f"no spot order is placed until its successor is placed")
        return True

    def __broker_logs(self, event_name, from_block, to_block):
        """The broker's `event_name` logs over [from_block, to_block], read in
        ranges of the network's logs_chunk_blocks as
        __esr_state_committed_logs reads."""
        out = []
        event = getattr(self.__broker.events, event_name)()
        for start, stop in block_ranges(from_block, to_block, self.__network_config.logs_chunk_blocks):
            out.extend(event.get_logs(from_block=start, to_block=stop))
        return out

    def __scan_broker_events(self, sent):
        """The idle tick's scan of the broker's logs from the 'broker_events'
        cursor to RPC_REPLICA_LAG_BLOCKS below the head (PHASE-E-PLAN.md E31,
        E33): a HandoverRequested whose acceptance is due now is accepted,
        one due later kept for a later tick; an Unmatched reservation takes
        superviseWith with this node's AVAILABLE offer at once; a
        reservation made ACTIVE (StateChanged) with no OrderPlaced since
        takes it past the assigned broker's grace. `sent` broker transactions
        went out this tick already; returns the count after this scan (at
        most BROKER_TX_PER_TICK in all). The pending acceptances and the
        started reservations are kept in broker_cursor.json, whose
        'broker_events' cursor passes their logs, so a process start finds
        them."""
        if self.__broker is None or not self.__pox_is_20:
            return sent
        logger = self.logger
        cursor = self.__scan_cursor('broker_events')
        kept = self.__broker_memory_record()
        try:
            head = self.__w3.eth.block_number
            end = head - RPC_REPLICA_LAG_BLOCKS
            start = end if cursor is None else int(cursor)
            if start <= end:
                requested = self.__broker_logs('HandoverRequested', start, end)
                unmatched = self.__broker_logs('Unmatched', start, end)
                changed = self.__broker_logs('StateChanged', start, end)
                placed = self.__broker_logs('OrderPlaced', start, end)
            else:
                requested = unmatched = changed = placed = []
        except Exception as e:
            logger.warning(f"The broker's log scan failed ({e}); next tick")
            return sent
        if start <= end:
            self.__set_scan_cursor('broker_events', end + 1)
        for log in placed:
            self.__started_reservations.pop(int(log['args']['id']), None)
        for log in changed:
            if int(log['args']['state']) == 1:
                self.__started_reservations[int(log['args']['id'])] = int(log['blockNumber'])
            else:
                self.__started_reservations.pop(int(log['args']['id']), None)
        for log in requested:
            try:
                announced_at = int(self.__w3.eth.get_block(log['blockNumber']).timestamp)
            except Exception as e:
                logger.debug(f"HandoverRequested block {log['blockNumber']} not read ({e}); the claim runs from now")
                announced_at = int(time.time())
            event = broker.handover_requested(log, announced_at)
            self.__pending_acceptances[event.order_id] = event
        sent = self.__send_due_acceptances(sent)
        for log in unmatched:
            if not broker.transactions_admitted(sent):
                break
            reservation = int(log['args']['id'])
            if self.__supervise_hint(reservation, 'unmatched', broker.NEVER):
                sent += 1
        for reservation in list(self.__started_reservations):
            if not broker.transactions_admitted(sent):
                break
            try:
                next_due = int(self.__broker.caller().nextDue(reservation))
            except Exception as e:
                logger.debug(f"nextDue({reservation}) not read ({e})")
                continue
            if self.__supervise_hint(reservation, 'started', next_due):
                sent += 1
        record = self.__broker_memory_record()
        if record != kept:
            self.__set_scan_cursor('pending_acceptances', record[0])
            self.__set_scan_cursor('started_reservations', record[1])
        return sent

    def __broker_memory_record(self):
        """(the pending acceptances' list, the started reservations' mapping)
        as broker_cursor.json keeps them."""
        return (broker.acceptances_record(self.__pending_acceptances),
                broker.started_reservations_record(self.__started_reservations))

    def __send_due_acceptances(self, sent):
        """acceptHandover for the pending HandoverRequested events whose
        acceptance is due now (broker.acceptance_due); a refused one is
        recorded in the cursor file ('refused_acceptances') and never
        retried; one no longer due is dropped. Returns the transaction count."""
        if not self.__pending_acceptances:
            return sent
        logger = self.logger
        try:
            params = self.__broker_params()
            commitment = broker.commitment_of(self.__broker.caller().commitmentOf(self.__address))
            my_farm = str(self.__broker.caller().farmOf(self.__address))
        except Exception as e:
            logger.debug(f"The commitment or farm was not read for the acceptances ({e}); next tick")
            return sent
        refused = set(self.__scan_cursor('refused_acceptances') or [])
        now = int(time.time())
        for order_id, event in list(self.__pending_acceptances.items()):
            if order_id in refused or self.__accepted_handover():
                self.__pending_acceptances.pop(order_id, None)
                continue
            due, detail = broker.acceptance_due(event, now, self.__address, my_farm, params, commitment,
                                                self.__network_config.farm_accept)
            if due == 'never':
                logger.debug(f"The handover of order {order_id} (reservation {event.id}) is not this node's to accept: {detail}")
                self.__pending_acceptances.pop(order_id, None)
                continue
            if due == 'after':
                continue
            if not broker.transactions_admitted(sent):
                return sent
            self.__pending_acceptances.pop(order_id, None)
            sent += 1
            try:
                self.__broker_tx(f"acceptHandover({order_id})", self.__broker.functions.acceptHandover(int(order_id)))
            except Exception as e:
                logger.info(f"The handover of order {order_id} (reservation {event.id}) was not accepted ({e}); not retried")
                self.__set_scan_cursor('refused_acceptances', sorted(refused | {order_id}))
                continue
            predecessor_gflops = 0
            try:
                predecessor = Order(self.__etny.caller()._getOrder(int(order_id)))
                predecessor_gflops = dp_terms(self.__etny.caller().dpTerms(int(predecessor.dp_req))).gflops
            except Exception as e:
                logger.debug(f"The predecessor's gflops of order {order_id} was not read ({e}); the offer is not bounded")
            self.__record_accepted_handover(order_id, predecessor_gflops, event.id)
            logger.info(f"Accepted the handover of order {order_id} (reservation {event.id}, announced by {event.dproc}); "
                        f"the offer is held for its successor at most gflops {predecessor_gflops or 'unbounded'}")
        return sent

    def __supervise_hint(self, reservation, kind, next_due):
        """superviseWith(reservation, own DP request) when
        broker.supervise_decision says so for `kind` ('unmatched',
        'started'): the standing request must be AVAILABLE and the
        pre-flight call must answer acted; True when sent. A started
        reservation whose hint was sent or dropped is forgotten."""
        logger = self.logger
        if not has_standing_dp_request(self.__dprequest):
            return False
        try:
            request = DPRequest(self.__etny.caller()._getDPRequest(self.__dprequest))
        except Exception as e:
            logger.debug(f"DP request {self.__dprequest} not read for the supervise hint ({e})")
            return False
        if request.status != RequestStatus.AVAILABLE:
            return False
        params = self.__broker_params()
        fn = self.__broker.functions.superviseWith(int(reservation), int(self.__dprequest))
        decision = broker.supervise_decision(kind, next_due, params.broker_grace_seconds, int(time.time()), False, None)
        if decision != 'send':
            return False
        try:
            acted = bool(fn.call({'from': self.__address}))
        except Exception as e:
            logger.debug(f"superviseWith({reservation}) pre-flight failed ({e}); dropped")
            self.__started_reservations.pop(reservation, None)
            return False
        if broker.supervise_decision(kind, next_due, params.broker_grace_seconds, int(time.time()), False, acted) != 'send':
            self.__started_reservations.pop(reservation, None)
            return False
        self.__started_reservations.pop(reservation, None)
        try:
            self.__broker_tx(f"superviseWith({reservation}, {self.__dprequest})", fn, keeper=True)
            logger.info(f"Reservation {reservation} ({kind}): superviseWith sent with this node's offer {self.__dprequest}")
        except Exception as e:
            logger.info(f"Reservation {reservation}: superviseWith failed ({e})")
        return True

    def __broker_tick(self):
        """The idle tick's broker work on a 2.0 contract with a reservation
        broker: the commitment's extension, the log scan with its
        acceptances and hints (at most BROKER_TX_PER_TICK transactions in
        all), the standing acceptance refreshed and a --handover request
        answered while no order runs."""
        if self.__broker is None:
            return
        sent = 0
        try:
            if self.__extend_commitment():
                sent += 1
        except Exception as e:
            self.logger.warning(f"The reserved commitment was not extended ({e}); next tick")
        try:
            self.__scan_broker_events(sent)
        except Exception as e:
            self.logger.warning(f"The broker's event scan failed ({e}); next tick")
        self.__answer_idle_handover_request()

    def __answer_idle_handover_request(self):
        """A --handover request standing while no order runs is answered
        refused; a SIGHUP pending with no order running exits the process,
        today's effect of the signal."""
        if handover_signal.is_set() and not reserved_orders_running:
            self.logger.info("SIGHUP with no reserved order running; exiting")
            os._exit(0)
        path = str(self.cache_config.handover_request_filepath)
        if broker.read_handover_request(path) is None:
            return
        broker.write_handover_answer(path, {'refused': 'no order is running on this network'})
        self.logger.info("A --handover request was refused: no order is running")

    def __broker_placed_order(self):
        """The order orderOfDPRequest names for this node's standing request
        (PHASE-E-PLAN.md E32, broker.offer_disposition): a reserved OPEN order
        the broker placed is approved at once and run under the task slot
        ('approve'); a PROCESSING one is run ('run'); a CANCELED one on an
        AVAILABLE request is the offer waiting for the next placement, its
        orders-cache entry dropped ('offer'). True when an order was run. On
        a network with matching the approval of the node's claim is such a
        PROCESSING order: the node holds no task slot waiting for it and runs
        it when it appears (7.7)."""
        if (not self.__pox_is_20 or (self.__broker is None and self.__matching is None)
                or not has_standing_dp_request(self.__dprequest)):
            return False
        logger = self.logger
        try:
            found, order_id = self.__etny.caller().orderOfDPRequest(int(self.__dprequest))
            if not found:
                return False
            order_id = int(order_id)
            order = Order(self.__etny.caller()._getOrder(order_id))
            reserved = bool(self.__etny.caller().orderReport(order_id)[0])
            dp_status = DPRequest(self.__etny.caller()._getDPRequest(self.__dprequest)).status
        except Exception as e:
            logger.debug(f"orderOfDPRequest({self.__dprequest}) not read ({e}); next tick")
            return False
        disposition = broker.offer_disposition(found, order.status, reserved, dp_status)
        if disposition == 'offer':
            if self.orders_cache.rem(str(self.__dprequest)) is not None:
                logger.info(f"Order {order_id} on DP request {self.__dprequest} was cancelled; the offer waits for "
                            f"the next placement")
            return False
        if disposition not in ('approve', 'run'):
            return False
        return self.__approve_and_run(order_id, order, disposition == 'approve')

    def __approve_and_run(self, order_id, order, approve):
        """Approves (_approveOrder, simulated then sent) a reserved order the
        broker placed on this node's offer and runs it under the task slot;
        the placement is recorded from orderPlacedAt. True when the order
        was run (whatever its outcome), False when the approval failed."""
        logger = self.logger
        if approve:
            try:
                self.__broker_tx(f"_approveOrder({order_id})", self.__etny.functions._approveOrder(int(order_id)))
                logger.info(f"Order {order_id} (reserved, DO request {order.do_req}, DP request {order.dp_req}) approved")
            except Exception as e:
                logger.error(f"Order {order_id} (reserved) was not approved ({e}); next tick")
                return False
        placed_at = self.__order_placed_at_on_chain(order_id)
        if placed_at:
            try:
                record_order_placement(ORDERS_DIR, order_id, placed_at)
            except Exception as e:
                logger.warning(f"Order {order_id}: its placement time was not recorded ({e})")
        self.__order_id = order_id
        acquire_task_slot(self.__network)
        try:
            self.merged_orders_cache.add(do_req_id=int(order.do_req), dp_req_id=int(order.dp_req), order_id=order_id)
            self.process_order(order_id)
            logger.info(f"Order {order_id} (DO request {order.do_req}, DP request {order.dp_req}) completed.")
        except Exception as e:
            logger.error(f"Unable to process order {order_id}: {e}")
            self.__enclave_environment_down()
            self.merged_orders_cache.rem(order_id=order_id)
        finally:
            release_task_slot(self.__network)
        return True

    def __scan_cursor(self, name):
        """The next block the idle tick's `name` log scan reads
        (broker_cursor.json, utils.read_cursor), None when none is recorded."""
        return read_cursor(self.cache_config.broker_cursor_filepath, name)

    def __set_scan_cursor(self, name, value):
        """Records `value` (JSON: the next block of a scan, the order ids of
        the refused acceptances, the pending acceptances' list, the started
        reservations' mapping) under `name` in broker_cursor.json
        (utils.write_cursor), the file replaced whole."""
        write_cursor(self.cache_config.broker_cursor_filepath, name, value)

    def __dp_request_cancelled_logs(self, from_block, to_block):
        """DPRequestCancelled logs naming this node as `dproc` (an indexed
        topic) over [from_block, to_block], read in ranges of the network's
        logs_chunk_blocks as __esr_state_committed_logs reads."""
        out = []
        for start, stop in block_ranges(from_block, to_block, self.__network_config.logs_chunk_blocks):
            out.extend(self.__etny.events.DPRequestCancelled().get_logs(
                argument_filters={'dproc': self.__address}, from_block=start, to_block=stop))
        return out

    def __scan_dp_request_cancellations(self):
        """Scans the validators' cancels of this node's DP requests
        (cancelDPRequestByValidators, a 2.0 contract's DPRequestCancelled
        with `dproc` this node) from the 'dp_request_cancelled' cursor (the
        standing request's confirmation block without one, the head without
        either) to RPC_REPLICA_LAG_BLOCKS below the head. Each cancel is
        handled (__dp_request_cancelled) before the cursor moves past it, so
        a RecordMissing hold is written first. resume_processing runs it
        before every add, a process start's first included, and the idle
        tick at every pass. Returns whether the standing request was
        cancelled; a scan the RPC does not answer returns False and keeps
        the cursor."""
        if not self.__pox_is_20:
            return False
        start = self.__scan_cursor('dp_request_cancelled')
        if start is None:
            start = self.__cancel_scan_from
        try:
            head = self.__w3.eth.block_number
            end = head - RPC_REPLICA_LAG_BLOCKS
            if start is None:
                start = end
            if start > end:
                return False
            logs = self.__dp_request_cancelled_logs(start, end)
        except Exception as e:
            self.logger.warning(f"The DPRequestCancelled scan failed ({e}); next tick")
            return False
        standing = False
        for log in logs:
            if self.__dp_request_cancelled(int(log.args.id), int(log.args.reason)):
                standing = True
        self.__set_scan_cursor('dp_request_cancelled', end + 1)
        return standing

    def __dp_request_cancelled(self, req, reason):
        """Handles the validators' cancel of this node's DP request `req` for
        `reason` (capability.cancel_reaction over the records `req` carried:
        __dprequest_record_key for the standing request, its metadata read
        for another, bench_record.split_offer_key giving the trustedzone
        record's cusig and the bench record's pbsig). The reason is logged by
        name. RecordMissing (capability.REASON_RECORD_MISSING) sets this
        network's hold (capability.RecordMissingHold), written at once: until
        an integration test produces a capability record, no DP request
        without one is posted unless it names only -unsafe trustedzones, and
        the passed tests whose images can carry a record and whose pass holds
        none run again (__retest_for_record). A reason that faults the
        trustedzone record on a request that carried one drops that record
        (RecordStore.image_of) with its trustedzone's passed test, so the
        test runs again before the next request, reason 13 refusing the
        GFLOPS the request stated under it; reasons 10 to 12 refuse the
        figure under the bench record (__figure_refused); the strike reason,
        and a record reason on a request without a record, leave both.
        Returns whether `req` is the standing request."""
        logger = self.logger
        standing = has_standing_dp_request(self.__dprequest) and int(req) == int(self.__dprequest)
        key, bench_key = bench_record.split_offer_key(
            self.__dprequest_record_key if standing else self.__dp_request_record_key(req))
        hold, retest = capability.cancel_reaction(reason, key)
        cancelled = (f"DP request {req} was cancelled by the validators: "
                     f"{capability.cancel_reason_name(reason)} ({reason})")
        if capability.cancel_disposition(reason) in ('memory', 'storage', 'epc'):
            self.__figure_refused(capability.cancel_disposition(reason), req, bench_key, cancelled)
        if int(reason) == capability.REASON_GFLOPS_ABOVE_RECORD:
            # The GFLOPS the request stated is refused under the record it
            # carried, which the retest drops (OD7).
            self.__offer_gflops.refuse(key, self.__offer_gflops.stated(req))
        if hold:
            self.__record_missing_hold.set(True)
        if retest:
            image = self.__record_store.image_of(key)
            if image is None:
                logger.warning(f"{cancelled}; the capability record it carried is not in the store")
            else:
                logger.warning(f"{cancelled}; the capability record of {image} is dropped and its integration "
                               f"test runs again")
                with integration_test_lock:
                    self.__record_store.drop(image)
                    integration_test_passed.pop(image, None)
                    integration_test_remeasure.discard(image)
                    integration_test_retry[image] = (0, 0.0)
        if hold:
            logger.warning(f"{cancelled}; the RecordMissing hold is set: until an integration test produces a "
                           f"capability record, no DP request without one is posted on this network unless it "
                           f"names only -unsafe trustedzones, and the tests whose images can carry one run again")
            self.__record_missing_hold_logged = True
            self.__retest_for_record()
        elif not retest:
            logger.warning(f"{cancelled}; a new request follows" if standing else cancelled)
        self.dpreq_cache.add(int(req))
        return standing

    def __figure_refused(self, figure, req, key, cancelled):
        """The reaction to a cancel of DP request `req` for reason 10,
        EnclaveMemoryAboveRecord (`figure` 'memory'), 11, StorageAboveRecord
        ('storage'), or 12, EpcAboveRecord ('epc', in EPC units), by
        capability.figure_after_cancel: the figure the request stated
        (capability.OfferFigureBook) is refused under the bench record `key`
        it carried, so no later request states it on that record; the next
        request states the record's reading below it, and when the record
        carries none, or none below it, the bench record is dropped and the
        probe runs again. A request that carried no bench record (key None:
        an -unsafe-only offer's readings, D05) books nothing. The
        RecordMissing hold is not touched."""
        if key is None:
            self.logger.warning(f"{cancelled}; the request carried no bench record, nothing is refused")
            return
        book, reading = {'memory': (self.__enclave_memory, capability.record_enclave_memory),
                         'storage': (self.__offer_storage, capability.record_storage),
                         'epc': (self.__offer_epc, capability.record_epc_units)}[figure]
        stated = book.stated(req)
        held = self.__bench_store.entry['record'] if self.__bench_store.entry else None
        bench = held if bench_record.bench_key(held) == key else None
        record_figure = reading(bench)
        next_figure, rerun = capability.figure_after_cancel(stated, record_figure)
        book.refuse(key, stated)
        unit = 'EPC units' if figure == 'epc' else 'GiB'
        if not rerun:
            self.logger.warning(f"{cancelled}; it stated {stated} {unit} of {figure}, its bench record "
                                f"{record_figure} {unit}: the next request states {next_figure} {unit}")
        elif bench is not None:
            self.logger.warning(f"{cancelled}; it stated {stated} {unit} of {figure}, its bench record "
                                f"{record_figure}: the bench record is dropped and the probe runs again")
            self.__bench_store.drop()
        else:
            self.logger.warning(f"{cancelled}; the bench record it carried is not held")

    def __dp_request_record_key(self, req):
        """The records DP request `req` carries (bench_record.request_offer_key
        of its metadata3 and metadata4: the cusig of its trustedzone record
        and the pbsig of a bench record beside it); None without a
        trustedzone record, and when the RPC does not answer the metadata
        read in ten tries (logged)."""
        answered, metadata = retry(self.__etny.caller()._getDPRequestMetadata, int(req), attempts=10, delay=3)
        if not answered:
            self.logger.warning(f"DP request {req}: its metadata was not read; its capability record is unknown")
            return None
        return bench_record.request_offer_key(metadata[3], metadata[4])

    def __dp_request_held(self):
        """Whether this node posts no DP request now: on a 2.0 contract, the
        RecordMissing hold stands, no capability record is advertised and
        the request's trustedzones= list names no trustedzone or one that can
        carry a record (capability.RecordMissingHold.disposition 'hold'). An
        advertised record clears the hold ('clear'), and the request carries
        it. The hold and its clearing are each logged once per change. On a
        network with matching it posts none either while the offer's memory or
        storage figure (__offer_figures) is below the 1 GB the PoX admits,
        logged once per figure, nor, where the pricing names a PoxMatching,
        an offer carrying a trustedzone record without a bench record beside
        it (__advertised_bench, which logs it): the validators judge its
        storage against 0 there (reason 11), so the request waits for the
        probe's record."""
        if not self.__pox_is_20:
            return False
        if self.__matching is not None:
            advertised = self.__advertised_record()
            bench = self.__advertised_bench(advertised[1] if advertised else None)
            if advertised is not None and bench is None and self.__matching_network:
                return True
            figures = self.__offer_figures(bench)
            short = min(figures) < offer_shape.OFFER_RESOURCE_MIN
            if short and self.__offer_figures_logged != figures:
                self.logger.warning(f"No DP request is posted on this network: the offer's memory is "
                                    f"{figures.memory_gib} GB and its storage {figures.storage_gib} GB, after the "
                                    f"reserves of {config.offer_memory_reserve_gib} GiB and "
                                    f"{config.offer_storage_reserve_gib} GiB and the bench record's readings; "
                                    f"the PoX admits 1 GB at least")
            self.__offer_figures_logged = figures if short else None
            if short:
                return True
        disposition = self.__record_missing_hold.disposition(self.__advertised_record(),
                                                             self.__runnable_trustedzones())
        if disposition == 'clear':
            self.__record_missing_hold.set(False)
            self.__record_missing_hold_logged = False
            self.logger.info("A capability record is advertised: the RecordMissing hold is cleared and the DP "
                             "request carries the record")
        elif disposition == 'hold':
            if not self.__record_missing_hold_logged:
                self.__record_missing_hold_logged = True
                self.logger.warning("No DP request is posted on this network: the validators cancelled an offer "
                                    "without a capability record (RecordMissing, 9), no record is held and the "
                                    "request would name a trustedzone that can carry one, or none; the request "
                                    "is posted once an integration test produces a record")
        else:
            self.__record_missing_hold_logged = False
        return disposition == 'hold'

    def __retest_for_record(self):
        """Marks this network's passed integration tests that the
        RecordMissing hold runs again (capability.RecordMissingHold.retest_due:
        the image can carry a record and its pass holds none) to run now, the
        pass standing."""
        with integration_test_lock:
            for image in self.__integration_images:
                entry = self.__record_store.get(image)
                if (image in integration_test_passed and entry is not None
                        and self.__record_missing_hold.retest_due(self.__trustedzones.get(image),
                                                                  entry.get('record'))):
                    integration_test_remeasure.add(image)
                    integration_test_retry[image] = (0, 0.0)

    def __send_dp_request(self, nonce):
        """Sends this node's next DP request with `nonce` and returns without
        awaiting its receipt, which add_dp_request awaits. Sent with the nonce
        after an order's result, the two are mined together, and the node
        takes its next request as soon as the order is closed. Nothing is
        sent while the RecordMissing hold keeps the request back
        (__dp_request_held)."""
        logger = self.logger
        if self.__dp_request_held():
            return
        # The rewards wallet of <NETWORK>_PAYOUT_ADDRESS is named before the
        # next offer while none is named (7.13, D34); not before a request
        # sent behind an order's result, whose nonce is taken.
        if self.__matching is not None and nonce is None:
            try:
                self.__matching.payout_tick(self.__network_config.payout_address)
            except Exception as e:
                logger.warning(f"The rewards wallet was not named ({e}); tried again before the next request")
        logger.info("Preparing transaction for new DP request")
        fn, _arguments = self.__dp_request_function()
        unicorn_txn = fn.build_transaction(self.get_transaction_build(existing_nonce=nonce))
        # The EIP-1559 build's limit is an estimate at the head block; the
        # request is mined in a later one, behind the result when sent with
        # the nonce after it, where the call costs more
        # (utils.DP_REQUEST_GAS_HEADROOM_PERCENT). The legacy build carries
        # the configured gas_limit.
        if self.__network_config.eip1559:
            unicorn_txn['gas'] = gas_with_headroom(unicorn_txn['gas'])
        self.__dp_request_pending = self.send_transaction(unicorn_txn)
        logger.info(f"TXID {self.__dp_request_pending} pending... ")

    def add_dp_request(self, waiting_period_on_error=15, beginning_of_recursion=None):
        """Makes this node's next DP request current: the one __send_dp_request
        sent with the last order's result, once its receipt confirms it, else
        a new one sent and awaited here. Returns whether a request is
        current: False, nothing sent, while the RecordMissing hold keeps the
        request back (__dp_request_held)."""
        logger = self.logger

        try:
            self.__set_accepts_reserved_once()
        except Exception as e:
            logger.warning(f"The accept-reserved setting was not recorded ({e}); tried again before the next request")

        pending = self.__dp_request_pending
        if pending is not None:
            self.__dp_request_pending = None
            try:
                receipt = self.__w3.eth.wait_for_transaction_receipt(pending, timeout=RECEIPT_TIMEOUT_SECONDS)
                if receipt.status == 1:
                    logger.info(f"TXID {pending} confirmed!")
                    self.__dp_request_from_receipt(receipt)
                    return True
                logger.warning(f"The DP request sent with the result (TXID {pending}) reverted; sending a new one")
            except Exception as ex:
                logger.warning(f"The DP request sent with the result (TXID {pending}) was not confirmed ({ex}); "
                               f"sending a new one")

        if self.__dp_request_held():
            return False

        max_retries = 20
        retries = 0

        while True:
            try:
                logger.info("Preparing transaction for new DP request")
                time.sleep(self.__network_config.rpc_delay/1000)
                fn, params = self.__dp_request_function()
                unicorn_txn = fn.build_transaction(self.get_transaction_build())
                _hash = self.send_transaction(unicorn_txn)
                logger.info(f"TXID {_hash} pending... ")
                receipt = self.__w3.eth.wait_for_transaction_receipt(_hash, timeout=RECEIPT_TIMEOUT_SECONDS)
                if receipt.status != 1:
                    raise Exception(f"TXID {_hash} reverted with parameters {params[:7]}")
                logger.info(f"TXID {_hash} confirmed!")
                self.__dp_request_from_receipt(receipt)
                return True
            except Exception as ex:
                retries += 1
                logger.warning(f"Warning while adding DP request. Retry {retries}/{max_retries}. Message: {ex}")
                if retries == max_retries:
                    logger.error("Maximum retries reached. Aborting.")
                    raise
                time.sleep(5)


    def cancel_dp_request(self, req):
        """Cancels this node's DP request `req` (utils.bounded_cancel). A
        request no longer AVAILABLE is left as it is: the contract refuses its
        cancel for good. Otherwise at most CANCEL_ATTEMPTS sends a block
        apart, each simulated before it is sent; a request still standing
        after them is logged and cached as abandoned. A status read the RPC
        does not answer counts the request as AVAILABLE. Returns the outcome:
        'cancelled', 'not-available' or 'abandoned'."""
        logger = self.logger
        logger.info(f"Cancelling DP request {req}")
        cancel = self.__etny.functions._cancelDPRequest(int(req))

        def available():
            try:
                return DPRequest(self.__etny.caller()._getDPRequest(int(req))).status == RequestStatus.AVAILABLE
            except Exception as e:
                logger.warning(f"DP request {req}: its status was not read ({e}); the cancel goes on")
                return True

        def simulate():
            try:
                cancel.call({'from': self.__address})
                return True
            except Exception as e:
                logger.warning(f"DP request {req}: the cancel simulation failed ({revert_reason(e) or e})")
                return False

        def send():
            try:
                time.sleep(self.__network_config.rpc_delay / 1000)
                _hash = self.send_transaction(cancel.build_transaction(self.get_transaction_build()))
                logger.info(f"TXID {_hash} pending... ")
                receipt = self.__w3.eth.wait_for_transaction_receipt(_hash, timeout=RECEIPT_TIMEOUT_SECONDS)
                if receipt.status == 1:
                    logger.info(f"TXID {_hash} confirmed!")
                    return True
                logger.warning(f"DP request {req}: the cancel reverted (TXID {_hash})")
            except Exception as e:
                logger.warning(f"Unable to cancel DP request {req}: {e}")
            return False

        def wait():
            time.sleep(self.__network_config.block_time)

        outcome = bounded_cancel(available, simulate, send, wait)
        if outcome == 'cancelled':
            logger.info(f"DP request {req} cancelled successfully!")
        elif outcome == 'not-available':
            logger.info(f"DP request {req} is not AVAILABLE; nothing to cancel")
        else:
            logger.warning(f"DP request {req} was not cancelled in {CANCEL_ATTEMPTS} attempts; abandoned")
            self.dpreq_cache.add(req)
        return outcome

    def __fetch_order_objects(self, order_id, image_hashes, artefact_hashes):
        """Downloads an order's image tree and compose, then its challenge,
        payload and input. On a network with matching the node keeps trying
        until fetchTrySeconds have passed since the order's approval in
        chain time (7.14, D85: a closure sooner is charged whatever the
        validators hold): after each attempt that fails it reads the
        validators' IPFS nodes again and connects to each before the next.
        False once the objects are not all held at the end of that time.
        Content the node refuses (utils.ArchiveRefused) is raised at once,
        with no further attempt and no wait."""
        def fetched():
            return (self.storage.download_many(image_hashes, attempts=5, delay=3)
                    and self.storage.download_many(artefact_hashes, attempts=5, delay=3, artefacts=True))
        if fetched():
            return True
        params = self.__matching.params() if self.__matching is not None else None
        if params is None:
            return False
        approved_at = int(self.__etny.caller().orderApprovedAt(int(order_id))) or int(time.time())
        while not matching_rules.fetch_closure_due(self.__w3.eth.get_block('latest').timestamp, approved_at,
                                                   params.fetchTrySeconds):
            if stop_event.wait(5):
                return False
            self.__last_ipfs_peer_sync_at = 0
            self.__maybe_sync_ipfs_peers()
            if fetched():
                return True
        self.logger.info(f"Order {order_id}: its objects were not fetched {params.fetchTrySeconds} s after its "
                         f"approval")
        return False

    def ipfs_timeout_cancel(self, order_id):
        result = 'Error: cannot download files from IPFS'
        self.add_result_to_order(order_id, result)


    def calculate_reward(self):
        """Logs the node's payout for the order just closed: on a recorded 2.0
        order the settlement's work plus the chain gas repaid (the reader's
        settlementOf, what validate transfers to the node), with the
        settlement line; on a legacy order the DO request's price less the
        network and enclave fees of the network's reward type."""
        logger = self.logger

        [order_id, order] = self._getOrder()

        settlement = None
        line = None
        if self.__reader is not None:
            try:
                settlement = self.__reader.caller().settlementOf(int(order_id))
            except Exception as e:
                logger.info(f"Order {order_id}: its settlement was not read ({e})")
            else:
                line = settlement_line(order_id, settlement)
        reward_wei = settlement_reward_wei(settlement) if settlement is not None else None
        if reward_wei is not None:
            reward = f"{reward_wei / 10 ** 18:.4f}"
        else:
            do_req = DORequest(self.__etny.caller()._getDORequest(order.do_req))
            if self.__network_config.reward_type == 1:
                total_amount = do_req.price * do_req.duration
                network_fee = total_amount * self.__network_config.network_fee / 100
                enclave_fee = total_amount * self.__network_config.enclave_fee / 100
                operator_fee = total_amount - network_fee - enclave_fee
                reward = round(operator_fee, 2)
            elif self.__network_config.reward_type == 2:
                total_amount = do_req.price * do_req.duration
                base_amount = (total_amount * 100) / ( 100 + self.__network_config.network_fee + self.__network_config.enclave_fee )
                network_fee = base_amount * self.__network_config.network_fee / 100
                enclave_fee = base_amount * self.__network_config.enclave_fee / 100
                operator_fee = total_amount - network_fee - enclave_fee
                reward = round(operator_fee, 2)

        logger.info("***")
        logger.info(f"Reward: {reward} {self.__network_config.token_name}. You’ve earned it. ")
        logger.info("***")

        # A recorded 2.0 order's settlement (the reader's settlementOf): the
        # hours billed, the work, the fees, the chain gas repaid and the
        # client's refund.
        if line is not None:
            logger.info(line)

        if self.__network_config.network_type == "MAINNET":
            logger.info(f"HODL your {self.__network_config.token_name} for long-term growth. Payout after validation.")

    def process_order(self, order_id, metadata=None):
        """Runs order `order_id` (__run_order); a run that raises releases the
        order's gas ledger and handover state (__release_order_handover), so
        a reserved order whose run failed holds neither the SIGHUP handler
        nor the idle tick's exit."""
        try:
            self.__run_order(order_id, metadata)
        except BaseException:
            self._order_ledger = None
            self.__release_order_handover()
            raise

    def __run_order(self, order_id, metadata=None):
        logger = self.logger


        logger.debug(f"Processing order {order_id}")

        try:
            with open(self.cache_config.process_orders_cache_filepath, 'r') as openfile:
                self.process_order_data = json.load(openfile)
        except Exception as e:
            pass
         
        if not self.process_order_data or self.process_order_data["order_id"] != order_id:
            self.process_order_data["order_id"] = order_id
            self.process_order_data["process_order_retry_counter"] = 0

        if not metadata:
            while True:
                try:
                    time.sleep(self.__network_config.rpc_delay/1000)
                    order = Order(self.__etny.caller()._getOrder(order_id))
                    metadata = self.__etny.caller()._getDORequestMetadata(order.do_req)
                    break
                except Exception as e:
                    logger.warning(f"Unable to get order metadata: {e}")
                    logger.warning("Retrying")
                    timeout_in_seconds = int(self.__network_config.block_time) - 1.3
                    time.sleep(timeout_in_seconds)

        # A recorded order whose gas price cap is 0 reimburses none of its
        # relayed transactions (gas_ledger.cap_refuses_start): it is logged
        # and not started.
        if gas_ledger.cap_refuses_start(self.__read_order_terms(order_id)):
            logger.error(f"Order {order_id}: its recorded gasPriceCapWei is 0; the order is not started")
            return

        self.__send_order_started(order_id)

        # Backstop to the DO-request filter, for an order this node holds but
        # cannot run, such as one resumed after a restart whose integration
        # tests no longer pass: closed with a refusal rather than left
        # PROCESSING. The failed tests that decide its trustedzone run once
        # more first, so a test that failed in transit does not cost an order
        # the platform runs.
        refusal = self.__trustedzone_refusal(metadata[1])
        if refusal and self.__requested_trustedzone(metadata[1]) in self.__trustedzones:
            self.__retest_requirement(self.__requested_trustedzone(metadata[1]))
            refusal = self.__trustedzone_refusal(metadata[1])
        if refusal:
            logger.error(f"Refusing order {order_id}: {refusal}")
            self.add_result_to_order(order_id, f"[Warn] Order refused by the node: {refusal}")
            return

        if self.process_order_data['process_order_retry_counter'] > 10:
            if metadata[1].startswith('v1:') == 1:
                logger.debug('Building result ')
                result = self.build_result_format_v1("[Warn]",
                                                     f'Too many retries for the current order_id: {order_id}')
                logger.debug(f'Result is: {result}')
                self.add_result_to_order(order_id, result)
                return

            else:
                logger.debug('Building result ')
                logger.warn('Too many retries for the current order_id: %d', order_id)
                logger.info('Adding result to order')
                result_msg='[Warn] Order execution failed more than 10 times'
                self.add_result_to_order(order_id, result_msg)
                return

        self.process_order_data['process_order_retry_counter'] += 1
        json_object = json.dumps(self.process_order_data, indent=4)
        with open(self.cache_config.process_orders_cache_filepath, "w") as outfile:
            outfile.write(json_object)

        try:
            version = 0
            if metadata[1].startswith('v3:'):
                version = 3
                [v3, enclave_image_hash, enclave_image_name, docker_compose_hash, challenge_hash, public_cert] = metadata[
                    1].split(':')
                 
        except Exception as e:
            pass

        logger.debug(f'Running version v{version}')
        if version == 3:
            try:
                logger.debug(f"Downloading IPFS Image: {enclave_image_hash}")
                logger.debug(f"Downloading IPFS docker yml file: {docker_compose_hash}")
                logger.debug(f"Downloading IPFS Payload Hash: {metadata[2]}")
                logger.debug(f"Downloading IPFS FileSet Hash: {metadata[3]}")
                logger.debug(f"Downloading IPFS Challenge Hash: {challenge_hash}")
            except Exception as e:
                logger.info(str(e))

            payload_hash = metadata[2].split(':')[1]
            input_hash = metadata[3].split(':')[1]
            # The image tree and the compose come from the image's publisher
            # and the registry's mirrors; the challenge, the code and the
            # input were just delivered to the public intake, which the
            # gateway serves (Storage.download_artefact).
            image_hashes = [enclave_image_hash, docker_compose_hash]
            artefact_hashes = [challenge_hash, payload_hash]
            if input_hash is not None and len(input_hash) > 0:
                artefact_hashes.append(input_hash)

            if self.process_order_data['process_order_retry_counter'] <= 10:
                logger.info(f"Fetching task data for DO Request {order.do_req} from IPFS.")
                try:
                    fetched = self.__fetch_order_objects(order_id, image_hashes, artefact_hashes)
                except ArchiveRefused as refused:
                    # Content the node refuses (utils.regular_members) closes
                    # the order at once with a refusal, as a refused challenge
                    # does below. The field named is the first, in the order
                    # the fetches ask them, whose CID is the refused one.
                    fields = ((enclave_image_hash, "image tree (metadata1 field 1)"),
                              (docker_compose_hash, "compose (metadata1 field 3)"),
                              (challenge_hash, "challenge (metadata1 field 4)"),
                              (payload_hash, "code (metadata2 field 1)"), (input_hash, "input (metadata3 field 1)"))
                    refusal = f"its {next(name for cid, name in fields if cid == refused.cid)} names content the node refuses"
                    logger.error(f"Refusing order {order_id}: {refusal} ({refused})")
                    self.add_result_to_order(order_id, f"[Warn] Order refused by the node: {refusal}")
                    return
                if not fetched:
                    logger.info("Cannot download data from IPFS, cancelling processing")
                    self.ipfs_timeout_cancel(order_id)
                    self.dpreq_cache.add(order.dp_req)
                    return
            else:
                # The run that fetches nothing uses what earlier runs fetched
                # only as regular files and directories: reusable_entry
                # removes an entry of another kind as itself.
                for cid in image_hashes + artefact_hashes:
                    reusable_entry(f'{self.cache_config.base_path}/{cid}')

            # The challenge's stored bytes, nothing trimmed, cut or changed,
            # are the value of ETNY_CLIENT_CHALLENGE in the order's .env only
            # where they hold clause 1 of the validators' form of a stored
            # challenge (utils.order_challenge). Any other bytes close the
            # order with a refusal, as the check of its trustedzone above
            # closes one, before docker is asked anything for the order and
            # before anything of it is written into a bucket or an .env.
            challenge_file = f'{self.cache_config.base_path}/{challenge_hash}'
            challenge_content, refusal = order_challenge(self.read_file(challenge_file))
            if refusal:
                logger.error(f"Refusing order {order_id}: {refusal}")
                self.add_result_to_order(order_id, f"[Warn] Order refused by the node: {refusal}")
                return

            payload_file = f'{self.cache_config.base_path}/{payload_hash}'
            if input_hash is not None and len(input_hash) > 0:
                input_file = f'{self.cache_config.base_path}/{input_hash}'
                logger.info(f'input hash is not none: {input_file}')
            else:
                input_file = None


            os.chdir(self.cache_config.base_path)

            logger.info("Task preloaded. Preparing docker environment")
            run_subprocess(
                ['docker-compose', '-f', f'../docker/docker-compose-swift-stream.yml', 'up', '-d', 'swift-stream'],
                logger)

            docker_compose_file = f'{self.cache_config.base_path}/{docker_compose_hash}'
            bucket_name = order_bucket_name(enclave_image_name, v3)
            logger.debug(f'Preparing prerequisites for {v3}')
            self.build_prerequisites_v3(bucket_name, order_id, payload_file, input_file,
                                        docker_compose_file, challenge_content)

            while True:
               try:
                   order = Order(self.__etny.caller()._getOrder(order_id))
                   do_req = DORequest(self.__etny.caller()._getDORequest(order.do_req))
                   break
               except Exception as e:
                   logger.warning(f"Unable to fetch order details: {e}")
                   time.sleep(1)

            # The waits are sized from the block that placed the order, so a
            # run resumed after a restart gets what is left of the window, not
            # the duration over again: the placement the PoX recorded (2.0's
            # orderPlacedAt), else the agent's record. An order placed by an
            # agent that did not record its placement gets the duration from
            # now. The gas waits are bounded by the order's end, the enclave
            # waits and the result send by its deadline (utils.order_window).
            placed_at = self.__order_placed_at_on_chain(order_id) or order_placed_at(ORDERS_DIR, order_id)
            order_end, order_deadline = order_window(placed_at, do_req.duration, time.time())
            window = order_deadline - time.time()

            # The order's gas ledger: its terms and the pricing's per-relay
            # gas on a recorded 2.0 order, the network budget otherwise; and
            # its handover state (reserved or not, the window polled at the
            # enclave wait's idle points).
            self.__open_order_ledger(order_id, order_end)
            self.__begin_order_handover(order_id)

            # The waits end early when an enclave container will not finish
            # the task (EnclaveFailed: a CAS refusal, an exit, a container
            # never started), as does the start of the environment when its
            # registry or compose does not come up; the order is then closed
            # below with the reason.
            failure = None
            elapsed_wait1 = elapsed_wait2 = 0
            # The ESR state objects pinned for this order (serve_esr_state_pins).
            self._esr_state_served = {}
            try:
                try:
                    with integration_test_lock:
                        passed = dict(integration_test_passed)
                    self.__start_enclave_environment(
                        enclave_image_hash, candidate_las_names(enclave_image_name, self.__trustedzones, passed))
                    # The enclave reads its ESR state as soon as it is up, and
                    # the started row's confirmation below can take a block:
                    # the state objects are staged first (the waits stage
                    # them again, which costs nothing for an object present).
                    if self.__esr is not None:
                        try:
                            self.stage_esr_state_for_read(bucket_name)
                        except Exception as e:
                            logger.debug(f'[esr-read] staging before the started row skipped: {e}')
                finally:
                    # The waits relay the enclave's transactions from this
                    # wallet; the started row is confirmed before them.
                    self.__confirm_order_started()
                logger.info('Docker environment ready. Execution started in SGX enclave')

                # First wait
                start_wait = time.time()
                status_enclave = self.wait_for_enclave_v2(bucket_name, 'result.txt', window, order_id=order_id)
                elapsed_wait1 = time.time() - start_wait

                # Second wait. Both trustedzones write transaction.txt before
                # result.txt, so the object is found at once after a normal
                # run; a trustedzone still landing its rows and commits (its
                # timeouts suspended through a gas wait) is given the rest of
                # the order's window, and at least 300 s, while its container
                # lives (EnclaveFailed ends the wait).
                start_wait = time.time()
                status_enclave = self.wait_for_enclave_v2(bucket_name, 'transaction.txt',
                                                          max(300, order_deadline - time.time()), order_id=order_id)
                elapsed_wait2 = time.time() - start_wait
            except EnclaveFailed as e:
                failure = str(e)
                status_enclave = False

            total_elapsed_wait = elapsed_wait1 + elapsed_wait2

            if failure is None:
                logger.info('Enclave finished the execution')

            # Pin the ESR state objects the enclave wrote at the end of its run:
            # it writes state.<key>.enc together with result.txt, which ends the
            # wait loop, so an object written after the loop's last poll is
            # pinned here, before the relay puts its pointer on chain.
            if self.__esr is not None:
                try:
                    self.serve_esr_state_pins(bucket_name, time.time() + 60)
                except Exception as e:
                    logger.debug(f'[esr] final state-pin sweep skipped: {e}')

            # Final session sweep: deliver any raced inputs, pin the remaining
            # outputs and broadcast their signed rows (late notices included)
            # before the result transaction goes out, so the notices precede
            # the completion. The rows go before the commits: a session
            # step's commits are relayed once its row's receipt is in.
            try:
                self.__serve_session(bucket_name, order_id)
            except Exception as e:
                logger.debug(f'[session] final sweep skipped: {e}')

            # Relay any ESR state commits the enclave signed for this order. The
            # enclave never pays gas: it stages signed commitFor authorizations
            # (esr.commit.*.json, session.commit.*.json) and the node submits
            # and pays them within the order's gas ledger. (Also runs in-loop
            # during the enclave wait; this is the final sweep.)
            self.__relay_esr_commits(bucket_name, order_id)

            # Pin the signed authorization ledger: the validator fetches it by
            # the CID the trustedzone attested into the result, and invalidates
            # an order whose ledger it cannot fetch. Whether the order made
            # commits is read from the attested result in transaction.txt
            # (fields 5-7: merkleRoot:countByte:ledgerCid); a zero root means
            # no commits, and nothing is fetched or pinned. The staged ledger
            # bytes are checked against the attested CID before they are
            # pinned.
            if self.__esr is not None:
                try:
                    esr_root, esr_cid = '', ''
                    try:
                        ok_tx, tx_raw = self.swift_stream_service.get_file_content(
                            bucket_name, 'transaction.txt')
                        if ok_tx and tx_raw:
                            parsed = parse_transaction_bytes_ut(self.__contract_abi, tx_raw)
                            parts = str(parsed.get('result', '')).split(':')
                            if len(parts) > 6:
                                esr_root, esr_cid = parts[4], parts[6]
                    except Exception as e:
                        logger.debug(f'[esr] could not parse attested result ({e}); '
                                     f'falling back to bucket probe')

                    if esr_root and set(esr_root) == {'0'}:
                        logger.debug(f'[esr] order {order_id}: attested zero ESR '
                                     f'commits -- nothing to pin')
                    else:
                        exists, _m = self.swift_stream_service.is_object_in_bucket(
                            bucket_name, 'esr.authorizations.json')
                        if not exists:
                            if esr_root:
                                logger.error(
                                    f'[esr] order {order_id}: result attests ESR '
                                    f'commits (ledger {esr_cid}) but no staged '
                                    f'ledger exists -- cannot pin; the validator '
                                    f'will fail this order')
                        else:
                            ok, ledger_raw = self.swift_stream_service.get_file_content(
                                bucket_name, 'esr.authorizations.json')
                            if ok and ledger_raw:
                                lb = ledger_raw.encode('utf-8') if isinstance(ledger_raw, str) else ledger_raw
                                local_cid = Storage.cidv1_raw(lb)
                                if esr_cid and local_cid != esr_cid:
                                    # The securelock rewrites the file after
                                    # every step while the trustedzone's
                                    # ledger is the records of the rows it
                                    # staged: a step cut by the handover
                                    # window leaves the file ahead of the
                                    # ledger, which the staged rows' .commits
                                    # names rebuild.
                                    lb = self.__rebuild_esr_ledger(bucket_name, order_id, esr_cid, local_cid)
                                if lb is not None:
                                    cidl = self.storage.pin_bytes_deferred(
                                        lb, name=f'esr-ledger-{order_id}.json')
                                    logger.info(f'[esr] pinned authorizations ledger '
                                                f'for order {order_id}: {cidl}')
                except Exception as e:
                    logger.error(f'[esr] ledger pin failed for order {order_id}: {e}')

            if status_enclave == True:
                logger.debug(f'Uploading result to {enclave_image_name}-{v3} bucket')
                status, result_data = self.swift_stream_service.get_file_content(bucket_name, "result.txt")
                if not status:
                    logger.debug(result_data)

                with open(f'{self.order_folder}/result.txt', 'w') as f:
                    f.write(result_data)
                logger.debug(f'[v3] Result file successfully downloaded to {self.order_folder}/result.txt')
                # The CID is computed locally and the result submitted at once;
                # the IPFS add and pin run in the background with their own
                # retries (Storage.pin_bytes_deferred).
                result_hash = self.storage.pin_bytes_deferred(
                    result_data.encode('utf-8') if isinstance(result_data, str) else result_data,
                    name=f'result-{order_id}.txt')
                logger.debug(f'[v3] Result CID {result_hash}; pinning in background')
                logger.debug(f'Result file successfully uploaded to {enclave_image_name}-{v3} bucket')
                logger.debug('Reading transaction from file')
                status, transaction_data = self.swift_stream_service.get_file_content(bucket_name, "transaction.txt")
                if not status:
                   logger.debug(transaction_data)
                logger.debug('Building result for v3')
                result = self.__stored_v3_result(order_id, result_hash, transaction_data)
                logger.debug(f'Result is: {result}')
                # The enclave's result string inside the signed transaction:
                # its task code, and on v5 the relayed commits and their gas
                # (fields 12 and 14), which _addResultToOrderV2 carries
                # verbatim on a recorded 2.0 order.
                task_code = 0
                attested = None
                result_string = None
                try:
                    result_string = parse_transaction_bytes_ut(self.__contract_abi, transaction_data)["result"]
                    attested = result_fields(result_string)
                    task_code = attested.task_code
                except Exception as ex:
                    logger.info(f"Unable to determine the result_code (return code) from transaction data ({ex})")
                sent = self.add_result_to_order(order_id, result, until=order_deadline, after_send=self.__order_result_sent,
                                                order_end=order_end, attested=attested)
                if sent:
                    logger.info("ZK proof added. Task integrity submitted for validation.")
                    self.calculate_reward()
                    self.__matching_note_end(order_id, order.do_req, task_code, result_string)

                if sent and int(task_code) == ResultStatus.EXECVE:
                    logger.info(f"Process EXECVE is still running")

                    total_duration = do_req.duration * 3600
                    remaining_sleep = (remaining_order_seconds(placed_at, do_req.duration) - ORDER_GRACE_SECONDS
                                       if placed_at is not None else total_duration - total_elapsed_wait)

                    logger.info(f"Waiting till the end of execution - {remaining_sleep}")

                    if remaining_sleep > 0:
                        time.sleep(remaining_sleep)
                    else:
                        logger.info(f'No remaining sleep required. Already waited {total_elapsed_wait} seconds.')

            else:
                # The message carries no ':': the result is colon-separated and
                # its readers take the second field.
                message = f"Task execution failed, {failure}" if failure else "Task execution timed out"
                result = self.build_result_format_v3("[WARN]", message)
                self.add_result_to_order(order_id, result, until=order_deadline, after_send=self.__order_result_sent,
                                         order_end=order_end)

            self.dpreq_cache.add(self.__dprequest)
            self.__enclave_environment_down()
            self._order_ledger = None
            self.__end_order_handover()

    # --------------------------------------------- the running order's window

    def __begin_order_handover(self, order_id):
        """Opens the running order's handover state (PHASE-E-PLAN.md E28,
        E34, E35): whether the order is reserved (the broker's
        orderReservation) and its reservation; the window handoverOf answers
        and the role it gives this order, polled at the enclave wait's idle
        points (__handover_tick); as the successor, the predecessor's rows
        spooled, the replays and the fence's state staged at the switch.
        A reserved order is registered for the SIGHUP handler."""
        state = {'order_id': int(order_id), 'reserved': False, 'reservation': None, 'window': None, 'role': None,
                 'head': 0, 'last_poll': 0.0, 'signal_handled': False, 'predecessor': None, 'same_image': None,
                 # The predecessor's inputs: spooled, refused (a digest
                 # mismatch), pending ({seq: InputRow} read from its rows and
                 # not fetched yet), the fetching thread, the rows read.
                 'spooled': set(), 'spool_refused': set(), 'spool_pending': {}, 'spool_thread': None,
                 'spool_rows_seen': 0, 'replays_staged': False,
                 # The fence: the (enclave, key) pairs seen moved after the
                 # bound with the CID resolved for each (None for a key with
                 # no commit at or before the bound), and the head the
                 # (bound, head] range was read to.
                 'fence_ticks': 0, 'fence_done': False, 'fence_staged': set(), 'fence_pairs': {},
                 'fence_scanned_to': None,
                 # supervise sent, and the earliest time of its next try.
                 'supervised': False, 'supervise_after': 0}
        if self.__broker is not None and self.__pox_is_20:
            try:
                found, reservation = self.__broker.caller().orderReservation(int(order_id))
                state['reserved'], state['reservation'] = bool(found), int(reservation)
            except Exception as e:
                self.logger.warning(f"Order {order_id}: orderReservation not read ({e}); taken as a spot order")
        if state['reserved']:
            reserved_orders_running[self.__network] = int(order_id)
            self.logger.info(f"Order {order_id} is reserved (reservation {state['reservation']}); its handover window "
                             f"is read every {HANDOVER_POLL_SECONDS} s")
        self.__order_handover = state

    def __release_order_handover(self):
        """Closes the running order's handover state: the order is no longer
        among the reserved orders running."""
        reserved_orders_running.pop(self.__network, None)
        self.__order_handover = None

    def __end_order_handover(self):
        """Closes the running order's handover state after its result; a
        SIGHUP drain that asked for the exit ends the process here, the
        result posted and the enclaves down."""
        self.__release_order_handover()
        if self.__handover_exit:
            self.logger.info("The handed-over order is done and its enclaves are down; exiting as SIGHUP asked")
            os._exit(0)

    def __in_own_window(self):
        """Whether the running order is the predecessor of a recorded window
        the head has reached: no gas wait holds its relays or result, which
        go at the live price."""
        st = self.__order_handover
        return bool(st and st['role'] == broker.ROLE_PREDECESSOR and st['head'] >= st['window'].from_block)

    def __handover_tick(self, bucket_name, order_id):
        """The enclave wait's handover work at an idle point: the window
        polled every HANDOVER_POLL_SECONDS on a reserved order, a --handover
        request or SIGHUP served, and the successor's spool, replays and
        fence."""
        st = self.__order_handover
        if st is None or st['order_id'] != int(order_id):
            return
        if st['reserved'] and time.time() - st['last_poll'] >= HANDOVER_POLL_SECONDS:
            st['last_poll'] = time.time()
            self.__poll_handover_window(order_id)
        self.__serve_handover_requests(order_id)
        if st['role'] == broker.ROLE_SUCCESSOR:
            try:
                self.__successor_tick(bucket_name, order_id)
            except Exception as e:
                self.logger.warning(f"Order {order_id}: the successor's tick failed ({e}); next tick")

    def __poll_handover_window(self, order_id):
        """Reads handoverOf(order_id) and the head into the handover state;
        a changed window or role is logged."""
        st = self.__order_handover
        try:
            head = int(self.__w3.eth.block_number)
            window = broker.handover_of(self.__broker.caller().handoverOf(int(order_id)))
        except Exception as e:
            self.logger.debug(f"Order {order_id}: handoverOf not read ({e})")
            return
        role = broker.window_role(window, order_id)
        changed = role != st['role'] or (role is not None and (
            st['window'] is None or (window.from_block, window.to_block) != (st['window'].from_block, st['window'].to_block)))
        if changed:
            if role is None:
                self.logger.info(f"Order {order_id}: no handover window recorded")
            else:
                self.logger.info(f"Order {order_id}: handover window: {role} of order {window.predecessor}, blocks "
                                 f"{window.from_block} to {window.to_block}")
        st['window'] = window if role is not None else None
        st['role'] = role
        st['head'] = head

    def __serve_handover_requests(self, order_id):
        """A --handover request in the marker file is answered with the
        announcement or its refusal; SIGHUP announces with the exit asked,
        and exits at once when the order is not reserved or the
        announcement is refused (broker.signal_action)."""
        st = self.__order_handover
        path = str(self.cache_config.handover_request_filepath)
        request = broker.read_handover_request(path)
        if request is not None:
            answer = self.__announce_handover(order_id, request['appoint'], exit_asked=False)
            broker.write_handover_answer(path, answer)
        # The signal is set only while a reserved order runs; the thread of
        # that order drains and exits, an unreserved order of another
        # network runs on.
        if handover_signal.is_set() and st['reserved'] and not st['signal_handled']:
            st['signal_handled'] = True
            if self.__handover_drain:
                self.__handover_exit = True
                self.logger.info("SIGHUP: a handover is announced already; the process exits after the result")
                return
            answer = self.__announce_handover(order_id, '', exit_asked=True)
            if broker.signal_action(st['reserved'], 'refused' in answer) == 'exit':
                self.logger.info(f"SIGHUP: order {order_id} is not handed over ({answer.get('refused')}); exiting")
                os._exit(0)

    def __announce_handover(self, order_id, appoint, exit_asked):
        """requestHandover for the running order (PHASE-E-PLAN.md E28, E29):
        refused (broker.handover_refusal) when the order is not reserved, a
        window is recorded, the cooldown holds or the token balance is below
        the gas deposit; the window (broker.handover_window) from the
        broker's params, the template's handoverTimeOfDay, orderEndSlot, the
        reservation's end and the order's PoX end; the deposit approved to
        the broker, the request simulated and sent. On success the agent
        drains: no next DP request, idle after the result, the exit when
        `exit_asked`. Returns the answer written to the marker file."""
        logger = self.logger
        st = self.__order_handover
        if self.__handover_drain:
            return {'refused': 'a handover is announced already'}
        try:
            if self.__broker is None or not st['reserved']:
                return {'refused': 'the order is not reserved'}
            params = self.__broker_params()
            now = int(time.time())
            self.__poll_handover_window(order_id)
            commitment = broker.commitment_of(self.__broker.caller().commitmentOf(self.__address))
            balance = int(self.__token.caller().balanceOf(self.__address)) if self.__token is not None else 0
            refusal = broker.handover_refusal(True, st['window'], commitment, now, balance, params.handover_gas_deposit_wei)
            if refusal:
                logger.info(f"Order {order_id}: handover not announced: {refusal}")
                return {'refused': refusal}
            successor = broker.appointee(appoint)
            if successor is None:
                return {'refused': f'the appointee {appoint!r} is not an address'}
            head = self.__w3.eth.get_block('latest')
            time_of_day = broker.template_handover_time_of_day(self.__broker.caller().templateOf(st['reservation']))
            end_slot = int(self.__broker.caller().orderEndSlot(int(order_id)))
            res_end = broker.reservation_end(self.__broker.caller().reservationOf(st['reservation']))
            placed_at = self.__order_placed_at_on_chain(order_id)
            order = Order(self.__etny.caller()._getOrder(int(order_id)))
            duration = DORequest(self.__etny.caller()._getDORequest(order.do_req)).duration
            window, reason = broker.handover_window(now, head.number, head.timestamp, params, time_of_day, end_slot,
                                                    res_end, placed_at, duration)
            if window is None:
                logger.info(f"Order {order_id}: handover not announced: {reason}; the order serves to its end window")
                return {'refused': reason}
            deposit = params.handover_gas_deposit_wei
            if int(self.__token.caller().allowance(self.__address, self.__broker.address)) < deposit:
                self.__broker_tx(f"approve({self.__broker.address}, {deposit})",
                                 self.__token.functions.approve(self.__broker.address, int(deposit)))
            receipt = self.__broker_tx(
                f"requestHandover({order_id}, {window.from_block}, {window.to_block}, {successor})",
                self.__broker.functions.requestHandover(int(order_id), int(window.from_block), int(window.to_block),
                                                        self.__w3.to_checksum_address(successor)))
        except Exception as e:
            logger.error(f"Order {order_id}: the handover announcement failed ({e})")
            return {'refused': str(e)}
        self.__handover_drain = True
        drained_networks.add(self.__network)
        self.__handover_exit = self.__handover_exit or exit_asked
        tx = receipt.transactionHash.hex()
        logger.info(f"Order {order_id}: handover announced for blocks {window.from_block} to {window.to_block} (slot "
                    f"{window.slot}, appointee {successor}, TXID {tx}); no next DP request follows the result")
        self.__poll_handover_window(order_id)
        return {'announced': True, 'tx': tx, 'fromBlock': window.from_block, 'toBlock': window.to_block,
                'slot': window.slot}

    def __successor_tick(self, bucket_name, order_id):
        """The successor's work at an idle point (PHASE-E-PLAN.md E34, E35):
        the predecessor's request read once (its trustedzone name against
        this order's), its input ciphertexts spooled as they are served, and
        at the switch (replay.switch_bound once the pinned block reaches the
        bound) the replays staged, the fence's state objects staged and the
        supervise sent past toBlock."""
        st = self.__order_handover
        window = st['window']
        if st['predecessor'] is None:
            predecessor = Order(self.__etny.caller()._getOrder(window.predecessor))
            metadata = self.__etny.caller()._getDORequestMetadata(predecessor.do_req)
            own = Order(self.__etny.caller()._getOrder(int(order_id)))
            own_metadata = self.__etny.caller()._getDORequestMetadata(own.do_req)
            st['predecessor'] = {'order': int(window.predecessor), 'do_req': int(predecessor.do_req),
                                 'dp_req': int(predecessor.dp_req), 'trustedzone': replay.trustedzone_name(metadata[1])}
            st['same_image'] = replay.trustedzone_name(own_metadata[1]) == st['predecessor']['trustedzone']
            self.logger.info(f"Order {order_id}: successor of order {window.predecessor} (DO request {predecessor.do_req}, "
                             f"trustedzone {st['predecessor']['trustedzone'] or 'unknown'}"
                             f"{'' if st['same_image'] else ', another image: its inputs are not replayed'})")
        if st['same_image']:
            self.__spool_predecessor_inputs(order_id)
        if st['replays_staged'] and st['fence_done'] and st['supervised']:
            return
        result_at = self.__etny.caller().orderResultAt(st['predecessor']['order'])
        own_placed_at = self.__order_placed_at_on_chain(order_id)
        switch = replay.switch_bound(window, st['head'], result_at, own_placed_at)
        if switch is None:
            return
        pinned = replay.pinned_block(st['head'])
        if switch.replay_bound is not None and not st['replays_staged'] and pinned >= switch.replay_bound:
            self.__stage_replays(bucket_name, order_id, switch.replay_bound, pinned)
        if switch.kind in (replay.FENCE_TO_BLOCK, replay.FENCE_RESULT_BLOCK) and not st['fence_done'] and pinned >= switch.bound:
            self.__stage_fence_blobs(bucket_name, order_id, switch.bound)
        elif switch.kind == replay.FENCE_NONE:
            st['fence_done'] = True
        if switch.kind == replay.FENCE_TO_BLOCK and not st['supervised']:
            self.__supervise_past_window(order_id)
        elif switch.kind != replay.FENCE_TO_BLOCK:
            st['supervised'] = True

    def __spool_predecessor_inputs(self, order_id):
        """Reads the predecessor's etny-si rows as they appear and fetches
        their ciphertexts by CID off the tick (__spool_pending_inputs, one
        thread at a time), each checked against its digest and kept under
        orders/<id>/replay/<seq> (replay.spooled_input_path) for the switch;
        a row not fetchable yet stays pending for the next thread, one
        contradicting its digest never."""
        st = self.__order_handover
        predecessor = st['predecessor']
        try:
            count = int(self.__etny.caller()._getMetadataCountForRequest(predecessor['do_req']))
        except Exception as e:
            self.logger.debug(f"Order {order_id}: the predecessor's row count was not read ({e})")
            return
        while st['spool_rows_seen'] < count:
            i = st['spool_rows_seen']
            try:
                key, value = self.__etny.caller()._getMetadataValueForRequest(predecessor['do_req'], i)
            except Exception as e:
                self.logger.debug(f"Order {order_id}: the predecessor's row {i} was not read ({e})")
                return
            st['spool_rows_seen'] = i + 1
            if key != replay.SESSION_INPUT_KEY:
                continue
            row = replay.parse_input_row(value)
            if (row is None or row.order_id != predecessor['order'] or row.seq in st['spooled']
                    or row.seq in st['spool_refused'] or row.seq in st['spool_pending']):
                continue
            if os.path.isfile(replay.spooled_input_path(ORDERS_DIR, order_id, row.seq)):
                st['spooled'].add(row.seq)
                continue
            st['spool_pending'][row.seq] = row
        thread = st['spool_thread']
        if st['spool_pending'] and (thread is None or not thread.is_alive()):
            st['spool_thread'] = threading.Thread(target=self.__spool_pending_inputs, args=(order_id,),
                                                  name=f"spool-{order_id}", daemon=True)
            st['spool_thread'].start()

    def __spool_pending_inputs(self, order_id):
        """Fetches the pending predecessor inputs of the order's handover
        state, in seq order, each within config.session_input_fetch_seconds:
        a fetched ciphertext is written to its spool path and the seq moves
        to spooled, one contradicting its digest to refused, one not
        fetchable yet stays pending."""
        st = self.__order_handover
        if st is None or st['order_id'] != int(order_id):
            return
        for seq in sorted(st['spool_pending']):
            row = st['spool_pending'].get(seq)
            if row is None:
                continue
            blob = self.__fetch_predecessor_input(order_id, row)
            if blob is None:
                continue
            if blob is False:
                st['spool_refused'].add(seq)
                st['spool_pending'].pop(seq, None)
                continue
            path = replay.spooled_input_path(ORDERS_DIR, order_id, seq)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                f.write(blob)
            st['spooled'].add(seq)
            st['spool_pending'].pop(seq, None)
            self.logger.info(f"Order {order_id}: spooled the predecessor's input {seq} for its replay")

    def __fetch_predecessor_input(self, order_id, row):
        """The ciphertext of the predecessor's input `row` fetched by its
        CID within config.session_input_fetch_seconds: the bytes, None when
        not fetchable yet, False when they contradict the row's digest."""
        why = pinned_within(self.storage, row.cid, time.monotonic() + config.session_input_fetch_seconds)
        if why:
            self.logger.info(f"Order {order_id}: the predecessor's input {row.seq} ({row.cid}) is not fetchable yet: {why}")
            return None
        try:
            self.storage.download(row.cid)
            with open(os.path.join(self.storage.target, row.cid), 'rb') as fh:
                blob = fh.read()
        except Exception as e:
            self.logger.info(f"Order {order_id}: the predecessor's input {row.seq} ({row.cid}) is not readable yet: {e}")
            return None
        if not replay.digest_matches(blob, row.sha256):
            self.logger.error(f"Order {order_id}: the predecessor's input {row.seq} does not match its on-chain digest; "
                              f"never staged")
            return False
        return blob

    def __output_rows_added(self, order_id, from_block, to_block):
        """OutputRowAdded logs naming `order_id` over [from_block, to_block],
        read in ranges of the network's logs_chunk_blocks."""
        out = []
        for start, stop in block_ranges(from_block, to_block, self.__network_config.logs_chunk_blocks):
            out.extend(self.__etny.events.OutputRowAdded().get_logs(
                argument_filters={'orderId': int(order_id)}, from_block=start, to_block=stop))
        return out

    def __stage_replays(self, bucket_name, order_id, bound, at_block):
        """Stages the predecessor's unanswered inputs as session.replay.<seq>
        at the switch (replay.replay_set): the OutputRowAdded logs after
        `bound` up to `at_block`, the predecessor's rows read pinned at
        `at_block`, the certificates the image registry holds for its
        trustedzone name (replay.registry_certificates) and the task wallet
        its etny-sw row attests in a form the network admits (the statement
        form alone where the pricing names a PoxMatching,
        replay.wallet_attested_by). The rows are read here; the ciphertexts go
        into the bucket off the tick (__stage_replay_blobs): a spooled one is
        staged, one not spooled is fetched once more and left unstaged when
        that fails. A predecessor of another trustedzone image stages
        nothing."""
        st = self.__order_handover
        predecessor = st['predecessor']
        logger = self.logger
        if not st['same_image']:
            logger.info(f"Order {order_id}: the predecessor ran another trustedzone image; no replay is staged")
            st['replays_staged'] = True
            return
        logs = self.__output_rows_added(predecessor['order'], bound + 1, at_block)
        caller = self.__etny.caller(block_identifier=int(at_block))
        input_values = []
        for i in range(int(caller._getMetadataCountForRequest(predecessor['do_req']))):
            key, value = caller._getMetadataValueForRequest(predecessor['do_req'], i)
            if key == replay.SESSION_INPUT_KEY:
                input_values.append(value)
        output_rows, wallet_values = [], []
        for i in range(int(caller._getMetadataCountForDPRequest(predecessor['dp_req']))):
            key, value = caller._getMetadataValueForDPRequest(predecessor['dp_req'], i)
            if key == replay.SESSION_OUTPUT_KEY:
                output_rows.append((i, value))
            elif key == replay.SESSION_WALLET_KEY:
                wallet_values.append(value)
        registry = self.__image_registry.caller()
        certs = replay.registry_certificates(registry.trustedZoneVersionsHash,
                                             registry.getTrustedZoneImageCertPublicKey, predecessor['trustedzone'])
        wallet = replay.attested_wallet(wallet_values, predecessor['order'], certs, self.__matching_network)
        rows = replay.replay_set(predecessor['order'], input_values, output_rows, wallet, replay.first_late_row(logs))
        logger.info(f"Order {order_id}: predecessor {predecessor['order']} at block {at_block}: {len(input_values)} input "
                    f"row(s), {len(output_rows)} output row(s), wallet {wallet or 'unattested'}, {len(rows)} to replay")
        st['replays_staged'] = True
        if rows:
            threading.Thread(target=self.__stage_replay_blobs, args=(bucket_name, order_id, rows),
                             name=f"replay-stage-{order_id}", daemon=True).start()

    def __stage_replay_blobs(self, bucket_name, order_id, rows):
        """Writes the replay set's ciphertexts into the bucket as
        session.replay.<seq>: a spooled one from its file, one not spooled
        fetched now (__fetch_predecessor_input) and left unstaged when that
        fails."""
        staged = 0
        for row in rows:
            path = replay.spooled_input_path(ORDERS_DIR, order_id, row.seq)
            if os.path.isfile(path):
                with open(path, 'rb') as f:
                    blob = f.read()
            else:
                blob = self.__fetch_predecessor_input(order_id, row)
                if not blob:
                    self.logger.warning(f"Order {order_id}: the predecessor's input {row.seq} is not staged for its "
                                        f"replay; the trustedzone answers it SESSION_REPLAY_UNAVAILABLE")
                    continue
            self.swift_stream_service.put_file_content(bucket_name, f"{replay.REPLAY_OBJECT_PREFIX}{row.seq}", '',
                                                       io.BytesIO(blob))
            staged += 1
        self.logger.info(f"Order {order_id}: {staged} of {len(rows)} replay input(s) staged")

    def __state_committed_before(self, bound, logs_after):
        """replay.fence_state_cids of the pairs `logs_after` name, over the
        StateCommitted logs at or before `bound` scanned backwards in ranges
        of the network's logs_chunk_blocks until every pair has its CID or
        config.esr_scan_lookback_blocks are read."""
        moved = {replay.log_pair(log) for log in logs_after}
        collected = []
        to = int(bound)
        floor = max(0, int(bound) - config.esr_scan_lookback_blocks)
        cids = {}
        while to >= floor:
            start = max(floor, to - self.__network_config.logs_chunk_blocks + 1)
            collected.extend(self.__esr_state_committed_logs(start, to))
            cids = replay.fence_state_cids(logs_after, collected, bound)
            if moved <= set(cids):
                break
            to = start - 1
        return cids

    def __stage_fence_blobs(self, bucket_name, order_id, bound):
        """Stages the state objects the securelock's fence reads
        (PHASE-E-PLAN.md E35): for every (enclave, key) a StateCommitted log
        names after `bound`, the CID of its last commit at or before it
        (replay.fence_state_cids), written as state.<cid>.enc from the pins
        here or fetched from the network (utils.staging_plan). Repeated at
        each tick until a state.fence.*.cid object appears in the bucket or
        FENCE_STAGE_TICKS pass; each tick reads the logs since the last one
        and resolves the pairs they name for the first time, once each (a
        key with no commit at or before the bound resolves to nothing)."""
        st = self.__order_handover
        if self.__esr is None:
            st['fence_done'] = True
            return
        st['fence_ticks'] += 1
        try:
            names = self.swift_stream_service.list_object_names(bucket_name) or []
        except Exception as e:
            self.logger.debug(f"Order {order_id}: bucket not listed for the fence ({e})")
            names = []
        if replay.fence_objects_present(names) or st['fence_ticks'] > FENCE_STAGE_TICKS:
            self.logger.info(f"Order {order_id}: the fence's state staging is done "
                             f"({'the securelock published a fenced key' if replay.fence_objects_present(names) else f'{FENCE_STAGE_TICKS} ticks passed'}); "
                             f"{len(st['fence_staged'])} object(s) staged")
            st['fence_done'] = True
            return
        scanned_to = int(bound) if st['fence_scanned_to'] is None else st['fence_scanned_to']
        if st['head'] <= scanned_to:
            return
        logs_after = self.__esr_state_committed_logs(scanned_to + 1, st['head'])
        st['fence_scanned_to'] = st['head']
        new_logs = [log for log in logs_after if replay.log_pair(log) not in st['fence_pairs']]
        if not new_logs:
            return
        found = self.__state_committed_before(bound, new_logs)
        for log in new_logs:
            st['fence_pairs'][replay.log_pair(log)] = found.get(replay.log_pair(log))
        cids = {cid for cid in found.values()} - st['fence_staged']
        if not cids:
            return
        local, remote = staging_plan(cids, self.storage.is_pinned, self.__esr_fetch_deferrals)
        for cid in local:
            self.__stage_esr_object(bucket_name, cid)
        if remote:
            threading.Thread(target=self.__stage_esr_objects_from_network, args=(bucket_name, remote),
                             name=f"fence-stage-{bucket_name}", daemon=True).start()
        st['fence_staged'] |= cids
        self.logger.info(f"Order {order_id}: fence at block {bound}: {len(cids)} historical state object(s) staged "
                         f"({len(local)} pinned here, {len(remote)} fetched, within {FENCE_STAGE_SECONDS} s)")

    def __supervise_past_window(self, order_id):
        """supervise(reservation) once toBlock passed without the
        predecessor's result inside the window and the assigned broker's
        grace is out (broker.supervise_decision 'window'), the pre-flight
        answering acted; sent once. A pre-flight that fails or answers acted
        false is tried again HANDOVER_POLL_SECONDS later, while the window
        stays passed without a result."""
        st = self.__order_handover
        now = int(time.time())
        if now < st['supervise_after']:
            return
        params = self.__broker_params()
        reservation = st['reservation']
        next_due = int(self.__broker.caller().nextDue(reservation))
        if broker.supervise_decision('window', next_due, params.broker_grace_seconds, now, False, None) != 'send':
            return
        fn = self.__broker.functions.supervise(int(reservation))
        try:
            acted = bool(fn.call({'from': self.__address}))
        except Exception as e:
            self.logger.debug(f"Order {order_id}: supervise({reservation}) pre-flight failed ({e}); tried again in "
                              f"{HANDOVER_POLL_SECONDS} s")
            st['supervise_after'] = now + HANDOVER_POLL_SECONDS
            return
        if broker.supervise_decision('window', next_due, params.broker_grace_seconds, now, False, acted) != 'send':
            st['supervise_after'] = now + HANDOVER_POLL_SECONDS
            return
        st['supervised'] = True
        try:
            self.__broker_tx(f"supervise({reservation})", fn, keeper=True)
            self.logger.info(f"Order {order_id}: supervise sent for reservation {reservation}: the window passed without "
                             f"the predecessor's result")
        except Exception as e:
            self.logger.info(f"Order {order_id}: supervise({reservation}) failed ({e})")

    def __order_placed_at_on_chain(self, order_id):
        """The placement time the 2.0 PoX recorded for `order_id`
        (orderPlacedAt); 0 on a legacy PoX, for an order it did not record
        and when the read fails."""
        if not self.__pox_is_20:
            return 0
        try:
            return int(self.__etny.caller().orderPlacedAt(int(order_id)))
        except Exception as e:
            self.logger.debug(f"Order {order_id}: orderPlacedAt not read ({e})")
            return 0

    def __read_order_terms(self, order_id):
        """gas_ledger.order_terms of orderTerms(order_id) on a 2.0 PoX; None
        on legacy, for an order without terms and when the read fails."""
        if not self.__pox_is_20:
            return None
        try:
            return gas_ledger.order_terms(self.__etny.caller().orderTerms(int(order_id)))
        except Exception as e:
            self.logger.warning(f"Order {order_id}: orderTerms not read ({e})")
            return None

    def __open_order_ledger(self, order_id, order_end):
        """Opens the gas ledger of `order_id` (gas_ledger.OrderGasLedger,
        persisted in orders/<id>/relay.json and reloaded by a resumed order):
        the order's terms and the pricing's params() on a recorded 2.0 order,
        the network's relay budget otherwise; `order_end` bounds its gas
        waits. The budget is logged once."""
        params = None
        terms = self.__read_order_terms(order_id)
        if terms is not None and self.__pricing is not None:
            try:
                params = gas_ledger.pricing_params(self.__pricing.caller().params())
            except Exception as e:
                self.logger.warning(f"Order {order_id}: pricing params not read ({e}); the relay budget applies")
        ledger = gas_ledger.OrderGasLedger(order_id, terms, params, self.__network_config.esr_relay_gas_budget_wei,
                                           path=order_relay_ledger_path(ORDERS_DIR, order_id), order_end=order_end)
        self._order_ledger = ledger
        self.logger.info(ledger.budget_line())
        return ledger

    def __order_ledger(self, order_id):
        """The running order's ledger, opened for `order_id` when none is."""
        if self._order_ledger is None or self._order_ledger.order_id != int(order_id):
            self.__open_order_ledger(order_id, None)
        return self._order_ledger

    def __ledger_refresh_terms(self, ledger):
        """Re-reads a recorded order's terms into its ledger, where a
        ChainFeeIncreased raise lands: when a relay was refused, and every
        HANDOVER_POLL_SECONDS while a gas wait holds (__gas_wait_active), the
        cadence the trustedzone re-reads orderTerms at."""
        terms = self.__read_order_terms(ledger.order_id)
        if terms is not None:
            ledger.set_terms(terms, time.time())

    def __gas_wait_active(self, ledger):
        """Whether the order's relays and result wait for gas
        (gas_ledger.gas_wait_active over the latest block): a recorded 2.0
        order on an EIP-1559 chain whose base fee plus the pricing's priority
        fee is above the order's cap, before the order's end. A wait that
        holds re-reads the terms when they are HANDOVER_POLL_SECONDS old and
        judges the block against the cap they carry, so a raised cap ends
        the wait as it ends the trustedzone's."""
        if not ledger.recorded or not getattr(self.__network_config, 'eip1559', False):
            return False
        try:
            base_fee = self.__w3.eth.get_block('latest').get('baseFeePerGas')
        except Exception as e:
            self.logger.debug(f"order {ledger.order_id}: the latest block was not read for the gas wait ({e})")
            return False
        now = time.time()
        active = gas_ledger.gas_wait_active(base_fee, ledger.params.priority_fee_wei, ledger.cap_wei,
                                            now, ledger.order_end, in_window=self.__in_own_window())
        if active and ledger.terms_stale(now, HANDOVER_POLL_SECONDS):
            self.__ledger_refresh_terms(ledger)
            active = gas_ledger.gas_wait_active(base_fee, ledger.params.priority_fee_wei, ledger.cap_wei,
                                                now, ledger.order_end, in_window=self.__in_own_window())
        return active

    def __gas_wait_holds(self, ledger, label):
        """True, logged once per stretch, while the order's gas wait holds
        for the relay `label`."""
        if not self.__gas_wait_active(ledger):
            if ledger.gas_wait_logged:
                self.logger.info(f"order {ledger.order_id}: gas wait over; relaying again")
                ledger.gas_wait_logged = False
            return False
        if not ledger.gas_wait_logged:
            ledger.gas_wait_logged = True
            self.logger.info(f"order {ledger.order_id}: gas wait: the base fee plus the priority fee is above the "
                             f"order's cap of {ledger.cap_wei} wei/gas; {label} is held until it falls or the order ends")
        return True

    def __relay_fee(self, ledger):
        """(price per gas, fee fields) of a row or commit of the order: the
        cap-bounded EIP-1559 fields (gas_ledger.capped_fee_fields) on a
        recorded 2.0 order before its end, today's fields (__esr_fee)
        otherwise and inside the own handover window, where the closing
        rows, commits and result go at the live price whatever the cap."""
        if (ledger.recorded and ledger.cap_wei and getattr(self.__network_config, 'eip1559', False)
                and not self.__in_own_window()
                and (ledger.order_end is None or time.time() < ledger.order_end)):
            return gas_ledger.capped_fee_fields(
                ledger.cap_wei, ledger.params.priority_fee_wei,
                self.__w3.to_wei(self.__network_config.max_fee_per_gas, self.__network_config.gas_price_measure))
        return self.__esr_fee()

    def __rebuild_esr_ledger(self, bucket_name, order_id, esr_cid, staged_cid):
        """The ESR ledger of a session whose staged esr.authorizations.json
        (`staged_cid`) is not the attested one (`esr_cid`): the records of
        the session.commit files the staged rows' .commits objects name, in
        row order (utils.ledger_rebuild), as bytes when their CIDv1 is the
        attested one; None, logged, otherwise. An esr.commit file is never
        part of it."""
        ledger = self.__order_ledger(order_id)
        contents = []
        for seq in sorted(ledger.rows_landed):
            for name in ledger.commits_by_row.get(seq, []):
                if not name.startswith('session.commit.'):
                    continue
                ok, raw = self.swift_stream_service.get_file_content(bucket_name, name)
                if not ok or not raw:
                    self.logger.error(f"[esr] order {order_id}: staged ledger ({staged_cid}) does not match the attested "
                                      f"CID ({esr_cid}) and {name} is not staged; nothing is pinned")
                    return None
                contents.append(raw.decode('utf-8') if isinstance(raw, bytes) else str(raw))
        rebuilt = ledger_rebuild(contents).encode('utf-8')
        rebuilt_cid = Storage.cidv1_raw(rebuilt)
        if rebuilt_cid != esr_cid:
            self.logger.error(f"[esr] order {order_id}: staged ledger ({staged_cid}) does not match the attested CID "
                              f"({esr_cid}), nor does the ledger rebuilt from the {len(contents)} staged record(s) "
                              f"({rebuilt_cid}); refusing to pin mismatched bytes")
            return None
        self.logger.info(f"[esr] order {order_id}: the ledger rebuilt from the staged rows' {len(contents)} record(s) "
                         f"is the attested one; the staged file was ahead of it")
        return rebuilt

    def __placement_time_from_chain(self, order_id, duration_hours):
        """The timestamp of the block in which this node placed `order_id`:
        the _placeOrderEV it emitted for the order (utils.placement_block_of),
        looked for over the blocks of the order's window and grace plus
        PLACEMENT_LOOKBACK_MARGIN_BLOCKS, read in ranges of the network's
        logs_chunk_blocks. None when no such event is there, the placement
        being older than the window. Raises when the chain cannot be read."""
        latest = int(self.__w3.eth.block_number)
        span = int((duration_hours * 3600 + ORDER_GRACE_SECONDS) / int(self.__network_config.block_time))
        logs = []
        for start, stop in block_ranges(latest - span - PLACEMENT_LOOKBACK_MARGIN_BLOCKS, latest,
                                        self.__network_config.logs_chunk_blocks):
            logs.extend(self.__etny.events._placeOrderEV().get_logs(
                from_block=start, to_block=stop, argument_filters={'_from': self.__address}))
        block = placement_block_of(logs, order_id)
        if block is None:
            return None
        return int(self.__w3.eth.get_block(block).timestamp)

    def __enclave_compose_env(self):
        """The environment of a docker-compose run on an order's or an
        integration test's compose, self.order_docker_compose_file
        (utils.enclave_compose_env): the process's own with ETNY_SCONE_QUEUES,
        which the composes of the SDKs and of the trustedzone templates
        substitute into SCONE_QUEUES of the trustedzone and the securelock,
        at the count of this node's CPUs under this network's PoX
        generation."""
        return enclave_compose_env(self.__number_of_cpus, legacy=not self.__pox_is_20)

    def __enclave_environment_down(self):
        """Removes the enclave containers __start_enclave_environment brought
        up with their compose, self.order_docker_compose_file, unless they
        are removed already. Run once an order's result is sent and when an
        order fails: a container left running holds EPC memory and CPU until
        the next order removes it."""
        if not self.__enclave_up:
            return
        self.__enclave_up = False
        self.logger.debug('Cleaning up SecureLock and TrustedZone containers.')
        run_subprocess(['docker-compose', '-f', self.order_docker_compose_file, 'down'], self.logger,
                       env=self.__enclave_compose_env())

    def __order_result_sent(self, transaction):
        """Runs once an order's result transaction is in the pool, while its
        receipt is awaited: the next DP request is sent with the nonce after
        the result's, so the two are mined together (__send_dp_request), and
        the order's enclave containers are removed (__enclave_environment_down).
        A DP request not sent here is sent by add_dp_request; none is sent
        after a handover announced for the order (the agent drains)."""
        if self.__handover_drain:
            self.logger.info("No next DP request: a handover was announced for this order")
        else:
            try:
                self.__send_dp_request(int(transaction['nonce']) + 1)
            except Exception as e:
                self.logger.info(f"The next DP request was not sent with the result ({e}); it is sent after it")
        self.__enclave_environment_down()

    def __start_enclave_environment(self, enclave_image_hash, trustedzones=()):
        """Starts the enclave environment of the order whose compose is
        self.order_docker_compose_file. The previous order's enclave containers
        are removed. The compose's images (utils.compose_images) come from
        docker's own copy of the image tree `enclave_image_hash` when it holds
        one under the tags utils.tree_image_tag gave them after an earlier
        pull (__enclave_images_tagged): the tags are pointed at the names the
        compose uses and nothing is pulled. Otherwise a docker registry serving
        the tree on localhost:5000 is run, the compose pulls its images from
        it, and the pulled images are tagged for the tree. Docker keeps the
        images of the config.enclave_image_trees_kept trees run most recently
        (utils.record_enclave_image_tree); the tags of the trees beyond those
        are removed and the layers only they held pruned once the compose is
        up (__drop_enclave_images). A tree's images are some 8 GB and their
        pull from the local registry takes minutes, so a node that alternates
        between a few trees pulls each once. REGISTRY_IMAGE is pulled from
        Docker Hub once per node: Docker Hub rate-limits anonymous pulls per
        IPv4 address, and nodes behind one address share the allowance. The
        compose's services other than the securelock are started first; the
        securelock once the trustedzone's enclave is created or after
        config.enclave_start_stagger_seconds (utils.await_enclave_runtime), so
        the two enclaves are not created through the EPC at the same time.
        An order runs the LAS of the first trustedzone of `trustedzones`
        (names, the order's own first, then those with its platform
        requirement; utils.candidate_las_names) whose tested LAS docker
        holds (utils.passed_las_tag, kept with the las service block of the
        tested tree by __run_integration_test and __tested_las_kept): the
        compose's las service takes that block's entrypoint and command and
        the LAS image name is pointed at the tested image. The tree's own LAS
        runs otherwise, and for the integration test, which passes no names;
        every las service starts the LAS bound to IPv4, a service without an
        entrypoint and command taking the templates' (utils.las_start_to_apply,
        LAS_TEMPLATE_START). The LAS is in no enclave's measurement. Every
        docker-compose run on the compose (pull, down, up) takes the
        environment of __enclave_compose_env. Raises EnclaveFailed when the
        registry, the pull or the compose fails, with the failing command's
        error."""
        logger = self.logger
        base_path = str(self.cache_config.base_path)
        for name in (ENCLAVE_SECURELOCK, ENCLAVE_TRUSTEDZONE, ENCLAVE_LAS):
            run_subprocess(['docker', 'rm', '-f', name], logger)
        os.chdir(base_path)
        images = compose_images(self.order_docker_compose_file)
        las = las_image(images)
        tested = self.__tested_las(las, trustedzones) if las is not None else None
        if las is not None:
            tested_start = las_start_lines(self.__tested_las_block(tested[0])) if tested is not None else []
            start = las_start_to_apply(compose_service_block(self.order_docker_compose_file, ENCLAVE_LAS),
                                       tested_start)
            if start:
                with open(self.order_docker_compose_file) as fh:
                    text = fh.read()
                with open(self.order_docker_compose_file, 'w') as fh:
                    fh.write(compose_with_las_start(text, start))
            if tested is not None:
                logger.info(f"The LAS of {tested[0]}'s tested tree runs this order's enclaves ({tested[1]}"
                            f"{', started as that tree starts it' if tested_start else ''})")
            elif start:
                logger.info("The las service of this tree starts the LAS bound to IPv4 (utils.las_start_to_apply)")
        tagged = self.__enclave_images_tagged(images, enclave_image_hash)
        if tagged:
            logger.info(f'Enclave images of {enclave_image_hash} are loaded; the compose runs on them')
            for image in images:
                run_subprocess(['docker', 'tag', tree_image_tag(image, enclave_image_hash), image], logger)
        else:
            run_subprocess(['docker', 'rm', '-f', REGISTRY_CONTAINER], logger)
            registry_tree = f'{base_path}/{enclave_image_hash}'
            logger.debug(f'Running the docker registry on {registry_tree}')
            code, output = run_subprocess_status([
                'docker', 'run', '-d', '--restart=always', '-p', '5000:5000', '--name', REGISTRY_CONTAINER,
                '-v', f'{registry_tree}:/var/lib/registry', REGISTRY_IMAGE
            ], logger)
            if code != 0:
                raise EnclaveFailed(environment_failure('the docker registry did not start', output))
            logger.info(f'Pulling the enclave images of {enclave_image_hash} from the registry')
            code, output = run_subprocess_status(['docker-compose', '-f', self.order_docker_compose_file, 'pull'],
                                                 logger, env=self.__enclave_compose_env())
            if code != 0:
                raise EnclaveFailed(environment_failure('the enclave images were not pulled', output))
            for image in images:
                run_subprocess(['docker', 'tag', image, tree_image_tag(image, enclave_image_hash)], logger)
        if tested is not None:
            run_subprocess(['docker', 'tag', tested[1], las], logger)
        run_subprocess(['docker-compose', '-f', self.order_docker_compose_file, 'down'], logger,
                       env=self.__enclave_compose_env())
        self.__enclave_up = True
        services = compose_services(self.order_docker_compose_file)
        staggered = (config.enclave_start_stagger_seconds > 0
                     and ENCLAVE_SECURELOCK in services and ENCLAVE_TRUSTEDZONE in services)
        first = [service for service in services if service != ENCLAVE_SECURELOCK] if staggered else []
        code, output = run_subprocess_status(
            ['docker-compose', '-f', self.order_docker_compose_file, 'up', '-d', *first], logger,
            env=self.__enclave_compose_env())
        if code != 0:
            raise EnclaveFailed(environment_failure('the enclave containers did not start', output))
        if staggered:
            up, waited = await_enclave_runtime(ENCLAVE_TRUSTEDZONE, config.enclave_start_stagger_seconds)
            logger.info(f"Trustedzone enclave {'created' if up else 'not seen created'} after {waited:.0f} s; "
                        f"starting the securelock")
            code, output = run_subprocess_status(
                ['docker-compose', '-f', self.order_docker_compose_file, 'up', '-d', ENCLAVE_SECURELOCK], logger,
                env=self.__enclave_compose_env())
            if code != 0:
                raise EnclaveFailed(environment_failure('the securelock container did not start', output))
        self.__drop_enclave_images(
            record_enclave_image_tree(base_path, enclave_image_hash, config.enclave_image_trees_kept))

    def __enclave_images_tagged(self, images, enclave_image_hash):
        """Whether docker holds every image of `images` (<repository>:<tag>, as
        the compose names them) for the image tree `enclave_image_hash`, under
        the tags utils.tree_image_tag gives them. False when docker does not
        answer within seconds."""
        return self.__images_held([tree_image_tag(image, enclave_image_hash) for image in images])

    def __tested_las(self, las, trustedzones):
        """(name, tag) of the first trustedzone of `trustedzones` whose tested
        LAS (utils.passed_las_tag of `las`, the compose's LAS image) docker
        holds; None when it holds none."""
        for name in trustedzones:
            tag = passed_las_tag(las, name)
            if self.__images_held([tag]):
                return name, tag
        return None

    def __tested_las_block(self, trustedzone):
        """The las service block saved for trustedzone `trustedzone` by its
        passed integration test (cache_config.tested_las_filepath); '' when
        none is saved."""
        path = self.cache_config.tested_las_filepath(trustedzone)
        if not os.path.exists(path):
            return ''
        with open(path) as fh:
            return fh.read()

    def __tested_las_kept(self, trustedzone, tree):
        """Whether the LAS of trustedzone `trustedzone`'s tested tree `tree`
        is kept for orders: its las service block is saved and, when the
        tree runs a LAS, docker holds it under utils.passed_las_tag, tagged
        here from the tree's own tag when docker holds that one."""
        path = self.cache_config.tested_las_filepath(trustedzone)
        if not os.path.exists(path):
            return False
        las = las_image(compose_images(path))
        if las is None:
            return True
        tested = passed_las_tag(las, trustedzone)
        if self.__images_held([tested]):
            return True
        own = tree_image_tag(las, tree)
        if not self.__images_held([own]):
            return False
        run_subprocess(['docker', 'tag', own, tested], self.logger)
        return True

    @staticmethod
    def __images_held(tags):
        """Whether docker holds an image under every tag of `tags`. False for
        no tags, and when docker does not answer within seconds."""
        if not tags:
            return False
        try:
            inspected = subprocess.run(['docker', 'image', 'inspect', *tags], capture_output=True, text=True,
                                       timeout=15)
        except (subprocess.SubprocessError, OSError):
            return False
        return inspected.returncode == 0

    def __drop_enclave_images(self, trees):
        """Removes the per-tree tags (utils.tree_image_tag) of the image trees
        `trees` and prunes the image layers no tag holds any more."""
        if not trees:
            return
        logger = self.logger
        code, output = run_subprocess_status(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}'], logger)
        tags = [tag for tag in output.split() if any(tag.endswith(f':{tree}') for tree in trees)]
        if code == 0 and tags:
            run_subprocess(['docker', 'rmi', *tags], logger)
        run_subprocess(['docker', 'image', 'prune', '-f'], logger)
        logger.info(f"Enclave images of {', '.join(trees)} dropped; docker keeps those of the "
                    f"{config.enclave_image_trees_kept} trees run last")

    def wait_for_enclave_v2(self, bucket_name, object_name, timeout=120, order_id=None):
        logger = self.logger
        deadline = time.time() + timeout
        logger.info(f'Checking if object {object_name} exists in bucket {bucket_name} for {timeout} seconds')
        # Stage the current ESR state objects (getState) into this order's
        # bucket: the enclave reads state.<cid>.enc from the bucket, cannot
        # reach IPFS, and each order has a fresh bucket. Not for the
        # integration-test bucket: its payload reads no ESR state.
        if self.__esr is not None and bucket_name != getattr(self, 'integration_bucket_name', INTEGRATION_BUCKET):
            try:
                self.stage_esr_state_for_read(bucket_name)
            except Exception as e:
                logger.debug(f'[esr-read] staging skipped: {e}')
        last_state_poll = 0
        last_session_poll = 0
        # The first container poll comes one interval after compose up, once
        # the containers have left 'created'.
        last_container_poll = time.time()
        # The standing DP request's refresh check runs every
        # DP_TERMS_POLL_SECONDS, the first one interval in: the idle tick read
        # the terms before this wait.
        last_terms_poll = time.time()
        last_matching_poll = time.time()
        while time.time() < deadline:
            exists, msg = self.swift_stream_service.is_object_in_bucket(bucket_name, object_name)
            if exists:
                logger.info('Enclave execution finished!')
                return True
            # On a network with matching the heartbeat runs through an order
            # (MATCHING-DESIGN.md 7.2), and an approval of the node's claim
            # ends an integration test, which would hold the task slot
            # through the 15 minutes the order has to start (7.7).
            if self.__matching is not None:
                poll = MATCHING_ORDER_TICK_SECONDS if order_id is not None else MATCHING_TEST_POLL_SECONDS
                if time.time() - last_matching_poll >= poll:
                    last_matching_poll = time.time()
                    if order_id is not None:
                        self.__matching_tick(in_order=True)
                    elif (bucket_name == getattr(self, 'integration_bucket_name', INTEGRATION_BUCKET)
                          and self.__matching_order_appeared()):
                        raise EnclaveFailed('an order on this node\'s offer was approved; the integration test ends')
            # An enclave container that will not finish the task ends the wait
            # (EnclaveFailed) instead of letting it run to the deadline. The
            # trustedzone exits once it has written the result, so the object
            # is looked for once more before its exit counts.
            if time.time() - last_container_poll >= ENCLAVE_CONTAINER_POLL_SECONDS:
                last_container_poll = time.time()
                reason = self.__enclave_failure()
                if reason:
                    exists, msg = self.swift_stream_service.is_object_in_bucket(bucket_name, object_name)
                    if exists:
                        logger.info('Enclave execution finished!')
                        return True
                    logger.error(f'Enclave failed while waiting for {object_name} in {bucket_name}: {reason}')
                    raise EnclaveFailed(reason)
            # A DP request standing AVAILABLE through this wait (an integration
            # test's) is refreshed when its refresh falls due.
            if time.time() - last_terms_poll >= DP_TERMS_POLL_SECONDS:
                last_terms_poll = time.time()
                self.__refresh_standing_dp_request()
            # The session transport (the wallet row of every order, a
            # session's inputs and output rows) runs every 5 s and does not
            # depend on ESR being deployed on this network. It runs before
            # the commit relay: a session step's commits are relayed once
            # its row's receipt is in.
            if order_id is not None and (time.time() - last_session_poll) >= 5:
                last_session_poll = time.time()
                try:
                    self.__serve_session(bucket_name, order_id)
                except Exception as e:
                    logger.debug(f'[session] in-loop serve skipped: {e}')
                # The handover window of a reserved order, a --handover
                # request or SIGHUP, and the successor's replays and fence.
                try:
                    self.__handover_tick(bucket_name, order_id)
                except Exception as e:
                    logger.debug(f'[handover] in-loop tick skipped: {e}')
            # While waiting on the enclave, serve any ESR state it has dropped
            # for pinning. The enclave blocks on the CID coming back, so this
            # runs during the wait, not after it, and polls the bucket every
            # 5 s rather than every pass.
            if self.__esr is not None and (time.time() - last_state_poll) >= 5:
                last_state_poll = time.time()
                self.serve_esr_state_pins(bucket_name, deadline)
                # Relay staged ESR commits AS THEY APPEAR: the trustedzone
                # verifies (up to 5 blocks) that every signed commit landed
                # on the registry before it signs the result, so the relay
                # must run DURING its wait, not after. Idempotent -- already-
                # relayed files are skipped.
                if order_id is not None:
                    try:
                        self.__relay_esr_commits(bucket_name, order_id)
                    except Exception as e:
                        logger.debug(f'[esr-relay] in-loop relay skipped: {e}')
            time.sleep(1)
        logger.info('Enclave execution timed out')
        return False

    def __enclave_failure(self):
        """Why one of the task's enclave containers (ENCLAVE_CONTAINERS) will
        not finish it, or None, judged by utils.enclave_failure from the
        states one docker inspect reads and, for a container the state shows
        troubled, the tail of its log; the trustedzone's reason first. Each
        docker call is bounded to seconds, so a stalled daemon costs the wait
        loop one poll, not its ESR and session cadence."""
        states = docker_container_states(ENCLAVE_CONTAINERS)
        for name in ENCLAVE_CONTAINERS:
            state = states.get(name)
            log_text = docker_container_log_tail(name) if enclave_may_have_failed(state) else ''
            reason = enclave_failure(name, state, log_text, awaited=name == ENCLAVE_TRUSTEDZONE)
            if reason:
                return reason
        return None

    def stage_esr_state_for_read(self, bucket_name):
        """Deliver the current ESR state objects into the bucket so the enclave
        can read them.

        The enclave's StateRegistry.get() reads the CID from the chain
        (getState = the last committed value + version) and then fetches the
        blob from the SwiftStream bucket as state.<cid>.enc -- it cannot reach
        IPFS itself. Each task runs in a FRESH bucket, so state committed by a
        previous order is not present without this. The enclave verifies the
        blob against the on-chain CID, so a wrong or corrupted stage is
        rejected rather than trusted.

        The objects pinned here are written now, before the enclave wait
        starts. The ones that are not (committed on another node before
        replication reached this one) are fetched from the network and written
        as they arrive by a thread of their own, within
        config.esr_stage_fetch_seconds for all of them, so no fetch holds the
        wait -- and with it the pin service, the commit relay and the session
        transport -- back; the enclave's read waits for a staged object. An
        object no node served is left out of the next orders' staging for the
        wait self.__esr_fetch_deferrals sets. Returns the number written now;
        never raises.
        """
        if self.__esr is None or not bucket_name:
            return 0
        try:
            records = self.__esr_current_state_cids()
            cids = {r['cid'] for r in records}
            local, remote = staging_plan(cids, self.storage.is_pinned, self.__esr_fetch_deferrals)
        except Exception as e:
            self.logger.debug(f"[esr-read] could not resolve current state CIDs: {e}")
            return 0
        if not (local or remote):
            return 0
        # Not the replication floor (ESR_MIN_FREE_STORAGE_GB), which keeps
        # replication from filling the disk: the objects staged here are the
        # kilobytes the order reads, and an order without them fails.
        if HardwareInfoProvider.get_free_storage() < ESR_STAGING_MIN_FREE_GB:
            self.logger.warning(f"[esr-read] under {ESR_STAGING_MIN_FREE_GB} GB free; not staging state objects for this order")
            return 0
        staged = 0
        for cid in local:
            staged += self.__stage_esr_object(bucket_name, cid)
        if remote:
            threading.Thread(
                target=self.__stage_esr_objects_from_network, args=(bucket_name, remote),
                name=f"esr-stage-{bucket_name}", daemon=True).start()
        return staged

    def __stage_esr_object(self, bucket_name, cid):
        """Write the state object `cid`, pinned here, into the bucket as
        state.<cid>.enc unless it is there already; 1 when written, else 0.
        The bytes are checked against the CID before the enclave gets them."""
        object_name = f"state.{cid}.enc"
        try:
            present, _ = self.swift_stream_service.is_object_in_bucket(bucket_name, object_name)
            if present:
                return 0
            self.storage.download(cid)
            blob_path = os.path.join(self.storage.target, cid)
            if not os.path.isfile(blob_path):
                self.logger.debug(f"[esr-read] {cid} not retrievable; skipping")
                return 0
            with open(blob_path, "rb") as fh:
                blob = fh.read()
            if Storage.cid_of(blob) != cid:
                self.logger.warning(f"[esr-read] {cid}: fetched content hashes differently; not staging")
                return 0
            self.swift_stream_service.put_file_content(
                bucket_name, object_name, "", io.BytesIO(blob))
            self.logger.info(f"[esr-read] staged {object_name} into {bucket_name}")
            return 1
        except Exception as e:
            self.logger.debug(f"[esr-read] could not stage {object_name}: {e}")
            return 0

    def __stage_esr_objects_from_network(self, bucket_name, cids):
        """Pin the state objects `cids` from the network, within
        config.esr_stage_fetch_seconds for all of them, and write each into
        the bucket as it arrives; one not served in time is deferred."""
        deadline = time.monotonic() + config.esr_stage_fetch_seconds
        for cid in cids:
            why = pinned_within(self.storage, cid, deadline)
            if why:
                wait = self.__esr_fetch_deferrals.failed(cid)
                self.logger.info(f"[esr-read] {cid} {why}; not staged, fetched again in {wait} s at the earliest")
                continue
            self.__esr_fetch_deferrals.served(cid)
            self.__stage_esr_object(bucket_name, cid)

    def serve_esr_state_pins(self, bucket_name, deadline_ts):
        """Pin the ESR state objects the enclave writes into the bucket.

        The enclave cannot reach IPFS (the Kubo API binds 127.0.0.1 on the
        host; MinIO is a container on the ethernity network), so per key it
        writes state.<key>.enc (the encrypted state) and state.<key>.cid (the
        CID it computed from those bytes) into its bucket, and the node pins
        the object once the CID matches its content. The node never supplies
        the CID: the enclave commits the one it computed, so a node can refuse
        to pin but cannot change what is committed. The enclave does not wait
        for the pin; `deadline_ts` bounds the node's own time here. An object
        whose CID does not match what the enclave published is not pinned.

        Never raises: a failed state pin does not fail the task.

        The objects pinned for the current order are kept in
        self._esr_state_served (name -> the CID the enclave published; reset
        by process_order), and an object whose published CID is unchanged is
        neither read nor pinned again on the later calls of the order's wait
        loop; a key the enclave commits again publishes a new CID and is
        pinned again. Returns that record.
        """
        served = getattr(self, '_esr_state_served', None)
        if served is None:
            served = self._esr_state_served = {}
        if not bucket_name:
            return served
        try:
            objects = self.swift_stream_service.list_object_names(bucket_name) or []
        except Exception:
            objects = []
        try:
            for name in list(objects):
                if not name or not name.startswith('state.') or not name.endswith('.enc'):
                    continue
                key = name[len('state.'):-len('.enc')]
                cid_object = f'state.{key}.cid'
                if time.time() > deadline_ts:
                    self.logger.warning('Deadline reached while serving ESR state pins')
                    break

                # The enclave publishes the CID it computed. Without it there is
                # nothing to verify against, so wait for it rather than invent one.
                has_cid, _ = self.swift_stream_service.is_object_in_bucket(bucket_name, cid_object)
                if not has_cid:
                    continue
                ok, declared_cid = self.swift_stream_service.get_file_content(bucket_name, cid_object)
                declared_cid = (declared_cid or '').strip()
                if not ok or not declared_cid:
                    continue
                if served.get(name) == declared_cid:
                    continue

                ok, blob = self.swift_stream_service.get_file_content_bytes(bucket_name, name)
                if not ok or blob is None:
                    self.logger.warning(f'Could not read {name} for pinning')
                    continue

                # The enclave's CID is checked against the object's bytes: a
                # mismatch means the object and the committed pointer disagree,
                # and pinning it would serve content the chain does not name.
                computed = Storage.cid_of(blob)
                if computed != declared_cid:
                    self.logger.warning(
                        f'ESR state {name}: CID mismatch (enclave published {declared_cid}, '
                        f'content hashes to {computed}); not pinning'
                    )
                    continue

                # The add and pin are queued in the background: the CID is
                # known and verified, and a large object or an unhealthy Kubo
                # does not hold order processing.
                self.storage.pin_bytes_deferred(blob, name=name)
                self.ipfs_cache.add(declared_cid)
                served[name] = declared_cid
                self.logger.info(f'ESR state {name} -> {declared_cid} (pinning in background)')
        except Exception as e:
            self.logger.warning(f'Serving ESR state pins failed: {e}')
        return served

    def build_result_format_v1(self, result_hash, transaction_hex):
        return f'v1:{transaction_hex}:{result_hash}'

    def build_result_format_v2(self, result_hash, transaction_hex):
        return f'v2:{transaction_hex}:{result_hash}'

    def build_result_format_v3(self, result_hash, transaction_hex):
        return f'v3:{transaction_hex}:{result_hash}'

    def __stored_v3_result(self, order_id, result_hash, transaction_data):
        """The v3 result the node stores for `order_id`
        (build_result_format_v3). On a network whose pricing names a
        PoxMatching, where PoxMatching and the validators read it by the
        stored result's grammar (OD11), the trustedzone's transaction text
        is written as 0x and lower-case hex when it spells the same bytes
        otherwise (utils.canonical_transaction_text), and a result the
        grammar does not read as 'decoded' (utils.stored_result_status) is
        logged with what it reads before it is sent as it stands. Elsewhere
        the text is stored as the trustedzone wrote it."""
        if self.__matching is None:
            return self.build_result_format_v3(result_hash, transaction_data)
        canonical = canonical_transaction_text(transaction_data)
        if canonical != transaction_data:
            self.logger.info(f"Order {order_id}: the trustedzone's transaction is written as 0x and lower-case hex, "
                             f"the stored result's form")
        result = self.build_result_format_v3(result_hash, canonical)
        read = stored_result_status(result, order_id)
        if read.status != 'decoded':
            self.logger.warning(f"Order {order_id}: the stored result reads {read.status} under the stored result's "
                                f"grammar (spec/matching.md section 17), not decoded; sent as it stands")
        return result

    def add_result_to_order(self, order_id, result, until=None, after_send=None, order_end=None, attested=None):
        """Sends the order's result from this node's wallet: on a 2.0 PoX
        that recorded the order (orderReport.recorded), with an enclave-signed
        result whose fields `attested` (utils.result_fields) are known,
        _addResultToOrderV2(orderId, result, esrCommits, esrGasWei) with the
        enclave's fields 12 and 14 verbatim; otherwise (legacy orders, the
        agent's own failure results) _addResultToOrder. True once the result
        is confirmed, False when it is abandoned.

        Before each build the send waits (__result_send_plan): while the
        order's gas wait holds before `order_end`, and at the live price
        while the chain's base fee is above the operator's ceiling, until
        RESULT_SEND_GRACE_SECONDS past `until` (the order's deadline, seconds
        since the epoch; now when None), after which the result is abandoned
        and logged, never raised. While `until` has not passed, a send the
        RPC refuses for the wallet's balance (utils.insufficient_funds) waits
        for the wallet to cover the transaction (__await_funding) and is made
        again: the enclave's work is done and the client waits for the result
        until then, so a wallet funded meanwhile completes the order. Any
        other failure, and a refusal past `until`, is retried 20 times 5 s
        apart, then raised. `after_send` is called with the transaction once
        it is in the pool, before its receipt is awaited."""
        logger = self.logger

        logger.info(f'Packaging results for blockchain submission.')

        max_retries = 20
        retries = 0
        deadline = until if until is not None else time.time()
        ledger = self._order_ledger if self._order_ledger is not None and self._order_ledger.order_id == int(order_id) else None
        v2 = attested is not None and self.__order_recorded(order_id)
        if v2:
            logger.info(f"Order {order_id}: the result carries {attested.esr_commits} landed commit(s) at "
                        f"{attested.esr_gas_wei} wei of gas (_addResultToOrderV2)")

        while True:
            unicorn_txn = None
            try:
                decision, fee_fields = self.__result_send_plan(order_id, ledger, order_end, deadline)
                if decision == 'wait':
                    time.sleep(RESULT_FUNDING_RETRY_SECONDS)
                    continue
                if decision == 'abandon':
                    logger.error(f"Order {order_id}: its result was held by the gas price "
                                 f"{RESULT_SEND_GRACE_SECONDS} s past the order's deadline; abandoned")
                    return False
                if v2:
                    call = self.__etny.functions._addResultToOrderV2(order_id, result, int(attested.esr_commits),
                                                                     int(attested.esr_gas_wei))
                else:
                    call = self.__etny.functions._addResultToOrder(order_id, result)
                unicorn_txn = call.build_transaction(self.get_transaction_build(fee_fields=fee_fields))

                _hash = self.send_transaction(unicorn_txn)
                logger.info(f"TXID {_hash} pending... ")
                if after_send is not None:
                    after_send(unicorn_txn)
                    after_send = None
                receipt = self.__w3.eth.wait_for_transaction_receipt(_hash, timeout=RECEIPT_TIMEOUT_SECONDS)
                if receipt.status == 1:
                    logger.info(f"TXID {_hash} confirmed!")
                    self.dpreq_cache.add(self.__dprequest)
                    return True
            except Exception as ex:
                if until is not None and unicorn_txn is not None and insufficient_funds(ex) \
                        and self.__await_funding(order_id, unicorn_txn, until):
                    continue
                retries += 1
                logger.warning(f"Warning while adding result to Order. Retry {retries}/{max_retries}. Warning Message: {ex}")
                if retries == max_retries:
                    logger.error("Maximum retries reached. Aborting.")
                    raise
                time.sleep(5)

    def __order_recorded(self, order_id):
        """Whether the 2.0 PoX recorded `order_id` (orderReport.recorded):
        False on legacy and when the read fails, which sends the legacy
        call."""
        if not self.__pox_is_20:
            return False
        try:
            return bool(self.__etny.caller().orderReport(int(order_id))[1])
        except Exception as e:
            self.logger.warning(f"Order {order_id}: orderReport not read ({e}); the result goes through _addResultToOrder")
            return False

    def __result_send_plan(self, order_id, ledger, order_end, deadline):
        """(decision, fee fields) of the next result build
        (utils.result_send_decision over the latest block): on a recorded 2.0
        order before `order_end` the cap-bounded fields (__relay_fee) once the
        gas wait is over; otherwise today's fields, waiting while the base
        fee is above the operator's ceiling (the raise of
        get_transaction_build) and abandoning past the grace. A legacy-price
        network never waits."""
        if not getattr(self.__network_config, 'eip1559', False):
            return 'send', None
        now = time.time()
        in_window = self.__in_own_window()
        capped = (ledger is not None and ledger.recorded and ledger.cap_wei and not in_window
                  and (order_end is None or now < order_end))
        gas_wait = bool(capped) and self.__gas_wait_holds(ledger, 'the result')
        ceiling_exceeded = False
        base_fee = None
        if not capped:
            try:
                base_fee = int(self.__w3.eth.get_block('latest').baseFeePerGas)
            except Exception as e:
                self.logger.debug(f"Order {order_id}: the latest block was not read for the result send ({e})")
            else:
                measure = self.__network_config.gas_price_measure
                ceiling_exceeded = (int(base_fee * 1.1) + self.__w3.to_wei(self.__network_config.max_priority_fee_per_gas, measure)
                                    > self.__w3.to_wei(self.__network_config.max_fee_per_gas, measure))
        decision = result_send_decision(now, order_end, deadline, gas_wait, in_window, ceiling_exceeded)
        if decision == 'wait' and ceiling_exceeded and now - self._result_ceiling_logged >= WALLET_GAS_LOG_SECONDS:
            self._result_ceiling_logged = now
            self.logger.info(f"Order {order_id}: the base fee ({base_fee} wei) is above the operator's ceiling; the "
                             f"result is sent once it falls, until {int(deadline + RESULT_SEND_GRACE_SECONDS - now)} s "
                             f"from now")
        if decision == 'send' and capped:
            return 'send', self.__relay_fee(ledger)[1]
        return decision, None

    def __await_funding(self, order_id, transaction, until):
        """Waits, RESULT_FUNDING_RETRY_SECONDS at a time, until this node's
        wallet covers `transaction` (its gas limit at its gas price, or its
        maximum fee on an EIP-1559 network; utils.wallet_covers) or `until`
        passes; True when it covers it. The shortfall is logged at ERROR at
        most every WALLET_GAS_LOG_SECONDS. A balance that cannot be read
        counts as covering after one wait, so an RPC failure costs a send,
        not the order."""
        gas_limit = int(transaction.get('gas') or 0)
        price = int(transaction.get('gasPrice') or transaction.get('maxFeePerGas') or 0)
        logged_at = 0
        while time.time() < until:
            try:
                balance = self.__w3.eth.get_balance(self.__address)
            except Exception as e:
                self.logger.debug(f"wallet balance not read ({e}); sending the result of order {order_id} again")
                time.sleep(RESULT_FUNDING_RETRY_SECONDS)
                return True
            if wallet_covers(balance, gas_limit, price, transactions=1):
                return True
            if time.time() - logged_at >= WALLET_GAS_LOG_SECONDS:
                logged_at = time.time()
                self.logger.error(f"The result of order {order_id} is not sent: wallet {self.__address} holds {balance} wei, "
                                  f"below the {gas_limit * price} wei its transaction needs at gas limit {gas_limit} and "
                                  f"price {price} wei; it is sent once the wallet is funded, within the "
                                  f"{int(until - time.time())} s left of the order's window")
            time.sleep(RESULT_FUNDING_RETRY_SECONDS)
        return False

    def create_folder_v1(self, order_directory):
        if not os.path.exists(order_directory):
            os.makedirs(order_directory)

    def read_file(self, chanllenge_file):
        """The first CHALLENGE_MAX_BYTES + 1 bytes of the file
        `chanllenge_file`, an order's challenge, read as bytes with nothing
        decoded or changed: enough for utils.order_challenge to tell a longer
        file. None where os.lstat reads no regular file at the name (no entry,
        a directory, a link, any other kind). The file is opened with
        os.O_NOFOLLOW where os has it (POSIX), so that no link is followed; os
        has none on Windows, where the lstat alone decides."""
        try:
            if not stat.S_ISREG(os.lstat(chanllenge_file).st_mode):
                return None
        except FileNotFoundError:
            return None
        nofollow = getattr(os, 'O_NOFOLLOW', 0)
        with open(chanllenge_file, "rb", opener=lambda path, flags: os.open(path, flags | nofollow)) as file:
            return file.read(CHALLENGE_MAX_BYTES + 1)

    def __create_empty_file(self, file_path: str) -> bool:
        logger = self.logger

        try:
            open(file_path, 'w').close()
        except OSError:
            logger.error('Failed creating the file')
            return False

        logger.info('File created')
        return True

    def build_prerequisites_v1(self, order_id, payload_file, input_file, docker_compose_file, challenge):
        logger = self.logger

        self.order_folder = f'./orders/{order_id}/etny-order-{order_id}'
        self.create_folder_v1(self.order_folder)
        self.copy_order_files(payload_file, f'{self.order_folder}/payload.py')
        if input_file is not None:
            self.copy_order_files(input_file, f'{self.order_folder}/input.txt')
        else:
            status = self.__create_empty_file(f'{self.order_folder}/input.txt')
            if not status:
                raise Exception("Could not create context.")

        self.order_docker_compose_file = f'./orders/{order_id}/docker-compose.yml'

        self.copy_order_files(docker_compose_file, self.order_docker_compose_file)
        self.set_retry_policy_on_fail_for_compose()

        self.update_enclave_docker_compose(self.order_docker_compose_file, order_id)
        env_content = self.get_enclave_env_dictionary(order_id, challenge, False)
        self.generate_enclave_env_file(f'{self.order_folder}/.env', env_content)

    def build_prerequisites_v3(self, bucket_name, order_id, payload_file, input_file, docker_compose_file, challenge):
        logger = self.logger

        self.order_folder = f'./orders/{order_id}/etny-order-{order_id}'
        self.create_folder_v1(self.order_folder)
        # The order's .env is written first: a value of it that holds a line
        # end or a NUL (utils.env_file_text) raises before anything is
        # uploaded for the order. The first order after a new capability
        # record runs its probe plan forced (ETNY_PROBE_FIRST=1); the flag is
        # spent once the .env is uploaded, whatever the order's end.
        advertised = self.__advertised_record()
        probe_first = bool(advertised) and self.__record_store.probe_first_pending(advertised[0])
        env_content = self.get_enclave_env_dictionary(order_id, challenge, probe_first)
        self.generate_enclave_env_file(f'{self.order_folder}/.env', env_content)

        logger.debug('Cleaning up swift-stream bucket.')
        self.swift_stream_service.delete_bucket(bucket_name)
        # The trustedzones read the integration bucket's .env before the
        # order's, so one left by an interrupted integration test would run
        # that test in place of this order.
        self.swift_stream_service.delete_bucket(INTEGRATION_BUCKET)
        logger.debug('Creating new bucket.')
        (status, msg) = self.swift_stream_service.create_bucket(bucket_name)
        if not status:
            logger.error(msg)

        self.payload_file_name = "payload.etny"
        (status, msg) = self.swift_stream_service.upload_file(bucket_name,
                                                              self.payload_file_name,
                                                              payload_file)
        if not status:
            logger.error(msg)

        self.input_file_name = "input.txt"
        if input_file is None:
            (status, msg) = self.swift_stream_service.put_file_content(bucket_name,
                                                                       self.input_file_name,
                                                                       "",
                                                                       io.BytesIO(b""))
        else:
            (status, msg) = self.swift_stream_service.upload_file(bucket_name,
                                                                  self.input_file_name,
                                                                  input_file)
        if (not status):
            logger.error(msg)

        self.order_docker_compose_file = f'./orders/{order_id}/docker-compose.yml'
        self.copy_order_files(docker_compose_file, self.order_docker_compose_file)

        self.set_retry_policy_on_fail_for_compose()
        self.update_enclave_docker_compose(self.order_docker_compose_file, order_id)

        (status, msg) = self.swift_stream_service.upload_file(bucket_name,
                                                              ".env",
                                                              f'{self.order_folder}/.env')
        if not status:
            logger.error(msg)
        elif probe_first:
            self.__record_store.consume_probe_first(advertised[0])
            logger.info(f"Order {order_id}: the first order after the capability record of {advertised[0]}; "
                        f"its probe plan is forced")

    def set_retry_policy_on_fail_for_compose(self):
        with open(self.order_docker_compose_file, "r") as f:
            content = f.read()
        content = content.replace("restart: on-failure", "restart: on-failure:20")
        with open(self.order_docker_compose_file, "w") as f:
            f.write(content)

    def copy_order_files(self, source, dest):
        logger = self.logger

        if os.path.isfile(source):
            shutil.copy(source, dest)
        else:
            logger.debug('The copied path is not a file')

    def generate_enclave_env_file(self, env_file, env_dictionary):
        """Writes `env_dictionary` as the .env `env_file`
        (utils.env_file_text): one line key=value and a line end for each
        entry. A value that holds a line end or a NUL raises ValueError
        before the file is opened."""
        text = env_file_text(env_dictionary)
        with open(env_file, 'w') as f:
            f.write(text)

    def get_enclave_env_dictionary(self, order_id, challenge, probe_first):
        """The order's .env (utils.order_env), ETNY_NODE_ADDRESS this node's
        wallet."""
        return order_env(self.__network_config, order_id, challenge, self.__address, probe_first)

    def update_enclave_docker_compose(self, docker_compose_file, order):
        with open(docker_compose_file, 'r') as f:
            contents = f.read()

        contents = contents.replace('[ETNY_ORDER_ID]', str(order))

        # When this network names a ValidatorRegistry, the CAS is resolved
        # from the chain and attested before the task launches, and the
        # compose's SCONE_CAS_ADDR is rewritten to the selected one. Without
        # a resolution the compose default stands (logged by the resolver).
        # A compose without SCONE_CAS_ADDR (an -unsafe trustedzone's) contacts
        # no CAS, and none is resolved for it.
        resolved = self.__resolve_cas_for_task() if 'SCONE_CAS_ADDR=' in contents else None
        if resolved is not None:
            import re
            contents = re.sub(r'SCONE_CAS_ADDR=[^\s]+',
                              f"SCONE_CAS_ADDR={resolved['scone_cas_addr']}",
                              contents)
            self.logger.info(
                f"Task CAS resolved from chain: {resolved['scone_cas_addr']} "
                f"(validator {resolved['address']})")

        with open(docker_compose_file, 'w') as f:
            f.write(contents)

    def __resolve_cas_for_task(self):
        """Chain-resolved CAS for this network, or None (the compose default
        stands). The CAS selected within the last CAS_SELECTION_TTL_SECONDS
        is kept while it answers and attests (cas_resolver.recheck_cas), one
        probe per task; the registry sweep, which reads the chain and probes
        every endpoint before the selected one, runs again for an older
        selection, so the rotation spreads the load over the validators, and
        for one that no longer attests.

        Never raises: a failed CAS resolution does not stop task processing.
        """
        try:
            reg_address = (config.validator_registry_addresses.get(
                (self.__network_config.name or "").upper()) or "").strip()
            if not reg_address:
                return None
            import cas_resolver
            kept = self.__cas_selection
            if kept is not None and time.time() - kept['at'] < CAS_SELECTION_TTL_SECONDS \
                    and cas_resolver.recheck_cas(kept['selection'], config.cas_resolver_probe_timeout, self.logger):
                return kept['selection']
            selection = cas_resolver.resolve_cas(
                self.__w3, reg_address, self.logger,
                probe_timeout=config.cas_resolver_probe_timeout)
            self.__cas_selection = {'selection': selection, 'at': time.time()} if selection else None
            return selection
        except Exception as e:
            self.logger.warning(f"CAS resolver failed ({e}); using the "
                                f"compose's baked-in CAS address")
            return None

    def _getOrder(self):
        logger = self.logger

        order_id = self.find_order_by_dp_req()
        if order_id is not None:
            order = Order(self.__etny.caller()._getOrder(order_id))
            return [order_id, order]
        return None

    def __can_place_order(self, dp_req_id: int, do_req_id: int) -> bool:
        """Whether this node places an order for DO request `do_req_id` with
        its DP request `dp_req_id` at the current block: the nodes take turns
        over a cycle of dispersion_factor blocks, and a request that missed
        its block in its first cycle waits for the next cycle."""
        logger = self.logger

        current_block_number = self.__w3.eth.block_number

        # Decide how many nodes can place orders per block
        # max(1, ...) keeps the count above zero for fewer than 25 nodes. A
        # testnet (NETWORK_TYPE=TESTNET) is not dispersed: its heartbeat counts
        # every node ever registered, which would hold each request back for a
        # cycle of that many nodes.
        if self.__network_config.network_type == 'TESTNET':
            dispersion_factor = 1
        else:
            dispersion_factor = max(1, self.__total_nodes_count // 25)
            logger.debug(
                f"Dispersion factor set to {dispersion_factor} for "
                f"{self.__total_nodes_count} registered nodes"
            )

        # Compute an integer offset from current block + dp_req_id
        offset = current_block_number + dp_req_id

        # Compare offset's position in the cycle to do_req_id's position
        offset_mod = offset % dispersion_factor
        do_req_id_mod = do_req_id % dispersion_factor

        # The distance from offset_mod to do_req_id_mod in the cycle: 0 at
        # this node's block, > 0 before it, < 0 after it.
        difference_raw = do_req_id_mod - offset_mod

        if difference_raw == 0:
            return True

        # Before this node's block: wait for it.
        if difference_raw > 0:
            next_block = current_block_number + difference_raw
            logger.debug(
                f"Offset={offset_mod}, required={do_req_id_mod}; "
                f"waiting {difference_raw} more block(s). Next block: {next_block}."
            )
            logger.info(f"DO Request {do_req_id} will be processed after block #{next_block}, current block is #{current_block_number}")
            self.__is_first_cycle[do_req_id] = False
            return False

        # After this node's block in the current cycle: in the request's first
        # cycle, wait for the block in the next cycle; afterwards, place now.
        if self.__is_first_cycle[do_req_id]:
            difference_next_cycle = difference_raw % dispersion_factor
            next_block = current_block_number + difference_next_cycle
            logger.debug(
                f"Offset={offset_mod}, required={do_req_id_mod}; "
                f"we missed our slot in the FIRST cycle (diff={difference_raw}). "
                f"Next block: {next_block}."
            )
            logger.info(f"Request will be processed after block #{next_block}, current block is #{current_block_number}")
            return False
        else:
            logger.debug(
                f"Offset={offset_mod}, required={do_req_id_mod}; "
                f"we missed our slot (diff={difference_raw}), "
                f"but it's NOT the first cycle, so place the order now."
            )
            self.__is_first_cycle[do_req_id] = False
            return True

    def __do_request_age_boundary(self, count):
        """The lowest id of the network's `count` DO requests whose createdAt
        is at or after the latest block's timestamp less the network's
        do_request_max_age_seconds, `count` when none is; None when it is not
        established this pass. It is searched from the boundary established
        before, which does not move back (do_request_age.boundary), and
        createdAt is read from the contract and layout do_request_age.bind
        takes, bound at the first search and again after a createdAt the
        search refuses. The network's rpc_delay is slept before every read:
        the latest block, ethStorageAddress() and each storage word. An
        implausible layout or createdAt is logged at ERROR, an RPC failure or
        a createdAt of 0 at WARNING (__log_do_request_age_failure); a boundary
        that moved is logged at INFO."""
        limit = self.__network_config.do_request_max_age_seconds
        try:
            time.sleep(self.__network_config.rpc_delay / 1000)
            head = self.__w3.eth.get_block('latest')
            if self.__do_request_ages is None:
                time.sleep(self.__network_config.rpc_delay / 1000)
                tried = do_request_age.candidates(self.__etny.functions.ethStorageAddress().call, self.__etny.address)
                self.__do_request_ages = do_request_age.bind(tried, self.__storage_word, count, head.timestamp)
                self.logger.info(f"DO request ages: createdAt is read from {self.__do_request_ages[0]} "
                                 f"(layout {self.__do_request_ages[1].name})")
            address, layout = self.__do_request_ages
            boundary = do_request_age.boundary(self.__storage_word, address, layout, self.__do_request_boundary, count,
                                               head.timestamp, limit)
        except do_request_age.AgeUnknown as e:
            self.__do_request_ages = None
            self.__log_do_request_age_failure(logging.ERROR, f"DO request ages are not established ({e}); "
                                                             f"no order is placed until they are")
            return None
        except Exception as e:
            # A createdAt of 0 binds the contract again at the next search.
            if isinstance(e, do_request_age.NotHeld):
                self.__do_request_ages = None
            self.__log_do_request_age_failure(logging.WARNING, f"DO request ages were not read ({e}); "
                                                               f"no order is placed this pass")
            return None
        if boundary != self.__do_request_boundary:
            self.__do_request_boundary = boundary
            self.logger.info(f"DO requests below {boundary} (of {count}) were created more than {limit} s before block "
                             f"{head.number} ({do_request_age.utc(head.timestamp)}); none of them is judged or placed")
        return boundary

    def __storage_word(self, address, slot):
        """The storage word at `slot` of the contract at `address`, as an
        int, read after the network's rpc_delay."""
        time.sleep(self.__network_config.rpc_delay / 1000)
        return int.from_bytes(self.__w3.eth.get_storage_at(address, slot), 'big')

    def __log_do_request_age_failure(self, level, message):
        """Logs `message` at `level` unless this network logged one at that
        level in the last DO_REQUEST_AGE_LOG_SECONDS (do_request_age_logged)."""
        key = (self.__network, level)
        now = time.monotonic()
        last = do_request_age_logged.get(key)
        if last is not None and now - last < DO_REQUEST_AGE_LOG_SECONDS:
            return
        do_request_age_logged[key] = now
        self.logger.log(level, message)

    def process_dp_request(self):
        logger = self.logger
       
        order_details = self._getOrder()
        timeout_in_seconds = int(self.__network_config.block_time) - 1.3

        if order_details is not None:
            [order_id, order] = order_details
            if order.status == OrderStatus.PROCESSING:
                # An order whose window has passed is not resumed: its client
                # has given up on it, and the validators settle it.
                do_req = DORequest(self.__etny.caller()._getDORequest(order.do_req))
                placed_at = order_placed_at(ORDERS_DIR, order_id)
                if placed_at is None:
                    # An agent that did not record the placement (one that
                    # took the placement for failed): the block of this
                    # node's _placeOrderEV for the order gives it, looked for
                    # over the order's window; none there means the window has
                    # passed. A chain read that fails leaves the time unknown,
                    # and the order is resumed with the full window.
                    try:
                        placed_at = self.__placement_time_from_chain(order_id, do_req.duration)
                    except Exception as e:
                        logger.warning(f"Order {order_id}: its placement could not be read from the chain ({e}); "
                                       f"resumed with the full window")
                    else:
                        if placed_at is None:
                            logger.info(f"Order {order_id}: this node placed it before its window; not resumed")
                            self.dpreq_cache.add(self.__dprequest)
                            return
                        record_order_placement(ORDERS_DIR, order_id, placed_at)
                if placed_at is not None:
                    left = remaining_order_seconds(placed_at, do_req.duration)
                    if left <= 0:
                        logger.info(f"Order {order_id}: its window ended {int(-left)} s ago; not resumed")
                        self.dpreq_cache.add(self.__dprequest)
                        return
                logger.debug(f"DP request never finished, processing order {order_id}")

                while not stop_event.is_set():
                    time.sleep(timeout_in_seconds)

                    if stop_event.is_set():
                        return

                    if get_task_running_on():
                        continue

                    break

                self.process_order(order_id)
            if order.status == OrderStatus.CLOSED:
                logger.debug(f"DP request {self.__dprequest} completed successfully!")
                self.dpreq_cache.add(self.__dprequest)
            if order.status == OrderStatus.OPEN:
                # A reserved order the broker placed is approved at once and
                # run (broker.offer_disposition 'approve'); a spot order is
                # kept for the client's approval.
                if self.__broker_placed_order():
                    return
                record_pending_approval(ORDERS_DIR, order_id, self.__dprequest, order.do_req)
                logger.info(f"Order {order_id} is not approved yet; kept for its approval")
            if order.status == OrderStatus.CANCELLED:
                # The broker rejected an order this node did not approve in
                # time (or a client cancelled one): the request is AVAILABLE
                # again and the offer waits for the next placement, so the
                # orders cache no longer maps the request to that order and
                # the request is served below.
                self.orders_cache.rem(str(self.__dprequest))
                logger.info(f"Order {order_id} on DP request {self.__dprequest} was cancelled; the offer waits for "
                            f"the next placement")
            else:
                return

        logger.debug(f"Processing DP request {self.__dprequest}")
        time.sleep(self.__network_config.rpc_delay/1000)
        resp, req_id = retry(self.__etny.caller()._getDPRequest, self.__dprequest, attempts=10, delay=3)
        if resp is False:
            logger.info(f"DP {self.__dprequest} wasn't found")
            return

        req = DPRequest(req_id)


        if req.status != RequestStatus.AVAILABLE:
            logger.debug(
                f'''Skipping Order, DORequestId = {_doreq[i]}, DPRequestId = {i}, Order has different status: '{RequestStatus._status_as_string(doreq[i].status)}' ''')
            return

        seconds = 0

        self.__total_nodes_count = self.__heart_beat.caller().getNodesCount()

        _doreq = {}
        doreq = {}
        metadata = {}
        # On a 2.0 contract with a reader: each DO request's recorded terms
        # (models.DORequestV2) and, for a legacy one, its publishers' fees,
        # read once; the quote is read every pass.
        do_v2 = {}
        publisher_fees = {}
        quote = None
        terms = None

        runnable = self.__runnable_trustedzones()
        if not runnable:
            logger.error('No trustedzone of this network passed its integration test. Agent will not perform requests on this network until one does')
        else:
            logger.info(f"System ready for the next DO request ({', '.join(sorted(runnable))})")

        next_dp_request = False

        while not stop_event.is_set():

            time.sleep(timeout_in_seconds)

            try:
                self.__call_heart_beat()

                # Reclaim expired pins, at most once per
                # IPFS_CLEANUP_INTERVAL_MINUTES; a pass within the interval
                # costs one timestamp check.
                self.__maybe_clear_ipfs_cache()

                # Peering with the validators' IPFS nodes and re-announcing
                # recent pins; throttled to IPFS_PEER_SYNC_SECONDS.
                self.__maybe_sync_ipfs_peers()

                self.storage.connect(1)

                if get_task_running_on():
                     continue

                if stop_event.is_set():
                     break

                self.__maybe_retry_integration_tests()

                # A request the validators cancelled takes no order: the loop
                # ends and resume_processing re-tests where the reason asks
                # for it, then adds the next request, or holds it back while
                # the RecordMissing hold keeps it (__dp_request_held).
                if self.__scan_dp_request_cancellations():
                    next_dp_request = True
                    break

                # The standing request's terms on a 2.0 contract: refreshed
                # when due; replaced, the loop ending for the new request,
                # when it has no terms, carries another capability record or
                # the other accept-reserved flag.
                ended, terms = self.__dp_request_terms_tick()
                if ended:
                    next_dp_request = True
                    break

                if self.__take_up_approved_order():
                    continue

                # The broker's order on this node's offer, approved and run
                # at once; then the broker's tick (the commitment, the log
                # scan, a --handover request while idle); and no spot
                # placement while this node's acceptance of a handover holds
                # its offer for the successor order.
                if self.__broker_placed_order():
                    continue
                self.__broker_tick()
                if self.__spot_placement_held():
                    continue

                if not self.__wallet_covers_transactions():
                    continue

                # With a reader the DO requests are judged against the
                # standing request's terms (utils.do_request_compare); a pass
                # whose terms were not read judges none.
                compare = do_request_compare(self.__reader is not None, terms)
                if compare == 'skip':
                    continue

                time.sleep(self.__network_config.rpc_delay/1000)
                count = self.__etny.caller()._getDORequestsCount()
                # The pass's quote, which the DO requests are judged against
                # (utils.admits_do_request) with the standing request's terms.
                quote = self.__quote() if compare == 'terms' else None
            except Exception as e:
                logger.warning(f"Warning while trying to get DORequestCount, Message: {e}")
                continue

            if count == 0:
                continue;

            # The requests refused for their resources stay out while this
            # offer is below their needs; one the offer serves is judged
            # again this pass.
            offer = (req.cpu, req.memory, req.storage, req.bandwidth)
            cached_do_requests = self.doreq_cache.get_values + self.resource_refusals.held(offer)

            # Only the DO requests created within the network's
            # do_request_max_age_seconds of the latest block are judged, the
            # ids from the age boundary on (__do_request_age_boundary): it is
            # established when a request from the boundary of the pass before
            # on is not cached, and a pass whose boundary is not established
            # judges none. A request below the boundary is never read.
            req_to_process = list(set(range(self.__do_request_boundary, count)) - set(cached_do_requests))
            if req_to_process:
                boundary = self.__do_request_age_boundary(count)
                if boundary is None:
                    continue
                req_to_process = [i for i in req_to_process if i >= boundary]

            total_requests = len(req_to_process)
            threshold = 0

            for idx, i in enumerate(reversed(req_to_process), start=1):

                self.__call_heart_beat()

                if stop_event.is_set():
                    break

                percent_complete = (idx * 100) // total_requests

                if percent_complete >= threshold and self.__do_requests_build_pending:
                    logger.info(f"Building DO Requests cache: {percent_complete}% ({idx} / {total_requests})")
                    threshold += 1   # Increment to the next threshold

                if i not in metadata:
                    metadata[i] = [None, None, None, None, None]

                if metadata[i][4] is None:
                    logger.debug(f"Fetching DO request and metadata for index {i}")

                    def _fetch_once() -> bool:
                        raw = self.__etny.caller()._getDORequest(i)
                        doreq[i] = DORequest(raw)
                        meta = self.__etny.caller()._getDORequestMetadata(i)
                        if meta[4] is None:
                            raise ValueError("metadata field[4] is still None")
                        metadata[i] = meta
                        return True

                    attempts = 20
                    delay_s = self.__network_config.rpc_delay / 1000.0

                    success, _ = retry(_fetch_once, attempts=attempts, delay=delay_s)

                    if not success:
                        logger.info(
                            f"Failed to fetch DORequest/metadata after {attempts} attempts; skipping to next DO request"
                        )
                        next_dp_request = True
                        release_task_slot(self.__network)
                        break

                    logger.debug("Fetch succeeded; proceeding with DO request processing.")

                needs = (doreq[i].cpu, doreq[i].memory, doreq[i].storage, doreq[i].bandwidth)
                if resource_refusal_holds(needs, offer):
                    self.resource_refusals.add(i, needs)
                    logger.debug("Not enough resources to process this DO request, skipping to next request")
                    logger.debug(f"resource:requested/available| cpu:{doreq[i].cpu}/{req.cpu} memory:{doreq[i].memory}/{req.memory} storage:{doreq[i].storage}/{req.storage} bandwidth:{doreq[i].bandwidth}/{req.bandwidth}");
                    continue

                # An unpinned request carries no node: the contract stores that
                # as the zero address, and a client may leave the field empty.
                # Both mean that any node may take it.
                delegated_to = (metadata[i][4] or '').strip()
                try:
                    unpinned = delegated_to == '' or int(delegated_to, 16) == 0
                except ValueError:
                    unpinned = False

                # On a network with matching an unpinned request served by
                # claims is claimed and never placed (MATCHING-DESIGN.md 7.6):
                # its price is tested on the round's stamp, not on the quote of
                # the moment. A claim mined, or nothing left to do, caches the
                # request; a request not served by claims is placed below when
                # the node's offer covers it as a claim's cover would
                # (MatchingNode.placement_covers), and skipped this pass when
                # it does not.
                if unpinned and self.__matching is not None:
                    refusal = self.__trustedzone_refusal(metadata[i][1])
                    if refusal:
                        logger.info(f"Skipping DO Request {i}: {refusal}")
                        self.doreq_cache.add(i)
                        continue
                    served = self.__matching_serve(i)
                    if served in ('claimed', 'done'):
                        self.doreq_cache.add(i)
                    if served != 'placement':
                        continue

                # The price (utils.do_request_verdict): without a quote the
                # legacy uint8 compare; with the pass's quote the request's
                # recorded terms against the quote's price plus this node's
                # tip and its gflops. A refusal that holds for the request's life
                # is cached (utils.refusal_cached), a price refusal is not.
                if quote is None:
                    refusal = do_request_verdict(doreq[i].price, req.price)
                else:
                    try:
                        if i not in do_v2:
                            do_v2[i] = DORequestV2(self.__reader.caller()._getDORequestV2(i))
                            if do_v2[i].max_price == 0 and do_v2[i].reserved_price == 0:
                                publisher_fees[i] = tuple(self.__reader.caller().publisherFees(metadata[i][1]))
                            else:
                                publisher_fees[i] = (0, 0)
                    except Exception as e:
                        logger.debug(f"DO request {i}: its terms were not read ({e}); next pass")
                        continue
                    refusal = do_request_verdict(doreq[i].price, req.price, quote[0], do_v2[i], terms.tip, terms.gflops,
                                                 self.__fee_percents, publisher_fees[i])
                if refusal is not None:
                    if refusal_cached(refusal):
                        self.doreq_cache.add(i)
                    logger.debug(f"DO request {i}: {refusal.text}; skipping to next request")
                    continue

                if not unpinned and delegated_to.lower() != self.__address.lower():
                    logger.debug(f'Skipping DO Request: {i}. Request is delegated to a different Node.')
                    self.doreq_cache.add(i)
                    continue

                if unpinned:
                    status = self.__can_place_order(self.__dprequest, i)
                    if not status:
                        continue

                while True:
                    try:
                        time.sleep(self.__network_config.rpc_delay/1000)
                        _doreq[i] = self.__etny.caller()._getDORequest(i)
                        doreq[i] = DORequest(_doreq[i])
                        break
                    except Exception as e:
                        logger.warning(f"Failed to read DO request metadata")

                if doreq[i].status != RequestStatus.AVAILABLE:
                    logger.debug(
                        f'''Skipping Order, DORequestId = {_doreq[i]}, DPRequestId = {i}, Order has different status: '{RequestStatus._status_as_string(doreq[i].status)}' ''')

                    logger.info(f"DO request {i} is matched with another operator, skipping processing")
                    self.doreq_cache.add(i)
                    continue

                if self._check_installed_drivers():
                    logger.error('SGX configuration error. Both isgx drivers are installed. Skipping order placing ...')
                    self.doreq_cache.add(i)
                    continue

                # Field 2 of the image metadata names the trustedzone the
                # request's challenge is sealed to; a node takes only requests
                # whose trustedzone its platform runs.
                refusal = self.__trustedzone_refusal(metadata[i][1])
                if refusal:
                    logger.info(f"Skipping DO Request {i}: {refusal}")
                    self.doreq_cache.add(i)
                    continue

                # A banned node places no order, a request pinned to it
                # included: the placement would revert (7.12, D33).
                if self.__matching is not None and self.__matching.is_banned():
                    continue

                acquire_task_slot(self.__network)

                logger.info(f"DO Request {i} detected. Starting order placement. ")
                try:
                    self.place_order(i)
                    self.doreq_cache.add(i)

                    # store merged log
                    self.merged_orders_cache.add(do_req_id=i, dp_req_id=self.__dprequest, order_id=self.__order_id)

                except (exceptions.ContractLogicError, IndexError) as e:
                    logger.warning(f"Falied placing order: {e}")
                    release_task_slot(self.__network)
                    # A DP request of this node that is matched takes no
                    # further order: the loop ends here and a new DP request
                    # is created.
                    if 'DP request' in str(e) and 'already matched' in str(e):
                        logger.info(
                            f"DP request {self.__dprequest} is consumed; "
                            f"moving to a new DP request")
                        next_dp_request = True
                        break
                    continue

                if metadata[i][4] == '':
                    logger.info(f"Awaiting approval for order")
                    if not holds_within(self.order_is_approved, ORDER_APPROVAL_WINDOW_SECONDS,
                                        interval=self.__network_config.block_time,
                                        min_blocks=ORDER_APPROVAL_WINDOW_BLOCKS,
                                        block=lambda: self.__w3.eth.block_number,
                                        max_seconds=ORDER_APPROVAL_MAX_SECONDS):
                        # The order stays this node's: it is run once the
                        # approval lands (__take_up_approved_order), while
                        # the next requests are served meanwhile.
                        record_pending_approval(ORDERS_DIR, self.__order_id, self.__dprequest, i)
                        logger.info(f"Order {self.__order_id} was not approved within {ORDER_APPROVAL_WINDOW_SECONDS} s "
                                    f"and {ORDER_APPROVAL_WINDOW_BLOCKS} blocks; kept for its approval, next DP request")
                        next_dp_request = True
                        release_task_slot(self.__network)
                        break

                    logger.info(f"Approval granted. Order processing continues.")

                try:
                    self.process_order(self.__order_id)
                    logger.info(
                        f"Order {self.__order_id} (DO request {i}, DP request {self.__dprequest}) completed.")
                    release_task_slot(self.__network)
                    next_dp_request = True
                    break
                except Exception as e:
                    logger.error(f"Unable to process order {self.__order_id}: {e}")
                    self.__enclave_environment_down()
                    self.doreq_cache.rem(i)

                    self.merged_orders_cache.rem(order_id=self.__order_id)

                    release_task_slot(self.__network)

            if self.__do_requests_build_pending and threshold > 0:
                logger.info(f"Building DO Requests cache: 100%")
                logger.info("Finished building DO requests cache")
                logger.info("System ready for the next DO request")

            self.__do_requests_build_pending = False

            if next_dp_request == True:
                break

        collect_garbage(self.storage, logger)  # Running garbage collection on ipfs before exiting


    def order_is_approved(self):
        return Order(self.__etny.caller()._getOrder(self.__order_id)).status == OrderStatus.PROCESSING

    def __started_row_transaction(self, order_id):
        """The signed transaction adding the started row of `order_id`
        (utils.order_started_row) to the order's DP request from this node's
        wallet, and the row."""
        order = Order(self.__etny.caller()._getOrder(order_id))
        value = order_started_row(order_id, self.__w3.eth.block_number)
        fn = self.__etny.functions._addMetadataToDPRequest(order.dp_req, ORDER_STARTED_KEY, value)
        _price, fee_fields = self.__esr_fee()
        opts = {
            'from': self.__address,
            'nonce': self.__w3.eth.get_transaction_count(self.__address),
            'chainId': self.__network_config.chain_id,
            'gas': fn.estimate_gas({'from': self.__address}) + 30000,
        }
        opts.update(fee_fields)
        txn = fn.build_transaction(opts)
        return self.__w3.eth.account.sign_transaction(txn, private_key=self.__acct.key).raw_transaction, value

    def __record_order_started(self, order_id, value):
        """Writes orders/<id>/started_row: the row `value` is on chain. On a
        claim network the order counts as one won in the gas profile's
        claims per order (gas_profile.GasProfile.record_won)."""
        marker = os.path.join(ORDERS_DIR, str(order_id), 'started_row')
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, 'w') as f:
            f.write(value)
        self.logger.info(f"Order {order_id}: started row {value} is on chain")
        if self.__claim_network():
            try:
                self.__gas_profile.record_won()
            except Exception as e:
                self.logger.debug(f"The gas profile did not count order {order_id} won ({e})")

    def __send_order_started(self, order_id):
        """Sends the started row of `order_id` (__started_row_transaction) and
        returns without awaiting its receipt, which __confirm_order_started
        awaits before this wallet's next transaction: the order's data is
        fetched and its enclave environment started meanwhile. Nothing is sent
        for an order whose row is recorded (orders/<id>/started_row). A send
        that fails, as the gas estimate of a row for an order placed moments
        ago does on an RPC replica behind the chain, leaves the row to
        __confirm_order_started."""
        if os.path.exists(os.path.join(ORDERS_DIR, str(order_id), 'started_row')):
            return
        try:
            raw, value = self.__started_row_transaction(order_id)
            self.__started_row_pending = (order_id, self.__w3.eth.send_raw_transaction(raw), value)
        except Exception as e:
            self.logger.info(f"Order {order_id}: the started row was not sent ({e}); "
                             f"it is sent once the enclave environment is up")
            self.__started_row_pending = (order_id, None, None)

    def __confirm_order_started(self):
        """Awaits the receipt of the started row __send_order_started sent and
        records the row; a row that was not sent, reverted or is not mined
        within 120 s is sent again and awaited by __broadcast_order_started.
        Runs before this wallet's next transaction, which would otherwise be
        built with the row's nonce (get_transaction_build), and before the
        enclave waits, whose relays build their own transactions."""
        pending = self.__started_row_pending
        if pending is None:
            return
        self.__started_row_pending = None
        order_id, tx_hash, value = pending
        if tx_hash is not None:
            try:
                receipt = self.__w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
                if receipt.status == 1:
                    self.__record_gas('startedRow', receipt)
                    self.__record_order_started(order_id, value)
                    return
                self.logger.info(f"Order {order_id}: the started row reverted; sending it again")
            except Exception as e:
                self.logger.info(f"Order {order_id}: the started row was not confirmed ({e}); sending it again")
        self.__broadcast_order_started(order_id)

    def __broadcast_order_started(self, order_id):
        """Adds the started row (__started_row_transaction) to the order's DP
        request and awaits it, once per order: orders/<id>/started_row is
        written when the row is on chain. The row is sent up to
        STARTED_ROW_ATTEMPTS times a block apart, since the gas estimate of a
        row for an order placed moments ago reverts on an RPC replica behind
        the chain; a row that does not land is logged and the run goes on
        without it."""
        logger = self.logger
        if os.path.exists(os.path.join(ORDERS_DIR, str(order_id), 'started_row')):
            return
        for attempt in range(1, STARTED_ROW_ATTEMPTS + 1):
            try:
                raw, value = self.__started_row_transaction(order_id)
                receipt = self.__w3.eth.wait_for_transaction_receipt(self.__w3.eth.send_raw_transaction(raw),
                                                                     timeout=120)
                if receipt.status != 1:
                    raise Exception('the transaction reverted')
                self.__record_gas('startedRow', receipt)
                self.__record_order_started(order_id, value)
                return
            except Exception as e:
                if attempt < STARTED_ROW_ATTEMPTS:
                    logger.info(f"Order {order_id}: the started row was not added ({e}); sending it again next block")
                    time.sleep(self.__network_config.block_time)
                else:
                    logger.warning(f"Order {order_id}: the started row was not added ({e})")

    def __wallet_covers_transactions(self):
        """Whether this node's wallet pays WALLET_GAS_TRANSACTIONS transactions
        at the network's gas limit and price (utils.wallet_covers): the gas
        price configured, or the configured maximum fee on an EIP-1559
        network. A wallet that does not is logged at ERROR at most every
        WALLET_GAS_LOG_SECONDS, and the node takes no request meanwhile; a
        balance that cannot be read counts as covering, so an RPC failure
        does not stop the node."""
        try:
            balance = self.__w3.eth.get_balance(self.__address)
            measure = self.__network_config.gas_price_measure
            price = self.__w3.to_wei(self.__network_config.max_fee_per_gas if self.__network_config.eip1559 == True
                                     else self.__network_config.gas_price, measure)
            gas_limit = int(self.__network_config.gas_limit)
        except Exception as e:
            self.logger.debug(f"wallet balance not read ({e}); taking requests")
            return True
        if wallet_covers(balance, gas_limit, price):
            return True
        now = time.time()
        if now - (getattr(self, '_EtnyPoXNode__wallet_gas_logged_at', 0) or 0) >= WALLET_GAS_LOG_SECONDS:
            self.__wallet_gas_logged_at = now
            self.logger.error(f"Wallet {self.__address} holds {balance} wei, below the {WALLET_GAS_TRANSACTIONS * gas_limit * price} wei "
                              f"that {WALLET_GAS_TRANSACTIONS} transactions need at gas limit {gas_limit} and price {price} wei; "
                              f"taking no request until it is funded")
        return False

    def __take_up_approved_order(self):
        """Run the oldest order this node placed whose approval landed after
        the approval window (utils.pending_approvals) while its window is
        still open, with the DP request it was placed with; the records of
        orders that are closed, cancelled or past their window are dropped.
        Returns whether an order was run."""
        logger = self.logger
        for order_id, record in pending_approvals(ORDERS_DIR).items():
            try:
                time.sleep(self.__network_config.rpc_delay / 1000)
                order = Order(self.__etny.caller()._getOrder(order_id))
            except Exception as e:
                logger.debug(f"Order {order_id}, awaiting approval, is not readable ({e})")
                continue
            if order.status in (OrderStatus.CLOSED, OrderStatus.CANCELLED):
                forget_pending_approval(ORDERS_DIR, order_id)
                continue
            placed_at = order_placed_at(ORDERS_DIR, order_id)
            if placed_at is not None:
                try:
                    do_req = DORequest(self.__etny.caller()._getDORequest(order.do_req))
                except Exception as e:
                    logger.debug(f"Order {order_id}: its request is not readable ({e})")
                    continue
                if remaining_order_seconds(placed_at, do_req.duration) <= 0:
                    logger.info(f"Order {order_id}: its window ended before it was approved; no longer kept")
                    forget_pending_approval(ORDERS_DIR, order_id)
                    continue
            if order.status != OrderStatus.PROCESSING:
                continue
            logger.info(f"Order {order_id} (DO request {record['do_req']}, DP request {record['dp_req']}) "
                        f"was approved after its window; running it now")
            current_dp_request = self.__dprequest
            self.__dprequest = record['dp_req']
            self.__order_id = order_id
            acquire_task_slot(self.__network)
            try:
                self.process_order(order_id)
                logger.info(f"Order {order_id} (DO request {record['do_req']}, DP request {record['dp_req']}) completed.")
            except Exception as e:
                logger.error(f"Order {order_id}, approved after its window, failed: {e}")
            finally:
                release_task_slot(self.__network)
                forget_pending_approval(ORDERS_DIR, order_id)
                self.__dprequest = current_dp_request
            return True
        return False

    def find_order_by_dp_req(self):
        logger = self.logger

        logger.debug(f"Checking if DP request {self.__dprequest} has an order associated")

        order_id = self.orders_cache.get(str(self.__dprequest))
        if order_id is not None:
            logger.debug(f"Found in cache, order_id = {order_id}")
            return order_id

        my_orders = self.__etny.functions._getMyDOOrders().call({'from': self.__address})
        cached_order_ids = self.orders_cache.get_values

        orders_to_process = list(set(my_orders))
        total_requests = len(orders_to_process)
        threshold = 0
        building = False

        for idx, _order_id in enumerate(reversed(orders_to_process), start=1):

            self.__call_heart_beat()

            if stop_event.is_set():
                break

            if _order_id in cached_order_ids:
                dp_req = self.orders_cache.get_key(_order_id)
                order = {'dp_req': dp_req}
                self.__orders[_order_id] = order
                order_dp_req = dp_req
            else:
              try:

                if _order_id not in self.__orders or self.__orders[_order_id] is None:
                    building = True
                    percent_complete = (idx * 100) // total_requests

                    if percent_complete >= threshold and idx > 1:
                        logger.info(f"Building orders cache: {percent_complete}% ({idx} / {total_requests})")
                        threshold += 10

                    time.sleep(self.__network_config.rpc_delay/1000)
                    self.__orders[_order_id] = self.__etny.caller()._getOrder(_order_id)

                order = Order(self.__orders[_order_id])
                self.orders_cache.add(order.dp_req, _order_id)
                order_dp_req = order.dp_req

              except Exception as e:
                logger.error(f"Unable to find order: {e}")

            if order_dp_req == self.__dprequest:
                return _order_id

        if total_requests > 1 and building == True and not stop_event.is_set():
            logger.info(f"Building orders cache: 100%")
            logger.info(f"Finished building orders cache")

        logger.debug(f"DP request {self.__dprequest} hash no order associated")
        return None

    def place_order(self, doreq_id):
        logger = self.logger

        order_id = 0
        max_retries = 20
        retries = 0
        max_reverts = 3
        reverts = 0
        simulation_reverts = 0

        while True:
          try:
            time.sleep(self.__network_config.rpc_delay/1000)
            placement = self.__etny.functions._placeOrder(int(doreq_id), int(self.__dprequest))
            # Simulated before it is sent: a placement the contract refuses
            # reverts again on every attempt, each one paying gas. On bloxberg
            # a request whose metadata4 is the zero address is such a one:
            # _placeOrder takes a non-empty metadata4 as the node it is pinned
            # to, and no node is the zero address. A revert without a reason
            # is not a refusal: the RPC replica that answered may not hold
            # this node's DP request, created moments ago, or the DO request;
            # the simulation is repeated PLACEMENT_SIMULATION_ATTEMPTS times a
            # block apart, and a request still reverting so is left, uncached,
            # for a later pass.
            try:
                placement.call({'from': self.__address})
            except exceptions.ContractLogicError as refusal:
                placed = self.__raise_if_matched(doreq_id)
                if placed is not None:
                    receipt, order_id = None, placed
                    break
                reason = revert_reason(refusal)
                if reason is None:
                    simulation_reverts += 1
                    if simulation_reverts < PLACEMENT_SIMULATION_ATTEMPTS:
                        logger.info(f"DO request {doreq_id}: the placement simulation reverted without a reason "
                                    f"({simulation_reverts}/{PLACEMENT_SIMULATION_ATTEMPTS}); simulating again next block")
                        time.sleep(self.__network_config.block_time)
                        continue
                    logger.info(f"DO request {doreq_id}: the placement simulation reverted without a reason "
                                f"{simulation_reverts} times; left for a later pass")
                    raise exceptions.ContractLogicError(f"DO request {doreq_id} placement simulation reverted without a reason")
                # A refusal naming this node's own DP request
                # (utils.placement_refusal_disposition) is not held against
                # the DO request: its terms are mended by the idle tick's
                # terms read, or its offer cannot serve this request, logged
                # once per request and reason.
                disposition = placement_refusal_disposition(reason)
                if disposition == 'cache':
                    logger.info(f"DO request {doreq_id} cannot be placed with DP request "
                                f"{self.__dprequest}: the protocol contract refuses it ({reason}), skipping processing")
                    self.doreq_cache.add(doreq_id)
                elif disposition == 'terms':
                    logger.info(f"DO request {doreq_id}: the placement was refused for this node's DP request "
                                f"{self.__dprequest} ({reason}); the request is mended at the next tick and the DO request kept")
                elif (self.__dprequest, reason) not in self.__placement_refusals_logged:
                    self.__placement_refusals_logged.add((self.__dprequest, reason))
                    logger.info(f"DO request {doreq_id}: this node's DP request {self.__dprequest} cannot serve it "
                                f"({reason}); the DO request is kept for another offer")
                raise exceptions.ContractLogicError(f"DO request {doreq_id} refused by the contract")
            # The transaction is built inside the retry loop so every attempt
            # takes a fresh nonce: a reverted transaction consumes its nonce,
            # and a transaction built before it fails with "Transaction nonce
            # is too low".
            unicorn_txn = placement.build_transaction(self.get_transaction_build())
            _hash = self.send_transaction(unicorn_txn)
            logger.info(f"TXID {_hash} pending... fingers crossed")
            receipt = self.__w3.eth.wait_for_transaction_receipt(_hash, timeout=RECEIPT_TIMEOUT_SECONDS)

            if receipt.status == 1:
              logger.info(f"TXID {_hash} confirmed!")
              self.__record_gas('placement', receipt)
              break
            else:
              logger.info(f"TXID {_hash} is reverted")

            placed = self.__raise_if_matched(doreq_id)
            if placed is not None:
                receipt, order_id = None, placed
                break
            reverts += 1
            if reverts == max_reverts:
                logger.info(f"DO request {doreq_id}: {reverts} placements reverted, skipping processing")
                self.doreq_cache.add(doreq_id)
                raise exceptions.ContractLogicError(f"DO request {doreq_id}: {reverts} placements reverted")

          except (exceptions.ContractLogicError, IndexError) as e:
              logger.warning(f"ContractLogicError: {e}");
              raise
          except Exception as ex:
              retries += 1
              logger.warning(f"Error while placing Order. Retry {retries}/{max_retries}. Error Message: {ex}")
              if retries == max_retries:
                  logger.error("Maximum retries reached. Aborting.")
                  raise
              time.sleep(5)
          continue

        # The receipt is None when the order was found placed by a transaction
        # sent before (__raise_if_matched); order_id holds it then.
        while receipt is not None:
          try:
            time.sleep(self.__network_config.rpc_delay/1000)
            processed_logs = self.__etny.events._placeOrderEV().process_receipt(receipt)
            order_id = processed_logs[0].args._orderNumber
            if order_id != None:
                self.__order_id = order_id
                break
          except Exception as e:
            logger.warn(f"Exception while parsing transaction receipt: {e}")
            logger.warn(f"{receipt}")
            continue

        if receipt is None:
            self.__order_id = order_id
        logger.info(f"Order {self.__order_id} secured!")
        try:
            # Without the receipt, the block of the send that placed the order
            # is not known: the window is counted from the latest block,
            # minutes after it at most.
            record_order_placement(ORDERS_DIR, self.__order_id,
                                   self.__w3.eth.get_block(receipt.blockNumber if receipt is not None
                                                           else 'latest').timestamp)
        except Exception as e:
            logger.warning(f"Order {self.__order_id}: its placement time was not recorded ({e}); "
                           f"a run resumed after a restart would take the full duration")

    def __raise_if_matched(self, doreq_id):
        """When this node's DP request is no longer AVAILABLE and the order
        placed with it (find_order_by_dp_req) is `doreq_id`'s, that order's
        id: the placement sent before, whose receipt did not come in time,
        made the match. Raises ContractLogicError when the DP request is
        matched with another DO request's order, or the DO request was matched
        by another node, the placement having been refused for it; None when
        both are AVAILABLE. The error carries the skip out of place_order's
        retry loop, which retries any other exception."""
        logger = self.logger
        doreq = DORequest(self.__etny.caller()._getDORequest(doreq_id))
        dpreq = DPRequest(self.__etny.caller()._getDPRequest(self.__dprequest))
        if dpreq.status != RequestStatus.AVAILABLE:
            order_id = self.find_order_by_dp_req()
            if order_id is not None and int(Order(self.__etny.caller()._getOrder(order_id)).do_req) == int(doreq_id):
                logger.info(f"DO request {doreq_id} is matched with this node's DP request {self.__dprequest}: "
                            f"order {order_id}, placed by the transaction sent before")
                return order_id
            logger.info(f"DP request {self.__dprequest} is matched with another order, skipping processing")
            self.doreq_cache.add(doreq_id)
            raise exceptions.ContractLogicError(f"DP request {self.__dprequest} already matched")
        if doreq.status != RequestStatus.AVAILABLE:
            logger.info(f"DO request {doreq_id} is matched with another operator, skipping processing")
            self.doreq_cache.add(doreq_id)
            raise exceptions.ContractLogicError(f"DO request {doreq_id} already matched")
        return None

    def __reset_caches_of_another_contract(self, network):
        """The request and order caches hold ids of the protocol contract they
        were built against. When a network's contract changes, they start
        again: `contract.txt` beside them names the contract they belong to.
        A directory without the marker keeps its caches and takes one."""
        marker = self.cache_config.base_path / 'contract.txt'
        current = str(network.contract_address).strip().lower()
        previous = marker.read_text().strip().lower() if marker.exists() else ''
        if previous and previous != current:
            for path in self.cache_config.contract_caches:
                if os.path.exists(path):
                    os.remove(path)
            logger.info(f"Protocol contract changed from {previous} to {current}: the request and order caches start again")
        if previous != current:
            marker.write_text(current)

    def __bind_pox_generation(self):
        """Probes the protocol contract for pricingVersion() and binds the 2.0
        handles when it answers: the reader, the pricing, the broker and its
        token (pox20.chain_handles), None each for a zero address. A legacy
        contract leaves every handle None and the generation legacy. The
        probe and the address reads are each tried ten times, three seconds
        apart, on an RPC failure; past that a node handle raises, as the
        balance read in __init__ does, and a replication-only handle takes
        the contract as legacy and logs the failed step. Bound to the
        contract the handle is built on (a changed contract address builds a
        new handle). A replication-only handle makes the probe and the
        address reads (its intake and its template replication read the
        broker), reads no fee percents (it judges no DO request) and sends
        nothing. A 2.0 PoX's VERSION() is read once (pox20.pox_version): the
        add form of the DP request and doStamp's arity follow it
        (pox20.takes_epc_forms)."""
        logger = self.logger
        address = self.__etny.address
        self.__pox_is_20 = False
        self.__pox_version = ''
        self.__pox_epc_forms = False
        self.__reader = self.__pricing = self.__broker = self.__token = None
        self.__matching = None
        # Whether the pricing names a PoxMatching (matching() not zero): the
        # network kind of the record forms' admission (pox-smart-contract-litvm
        # 2f600f6 spec/capability-record.json admission, reserved-prefixes.json
        # statementForm.cutRule), set by __bind_matching.
        self.__matching_network = False
        # (NETWORK_FEE_PERCENT, VALIDATOR_FEE_PERCENT) of a 2.0 contract, the
        # legacy DO requests' fee-inclusive compare; None on a replication-only
        # handle.
        self.__fee_percents = None
        percents = None
        step = 'pricingVersion probe'
        answered, is_20 = retry(pox20.pox_generation, self.__etny.functions.pricingVersion().call, attempts=10, delay=3)
        if answered and is_20:
            abis = {}
            for name, path in (('reader', config.reader_abi_filepath), ('pricing', config.pricing_abi_filepath),
                               ('broker', config.broker_abi_filepath), ('erc20', config.erc20_abi_filepath)):
                with open(path) as f:
                    abis[name] = f.read()
            step = 'readerAddress, pricingAddress, reservationBrokerAddress and token reads'
            answered, handles = retry(pox20.chain_handles, self.__etny, self.__w3, abis, attempts=10, delay=3)
            if answered:
                step = 'VERSION read'
                answered, version = retry(pox20.pox_version, self.__etny.functions.VERSION().call, attempts=10,
                                          delay=3)
            if answered and not self.__replication_only:
                step = 'NETWORK_FEE_PERCENT and VALIDATOR_FEE_PERCENT reads'
                answered, percents = retry(self.__read_fee_percents, attempts=10, delay=3)
            if answered:
                self.__pox_is_20 = True
                self.__pox_version = version
                self.__pox_epc_forms = pox20.takes_epc_forms(version)
                self.__reader = handles['reader']
                self.__pricing = handles['pricing']
                self.__broker = handles['broker']
                self.__token = handles['token']
                self.__fee_percents = percents
        if not answered:
            if not self.__replication_only:
                raise Exception(f"Protocol contract {address}: the {step} failed on the RPC")
            logger.warning(f"Protocol contract {address}: the {step} failed on the RPC; taken as legacy")
        if self.__pox_is_20:
            named = {name: handle.address for name, handle in
                     (('reader', self.__reader), ('pricing', self.__pricing),
                      ('broker', self.__broker), ('token', self.__token)) if handle is not None}
            fees = (f" fees=network {self.__fee_percents[0]}% validator {self.__fee_percents[1]}%"
                    if self.__fee_percents is not None else "")
            logger.info(f"Protocol contract {address}: pox=2.0 version={self.__pox_version or 'none'} "
                        + ' '.join(f"{name}={value}" for name, value in named.items()) + fees)
            if self.__reader is None and not self.__replication_only:
                logger.info(f"Protocol contract {address}: no reader; the DO requests are compared as on a legacy contract")
            if not self.__replication_only and self.__pricing is not None:
                self.__bind_matching()
        else:
            logger.info(f"Protocol contract {address}: pox=legacy")

    def __bind_matching(self):
        """Binds PoX 2.0 matching (MATCHING-DESIGN.md section 7) when the
        pricing names a matching contract and that contract's reader() names
        its PoxMatchReader: a matching_node.MatchingNode over PoxMatching,
        the reader and the PoX, sending through __matching_transact. A
        pricing that answers no matching() (one from before matching), and
        the zero address, leave the network without matching, served as
        today; a matching contract whose reader() is the zero address (its
        owner has not written it) is logged and leaves it so too. Each read
        is tried ten times, three seconds apart; past that the handle
        raises."""
        logger = self.logger
        pointer = self.__w3.eth.contract(address=self.__pricing.address, abi=matching_node.POINTER_ABI)
        answered, address = retry(self.__matching_pointer, pointer, attempts=10, delay=3)
        if not answered:
            raise Exception(f"Pricing {self.__pricing.address}: the matching() read failed on the RPC")
        if address is None or int(address, 16) == 0:
            logger.info(f"Pricing {self.__pricing.address}: no matching contract; requests are placed as today")
            return
        self.__matching_network = True
        with open(config.matching_abi_filepath) as f:
            matching_abi = f.read()
        with open(config.match_reader_abi_filepath) as f:
            reader_abi = f.read()
        matching_contract = self.__w3.eth.contract(address=self.__w3.to_checksum_address(address), abi=matching_abi)
        answered, reader_address = retry(matching_contract.functions.reader().call, attempts=10, delay=3)
        if not answered:
            raise Exception(f"PoxMatching {address}: the reader() read failed on the RPC")
        if int(reader_address, 16) == 0:
            logger.warning(f"Pricing {self.__pricing.address} names the matching contract {address}, whose reader() "
                           f"names no reader: requests are placed as today and no heartbeat is sent to PoxMatching")
            return
        chain = matching_node.ChainAdapter(
            self.__w3, matching_contract,
            self.__w3.eth.contract(address=self.__w3.to_checksum_address(reader_address), abi=reader_abi),
            self.__etny, self.__address, self.__matching_transact, self.__network_config.logs_chunk_blocks,
            self.__pox_epc_forms)
        settings = matching_node.Settings(
            self.__network_config.claim_ahead_blocks, self.__network_config.claim_spread_nodes,
            self.__network_config.claim_stand_limit, self.__network_config.claim_hold_back,
            self.__network_config.claim_marked_images, self.__network_config.tip_keep_percent,
            self.__network_config.minimum_score_hold, self.__network_config.beat_gas_allowance,
            self.__network_config.matching_page_entries, self.__network_config.matching_lag_blocks)
        self.__matching = matching_node.MatchingNode(
            chain, self.__address, settings, logger, CacheConfig(self.__network).base_path / 'image_failures.json',
            terms_of=self.__matching_terms, order_end_of=self.__expiry_admitted_at)
        # When the idle tick last ran the corrections, the skips and the proofs.
        self.__matching_duties_at = 0.0
        logger.info(f"Protocol contract {self.__etny.address}: matching={address} match_reader={reader_address}")

    @staticmethod
    def __matching_pointer(pointer):
        """The pricing's matching() address, None for a pricing that has no
        such function."""
        try:
            return pointer.functions.matching().call()
        except pox20.FUNCTION_ABSENT:
            return None

    def __start_matching(self):
        """Starts matching on a network that has it: the slot length, the
        parameter sets, the template bits of the runnable trustedzones and the
        copy of the roll (MatchingNode.start), tried ten times three seconds
        apart; past that the handle raises."""
        if self.__matching is None:
            return
        answered, _ = retry(self.__matching.start, sorted(self.__runnable_trustedzones()), attempts=10, delay=3)
        if not answered:
            raise Exception("PoX 2.0 matching: the copy of the roll was not built on the RPC")

    def __matching_transact(self, fn, label, gas, full_streak):
        """Sends the matching transaction `fn` from this node's wallet
        (get_transaction_build) with the gas limit `gas` when given, at the
        full-block price of 7.18 when `full_streak` blocks were full
        (__full_block_fees), and awaits its receipt."""
        opts = self.get_transaction_build()
        if gas is not None:
            opts['gas'] = int(gas)
        if full_streak:
            self.__full_block_fees(opts, full_streak)
        txn = fn.build_transaction(opts)
        _hash = self.send_transaction(txn)
        self.logger.info(f"TXID {_hash} pending ({label})")
        receipt = self.__w3.eth.wait_for_transaction_receipt(_hash, timeout=RECEIPT_TIMEOUT_SECONDS)
        # The heartbeats, announces, pauses, claims and correction lists are
        # kinds of the gas profile (gas_profile.MATCHING_KINDS).
        if label in gas_profile.MATCHING_KINDS:
            self.__record_gas(label, receipt)
        return receipt

    def __full_block_fees(self, opts, streak):
        """Raises the price of a transaction with a deadline while blocks are
        full (matching_rules.full_block_price): doubled per full block up to
        the network's max_fee_per_gas; a network with no fee ceiling is sent
        at its price."""
        ceiling = (self.__w3.to_wei(self.__network_config.max_fee_per_gas, self.__network_config.gas_price_measure)
                   if self.__network_config.max_fee_per_gas else 0)
        if 'gasPrice' in opts:
            opts['gasPrice'] = matching_rules.full_block_price(opts['gasPrice'], streak, ceiling)
            return
        raised = matching_rules.full_block_price(opts['maxFeePerGas'], streak, ceiling)
        opts['maxPriorityFeePerGas'] = min(raised, opts['maxPriorityFeePerGas'] * raised // opts['maxFeePerGas'])
        opts['maxFeePerGas'] = raised

    def __matching_terms(self, request_id):
        """The terms of DO request `request_id` the ranking reads
        (MatchingNode.request_of): its resources, its duration in seconds,
        its maxGflops, its metadata1, whether it was added with terms and
        whether the PoX holds it AVAILABLE."""
        time.sleep(self.__network_config.rpc_delay / 1000)
        do_req = DORequest(self.__etny.caller()._getDORequest(int(request_id)))
        v2 = DORequestV2(self.__reader.caller()._getDORequestV2(int(request_id))) if self.__reader is not None else None
        metadata = self.__etny.caller()._getDORequestMetadata(int(request_id))
        return {'cpu': do_req.cpu, 'memory': do_req.memory, 'storage': do_req.storage, 'bandwidth': do_req.bandwidth,
                'duration': int(do_req.duration) * 3600, 'max_gflops': v2.max_gflops if v2 is not None else 0,
                'metadata1': metadata[1], 'with_terms': v2 is not None and (v2.max_price or v2.reserved_price) != 0,
                'available': do_req.status == RequestStatus.AVAILABLE}

    def __expiry_admitted_at(self, order_id, placed_at, terminated_at):
        """The time from which expireOrder was admitted for `order_id`: one
        pricing epoch after its termination, or after its end without one
        (3.16, the window of a correction of kind 3)."""
        order = Order(self.__etny.caller()._getOrder(int(order_id)))
        hours = DORequest(self.__etny.caller()._getDORequest(order.do_req)).duration
        epoch = int(self.__pricing.caller().params()[10])
        return (terminated_at if terminated_at else placed_at + int(hours) * 3600) + epoch

    def __matching_offer(self):
        """The standing DP request as matching_node.Offer: AVAILABLE, expired
        at the latest block's time, its tip, and whether an order on it is
        PROCESSING with no start in the PoX; None without one."""
        if not has_standing_dp_request(self.__dprequest):
            return None
        request = DPRequest(self.__etny.caller()._getDPRequest(self.__dprequest))
        terms = dp_terms(self.__etny.caller().dpTerms(self.__dprequest))
        now = self.__w3.eth.get_block('latest').timestamp
        placed_unstarted = False
        found, order_id = self.__etny.caller().orderOfDPRequest(int(self.__dprequest))
        if found and Order(self.__etny.caller()._getOrder(int(order_id))).status == OrderStatus.PROCESSING:
            placed_unstarted = int(self.__etny.caller().orderStartedAt(int(order_id))) == 0
        return matching_node.Offer(int(self.__dprequest), request.status == RequestStatus.AVAILABLE,
                                   now >= terms.expires_at, terms.tip, placed_unstarted)

    def __matching_hold_reasons(self):
        """Why the offer is held (7.8, 7.19): the task slot taken on another
        network, a standing acceptance of a hand-over, the fee it would offer
        near the fee ceiling, the score below the runner's default minimum."""
        holder = get_task_running_on()
        fee = ceiling = 0
        if self.__network_config.eip1559 and self.__network_config.max_fee_per_gas:
            measure = self.__network_config.gas_price_measure
            fee = (int(self.__w3.eth.get_block('latest').baseFeePerGas * 1.1)
                   + self.__w3.to_wei(self.__network_config.max_priority_fee_per_gas, measure))
            ceiling = self.__w3.to_wei(self.__network_config.max_fee_per_gas, measure)
        accepted = self.__broker is not None and self.__accepted_handover() is not None
        return self.__matching.hold_reasons(holder is not None and holder != self.__network, accepted, fee, ceiling,
                                            self.__network_config.fee_ceiling_pause_percent)

    def __matching_tick(self, in_order=False):
        """The idle tick of matching (7.2, 7.8, 7.15, 7.18, 7.21): the copy
        follows the logs, the slot's heartbeat, the hold or the announce,
        the correction list, the skips and the proofs; in an order's
        enclave wait the copy and the heartbeat alone. A duty that raises is
        logged and the next tick runs it again."""
        matching = self.__matching
        try:
            matching.follow()
            offer = self.__matching_offer()
            reasons = [] if in_order else self.__matching_hold_reasons()
            matching.heartbeat_tick(offer, bool(reasons), lambda: self.__refresh_for_beat(offer))
            if in_order:
                return
            matching.hold_tick(offer, reasons)
            if time.monotonic() - self.__matching_duties_at >= MATCHING_ORDER_TICK_SECONDS:
                self.__matching_duties_at = time.monotonic()
                matching.correction_tick()
                matching.skip_tick()
                matching.wide_tick()
        except Exception as e:
            self.logger.warning(f"Matching: the tick failed ({e}); next tick")

    def __refresh_for_beat(self, offer):
        """The refresh of an expired offer before the slot's heartbeat (7.2)."""
        if offer is not None:
            self.__refresh_dp_request(offer.dp_request_id, dp_terms(self.__etny.caller().dpTerms(offer.dp_request_id)))

    def __matching_serve(self, request_id):
        """What matching does with an unpinned DO request (7.6): 'placement'
        when the request is not served by claims, the agent placing as
        today; otherwise the claim's outcome, the request never placed by
        the node."""
        try:
            return self.__matching.serve(request_id, self.__matching_terms(request_id), self.__matching_offer())
        except Exception as e:
            self.logger.warning(f"Matching: DO request {request_id} was not served ({e}); next pass")
            return 'wait'

    def __matching_order_appeared(self):
        """Whether an order on the node's standing DP request is PROCESSING:
        an approval of its claim, which ends a running integration test
        (7.7)."""
        if not has_standing_dp_request(self.__dprequest):
            return False
        found, order_id = self.__etny.caller().orderOfDPRequest(int(self.__dprequest))
        return bool(found) and Order(self.__etny.caller()._getOrder(int(order_id))).status == OrderStatus.PROCESSING

    def __matching_note_end(self, order_id, request_id, task_code, result_string):
        """The end of an order of this node on a matching network (7.15,
        7.21): its code with the class its signed result states
        (utils.result_end_fields: a v6 result; an older result states no
        class, and only 59 and 63 count) into the local list, a 33 on a paid
        class once PoxMatching's early33 judges it, and the proof queue."""
        if self.__matching is None:
            return
        try:
            code = int(task_code)
            end = result_end_fields(result_string)
            paid_class = end is not None and end[2] == 0
            image, _ = self.__matching.chain.request_image(request_id)
            self.__matching.note_order_end(order_id, request_id, image, code, paid_class)
        except Exception as e:
            self.logger.warning(f"Matching: the end of order {order_id} was not noted ({e})")

    def __read_fee_percents(self):
        """(NETWORK_FEE_PERCENT, VALIDATOR_FEE_PERCENT) of the 2.0 contract."""
        return (int(self.__etny.functions.NETWORK_FEE_PERCENT().call()),
                int(self.__etny.functions.VALIDATOR_FEE_PERCENT().call()))

    def get_transaction_build(self, existing_nonce=None, fee_fields=None):
        """The transaction fields of this wallet's next transaction. On an
        EIP-1559 network the fee is the latest base fee plus a tenth and the
        configured priority fee, and a base fee that takes it over the
        operator's max_fee_per_gas raises; `fee_fields` (maxFeePerGas and
        maxPriorityFeePerGas, the cap-bounded fields of a recorded 2.0
        order's result) replace that fee and its raise."""
        logger = self.logger

        # A started row in flight holds this wallet's next nonce until it is
        # mined; the transaction built here takes the one after it.
        self.__confirm_order_started()
        self.__nonce = existing_nonce if existing_nonce else self.__w3.eth.get_transaction_count(self.__address)

        if self.__network_config.eip1559 == True:
            if fee_fields is not None:
                max_fee_per_gas = int(fee_fields['maxFeePerGas'])
                priority_fee = int(fee_fields['maxPriorityFeePerGas'])
            else:
                latest_block = self.__w3.eth.get_block("latest")
                max_fee_per_gas = int(latest_block.baseFeePerGas * 1.1) + self.__w3.to_wei(self.__network_config.max_priority_fee_per_gas, self.__network_config.gas_price_measure) # 10% increase in previous block gas price + priority fee
                priority_fee = self.__w3.to_wei(self.__network_config.max_priority_fee_per_gas, self.__network_config.gas_price_measure)

                if max_fee_per_gas > self.__w3.to_wei(self.__network_config.max_fee_per_gas, self.__network_config.gas_price_measure):
                    raise Exception("Network base fee is too high!")

            # The type is a hex string: build_transaction passes the field to
            # eth_estimateGas as given, and Tenderly's Sepolia gateway answers
            # a numeric 2 with -32602 "invalid params"; eth_account signs
            # either form as a type-2 transaction.
            transaction_options = {
                "type": "0x2",
                "nonce": self.__nonce,
                "chainId": self.__network_config.chain_id,
                "from": self.__acct.address,
                'maxFeePerGas': max_fee_per_gas,
                'maxPriorityFeePerGas': priority_fee,
            }

            gas_price_value = max_fee_per_gas
            
        else:
            transaction_options = {
                "nonce": self.__nonce,
                "chainId": self.__network_config.chain_id,
                "from": self.__acct.address,
                "gasPrice": self.__w3.to_wei(self.__network_config.gas_price, self.__network_config.gas_price_measure),
                "gas": self.__network_config.gas_limit,
            }
 
            gas_price_value = self.__w3.to_wei(self.__network_config.gas_price, self.__network_config.gas_price_measure)


        logger.debug(f"Sending transaction using eip1559 = {self.__network_config.eip1559}, gasPrice = {self.__w3.from_wei(gas_price_value, 'gwei')} gwei");

        return transaction_options


    def __esr_fee(self):
        """(effective_price_per_gas, tx_fee_fields) for a relayed commit.

        Uses the network's own eip1559 flag (the same one the node uses for its
        result tx) so Bloxberg gets a legacy gasPrice and LitVM/mainnets get
        type-2 fields. The effective price is what the budget is measured in, so
        it matches the trustedzone's independent valuation.
        """
        if getattr(self.__network_config, 'eip1559', False):
            base = self.__w3.eth.get_block('latest')['baseFeePerGas']
            prio = self.__w3.to_wei(
                self.__network_config.max_priority_fee_per_gas,
                self.__network_config.gas_price_measure)
            max_fee = int(base * 1.1) + prio
            return max_fee, {'type': 2, 'maxFeePerGas': max_fee, 'maxPriorityFeePerGas': prio}
        gp = self.__w3.to_wei(self.__network_config.gas_price,
                              self.__network_config.gas_price_measure)
        return gp, {'gasPrice': gp}

    def __serve_session(self, bucket_name, order_id):
        """The DP-request rows of the order's enclaves and, on an interactive
        session, its transport: the trustedzone's task wallet attestation
        (session.wallet.proof) is broadcast as the etny-sw row once on every
        order, after the started row and before any output row; on a session
        (DO metadata[3] 'v3s') the etny-si inputs are delivered from IPFS
        into the enclave bucket and the enclave's signed etny-so output
        proofs broadcast as rows.

        The node is a PURE RELAY here: inputs are authenticated by the chain
        (only the data owner's wallet can write the rows) and verified
        against their on-chain digests before delivery; outputs are signed by
        the task wallet inside the enclave, so this node can delay but never
        read, alter or inject session traffic. Idempotent, called from the
        enclave-wait loop plus once as a final sweep before the result tx so
        late notices and the completion land back-to-back.
        """
        if not hasattr(self, '_session_state') or self._session_order != order_id:
            self._session_order = order_id
            order = Order(self.__etny.caller()._getOrder(order_id))
            meta = self.__etny.caller()._getDORequestMetadata(order.do_req)
            is_session = str(meta[3] or '').split(':')[0] == 'v3s'
            self._session_state = {
                'active': is_session,
                'do_req': int(order.do_req),
                'dp_req': int(order.dp_req),
                'rows_seen': 0,
                'delivered': set(),
                'proof_next': 0,
                'wallet_sent': False,
            }
            if is_session:
                logger.info(f"[session] order {order_id}: interactive session detected "
                            f"(request {order.do_req}, dp request {order.dp_req})")
        st = self._session_state
        ledger = self.__order_ledger(order_id)
        if not st['wallet_sent'] and not self.__session_relay_wallet(bucket_name, order_id, st, ledger):
            return
        if not st['active']:
            return
        self.__session_deliver_inputs(bucket_name, order_id, st)
        self.__session_relay_outputs(bucket_name, order_id, st, ledger)

    def __session_deliver_inputs(self, bucket_name, order_id, st):
        """Fetch newly committed input CIDs and drop the ciphertext into the
        bucket as session.input.<seq>. A row whose content is not yet
        fetchable is retried next tick; a row whose content contradicts its
        on-chain digest is never delivered."""
        try:
            count = int(self.__etny.caller()._getMetadataCountForRequest(st['do_req']))
        except Exception as e:
            logger.debug(f"[session] order {order_id}: metadata count read failed: {e}")
            return
        while st['rows_seen'] < count:
            i = st['rows_seen']
            try:
                key, value = self.__etny.caller()._getMetadataValueForRequest(st['do_req'], i)
            except Exception as e:
                logger.debug(f"[session] order {order_id}: row {i} read failed: {e}")
                return
            st['rows_seen'] = i + 1
            if key != 'etny-si':
                continue
            parts = str(value or '').split(':')
            if len(parts) != 5 or parts[0] != 'v1':
                continue  # close rows and foreign formats are for the enclave
            try:
                seq, row_order = int(parts[1]), int(parts[2])
                cid, sha_hex = parts[3].strip(), parts[4].strip().lower()
            except ValueError:
                continue
            if row_order != order_id or seq in st['delivered']:
                continue
            object_name = f"session.input.{seq}"
            present, _ = self.swift_stream_service.is_object_in_bucket(bucket_name, object_name)
            if present:
                st['delivered'].add(seq)
                continue
            # The client uploads the input after committing its row, so a row
            # can be ahead of its bytes; the fetch is bounded per tick so a
            # missing input holds the tick for config.session_input_fetch_seconds,
            # not for the full download attempt, and is tried again next tick.
            why = pinned_within(self.storage, cid, time.monotonic() + config.session_input_fetch_seconds)
            if why:
                logger.warning(f"[session] order {order_id}: input {seq} ({cid}) not fetchable yet: {why}")
                st['rows_seen'] = i  # retry this row next tick
                return
            try:
                self.storage.download(cid)
                path = os.path.join(self.storage.target, cid)
                with open(path, 'rb') as fh:
                    blob = fh.read()
            except Exception as e:
                logger.warning(f"[session] order {order_id}: input {seq} ({cid}) "
                               f"not readable yet: {e}")
                st['rows_seen'] = i  # retry this row next tick
                return
            if hashlib.sha256(blob).hexdigest() != sha_hex:
                logger.error(f"[session] order {order_id}: input {seq} content does not "
                             f"match its on-chain digest; refusing to deliver")
                st['delivered'].add(seq)
                continue
            self.swift_stream_service.put_file_content(
                bucket_name, object_name, '', io.BytesIO(blob))
            st['delivered'].add(seq)
            logger.info(f"[session] order {order_id}: delivered input {seq}")

    def __session_broadcast_rows(self, order_id, st, rows, ledger, label, held_by_reserve=True):
        """Broadcasts the DP-request metadata rows `rows` ([(key, value)]) of
        the order from this node's wallet in one transaction
        (_addMetadataToDPRequest for one row, _addMetadataToDPRequestBatch
        for several on 2.0), outside the order's gas wait and within its gas
        ledger: the rows' cost (gas_ledger.OrderGasLedger.rows_cost) must
        leave the counter, with the result's reserve, within the budget
        unless `held_by_reserve` is False (the etny-sw row, held by the gas
        wait alone); a refusal re-reads the order's terms for a raise. 'sent'
        once the receipt is in with status 1, which charges the rows; 'held'
        while the gas wait, the budget or the wallet's balance holds the rows
        (tried again next tick, the same for one row as for the batch);
        'failed' on an estimate failure, a send failure and a reverted
        transaction (a batch's rows then go one by one)."""
        if len(rows) == 1:
            fn = self.__etny.functions._addMetadataToDPRequest(st['dp_req'], rows[0][0], rows[0][1])
        else:
            fn = self.__etny.functions._addMetadataToDPRequestBatch(
                st['dp_req'], [key for key, _ in rows], [value for _, value in rows])
        if self.__gas_wait_holds(ledger, label):
            return 'held'
        gas_price, fee_fields = self.__relay_fee(ledger)
        try:
            gas_units = fn.estimate_gas({'from': self.__address})
        except Exception as e:
            logger.error(f"[session] order {order_id}: {label}: estimate_gas failed ({e}); retrying next tick")
            return 'failed'
        cost = ledger.rows_cost(len(rows), gas_units, gas_price)
        if held_by_reserve and not ledger.admits(cost):
            self.__ledger_refresh_terms(ledger)
        if held_by_reserve and not ledger.admits(cost):
            # Said once per row; the row is tried again every tick, at the
            # gas price of that tick.
            if st.get('budget_refused') != label:
                st['budget_refused'] = label
                logger.error(f"[session] order {order_id}: {label} would take the order's relayed gas to "
                             f"{ledger.total(cost)} with the result's reserve, over its budget of {ledger.budget_wei()} "
                             f"wei; not broadcast while it does")
            return 'held'
        try:
            opts = {
                'from': self.__address,
                'nonce': self.__w3.eth.get_transaction_count(self.__address),
                'chainId': self.__network_config.chain_id,
                'gas': gas_units + 30000,
            }
            opts.update(fee_fields)
            txn = fn.build_transaction(opts)
            receipt = self.__w3.eth.wait_for_transaction_receipt(
                self.__w3.eth.send_raw_transaction(
                    self.__w3.eth.account.sign_transaction(
                        txn, private_key=self.__acct.key).raw_transaction),
                timeout=180)
        except Exception as e:
            if insufficient_funds(e):
                # The wallet's shortfall holds every row of the session; it is
                # said at ERROR once per WALLET_GAS_LOG_SECONDS, not per tick.
                if time.time() - st.get('shortfall_logged', 0) >= WALLET_GAS_LOG_SECONDS:
                    st['shortfall_logged'] = time.time()
                    logger.error(f"[session] order {order_id}: {label} is not broadcast: the wallet cannot pay for it "
                                 f"({e}); tried again every tick until it is funded")
                else:
                    logger.debug(f"[session] order {order_id}: broadcasting {label} failed ({e})")
                return 'held'
            logger.error(f"[session] order {order_id}: broadcasting {label} failed ({e})")
            return 'failed'
        if int(receipt.status) != 1:
            logger.error(f"[session] order {order_id}: the transaction of {label} reverted; sending it again next tick")
            return 'failed'
        ledger.charge(cost)
        logger.info(f"[session] order {order_id}: broadcast {label} (gas {gas_units}, relayed gas "
                    f"{ledger.total()} of {ledger.budget_wei()} wei with the result's reserve)")
        return 'sent'

    def __session_relay_wallet(self, bucket_name, order_id, st, ledger):
        """Broadcast the enclave's task wallet attestation (session.wallet.proof,
        the 'etny-sw' row) once, on every order, before any output row;
        charged to the ledger and held by the gas wait alone, never by the
        result's reserve. True when it is on chain, was malformed, or the
        enclave staged none (a trustedzone from before the attestation);
        False to try again next tick."""
        ok, value = self.swift_stream_service.get_file_content(bucket_name, 'session.wallet.proof')
        if not ok or not value:
            return True
        if session_wallet_attestation(value, order_id) is None:
            logger.error(f"[session] order {order_id}: malformed task wallet attestation; not broadcast")
            st['wallet_sent'] = True
            return True
        if self.__session_broadcast_rows(order_id, st, [(SESSION_WALLET_KEY, str(value).strip())], ledger,
                                         'the task wallet attestation', held_by_reserve=False) != 'sent':
            return False
        st['wallet_sent'] = True
        return True

    def __session_staged_outputs(self, bucket_name, order_id, st):
        """The output rows staged and not yet on chain, in proof order:
        [(seq, proof, status, names)] with the names of the row's
        session.output.<seq>.commits object ([] when the trustedzone wrote
        none: a notice row). Each output ciphertext is pinned (verified
        against the CID the enclave attested inside its signed proof); the
        list stops at a proof whose ciphertext is not staged yet. A malformed
        proof is skipped for good."""
        staged = []
        seq = st['proof_next']
        while True:
            proof_name = f"session.output.{seq}.proof"
            ok, proof = self.swift_stream_service.get_file_content(bucket_name, proof_name)
            if not ok or not proof:
                return staged
            proof = proof.strip()
            parts = proof.split(':')
            # v1:<seq>:<orderId>:<ack>:<status>:<code>:<cid>:<sha256>:<sig>
            if len(parts) != 9 or parts[0] != 'v1':
                logger.error(f"[session] order {order_id}: malformed proof {proof_name}; skipping")
                if not staged:
                    st['proof_next'] = seq + 1
                seq += 1
                continue
            status_field, cid = parts[4], parts[6]
            if cid:
                okb, blob = self.swift_stream_service.get_file_content_bytes(bucket_name, f"session.output.{seq}.bin")
                if not okb or blob is None:
                    return staged  # ciphertext not staged yet; retry next tick
                if Storage.cidv1_raw(blob) != cid:
                    logger.error(f"[session] order {order_id}: output {seq} bytes "
                                 f"do not match the attested CID; refusing to pin")
                else:
                    self.storage.pin_bytes_deferred(blob, name=f"session-output-{order_id}-{seq}")
            names = []
            okc, commits = self.swift_stream_service.get_file_content(bucket_name, f"session.output.{seq}.commits")
            if okc and commits:
                try:
                    names = [str(name) for name in json.loads(commits)]
                except (ValueError, TypeError) as e:
                    logger.error(f"[session] order {order_id}: session.output.{seq}.commits is malformed ({e}); "
                                 f"the row names no commit")
            staged.append((seq, proof, status_field, names))
            seq += 1

    def __session_relay_outputs(self, bucket_name, order_id, st, ledger):
        """Broadcasts the staged output proofs (__session_staged_outputs) as
        etny-so rows from this node's wallet, strictly in proof order: two or
        more pending rows go as one _addMetadataToDPRequestBatch on 2.0, a
        batch that fails falls back to single rows in the same tick (a batch
        the gas wait or the budget holds waits as a whole), and a row that
        does not land stops the relay until the next tick. A landed row is
        recorded in the ledger with the session.commit names it unlocks for
        the commit relay."""
        staged = self.__session_staged_outputs(bucket_name, order_id, st)
        if not staged:
            return
        if self.__pox_is_20 and len(staged) >= RELAY_BATCH_MIN:
            label = f"output rows {staged[0][0]} to {staged[-1][0]}"
            outcome = self.__session_broadcast_rows(order_id, st, [(SESSION_OUTPUT_KEY, proof) for _, proof, _, _ in staged],
                                                    ledger, label)
            if outcome == 'held':
                return
            if outcome == 'sent':
                for seq, _, _, names in staged:
                    ledger.row_landed(seq, names)
                st['proof_next'] = staged[-1][0] + 1
                return
            logger.info(f"[session] order {order_id}: {label} did not go as one batch; sending them one by one")
        for seq, proof, status_field, names in staged:
            if self.__session_broadcast_rows(order_id, st, [(SESSION_OUTPUT_KEY, proof)], ledger,
                                             f"output row {seq} ({status_field})") != 'sent':
                return
            ledger.row_landed(seq, names)
            st['proof_next'] = seq + 1

    def __relay_esr_commits(self, bucket_name, order_id):
        """Relays the ESR state commits the enclaves signed for this order,
        those gas_ledger.relay_plan lists over the bucket: esr.commit.*.json
        (a plain task's, the fence's) as they appear, a session step's
        session.commit.<n>.<key16>.<relayNonce>.json once its etny-so row's
        receipt is in and session.output.<seq>.commits names it, one no
        object names never. The enclave signs each commit (commitFor) and
        never pays gas: this node submits them from its wallet, the commits
        of one enclave as one commitForBatch when RELAY_BATCH_MIN or more are
        due at a tick (gas_ledger.batch_plan), outside the order's gas wait
        and within its ledger (__send_commits). A batch that reverts falls
        back to single commits, the entry it names and that key's later files
        skipped (gas_ledger.batch_fallback); a single commit that fails
        skips its key's later files: relay nonces are per (enclave, key), so
        the other keys go on. Idempotent and called repeatedly: in the
        enclave-wait tick after the session transport, as files appear, and
        once more as the final sweep; the ledger keeps what was relayed."""
        if self.__esr is None:
            return  # ESR not deployed on this network
        ledger = self.__order_ledger(order_id)
        try:
            names = self.swift_stream_service.list_object_names(bucket_name) or []
        except Exception as e:
            logger.debug(f"[esr-relay] could not list bucket {bucket_name}: {e}")
            return
        plan = ledger.plan(names)
        if ledger.beyond_cap and not ledger.cap_logged:
            ledger.cap_logged = True
            logger.error(f"[esr-relay] order {order_id}: {ledger.beyond_cap} staged commit(s) are beyond the order's "
                         f"cap of {ESR_LEDGER_CAP} relayed commits and are not relayed; the trustedzone's ledger "
                         f"holds the same cap")
        if not plan:
            return
        if self.__gas_wait_holds(ledger, 'the commit relay'):
            return
        records = {}
        for name in plan:
            ok, raw = self.swift_stream_service.get_file_content(bucket_name, name)
            if not ok or not raw:
                continue
            try:
                records[name] = gas_ledger.parse_authorization(raw)
            except Exception as e:
                logger.error(f"[esr-relay] {name} malformed ({e}) -- skipping")
                ledger.skip([name])
        relayable = [name for name in plan if name in records]
        if not relayable:
            return
        gas_price, fee_fields = self.__relay_fee(ledger)
        key_of = lambda name: gas_ledger.commit_file_key(name)[0]
        for enclave, group, batched in gas_ledger.batch_plan(relayable, lambda name: records[name][0]):
            if batched:
                outcome = self.__send_commits(order_id, ledger, enclave, group, records, gas_price, fee_fields)
                if outcome == 'refused':
                    return
                if outcome == 'sent':
                    continue
                group, skipped = gas_ledger.batch_fallback(group, outcome[1], key_of)
                if skipped:
                    ledger.skip(skipped)
                    logger.error(f"[esr-relay] order {order_id}: the batch of {enclave} reverted at {skipped[0]}; "
                                 f"it and its key's {len(skipped) - 1} later commit(s) are not relayed")
                logger.info(f"[esr-relay] order {order_id}: relaying the batch's other {len(group)} commit(s) of "
                            f"{enclave} one by one")
            for name in group:
                if name in ledger.relayed:
                    continue
                outcome = self.__send_commits(order_id, ledger, enclave, [name], records, gas_price, fee_fields)
                if outcome == 'refused':
                    return
                if outcome in ('sent', 'retry'):
                    continue
                # A failure (VersionMismatch among them) is not abuse: this
                # key's remaining commits, whose relay nonces are now gapped,
                # are skipped and the other keys go on.
                later = [other for other in relayable if other != name and key_of(other) == key_of(name)
                         and other not in ledger.relayed and records[other][0] == enclave]
                ledger.skip([name, *later])

    def __send_commits(self, order_id, ledger, enclave, names, records, gas_price, fee_fields):
        """Sends the commits `names` of `enclave` (gas_ledger.parse_authorization
        records) in one transaction: commitFor for one, commitForBatch for
        several. Each is priced in the ledger at its own estimated gas
        (gas_ledger.COMMIT_GAS_FALLBACK when the estimate fails, as for a
        later relay nonce of a key whose earlier commit has not landed) and
        the capped live price; the transaction's receipt replaces the
        estimates with gasUsed x effectiveGasPrice. 'refused' when the ledger
        does not admit the cost after the terms are re-read (the relay waits
        for a raise), 'retry' when a single commit's estimate fails (an RPC
        replica behind the key's last landing; tried again next tick), 'sent'
        once the receipt is in with status 1, ('failed', index) otherwise,
        the index the one a reverted batch names (None for none). A
        transaction whose receipt has status 0 charges nothing and marks
        nothing relayed: its names are the caller's to send alone or skip,
        and the gas it burnt is the node's, as the trustedzone counts no
        receipt that landed no commit."""
        checksum = self.__w3.to_checksum_address(enclave)
        calls = [self.__esr.functions.commitFor(checksum, *records[name][1:]) for name in names]
        costs = []
        for call in calls:
            try:
                units = int(call.estimate_gas({'from': self.__address}))
            except Exception:
                units = gas_ledger.COMMIT_GAS_FALLBACK
            costs.append(ledger.commit_cost(units, gas_price))
        if len(names) == 1:
            fn = calls[0]
        else:
            fn = self.__esr.functions.commitForBatch(checksum, [records[name][1:] for name in names])
        try:
            gas_units = int(fn.estimate_gas({'from': self.__address}))
        except Exception as e:
            logger.error(f"[esr-relay] order {order_id}: estimate_gas of {', '.join(names)} failed ({e})")
            if len(names) == 1:
                return 'retry'
            return ('failed', gas_ledger.batch_failure_index(e))
        cost = sum(costs)
        if not ledger.admits(cost):
            self.__ledger_refresh_terms(ledger)
        if not ledger.admits(cost):
            logger.error(f"[esr-relay] order {order_id}: relaying {', '.join(names)} would take the order's relayed gas "
                         f"to {ledger.total(cost)} with the result's reserve, over its budget of {ledger.budget_wei()} "
                         f"wei; held until the fee is raised. The trustedzone judges the same sum "
                         f"(ESR_GAS_LIMIT_EXCEEDED).")
            return 'refused'
        try:
            opts = {
                'from': self.__address,
                'nonce': self.__w3.eth.get_transaction_count(self.__address),
                'chainId': self.__network_config.chain_id,
                'gas': gas_units + 30000,
            }
            opts.update(fee_fields)
            txn = fn.build_transaction(opts)
            receipt = self.__w3.eth.wait_for_transaction_receipt(
                self.__w3.eth.send_raw_transaction(
                    self.__w3.eth.account.sign_transaction(
                        txn, private_key=self.__acct.key).raw_transaction),
                timeout=180)
        except Exception as e:
            logger.error(f"[esr-relay] order {order_id}: relaying {', '.join(names)} failed ({e})")
            return ('failed', gas_ledger.batch_failure_index(e))
        if int(receipt.status) != 1:
            logger.error(f"[esr-relay] order {order_id}: the transaction of {', '.join(names)} reverted")
            return ('failed', None)
        ledger.charge_commits(names, costs)
        actual = int(receipt['gasUsed']) * int(receipt.get('effectiveGasPrice') or gas_price)
        ledger.settle(names, actual)
        logger.info(f"[esr-relay] order {order_id}: relayed {len(names)} ESR commit(s) {', '.join(names)} "
                    f"(gas {receipt['gasUsed']}, {actual} wei; relayed gas {ledger.total()} of "
                    f"{ledger.budget_wei()} wei with the result's reserve)")
        return 'sent'

    def send_transaction(self, unicorn_txn):
        """Signs and sends `unicorn_txn` from this node's wallet; its hash. A
        pool that holds the transaction already (utils.transaction_known)
        counts as having taken it: an earlier send of the same transaction
        reached it, and the caller waits for the receipt as after any send."""
        signed_txn = self.__w3.eth.account.sign_transaction(unicorn_txn, private_key=self.__acct.key)
        _hash = self.__w3.to_hex(self.__w3.keccak(signed_txn.raw_transaction))
        try:
            self.__w3.eth.send_raw_transaction(signed_txn.raw_transaction)
        except Exception as e:
            if transaction_known(e):
                logger.info(f"TXID {_hash} is in the pool from an earlier send")
                return _hash
            logger.error(f"Error sending Transaction, Error Message: {e}")
            raise
        return _hash

    def resume_processing(self):
        drain_logged = False
        while True and not stop_event.is_set():

            # After a handover announced on this network the agent adds no
            # request: it idles until the operator stops it. The exit SIGHUP
            # asked for happens here when the order's thread did not reach it
            # (its run raised), once no reserved order runs.
            if self.__handover_drain:
                if self.__handover_exit and not reserved_orders_running:
                    logger.info("The handed-over order is done; exiting as SIGHUP asked")
                    os._exit(0)
                if not drain_logged:
                    drain_logged = True
                    logger.info("The handed-over order is done; no new DP request is added until the agent is restarted")
                answer_drained_handover_request(self.__network)
                time.sleep(60)
                continue

            balance = self.__w3.eth.get_balance(self.__address)

            if balance < int(self.__network_config.minimum_gas_at_start):
                logger.error("Not enough gas to run on this network, exiting")
                break

            # The validators' cancels of this node's requests are read before
            # the add (a cancel that landed while the agent was stopped
            # included), so a RecordMissing hold applies to it. A test due now
            # (one dropped by a validators' cancel, one the RecordMissing hold
            # runs for a record, a stale or failed one past its backoff) runs
            # before the request, so the request carries the record it
            # produces. While the hold keeps the request back (add_dp_request
            # False), the duties that need no standing request run
            # (__held_tick) and the loop waits
            # capability.RECORD_MISSING_POLL_SECONDS before it looks again.
            self.__scan_dp_request_cancellations()
            self.__maybe_retry_integration_tests()
            if not self.add_dp_request():
                self.__held_tick()
                stop_event.wait(capability.RECORD_MISSING_POLL_SECONDS)
                continue
            self.process_dp_request()

    def __held_tick(self):
        """The idle tick's duties that need no standing DP request, run while
        the RecordMissing hold keeps the request back: the heartbeat, the IPFS
        cleanup and peering, then, while no task runs, an order approved
        after its window (__take_up_approved_order) and the broker's tick
        (the commitment, the log scan, a --handover request answered). A
        duty that raises is logged and the next pass runs it again."""
        try:
            self.__call_heart_beat()
            self.__maybe_clear_ipfs_cache()
            self.__maybe_sync_ipfs_peers()
            if get_task_running_on():
                return
            if self.__take_up_approved_order():
                return
            self.__broker_tick()
        except Exception as e:
            self.logger.warning(f"An idle duty failed while the RecordMissing hold keeps the DP request back ({e}); "
                                f"next pass")

    def _check_installed_drivers(self):
        driver_list = os.listdir('/dev')
        return 'isgx' in driver_list and 'sgx_enclave' in driver_list

    def get_env_for_integration_test(self):
        """The integration test's .env (utils.integration_env): the
        trustedzone writes the capability record for ETNY_NODE_ADDRESS, this
        node's wallet."""
        return integration_env(self.__network_config, self.__address)

    def build_prerequisites_integration_test(self, bucket_name, order_id, docker_compose_file, env_content=None):
        """Prepares the integration bucket `bucket_name` and the compose of a
        run in the integration bucket: the bucket made empty, the compose
        copied for `order_id`, and the bucket's .env, the integration test's
        (get_env_for_integration_test) or `env_content` when given (a memory
        probe's, probe_run.probe_env)."""
        logger = self.logger

        try:
            logger.debug('Cleaning up swift-stream bucket.')
            self.swift_stream_service.delete_bucket(bucket_name)
            logger.debug('Creating new bucket.')
            self.order_folder = f'./orders/{order_id}/etny-order-{order_id}'
            self.create_folder_v1(self.order_folder)
            (status, msg) = self.swift_stream_service.create_bucket(bucket_name)
            if not status:
                logger.error(msg)

            self.order_docker_compose_file = f'./orders/{order_id}/docker-compose.yml'
            self.copy_order_files(docker_compose_file, self.order_docker_compose_file)

            self.set_retry_policy_on_fail_for_compose()
            self.update_enclave_docker_compose(self.order_docker_compose_file, order_id)

            if env_content is None:
                env_content = self.get_env_for_integration_test()
            self.generate_enclave_env_file(f'{self.order_folder}/.env', env_content)

            (status, msg) = self.swift_stream_service.upload_file(bucket_name,
                                                                  ".env",
                                                                  f'{self.order_folder}/.env')
            if not status:
                logger.error(msg)
        except Exception as e:
            raise Exception(f"Unable to preapre for integration test: {e}")

    def __clean_up_integration_test(self):
        logger = self.logger
        try:
            self.__enclave_environment_down()
            logger.debug('Cleaning up swift-stream integration bucket.')
            self.swift_stream_service.delete_bucket(self.integration_bucket_name)
        except Exception as e:
            logger.warning(f"Unable to clean container: {e}")

    def __run_integration_test(self, image):
        """Run trustedzone `image`'s integration test on the registry's latest
        image of that name; (the IPFS hash of that image, the text of
        capability.etny, the text of capability.time.etny), the two texts
        None when the enclave wrote no such object, when its enclave produced
        the test result, None when none did or the registry holds no image of
        that name. The caller holds integration_test_lock and the task
        slot."""
        logger = self.logger

        logger.info(f'Running integration test of {image} ({self.__trustedzones[image]}).')

        found = self.__latest_trustedzone_image(image)
        if found is None:
            logger.warning(f'Integration test of {image}: the image registry holds no such image.')
            return None
        enclave_image_hash, docker_compose_hash = found
        self.integration_bucket_name = INTEGRATION_BUCKET
        order_id = 'integration_test'
        integration_test_file = 'context_test.etny'

        logger.info(f"Integration test of {image}: image {enclave_image_hash}, compose {docker_compose_hash}")

        list_of_ipfs_hashes = [enclave_image_hash, docker_compose_hash]
        if not self.storage.download_many(list_of_ipfs_hashes, attempts=10, delay=3):
            logger.warning(f'Integration test of {image}: its image could not be downloaded from IPFS.')
            self.__clean_up_integration_test()
            return None

        os.chdir(self.cache_config.base_path)

        logger.debug("Running docker swift-stream")
        run_subprocess(
            ['docker-compose', '-f', f'../docker/docker-compose-swift-stream.yml', 'up', '-d', 'swift-stream'],
            logger)

        docker_compose_file = f'{self.cache_config.base_path}/{docker_compose_hash}'
        logger.debug(f'Preparing prerequisites for integration test')

        try:
            self.build_prerequisites_integration_test(self.integration_bucket_name, order_id, docker_compose_file)
        except Exception as e:
            logger.error("Unable to build prerequisites, cleaning up cache")
            self.storage.rm(enclave_image_hash)
            self.ipfs_cache.rem(enclave_image_hash)
            self.storage.rm(docker_compose_hash)
            self.ipfs_cache.rem(docker_compose_hash)
            raise Exception(f"Integration test initialization failed: {e}")

        try:
            self.__start_enclave_environment(enclave_image_hash)
            logger.debug('Waiting for execution of integration test enclave')
            status_enclave = self.wait_for_enclave_v2(self.integration_bucket_name, integration_test_file, INTEGRATION_TEST_SECONDS)
        except EnclaveFailed as e:
            logger.warning(f'Integration test of {image}: {e}')
            status_enclave = False

        if status_enclave == True:
            status, result_data = self.swift_stream_service.get_file_content(self.integration_bucket_name,
                                                                             integration_test_file)
        else:
            status = None

        if not status:
            logger.warning(f'Integration test of {image} produced no result: this platform does not run it.')
            self.__clean_up_integration_test()
            return None

        logger.info(f"Integration test of {image} passed on {self.__network} (image {enclave_image_hash})")
        # The tree's LAS, kept for the orders of this trustedzone
        # (__start_enclave_environment): its las service block under
        # cache_config.tested_las_filepath, empty for a tree without a LAS,
        # and its image under utils.passed_las_tag. A compose naming a LAS
        # image without a las service keeps neither. The compose is read by
        # its absolute path: the process's working directory is shared by the
        # network threads, which move it to their own base_path.
        compose = os.path.join(str(self.cache_config.base_path), self.order_docker_compose_file)
        try:
            block = compose_service_block(compose, ENCLAVE_LAS)
            las = las_image(compose_images(compose))
            if las is not None and block is None:
                logger.warning(f"Integration test of {image}: its compose names the LAS image {las} but no las "
                               f"service; the tested LAS is not kept")
            else:
                with open(self.cache_config.tested_las_filepath(image), 'w') as fh:
                    fh.write(block or '')
                if las is not None:
                    run_subprocess(['docker', 'tag', tree_image_tag(las, enclave_image_hash),
                                    passed_las_tag(las, image)], logger)
        except OSError as e:
            logger.warning(f"Integration test of {image}: its tested LAS is not kept ({e})")
        # The capability record's objects, written before context_test.etny
        # and read before the bucket is wiped; a trustedzone without a
        # validator set writes no capability.time.etny.
        texts = []
        for name in (capability.CAPABILITY_OBJECT, capability.CAPABILITY_TIME_OBJECT):
            found, text = self.swift_stream_service.get_file_content(self.integration_bucket_name, name)
            texts.append(text if found else None)
        self.__clean_up_integration_test()
        return enclave_image_hash, texts[0], texts[1]

    def __run_integration_test_if_due(self, image):
        """Run `image`'s integration test unless it passed already with no
        re-measure pending (integration_test_remeasure) or its retry is not
        yet due, and record the outcome: the hash of the image a passed test
        ran on, replacing the standing pass and record, or the next attempt
        after a backoff that doubles from INTEGRATION_TEST_RETRY_MIN_SECONDS
        up to INTEGRATION_TEST_RETRY_MAX_SECONDS, a standing pass left as it
        is. A pass without a capability record that the RecordMissing hold
        runs again (capability.RecordMissingHold.retest_due) is recorded and
        stays due on the same backoff. The caller holds the task slot."""
        logger = self.logger
        with integration_test_lock:
            if image in integration_test_passed and image not in integration_test_remeasure:
                return
            failures, due_at = integration_test_retry.get(image, (0, 0.0))
            if time.monotonic() < due_at:
                return
            try:
                tested = self.__run_integration_test(image)
            except Exception as e:
                logger.warning(f"Integration test of {image} failed: {e}")
                tested = None
            if tested:
                image_hash, capability_etny, capability_time_etny = tested
                record = self.__admit_capability_record(image, capability_etny, capability_time_etny)
                self.__record_store.put(image, image_hash, time.time(), record)
                integration_test_passed[image] = image_hash
                if not self.__record_missing_hold.retest_due(self.__trustedzones.get(image), record):
                    integration_test_remeasure.discard(image)
                    integration_test_retry.pop(image, None)
                    return
                integration_test_remeasure.add(image)
                outcome = "passed without a capability record under the RecordMissing hold"
            else:
                outcome = "failed"
            failures += 1
            backoff = min(INTEGRATION_TEST_RETRY_MIN_SECONDS * 2 ** (failures - 1),
                          INTEGRATION_TEST_RETRY_MAX_SECONDS)
            integration_test_retry[image] = (failures, time.monotonic() + backoff)
            logger.warning(f"Integration test of {image} {outcome} {failures} time(s); "
                           f"next attempt in {backoff // 60} min")

    def __validator_registry_address(self):
        """This network's ValidatorRegistry (config.validator_registry_addresses),
        '' for none."""
        return (config.validator_registry_addresses.get((self.__network_config.name or "").upper()) or "").strip()

    def __is_seated(self, address):
        """Whether `address` is a validator of this network's registry
        (isValidator), read up to ten times three seconds apart; a read the
        RPC never answers raises."""
        import cas_resolver
        registry = self.__w3.eth.contract(
            address=self.__w3.to_checksum_address(self.__validator_registry_address()),
            abi=cas_resolver.VALIDATOR_REGISTRY_ABI)
        answered, seated = retry(registry.caller().isValidator, self.__w3.to_checksum_address(address),
                                 attempts=10, delay=3)
        if not answered:
            raise Exception(f"isValidator({address}) failed on the RPC")
        return bool(seated)

    def __admit_capability_record(self, image, capability_etny, capability_time_etny):
        """The capability record of `image`'s passed integration test when it
        is admitted (capability.capability_record_from: the record names
        this wallet and this network's chain id and PoX contract, a seated
        validator signed both time statements, the image requires dcap, the
        network has a validator set, the run length, gflops, cuv and t1 are
        within the bounds, a v2 record passes the closing checks and the
        rate bound, and a v1 record is refused where the pricing names a
        PoxMatching), None otherwise, the reason logged. A registry read that
        fails refuses the record and keeps the test's pass."""
        logger = self.logger
        registry = self.__validator_registry_address()
        try:
            record, reason = capability.capability_record_from(
                capability_etny, capability_time_etny, self.__address, self.__trustedzones[image], bool(registry),
                time.time(), self.__network_config.chain_id, self.__network_config.contract_address, registry,
                self.__is_seated, self.__matching_network)
        except Exception as e:
            record, reason = None, f"the validator seat could not be read ({e})"
        if record is None:
            logger.info(f"Integration test of {image}: no capability record admitted: {reason}")
            return None
        logger.info(f"Integration test of {image}: record admitted (gflops {record['gflops']} "
                    f"({record['gflops'] / GFLOPS_PER_CU:.2f} CU), cuv {record['cuv']}, "
                    f"validator {record['validator']}, t1 {record['t1']}, blocks {record['block0']}..{record['block1']})")
        return record

    def __load_passed_integration_tests(self):
        """Loads the passed tests of this network's images from the record
        store into integration_test_passed, one due for its re-measure
        (capability.remeasure_due) or without its tested LAS kept
        (__tested_las_kept) or whose record the store dropped at a load
        (RecordStore.retest_pending: below CU_VERSION_MIN or without gflops,
        held in the file until the next pass) or that the RecordMissing hold
        runs again (capability.RecordMissingHold.retest_due) into
        integration_test_remeasure as well (it runs again now, the pass
        standing), and drops the records that reached CU_TTL_SECONDS; then
        marks the loaded tests the image registry's latest made stale."""
        now = time.time()
        with integration_test_lock:
            for image in self.__integration_images:
                entry = self.__record_store.get(image)
                if entry is None:
                    continue
                if entry.get('record') is not None and capability.record_expired(entry['record']['t1'], now):
                    self.logger.info(f"The capability record of {image} reached CU_TTL_SECONDS; dropped")
                    self.__record_store.drop_record(image)
                elif (entry.get('record') is not None
                      and not capability.record_admitted_on(entry['record'], self.__matching_network)):
                    self.logger.info(f"The capability record of {image} is v1, which the pricing's PoxMatching does "
                                     f"not admit; dropped, and the integration test runs again")
                    self.__record_store.drop_record(image)
                    integration_test_remeasure.add(image)
                    integration_test_retry[image] = (0, 0.0)
                integration_test_passed[image] = entry['image_hash']
                self.logger.info(f"Integration test of {image} passed at {entry['passed_at']} on {entry['image_hash']}"
                                 f"{' with a capability record' if entry.get('record') else ''}; loaded")
                if self.__record_store.retest_pending(image) and image not in integration_test_remeasure:
                    self.logger.info(f"Integration test of {image}: its stored capability record is dropped (below "
                                     f"CU_VERSION_MIN {CU_VERSION_MIN} or without gflops); it runs again")
                    integration_test_remeasure.add(image)
                    integration_test_retry[image] = (0, 0.0)
                elif (self.__record_missing_hold.retest_due(self.__trustedzones.get(image), entry.get('record'))
                      and image not in integration_test_remeasure):
                    self.logger.info(f"Integration test of {image}: its pass holds no capability record and the "
                                     f"RecordMissing hold stands; it runs again")
                    integration_test_remeasure.add(image)
                    integration_test_retry[image] = (0, 0.0)
                elif capability.remeasure_due(entry['passed_at'], now) and image not in integration_test_remeasure:
                    self.logger.info(f"Integration test of {image}: its re-measure is due: it runs again")
                    integration_test_remeasure.add(image)
                    integration_test_retry[image] = (0, 0.0)
                elif image not in integration_test_remeasure and not self.__tested_las_kept(image, entry['image_hash']):
                    self.logger.info(f"Integration test of {image}: its tested LAS is not kept; it runs again")
                    integration_test_remeasure.add(image)
                    integration_test_retry[image] = (0, 0.0)
        self.__mark_stale_integration_tests(self.__integration_images)

    def __maybe_retry_integration_tests(self):
        """Run this network's integration tests that are out of date
        (utils.integration_tests_due): one whose tested image is no longer
        the registry's latest of its name (read at most every
        INTEGRATION_TEST_REGISTRY_CHECK_SECONDS), one whose re-measure is
        pending, one that failed and whose backoff has elapsed. A test takes
        the task slot, as an order does."""
        if self.__replication_only or config.skip_integration_test:
            return
        now = time.monotonic()
        if now - self.__last_registry_check_at >= INTEGRATION_TEST_REGISTRY_CHECK_SECONDS:
            self.__last_registry_check_at = now
            self.__mark_stale_integration_tests(self.__integration_images)
        with integration_test_lock:
            due = integration_tests_due(self.__integration_images, integration_test_passed, integration_test_remeasure,
                                        integration_test_retry, now)
        probe = self.__probe_due(time.time(), now)
        # Another network may have taken the slot during the registry reads;
        # the loop does not wait on its order here, the next pass tests. On a
        # network with matching no test starts while a claim of the node can
        # still be approved: the test holds the task slot for up to 900 s, the
        # whole of the 15 minutes an approved order has to start (7.7, D81).
        # The memory probe runs in the same slot after the tests, whose
        # trustedzone record its share check reads (__run_probe_if_due).
        if (not due and not probe) or get_task_running_on():
            return
        if self.__matching is not None and self.__matching.claim_approvable():
            return
        acquire_task_slot(self.__network)
        try:
            for image in due:
                self.__run_integration_test_if_due(image)
            if probe:
                self.__run_probe_if_due()
        finally:
            release_task_slot(self.__network)
        if due:
            self.__log_runnable_trustedzones()

    def __probe_due(self, now, monotonic):
        """Whether the memory probe runs (MATCHING-SYNC-PLAN.md B02): on a
        network whose pricing names a PoxMatching and that names a
        ValidatorRegistry (our CAS gives the probe its key), with a probe
        name set (config probe_image) and a trustedzone record advertised
        (a bench record proves nothing beside none), while the stored bench
        record is due (bench_record.BenchStore.remeasure_due: none, or its
        re-measure margin reached) and the backoff after a run that admitted
        none has passed."""
        if not (self.__matching_network and self.__validator_registry_address()
                and self.__network_config.probe_image):
            return False
        if self.__advertised_record() is None or not self.__bench_store.remeasure_due(now):
            return False
        return monotonic >= self.__probe_retry[1]

    def __run_probe_if_due(self):
        """Runs the memory probe of the largest listed size that admits a
        bench record (probe_run.run_largest over probe_run.sizes_to_try of
        the offer's memory figure, the probes found by __find_probe and run
        by __run_probe), on the EPC claim of epc_claim.read_claim lowered by
        the network's epc_mib, and stores the record (bench_record.BenchStore)
        for the DP request. A claim that is not read runs no probe. A run
        that admits no record leaves the stored one standing until it
        expires and tries the same claim again after a backoff doubling from
        INTEGRATION_TEST_RETRY_MIN_SECONDS up to
        INTEGRATION_TEST_RETRY_MAX_SECONDS (OD22 A); meanwhile the offer
        states no EPC beyond the stored record's. The caller holds the task
        slot."""
        logger = self.logger
        now = time.time()
        if not self.__probe_due(now, time.monotonic()):
            return
        advertised = self.__advertised_record()
        claim, source = epc_claim.read_claim(self.__network_config.epc_mib)
        record = probe = None
        if claim is None:
            logger.warning(f"The memory probe does not run: no EPC claim is read ({source})")
        else:
            logger.info(f"The memory probe runs on an EPC claim of {claim} MiB ({source})")
            memory = self.__offer_figures(None).memory_gib
            try:
                probe, record = probe_run.run_largest(
                    probe_run.sizes_to_try(memory), self.__find_probe, lambda found: self.__run_probe(found, claim),
                    lambda found, objects: self.__admit_bench_record(found, objects, advertised), logger.info)
            except Exception as e:
                logger.warning(f"The memory probe failed: {e}")
        if record is not None:
            self.__bench_store.put(record, probe.image_hash, now)
            self.__probe_retry = (0, 0.0)
            logger.info(f"Probe {probe.size} GiB ({probe.name}, release {probe.release}): bench record admitted "
                        f"(encmem {record['encmem']} GiB, custorage {record['custorage']} GiB, epc {record['epc']} "
                        f"MiB, window {record['t1'] - record['t0']} s)")
            return
        failures = self.__probe_retry[0] + 1
        backoff = min(INTEGRATION_TEST_RETRY_MIN_SECONDS * 2 ** (failures - 1), INTEGRATION_TEST_RETRY_MAX_SECONDS)
        self.__probe_retry = (failures, time.monotonic() + backoff)
        logger.warning(f"The memory probe admitted no bench record {failures} time(s); next run in "
                       f"{backoff // 60} min")

    def __find_probe(self, size):
        """The probe of `size` GiB (probe_run.find_probe): the newest
        ECImageRegistryV4 default release listing the size, and the image
        the registry holds under the size's name (config probe_image) as
        getLatestTrustedZoneImageCertPublicKey answers it; None when the
        registry answers neither, a registry before V4 included."""
        registry = self.__image_registry.caller()

        def latest(name):
            try:
                return tuple(registry.getLatestTrustedZoneImageCertPublicKey(name, 'v3'))
            except exceptions.ContractLogicError:
                return None
        try:
            return probe_run.find_probe(size, self.__network_config.probe_image, registry.defaultReleaseCount,
                                        registry.probeMrenclave, latest)
        except (exceptions.ContractLogicError, exceptions.BadFunctionCallOutput):
            return None

    def __run_probe(self, probe, claim):
        """Runs the probe `probe` (probe_run.ProbeImage) as an integration
        test runs: its image tree and compose from IPFS, the integration
        bucket's .env holding the node's three values (probe_run.probe_env:
        this wallet, the task filesystem's free bytes, the EPC claim
        `claim`), the enclave environment from the image's own compose, the
        wait for probe.<g>.etny up to INTEGRATION_TEST_SECONDS; the texts of
        (probe.<g>.etny, probe.time.<g>.etny), read before the bucket is
        wiped, or None when the probe wrote no record. The caller holds the
        task slot."""
        logger = self.logger
        object_name = bench_record.PROBE_OBJECT.format(size=probe.size)
        time_name = bench_record.PROBE_TIME_OBJECT.format(size=probe.size)
        if not self.storage.download_many([probe.image_hash, probe.compose_hash], attempts=10, delay=3):
            logger.warning(f"Probe {probe.size} GiB: its image could not be downloaded from IPFS")
            return None
        os.chdir(self.cache_config.base_path)
        run_subprocess(
            ['docker-compose', '-f', '../docker/docker-compose-swift-stream.yml', 'up', '-d', 'swift-stream'], logger)
        self.integration_bucket_name = INTEGRATION_BUCKET
        _, free_storage = HardwareInfoProvider.get_storage_bytes(self.cache_config.base_path)
        env = probe_run.probe_env(self.__address, free_storage, claim)
        compose = f'{self.cache_config.base_path}/{probe.compose_hash}'
        try:
            self.build_prerequisites_integration_test(INTEGRATION_BUCKET, f'probe_{probe.size}', compose, env)
            self.__start_enclave_environment(probe.image_hash)
            written = self.wait_for_enclave_v2(INTEGRATION_BUCKET, object_name, INTEGRATION_TEST_SECONDS)
        except Exception as e:
            logger.warning(f"Probe {probe.size} GiB: {e}")
            written = False
        texts = None
        if written is True:
            found, probe_etny = self.swift_stream_service.get_file_content(INTEGRATION_BUCKET, object_name)
            timed, probe_time_etny = self.swift_stream_service.get_file_content(INTEGRATION_BUCKET, time_name)
            texts = (probe_etny if found else None, probe_time_etny if timed else None)
        self.__clean_up_integration_test()
        return texts

    def __admit_bench_record(self, probe, objects, advertised):
        """The bench record of the probe `probe`'s objects
        (bench_record.bench_record_from): this wallet's, on this network's
        chain id and PoX, its statements signed by a seated member of the
        network's registry, under the probe image's certificate and under
        none of the advertised trustedzone's, beside the advertised
        trustedzone record's GFLOPS; (None, reason) otherwise."""
        image, record = advertised
        try:
            found = tuple(self.__image_registry.caller().getLatestTrustedZoneImageCertPublicKey(image, 'v3'))
            trustedzone_certs = [found[1]] if str(found[1] or '').strip() else []
        except exceptions.ContractLogicError:
            trustedzone_certs = []
        try:
            return bench_record.bench_record_from(
                objects[0], objects[1], probe.size, self.__address, time.time(), self.__network_config.chain_id,
                self.__network_config.contract_address, self.__validator_registry_address(), self.__is_seated,
                [probe.cert], trustedzone_certs, record['gflops'])
        except Exception as e:
            return None, f"the validator seat could not be read ({e})"

    def __retest_requirement(self, trustedzone):
        """Run now, past any backoff, the failed integration tests that decide
        whether this node runs `trustedzone`: its own when it has one, else
        those of the platform requirement it names. Nothing under
        SKIP_INTEGRATION_TEST or on a replication-only handle, which run no
        test. The caller holds the task slot."""
        if self.__replication_only or config.skip_integration_test:
            return
        if trustedzone in self.__integration_images:
            images = [trustedzone]
        else:
            requirement = self.__trustedzones.get(trustedzone)
            images = [image for image in self.__integration_images
                      if self.__trustedzones[image] == requirement]
        for image in images:
            if image in integration_test_passed:
                continue
            with integration_test_lock:
                failures, _ = integration_test_retry.get(image, (0, 0.0))
                integration_test_retry[image] = (failures, 0.0)
            self.__run_integration_test_if_due(image)

    def __latest_trustedzone_image(self, image):
        """The registry's latest certified trustedzone of name `image`:
        (image hash, compose hash), or None when the registry holds no image
        of that name. Raises on any other failure of the read."""
        time.sleep(self.__network_config.rpc_delay / 1000)
        try:
            [enclave_image_hash, _,
             docker_compose_hash] = self.__image_registry.caller().getLatestTrustedZoneImageCertPublicKey(image, 'v3')
        except exceptions.ContractLogicError:
            return None
        return enclave_image_hash, docker_compose_hash

    def __mark_stale_integration_tests(self, images):
        """Drop the passed integration tests among `images` whose tested image
        is no longer the registry's latest of its name (utils.
        stale_integration_tests), with their records, so the test runs again
        on the latest; a name the registry no longer holds counts as stale. A
        read the registry does not answer leaves that name's test standing.
        A passed test due for its re-measure (capability.remeasure_due) is
        marked to run again (integration_test_remeasure) and stands with its
        record until the new test passes or the record reaches
        CU_TTL_SECONDS, when the record alone is dropped. Returns the names
        whose test runs again."""
        now = time.time()
        with integration_test_lock:
            passed = {image: integration_test_passed[image] for image in images if image in integration_test_passed}
        latest = {}
        for image in passed:
            try:
                found = self.__latest_trustedzone_image(image)
            except Exception as e:
                self.logger.warning(f"Could not read the image registry's latest {image} ({e}); its test stands")
                continue
            latest[image] = found[0] if found else None
        stale = stale_integration_tests(passed, latest)
        for image in stale:
            self.logger.info(f"Integration test of {image} ran on {passed[image]}; the image registry now "
                             f"certifies {latest[image] or 'no image'}: it runs again")
            with integration_test_lock:
                if integration_test_passed.get(image) == passed[image]:
                    del integration_test_passed[image]
                    integration_test_remeasure.discard(image)
                    integration_test_retry[image] = (0, 0.0)
                    self.__record_store.drop(image)
        due = (self.__record_store.remeasure_due(now) & passed.keys()) - stale
        for image in due:
            with integration_test_lock:
                if image in integration_test_remeasure or integration_test_passed.get(image) != passed[image]:
                    continue
                integration_test_remeasure.add(image)
                integration_test_retry[image] = (0, 0.0)
            self.logger.info(f"Integration test of {image} passed {int(now - self.__record_store.get(image)['passed_at'])} s "
                             f"ago; its re-measure is due: it runs again")
        for image in self.__record_store.expired(now) & set(images):
            self.logger.info(f"The capability record of {image} reached CU_TTL_SECONDS; dropped")
            self.__record_store.drop_record(image)
        return stale | due

    def __runnable_trustedzones(self):
        """The trustedzones of this network this node runs
        (utils.runnable_trustedzones): one with an integration test of its
        own once that test passed, any other once a passed integration test
        covers its platform requirement; every one under
        SKIP_INTEGRATION_TEST, none on a replication-only handle."""
        if self.__replication_only:
            return set()
        if config.skip_integration_test:
            return set(self.__trustedzones)
        return runnable_trustedzones(self.__trustedzones, self.__integration_images, integration_test_passed)

    def __log_runnable_trustedzones(self):
        runnable = self.__runnable_trustedzones()
        if not runnable:
            self.logger.warning("No integration test passed: the agent takes no request on "
                                "this network until one does")
            return
        met = sorted({self.__trustedzones[name] for name in runnable})
        self.logger.info(f"Platform meets {' and '.join(met)}: runs {', '.join(sorted(runnable))}")

    @staticmethod
    def __requested_trustedzone(image_metadata):
        """Field 2 of a v3 request's image metadata, the trustedzone its
        challenge is sealed to; None for metadata that is not v3."""
        fields = str(image_metadata or '').split(':')
        return fields[2] if fields[0] == 'v3' and len(fields) > 2 else None

    def __trustedzone_refusal(self, image_metadata):
        """Why this node does not run the trustedzone a request names in its
        image metadata, or None when it does."""
        trustedzone = self.__requested_trustedzone(image_metadata)
        if trustedzone is None:
            return "its image metadata is not v3"
        requirement = self.__trustedzones.get(trustedzone)
        if requirement is None:
            return f"{trustedzone!r} is not a trustedzone of this network"
        if trustedzone not in self.__runnable_trustedzones():
            if trustedzone in self.__integration_images:
                return f"the integration test of {trustedzone} has not passed on this platform"
            return (f"{trustedzone} needs {requirement} and no {requirement} "
                    f"integration test passed on this platform")
        return None

    def __dp_metadata4(self, advertised):
        """A DP request's metadata4 (capability.metadata4): the trustedzones
        of this network this node runs, the record's first, the peer id of
        its IPFS node, empty when Kubo does not answer, the started-row
        capability and, with `advertised` = (image, record), the record's
        six cu keys."""
        try:
            peer_id = self.storage.peer_id()
        except Exception as e:
            self.logger.warning(f"IPFS peer id unavailable for the DP request: {e}")
            peer_id = ""
        image, record = advertised if advertised else (None, None)
        return capability.metadata4(self.__runnable_trustedzones(), image, peer_id, record)

    def __can_run_auto_update(self, file_path, interval):
        current_timestamp = int(time.time())
        if os.path.exists(file_path):
            with open(file_path, 'r') as file:
                value = file.read().strip()
                if not value.isdigit():
                    saved_timestamp = 0
                else:
                    saved_timestamp = int(value)

            if current_timestamp - saved_timestamp >= interval:
                return True
            else:
                return False
        else:
            return True


    def __write_auto_update_cache(self, file_path, interval):
        current_timestamp = int(time.time())
        if os.path.exists(file_path):
            with open(file_path, 'r') as file:
                value = file.read().strip()
                if not value.isdigit():
                    saved_timestamp = 0
                else:
                    saved_timestamp = int(value)

            if current_timestamp - saved_timestamp >= interval:
                with open(file_path, 'w') as file:
                    file.write(str(current_timestamp))
                return True
            else:
                return False
        else:
            with open(file_path, 'w') as file:
                file.write(str(current_timestamp))

            return True


    def __call_heart_beat(self):
        logger = self.logger

        # A network with matching sends its one heartbeat to PoxMatching, once
        # per slot of its slotSeconds at the node's offset, and none to
        # ECHeartBeat (MATCHING-DESIGN.md 7.2, D20).
        if self.__matching is not None:
            self.__matching_tick()
            return

        if self.__network == 'TESTNET':
            heartbeat_frequency = 1 * 60 * 60 - 60;
        elif self.__network == 'POLYGON':
            heartbeat_frequency = 12 * 60 * 60 - 60;
        else:
            heartbeat_frequency = 12 * 60 * 60 - 60;

        if self.__can_run_auto_update(self.cache_config.heart_beat_log_file_path, heartbeat_frequency):

            if not self.__runnable_trustedzones():
                self.__write_auto_update_cache(self.cache_config.heart_beat_log_file_path, heartbeat_frequency);
                logger.info('Skipping hearbeat on inactive network...');
                return

            logger.info(f"Calling hearbeat... pox={'2.0' if self.__pox_is_20 else 'legacy'}")
            params = [
                "v" + config.version
            ]

            max_retries = 20
            retries = 0


            while True:
              try:
                time.sleep(self.__network_config.rpc_delay/1000)
                unicorn_txn = self.__heart_beat.functions.logCall(*params).build_transaction(self.get_transaction_build())
                _hash = self.send_transaction(unicorn_txn)
                logger.info(f"{_hash} pending... ")
                receipt = self.__w3.eth.wait_for_transaction_receipt(_hash, timeout=RECEIPT_TIMEOUT_SECONDS)
                if receipt.status == 1:
                    logger.info(f"{_hash} confirmed!")
                    logger.info('Heart beat successfully called...')
                    self.__write_auto_update_cache(self.cache_config.heart_beat_log_file_path, heartbeat_frequency);
                    break
              except Exception as e:
                retries += 1
                logger.warning(f"Warning while sending heartbeat. Retry {retries}/{max_retries}. Message: {e}")
                if retries == max_retries:
                    logger.error("Maximum retries reached. Aborting.")
                    raise
                time.sleep(5)

class SGXDriver:
    def __init__(self):
        try:
            subprocess.call(['bash','../ubuntu/etny-node-provision-sgx.sh'])
        except Exception as e:
            pass

def answer_drained_handover_request(network_name):
    """A --handover request in the marker file of a network whose agent
    drains (a handover announced already) is answered refused."""
    path = broker.handover_request_path(CacheConfig(network_name).base_path)
    if broker.read_handover_request(path) is not None:
        broker.write_handover_answer(path, {'refused': 'a handover is announced already'})


def process_network(network):
    """
    Processes a single network configuration.
    
    Args:
        network (NetworkConfig): The network configuration to process.
    
    Raises:
        Exception: Propagates exceptions after logging.
    """

    if stop_event.is_set():
        config.logger.warning(f"[{network.name}] Stopping network processing due to interrupt.")
        return

    if network.name in drained_networks:
        # A handover was announced on this network earlier in the process
        # (the daily restart rebuilds the handles): no handle, no integration
        # test, no DP request; idle until the operator stops the process.
        logger.info(f"[{network.name}] A handover was announced on this network; idle until the agent is stopped")
        while not stop_event.is_set():
            answer_drained_handover_request(network.name)
            time.sleep(5)
        return

    app = None
    try:
        app = EtnyPoXNode(network)
        app.cache_dp_requests()
        app.resume_pending_dp_requests()
        app.resume_available_dp_requests()
        app.resume_processing()

        logger.info(f"[{network.name}] Exiting")
        return(f"[{network.name}] Exiting")

    except Exception as e:
        logger.error(f"[{network.name}] An error occurred: {e}")
        raise  # Re-raise the exception after logging
    finally:
        # This loop re-enters immediately, building another handle. Closing on
        # both the clean and the error path is what stops one pool per
        # iteration accumulating in CLOSE-WAIT.
        if app is not None:
            app.close()

def get_task_running_on():
    """
    Gets the shared network name in a thread-safe way.
    """
    global task_running_on 
    with task_lock:
        return task_running_on 

def reset_task_running_on():
    """
    Clears the task slot regardless of who holds it.

    Only for the restart path, which runs after executor.shutdown(wait=True)
    when no thread holds the slot. Everything else must use release_task_slot
    so it cannot clear another network's ownership.

    notify_all, not notify: this drops ownership without handing off to a
    specific waiter, and a waiter parked in acquire_task_slot is only woken by
    a notify on task_cond.
    """
    global task_running_on
    with task_cond:
        task_running_on = None
        task_cond.notify_all()


def acquire_task_slot(name):
    """
    Blocks until the task slot is free, then takes it for `name`.

    The test and the take happen under a single hold of task_lock. Testing in
    a polling loop and then taking the slot in a second call releases the lock
    in between, so two networks can both observe None and both take the slot --
    and the second one's release then clears the first one's ownership.

    task_cond is notified by release_task_slot, so a waiter wakes on release
    rather than polling.
    """
    global task_running_on
    with task_cond:
        while task_running_on is not None:
            task_cond.wait()
        task_running_on = name


def release_task_slot(name):
    """
    Releases the task slot, but only if `name` still holds it.

    The ownership test keeps a late release from clearing a slot that another
    network has since taken. Returns True when this caller released it.
    """
    global task_running_on
    with task_cond:
        if task_running_on != name:
            return False
        task_running_on = None
        task_cond.notify()
        return True

_enclave_cleanup_lock = threading.Lock()
_enclave_cleanup_done = False

def terminate_stale_enclave_containers():
    """Remove the enclave containers a previous run of the agent left (a
    restart during an order leaves them up): a leftover container with an
    order compose's container name would stand in for the order's own.

    Runs once per process (_enclave_cleanup_done), before any network thread
    starts an order's enclaves, so it never removes the containers of an
    order in progress. The shared, always-on las_Qm... attestation service is
    not matched; the per-order containers are. Never raises.
    """
    global _enclave_cleanup_done
    with _enclave_cleanup_lock:
        if _enclave_cleanup_done:
            return
        _enclave_cleanup_done = True

    logger = config.logger
    # Fixed container_name values from the enclave docker-compose files. 'las'
    # is the per-order Local Attestation Service the order compose starts (exact
    # name 'las'); it is distinct from the shared, always-on 'las_Qm...' service,
    # which is matched by a different name and therefore untouched here.
    names = ['etny-securelock', 'etny-trustedzone', 'etny-validator', 'las']
    try:
        for name in names:
            run_subprocess(['docker', 'rm', '-f', name], logger)
        # Sweep any other stragglers by image, in case a name ever changes: any
        # container built from a localhost:5000/etny-* enclave image.
        try:
            out = subprocess.Popen(
                ['docker', 'ps', '-aq', '--filter', 'ancestor=localhost:5000/etny-securelock',
                 '--filter', 'ancestor=localhost:5000/etny-trustedzone',
                 '--filter', 'ancestor=localhost:5000/etny-validator'],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            ids, _ = out.communicate()
            ids = [i for i in ids.decode().split() if i] if ids else []
            for cid in ids:
                run_subprocess(['docker', 'rm', '-f', cid], logger)
        except Exception:
            pass
        logger.info("Startup cleanup: removed any stale enclave containers")
    except Exception as e:
        logger.warning(f"Startup enclave-container cleanup skipped: {e}")

# The payload intake of a replication-only process (ipfs_intake.PayloadIntake),
# or None. Each network's replication handle registers its contract and Kubo
# with it as it comes up.
_payload_intake = None

def start_esr_replication_for_network(network):
    """Start the ESR + protocol-result replication thread for one network.

    Paired with the network's resilient_process thread: it mirrors THIS
    network's on-chain results and ESR state hashes into the node's IPFS, using
    that network's own contracts/RPC. Started exactly once per network per
    process (guarded); the worker owns a dedicated EtnyPoXNode built for
    replication so it never contends with the order-processing instance.
    """
    net_name = network.name
    with _esr_replication_lock:
        if net_name in _esr_replication_started:
            return
        _esr_replication_started.add(net_name)

    # The replication handles are constructed a short delay apart per
    # network: each builds a node (w3, contracts, storage) while the
    # order-processing instances construct too.
    delay = _esr_replication_stagger_slot()

    def _worker():
        if delay:
            time.sleep(delay)
        config.logger.info(f"[esr-replication:{net_name}] building replication handle (delay {delay}s)")
        # Build a dedicated node handle for this network's replication. The SGX
        # integration test and the gas-wait loop are both skipped for a
        # replication-only handle, so construction never blocks on them.
        # A handle that cannot be built (the RPC unreachable at boot) is built again, after a delay doubling from
        # 30 seconds to 30 minutes.
        node = None
        retry_in = 30
        while node is None:
            try:
                node = EtnyPoXNode(network, replication_only=True)
            except Exception as e:
                config.logger.warning(f"[esr-replication:{net_name}] could not start ({e}); trying again in {retry_in}s")
                time.sleep(retry_in)
                retry_in = min(retry_in * 2, 1800)

        if _payload_intake is not None:
            # An -unsafe network's requests are on the contract of the network
            # it is named after, so the intake takes them under both names.
            for name in filter(None, (net_name, config.unsafe_twin(net_name))):
                _payload_intake.register_network(name, *node.intake_backend())

        # Do not replicate until this network's integration tests have each run
        # once, passed or failed. Replication fetches/pins ESR blobs and touches
        # IPFS; holding it until then keeps startup focused on the tests (which
        # gate order processing) and avoids competing for IPFS/CPU with them. A
        # replication-only process runs no test, so it never waits for one.
        if not getattr(config, 'skip_integration_test', False) \
                and not getattr(config, 'replication_only', False):
            settled = tests_settled(net_name)
            config.logger.info(
                f"[esr-replication:{net_name}] waiting for this network's integration "
                f"tests before starting replication")
            settled.wait()
            config.logger.info(
                f"[esr-replication:{net_name}] integration tests have run; starting replication")

        config.logger.info(f"[esr-replication:{net_name}] paired replication thread started")
        node.run_esr_replication_loop()

    t = threading.Thread(target=_worker, name=f"esr-replication-{net_name}", daemon=True)
    t.start()

class TaskManager:
    def __init__(self):
        self.executor = None
        self.futures = []

    def resilient_process(self, network):
        # Pair an ESR + protocol-result replication thread with THIS network's
        # processing thread: it mirrors the results and ESR state hashes for
        # this network only (its own contracts, RPC and IPFS), keeping them
        # pinned in the node's IPFS. Started once here, alongside the network
        # loop, rather than from EtnyPoXNode.__init__ (which is re-created every
        # cycle and blocks on the gas-wait / integration test before it could
        # launch anything). Daemon so it never blocks shutdown.
        start_esr_replication_for_network(network)
        while not stop_event.is_set():
            try:
                process_network(network)
            except Exception as e:
                logger.error(f"[{network.name}] Restarting due to error: {e}")
                release_task_slot(network.name)
                time.sleep(2)  # brief delay before retry
            else:
                release_task_slot(network.name)
                logger.info(f"[{network.name}] Process exited cleanly. Restarting.")
                time.sleep(2)  # restart after clean exit

    def start_threads(self, network_configs):
        logger.info("Starting new threads...")
        # Each resilient_process is an infinite per-network loop that holds
        # its worker for the life of the process, so the pool has one worker
        # per network.
        worker_count = max(len(network_configs), 1)
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=worker_count)
        self.futures = [
            self.executor.submit(self.resilient_process, net) for net in network_configs
        ]

def initiate_restart(network_configs, task_manager):
    """
    1) Signal the old tasks to stop.
    2) Wait for them to finish.
    3) Shutdown the old executor.
    4) Clear stop_event and start fresh tasks in the same TaskManager.
    """
    logger.info("Initiating restart...")

    # 1) Tell current tasks to stop
    stop_event.set()

    # 2) Wait until all futures are done
    while not all(f.done() for f in task_manager.futures):
        logger.info("Waiting for current tasks to finish...")
        time.sleep(2)

    logger.info("All current tasks have stopped.")

    # 3) Shut down the old executor
    task_manager.executor.shutdown(wait=True)
    logger.info("Old executor shut down.")

    # 4) Clear the stop flag
    stop_event.clear()

    reset_task_running_on()

    # 5) Start fresh threads (re-using the same TaskManager object)
    task_manager.start_threads(network_configs)
    logger.info("New threads started after restart.")

def run_scheduler(interval, network_configs, task_manager):
    """
    Runs in a background thread: every `interval` seconds, initiate_restart().
    """
    while True:
        time.sleep(interval)
        initiate_restart(network_configs, task_manager)


def handover_command(argv):
    """The `--handover --network <name> [--appoint <node>]` command: writes
    the request into node/<network>/handover.json, which the agent running
    that network reads at the next idle point of its order, and prints the
    answer it writes back within HANDOVER_REQUEST_TIMEOUT_SECONDS. <name>
    is the network's name or its generation word (config.network_name).
    Exits 0 on an announcement, 1 on a refusal, 2 without an answer."""
    arguments = broker.handover_command_arguments(argv)
    network = config.network_name(arguments.network)
    if network not in config.available_networks():
        print(f"unknown network {arguments.network!r}; one of: {', '.join(sorted(config.available_networks()))}; "
              f"generation words: {config.generation_words_text(config.available_networks())}")
        return 2
    path = broker.handover_request_path(CacheConfig(network).base_path)
    broker.write_handover_request(path, arguments.appoint, time.time())
    print(f"handover requested for the order running on {network}"
          f"{' with appointee ' + arguments.appoint if arguments.appoint else ''}; waiting for the agent's answer")
    answer = broker.await_handover_answer(path)
    if answer is None:
        print(f"no answer from the agent within {HANDOVER_REQUEST_TIMEOUT_SECONDS} s (is it running on {network}?)")
        return 2
    if answer.get('announced'):
        print(f"handover announced: blocks {answer.get('fromBlock')} to {answer.get('toBlock')} "
              f"(slot {answer.get('slot')}), TXID {answer.get('tx')}")
        return 0
    print(f"handover refused: {answer.get('refused')}")
    return 1


def install_sighup_handler():
    """SIGHUP (the unit's KillSignal): with a reserved order running the
    order's agent announces a handover, serves to the window, posts the
    result and exits (handover_signal); with none the process exits at
    once, the signal's effect before. Platforms without SIGHUP install
    nothing."""
    sighup = getattr(signal, 'SIGHUP', None)
    if sighup is None:
        return

    def on_sighup(signum, frame):
        if not reserved_orders_running:
            logger.info("SIGHUP received with no reserved order running; exiting")
            os._exit(0)
        logger.info(f"SIGHUP received: the reserved order(s) {sorted(reserved_orders_running.values())} are handed over "
                    f"before the exit")
        handover_signal.set()

    signal.signal(sighup, on_sighup)


if __name__ == '__main__':

    if '--handover' in sys.argv[1:]:
        sys.exit(handover_command(sys.argv[1:]))

    network_names = list(config.NETWORKS.keys())

    parser = config.parse_arguments(network_names)
    args, unknown_args = parser.parse_known_args()

    if unknown_args:
       # Option names only: the values of the start script's arguments
       # include the result wallet's private key.
       config.logger.warning("Ignored unrecognized arguments: "
                             f"{' '.join(a for a in unknown_args if a.startswith('--'))}")

    try:
        if config.replication_only:
            # A mirror: no SGX driver, no enclave containers, no order loop.
            # Every configured network gets its replication thread, and the
            # payload intake when IPFS_INTAKE_BIND is set.
            network_configs = config.parse_networks(args, parser, network_names)
            if config.ipfs_intake_bind:
                import ipfs_intake
                _payload_intake = ipfs_intake.PayloadIntake(
                    ledger_path=str(config.base_path / 'ipfs_intake_ledger.json'),
                    bind=config.ipfs_intake_bind, logger=config.logger,
                    max_bytes=config.ipfs_intake_max_bytes,
                    retention_seconds=config.ipfs_intake_retention_seconds)
                _payload_intake.start()
            for network in network_configs:
                start_esr_replication_for_network(network)
            logger.info("Replication-only agent running. Press Ctrl+C to stop.")
            while True:
                time.sleep(1)

        sgx = SGXDriver()
        network_configs = config.parse_networks(args, parser, network_names)

        # Remove the enclave containers a previous run left, before any
        # network thread starts an order's enclaves.
        terminate_stale_enclave_containers()

        install_sighup_handler()

        # Create a TaskManager to hold executor/futures
        task_manager = TaskManager()

        # Start the first batch of threads
        task_manager.start_threads(network_configs)

        # The scheduler restarts the network threads once a day.
        scheduler_thread = threading.Thread(
            target=run_scheduler,
            args=(24 * 60 * 60, network_configs, task_manager),
            daemon=True  # daemon=True so it won't block process exit
        )
        scheduler_thread.start()

        # Keep main alive.
        logger.info("Main thread running. Press Ctrl+C to stop.")
        while True:
            time.sleep(1)

    except EnvironmentError as env_err:
        logger.error(f"Environment configuration error: {env_err}")
        sys.exit(1)
    except argparse.ArgumentError as arg_err:
        logger.error(f"Argument parsing error: {arg_err}")
        sys.exit(1)
    except Exception as e:
        logger.exception(f"An unexpected error occurred: {e}")
        sys.exit(1)
