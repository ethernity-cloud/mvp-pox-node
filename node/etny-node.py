#!/usr/bin/python3

import io, os, re, time, json, sys, argparse, threading
import contextlib
import http.client
import math
import stat
import signal
from collections import namedtuple
from types import SimpleNamespace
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

from utils import order_bucket_name, scone_queues, enclave_compose_env, run_subprocess_status, run_subprocess_bounded, environment_failure, record_enclave_image_tree, enclave_image_record, ENCLAVE_IMAGES_LEAVING, ENCLAVE_IMAGES_LEAVING_MAX, network_keeps, write_beside, enclave_image_ids, image_id, await_enclave_runtime, tree_image_tag, las_of_tested_tree, passed_las_tag, candidate_las_names, block_ranges, retry, Storage, Cache, ListCacheWithTimestamp, subprocess, get_node_geo, HardwareInfoProvider, canonical_cid, request_cids, PEER_MULTIADDR, next_registered_image, enclave_failure, enclave_may_have_failed, docker_container_states, docker_container_log_tail, stale_integration_tests, integration_tests_due, runnable_trustedzones, unsafe_only_platform, UNSAFE_TRUSTEDZONE_SUFFIX, image_trees, extracted_image_trees, record_extracted_image_tree, forget_extracted_image_tree, stale_image_trees, directory_size, remove_tree, pin_reasons, removal_leftovers, earlier_files, unreadable_pin_caches, ArchiveRefused, refused_content, REQUEST_CID_FIELDS, OtherBytes, hold_collection, FILE_KIND, DIRECTORY_KIND, integration_env, order_challenge, CHALLENGE_MAX_BYTES, env_file_text, order_env, GFLOPS_PER_CU, CONTEXT_TEST_OBJECT_MAX_BYTES, CAPABILITY_OBJECT_MAX_BYTES, CAPABILITY_TIME_OBJECT_MAX_BYTES, DeadlinePassed, time_left, read_within, FetchLimit, BoundReached
from utils import ComposeUp, compose_up_of, compose_v1, compose_api_version, file_gives_cid
from utils import container_look, refused_in_log, trustedzone_refused, CollectionHold, shown, spooled_pins, asking, WaitGaveWay
from utils import ask_meanwhile, taken_within, PinAborted
from utils import held_device_nodes, requested_trustedzone, utf8_text, TREE_HOLDS_PASS_SECONDS
import certified_builds
import scone_image
import compose_form
import pox20
import pox_client
import sends
import capability
import bench_record
import epc_claim
import probe_run
from probe_run import ProbeNotJudged
import gas_profile
import broker
import matching_node
import offer_shape
import node_record
import record_request
import record_step
import standing
import placement
import order_rows
import order_run
import verdicts
import acceptance
import keeper_place
import own_handover
from constants import ORDER_START_SECONDS, ORDER_FETCH_SECONDS, ORDER_TREE_MAX_BYTES, ORDER_DATA_MAX_BYTES, SESSION_MESSAGE_MAX_BYTES,INTEGRATION_BUCKET, INTEGRATION_TEST_SECONDS, INTEGRATION_TEST_RETRY_MIN_SECONDS, INTEGRATION_TEST_RETRY_MAX_SECONDS, INTEGRATION_TEST_REGISTRY_CHECK_SECONDS, CU_VERSION_MIN, RPC_REPLICA_LAG_BLOCKS
from models import DORequest, Order
import store_access
from swift_stream_service import SwiftStreamService, object_store_start, object_store_up, OBJECT_STORE_UP_SECONDS, \
    STORE_DATA, StoreNotReached
from cache_config import CacheConfig, ORDERS_DIR, POX_FILE

logger = config.logger 
# The task slot: the network whose order, integration test or probe runs,
# None while none does; read and changed under task_lock
# (get_task_running_on, try_acquire_task_slot, release_task_slot).
task_running_on = None
task_lock = threading.Lock()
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
#   integration_test_lock     Held across a whole test, so one test
#                             runs at a time: the tests share the docker and
#                             swift-stream scaffolding and the SGX device.
#                             The state below is read and written without it,
#                             the entries of an image by the loop of its
#                             network alone.
#   integration_test_passed   {image name: IPFS hash of the registry's latest
#                             trustedzone image of that name whose test
#                             passed}.
#   integration_test_retry    {image name: (failures, time.monotonic() at which
#                             it may run again)} for the images that failed.
#   integration_test_judged   {image name: (image hash, compose hash)} of the
#                             registry's image of that name whose failed test
#                             judged it: its enclaves were started and the
#                             object store answered at the wait's end and to
#                             the read of the object it held then, or the
#                             node refuses its content or its compose. The
#                             failures counted beside none judged nothing: the
#                             registry was not read, a file not fetched, the
#                             environment not prepared or not started, or the
#                             store gave one of the two no answer. Out with a pass
#                             and with another image of the name.
#   integration_test_remeasure {image name} whose passed test runs again for a
#                             new capability record (capability.remeasure_due);
#                             the pass and its record stand until the new test
#                             passes.
#   integration_tests_settled {network name: Event}, set once each of that
#                             network's test images has run once; read through
#                             tests_settled().
#   platform_test_images      {network name: its test images} of the handles
#                             bound to their PoX, which the
#                             unsafe-only rule reads (platform_is_unsafe_only);
#                             a handle enters it there (count_test_images) and
#                             leaves it when its construction raises
#                             (process_network) and when the daily restart
#                             starts its network's thread again
#                             (initiate_restart); emptied at the agent's
#                             start (forget_every_test_image).
#   unsafe_only_said          Set while the unsafe-only rule held at its last
#                             look (platform_is_unsafe_only), which logs the
#                             looks at which it begins and ends to hold.
integration_test_lock = threading.Lock()
integration_test_passed = {}
integration_test_retry = {}
integration_test_judged = {}
integration_test_remeasure = set()
integration_tests_settled = {}
platform_test_images = {}
unsafe_only_said = threading.Event()
unsafe_only_lock = threading.Lock()


@contextlib.contextmanager
def one_test_at_a_time():
    """integration_test_lock held while the block runs, waited for as long as
    the test of another network lasts; what the waits of this thread ask
    (utils.asking) is asked meanwhile (utils.taken_within)."""
    taken_within(integration_test_lock, math.inf)
    try:
        yield
    finally:
        integration_test_lock.release()


# How often a handle the unsafe-only rule stops reads the rule again
# (resume_processing), in seconds: a chosen value.
UNSAFE_ONLY_LOOK_SECONDS = 60
# Held by each handle's removal of the state of another PoX
# (EtnyPoXNode.__reset_state_of_another_pox) over its read and write of the
# network's POX_FILE and its removals, so that two handles of one network
# made at once remove the state and write the file once.
pox_state_lock = threading.Lock()
# The container names every published dApp compose gives its enclaves, polled
# while an order's result is awaited (wait_for_enclave_v2): the trustedzone
# writes the awaited result, the securelock writes its own for the trustedzone.
ENCLAVE_TRUSTEDZONE = 'etny-trustedzone'
ENCLAVE_SECURELOCK = 'etny-securelock'
ENCLAVE_CONTAINERS = (ENCLAVE_TRUSTEDZONE, ENCLAVE_SECURELOCK)
ENCLAVE_CONTAINER_POLL_SECONDS = 10
# The composes' local attestation service, and the registry the agent pulls an
# order's enclave images from (__pull_enclave_images).
ENCLAVE_LAS = 'las'
REGISTRY_CONTAINER = 'registry'
# The names the containers of an enclave environment run under: the services
# the compose form takes (container_name is the service's name) and the
# registry an order's images are pulled from (remove_enclave_environment).
ENVIRONMENT_CONTAINER_NAMES = (ENCLAVE_SECURELOCK, ENCLAVE_TRUSTEDZONE, ENCLAVE_LAS, REGISTRY_CONTAINER)
# The registry's image, named by its digest: registry:2 for amd64, created
# 2023-10-02 (`docker image inspect --format '{{.RepoDigests}}' registry:2`),
# whose `docker image inspect` by this reference prints the image ID of that
# digest. On docker 29.9.2 (containerd image store) a digest reference
# resolves within its own repository, to the image a record of that
# repository holds under the digest, and is pulled when no record does. The
# agent makes sure it holds the image before it takes a request
# (held_registry_image), keeps its image ID, names it REGISTRY_HOLDER and
# runs the registry container from that ID.
REGISTRY_IMAGE = 'registry@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373'
# The agent's own name for the registry image, a repository of the agent's
# tagged with REGISTRY_IMAGE's digest. It is no argument of any removal, nor
# is the image's ID (__drop_enclave_images).
REGISTRY_HOLDER = f"etny-agent-registry:{REGISTRY_IMAGE.rsplit(':', 1)[1]}"
# The object store's image, as node/docker/docker-compose-swift-stream.yml
# names it on its `image:` line. It is no argument of any removal, nor is the
# image ID it names (__drop_enclave_images).
OBJECT_STORE_IMAGE = ('registry.ethernity.cloud:443/debuggingdelight/ethernity-cloud-sdk-registry/minio/minio'
                      '@sha256:19fa0d065ec0673bc6016d9fe108a0010ccb4a44d9eda0eb65895e6977a8bc2d')
# How long after a pull of REGISTRY_IMAGE the next one is tried, in seconds:
# at most four pulls an hour from one process; a process's start may pull at
# once (registry_image's pull_after starts at 0).
REGISTRY_PULL_INTERVAL_SECONDS = 900
# How long an integration test the missing registry image held back waits
# before it is tried again (__run_integration_test_if_due): a chosen value,
# short of the pull's interval; each try costs at most two image inspects.
REGISTRY_TEST_WAIT_SECONDS = 60
# How long no integration test and no memory probe of a handle that takes the
# task slot itself is started after one gave way because the node's orders on
# a network of the process were not read (__give_way): a chosen value, each
# try costing the reads before its slot.
ORDERS_UNREAD_WAIT_SECONDS = 60
# The compose project of every docker-compose run on an order's or an
# integration test's compose (`-p`, __enclave_compose; the file the agent
# writes names no project, and the form refuses a compose's top-level
# `name`), and the label docker-compose gives each container of a project,
# whose value is the project's name.
ENCLAVE_COMPOSE_PROJECT = 'etny-enclave'
COMPOSE_PROJECT_LABEL = 'com.docker.compose.project'
# The options of `docker-compose up` of an enclave compose where the node's
# docker-compose takes `--pull never` (read_compose_up, at the process's
# start), and before that read: no image is pulled and none is built. With an
# image docker does not hold, docker-compose v5.6.1's `up -d --pull never
# --no-build` exits 1 with "No such image", asks no registry and starts no
# build, also for a service with `build:`.
ENCLAVE_UP_OPTIONS = ('--pull', 'never', '--no-build')
# What `up` of an enclave compose runs with on this node (utils.ComposeUp),
# read once at the process's start (read_compose_up); until then
# ENCLAVE_UP_OPTIONS.
_compose_up = ComposeUp(None, ENCLAVE_UP_OPTIONS, True)
# How long a docker command that reads (`docker image inspect`, `docker
# images`, `docker ps`, `docker network ls`) runs before its process group is
# ended (utils.run_ended_at), in seconds: a chosen value.
DOCKER_INSPECT_SECONDS = 15
# How long a docker command that changes a container, a network or an
# image's name runs before its process group is ended: `docker tag`, `rmi`,
# `rm -f`, `network rm`, and `run -d` of the registry from an image docker
# holds. A chosen value.
DOCKER_CHANGE_SECONDS = 120
# How long `docker pull` of REGISTRY_IMAGE from Docker Hub runs before its
# group is ended: a chosen value.
REGISTRY_PULL_SECONDS = 600
# How long one `docker-compose up -d` of an enclave compose runs before its
# group is ended: a chosen value; within an order or a test the start
# deadline bounds it too. An `up` whose group is ended leaves what it had
# made under the project's label, which the removal by label takes whole.
ENCLAVE_UP_SECONDS = 120
# How long the agent waits, once `docker run` of the registry container
# exited 0, for the registry to answer `GET /v2/` on localhost:5000 with
# status 200 before the first `docker pull` of an image tree
# (registry_answers, __pull_enclave_images): a chosen value. docker takes
# connections on the container's published port from its start, before the
# registry in it listens; on docker 27.3.1 such a connection is reset.
REGISTRY_ANSWER_SECONDS = 30
# The time limit of one request of that wait, and the pause before the next
# request after one that got no answer of status 200, in seconds: chosen
# values.
REGISTRY_ASK_SECONDS = 2
REGISTRY_ASK_INTERVAL_SECONDS = 0.1
# How long after a `docker pull` of an image tree's image that exited other
# than 0 the pull is run a second time, in seconds: a chosen value.
ENCLAVE_PULL_RETRY_SECONDS = 2
# How long after a try that gave an order's compose no tested LAS
# (__tag_tested_las) the second is made, in seconds, and at most how often
# docker is asked whether it holds the tested LASes of the trustedzones the
# node runs for the reasons to take no order (__without_tested_las), in
# seconds; and after how many such looks in turn, each TESTED_LAS_ASK_SECONDS
# or more after the one before, that docker gave no answer to, that is a
# reason of its own: chosen values.
TESTED_LAS_AGAIN_SECONDS = 2
TESTED_LAS_ASK_SECONDS = 300
TESTED_LAS_UNANSWERED_LOOKS = 3
# How long the pull of a request's images before its placement
# (__placement_pull) takes in all, in seconds: a chosen value. Its commands
# end PLACEMENT_PULL_CLOSING_SECONDS before that, which are left for those
# that keep their own bound alone: the registry container's removal, and the
# reads and the tag of the registry image (held_registry_image), or, after a
# pull docker refused, the read of docker's data directory
# (read_docker_data_dir). A command ended at its bound that takes no SIGTERM
# adds its end's grace (utils.run_ended_at).
PLACEMENT_PULL_SECONDS = 600
PLACEMENT_PULL_CLOSING_SECONDS = 2 * DOCKER_CHANGE_SECONDS + 3 * DOCKER_INSPECT_SECONDS
# The longest steps of one integration test, or of the memory probe of one
# size, together, in seconds: the pull of the registry image, its fetches, its
# start and its wait at their bounds (__acceptance_near). Its reads of the
# image registry and of a validator's seat and the removals of its environment
# and its bucket stand in no term of it.
OWN_RUN_SECONDS = REGISTRY_PULL_SECONDS + ORDER_FETCH_SECONDS + ORDER_START_SECONDS + INTEGRATION_TEST_SECONDS
# How long the read of one object an integration test or a memory probe
# wrote, and the removal of the integration bucket after one, take at most
# (__test_object, __clean_up_integration_test), in seconds: a chosen value.
TEST_STORE_SECONDS = 120
# How long the scan of the registry's current states that a clean-up pass
# makes itself takes at most, its wait for another scan of the network with
# it (__pass_scan), in seconds: a chosen value, a third of
# ORDER_START_SECONDS, since an order of the node is placed and run by the
# loop the pass holds.
STATES_SCAN_SECONDS = 300
# How long a clean-up pass holds the loop from the beginning of the scan it
# makes itself to the end of Kubo's collection, in seconds: the scan, the wait
# for the holds of trees and the pass over them with the margin of Kubo's
# answer, and the collection, each at its own bound (Storage.collect_garbage).
# The unpins between the two stand in no term of it.
CLEAN_UP_SECONDS = (STATES_SCAN_SECONDS + 2 * TREE_HOLDS_PASS_SECONDS + Storage.KUBO_ANSWER_MARGIN_SECONDS
                    + Storage.COLLECTION_SECONDS)
# How long the object store's reads of one look at an open window of an
# order's files take at most, those for its result.txt (__window_result) and
# those for its rows' files (__rows_counted) each, in seconds: a chosen value.
WINDOW_STORE_SECONDS = 30
# The registry image the agent holds, shared by the network threads, one
# docker serving them all (held_registry_image, under registry_image_lock,
# reentrant: the tick a docker command under it asks reads `held`):
#   id          the image ID last read for REGISTRY_IMAGE, None before one is
#               read; kept while docker holds it, and no argument of any
#               removal (__drop_enclave_images).
#   held        whether docker held it at the last check, None before one.
#   pull_after  time.monotonic() before which no pull of REGISTRY_IMAGE is
#               tried (REGISTRY_PULL_INTERVAL_SECONDS after the last one).
#   said        the last line `docker pull` of REGISTRY_IMAGE printed, or how
#               it ended, '' before one.
registry_image_lock = threading.RLock()
registry_image = {'id': None, 'held': None, 'pull_after': 0.0, 'said': ''}
# The file under node/ in which the agent keeps the image ID of
# REGISTRY_IMAGE it read last (held_registry_image), written beside and
# moved over the earlier one (utils.write_beside): a process start asks
# docker by that ID first, with no name of the repository `registry` and no
# pull.
REGISTRY_ID_FILE = os.path.join(str(config.base_path), 'registry-image.id')
# The most characters of a request's text the agent quotes into a result or
# a log line.
REQUEST_TEXT_QUOTED_MAX = 64
# How often the farm's join reads the node's farm and its join's readiness
# while no send of it is waiting or out (__farm_tick), in seconds; a chosen
# value.
FARM_LOOK_SECONDS = 60
# How long the CAS selected for a task is kept for the next tasks, as long as
# it answers and attests again before each (__resolve_cas_for_task).
CAS_SELECTION_TTL_SECONDS = 900
# What an environment's start that its deadline ended raises (EnclaveFailed):
# an order's deadline, its approval plus its start time-out, or an
# integration test's or the memory probe's, ORDER_START_SECONDS from the end
# of their fetches.
START_DEADLINE_PASSED = "the enclave environment did not start by its deadline"
# What the securelock's `up` that fails names (__enclave_up_run).
SECURELOCK_NOT_STARTED = 'the securelock container did not start'
# When this process started: an image tree extracted before it counts as last
# used then (__remove_stale_image_trees).
PROCESS_START = time.time()
# The paths of the directories the image tree pass found holding a docker
# registry's layout under a name that is no CID in canonical text, each said
# once in the process (__remove_stale_image_trees), under its lock. It
# grows by one path for each such directory the passes meet under the base
# paths and node/ for the life of the process: no fetch makes a directory of
# such a name there (a fetch's entries are <cid> and the leftover pass's own
# forms, which utils.image_trees does not report).
misnamed_image_trees_said = set()
misnamed_image_trees_lock = threading.Lock()


# The kinds of a failure of an environment's start its callers tell apart
# (EnclaveFailed.kind): its deadline passed; the registry container was not
# started or gave no answer; `docker pull` of a reference failed twice while
# the registry answers; `docker pull` of one was ended at its time limit;
# `docker-compose up` exited other than 0 or was ended at its bound; the
# object store's users of its enclaves were not made.
DEADLINE_FAILURE = 'deadline'
REGISTRY_FAILURE = 'registry'
PULL_REFUSED = 'pull refused'
PULL_ENDED = 'pull ended'
UP_FAILURE = 'up'
STORE_USERS_FAILURE = 'store users'
# What the start of an environment whose users were not made raises
# (EtnyPoXNode.__make_store_users), which ends an order's run as its text.
STORE_USERS_NOT_MADE = "the object store's users of its enclaves were not made"


class EnclaveFailed(Exception):
    """An enclave container of the running task will not finish it, or its
    environment did not start; str() is the reason (utils.enclave_failure,
    utils.environment_failure), `kind` what of a start failed where a caller
    tells it apart (DEADLINE_FAILURE, REGISTRY_FAILURE, PULL_REFUSED,
    PULL_ENDED, UP_FAILURE, STORE_USERS_FAILURE), None for any other."""

    def __init__(self, reason, kind=None):
        super().__init__(reason)
        self.kind = kind


class PassedOver(Exception):
    """A pin the replication does not ask this round (EtnyPoXNode.__repl_pin):
    str() says why, said once while it stands; an empty text is not said. It
    counts as no try."""


# The two members of esr_progress in which the replication keeps the pins
# that failed (EtnyPoXNode.__repl_pin), of the current states and of the
# results and the session bodies: those given up for a time, {cid: [the tries
# since, the time.time() of the next]}, and the tries of the others, {cid:
# count}.
STATE_PINS = ('pin_failed', 'pin_attempts')
RESULT_PINS = ('repl_pin_failed', 'repl_pin_attempts')
# How long after a replicated pin was given up, or a registered image's
# attempt failed, it is tried once more, in seconds, and the most that doubles
# to with each further try that fails.
TRIED_AGAIN_SECONDS = 600
TRIED_AGAIN_MAX_SECONDS = 6 * 3600


def tried_again_after(tries):
    """The seconds after the `tries`-th try that failed at which the next is
    made."""
    return min(TRIED_AGAIN_SECONDS * 2 ** min(tries - 1, 32), TRIED_AGAIN_MAX_SECONDS)


def cut(error, most):
    """The first `most` characters of the text of `error` for a line of the
    log, the RPC URLs taken out of it before the cut (config.RpcUrls): the
    logger's filter knows no part of one."""
    return config.rpc_urls.shown(str(error))[:most]


class GaveWay(Exception):
    """An integration test or a memory probe that takes the task slot itself
    gave way before or during its run: str() says to what, the slot another
    network holds or an order of the node that appeared, and `again` when it
    runs again."""

    def __init__(self, reason, again="it runs again once what held it back has ended"):
        super().__init__(reason)
        self.again = again


# What a read of an object of the store answers where the store gave none
# (EtnyPoXNode.__bucket_object, __test_object).
OBJECT_NOT_READ = "was not read"


def tests_settled(network_name):
    """The Event set once each of `network_name`'s test images has run once.
    dict.setdefault is atomic, so every thread gets the same Event."""
    return integration_tests_settled.setdefault(network_name, threading.Event())


def held_registry_image(pull_seconds=REGISTRY_PULL_SECONDS):
    """The image ID of the registry image (REGISTRY_IMAGE) docker holds,
    made sure of; None while docker holds none.

    The ID the agent keeps (registry_image, and at a process start the ID
    of REGISTRY_ID_FILE) stands while `docker image inspect <ID>` answers
    for it within DOCKER_INSPECT_SECONDS. Otherwise the ID is read with
    `docker image inspect --format {{.Id}} -- REGISTRY_IMAGE`; where that
    fails, `docker pull -- REGISTRY_IMAGE` is tried, at most once in
    REGISTRY_PULL_INTERVAL_SECONDS and for at most `pull_seconds`
    (REGISTRY_PULL_SECONDS, or what is left of an order's start deadline
    where its start asks), logged before it begins, outside registry_image_lock, and the ID read
    again. An ID read anew is kept, written to REGISTRY_ID_FILE and tagged
    REGISTRY_HOLDER by that ID. One log line says when docker comes to hold
    the image and when it comes not to, with the last line the pull printed:
    while it does not, no integration test or probe is started. The agent's
    start makes the first check; one is made before every integration test,
    every probe and every start of an order's enclaves. The state is read
    and written under registry_image_lock, which no pull holds."""
    with registry_image_lock:
        kept = registry_image['id'] or kept_registry_image_id()
        found = kept if kept is not None and run_subprocess_bounded(
            ['docker', 'image', 'inspect', kept], DOCKER_INSPECT_SECONDS)[0] == 0 else registry_image_read()
        pull = found is None and time.monotonic() >= registry_image['pull_after']
        if pull:
            registry_image['pull_after'] = time.monotonic() + REGISTRY_PULL_INTERVAL_SECONDS
    if pull:
        logger.info(f"Pulling the registry image {REGISTRY_IMAGE} from Docker Hub (at most {pull_seconds:.0f} s)")
        code, output = run_subprocess_status(['docker', 'pull', '--', REGISTRY_IMAGE], pull_seconds, logger)
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        said = f"ended after {pull_seconds:.0f} s" if code is None else (lines or [f"exit {code}"])[-1][-160:]
        with registry_image_lock:
            registry_image['said'] = said
            found = registry_image_read()
    with registry_image_lock:
        if found is not None and found != registry_image['id']:
            registry_image['id'] = found
            try:
                write_beside(REGISTRY_ID_FILE, found)
            except OSError as e:
                logger.warning(f"The registry image's ID is not kept in {REGISTRY_ID_FILE} ({e})")
            run_subprocess_status(['docker', 'tag', '--', found, REGISTRY_HOLDER], DOCKER_CHANGE_SECONDS, logger)
        held = found is not None
        if held != registry_image['held']:
            registry_image['held'] = held
            if held:
                logger.info(f"Docker holds the registry image {REGISTRY_IMAGE} as {found}: orders are placed")
            else:
                logger.warning(f"Docker holds no registry image {REGISTRY_IMAGE} and it was not pulled (the last pull: "
                               f"{registry_image['said'] or 'none yet'}): no order is placed and no integration test "
                               f"started until it is; the pull is tried again every {REGISTRY_PULL_INTERVAL_SECONDS} s")
        return found


def kept_registry_image_id():
    """The image ID REGISTRY_ID_FILE holds (utils.image_id), None where the
    file is absent, cannot be read or holds anything else."""
    try:
        with open(REGISTRY_ID_FILE, 'rb') as fh:
            text = fh.read(100)
    except OSError:
        return None
    try:
        return image_id(text.decode('ascii'))
    except UnicodeDecodeError:
        return None


def registry_image_read():
    """The image ID `docker image inspect --format {{.Id}} -- REGISTRY_IMAGE`
    reads within DOCKER_INSPECT_SECONDS (utils.image_id); None when the
    command exits non-zero or does not answer in time."""
    code, output = run_subprocess_bounded(['docker', 'image', 'inspect', '--format', '{{.Id}}', '--', REGISTRY_IMAGE],
                                          DOCKER_INSPECT_SECONDS)
    return image_id(output) if code == 0 else None


def registry_answers(host, port, seconds):
    """Whether the docker registry on `host`:`port` answers `GET /v2/` with
    status 200 within `seconds`. Each request is made on a connection of
    its own by http.client, which reads no proxy setting of the
    environment, with a time limit of REGISTRY_ASK_SECONDS, or what is left
    of the wait where that is less, for its connect and for its read each;
    a request that gets no answer of status 200 (a connection refused,
    reset or closed, no answer within its limit, another status) is made
    again REGISTRY_ASK_INTERVAL_SECONDS later while the wait lasts. False
    once `seconds` have passed with no such answer: at most one request's
    limit after them."""
    ends = time.monotonic() + seconds
    while True:
        left = ends - time.monotonic()
        if left <= 0:
            return False
        connection = http.client.HTTPConnection(host, port, timeout=min(REGISTRY_ASK_SECONDS, left))
        try:
            connection.request('GET', '/v2/')
            if connection.getresponse().status == 200:
                return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        time.sleep(min(REGISTRY_ASK_INTERVAL_SECONDS, max(0.0, ends - time.monotonic())))


def forget_every_test_image():
    """Empties platform_test_images, which each handle enters as it is bound
    to its PoX (count_test_images). TaskManager.start_threads calls it at
    the agent's start."""
    with unsafe_only_lock:
        platform_test_images.clear()
        unsafe_only_said.clear()


def count_test_images(network):
    """Enters the test images of `network` (a NetworkConfig) into
    platform_test_images: its handle is bound to its PoX."""
    with unsafe_only_lock:
        platform_test_images[network.name] = config.integration_test_images(network)


def forget_test_images(network_name):
    """Removes the test images of `network_name` from platform_test_images:
    its handle's construction raised, or the daily restart starts its
    thread again."""
    with unsafe_only_lock:
        platform_test_images.pop(network_name, None)


def platform_is_unsafe_only():
    """Whether the platform runs the -unsafe trustedzones alone now
    (utils.unsafe_only_platform over the images of platform_test_images and
    the tests' state), read again at each call; never under
    SKIP_INTEGRATION_TEST, which runs no test. The call that finds the rule
    to hold where the one before did not, and the other way about, logs
    it."""
    if config.skip_integration_test:
        return False
    with unsafe_only_lock:
        images = [image for counted in platform_test_images.values() for image in counted]
        holds = unsafe_only_platform(images, integration_test_passed.copy(), integration_test_retry.copy(),
                                     time.monotonic())
        said = unsafe_only_said.is_set()
        if holds:
            unsafe_only_said.set()
        else:
            unsafe_only_said.clear()
    if holds and not said:
        config.logger.warning("Every integration test of a CAS-provisioned trustedzone and its retry failed and an "
                              "-unsafe one passed: the platform runs the -unsafe trustedzones alone; the networks "
                              "without one stop until such a test is due again or passes")
    elif said and not holds:
        config.logger.info("The platform is not taken to run the -unsafe trustedzones alone at this look: the networks "
                           "without one go on")
    return holds

# process_network re-creates EtnyPoXNode every processing-loop cycle; the ESR
# replication thread is launched once per network per process, guarded by a
# per-network flag under a lock.
_esr_replication_lock = threading.Lock()
_esr_replication_started = set()  # network names whose replication thread is running
_esr_replication_slots = [0]      # monotonically increasing stagger counter

# The lock of each network's scan of its Enclave State Registry, which the
# replication's round and the clean-up pass of the network's handles make on
# one table (EtnyPoXNode.__scan_current_states): {network name: lock}.
_state_scan_locks = {}


def _esr_replication_stagger_slot(step_seconds=8):
    """Return an increasing per-launch delay so replication handles for the
    different networks do not all construct at the same instant."""
    with _esr_replication_lock:
        slot = _esr_replication_slots[0]
        _esr_replication_slots[0] += 1
    return slot * step_seconds

# Each network's stop (stop_of): set by the daily restart (initiate_restart)
# and cleared before the network's next thread starts. A network's thread
# reads its own in its handle's construction and in its idle loop
# (process_network, resume_processing); the run of an order reads none, so a
# network with a running order stops after that order and no network waits
# for another.
network_stops = {}


def stop_of(network_name):
    """The Event that stops the thread of `network_name`. dict.setdefault
    is atomic, so every thread gets the same Event."""
    return network_stops.setdefault(network_name, threading.Event())

# What the registered-image replication reads from an ECImageRegistryV2 and
# later: the two registration events and the two per-hash records (both
# tables share the Image struct), as image_registry.abi holds them
# (tests/test_abi_selectors.py holds the two alike).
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
# What the replication reads of ethernity-cas's SessionRegistry: the hash of a
# name's latest version and the record of a hash, (hash, creator, name,
# version, body CID, image CID, hash algorithm, time, whether it exists). The
# record's strings are read as their bytes (utf8_text): the contract holds
# them as their creator gave them.
CAS_SESSION_REGISTRY_ABI = json.dumps([
    {"type": "function", "name": "latest", "stateMutability": "view", "inputs": [{"name": "name", "type": "string"}],
     "outputs": [{"name": "", "type": "bytes32"}]},
    {"type": "function", "name": "record", "stateMutability": "view",
     "inputs": [{"name": "sessionHash", "type": "bytes32"}],
     "outputs": [{"name": "", "type": kind} for kind in (
         "bytes32", "address", "bytes", "uint32", "bytes", "bytes", "uint8", "uint64", "bool")]},
])
# One registered-image attempt at a time in the process, across networks: a
# pin's growth bound reads the repository every attempt writes, and a mirror's
# garbage collection waits for every pin in flight.
_registered_image_lock = threading.Lock()
# Whether a collection of Kubo's is asked for (`due`), by a registered image's
# attempt, by the floor of free disk, by the removal of an image tree
# (EtnyPoXNode.__disk_short, __remove_unplaced_tree), by a mirror's clean-up
# (__mirror_pass) or intake that unpinned a block, or by a node's release of
# registered images (__release_registered_images), and time.time() of the
# last one that ended whole: a mirror makes it after an attempt and after a
# round (__collect_garbage_if_due), a node in its idle loop
# (__collect_asked_garbage), each at most once an hour.
_registered_image_gc = {'at': 0, 'due': False}
# How long after a try of a node's asked collection that did not end whole the
# next one is made, in seconds: a chosen value.
ASKED_COLLECTION_RETRY_SECONDS = 300
# How many times, how far apart, an attempt dials a registered image's
# publisher before calling it unreachable (__peer_publisher).
PUBLISHER_DIALS = 6
PUBLISHER_DIAL_WAIT = 10


def collect_garbage(storage, logger):
    """Kubo's garbage collection (Storage.collect_garbage: held off by a
    utils.hold_collection of the process, bounded in all), unless a
    registered-image attempt of this process holds _registered_image_lock: a
    collector queued behind that attempt's pin holds every later add and pin
    of the node until the pin ends. Skipped then; the next collection runs
    it. One that ended whole is the one asked for (_registered_image_gc)."""
    if not _registered_image_lock.acquire(blocking=False):
        logger.info("IPFS garbage collection skipped: a registered-image attempt is in flight")
        return
    try:
        if storage.collect_garbage():
            _registered_image_gc.update(at=time.time(), due=False)
    finally:
        _registered_image_lock.release()


def periodic_collection():
    """Whether the node's own passes collect Kubo's garbage: the variable
    IPFS_PERIODIC_GC, 0 or false disabling it."""
    return str(os.environ.get('IPFS_PERIODIC_GC', '1')).strip() not in ('0', 'false', 'False')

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
    # The reads of the network's PoX (pox_client.PoxClient), None on a
    # replication-only handle of a chain whose block numbers are not the
    # network's BLOCK_NUMBERS (__bind_pox).
    __pox_client = None
    # Why the replication passed a pin over, as last said, {(STATE_PINS or
    # RESULT_PINS, CID): text}, None before one (__say_passed_over); and
    # whether the last read of the node's record gave no answer
    # (__free_bytes_kept); whether the round that runs has said the mirror's
    # free disk is under its floor (__under_floor).
    __passed_over = None
    __record_unread = False
    __floor_said = False
    # The time.time() of the last clean-up pass (__clean_up_ipfs,
    # __mirror_pass), and of the mirror's last one of superseded states alone
    # (__mirror_pass), 0 before one.
    __last_ipfs_cleanup_at = 0
    __last_states_cleanup_at = 0
    # What the last clean-up pass that was due and did not begin waited for
    # (__clean_up_ipfs), None once one began.
    __clean_up_waits_said = None
    # The handle's sends (sends.Sender), set at its construction.
    __sender = None
    # The node's standing on the network's PoX (standing.Standing), None on
    # a replication-only handle (__bind_standing).
    __standing = None
    # Whether the compose file the agent wrote last (__write_order_compose)
    # is a memory probe's, which holds a memory limit.
    __compose_limited = False
    # What the run whose compose file the agent wrote last has of the object
    # store (store_access.StoreRun), None before the first.
    __store_run = None
    # Why the last try of an environment's start made no users for its
    # enclaves (__make_store_users), None where it made them or met no such
    # failure.
    __users_unmade = None
    # Whether the integration test or memory probe that runs takes the task
    # slot itself once its files are fetched (__take_slot_for_run) and gives
    # way to an order of the node (__give_way): False where its caller holds
    # the slot (an order's backstop); and whether it has taken the slot.
    __own_slot_run = False
    __run_slot_taken = False
    # The time by which the bounds of the integration test or memory probe
    # that runs are over (OWN_RUN_SECONDS), None while none does.
    __own_run_until = None
    # The image and the compose the integration test that runs, or ran last,
    # judged (integration_test_judged), None where it ended before or the
    # object store gave no answer for its context_test.etny.
    __test_judged = None
    # The name of the trustedzone image whose integration test runs, None
    # while none of this network does (__trustedzone_untested).
    __image_tested = None
    # The time.monotonic() of matching's last tick (__matching_tick).
    __ticked_at = -math.inf
    # The last order whose .env forces its probe plan, None before one
    # (__prepare_order_bucket).
    __probe_forced = None
    # The image tree of the integration test or memory probe that runs, None
    # while none does (__trees_in_use).
    __test_tree = None
    # The due moment of the acceptance that last held the tests back, None
    # before one (__acceptance_near).
    __near_due_said = None
    # The time.monotonic() before which no test and no probe is started, one
    # having given way to orders not read (__own_runs_wait).
    __orders_unread_until = -math.inf
    # The time.monotonic() of the last try of the collection asked for, None
    # before one (__collect_asked_garbage).
    __collection_tried_at = None
    # Whether the start's integration tests loaded the passed ones
    # (__run_start_integration_tests).
    __passes_loaded = False
    # The node's placement on the network's PoX (placement.Placement), None
    # on a replication-only handle (__bind_placement), and the hold of
    # Kubo's collection it takes with the task slot (utils.CollectionHold).
    __placement = None
    __placement_hold = None
    # The certified builds of the network's trustedzones
    # (certified_builds.CertifiedBuilds), None on a replication-only handle,
    # and the time.monotonic() of the last ask of their reading
    # (__look_at_builds), None before one.
    __certified_builds = None
    __builds_looked_at = None
    # The open members' windows of the files of the network's orders
    # (__bind_file_windows), none before the handle is built.
    __file_windows = ()
    # The thread of the last look at the peers of the node's Kubo
    # (__start_peers_look), its lock, and the validators' multiaddrs the last
    # look read, None before one did (__peers_look).
    __peers_looking = None
    __peers_look_lock = threading.Lock()
    __validators_read = None
    # The reservation broker the PoX names (a web3 contract under the
    # broker's ABI), None for none (__bind_pox).
    __broker = None
    # Whether the farm's join is over (joined, refused, the node in the farm,
    # a malformed invitation) and the time.monotonic() of its next look
    # (__farm_tick).
    __farm_done = False
    __farm_look_at = None
    # The orders of the node whose run has ended and whose outcome is not
    # read yet, and the minute's read of their outcomes (verdicts.Verdicts),
    # None on a replication-only handle.
    __verdicts = None
    # The node's acceptance of a hand-over of a reserved order
    # (acceptance.Acceptance) and its place as the acceptor
    # (keeper_place.AcceptorPlace), None on a replication-only handle
    # (__bind_acceptance).
    __acceptance = None
    __acceptor_place = None
    # The node's place on a reservation in which it holds no acceptance
    # (keeper_place.ReservationLook), None on a replication-only handle.
    __reservation_look = None
    # The void of the acceptance of the node's own announced hand-overs past
    # their windows (own_handover.OwnHandover), None on a replication-only
    # handle (__bind_own_handover).
    __own_handover = None

    def close(self):
        """The end of the handle (process_network): the hold of Kubo's
        collection its placement took with the task slot given back, where
        the placement holds the slot still, whose release is the caller's
        (TaskManager.resilient_process), so that the next handle's placement
        holds its own alone; and the HTTP sessions the handle opened closed.
        The open windows of the network's orders' files keep their holds for
        the next handle (file_windows_of).

        A handle is built on every process_network iteration, each with its
        own HTTPProvider and connection pool; a dropped reference leaves the
        sockets the server closed first in CLOSE-WAIT until the process exits.
        web3 7.x keeps the sessions in provider._request_session_manager.
        session_cache and has no close-all, so the cache is drained here.
        Never raises.
        """
        if self.__placement_hold is not None:
            self.__placement_hold.give()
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
        self.__bandwidth = None
        self.__endpoint = None
        self.__network = None
        self.__ipfs_swarm = None
        self.__ipfs_connect_url = None
        self.__ipfs_gateway_url = None
        self.__ipfs_timeout = None
        self.__kubo_url = None
        self.__kubo_version = None


        self.parse_arguments(config.arguments, config.parser)
        self.__network = network.name
        self.logger = NetworkLoggerAdapter(config.logger, self.__network)
        logger = self.logger

        if stop_of(network.name).is_set():
            return


        logger.info(f"Initializing Ethernity CLOUD Agent v{config.version}");

        logger.info(f"Configured network is: {self.__network}")
        self.__network_config = network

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
        except Exception as e:
            logger.info(f"Error: {e}")
            raise Exception(e)

        # Every send of the wallet on this network's chain goes through the
        # queue of the chain and wallet (sends.queue_of), one in the process,
        # which the handles of the chain's networks share; a handle that is
        # not replication-only attaches its web3 to it.
        self.__sender = sends.Sender(sends.queue_of(network.chain_id, self.__address, config.logger), network)

        # The PoX is bound before anything else is read or sent: a network
        # whose table names no PoX of the release is passed over
        # (pox20.NotRelease, which process_network takes).
        if not self.__network_config.contract_address:
            raise pox20.NotRelease("is not named: networks.ini holds no CONTRACT_ADDRESS for this network")
        self.__etny = self.__w3.eth.contract(
            address=self.__w3.to_checksum_address(self.__network_config.contract_address),
            abi=self.__contract_abi
        )
        self.__bind_pox()

        # No handle waits for gas: a wallet under MINIMUM_GAS_AT_START takes
        # no order (__matching_hold_reasons), and its heartbeats and a
        # running order go on. Bound to its PoX, this network's test images
        # count in the unsafe-only rule (platform_is_unsafe_only), and its
        # look for a live order of the node joins those an integration test
        # or a memory probe gives way to (set_order_look).
        if not self.__replication_only:
            count_test_images(network)
            set_order_look(network.name, self.__live_order)


        self.__node_geo = get_node_geo();
        self.__number_of_cpus = int(HardwareInfoProvider.get_number_of_cpus());
        self.__free_memory = int(HardwareInfoProvider.get_free_memory());
        self.__free_storage = int(HardwareInfoProvider.get_free_storage());

        with open(config.image_registry_abi_filepath) as f:
            self.__image_registry_abi = f.read()

        self.__image_registry = self.__w3.eth.contract(
            address=self.__w3.to_checksum_address(self.__network_config.image_registry_contract_address),
            abi=self.__image_registry_abi)

        # Enclave State Registry: wired when this network has a deployment;
        # without one, state replication is skipped.
        self.__esr = None
        try:
            # Network names are lowercase at runtime ("bloxberg_testnet") and
            # the config keys uppercase, so the lookup is case-insensitive.
            esr_address = (config.esr_contract_addresses.get(
                (self.__network_config.name or "").upper()) or "").strip()
            if esr_address:
                with open(config.esr_abi_filepath) as f:
                    esr_abi = f.read()
                # getState's answer is read by its outputs' names.
                self.__esr = pox20.bind(self.__w3, esr_address, esr_abi, decode_tuples=True)
                logger.info(f"Enclave State Registry: {esr_address}")
            else:
                logger.info(f"No Enclave State Registry deployed on {self.__network_config.name}; state replication disabled")
        except Exception as e:
            # A failure in the ESR wiring does not stop the node: the ESR
            # serves replication, not task execution.
            self.__esr = None
            logger.warning(f"Could not initialise the Enclave State Registry: {e}")

        # The SCONE_QUEUES count of the composes the agent writes for this
        # network (__write_order_compose).
        logger.info(f"SCONE queues for the enclaves: {scone_queues(self.__number_of_cpus)} "
                    f"({self.__number_of_cpus} CPUs)")

        # ethernity-cas SessionRegistry -- same wiring pattern as the ESR
        # above: resolved per network, and never allowed to stop the node.
        self.__cas_session_registry = None
        self.__cas_sessreg_last_block = 0
        try:
            sr_address = (config.cas_session_registry_addresses.get(
                (self.__network_config.name or "").upper()) or "").strip()
            if sr_address:
                self.__cas_session_registry = self.__w3.eth.contract(
                    address=self.__w3.to_checksum_address(sr_address), abi=CAS_SESSION_REGISTRY_ABI)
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

        if not self.__replication_only:
            self.__sender.queue.attach(self.__w3, self.__acct, network, self.__record_send_gas)
        # Whether an order's enclave compose is up (__start_enclave_environment).
        self.__enclave_up = False
        # Docker's last answer on the tested LASes of the trustedzones this
        # node runs (__without_tested_las): (the names asked, the first
        # without one, None for none), and the time.monotonic() from which
        # docker is asked again.
        self.__tested_las_answer = (None, None)
        self.__tested_las_ask_at = 0.0
        self.__file_windows = self.__bind_file_windows()
        # The CAS selected for this network's tasks and when (__resolve_cas_for_task).
        self.__cas_selection = None
        # {trustedzone name: platform requirement} and the images whose
        # integration tests prove those requirements on this platform.
        self.__trustedzones = config.trustedzone_requirements(self.__network_config.trustedzone_images)
        self.__integration_images = config.integration_test_images(self.__network_config)
        # Whether this handle logged its stop on an unsafe-only platform
        # (__stopped_on_unsafe_only_platform).
        self.__unsafe_only_stop_logged = False

        logger.info(f"NodeID: {self.__address}");
        logger.info(f"Network: {self.__network}");
        logger.info(f"RPC URL: {config.shown_rpc_url(self.__network_config.rpc_url)}");
        logger.info(f"ChainID: {self.__network_config.chain_id}");
        logger.info(f"Protocol Contract Address: %s", self.__network_config.contract_address);
        logger.info(f"Image Registry Address: %s", self.__network_config.image_registry_contract_address);
        logger.info(f"IPFS Connect URL: %s", self.__ipfs_connect_url);
        logger.info(f"IPFS Gateway URL: %s", self.__ipfs_gateway_url);
        logger.info(f"Node number of cpus: %s", self.__number_of_cpus);
        logger.info(f"Node free memory: %s", self.__free_memory);
        logger.info(f"Node free storage: %s", self.__free_storage);
        logger.info(f"Node geo: %s", self.__node_geo);
        nodes = held_device_nodes(compose_form.DEVICE_NODES)
        logger.info("SGX device nodes of this host: %s", ", ".join(nodes) if nodes
                    else f"none of {', '.join(compose_form.DEVICE_NODES)}")
        logger.info("Trustedzones: %s", ", ".join(
            f"{name} ({requirement})" for name, requirement in self.__trustedzones.items()))
        logger.info("Integration tests: %s", ", ".join(self.__integration_images))

        self.cache_config = CacheConfig(network.name)
        self.__reset_state_of_another_pox(network)
        # The passed integration tests and their capability records of this
        # network, kept across process starts (capability.RecordStore). A
        # pass it dropped at its load stands in its file no more: it is said
        # before a later step of the construction can fail.
        self.__record_store = capability.RecordStore(self.cache_config.capability_filepath)
        self.__say_forgotten_passes()
        # The bench record of this network's memory probe, kept across
        # process starts (bench_record.BenchStore).
        self.__bench_store = bench_record.BenchStore(self.cache_config.bench_filepath)
        # The node's record on the network's PoX (record_step.RecordStep),
        # whose tick (__record_tick) the standing gives; none on a
        # replication-only handle.
        self.__record_step = None if self.__replication_only else self.__bind_record()
        # The probe runs that admitted no record in a row and when the next
        # may run (time.monotonic), on the integration test's backoff
        # (__run_probe_if_due).
        self.__probe_retry = (0, 0.0)
        # The gas of this node's placements (gas_profile.GasProfile),
        # seeded for the network at its first start.
        self.__gas_profile = gas_profile.GasProfile.load(
            self.cache_config.gas_profile_filepath,
            gas_profile.load_seed(config.gas_profile_seed_filepath, network.name))
        self.ipfs_version_cache = Cache(self.cache_config.ipfs_version_cache_limit, self.cache_config.ipfs_version_filepath)

        # A handle is built without the task slot (task_running_on, the
        # process-wide mutex of the task-executing instance): another
        # network's order does not hold its construction. Its start's
        # integration tests take the slot where it is free
        # (__run_start_integration_tests).
        os.chdir(self.cache_config.base_path)


        # The object store is the enclaves' side channel; a replication-only
        # handle runs no enclave and starts no container for it.
        if self.__replication_only:
            self.swift_stream_service = None
        else:
            logger.info(f"Initializing swift-stream service")
            object_store_start(logger, store_may_start)
            self.swift_stream_service = SwiftStreamService(logger, self.__endpoint)

        # The network's pin cache, one object for every handle of the
        # network in this process (the order-processing and the replication
        # handle).
        self.ipfs_cache = ListCacheWithTimestamp.shared(self.cache_config.ipfs_cache_limit,
                                                        self.cache_config.ipfs_cache_filepath, logger)
        # The replication's progress (per network), one object for every handle
        # of the network in this process: the last block scanned of the
        # registry's commits, the table of its current states, the keys not
        # read and the time of the last whole scan (__scan_current_states),
        # which the clean-up pass reads, the pins that failed and the
        # registered images.
        self.esr_progress = Cache.shared(10_000_000, self.cache_config.esr_progress_filepath)

        self.storage = Storage(self.__ipfs_swarm, self.__ipfs_timeout, self.__ipfs_connect_url, self.__ipfs_gateway_url,
                               self.ipfs_cache, self.ipfs_version_cache, logger, self.cache_config.base_path, self.__kubo_url,
                               self.__kubo_version, self.__network)

        # The certified builds the image registry lists for the network's
        # trustedzones, one object for every handle of the network that runs
        # orders (certified_builds.builds_of), read on from here.
        if not self.__replication_only:
            self.__certified_builds = certified_builds.builds_of(
                self.cache_config.certified_builds_filepath, network.image_registry_contract_address, logger)
            self.__certified_builds.attach(self.__certified_build_at, self.__tree_reader, self.storage.open_ipfs_path)

        # The platform is classified by what its integration tests show it
        # runs, not by its driver: each of this network's test images runs
        # here, its files fetched and then under the task slot where it is
        # free, unless it passed already or its retry is not yet due
        # (__run_start_integration_tests); where a test gives way (the slot
        # held, an order of the node) the idle loop runs them once what held
        # them back has ended (__start_tests_pending). On a node whose heartbeat counts,
        # or that holds an acceptance of a hand-over, they are left to the
        # idle loop from here (__tests_wait_for_the_heartbeat): matching is
        # not started yet, and no tick is made while they would run. A
        # replication-only handle executes no task and runs no test.
        self.__last_registry_check_at = time.monotonic()
        self.__start_tests_pending = self.__start_tests_left()

        # The farm's join on a contract with a reservation broker
        # (__farm_tick, its send looked at in the idle loop) and the
        # matching; a replication-only handle sends nothing.
        if not self.__replication_only:
            self.__farm_tick()
            self.__start_matching()
            self.__own_handover = self.__bind_own_handover()
            self.__standing = self.__bind_standing()
            self.__placement = self.__bind_placement()
            self.__acceptance, self.__acceptor_place = self.__bind_acceptance()
            # The orders whose run has ended and whose outcome is not read
            # yet, verdicts.json of the network's folder as the last process
            # left it, read through the PoX's reads for the node's address.
            self.__verdicts = verdicts.Verdicts(self.cache_config.verdicts_filepath, network.contract_address,
                                                self.__pox_client, self.__address, logger)


        # Tracks when the pin cleanup last ran, so __maybe_clear_ipfs_cache can
        # throttle the periodic sweep. Set before the first run so the attribute
        # always exists.
        self.__last_ipfs_cleanup_at = 0
        if not self.__replication_only and not run_taken_up(self.__network):
            # The processing instance runs the cleanup/replication sweep at
            # startup. A replication-only handle skips it here (its own loop does
            # the replication) so construction stays fast and never blocks on an
            # IPFS download during startup. A handle whose order's run the
            # process's start took up runs it in its idle loop once that run
            # has ended (__maybe_clear_ipfs_cache): nothing of the run is
            # removed before it goes on.
            self.__clear_ipfs_cache()

    def orders_dir(self):
        """The folder of this network's orders, ORDERS_DIR under its base
        path, which CacheConfig makes absolute at the handle's
        construction: no order path depends on the process's working
        directory, and two networks' orders of one id stand in two
        folders."""
        return os.path.join(str(self.cache_config.base_path), ORDERS_DIR)

    def order_path(self, order_id, *names):
        """The path of `names` in the folder of order `order_id` under
        orders_dir."""
        return os.path.join(self.orders_dir(), str(order_id), *names)

    def __current_state_cids(self):
        """The CIDs of the current states of the network's Enclave State
        Registry: those of its table (__state_table). None while the table is
        not written yet; empty on a network without a registry."""
        if self.__esr is None:
            return set()
        table = self.__state_table()
        return None if table is None else {state['cid'] for state in table.values()}

    def __state_table(self):
        """The table `current_states` of esr_progress, {"<enclave>/<key>":
        {cid, version, block}}, the object the latest commit of each
        enclave/key names and the block of that commit's event, of every
        enclave of the network's registry and not only of those whose tasks
        run on this node (__scan_current_states); None where none stands that
        was read from that registry, whose address esr_progress holds beside
        it (`states_registry`)."""
        if self.esr_progress.get('states_registry') != str(self.__esr.address).lower():
            return None
        return self.esr_progress.get('current_states')

    def __esr_record_cid(self, enclave, key, cid):
        """Whether the ESR record of (`enclave`, `key`) names a CID in
        canonical text (canonical_cid). A record that does not is set aside,
        as a record of no version is: nothing of the agent pins it, stages it
        or names an object after it. One log line where the record's text
        differs from the last one logged for its (enclave, key) in this
        handle: the handle keeps, for each (enclave, key) whose record is
        set aside, the first 80 characters of the last text it logged
        (_esr_records_set_aside), so a text that comes back after another is
        logged again, and two texts alike in their first 80 characters are
        one; it forgets the pair once its record names a CID in canonical
        text, so it holds at most one entry for each (enclave, key) the
        registry holds."""
        logged = getattr(self, '_esr_records_set_aside', None)
        if logged is None:
            logged = self._esr_records_set_aside = {}
        if canonical_cid(cid):
            logged.pop((enclave, key), None)
            return True
        text = str(cid)[:80]
        if logged.get((enclave, key)) != text:
            logged[(enclave, key)] = text
            self.logger.warning(f"ESR record {enclave}/{key[:10]} names {text!r}, not a CID in canonical "
                                f"text; set aside")
        return False

    def __scan_current_states(self, until=None):
        """Brings the table of the current states (__current_state_cids) up to
        the registry (__read_current_states), and answers whether the scan
        was whole: each range of the logs and each pair of it read. One scan
        of a network runs at a time (_state_scan_locks). What the thread's
        waits ask (utils.asking) is asked while it waits for its turn, before
        each range and before each pair; where that ends the wait
        (utils.WaitGaveWay), or `until` (time.monotonic(); no bound where
        None) passes, the scan ends there, what it read by then kept. Never
        raises."""
        lock, taken = _state_scan_locks.setdefault(self.__network_config.name, threading.Lock()), False
        try:
            taken = taken_within(lock, time_left(until, "the scan before this one"))
            return taken and self.__read_current_states(until)
        except DeadlinePassed as ended:
            self.logger.info(f"The scan of the network's current states ended before it was whole ({ended}); the next "
                             f"one reads what it did not")
            return False
        except Exception as e:
            self.logger.warning(f"ESR state scan failed: {e}")
            return False
        finally:
            if taken:
                lock.release()

    def __read_current_states(self, until):
        """One scan of __scan_current_states, under its lock. Each (enclave,
        key) the StateCommitted events since the last block scanned name is
        read (__committed_state), since the newest event of a scan is not
        necessarily the newest commit, and its entry set to the object's CID,
        the pointer's (order_rows.cid_of_pointer), its version and the block
        of that commit's event, or this scan's head where no event of that
        version was read; a pair of version 0, or whose record names no CID
        (__esr_record_cid), leaves the table. The first scan, and the first
        of an esr_progress without the table, reaches back
        esr_scan_lookback_blocks; each other begins RPC_REPLICA_LAG_BLOCKS
        below the last block scanned, since the head, the logs and each
        getState may be answers of replicas at different blocks, and reads
        again the entries whose block is not below its own first one, whose
        commits the chain may have taken back: an entry without a block
        counts as committed in the last block scanned. The pairs that were
        not read are kept by name beside the table with the newest version
        known of each and its block (`states_unread`), and the next scan
        reads them with its own; the last block scanned moves on, but where a
        range of the logs was not read, which leaves the table, those pairs
        and that block as they stood. The time of a whole scan stands beside
        the table (`states_scanned_at`, time.time()), and on the mirror the
        CIDs that left the table, replaced or gone, while the pin cache names
        them (`states_left`, __mirror_pass). A table of another
        registry than the network's, or one beside which no registry is
        named, is taken out with its keys not read, its block and its time
        first, and the scan is the first of this one. Whether the scan was
        whole."""
        registry = str(self.__esr.address).lower()
        if self.esr_progress.get('states_registry') != registry:
            for name in ('current_states', 'states_unread', 'esr_last_block', 'states_scanned_at'):
                self.esr_progress.rem(name)
            self.esr_progress.add('states_registry', registry)
        table = self.__state_table()
        last_block = 0 if table is None else int(self.esr_progress.get('esr_last_block') or 0)
        scanned_at = time.time()
        latest_block = self.__w3.eth.block_number
        from_block = max(0, last_block - RPC_REPLICA_LAG_BLOCKS if last_block
                         else latest_block - config.esr_scan_lookback_blocks)
        # The newest commit known of each pair this scan reads, {"<enclave>/
        # <key>": {version, block}}.
        newest = dict(self.esr_progress.get('states_unread') or {})
        for log in self.__esr_state_committed_logs(from_block, latest_block, until):
            name, version = f"{log['args']['enclave']}/{bytes(log['args']['key']).hex()}", int(log['args']['version'])
            if name not in newest or version >= newest[name]['version']:
                newest[name] = {'version': version, 'block': int(log['blockNumber'])}
        states = dict(table or {})
        for name, state in states.items():
            held = {'version': state['version'], 'block': state.get('block', last_block)}
            if name not in newest and held['block'] < from_block:
                continue
            if name not in newest or held['version'] > newest[name]['version']:
                newest[name] = held

        unread = dict(newest)
        try:
            for name, commit in newest.items():
                ask_meanwhile()
                time_left(until, f"{len(unread)} of {len(newest)} keys not read")
                state = self.__committed_state(name, commit, latest_block)
                if state is None:
                    continue
                del unread[name]
                version, cid = int(state.version), order_rows.cid_of_pointer(int(state.kind), bytes(state.digest))
                if version and self.__esr_record_cid(*name.split('/'), cid or f"a pointer of kind {state.kind}"):
                    states[name] = {'cid': cid, 'version': version,
                                    'block': commit['block'] if version == commit['version'] else latest_block}
                else:
                    states.pop(name, None)
        finally:
            # What left the table, the table and the pairs not read are written
            # before the block the next scan begins from.
            written = [('current_states', states), ('states_unread', unread)]
            if config.replication_only:
                current = {state['cid'] for state in states.values()}
                left = set(self.esr_progress.get('states_left') or ()) | {state['cid'] for state in (table or {}).values()}
                written.insert(0, ('states_left', sorted(cid for cid in left - current if self.ipfs_cache.contains(cid))))
            for name, value in written:
                if value != self.esr_progress.get(name):
                    self.esr_progress.add(name, value)
            self.esr_progress.add('esr_last_block', latest_block)
        if unread:
            return False
        self.esr_progress.add('states_scanned_at', scanned_at)
        return True

    def __committed_state(self, name, commit, latest_block):
        """The state getState answers of the pair `name` ("<enclave>/<key>")
        by its outputs' names (kind, digest, version, committedBlock), whose
        newest commit known is `commit` ({version, block}); None where it was
        not read. An answer of a lower version is a replica's behind that
        commit, or a chain's that took the commit back: it is not taken while
        `latest_block` is no more than RPC_REPLICA_LAG_BLOCKS above the
        commit's block, and past that the state is read once more at
        `latest_block`, by name, and that answer taken."""
        enclave, key = name.split('/')
        asked = self.__esr.functions.getState(enclave, bytes.fromhex(key))
        try:
            time.sleep(self.__network_config.rpc_delay / 1000)
            state = asked.call()
            if int(state.version) < commit['version']:
                if latest_block - commit['block'] <= RPC_REPLICA_LAG_BLOCKS:
                    self.logger.debug(f"ESR getState of {name} answers version {state.version}, its commit in block "
                                      f"{commit['block']} {commit['version']}; it is read again")
                    return None
                time.sleep(self.__network_config.rpc_delay / 1000)
                state = asked.call(block_identifier=latest_block)
            return state
        except Exception as e:
            self.logger.debug(f"ESR getState failed for {name}: {e}")
            return None

    def __states_current(self):
        """Whether the table of the current states is one the clean-up judges
        pins by: the last whole scan of the registry is no older than
        IPFS_CLEANUP_INTERVAL_MINUTES, nor later than the clock. True on a
        network without a registry."""
        if self.__esr is None:
            return True
        scanned_at = self.esr_progress.get('states_scanned_at')
        return (self.__state_table() is not None and scanned_at is not None
                and 0 <= time.time() - scanned_at <= float(config.ipfs_cleanup_interval_minutes_default) * 60)

    def __esr_state_committed_logs(self, from_block, to_block, until):
        """StateCommitted logs for [from_block, to_block], read one range of
        the network's logs_chunk_blocks at a time (utils.block_ranges): an
        RPC bounds the range of one eth_getLogs (the LiteForge RPC at 3000
        blocks) and times out on a wide one (-32002); what the thread's
        waits ask (utils.asking) is asked before each, and none is begun past
        `until` (time.monotonic(); DeadlinePassed)."""
        out = []
        for start, stop in block_ranges(from_block, to_block, self.__network_config.logs_chunk_blocks):
            ask_meanwhile()
            time_left(until, f"its logs not read from block {start} to {to_block}")
            out.extend(self.__esr.events.StateCommitted().get_logs(
                from_block=start, to_block=stop))
        return out

    def __repl_pin(self, cid, label, pin, names=RESULT_PINS, tries=1):
        """One bookkept pin of the replication, `label` what its lines call
        it. Returns True when the CID is pinned: Kubo
        holds it pinned already, or `pin(cid)` pinned it (__offer_pin,
        __mirror_pin); then the CID is recorded in the pin cache,
        so a road that pins it each round (the latest CAS session body among
        them) keeps it from the retention, and one it does not pin again ages
        out. The CID is held among the fetches of the process
        (Storage.fetch_of) from before Kubo is asked until it is recorded, so
        the release of a pin a fetch of it made, which the last holder makes
        and which spares a CID a pin cache names, waits for the record.

        `pin` answers False where it made no call (no IPFS connection) and
        raises PassedOver where it asks none this round, neither a try; what
        else it raises is a try that failed, made at most `tries` times in the
        round. The tries stand in esr_progress under `names` (STATE_PINS,
        RESULT_PINS): after ESR_PIN_MAX_ATTEMPTS of them the CID is given up
        for a time and then tried once more, tried_again_after(n) seconds after
        the n-th try since that failed; a CID Kubo holds is pinned whatever
        stands there, and leaves it."""
        with self.storage.fetch_of(cid):
            pinned = self.__repl_pin_attempt(cid, label, names, tries, pin)
            if pinned:
                self.ipfs_cache.add(cid)
            return pinned

    def __given_up(self, names):
        """The CIDs given up under `names`; those of a list, an earlier run's
        form, are due at once."""
        held = self.esr_progress.get(names[0]) or {}
        return {cid: [0, 0] for cid in held} if isinstance(held, list) else dict(held)

    def __repl_pin_attempt(self, cid, label, names, tries, pin):
        """The tries of __repl_pin: True when the CID is pinned."""
        try:
            given_up, attempts = self.__given_up(names), dict(self.esr_progress.get(names[1]) or {})
            cap = int(config.esr_pin_max_attempts)
            entry = given_up.get(cid)
            pinned = self.storage.is_pinned(cid)
            if not pinned and entry is not None and time.time() < entry[1]:
                return False
            for _ in range(0 if pinned else tries if entry is None else 1):
                try:
                    pinned = pin(cid)
                    if pinned:
                        break
                    self.logger.info(f"{label}: {cid} not pinned: no IPFS connection")
                    return False
                except PassedOver as passed:
                    self.__say_passed_over(names, cid, label, str(passed))
                    return False
                except Exception as e:
                    if entry is None:
                        attempts[cid] = attempts.get(cid, 0) + 1
                        self.logger.info(f"{label}: pin attempt {attempts[cid]}/{cap} for {cid} failed ({e})")
                        if attempts[cid] < cap:
                            self.esr_progress.add(names[1], attempts)
                            continue
                        del attempts[cid]
                        self.esr_progress.add(names[1], attempts)
                    since = 1 if entry is None else entry[0] + 1
                    delay = tried_again_after(since)
                    given_up[cid] = [since, time.time() + delay]
                    self.esr_progress.add(names[0], given_up)
                    self.logger.log(logging.WARNING if entry is None else logging.INFO,
                                    f"{label}: {cid} not fetchable after {cap} attempts across rounds"
                                    f"{'' if entry is None else f' and {since - 1} more ({e})'}; it is tried again in "
                                    f"{delay} s")
                    return False
            if not pinned:
                return False
            for name, held in zip(names, (given_up, attempts)):
                if held.pop(cid, None) is not None:
                    self.esr_progress.add(name, held)
            return True
        except Exception as e:
            self.logger.debug(f"{label}: pin bookkeeping failed for {cid} ({e})")
            return False

    def __say_passed_over(self, names, cid, label, why):
        """One line for a pin of the roads of `names` not asked this round,
        said again only where the reason differs from the last said of the
        CID."""
        if self.__passed_over is None:
            self.__passed_over = {}
        if why and self.__passed_over.get((names, cid)) != why:
            self.__passed_over[(names, cid)] = why
            self.logger.info(f"{label}: {cid} is not pinned: {why}")

    def __forget_pin_tries(self, names, named):
        """Cuts what stands under `names` in esr_progress, and the reasons
        said, to the CIDs `named`, those the roads of it name at this
        round."""
        self.__passed_over = {key: why for key, why in (self.__passed_over or {}).items()
                              if key[0] != names or key[1] in named}
        for name, held in ((names[0], self.__given_up(names)), (names[1], self.esr_progress.get(names[1]) or {})):
            kept = {cid: value for cid, value in held.items() if cid in named}
            if kept != (self.esr_progress.get(name) or {}):
                self.esr_progress.add(name, kept)

    def __watched_pin(self, cid, seconds, stated, keeps):
        """Storage.pin_add_watched of `cid`, whose root states `stated` bytes,
        within `seconds`: ended where `keeps()` gives a reason (the free
        disk), and where the blocks of it Kubo holds (Storage.local_size) pass
        what its root states by more than a tree's own blocks take
        (utils.FetchLimit.pin_allowance), so that a root that states less than
        its tree holds is not fetched on."""
        allowance = FetchLimit(stated, '').pin_allowance()
        counted = {}

        def watch():
            why = keeps()
            if why is not None:
                return why
            held = self.storage.local_size(cid, time.monotonic() + self.storage.PIN_WATCH_ASK_SECONDS, allowance,
                                           counted)
            return None if held <= allowance else (f"Kubo holds {held} bytes of it, more than the {allowance} a root "
                                                   f"that states {stated} bytes takes")
        self.storage.pin_add_watched(cid, seconds, watch)

    def __round_held(self):
        """Whether the replication of a node pauses: an order, a test or a
        probe of any network of the process holds the task slot. A mirror's
        never does."""
        return not config.replication_only and get_task_running_on() is not None

    def __free_bytes_kept(self):
        """The free bytes a node's replication leaves: ESR_MIN_FREE_STORAGE_GB,
        or the storage the node's record in force states (recordOf's word,
        `storageGB` in GiB), inside which its offers stand, where that is more.
        None, said once, where the record is not read."""
        floor = int(config.esr_min_free_storage_gb * 1024 ** 3)
        try:
            head = self.__pox_client.header()
            record = self.__pox_client.view('recordOf', self.__address, block=head.number)
        except Exception as e:
            if not self.__record_unread:
                self.__record_unread = True
                self.logger.info(f"The node's record was not read ({e}): no state and no session body is pinned until "
                                 f"it is")
            return None
        self.__record_unread = False
        if not standing.in_force(record, head.timestamp):
            return floor
        return max(floor, node_record.fields_of(record.word)['storageGB'] * 1024 ** 3)

    def __offer_pin(self, kept):
        """The pin of a node's replication (__repl_pin), `kept` the free bytes
        it leaves (__free_bytes_kept; None: it pins nothing): a CID whose
        root's stated size (Storage.stated_size, the root block alone) fits
        beside them, the lesser of the free bytes of the network's folder's
        filesystem and of `/`, pinned under a watch of the same bound
        (__watched_pin). The task slot (__round_held) is asked before the
        root's size, before the pin and in its watch: while it is taken the
        pin is passed over, one under way ended."""
        seconds = int(config.esr_pin_attempt_timeout_seconds)
        slot_taken = "the task slot is taken"

        def free():
            return min(HardwareInfoProvider.get_storage_bytes(path)[1] for path in (self.cache_config.base_path, '/'))

        def keeps():
            if self.__round_held():
                return slot_taken
            left = free()
            return None if left >= kept else f"the disk holds {left} bytes free, fewer than the {kept} the node leaves"

        def pin(cid):
            if not self.storage.api_up:
                return False
            if kept is None or self.__round_held():
                raise PassedOver()
            stated = self.storage.stated_size(cid, seconds)
            if self.__round_held():
                raise PassedOver()
            if free() - stated < kept:
                raise PassedOver(f"its root states {stated} bytes, which do not fit beside the {kept} free bytes the "
                                 f"node leaves")
            try:
                self.__watched_pin(cid, seconds, stated, keeps)
            except PinAborted as ended:
                if str(ended) == slot_taken:
                    raise PassedOver()
                raise
            return True
        return pin

    def __replicate_esr_state(self, pin=None):
        """Brings the table of the current states up to the registry
        (__scan_current_states) and pins each object it names, so that a
        dApp's state does not depend on the one node that wrote it: Kubo's
        recursive pins are read once, each CID among them recorded in the pin
        cache, and every other pinned by __repl_pin, at most
        ESR_PIN_ATTEMPTS_PER_CYCLE tries a round, `pin` the pin of a node
        (__offer_pin), the mirror's (__mirror_pin) where None. A node pins
        nothing more once the task slot is taken (__round_held). Never
        raises."""
        if self.__esr is None or not self.storage.api_up:
            return
        pin = pin or self.__mirror_pin()
        try:
            self.__scan_current_states()
            cids = self.__current_state_cids()
            if cids is None:
                return
            pins = self.storage.recursive_pins() if cids else set()
            pinned = 0
            for cid in sorted(cids):
                if cid in pins:
                    with self.storage.fetch_of(cid):
                        self.ipfs_cache.add(cid)
                    continue
                if self.__round_held():
                    break
                if self.__repl_pin(cid, "ESR state", pin, STATE_PINS, int(config.esr_pin_attempts_per_cycle)):
                    pinned += 1
            self.__forget_pin_tries(STATE_PINS, cids - pins)
            if pinned:
                self.logger.info(f"Replicated {pinned} ESR state object(s) of the {len(cids)} current ones")
        except Exception as e:
            self.logger.warning(f"ESR state replication skipped: {e}")

    def __replicate_protocol_results(self):
        """Pins the files the results of the newest
        config.esr_result_scan_orders orders name.

        A result is the text 'v<n>:<transaction_hex>:<result_cid>' of the
        order's OrderResult log, in the block orderResultAt names
        (pox_client.PoxClient.order_result); an order whose orderResultAt
        answers the time 0 holds none. What was read of a result is kept in
        esr_progress while the order is one of these (`results_read`, {'pox':
        the PoX's address, 'orders': {order: [CID, the bytes its root may
        state] or None}}), since an order takes one result: no later round
        and no later start reads it again. It is written before the round's
        first pin. One whose last field
        is no CID in canonical text, or that is no UTF-8 text
        (pox_client.NotText), names no file. A result's text is its
        node's own: its file is pinned only where its root states at most
        fileMaxBytes of the parameter set in force at the order's approval
        (ORDER_DATA_MAX_BYTES with none), above which no member asks for it
        (__mirror_pin). Nothing is read on a handle that reads no order
        (__bind_pox). The road is the mirror's alone.

        Returns the CIDs the results of these orders name, None where one was
        not read. Never raises.
        """
        named, whole, pinned = set(), True, 0
        client = self.__pox_client
        if client is None:
            return named
        try:
            try:
                total = int(self.__etny.caller()._getOrdersCount())
                head = client.header().number
            except Exception as e:
                self.logger.debug(f"protocol replication: the orders were not read ({e})")
                return None

            start = max(0, total - int(getattr(config, 'esr_result_scan_orders', 200)))
            orders = [str(order_id) for order_id in range(total - 1, start - 1, -1)]
            pox = str(self.__network_config.contract_address).lower()
            kept = self.esr_progress.get('results_read') or {}
            read = {order: found for order, found in (kept['orders'] if kept.get('pox') == pox else {}).items()
                    if start <= int(order) < total}
            for order in orders:
                if order in read:
                    continue
                try:
                    result = client.order_result(int(order), head)
                    last = '' if result is None else result.rsplit(':', 1)[-1].strip()
                    found = [last, self.__result_bound(int(order), head)] if canonical_cid(last) else None
                except pox_client.NotText as e:
                    self.logger.debug(f"protocol replication: the result of order {order} names no file ({e})")
                    read[order] = None
                    continue
                except Exception as e:
                    self.logger.debug(f"protocol replication: the result of order {order} was not read ({e})")
                    whole = False
                    continue
                if result is not None:
                    read[order] = found
            if kept != {'pox': pox, 'orders': read}:
                self.esr_progress.add('results_read', {'pox': pox, 'orders': read})
            for cid, bound in filter(None, map(read.get, orders)):
                named.add(cid)
                if self.__repl_pin(cid, "protocol result", self.__mirror_pin(bound)):
                    pinned += 1
            if pinned:
                self.logger.info(f"Replicated {pinned} protocol result object(s)")
            return named if whole else None
        except Exception as e:
            self.logger.warning(f"Protocol result replication skipped: {e}")
            return None

    def __result_bound(self, order_id, head):
        """fileMaxBytes of the parameter set in force at the approval of the
        order `order_id`, read at block `head`, ORDER_DATA_MAX_BYTES where
        none is."""
        client = self.__pox_client
        params = client.parameters_in_force(int(client.view('orderApprovedAt', order_id, block=head)), head)
        return ORDER_DATA_MAX_BYTES if params is None else int(params.fileMaxBytes)

    def __under_floor(self):
        """Whether the mirror's free disk is under ESR_MIN_FREE_STORAGE_GB,
        said once a round of its replication."""
        free_gb = HardwareInfoProvider.get_free_storage()
        if free_gb >= config.esr_min_free_storage_gb:
            return False
        if not self.__floor_said:
            self.__floor_said = True
            self.logger.warning(f"Free storage {free_gb}GB is below ESR_MIN_FREE_STORAGE_GB "
                                f"({config.esr_min_free_storage_gb}GB): this round pins no state, no result and no "
                                f"session body Kubo does not hold")
        return True

    def __mirror_pin(self, bound=None):
        """The pin of the mirror's replication (__repl_pin): none is begun
        while the free disk is under ESR_MIN_FREE_STORAGE_GB (__under_floor),
        nor of a CID whose root states more than `bound` bytes
        (Storage.stated_size, the root block alone; no bound where None); one
        begun is made within ESR_PIN_ATTEMPT_TIMEOUT_SECONDS and ended where
        the free disk falls under that floor or Kubo holds more of the tree
        than its root states (__watched_pin). A root whose size is not read is
        a pin that failed, and the failures of the daemon are counted
        (Storage.pin_failed)."""
        seconds = int(config.esr_pin_attempt_timeout_seconds)

        def keeps():
            return (None if HardwareInfoProvider.get_free_storage() >= config.esr_min_free_storage_gb else
                    f"the disk fell under {config.esr_min_free_storage_gb}GB free")

        def pin(cid):
            if not self.storage.api_up:
                return False
            if self.__under_floor():
                raise PassedOver()
            try:
                stated = self.storage.stated_size(cid, seconds)
                if bound is not None and stated > bound:
                    raise PassedOver(f"its root states {stated} bytes, more than the {bound} of fileMaxBytes")
                self.__watched_pin(cid, seconds, stated, keeps)
            except (PassedOver, PinAborted):
                raise
            except Exception:
                self.storage.pin_failed()
                raise
            self.storage.pin_made()
            return True
        return pin

    def __replicate_cas_session_registry(self, pin=None):
        """Pin the latest body of each session name registered in the
        SessionRegistry (__repl_pin), `pin` the pin of a node (__offer_pin),
        the mirror's (__mirror_pin) where None.

        CAS sessions are registered ON-CHAIN with their body on IPFS as
        CIDv1/raw/sha2-256 (the ESR blob recipe), so the CID is the content
        digest and pinning by CID is safe without refetching or rehashing --
        the same chain-anchored reasoning as the other replicators here. Any
        node holding the body keeps the session fetchable for every CAS
        validator, so session material distributes across operator nodes
        after a pipeline deployment instead of depending on the pin node.

        Incremental: scans SessionRegistered logs from where the last round
        stopped (first round reaches back cas_session_registry_scan_blocks):
        past the head, or at the first block of the first range that was not
        read or a session's record of which was not; the ranges after one
        whose record was not read are read all the same.
        A node pins nothing more once the task slot is taken (__round_held).
        Returns the CIDs of the latest bodies, None where one, a record or a
        range of the logs was not read. Never raises.
        """
        named, whole = set(), True
        if self.__cas_session_registry is None:
            return named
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
            # A head below the last one read is a replica's behind it; the same
            # head has no range left to read.
            if start > head + 1:
                self.__cas_sessreg_last_block = head
                return None
            topic0 = self.__w3.keccak(
                text="SessionRegistered(bytes32,string,uint32,address,uint8)").hex()
            if not topic0.startswith('0x'):
                topic0 = '0x' + topic0
            chunk = self.__network_config.logs_chunk_blocks
            # `again` is the first block of the first range a session of which
            # was not read, None where there is none.
            frm, again = start, None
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
                    whole = False
                    break
                for lg in logs:
                    try:
                        session_hash = lg['topics'][1]
                        rec = self.__cas_session_registry.functions.record(
                            session_hash).call()
                        # The registry removes no record: one it logged and
                        # answers not to exist is the answer of a replica
                        # behind the log.
                        if not rec[8]:
                            raise LookupError("the RPC's head is below the session's block")
                        # A name's events discover the name; the body pinned is
                        # its latest version's, so a superseded session body is
                        # never fetched. A name that is no UTF-8 text names
                        # none.
                        name = utf8_text(rec[2])
                        if name is None:
                            self.logger.debug(f"cas-session-registry: the name {rec[2][:80]!r} is no UTF-8 text; its "
                                              f"sessions name no body")
                        else:
                            names_seen.add(name)
                    except Exception as e:
                        self.logger.debug(
                            f"cas-session-registry record failed ({e})")
                        whole = False
                        again = frm if again is None else again
                frm = to + 1
            self.__cas_sessreg_last_block = frm if again is None else again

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
                    body_cid = utf8_text(rec[4])
                    # A body is pinned only by a CID in canonical text.
                    if body_cid is None or not canonical_cid(body_cid):
                        self.logger.debug(f"cas-session-registry latest({shown(str(name))}): its body "
                                          f"{rec[4][:80]!r} is not a CID in canonical text; not pinned")
                        continue
                    if self.__round_held():
                        return None
                    if self.__repl_pin(body_cid, "CAS session body", pin or self.__mirror_pin()):
                        if body_cid not in named:
                            self.logger.info(
                                f"[cas-session-registry] pinned {shown(str(name))} "
                                f"v{rec[3]} (latest) body {body_cid}")
                    named.add(body_cid)
                except Exception as e:
                    whole = False
                    self.logger.debug(
                        f"cas-session-registry latest({shown(str(name))}) failed ({e})")
        except Exception as e:
            self.logger.debug(f"cas-session-registry replication failed ({e})")
            return None
        return named if whole else None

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
                                         f"does not decode ({cut(e, 120)}); skipped")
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
                        f"(compose {entry['compose'] or 'none'}, peer "
                        f"{shown(entry['peer']) if entry['peer'] else 'none'})")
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
        round. The attempt holds Kubo's garbage collection of the process off
        (utils.hold_collection), the collection after a restart among it.
        Never raises."""
        if not _registered_image_lock.acquire(blocking=False):
            return
        try:
            with hold_collection():
                self.__registered_image_attempt(ipfs_hash)
            self.__collect_garbage_if_due()
        except Exception as e:
            self.logger.warning(f"[image-registry] {ipfs_hash}: {cut(e, 300)}")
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
                    Exception(f"no source: its publisher {shown(entry['peer'])} is not reachable and no provider "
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
            self.logger.info(f"[image-registry] {ipfs_hash} cannot be read by this agent ({cut(e, 200)})")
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
        delay = tried_again_after(attempts)
        self.__record_registered_image(ipfs_hash, attempts=attempts, next_at=time.time() + delay)
        self.logger.warning(f"[image-registry] {ipfs_hash} not judged or pinned ({cut(error, 300)}); "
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
        entry's pinned_cids; one another record of the process holds
        (utils.pin_reasons) stays pinned for it. An entry without pinned_cids keeps its pins: they
        cannot be told from another use of the same CIDs on this node.
        Returns whether anything was unpinned;
        raises when an unpin does not take, or what else holds a CID is not
        read, before the refusal is recorded."""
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
            elif not pin_reasons(cid, (self.esr_progress, ipfs_hash)):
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
            self.logger.info(f"[image-registry] publisher {shown(multiaddr)} not reachable in {PUBLISHER_DIALS} dials "
                             f"({cut(error, 200)})")
            return None, False
        try:
            peer_id = multiaddr.rsplit('/p2p/', 1)[1]
            if peer_id in self.storage.peering_ids():
                return None, True
            added = set(self.esr_progress.get('registered_image_peerings') or []) | {peer_id}
            self.esr_progress.add('registered_image_peerings', sorted(added))
            return self.storage.peering_add(multiaddr), True
        except Exception as e:
            self.logger.info(f"[image-registry] publisher {shown(multiaddr)} connected but not peered "
                             f"({cut(e, 200)})")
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
        """On a replication-only agent, whose clean-up runs no collection of
        its own, collect
        what refused, unreadable and failed attempts fetched, what the
        disk floor stopped and what the clean-up and the intake unpinned: at
        most once an hour in the process, under
        _registered_image_lock, so no registered-image pin holds Kubo's pin
        lock while the collector waits for it. The collection is
        Storage.collect_garbage: held off by a utils.hold_collection of the
        process and bounded in all, as every collection of the agent. The
        mark is cleared, and the hour counted, once a collection answered
        True; one that answered False (no Kubo connected, a hold standing,
        ended at its bound) or raised leaves it due for the next attempt."""
        if (not config.replication_only or not _registered_image_gc['due']
                or time.time() - _registered_image_gc['at'] < 3600):
            return
        try:
            collected = self.storage.collect_garbage()
        except Exception as e:
            self.logger.warning(f"[image-registry] garbage collection failed ({cut(e, 200)})")
            return
        if collected:
            _registered_image_gc.update(at=time.time(), due=False)

    def intake_backend(self):
        """What the payload intake needs from this network's handle: the PoX
        contract, the Kubo client, the network logger and the reads of the
        PoX's requests (None where the handle makes none: __bind_pox)."""
        return self.__etny, self.storage, self.logger, self.__pox_client

    def run_esr_replication_loop(self):
        """Replication loop for THIS network, paired with its processing thread:
        a round (__replication_round) every esr_replication_interval_seconds
        (300), using this network's own contracts and RPC, and, on a
        replication-only process, which runs no order loop, the clean-up of
        its pins (__mirror_pass) and the collection one asks
        (__collect_after_round) after it.

        Best-effort: any error is logged and the loop waits for the next tick.
        It runs for the life of the process: the daily restart of the
        order-processing threads (stop_of) does not stop it, and
        start_esr_replication_for_network starts it once per network. A
        round, the mirror's with its clean-up, runs in one batch of the pin
        cache (ListCacheWithTimestamp.batch): the changes it makes ask for no
        write, and its end asks for one; a write another thread asks
        for meanwhile carries them to the file earlier. A Storage that is
        not connected, its calls made without asking Kubo, connects again
        before the round (Storage.connect, one try, restart=False: this
        reconnect asks no restart of the daemon the order roads share; it
        asks Kubo `id` and logs its own warning and error lines where Kubo
        does not answer); a round that then has no connection asks Kubo
        nothing more and says so in one line of its own. After ten failed
        pins in a row a mirror probes a local daemon with `version` and
        restarts it where the probe fails too (Storage.pin_failed).
        """
        interval = float(getattr(config, 'esr_replication_interval_seconds', 300))
        while True:
            try:
                if not self.storage.api_up:
                    self.storage.api_up = self.storage.connect(attempts=1, restart=False)
                if not self.storage.api_up:
                    self.logger.info("[esr-replication] no IPFS connection; this round asks Kubo nothing")
                else:
                    with self.ipfs_cache.batch():
                        named = self.__replication_round()
                        # A replication-only process has no order loop, so
                        # its peering upkeep and re-announcing run from here;
                        # the throttle inside keeps this to once per
                        # IPFS_PEER_SYNC_SECONDS.
                        self.__maybe_sync_ipfs_peers()
                        if config.replication_only:
                            self.__mirror_pass(named)
                    if config.replication_only:
                        self.__collect_after_round()
            except Exception as e:
                self.logger.warning(f"[esr-replication] round failed: {e}")
            time.sleep(interval)

    def __replication_round(self):
        """One round of the replication. On the mirror (a replication-only
        process): the current states, the results of the newest orders, the
        latest session bodies and a registered image. On a node, whose
        storage is its orders': the current states and the latest session
        bodies alone, each pinned beside the free bytes its record states
        (__offer_pin, __free_bytes_kept), between orders (none begins while
        the task slot is held, the scan of the registry waiting with it); the
        registered images an earlier run of the agent pinned are released
        first (__release_registered_images). The tries of pins that failed
        are cut to what the round's roads name. Returns the CIDs of the
        results and of the session bodies its roads name, None where a road
        did not read them all or no round was begun."""
        if config.replication_only:
            self.__floor_said = False
            self.__replicate_esr_state()
            named = [self.__replicate_protocol_results(), self.__replicate_cas_session_registry()]
            self.__replicate_registered_images()
        else:
            if self.__round_held():
                return None
            self.__release_registered_images()
            pin = self.__offer_pin(self.__free_bytes_kept())
            self.__replicate_esr_state(pin)
            named = [self.__replicate_cas_session_registry(pin)]
        if None in named:
            return None
        named = set().union(*named)
        self.__forget_pin_tries(RESULT_PINS, named)
        return named

    def __release_registered_images(self):
        """On a node, whose replication keeps no registered image: what the
        table `registered_images` of an esr_progress an earlier run of the
        agent wrote says it pinned is unpinned once, each CID another record
        of the process holds left (utils.pin_reasons), the publishers'
        peerings it left removed, a collection asked and the table taken
        out. The line counts what was unpinned and names what stays: those
        CIDs, and the images whose entries name no pin. An unpin that fails
        leaves the table for the next round."""
        images = self.esr_progress.get('registered_images')
        if images is None:
            return
        unpinned, held = 0, []
        try:
            self.__remove_leftover_peerings()
            for cid in dict.fromkeys(cid for entry in images.values() for cid in entry.get('pinned_cids') or []):
                if pin_reasons(cid, (self.esr_progress, None)):
                    held.append(cid)
                    continue
                self.storage.unpin(cid)
                unpinned += 1
                _registered_image_gc['due'] = True
        except Exception as e:
            self.logger.info(f"The registered images an earlier run pinned were not all released ({e}); next round")
            return
        self.esr_progress.rem('registered_images')
        text = (f"The {len(images)} registered image(s) an earlier run of the agent recorded are the mirror's to keep: "
                f"{unpinned} CID(s) of them are unpinned")
        if held:
            text += f"; {', '.join(held)} stay pinned for another record of the node"
        unnamed = [tree for tree, entry in images.items() if not entry.get('pinned_cids')]
        if unnamed:
            text += f"; the record names no pin of {', '.join(unnamed)}, and what was pinned of them stays"
        self.logger.info(text)

    def __maybe_clear_ipfs_cache(self):
        """Run the pin cleanup at most once per IPFS_CLEANUP_INTERVAL_MINUTES.
        Called from the order-processing loop beside the heartbeat; a call
        within the interval costs one timestamp comparison. Whether the pass
        was due and gave way (__clean_up_ipfs): the next call makes it. Never
        raises: reclaiming disk does not interrupt order processing.
        """
        try:
            interval = float(getattr(config, 'ipfs_cleanup_interval_minutes_default', 60)) * 60
            if interval <= 0:
                return False
            last = getattr(self, '_EtnyPoXNode__last_ipfs_cleanup_at', 0) or 0
            if (time.time() - last) < interval:
                return False
            return self.__clear_ipfs_cache()
        except Exception as e:
            self.logger.warning(f"Periodic IPFS cleanup skipped: {e}")
            self.__last_ipfs_cleanup_at = time.time()
            return False

    def __collect_asked_garbage(self):
        """The collection of Kubo's asked for (_registered_image_gc: the free
        disk under its floor, an image tree removed) made on the node's idle
        loop (collect_garbage), at most once an hour from the last one that
        ended whole, the clean-up pass's own among them; none where
        IPFS_PERIODIC_GC disables the node's collections. One held off, or
        that raises, stays asked and is tried again
        ASKED_COLLECTION_RETRY_SECONDS later. Never raises."""
        now = time.monotonic()
        if (not _registered_image_gc['due'] or not periodic_collection()
                or time.time() - _registered_image_gc['at'] < 3600
                or (self.__collection_tried_at is not None
                    and now - self.__collection_tried_at < ASKED_COLLECTION_RETRY_SECONDS)):
            return
        self.__collection_tried_at = now
        try:
            collect_garbage(self.storage, self.logger)
        except Exception as e:
            self.logger.warning(f"The IPFS garbage collection asked for failed ({e}); it stays asked")

    def __maybe_sync_ipfs_peers(self):
        """Starts a look at the peers of the node's Kubo (__start_peers_look)
        and re-announces the blocks pinned in the last hour, at most once per
        IPFS_PEER_SYNC_SECONDS, and at most once per order_run.PEERS_SECONDS
        while the placement holds the task slot (a placement or an order of
        this network) or the members' window of an order's files is open; at
        those looks each validator's IPFS node not connected is dialled again
        (__look_at_validators). The look is not waited for: the upkeep of the
        open windows (__file_windows_upkeep), made here each time, takes the
        validators' multiaddrs the last look read. At an
        IPFS_PEER_SYNC_SECONDS of 0 or below no look is made and nothing
        re-announced, and the upkeep of the open windows is made all the
        same, at most once per order_run.PEERS_SECONDS.

        Never raises: peering upkeep must not be able to interrupt order
        processing.
        """
        try:
            interval = int(getattr(config, 'ipfs_peer_sync_seconds', 300))
            synced = interval > 0
            held = self.__placement
            windows = self.__file_windows
            if not synced and not windows:
                return
            if (held is not None and held.slot_taken) or windows:
                interval = min(interval, order_run.PEERS_SECONDS) if synced else order_run.PEERS_SECONDS
            last = getattr(self, '_EtnyPoXNode__last_ipfs_peer_sync_at', 0) or 0
            if (time.time() - last) < interval:
                return
            self.__last_ipfs_peer_sync_at = time.time()
            try:
                if synced:
                    # Re-announcing is scheduled on the announce worker.
                    self.storage.reprovide_recent()
                    self.__start_peers_look((held is not None and held.slot_taken) or bool(windows))
            finally:
                if windows:
                    self.__file_windows_upkeep(self.__validators_read)
        except Exception as e:
            self.logger.warning(f"IPFS peer sync skipped: {e}")

    def __start_peers_look(self, dial):
        """Starts __peers_look(dial) on a daemon thread of its own and
        returns; starts none while an earlier one of this handle runs."""
        with self.__peers_look_lock:
            if self.__peers_looking is not None and self.__peers_looking.is_alive():
                return
            look = threading.Thread(target=self.__peers_look, args=(dial,), daemon=True,
                                    name=f"ipfs-peers-{self.__network_config.name}")
            look.start()
            self.__peers_looking = look

    def __peers_look(self, dial):
        """One look at the peers of the node's Kubo: kept peered with the
        configured IPFS_SWARM peers and every active validator's IPFS node
        (Storage.sync_chain_peers) and, where `dial`, each validator's IPFS
        node not connected dialled again (__look_at_validators). The
        validators' multiaddrs come from the ValidatorIpfsEndpoints contract
        of this network, read here and kept in __validators_read; a network
        without one peers with the configured IPFS_SWARM peers only. A chain
        read that fails leaves the previous peer set in place. Never
        raises."""
        try:
            net = (self.__network_config.name or "").upper()
            registry = (config.validator_registry_addresses.get(net) or "").strip()
            endpoints = (config.ipfs_endpoints_addresses.get(net) or "").strip()
            addrs = []
            if registry and endpoints:
                import cas_resolver
                addrs = cas_resolver.validator_ipfs_multiaddrs(self.__w3, registry, endpoints, self.logger)
            self.__validators_read = addrs
            self.storage.sync_chain_peers(addrs)
            if addrs and dial:
                self.__look_at_validators(addrs)
        except Exception as e:
            self.logger.warning(f"IPFS peer sync skipped: {e}")

    def __look_at_validators(self, addrs):
        """The validators' IPFS nodes of `addrs` Kubo holds no connection to
        (swarm/peers) dialled again (Storage.dial_unconnected); one line
        where none of them is connected, naming those dialled, said again
        only once one was connected since."""
        try:
            connected, dialled = self.storage.dial_unconnected(addrs)
        except Exception as e:
            self.logger.debug(f"The validators' IPFS nodes connected were not read ({e})")
            return
        if connected:
            self.__validators_unconnected = False
            return
        if not getattr(self, '_EtnyPoXNode__validators_unconnected', False):
            self.__validators_unconnected = True
            self.logger.warning(f"No validator's IPFS node is connected; dialled again: {', '.join(dialled)}")

    def __clear_ipfs_cache(self):
        """The cleanup pass, run at the processing handle's construction and
        at most once per IPFS_CLEANUP_INTERVAL_MINUTES
        (__maybe_clear_ipfs_cache). A Storage marked not connected is
        connected again first, with one try and no restart
        (Storage.connect). The spooled pins are drained first, and
        what a removal, a replacement, a fetch or a write left is removed
        once an hour old (__remove_leftovers), whatever IPFS_PIN_RETENTION_DAYS
        and IMAGE_TREE_RETENTION_DAYS say. While
        IPFS_PIN_RETENTION_DAYS is enabled: the latest trustedzone images to
        keep are read of the image registry and the stale image trees are
        removed (__remove_stale_image_trees); then, with the current states
        kept too, the entries under the base path the pin cache does not
        name, by their age (__remove_unnamed_entries), and each entry of the
        pin cache is judged (__judge_pin_cache): one older than the retention
        is unpinned, but where another record of the process holds its pin
        (utils.pin_reasons), and its files and its entry removed
        (Storage.rm). The states are those of the table the scans of the
        registry keep (__current_state_cids); where the last whole scan is
        older than the pass's interval (__states_current) the pass makes one
        itself, bounded in time (__pass_scan), and where that is not whole
        neither the unnamed entries nor the pin cache's are looked at. Such a
        pass gives way to an order of the node and to the successor of an
        acceptance that falls due (__loop_wanted): it does not begin, or ends
        with its scan, and the next idle pass makes it. Kubo's garbage
        collection runs last. Answers whether the pass gave way. The
        pass runs in one batch of the pin cache (ListCacheWithTimestamp.batch):
        what it removes from and records in the cache asks for no write, and
        the pass's end asks for one; a write another thread asks for
        meanwhile carries them to the file earlier. The tick beside the pass
        (__tick_meanwhile) is asked from its waits and before each read of
        the image registry, each tree and each entry it judges."""
        with self.__waiting(self.__tick_meanwhile), self.ipfs_cache.batch():
            return self.__clean_up_ipfs()

    def __clean_up_ipfs(self):
        """The steps of the cleanup pass (__clear_ipfs_cache), and whether it
        gave way: what it waits for is said once, and its time
        (__last_ipfs_cleanup_at) stands as it did."""
        logger = self.logger

        # Retention is configurable (IPFS_PIN_RETENTION_DAYS, default 7 days).
        # 0 disables age-based cleanup entirely, and the scan with it.
        retention_seconds = float(getattr(config, 'ipfs_pin_retention_days_default', 7)) * 24 * 60 * 60
        if retention_seconds > 0 and not self.__states_current():
            wanted = self.__loop_wanted(time.time() + CLEAN_UP_SECONDS)
            if wanted is not None:
                if self.__clean_up_waits_said != wanted:
                    self.__clean_up_waits_said = wanted
                    logger.info(f"The IPFS clean-up waits: {wanted}")
                return True
        self.__clean_up_waits_said = None

        logger.info(f"Cleaning up ipfs cache")

        # A Storage marked not connected makes no call: it is connected again
        # first, with one try and no restart, so the pass's unpins and pins
        # reach Kubo where the daemon answers.
        if not self.storage.api_up:
            self.storage.api_up = self.storage.connect(attempts=1, restart=False)

        # Before any retention work: retry results whose pin never landed.
        # Ahead of the retention early-return below, because a queued pin must
        # still drain when age-based cleanup is switched off.
        try:
            drained = self.storage.drain_pending_pins()
            if drained:
                logger.info(f"Pinned {drained} previously queued result(s)")
        except Exception as e:
            logger.warning(f"Pending-pin drain failed: {e}")

        # Ahead of the retention early-return below and of the registry read:
        # the leftovers are removed whatever the retention switches say.
        self.__remove_leftovers()

        if retention_seconds <= 0:
            logger.info("IPFS pin retention is disabled (IPFS_PIN_RETENTION_DAYS=0); skipping cleanup")
            self.__last_ipfs_cleanup_at = time.time()
            return False

        keep_hashes = []
        # The image trees of the latest trustedzones, kept whatever their age
        # (__remove_stale_image_trees).
        keep_trees = set()

        for image in self.__trustedzones:
            # Five attempts at the registry; a round that cannot read it is
            # skipped, so a transient RPC failure unpins nothing in use.
            for _attempt in range(5):
                ask_meanwhile()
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
                return False
        # The composes of the certified builds found for the requests' image
        # trees the node holds, which an order of one is written from.
        if self.__certified_builds is not None:
            keep_hashes.extend(self.__certified_builds.composes())

        self.__remove_stale_image_trees(keep_trees)
        # The current states of the registry, each the object its latest
        # commit names for some enclave/key (the table the replication's
        # scans keep, brought up to the registry here where the last whole
        # one is older than the pass's interval): a superseded one ages out
        # like any other pin.
        whole = self.__states_current() or self.__pass_scan()
        if whole is None:
            return True
        if whole:
            states = self.__current_state_cids()
            self.__remove_unnamed_entries(set(keep_hashes) | keep_trees | states, retention_seconds)
            self.__judge_pin_cache(set(keep_hashes), states, retention_seconds)
        else:
            logger.info("The current states of this network's registry are not read: this pass removes no pin and, the "
                        "image trees aside, no file a CID names")

        # Unpinning removes pins only; the blocks are reclaimed by Kubo's
        # garbage collection, run here as part of the same throttled pass
        # (IPFS_PERIODIC_GC=0 disables it). A datastore that passes StorageMax
        # without it makes Kubo collect at every add, which drops pins in
        # flight. A GC failure does not disturb order processing.
        if periodic_collection():
            try:
                logger.info("Running periodic IPFS garbage collection to reclaim unpinned data")
                collect_garbage(self.storage, logger)
            except Exception as gc_err:
                logger.warning(f"Periodic IPFS garbage collection skipped: {gc_err}")

        self.__last_ipfs_cleanup_at = time.time()
        return False

    def __loop_wanted(self, until):
        """What the network's idle loop is to be free for before the time
        `until` (time.time()), in a line's words: the successor of a
        hand-over the node accepted that falls due by then, or fell due
        already (acceptance.earliest_due), which the loop asks the acceptor's
        place of, or a live order of the node on this network
        (order_appeared), which the loop places and runs. The orders of the
        process's other networks, each of its own loop, want nothing of it.
        None for neither, and where the orders were not read."""
        due = acceptance.earliest_due()
        if due is not None and due < until:
            return f"the successor of a hand-over the node accepted falls due at {standing.utc(due)}"
        appeared = order_appeared(self.logger, self.__network_config.name)
        if appeared is not None and appeared[1] is not None:
            return f"order {appeared[1]} of the node appeared"
        return None

    def __pass_scan(self):
        """The scan of the registry's current states a clean-up pass makes
        itself (__scan_current_states), within STATES_SCAN_SECONDS: whether
        it was whole; None where the pass gives way (__loop_wanted, asked
        before the scan begins and from its waits), which ends the scan."""
        until, gave = time.time() + CLEAN_UP_SECONDS, []

        def gives_way():
            self.__tick_meanwhile()
            wanted = self.__loop_wanted(until)
            if wanted is not None:
                gave.append(wanted)
                raise GaveWay(wanted)
        wanted, whole = self.__loop_wanted(until), False
        if wanted is None:
            with self.__waiting(gives_way):
                whole = self.__scan_current_states(time.monotonic() + STATES_SCAN_SECONDS)
            if not gave:
                return whole
            wanted = gave[0]
        self.logger.info(f"The IPFS clean-up ends at its scan of the registry ({wanted}): it removes no pin and asks no "
                         f"collection, and the next idle pass makes it")
        return None

    def __judge_pin_cache(self, keep, replicated, retention_seconds, files=True, among=None):
        """Judges each entry of the network's pin cache, those of `among`
        alone where given: one that is no CID
        in canonical text dropped, with no call to Kubo and no removal for
        it; a hash of `keep` (a current trustedzone image, the compose of a
        certified build a held image tree holds) pinned where it is
        not and its entry refreshed once Kubo answered the pin; one of
        `replicated` (a current state; on the mirror what its round named
        too) refreshed where Kubo holds it pinned (Storage.recursive_pins,
        read once a pass), its pin the replication's; any other older than
        `retention_seconds` taken out of
        the cache, with its files where `files` (Storage.rm), once Kubo
        unpinned it, or with no unpin where another record of the process
        holds its CID (utils.pin_reasons). One whose unpin made no call or
        failed, or whose CID's other records were not read, stays for the
        next pass. Whether a pin was removed."""
        logger = self.logger
        retention_hours = retention_seconds / 3600
        now = time.time()
        removed, unpinned, pins = 0, False, None
        for cid in [cid for cid in list(self.ipfs_cache.get_values) if among is None or cid in among]:
            ask_meanwhile()
            if not canonical_cid(cid):
                logger.warning(f"Dropping {str(cid)[:80]!r} from the pin cache: not a CID in canonical text")
                self.ipfs_cache.rem(cid)
                continue
            if cid in keep or cid in replicated:
                # A pin that raises is logged, and the pass goes on to the
                # next entry; so is the read of Kubo's pins, made once.
                try:
                    if cid not in keep and pins is None:
                        pins = set()
                        pins = self.storage.recursive_pins() if self.storage.api_up else pins
                    pinned = self.storage.pin_add(cid) if cid in keep else cid in pins
                except Exception as e:
                    logger.warning(f"The pin of {cid}, a hash to keep, failed ({e}); its entry is not refreshed")
                    continue
                if pinned:
                    self.ipfs_cache.add(cid)
                continue
            timestamp = self.ipfs_cache.get_timestamp(cid)
            if not timestamp:
                logger.warning(f"No timestamp found for {cid}. Unable to determine age. Skipping deletion.")
                continue
            age = now - timestamp
            if age <= retention_seconds:
                logger.debug(f"Hash {cid} is within the {retention_hours:.0f}h retention (Age: {age / 3600:.2f} hours). "
                             f"Keeping pin.")
                continue
            logger.debug(f"Deleting {cid} (Age: {age / 3600:.2f} hours)")
            # Its files and its entry go only after a pin_rm Kubo answered
            # (True), or where another record holds the pin; otherwise both
            # stay for the next pass.
            try:
                held = pin_reasons(cid, self.ipfs_cache)
                if held:
                    logger.debug(f"{cid} stays pinned for {held[0]}")
                elif not self.storage.pin_rm(cid):
                    logger.debug(f"{cid} kept for the next pass: no IPFS connection to unpin it")
                    continue
                else:
                    unpinned = True
                if files:
                    self.storage.rm(cid)
                else:
                    self.ipfs_cache.rem(cid)
                removed += 1
                logger.debug(f"Successfully deleted {cid}")
            except Exception as e:
                logger.debug(f"Failed to delete {cid}: {e}")
        if removed:
            logger.info(f"IPFS cleanup removed {removed} expired pin(s) (retention {retention_hours:.0f}h)")
        return unpinned

    def __mirror_pass(self, named):
        """The mirror's clean-up, which the replication's loop makes after a
        round, at most once per IPFS_CLEANUP_INTERVAL_MINUTES, in the round's
        batch of the pin cache: each entry judged as a node's pass judges it
        (__judge_pin_cache), the current states of the registry and the
        results and session bodies `named` by the round (__replication_round)
        kept and one past IPFS_PIN_RETENTION_DAYS that nothing else holds
        unpinned: a superseded state, a session body that is the latest no
        more, the result of an order past the scan. A registered image stands
        in no pin cache. Where the round did not read all its roads name
        (None), the current states and the CIDs that left their table
        (`states_left` of esr_progress, __read_current_states) alone are
        judged, which the table decides: every other pin stays, and the whole
        pass is made after the next round that read all. It removes no file,
        and asks the collection the loop makes (__collect_after_round) where
        it unpinned. None of it where the retention or the interval is 0 or
        where the last whole scan of the registry's states is older than the
        interval (__states_current)."""
        interval = float(config.ipfs_cleanup_interval_minutes_default) * 60
        retention_seconds = float(config.ipfs_pin_retention_days_default) * 24 * 60 * 60
        now = time.time()
        if interval <= 0 or retention_seconds <= 0 or now - self.__last_ipfs_cleanup_at < interval:
            return
        if not self.__states_current():
            self.logger.info(f"The pins of this network are not cleaned up after this round: no scan of its registry's "
                             f"current states was whole in the last {interval / 60:g} minutes")
            return
        states = self.__current_state_cids()
        if named is not None:
            self.__last_ipfs_cleanup_at = now
            unpinned = self.__judge_pin_cache(set(), states | named, retention_seconds, files=False)
        elif now - self.__last_states_cleanup_at < interval:
            return
        else:
            self.__last_states_cleanup_at = now
            self.logger.info("The results and the session bodies this network names were not all read this round: of its "
                             "pins the superseded states alone are cleaned up")
            unpinned = self.__judge_pin_cache(set(), states, retention_seconds, files=False,
                                              among=states.union(self.esr_progress.get('states_left') or ()))
        if unpinned:
            _registered_image_gc['due'] = True

    def __collect_after_round(self):
        """The mirror's collection where one is due (__collect_garbage_if_due),
        after a round of the replication, unless a registered image's attempt
        holds _registered_image_lock."""
        if not _registered_image_lock.acquire(blocking=False):
            return
        try:
            self.__collect_garbage_if_due()
        finally:
            _registered_image_lock.release()

    def __remove_leftovers(self):
        """The leftover pass: removes from this network's base path, and from
        node/, its parent, where agents before the network folders kept their
        downloads and Storage.rm removes too, what a removal, a replacement,
        a fetch, a write or a load of this agent left, of exactly the names
        and kinds utils.removal_leftovers, utils.earlier_files and
        utils.unreadable_pin_caches give, the same in both directories: each
        older than an hour (utils.LEFTOVER_MIN_AGE_SECONDS), <cid>.<8 random
        characters>.removing (a directory, a file or a link moved aside) and
        <cid>.<8 random characters>.unpacking (a fetch's staging directory),
        <cid> a CID in canonical text; the released agent's answer files
        <cid>.tar.gz and temp_<cid>.tar; and the <name>.<8 random
        characters>.writing file a stopped utils.write_beside leaves; and a
        pin cache file a load set aside, ipfs_cache.txt.<ns>.unreadable, more
        than 30 days after its set-aside where a newer one stays (the newest
        stays). A directory is removed with shutil.rmtree, a file or a link
        with os.remove. Runs from __clear_ipfs_cache ahead of what
        IPFS_PIN_RETENTION_DAYS and IMAGE_TREE_RETENTION_DAYS hold back, on
        the thread that processes this network's orders; the pass of every
        network reads node/. A removal that raises anything, another
        network's removal of the same entry first among them, is logged with
        the entry's path, the entry stays for the next pass, and the pass
        goes on to the entries after it. Never raises."""
        base_path = str(self.cache_config.base_path)
        now = time.time()
        for directory in (base_path, os.path.dirname(os.path.abspath(base_path))):
            self.__remove_leftovers_in(directory, now)

    def __remove_leftovers_in(self, directory, now):
        """The leftover pass over the one directory `directory`
        (__remove_leftovers), at the time `now`."""
        try:
            leftovers = removal_leftovers(directory, now)
            earlier = earlier_files(directory, now)
            unreadable = unreadable_pin_caches(directory, now)
        except Exception as e:
            self.logger.warning(f"The removal of leftovers under {directory} is skipped: {e}")
            return
        for leftover in leftovers:
            try:
                if os.path.isdir(leftover) and not os.path.islink(leftover):
                    shutil.rmtree(leftover)
                else:
                    os.remove(leftover)
            except Exception as e:
                self.logger.warning(f"Could not remove {leftover}, which a removal, a replacement or a fetch left "
                                    f"({e!r}); the next pass tries again")
                continue
            self.logger.info(f"Removed {leftover}, which a removal, a replacement or a fetch left")
        for path in earlier:
            try:
                os.remove(path)
            except Exception as e:
                self.logger.warning(f"Could not remove {path} ({e!r}); the next pass tries again")
                continue
            self.logger.info(f"Removed {path}, a file an earlier agent or a stopped write left")
        for path in unreadable:
            try:
                os.remove(path)
            except Exception as e:
                self.logger.warning(f"Could not remove {path} ({e!r}); the next pass tries again")
                continue
            self.logger.info(f"Removed {path}, a pin cache file set aside more than 30 days ago beside a newer one")

    def __remove_stale_image_trees(self, keep):
        """Remove the enclave image trees under this network's directory, and
        under node/, its parent, where agents before the network folders kept
        their downloads and Storage.rm leaves a tree to this pass, the same in
        both directories (utils.image_trees: a directory named by a CID in
        canonical text that holds a docker registry's layout), that are not
        the latest trustedzone of a configured name of this network (`keep`:
        under node/ too, this network's keep set alone, so a tree there that
        only another network keeps is removed by this network's pass) and
        that no download or order on this node reused for
        IMAGE_TREE_RETENTION_DAYS
        (the directory's mtime, which Storage.download sets; a tree that
        predates this process counts as used at its start, PROCESS_START).
        Runs from __clear_ipfs_cache on the thread that processes this
        network's orders and tests, so no tree of this network is mounted
        while it runs; no order mounts a tree under node/, and the pass of
        every network reads it. A replication-only handle never calls it, and
        the registered images it pins live in Kubo alone. Removes
        directories, never pins or pin-cache entries: a removed tree whose
        hash stays pinned is extracted again from the local Kubo by the next
        download. A tree is forgotten from its directory's file of the trees
        the agent extracted (utils.forget_extracted_image_tree) and renamed
        before it is removed (utils.remove_tree), so a removal that fails
        part-way leaves no tree under its CID for a download to reuse. A tree
        the file names whose directory is absent is forgotten. A directory
        that holds a registry's layout under a name that is no CID in
        canonical text is no tree: it is left, and said once in the process
        (misnamed_image_trees_said). A removal that raises anything, another
        network's removal of the same tree first among them, is logged with
        the tree, and the pass goes on to the trees after it. Never
        raises."""
        retention_seconds = float(getattr(config, 'image_tree_retention_days_default', 2)) * 24 * 60 * 60
        if retention_seconds <= 0:
            return
        base_path = str(self.cache_config.base_path)
        for directory in (base_path, os.path.dirname(os.path.abspath(base_path))):
            self.__remove_stale_image_trees_in(directory, keep, retention_seconds)

    def __remove_stale_image_trees_in(self, base_path, keep, retention_seconds):
        """The image tree pass over the one directory `base_path`
        (__remove_stale_image_trees)."""
        try:
            for tree in extracted_image_trees(base_path):
                if not os.path.lexists(os.path.join(base_path, tree)):
                    forget_extracted_image_tree(base_path, tree)
                    self.logger.info(f"The image tree {tree} has no directory; it is forgotten")
        except Exception as e:
            self.logger.warning(f"The image trees without a directory were not forgotten: {e}")
        misnamed = set()
        try:
            trees = image_trees(base_path, misnamed)
            stale = stale_image_trees(trees, keep, time.time(), retention_seconds, since=PROCESS_START)
        except Exception as e:
            self.logger.warning(f"Image tree cleanup skipped: {e}")
            return
        for name in sorted(misnamed):
            path = os.path.join(base_path, name)
            with misnamed_image_trees_lock:
                said = path in misnamed_image_trees_said
                misnamed_image_trees_said.add(path)
            if not said:
                self.logger.info(f"{path} holds a docker registry's layout under a name that is no CID in "
                                 f"canonical text; it is no image tree and is left")
        removed = freed = 0
        for cid in stale:
            ask_meanwhile()
            path = os.path.join(base_path, cid)
            age_days = (time.time() - max(trees[cid], PROCESS_START)) / 86400
            try:
                size = directory_size(path)
                forget_extracted_image_tree(base_path, cid)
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

    def __remove_unnamed_entries(self, keep, retention_seconds):
        """Removes, by their age, the entries under this network's base path
        named by a CID that the pin cache does not name, which no other pass
        removes: one an earlier agent fetched, one whose cache entry the
        limit dropped, one of a cache file kept beside. Runs from
        __clear_ipfs_cache, which calls it only while the pin retention
        (`retention_seconds`, IPFS_PIN_RETENTION_DAYS) is enabled; never on
        a replication-only handle.

        What it may remove is exactly an entry directly under the base path
        (a name os.listdir gave) whose name is a CID in canonical text
        (canonical_cid), that the pin cache does not name, that `keep` (the
        cleanup's keep sets) does not name, that is no image tree
        (utils.image_trees does not list it), and whose own modification
        time (os.lstat: a link's, not its target's) is older than
        `retention_seconds`. A regular file or a symbolic link is removed
        with os.remove; a directory is forgotten from the file of extracted
        trees (utils.forget_extracted_image_tree) and removed with
        utils.remove_tree; an entry of another kind is left. Nothing is
        unpinned. One log line per entry removed; a removal that fails is
        logged and the pass goes on to the entries after it."""
        if self.__replication_only:
            return
        base_path = str(self.cache_config.base_path)
        try:
            names = os.listdir(base_path)
            trees = image_trees(base_path)
        except OSError as e:
            self.logger.warning(f"The removal of entries the pin cache does not name is skipped: {e}")
            return
        now = time.time()
        for name in sorted(names):
            if not canonical_cid(name) or name in keep or name in trees or self.ipfs_cache.contains(name):
                continue
            ask_meanwhile()
            path = os.path.join(base_path, name)
            try:
                status = os.lstat(path)
                age = now - status.st_mtime
                if age <= retention_seconds:
                    continue
                if stat.S_ISREG(status.st_mode) or stat.S_ISLNK(status.st_mode):
                    os.remove(path)
                elif stat.S_ISDIR(status.st_mode):
                    forget_extracted_image_tree(base_path, name)
                    remove_tree(path)
                else:
                    continue
            except Exception as e:
                self.logger.warning(f"Could not remove {path}, which the pin cache does not name: {e}")
                continue
            self.logger.info(f"Removed {path}: the pin cache does not name it, last modified "
                             f"{age / 86400:.1f} days ago")

    def parse_arguments(self, arguments, parser):
        parser, _ = parser.parse_known_args()
        for args_type, args in arguments.items():
            for arg in args:
                setattr(self, "_" + self.__class__.__name__ + "__" + arg, args_type(getattr(parser, arg)))

    def __advertised_record(self):
        """(image, record) of the newest capability record among the
        runnable trustedzones' admitted records
        (capability.RecordStore.advertised), None without one."""
        return self.__record_store.advertised(self.__runnable_trustedzones(), time.time())

    def __offer_figures(self):
        """The memory and storage of the node's offer (offer_shape): the
        host's total memory less the larger of config.offer_memory_reserve_gib
        and the memory in use (MemAvailable), the total storage of the
        network's working filesystem less the larger of
        config.offer_storage_reserve_gib and the space in use."""
        total_storage, free_storage = HardwareInfoProvider.get_storage_bytes(self.cache_config.base_path)
        return offer_shape.offer_shape(HardwareInfoProvider.get_total_memory_bytes(),
                                       HardwareInfoProvider.get_available_memory_bytes(),
                                       config.offer_memory_reserve_gib, total_storage, free_storage,
                                       config.offer_storage_reserve_gib)

    def __record_gas(self, kind, receipt):
        """Folds a status-1 receipt of this node's `kind` transaction
        (gas_profile.KINDS) into the gas profile; a profile write that fails
        is logged and the receipt dropped."""
        try:
            self.__gas_profile.record(kind, receipt)
        except Exception as e:
            self.logger.debug(f"The gas profile did not record the {kind} receipt ({e})")

    def __record_send_gas(self, kind, receipt):
        """The queue's call for a send mined with a receipt
        (sends.Sends.attach): the node's placements are the kind of the gas
        profile (gas_profile.KINDS); no other send is kept."""
        if kind in gas_profile.KINDS:
            self.__record_gas(kind, receipt)

    def __offer_tip_facts(self):
        """What the tip of the node's offer is computed from
        (standing.TipFacts): <NETWORK>_TIP_PER_CU_HOUR_WEI, the gas profile's
        placement, and the reader's quote() of avgGasPriceWei and
        tokenPerPol, read now; a read that fails raises."""
        quote = self.__reader.caller().quote()
        return standing.TipFacts(int(self.__network_config.tip_per_cu_hour_wei),
                                 self.__gas_profile.gas(gas_profile.PLACEMENT), int(quote[2]), int(quote[1]))

    # ------------------------------------------------------------ the broker

    def __farm_tick(self):
        """The farm's join on the configured invitation (<NETWORK>_FARM_INVITE,
        broker.parse_farm_invite), on a network whose PoX names a broker, one
        look a call: its send joinFarm:<farm> looked at in the wallet's
        queue, mined said once, refused at its estimate or reverted recorded
        in farm.json for this invitation and broker (never sent again: the
        node stays farmless until a fresh invitation), waiting or out left to
        the next call; else, every FARM_LOOK_SECONDS, where farmOf(node) is
        not the farm and farm.json records no refusal of it, joinFarm asked
        of the queue (its estimate and a quarter, the network's price), but
        not while the queue holds a setPayoutAddress of the node
        (standing.PAYOUT_KEYS), behind which the PoX pays another address
        than it reads (said at DEBUG). On a
        network with matching a node whose wallet is another address than its
        own joins only once that wallet's approveFarm names the farm
        (MatchingNode.farm_join_ready): the join waits for it, said. A
        malformed invitation is said once. A read that raises is said, and
        made again at the next look."""
        if self.__broker is None or self.__farm_done or not self.__network_config.farm_invite:
            return
        invite = self.__network_config.farm_invite
        parsed = broker.parse_farm_invite(invite)
        if parsed is None:
            self.__farm_done = True
            self.logger.error(f"The farm invitation of {self.__network} is malformed (expected "
                              f"<farm>:<expiresAt>:<signature>); not joined")
            return
        farm, expires_at, signature = parsed
        key = f"{broker.JOIN_KEYS}{farm}"
        path = self.cache_config.farm_refusal_filepath
        status = self.__sender.status(key)
        if status is not None and status.state in (sends.WAITING, sends.OUT):
            return
        if status is not None and status.state == sends.MINED:
            self.__farm_done = True
            self.logger.info(f"Joined farm {farm} on {self.__network}")
            return
        if status is not None and status.state in (sends.REFUSED, sends.REVERTED):
            self.__farm_done = True
            reason = status.reason or status.state
            broker.record_farm_join_refused(path, invite, self.__broker.address, reason)
            self.logger.error(f"The farm invitation of {self.__network} was refused by the broker "
                              f"({shown(reason)}); the node stays farmless until a fresh invitation is configured")
            return
        now = time.monotonic()
        if self.__farm_look_at is not None and now < self.__farm_look_at:
            return
        self.__farm_look_at = now + FARM_LOOK_SECONDS
        if self.__sender.holds(standing.PAYOUT_KEYS):
            self.logger.debug(f"The join of farm {farm} is not asked while the queue holds the node's "
                              f"setPayoutAddress; next look")
            return
        try:
            if (str(self.__broker.caller().farmOf(self.__address)).lower() == farm
                    or broker.farm_join_refused(path, invite, self.__broker.address)):
                self.__farm_done = True
                return
            if self.__matching is not None:
                ready, wallet = self.__matching.farm_join_ready(farm)
                if not ready:
                    self.logger.warning(f"The join of farm {farm} waits for the rewards wallet {wallet} to send "
                                        f"approveFarm({self.__address}, {farm}) on the PoX")
                    return
        except Exception as e:
            self.logger.warning(f"The farm's join: a read failed ({e}); next look")
            return
        join = self.__broker.functions.joinFarm(self.__w3.to_checksum_address(farm), int(expires_at),
                                                bytes.fromhex(signature[2:]))
        address = self.__address

        def joined(block):
            try:
                return str(self.__broker.functions.farmOf(address).call(block_identifier=block)).lower() == farm
            except Exception:
                return None
        self.__sender.want(key, join, 'joinFarm', joined)

    def __dial_validators(self):
        """The look at the validators' IPFS nodes an order's run, and the
        node's own closing of an order, asks every order_run.PEERS_SECONDS,
        on its tick's thread: __maybe_sync_ipfs_peers,
        its interval passed over, which starts the look that reads and dials
        them again, waits for none, and makes the open windows' upkeep."""
        self.__last_ipfs_peer_sync_at = 0
        self.__maybe_sync_ipfs_peers()

    def __look_between_tries(self):
        """The call a fetch of an order's file makes between two tries of
        Kubo (Storage.fetch_file), on the thread of those tries: a look at
        the validators' IPFS nodes, which reads and dials them again, started
        and not waited for (__start_peers_look); none at an
        IPFS_PEER_SYNC_SECONDS of 0 or below."""
        if int(config.ipfs_peer_sync_seconds) > 0:
            self.__start_peers_look(True)

    def process_order(self, order_id, metadata=None):
        """Runs order `order_id` (__run_order)."""
        self.__run_order(order_id, metadata)

    def __fetch_order_files(self, order_id, cids, fields, limits, deadline, passed):
        """Fetches the files `fields` (names of utils.RequestCids: the
        challenge, the code, the input) of `cids` in order, each by
        Storage.fetch_file within the order's `deadline` (time.monotonic())
        and its bound in `limits` (__file_limits), the validators' IPFS nodes
        dialled between two tries of Kubo (__look_between_tries) and, with
        the upkeep of an earlier order's open window, every
        order_run.PEERS_SECONDS of this thread's waits
        (__maybe_sync_ipfs_peers); an input the request does not name is not
        fetched. None once each is fetched;
        otherwise the line the run of order `order_id` ends with, and nothing
        after it is fetched: a fetch whose content the node refuses
        (ArchiveRefused; Storage logged the CID and the reason) a refusal
        naming the field, as the check of the request's strings refuses one;
        a get that reached its bound in bytes (BoundReached) a refusal that
        names the object and the bound; Kubo's own copy whose bytes give
        another CID (OtherBytes) a refusal that says no bytes of the field
        give its CID; the deadline (DeadlinePassed) the run whose environment
        did not start, with `passed`, the deadline's own text logged at INFO
        before it."""
        names = dict(REQUEST_CID_FIELDS)
        for field in fields:
            cid = getattr(cids, field)
            if not cid:
                continue
            try:
                with asking(self.__maybe_sync_ipfs_peers):
                    self.storage.fetch_file(cid, deadline, limits[field], self.__look_between_tries)
            except BoundReached as reached:
                return f"Refusing order {order_id}: {reached}"
            except OtherBytes:
                return f"Refusing order {order_id}: no bytes of its {names[field]} give its CID"
            except ArchiveRefused as refused:
                return f"Refusing order {order_id}: {refused_content(cids, refused.cid, (field,))}"
            except DeadlinePassed as ended:
                self.logger.info(f"Order {order_id}: {ended}")
                return f"Order {order_id}: Task execution failed, {passed}"
        return None

    def __fetch_order_image(self, order_id, tree, compose, deadline, passed):
        """The image of order `order_id`, its tree `tree` and its compose
        `compose`, where the node does not hold it at the run's start (an
        order another party placed on its offer: placement.Images holds the
        image of a request the node judged itself), judged as the placement
        judges a request's image and fetched within the order's start
        deadline `deadline` (time.monotonic()): the image registry's record
        of the tree (placement.image_record) read until it answers; then the
        compose, where no stored file gives its CID, and the tree, where it
        is not held and the stored compose is in the form, each fetched again
        (__placement_fetch_compose, __placement_fetch_tree) until it is, the
        validators' IPFS nodes dialled and an earlier order's open window
        kept up from the fetches' waits (__maybe_sync_ipfs_peers).
        None where the run goes on (the compose's form is read after it);
        otherwise the line the run ends with: a refusal where the record
        holds no certificate or names another compose, and where the compose
        or the tree names content the node refuses or passes its bound in
        bytes; `passed`, the run whose environment did not start, where the
        deadline passes, the fetch's own line at INFO before it."""
        logger = self.logger
        logger.info(f"Order {order_id}: its image (tree {tree}, compose {compose}) is not held; it is judged and "
                    f"fetched within its start time-out")
        step = "the fetch of the order's image"
        try:
            while True:
                try:
                    record = placement.image_record(self.__image_registry, tree, 'latest')
                    break
                except Exception as e:
                    logger.warning(f"Order {order_id}: the image registry gave no record of its image tree ({e}); it "
                                   f"is read again")
                    time.sleep(min(max(1, int(self.__network_config.block_time)), time_left(deadline, step)))
            if not record['certPublicKey']:
                return f"Refusing order {order_id}: its image tree (metadata1 field 1) is not registered with a certificate"
            if record['dockerComposeHash'] != compose:
                return (f"Refusing order {order_id}: the image registry names another compose of its image tree than "
                        f"metadata1 field 3")
            with asking(self.__maybe_sync_ipfs_peers):
                while self.__placement_compose(compose) is None:
                    time_left(deadline, step)
                    self.__placement_fetch_compose(compose, deadline)
                if self.__placement_compose(compose)[1] is not None:
                    return None
                while not self.__placement_tree_held(tree):
                    time_left(deadline, step)
                    self.__placement_fetch_tree(tree, deadline)
        except BoundReached as reached:
            return f"Refusing order {order_id}: {reached}"
        except ArchiveRefused:
            return f"Refusing order {order_id}: its image names content the node refuses"
        except DeadlinePassed as ended:
            logger.info(f"Order {order_id}: its image was not fetched ({ended})")
            return f"Order {order_id}: Task execution failed, {passed}"
        logger.info(f"Order {order_id}: its image (tree {tree}) is held")
        return None

    def __kept_build(self, tree, trustedzone):
        """The values of the compose of the certified build of `trustedzone`
        found for the request's image tree `tree` (compose_form.ComposeValues),
        from the files the node holds alone (CertifiedBuilds.kept,
        __placement_compose); None where either is not held."""
        build = self.__certified_builds.kept(tree, trustedzone)
        read = None if build is None else self.__placement_compose(build.compose)
        return read[0] if read is not None else None

    def __order_build(self, order_id, tree, trustedzone, deadline, passed):
        """(the values of the compose of the certified build of `trustedzone`
        order `order_id`'s image tree `tree`, which the node holds, holds,
        None): those held (__kept_build), as of any request the node judged
        before it placed on it (placement.Images); else, of an order another
        party placed on its offer, or whose files were removed since, the
        build found as the placement finds it (CertifiedBuilds.find, a build
        that rests read too) and its compose fetched
        (__placement_fetch_compose), each again until the order's start
        deadline `deadline` (time.monotonic()), the validators' IPFS nodes
        dialled and an earlier order's open window kept up meanwhile
        (__maybe_sync_ipfs_peers). Otherwise (None, the line the run ends
        with): a refusal where the tree holds no certified build; `passed`,
        the run whose environment did not start, where the deadline passes, a
        line at INFO before it naming what was not read; and, likewise a run
        whose environment did not start, where the build's compose is content
        the node refuses or is outside the form."""
        logger = self.logger
        values = self.__kept_build(tree, trustedzone)
        if values is not None:
            return values, None
        logger.info(f"Order {order_id}: the certified build of {trustedzone} its image tree {tree} holds is looked up "
                    f"within its start time-out")
        step, said = "the read of the order's certified build", None
        build = None
        try:
            with asking(self.__maybe_sync_ipfs_peers):
                while build is None:
                    try:
                        build = self.__certified_builds.find(tree, trustedzone, deadline, resting=False)
                    except (certified_builds.NotRead, OSError) as why:
                        if str(why) != said:
                            said = str(why)
                            logger.warning(f"Order {order_id}: its certified build is not known ({why}); it is looked "
                                           f"up again until its start time-out")
                        ask_meanwhile()
                        time.sleep(min(max(1, int(self.__network_config.block_time)), time_left(deadline, step)))
                step = f"the fetch of the compose of the certified build {build.tree}"
                read = self.__placement_compose(build.compose)
                while read is None:
                    time_left(deadline, step)
                    self.__placement_fetch_compose(build.compose, deadline)
                    read = self.__placement_compose(build.compose)
        except certified_builds.NoBuild as none:
            return None, f"Refusing order {order_id}: {none}"
        except (BoundReached, ArchiveRefused) as refused:
            logger.warning(f"Order {order_id}: the compose of its certified build {build.tree} is refused ({refused})")
            read = None, "it is content the node refuses"
        except DeadlinePassed as ended:
            logger.info(f"Order {order_id}: its certified build was not read ({ended})")
            return None, f"Order {order_id}: Task execution failed, {passed}"
        values, why = read
        if why is not None:
            return None, (f"Order {order_id}: Task execution failed, the compose of its trustedzone's certified build "
                          f"{build.tree} gives no environment")
        return values, None

    def __params_in_force(self):
        """The parameter set in force at a time (MatchingNode.params), as a
        call of the time; None for every time without matching."""
        return self.__matching.params if self.__matching is not None else (lambda t: None)

    def __close_order(self, order_id, text):
        """The node's own closing of order `order_id` before its enclaves are
        up (order_run.close_order): `text` its line, logged at ERROR, and the
        node's result asked of the wallet's queue with the cover sessionOf
        answers, where the order is PROCESSING, and looked at with what an
        order's run ticks beside it (__in_order_tick) and the look at the
        validators' IPFS nodes with the open windows' upkeep
        (__dial_validators) until the chain holds the order CLOSED or
        CANCELED; its end at INFO (__run_ended)."""
        end = order_run.close_order(order_id, text, order_run.OrderChain(
            self.__pox_client, self.__etny, self.__pricing, self.__network_config, order_id), self.__sender,
            self.__params_in_force(), self.logger, heartbeat=self.__in_order_tick, peers=self.__dial_validators)
        self.__run_ended(order_id, end, logging.INFO)

    def __run_ended(self, order_id, end, level):
        """The end `end` (order_run.End) of order `order_id`'s run: the order
        enters verdicts.json (verdicts.Verdicts.enter), none on a
        replication-only handle, and then the end's text is logged at
        `level`."""
        if self.__verdicts is not None:
            self.__verdicts.enter(order_id, end.kind)
        self.logger.log(level, end.text)

    def __in_order_tick(self, run=None):
        """What an order's run `run` (order_run.Run) ticks every
        order_run.BEAT_SECONDS: matching's tick in an order
        (__matching_tick), on a network with matching, handed the run's
        order, its windows, its end and its newest header
        (standing.RunFacts), the node's acceptance of a hand-over (its sends
        looked at and its look, acceptance.Acceptance), the void of the
        acceptance of the node's own announced hand-overs
        (__own_handover_tick), and the minute's read of the ended orders'
        outcomes (__verdicts_tick)."""
        if self.__matching is not None:
            facts = None if run is None else standing.RunFacts(run.order_id, run.windows, run.order_end, run.newest)
            self.__matching_tick(in_order=True, run=facts)
        if self.__acceptance is not None:
            try:
                self.__acceptance.tick()
                self.__acceptance.look(self.__matching_hold_reasons, self.__standing.leaving)
            except Exception as e:
                self.logger.warning(f"The acceptance's look failed ({e}); next minute")
        if self.__own_handover is not None:
            self.__own_handover_tick()
        self.__verdicts_tick()

    def __verdicts_tick(self):
        """The minute's read of the outcomes of the orders of verdicts.json
        (verdicts.Verdicts.tick), none on a replication-only handle; a tick
        that raises is logged and the next runs again."""
        if self.__verdicts is None:
            return
        try:
            self.__verdicts.tick()
        except Exception as e:
            self.logger.warning(f"The read of the ended orders' outcomes failed ({e}); next minute")

    def __run_order(self, order_id, metadata=None):
        logger = self.logger
        logger.debug(f"Processing order {order_id}")
        # A run the process's start took up (take_up_runs) goes on from its
        # run file's state (__go_on), and so does any other run of the order
        # whose file, with no end, holds its transaction.call: the call read,
        # nothing of the run needs a container.
        state = take_up_run(self.__network, order_id)
        goes_on = state is not None
        if state is None:
            state = order_run.read_run(self.order_path(order_id, order_run.RUN_FILE), order_id,
                                       self.__network_config.contract_address)
            goes_on = state is not None and state['end'] is None and state['call'] is not None
        if goes_on and self.__go_on(order_id, metadata, state):
            return
        # The order's one deadline up to its enclaves' start, its approval
        # plus the start time-out frozen on it (__order_deadline), and the
        # text the run ends with where a step ends at it. It ends nothing
        # after the enclaves are up.
        fetch_deadline, approved_at, start_timeout = self.__order_deadline(order_id)
        fetch_passed = (f"the enclave environment did not start within the order's start time-out of "
                        f"{start_timeout} s from its approval")

        # A run file of the order that names a start which sessionOf holds,
        # its run not gone on above: no enclave is started for it again.
        # Where its bucket holds its transaction.call the run goes on from
        # the file's state, its first tick reading the call; where it holds
        # none the node closes the order at once. A start sessionOf does not
        # hold while the wallet's queue holds its send is waited for up to
        # the order's deadline, at which the node closes the order.
        try:
            stands = self.__start_stands(order_id, state, fetch_deadline)
        except DeadlinePassed:
            return self.__close_order(order_id, f"Order {order_id}: Task execution failed, {fetch_passed}")
        if stands:
            if (not goes_on and state['end'] is None and self.__call_in_bucket(order_id, state['bucket'])
                    and self.__go_on(order_id, metadata, state)):
                return
            return self.__close_order(order_id, f"Order {order_id}: Task execution failed, its start is recorded and "
                                                f"its trustedzone does not run: no enclave is started for it again")

        # The order and its request's strings are read again until they
        # answer, each read and each wait within the fetches' deadline
        # (utils.read_within); where it passes, the run ends then. The
        # strings are the request's DORequestData (pox_client.RequestStrings,
        # metadata1 to metadata4 at places 1 to 4), read at the newest block.
        # A text of them that is no UTF-8 (pox_client.NotText) refuses the
        # order as strings that are no CIDs do.
        not_text = None
        if not metadata:
            step = "the read of the order's metadata"
            try:
                while True:
                    try:
                        time.sleep(min(self.__network_config.rpc_delay / 1000, time_left(fetch_deadline, step)))
                        order = read_within(lambda: Order(self.__etny.caller()._getOrder(order_id)), fetch_deadline,
                                            step)
                        metadata = read_within(lambda: self.__pox_client.request_strings(
                            order.do_req, self.__pox_client.header().number), fetch_deadline, step)
                        break
                    except pox_client.NotText as e:
                        not_text = e.refusal
                        break
                    except Exception as e:
                        logger.warning(f"Unable to get order metadata: {e}")
                        logger.warning("Retrying")
                        timeout_in_seconds = int(self.__network_config.block_time) - 1.3
                        time.sleep(min(timeout_in_seconds, time_left(fetch_deadline, step)))
            except DeadlinePassed as passed:
                logger.info(f"Order {order_id}: {passed}")
                return self.__close_order(order_id, f"Order {order_id}: Task execution failed, {fetch_passed}")

        # The five strings the order names, the image tree, the compose,
        # the challenge, the code and the input, are CIDs in canonical text
        # (utils.request_cids). The trustedzone (metadata1 field 2) is
        # checked against the names this network runs by the backstop below,
        # and names the order's bucket and its tested LAS files. An order
        # whose strings are not is refused, as the backstop below refuses
        # one, before anything is fetched. Every end before the enclaves are
        # up is the node's own closing of the order (__close_order).
        cids, refusal = request_cids(metadata) if not_text is None else (None, not_text)
        if refusal:
            return self.__close_order(order_id, f"Refusing order {order_id}: {refusal}")

        # Backstop for an order this node holds but cannot run, such as one
        # resumed after a restart whose integration tests do not pass: it
        # is refused, its refusal logged. The failed tests that decide its
        # trustedzone run once more first, so a test that failed in transit
        # does not cost an order the platform runs; they end by the fetches'
        # deadline, a test it ends a failed one (__retest_requirement).
        refusal = self.__trustedzone_refusal(metadata[1])
        if refusal and requested_trustedzone(metadata[1]) in self.__trustedzones:
            self.__retest_requirement(requested_trustedzone(metadata[1]), fetch_deadline)
            refusal = self.__trustedzone_refusal(metadata[1])
        if refusal:
            return self.__close_order(order_id, f"Refusing order {order_id}: {refusal}")

        # The strings request_cids admitted, each a bare CID under the base
        # path once joined to it: the image tree, the compose, the challenge,
        # the code and the input (empty for none). Fields 0 and 2 of
        # metadata1, v3 and the trustedzone this node runs, name the order's
        # bucket.
        v3, _, enclave_image_name = metadata[1].split(':')[:3]
        enclave_image_hash, docker_compose_hash, challenge_hash = cids.tree, cids.compose, cids.challenge
        payload_hash, input_hash = cids.code, cids.input

        # The image, its tree and its compose, is held before the placement
        # (placement.Images): the compose stored under the base path whose
        # bytes give its CID, held to the form (__placement_compose), and
        # the tree a directory this agent extracted (__placement_tree_held).
        # An image the node does not hold, an order another party placed on
        # its offer, is judged and fetched within the order's start deadline
        # (__fetch_order_image); one whose compose is outside the form
        # refuses the order.
        held = self.__placement_compose(docker_compose_hash)
        if held is None or (held[1] is None and not self.__placement_tree_held(enclave_image_hash)):
            ended = self.__fetch_order_image(order_id, enclave_image_hash, docker_compose_hash, fetch_deadline,
                                             fetch_passed)
            if ended is not None:
                return self.__close_order(order_id, ended)
            held = self.__placement_compose(docker_compose_hash)
        compose, refusal = held
        if refusal:
            return self.__close_order(order_id, f"Refusing order {order_id}: {refusal}")
        # The certified build of the request's trustedzone the tree holds,
        # known from the placement, else found within the order's start
        # deadline (__order_build): the order's file is written from its
        # compose's trustedzone and las and the request's securelock.
        certified, ended = self.__order_build(order_id, enclave_image_hash, enclave_image_name, fetch_deadline,
                                              fetch_passed)
        if ended is not None:
            return self.__close_order(order_id, ended)
        compose = compose_form.order_values(compose, certified)

        # The challenge, the code and the input were delivered to the
        # public intake, which the validators' and the gateway's nodes
        # serve: each is fetched by Storage.fetch_file (Kubo, the gateway
        # beside it) by fetch_deadline, the challenge first and checked,
        # each within its bound in bytes (__file_limits: the code and the
        # input each within fileMaxBytes of the parameter set in force at
        # the order's approval).
        limits = self.__file_limits(self.__file_max_bytes(approved_at))
        logger.info(f"Order {order_id}: fetching its challenge, code and input from IPFS")
        ended = self.__fetch_order_files(order_id, cids, ('challenge',), limits, fetch_deadline, fetch_passed)
        if ended is not None:
            return self.__close_order(order_id, ended)

        # The challenge's stored bytes, nothing trimmed, cut or changed, are
        # the value of ETNY_CLIENT_CHALLENGE in the order's .env only where
        # the validators take them as the order's stored challenge: strict
        # base64 within its bound, named by the request by its raw CIDv1, of
        # a suite 2 challenge's envelope by every test that needs no key
        # (utils.order_challenge), as the placement holds a request's before
        # it places (placement.Challenges); an order another party placed on
        # the node's offer is held to it here first. Any other bytes, and
        # bytes named by
        # another CID, refuse the order, its refusal logged, as the check of
        # the request's strings above refuses one, before the code or the
        # input is fetched and before the object store or docker is asked
        # anything for this order. A name that holds
        # no regular file (read_file answers None), and a challenge file
        # whose read raises an OSError, refuse it the same way.
        challenge_file = f'{self.cache_config.base_path}/{challenge_hash}'
        read_error = stored = None
        try:
            stored = self.read_file(challenge_file)
        except OSError as e:
            logger.warning(f"Order {order_id}: its challenge {challenge_file} is not read ({e})")
            read_error = e
        challenge_content, refusal = order_challenge(stored, challenge_hash, read_error)
        if refusal:
            return self.__close_order(order_id, f"Refusing order {order_id}: {refusal}")

        ended = self.__fetch_order_files(order_id, cids, ('code', 'input'), limits, fetch_deadline, fetch_passed)
        if ended is not None:
            return self.__close_order(order_id, ended)

        # The start's deadline is the order's one deadline. It bounds the
        # object store's start and calls, the chain reads below, the
        # registry image's pull and every docker command of the start; the
        # run ends when it passes in any of them.
        start_deadline = fetch_deadline
        start_passed = fetch_passed

        payload_file = f'{self.cache_config.base_path}/{payload_hash}'
        if input_hash is not None and len(input_hash) > 0:
            input_file = f'{self.cache_config.base_path}/{input_hash}'
            logger.info(f'input hash is not none: {input_file}')
        else:
            input_file = None

        os.chdir(self.cache_config.base_path)

        logger.info("Task preloaded. Preparing docker environment")
        bucket_name = order_bucket_name(enclave_image_name, v3)
        # The run's file names the order, its PoX, its bucket and what is
        # staged for it before anything is staged (order_run.run_state); a
        # file not written ends the run as one whose environment did not
        # start.
        state = order_run.run_state(order_id, bucket_name, self.__network_config.contract_address,
                                    {'bucket': ['payload.etny', 'input.txt', '.env'],
                                     'folder': ['docker-compose.yml', f'etny-order-{order_id}/.env']})
        keep = self.__run_keep(order_id)
        try:
            keep(order_run.run_text(state))
        except OSError as e:
            return self.__close_order(order_id, f"Order {order_id}: Task execution failed, its run file was not "
                                                f"written ({e})")
        logger.debug(f'Preparing prerequisites for {v3}')
        # The containers of the agent's fixed names and of the project's
        # label are removed, and the removal read back
        # (remove_enclave_environment), first; the order's bucket is cleaned
        # and made after it. Where any of it stands, or a listing does not
        # answer, the run ends as one whose environment did not start, and
        # its bucket is not cleaned or made.
        left = start_deadline - time.monotonic()
        if left > 0:
            object_store_up(logger, min(OBJECT_STORE_UP_SECONDS, left))
            try:
                standing = remove_enclave_environment(logger, ENVIRONMENT_CONTAINER_NAMES, start_deadline)
                if standing is not None:
                    unprepared = f"the containers of an earlier environment were not removed ({standing})"
                else:
                    unprepared = self.build_prerequisites_v3(bucket_name, order_id, payload_file, input_file,
                                                             compose, challenge_content, start_deadline)
            except DeadlinePassed as passed:
                logger.error(f"Order {order_id}: {passed}")
                unprepared = start_passed
        else:
            unprepared = start_passed

        # The order, its request and the placement the PoX recorded
        # (orderPlacedAt) are read again until they answer, each read and
        # each wait within the start's deadline (utils.read_within); where it
        # passes, the run ends then, as one whose environment did not start.
        # The order's end by the chain's time is its placement plus its
        # request's hours, from which the run's wait for transaction.call
        # ends (order_run.result_deadline).
        step = "the read of the order and its request"
        try:
            while True:
                try:
                    order = read_within(lambda: Order(self.__etny.caller()._getOrder(order_id)), start_deadline, step)
                    do_req = read_within(lambda: DORequest(self.__etny.caller()._getDORequest(order.do_req)),
                                         start_deadline, step)
                    placed_at = read_within(lambda: int(self.__pox_client.view(
                        'orderPlacedAt', int(order_id), block=self.__pox_client.header().number)), start_deadline, step)
                    if not placed_at:
                        raise pox_client.ReadEnd("orderPlacedAt reads 0")
                    break
                except Exception as e:
                    logger.warning(f"Unable to fetch order details: {e}")
                    time.sleep(min(1, time_left(start_deadline, step)))
        except DeadlinePassed as passed:
            logger.info(f"Order {order_id}: {passed}; no enclave is started for it")
            return self.__close_order(order_id, f"Order {order_id}: Task execution failed, {start_passed}")
        order_end = placed_at + int(do_req.duration) * 3600
        # The order's result deadline, stated to the process for an
        # acceptance of a hand-over (acceptance.orders_after); unstated where
        # the pricing gives no answer.
        try:
            acceptance.state_deadline(self.__network, order_run.result_deadline(order_end, 0, self.__epoch_seconds()))
        except pox_client.ReadEnd as e:
            logger.debug(f"Order {order_id}: its result deadline is not stated ({e})")

        # A bucket the object store did not prepare (build_prerequisites_v3):
        # no enclave is started, and the run ends as one whose environment
        # did not start.
        if unprepared is not None:
            return self.__close_order(order_id, f"Order {order_id}: Task execution failed, {unprepared}")

        # The start of the environment ends the run where its registry or
        # its first services do not come up at the second try either
        # (EnclaveFailed), with the reason; it has removed what it started
        # then. An environment without its securelock runs: the trustedzone
        # signs what the order ends with, and the node is kept off the image
        # tree for a time (placement.Images.ran_without_securelock).
        try:
            passed = dict(integration_test_passed)
            unstarted = self.__start_enclave_environment(
                enclave_image_hash, compose, start_deadline,
                candidate_las_names(enclave_image_name, self.__trustedzones, passed),
                prepare=lambda: self.build_prerequisites_v3(bucket_name, order_id, payload_file, input_file, compose,
                                                            challenge_content, start_deadline))
        except EnclaveFailed as e:
            return self.__close_order(order_id, f"Order {order_id}: Task execution failed, {e}")
        if unstarted is None:
            logger.info('Docker environment ready. Execution started in SGX enclave')
        else:
            placement.images_of(self.__network, self.logger).ran_without_securelock(enclave_image_hash, order_id)
            logger.warning(f"Order {order_id}: its run goes on without its securelock ({unstarted}): its start is sent "
                           f"and what its trustedzone signs is posted; for {placement.REFUSED_BUILD_SECONDS} s, or "
                           f"until a run of the image tree {enclave_image_hash} starts its securelock, the node places "
                           f"on no request of that tree and accepts no hand-over of it, and its place on a reservation "
                           f"of it waits")
        self.__run_enclaves(order_id, bucket_name, start_deadline, order_end, order.do_req, compose, approved_at,
                            state, keep, (enclave_image_hash, enclave_image_name))

    def __run_enclaves(self, order_id, bucket_name, deadline, order_end, request_id, compose, approved_at, state,
                       keep, image=None):
        """The run of order `order_id` (of DO request `request_id`) once its
        enclaves are up: one object (order_run.Run) from `state`
        (order_run.run_state, or the state of the run file a process started
        again took up), its file written by `keep`, a tick every
        order_run.TICK_SECONDS until one of its ends. Its start window is
        `deadline` (time.monotonic()), its wait for transaction.call ends
        300 s before the order's result deadline, from `order_end`, the
        order's end by the chain's time (order_run.result_deadline);
        `approved_at` names the parameter set whose fileMaxBytes bounds
        result.txt. A read of the bucket `bucket_name` that raises is one the
        store did not answer (SwiftStreamService.read_object). A trustedzone
        the CAS refused is started again for the registry's next member
        (__restart_trustedzone) where the trustedzone of `compose` (the
        values the order's file was written from) names a CAS (None: a
        compose they are of is not held, and it is not started again); where
        the CAS of every member asked refused it and no start object was
        read, the placement takes no request of the certified build
        that `image`, the order's image tree and its trustedzone's name (None
        where its strings are refused), names (__keep_off_build). The windows of
        a reserved order are read (order_windows.Windows). Its heartbeat is
        what an order's run ticks (__in_order_tick), asked meanwhile by what
        a tick waits for, a call of the store or a docker command (__waiting,
        order_run.Run.beat). A run whose result is
        posted ends at INFO, and the members' window of its files, which the
        write of its end puts into its run file with its limitSeconds
        (__file_window_limit), is opened (__open_file_window); any other end of an order the chain
        holds CLOSED or CANCELED at WARNING; the order enters verdicts.json
        before its end's line (__run_ended). The enclaves are removed, and
        the slot is free once the run returns."""
        logger = self.logger
        refusals = order_run.MemberRefusals(self.__cas_member())

        def look():
            trustedzone = self.__trustedzone_look()
            refusals.look(trustedzone.in_log)
            return trustedzone

        def restart():
            started = self.__restart_trustedzone(order_id, compose, deadline)
            refusals.next(self.__cas_member(), started)
            return started
        containers = SimpleNamespace(trustedzone=look, restart=restart,
                                     names_cas=compose is not None and self.__names_cas(compose))
        run = order_run.Run(order_id, bucket_name, deadline, order_end,
                            order_run.OrderChain(self.__pox_client, self.__etny, self.__pricing, self.__network_config,
                                                 order_id, request_id),
                            lambda name, bound, path=None: self.swift_stream_service.read_object(bucket_name, name,
                                                                                                 bound, path),
                            containers, self.__sender, self.__params_in_force(), logger,
                            heartbeat=self.__in_order_tick, peers=self.__dial_validators, state=state,
                            result_path=os.path.join(self.order_folder, 'result.txt'),
                            file_max_bytes=self.__file_max_bytes(approved_at), pins=self.__pins(),
                            keep=keep, rows=self.__order_rows(order_id, bucket_name, approved_at), windows=True,
                            window_limit=lambda: self.__file_window_limit(approved_at))
        with self.__waiting(run.beat):
            end = run.tick()
            while end is None:
                time.sleep(order_run.TICK_SECONDS)
                end = run.tick()
        self.__run_ended(order_id, end, logging.INFO if end.kind == order_run.POSTED else logging.WARNING)
        if refusals.every() and run.state['start'] is None:
            self.__keep_off_build(order_id, image)
        self.__open_file_window(run)
        self.__enclave_environment_down()

    def __keep_off_build(self, order_id, image):
        """After the run of order `order_id`, whose trustedzone the CAS of
        every member asked refused (order_run.MemberRefusals): the placement
        takes no request whose image tree holds the certified build that the
        order's (`image`, its image tree and its trustedzone's name) does,
        for placement.REFUSED_BUILD_SECONDS or until the integration test of
        that build's tree passes (placement.Images.refused_by_members)."""
        build = None if image is None else self.__certified_builds.kept(*image)
        if build is None:
            return
        placement.images_of(self.__network, self.logger).refused_by_members(build, order_id)
        self.logger.warning(f"Order {order_id}: the CAS of every member asked refused its trustedzone; no request whose "
                            f"image tree holds its certified build {build.tree} of {image[1]} is placed on for "
                            f"{placement.REFUSED_BUILD_SECONDS} s, or until the integration test of that build passes")

    def __run_keep(self, order_id):
        """The write of order `order_id`'s run file, order_run.RUN_FILE in its
        folder (made first), whole or not at all (utils.write_beside)."""
        path = self.order_path(order_id, order_run.RUN_FILE)

        def keep(text):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write_beside(path, text)
        return keep

    def __read_until(self, read, what):
        """`read()` made again, the network's block time apart, until it
        answers; the first read that raises said in one line naming
        `what`."""
        said = False
        while True:
            try:
                return read()
            except Exception as e:
                if not said:
                    self.logger.warning(f"{what} gave no answer ({e}); it is read again")
                    said = True
            time.sleep(max(1, int(self.__network_config.block_time)))

    def __go_on(self, order_id, metadata, state, ended=False):
        """The run of order `order_id` from its run file's state `state`: a
        run the process's start took up (take_up_runs), one whose file or
        whose bucket holds its transaction.call (__run_order), which needs no
        container, or one of an order the chain holds CLOSED or CANCELED
        (`ended`, __placement_ended). Nothing of it is fetched, removed,
        cleaned or started, and
        no test runs before it; its run goes on (__run_enclaves) from `state`
        with the order's reads, each made until it answers (__read_until):
        the order, its request's strings (`metadata`, read where none are
        given), its start window (__order_deadline), its request's hours and
        its placement. Whether it ran: False where the bucket of the order's
        strings is not the file's, whose run then begins as one with no run
        file, but where the order has `ended`, whose run ends from the
        file whatever its strings name."""
        logger = self.logger
        order = self.__read_until(lambda: Order(self.__etny.caller()._getOrder(order_id)), f"Order {order_id}")
        if not metadata:
            metadata = self.__read_until(lambda: self.__pox_client.request_strings(
                order.do_req, self.__pox_client.header().number), f"Order {order_id}: its request's strings")
        cids, refusal = request_cids(metadata)
        bucket_name = compose = image = None
        if not refusal:
            v3, _, enclave_image_name = metadata[1].split(':')[:3]
            bucket_name = order_bucket_name(enclave_image_name, v3)
            image = (cids.tree, enclave_image_name)
            # The values the order's file was written from, of files the node
            # holds; without them its trustedzone is not started again.
            held, certified = self.__placement_compose(cids.compose), self.__kept_build(cids.tree, enclave_image_name)
            if held is not None and held[0] is not None and certified is not None:
                compose = compose_form.order_values(held[0], certified)
        if bucket_name != state['bucket'] and not ended:
            logger.warning(f"Order {order_id}: its run file names the bucket {state['bucket']}, not the bucket of "
                           f"its strings; its run begins as one with no run file")
            return False
        deadline, approved_at, _ = self.__order_deadline(order_id)
        do_req = self.__read_until(lambda: DORequest(self.__etny.caller()._getDORequest(order.do_req)),
                                   f"Order {order_id}: its request")

        def placed():
            at = int(self.__pox_client.view('orderPlacedAt', int(order_id), block=self.__pox_client.header().number))
            if not at:
                raise pox_client.ReadEnd("orderPlacedAt reads 0")
            return at
        placed_at = self.__read_until(placed, f"Order {order_id}: its placement")
        self.order_folder = self.order_path(order_id, f'etny-order-{order_id}')
        self.order_docker_compose_file = self.order_path(order_id, 'docker-compose.yml')
        self.__compose_limited = False
        self.__store_run = store_access.StoreRun(store_access.ORDER_RUN, state['bucket'], {})
        self.__enclave_up = True
        start = state['start']
        logger.info(f"Order {order_id}: its run goes on from its run file "
                    f"({'its start object names the task wallet ' + start['wallet'] if start else 'no start object read'}"
                    f", {'its' if state['call'] else 'no'} {order_run.CALL_OBJECT} read, "
                    f"{'its' if state['result'] else 'no'} result taken, {len(state['sends'])} send(s) asked, "
                    f"{state['restarts']} restart(s))")
        self.__run_enclaves(order_id, state['bucket'], deadline, placed_at + int(do_req.duration) * 3600,
                            order.do_req, compose, approved_at, state, self.__run_keep(order_id), image)
        return True

    def __start_stands(self, order_id, state, deadline):
        """Whether the state `state` of order `order_id`'s run file (None for
        none) names a start that sessionOf holds (__start_recorded). False
        where the file names none, and where the chain holds it not and the
        wallet's queue has no send of it that a block may still take: none,
        one that ended, or one waiting, which is taken out of the queue
        (order_run.take_off_nonces, by which one out at the order's capped
        fee fields is taken off its nonce once the base fee stands above
        them). While the queue holds it out or mined its end is waited for,
        said once: the queue and sessionOf are read again every block time,
        with the tick made beside what runs long (__tick_meanwhile), until
        `deadline` (time.monotonic(); utils.DeadlinePassed)."""
        start = None if state is None else state['start']
        if start is None:
            return False
        key, said = order_run.START_KEY.format(order=order_id), False
        while True:
            # The queue is read before the chain: a send mined between the
            # two reads is found by the second.
            order_run.take_off_nonces(self.__sender, [key])
            status = self.__sender.status(key)
            if self.__start_recorded(order_id, start):
                return True
            if status is None or status.state not in sends.HELD:
                return False
            left = time_left(deadline, "the wait for the end of its start's send")
            if not said:
                self.logger.info(f"Order {order_id}: the start its run file names is not recorded and its send {key} "
                                 f"is {status.state}: its end is waited for within the order's start time-out, and no "
                                 f"enclave is started for the order before it")
                said = True
            self.__tick_meanwhile()
            time.sleep(min(left, max(1, int(self.__network_config.block_time))))

    def __start_recorded(self, order_id, start):
        """Whether sessionOf holds the start `start` of order `order_id`'s run
        file, read at the newest header until it answers (__read_until), past
        the order's start deadline too: its task wallet that of `start` and
        its startedAt not 0."""
        session = self.__read_until(lambda: self.__pox_client.view(
            'sessionOf', int(order_id), block=self.__pox_client.header().number), f"Order {order_id}: its session")
        return int(session.startedAt) != 0 and str(session.taskWallet).lower() == start['wallet']

    def __call_in_bucket(self, order_id, bucket):
        """Whether the bucket `bucket` of order `order_id` holds its
        transaction.call, one above order_run.CALL_BOUND bytes being one not
        there: its size, asked until the object store answers
        (SwiftStreamService.object_size, __read_until)."""
        size = self.__read_until(lambda: self.swift_stream_service.object_size(bucket, order_run.CALL_OBJECT),
                                 f"Order {order_id}: its bucket")
        return size is not None and size <= order_run.CALL_BOUND

    def __file_window_limit(self, approved_at):
        """limitSeconds of the members' window of the files of an order
        approved at `approved_at`: of the parameter set in force then, where
        none is the figure of the network's chain (order_run.unset_limit)."""
        params = self.__matching.params(approved_at) if self.__matching is not None else None
        return order_run.unset_limit(self.__network_config.chain_id) if params is None else int(params.limitSeconds)

    def __open_file_window(self, run):
        """The members' window of the files of the order whose run `run`
        ended, as the run's file names it (order_run.Run._files_window): its
        output rows' objects as the run counted them (the
        running count of order_rows.Service, from each row's block) and,
        where its result is posted naming a file, result.txt after them at
        the time the PoX records the result (order_run.files_window, the
        registry's validatorCount()). Kubo's collection is held off
        (utils.CollectionHold), the pins of result.txt and of the rows'
        objects not recorded at the run's end (order_rows.Service.unpinned,
        each object's file kept in the order's folder until its pin is
        recorded) tried on and the validators' IPFS nodes looked at every
        order_run.PEERS_SECONDS until it is over (__file_windows_upkeep), by
        the next process where this one ends before (take_up_file_windows).
        Nothing is held where neither names a file."""
        state = run.state
        if state.get(order_run.WINDOW_MEMBER) is None:
            if run.end.kind == order_run.POSTED:
                self.logger.info(f"Order {run.order_id}: its result (task code {state['result']['code']}) names no "
                                 f"file; nothing is held for it")
            return
        window = file_window(state, None if order_run.posted_file(state) is None else run.result_pin,
                             [] if run.rows is None else list(run.rows.unpinned),
                             counted=run.rows is None or run.rows.counted, result_read=run.result_read)
        self.__file_windows.append(window)
        self.__file_window_end(window)
        self.__last_ipfs_peer_sync_at = 0

    def __bind_file_windows(self):
        """The open windows of the files of the network's orders
        (file_windows_of), those an earlier handle of the process opened and
        those the process's start took up among them, which this handle looks
        after from here on (__file_windows_upkeep); on a replication-only
        handle, which runs no order, a list of its own that stays empty."""
        return [] if self.__replication_only else file_windows_of(self.__network)

    def __file_window_end(self, window, validators=None):
        """The end of `window` once the running count holds every output row
        of the order (__rows_counted) and the registry's validatorCount() is
        read (`validators` where the caller read it; 0 where the network
        names no registry; the count the rows' running count was made with
        where it was), and half of it, the end written with that count into
        the order's run file (__keep_window); logged with the result's task
        code, or the rows' files alone. A window that counts no file is over
        at once."""
        if window.end is not None or not self.__rows_counted(window):
            return
        rows = window.state['rows'] or {}
        files = [(window.at, window.size)] if window.cid is not None else []
        named = bool(files) or rows.get('done') is not None
        count = validators if rows.get('validators') is None else rows['validators']
        if count is None and named:
            count = self.__validator_count()
            if count is None:
                return
        window.end = order_run.files_window(files, count, window.limit, done=rows.get('done')) if named else window.at
        window.half = window.at + (window.end - window.at) / 2
        self.__keep_window(window)
        if not named:
            self.logger.info(f"Order {window.order}: its output rows name no file; nothing is held for it")
            return
        until = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(window.end))
        if window.cid is None:
            self.logger.info(f"Order {window.order}: the members may refund the order for the files of its output "
                             f"rows until {until}, and Kubo's collection is held and the validators' IPFS nodes "
                             f"looked at every {order_run.PEERS_SECONDS} s until then")
            return
        self.logger.info(f"Order {window.order}: its result (task code {window.code}) is posted; the members may "
                         f"refund the order for its file ({window.size} bytes, {window.cid}) until {until}, and Kubo's "
                         f"collection is held and the validators' IPFS nodes looked at every "
                         f"{order_run.PEERS_SECONDS} s until then")

    def __keep_window(self, window):
        """Writes the run file of the order of `window` with the window's
        end, None while it is not read; a write that fails is logged."""
        window.state[order_run.WINDOW_MEMBER]['end'] = window.end
        try:
            self.__run_keep(window.order)(order_run.run_text(window.state))
        except OSError as e:
            self.logger.warning(f"Order {window.order}: the end of the members' window of its files was not written "
                                f"into its run file ({e}); a start of the agent before it counts it again")

    def __window_goes_on(self, window):
        """Whether `window`, its end reached, goes on: the registry's
        validatorCount() is read once more, since a file's time grows with
        it and the members count an order's files with the one at the block
        they judge the order at. Where it is above the one the rows' files
        were counted with, the rows are counted anew with it from position 0
        (order_rows.RowsCount, at this look and the next ones), the window
        with no end until they are; the end of a result's file alone is
        counted anew at once. A read that gives no answer leaves the window
        open to the next look."""
        rows = window.state['rows'] or {}
        counted = rows.get('done') is not None
        if not counted and window.cid is None:
            return False
        validators = self.__validator_count()
        if validators is None:
            return True
        if counted:
            if validators <= (rows['validators'] or 0):
                return False
            rows.update({order_rows.COUNTED_MEMBER: 0, 'done': None, 'validators': validators})
            window.counted, window.count = False, None
        elif order_run.files_window([(window.at, window.size)], validators, window.limit) <= window.end:
            return False
        self.logger.info(f"Order {window.order}: the network counts {validators} validators at the end of the members' "
                         f"window of its files, more than its files were counted with; the window is counted anew")
        window.end = window.half = None
        self.__keep_window(window)
        self.__file_window_end(window, validators)
        return window.end is None or time.time() < window.end

    def __rows_counted(self, window):
        """Whether the running count of the order of `window` holds every
        output row the chain holds of it: known from the run that opened it,
        else once sessionOf, read at the newest header, holds the session
        running no more and each of its rows is in the count
        (order_rows.RowsCount.take), the count kept in the window's state. A
        read of the chain that gives no answer is said once and made again at
        the next look; the store's reads end within WINDOW_STORE_SECONDS
        together (SwiftStreamService.within), one that ends so giving the
        count no answer."""
        if window.counted:
            return True
        state = window.state
        if window.count is None:
            if state['rows'] is None:
                state['rows'] = {'next': 0, 'done': None, 'validators': None}
            window.count = order_rows.RowsCount(window.order, state['rows'])
        try:
            head = self.__pox_client.header()
            session = self.__pox_client.view('sessionOf', window.order, block=head.number)
            with self.swift_stream_service.within(time.monotonic() + WINDOW_STORE_SECONDS):
                window.counted = int(session.status) not in order_rows.RUNNING_STATUSES and window.count.take(
                    session, head, self.__pox_client, self.__order_rows(window.order, state['bucket'], 0),
                    lambda name, bound: self.swift_stream_service.read_object(state['bucket'], name, bound))
        except pox_client.ReadEnd as e:
            if not window.unread:
                window.unread = True
                self.logger.warning(f"Order {window.order}: its output rows were not read for the end of the members' "
                                    f"window of its files ({e}); they are read again at the next look")
        return window.counted

    def __validator_count(self):
        """validatorCount() of the network's ValidatorRegistry, 0 where it
        names none; None where the read gives no answer."""
        net = (self.__network_config.name or "").upper()
        registry = (config.validator_registry_addresses.get(net) or "").strip()
        if not registry:
            return 0
        import cas_resolver
        try:
            contract = self.__w3.eth.contract(address=self.__w3.to_checksum_address(registry),
                                              abi=cas_resolver.VALIDATOR_REGISTRY_ABI)
            return int(contract.functions.validatorCount().call())
        except Exception as e:
            self.logger.warning(f"The validators' count was not read ({e}); it is read again at the next look")
            return None

    def __file_windows_upkeep(self, validators):
        """Each open window of an order's files (__open_file_window): its end
        read where it is not yet; past its end, unless the validators' count
        has grown (__window_goes_on), its collection hold given back and the
        window closed; before it, a result.txt this process has not
        looked for and whose pin is not recorded looked for
        (__window_result), the pin of result.txt and that of
        each row's object not recorded tried on (order_rows.FilePin), an
        object's file removed once its pin is recorded, and one line from
        half of it on where no validator's IPFS node of `validators` (their
        multiaddrs, None where not read) is connected."""
        pins = self.__pins()
        for window in list(self.__file_windows):
            self.__file_window_end(window)
            if window.end is not None and time.time() >= window.end and not self.__window_goes_on(window):
                window.hold.give()
                self.__file_windows.remove(window)
                self.logger.info(f"Order {window.order}: the members' window of its result's file is over")
                continue
            if window.pin is not None:
                if not window.result_read and not pins.pinned(window.cid):
                    self.__window_result(window)
                window.pin.ask(pins, time.monotonic())
            for pin in list(window.unpinned):
                if pin.ask(pins, time.monotonic()):
                    window.unpinned.remove(pin)
                    pin.remove_file()
            if window.said or window.half is None or time.time() < window.half or validators is None:
                continue
            peers = {found.group(1) for found in map(PEER_MULTIADDR.fullmatch, validators) if found}
            try:
                connected = self.storage.connected(peers)
            except Exception as e:
                self.logger.debug(f"Order {window.order}: the connected peers were not read ({e})")
                continue
            if not connected:
                window.said = True
                self.logger.warning(f"Order {window.order}: half of the members' window of its result's file has "
                                    f"passed and no validator's IPFS node is connected ({len(peers)} named)")

    def __window_result(self, window):
        """result.txt of the order of `window` in the order's folder, or read
        again from the order's bucket within its fileMaxBytes
        (order_run.result_file_again, __file_max_bytes) and within
        WINDOW_STORE_SECONDS, its line said once; a file of another size than
        the window counts is counted anew, and the window's end with it
        (__file_window_end). A chain or a store that gives no answer, one
        that gives none in those seconds among them, is asked again at the
        next look, said once."""
        path, bucket = window.pin.path, window.state['bucket']
        try:
            bound = self.__file_max_bytes(int(self.__pox_client.view('orderApprovedAt', int(window.order),
                                                                     block=self.__pox_client.header().number)))
            with self.swift_stream_service.within(time.monotonic() + WINDOW_STORE_SECONDS):
                said = order_run.result_file_again(
                    window.order, lambda name, most, to: self.swift_stream_service.read_object(bucket, name, most, to),
                    path, window.cid, bound)
            size = os.path.getsize(path) if os.path.isfile(path) else window.size
        except (Exception, DeadlinePassed) as e:
            if not window.no_answer:
                window.no_answer = True
                self.logger.warning(f"Order {window.order}: its {order_run.RESULT_OBJECT} was not read again ({e}); "
                                    f"next look")
            return
        window.result_read = True
        if said is not None:
            self.logger.log(*said)
        if size != window.size:
            window.size = window.state[order_run.WINDOW_MEMBER]['size'] = size
            window.end = None
            self.__file_window_end(window)

    def __pins(self):
        """The agent's side of the pins of an order's files
        (order_rows.FilePin): `pin` Storage.pin_file_deferred, which pins in
        the background and announces the CID once pinned; `pinning` whether
        the attempts of an ask of the CID wait or run (Storage.pinning);
        `pinned` the pin cache's record of the CID."""
        return SimpleNamespace(
            pin=lambda path, name: self.storage.pin_file_deferred(path, name=name, attempts=order_rows.PIN_ATTEMPTS,
                                                                  delay=order_rows.PIN_RETRY_SECONDS),
            pinning=lambda cid: self.storage.pinning(cid),
            pinned=lambda cid: self.storage.cache.contains(cid))

    @staticmethod
    def __enclave_compose_env():
        """The environment of a docker-compose run on an order's or an
        integration test's compose, self.order_docker_compose_file
        (utils.enclave_compose_env): the variables of
        utils.ENCLAVE_COMPOSE_ENVIRONMENT the process sets, with which
        docker-compose finds the daemon and its own files."""
        return enclave_compose_env()

    def __enclave_compose(self, *args):
        """The docker-compose command `args` on the compose
        self.order_docker_compose_file in the project ENCLAVE_COMPOSE_PROJECT.
        The file names no project (compose_form.compose_file_text writes no
        top-level `name`), and docker-compose labels each
        container of the project with its name (COMPOSE_PROJECT_LABEL).
        Where the file is a memory
        probe's (__compose_limited) and the node's docker-compose is Compose
        v1 (utils.compose_v1 of _compose_up's version), `--compatibility`
        comes first, under which Compose v1 takes the file's
        deploy.resources.limits.memory as the container's memory limit;
        Compose v2 takes it as the file states it."""
        compatibility = ['--compatibility'] if self.__compose_limited and compose_v1(_compose_up.version) else []
        return ['docker-compose', *compatibility, '-p', ENCLAVE_COMPOSE_PROJECT, '-f', self.order_docker_compose_file,
                *args]

    def __enclave_environment_down(self):
        """Removes the enclave containers __start_enclave_environment brought
        up, unless they are removed already: every container and network
        that carries the label of the project ENCLAVE_COMPOSE_PROJECT
        (remove_enclave_environment). No `down` is run: a `down` waits out the
        containers whose process takes no SIGTERM, and the removal by label
        leaves nothing of an `up` that was ended.
        Run at the end of an order's run, after an integration test and when
        a start fails: a container left running holds EPC memory and CPU
        until the next order removes it.
        The removal's listings and removals are read back
        (remove_enclave_environment): the environment is marked down only
        where the read-back answers that nothing of it stands; otherwise what
        stands, or the listing that did not answer, is logged and the
        environment stays marked up, so the next end removes it again, and
        the next order's start removes it before that order's bucket is
        prepared.
        Whatever the read-back says, every user of the object store and
        every file of one are removed after it (store_access.sweep); a
        removal that fails is logged in one line and raises nothing, since
        the next start makes it again before it makes a user
        (store_access.make_users)."""
        if not self.__enclave_up:
            return
        self.logger.debug('Cleaning up SecureLock and TrustedZone containers.')
        standing = remove_enclave_environment(self.logger)
        if standing is None:
            self.__enclave_up = False
        else:
            self.logger.warning(f"The enclave environment was not removed: {standing}")
        try:
            store_access.sweep(self.logger)
        except (Exception, DeadlinePassed) as error:
            self.logger.warning(f"The object store's users were not removed with the enclave environment "
                                f"({store_access.shown(error)}); the next start removes them before it makes any")

    def __order_start_deadline(self, begun):
        """The time.monotonic() value by which an environment's start counted
        from `begun` ends: `begun` plus ORDER_START_SECONDS, the start
        time-out a PoX 2.0 order carries where no parameter set is in force.
        An integration test and the memory probe count it from the end of
        their fetches (__run_integration_test, __run_probe)."""
        return begun + ORDER_START_SECONDS

    def __order_deadline(self, order_id):
        """(deadline, approved_at, timeout) of order `order_id`: its approval
        (orderApprovedAt) plus the start time-out frozen on it
        (orderDeclared's startTimeoutSeconds), both read at the newest header
        (pox_client.PoxClient) until each answers and neither is 0, the
        network's block time between two reads; `deadline` is that time
        counted by the newest header's time and carried on by the node's
        clock (time.monotonic()). It bounds every step up to the enclaves'
        start."""
        said = None
        while True:
            try:
                head = self.__pox_client.header()
                approved = int(self.__pox_client.view('orderApprovedAt', int(order_id), block=head.number))
                timeout = int(self.__pox_client.view('orderDeclared', int(order_id),
                                                     block=head.number).startTimeoutSeconds)
                if approved and timeout:
                    return time.monotonic() + approved + timeout - int(head.timestamp), approved, timeout
                why = "its approval or its start time-out reads 0"
            except pox_client.ReadEnd as e:
                why = str(e)
            if said is None:
                self.logger.warning(f"Order {order_id}: its start deadline is not read ({why}); it is read again")
                said = why
            time.sleep(max(1, int(self.__network_config.block_time)))

    def __file_max_bytes(self, approved_at):
        """fileMaxBytes of the parameter set in force at `approved_at`
        (MatchingNode.params), ORDER_DATA_MAX_BYTES where none is in force."""
        params = self.__matching.params(approved_at) if self.__matching is not None else None
        return ORDER_DATA_MAX_BYTES if params is None else int(params.fileMaxBytes)

    def __message_max_bytes(self, approved_at):
        """messageMaxBytes of the parameter set in force at `approved_at`
        (MatchingNode.params), SESSION_MESSAGE_MAX_BYTES where none is in
        force."""
        params = self.__matching.params(approved_at) if self.__matching is not None else None
        return SESSION_MESSAGE_MAX_BYTES if params is None else int(params.messageMaxBytes)

    def __order_rows(self, order_id, bucket_name, approved_at):
        """The agent's side of the service of order `order_id`'s rows
        (order_run.Run's `rows`, order_rows.Files): the node's own Kubo's
        stated size and bytes of a file (Storage.stated_size,
        Storage.own_file), the bucket `bucket_name`'s objects
        (SwiftStreamService.object_size, object_names, upload_file,
        delete_file), the
        order's folder, messageMaxBytes and fileMaxBytes of the parameter
        set in force at `approved_at` (__message_max_bytes,
        __file_max_bytes), a daemon thread for each fetch; the pins of the
        rows' objects (__pins) and the files of the spool of pending pins
        (Storage.spooled_files); the registry's validatorCount()
        (__validator_count)."""
        store = self.swift_stream_service
        pins = self.__pins()

        def spawn(target, name):
            threading.Thread(target=target, name=name, daemon=True).start()
        return SimpleNamespace(
            stat=lambda cid: self.storage.stated_size(cid),
            fetch=lambda cid, path, max_bytes, stop: self.storage.own_file(cid, path, max_bytes, stop),
            has=lambda name: store.object_size(bucket_name, name),
            names=lambda prefix, limit: store.object_names(bucket_name, prefix, limit),
            put=lambda name, path: store.upload_file(bucket_name, name, path),
            remove=lambda name: store.delete_file(bucket_name, name),
            folder=self.order_path(order_id), message_max=self.__message_max_bytes(approved_at),
            file_max=self.__file_max_bytes(approved_at), spawn=spawn, pin=pins.pin, pinning=pins.pinning,
            pinned=pins.pinned, spooled=lambda: self.storage.spooled_files(), validators=self.__validator_count)

    @staticmethod
    def __image_limits():
        """{object: utils.FetchLimit} of the gets of a request's image, each
        bound counted on the bytes a get writes: the compose
        compose_form.COMPOSE_MAX_BYTES and one (the form's size rule refuses
        a longer one), the image tree ORDER_TREE_MAX_BYTES, which also bounds
        the size its root states (FetchLimit `stated`: Kubo's files/stat of
        the root, read before the tree's first get)."""
        return {
            'compose': FetchLimit(compose_form.COMPOSE_MAX_BYTES + 1, f"its compose (metadata1 field 3) holds more "
                                                                      f"than {compose_form.COMPOSE_MAX_BYTES + 1} bytes"),
            'tree': FetchLimit(ORDER_TREE_MAX_BYTES, f"its image tree (metadata1 field 1) holds more than "
                                                     f"{ORDER_TREE_MAX_BYTES} bytes", stated=True),
        }

    @staticmethod
    def __challenge_limit():
        """The utils.FetchLimit of a challenge, a request's before the node
        places and an order's: CHALLENGE_MAX_BYTES and one
        (utils.order_challenge refuses a longer one by its own text)."""
        return FetchLimit(CHALLENGE_MAX_BYTES + 1, f"its challenge (metadata1 field 4) holds more than "
                                                   f"{CHALLENGE_MAX_BYTES + 1} bytes")

    def __file_limits(self, file_max):
        """{object: utils.FetchLimit} of an order's files, each its own: the
        challenge's (__challenge_limit), the code and the input `file_max`
        each (__file_max_bytes)."""
        return {
            'challenge': self.__challenge_limit(),
            'code': FetchLimit(file_max, f"its code (metadata2 field 1) holds more than {file_max} bytes"),
            'input': FetchLimit(file_max, f"its input (metadata3 field 1) holds more than {file_max} bytes"),
        }

    @staticmethod
    def __integration_limits():
        """{object: utils.FetchLimit} of an integration test's gets: the
        registered compose compose_form.COMPOSE_MAX_BYTES and one, the
        registered image tree ORDER_TREE_MAX_BYTES."""
        return {
            'compose': FetchLimit(compose_form.COMPOSE_MAX_BYTES + 1, f"its registered compose holds more than "
                                                                      f"{compose_form.COMPOSE_MAX_BYTES + 1} bytes"),
            'tree': FetchLimit(ORDER_TREE_MAX_BYTES, f"its registered image tree holds more than "
                                                     f"{ORDER_TREE_MAX_BYTES} bytes"),
        }

    @staticmethod
    def __within(deadline, limit):
        """The seconds a docker command of an environment's start runs: its
        own `limit`, or what is left before `deadline` (time.monotonic())
        where that is less. Raises EnclaveFailed when nothing is left."""
        left = deadline - time.monotonic()
        if left <= 0:
            raise EnclaveFailed(START_DEADLINE_PASSED, DEADLINE_FAILURE)
        return min(limit, left)

    def __start_enclave_environment(self, enclave_image_hash, compose, deadline, trustedzones=None, prepare=None):
        """Starts the enclave environment of the order whose compose the
        agent wrote as self.order_docker_compose_file from the values
        `compose` (compose_form.ComposeValues; of an order
        compose_form.order_values, of the integration test and the memory
        probe those of their tree's own compose), by `deadline`
        (time.monotonic(), the order's or the test's start deadline,
        __order_start_deadline).

        The docker and docker-compose commands of the start run for at most
        their own bound (DOCKER_INSPECT_SECONDS, DOCKER_CHANGE_SECONDS,
        ENCLAVE_UP_SECONDS) and at most what is left before `deadline`
        (__within; a pull from the tree's registry has the deadline alone),
        but for these, which keep their own bound alone: the inspects (15 s
        each) and the tag (120 s) of the registry image (held_registry_image),
        the tags of the kept images (__keep_pulled, 120 s each), the reads of
        the images' IDs (__ids_held), the drop of earlier images and the
        registry's removal (DOCKER_CHANGE_SECONDS); a command still running
        at its bound has its process group ended
        (utils.run_ended_at) and fails the start. Where the start fails,
        the deadline passed among it, every container and network that
        carries the project's label is removed (remove_enclave_environment)
        and the registry container with it (__pull_enclave_images), and
        EnclaveFailed is raised: the run ends as one whose environment did
        not start.

        First the containers named ENVIRONMENT_CONTAINER_NAMES
        (etny-securelock, etny-trustedzone, las and REGISTRY_CONTAINER) are
        removed, with their anonymous volumes; then every container and network that carries the label of
        the project ENCLAVE_COMPOSE_PROJECT, and what stands is read back
        (remove_enclave_environment): where any of it stands, or a listing
        does not answer, the start fails before any image is pulled. All of
        it happens on the reuse path too. The order's run made the same
        removal before its bucket was prepared (__run_order).

        The images taken from the tree are those of the compose's services
        (compose_form.IMAGE_REFERENCES), each under localhost:5000, of an
        order those of its enclaves alone: no `las` of a request's tree is
        pulled, recorded or started. They run
        on the images docker holds for the image tree `enclave_image_hash`
        when the tree's entry of the record (utils.enclave_image_ids) gives
        an image ID for every reference, docker holds each of them, asked by
        ID, and each reference is tagged from its ID
        (__enclave_images_reused): nothing is pulled and no registry runs.
        Otherwise the tree's directory is made one this agent extracted
        (__fetch_image_tree), a docker registry serving it read-only on
        localhost:5000 is run, each reference is pulled with `docker pull`,
        the ID docker holds under it read straight after its pull, and the
        registry is removed before any container of the compose starts
        (__pull_enclave_images). No docker name is read to choose the image a
        reference runs. Each reference follows `--` in every docker pull,
        docker image inspect and docker tag. The registry runs from the image ID of
        REGISTRY_IMAGE that the agent keeps (held_registry_image), which it
        makes sure docker holds before it takes a request.

        Once the references are pulled, with their IDs read, or tagged from
        their IDs, and before the compose is up, the tree is recorded as run
        last with the IDs read for it (utils.record_enclave_image_tree), so a
        compose that does not come up leaves no holder tag or ID outside the
        record. Docker keeps the images of the
        config.enclave_image_trees_kept trees run most recently; the trees
        beyond those leave the record with their IDs, and of what docker
        holds for them the agent removes the names it wrote and an image only
        where no name holds it, nothing another network's folder keeps and
        never its own images; no image is pruned (__drop_enclave_images).

        An order whose compose has a las runs the LAS of the first
        trustedzone of `trustedzones`
        (names, the order's own first, then those with its platform
        requirement; utils.candidate_las_names) whose tested LAS ID docker
        holds, asked by ID (__tested_las; the ID kept with its tree by
        __run_integration_test and __tested_las_kept): the compose's
        LAS reference is tagged from that ID before the first `up`, and the
        start fails where that ends without one at its second try
        (__tag_tested_las). An integration test and a memory probe, whose
        `trustedzones` is None, run the LAS of the tree they start, a tree of
        the image registry's trustedzone table. Every las service starts as the agent's template
        starts it (compose_form.LAS_ENTRYPOINT and LAS_COMMAND, the LAS bound
        to IPv4). The LAS is in no enclave's measurement.

        Before the first `up` of a try each enclave that uses the object
        store is given a user of its own there and the file its container
        reads it from, every earlier user and file removed first, and what
        the run's preparation put into its bucket is read back
        (__make_store_users). A start that ends with that step failed and
        not made since holds back every order until a try between orders
        makes them (record_store_users, __users_hold_back).

        The compose's services other than the securelock are started first;
        the securelock once the trustedzone's enclave is created or after
        config.enclave_start_stagger_seconds (utils.await_enclave_runtime),
        so the two enclaves are not created through the EPC at the same time.
        Every docker-compose run on the compose names the project
        ENCLAVE_COMPOSE_PROJECT (__enclave_compose) and takes the environment
        of __enclave_compose_env; `up` runs with `--pull never --no-build`,
        or, where the node's docker-compose takes no `--pull never`, once
        docker holds every image the services name (__enclave_up_run), so it
        pulls no image and builds none. Raises EnclaveFailed when the tree is
        not fetched, the registry, a pull or the compose fails, with the
        failing command's error, or the deadline passes.

        An order's start hands `prepare`, which prepares its bucket and
        answers None or why it did not (build_prerequisites_v3), and is tried
        a second time by `deadline`: a trustedzone is started once for an
        order's bucket. Where the registry container did not start or gave no
        answer, the store's users were not made, or the first services' `up`
        exited other than 0 or was ended
        at its bound, everything started is removed and the bucket prepared
        again (__prepare_again) before the second try, which starts the
        services other than the securelock first whatever
        config.enclave_start_stagger_seconds is; where the first services
        stand and the securelock's `up` failed, its container alone is
        removed and its `up` run again. A second failure of the registry, of
        the store's users or of the first services fails the start; one of
        the securelock, or a
        deadline that passes once the first services stand, does not: the
        text of that failure is returned, and the order runs without its
        securelock. None is returned where every service is up; the image
        tree of a run whose securelock is among them is kept off no more for
        an earlier one that did not start
        (placement.Images.securelock_started). An
        integration test's and a memory probe's start has one try, each
        failure of it raised.

        An integration test or a memory probe that takes the task slot
        itself gives way to an order of the node that appeared (__give_way)
        before the removals, once the images are in place and before each
        `up`: GaveWay is raised, the environment removed as for
        EnclaveFailed."""
        self.__users_unmade = None
        try:
            unstarted = self.__start_environment_steps(enclave_image_hash, compose, deadline, trustedzones, prepare)
        except (EnclaveFailed, GaveWay):
            self.__enclave_up = True
            self.__enclave_environment_down()
            if self.__users_unmade is not None:
                record_store_users(self.logger, self.__users_unmade)
            raise
        if unstarted is None and ENCLAVE_SECURELOCK in compose.services:
            placement.images_of(self.__network, self.logger).securelock_started(enclave_image_hash)
        return unstarted

    def __start_environment_steps(self, enclave_image_hash, compose, deadline, trustedzones, prepare):
        """The steps of __start_enclave_environment, in its order, and its
        answer."""
        try:
            apart = self.__start_first_services(enclave_image_hash, compose, deadline, trustedzones)
        except EnclaveFailed as failed:
            if prepare is None or failed.kind not in (REGISTRY_FAILURE, UP_FAILURE, STORE_USERS_FAILURE):
                raise
            self.__prepare_again(failed, prepare)
            apart = self.__start_first_services(enclave_image_hash, compose, deadline, trustedzones, apart=True)
        if not apart:
            return None
        try:
            try:
                self.__start_securelock(deadline)
            except EnclaveFailed as failed:
                if prepare is None or failed.kind != UP_FAILURE:
                    raise
                self.logger.warning(f"{failed}; its container alone is removed and started once more")
                run_subprocess_status(['docker', 'rm', '-f', '-v', ENCLAVE_SECURELOCK],
                                      self.__within(deadline, DOCKER_CHANGE_SECONDS), self.logger)
                self.__enclave_up_run([ENCLAVE_SECURELOCK], deadline, SECURELOCK_NOT_STARTED, recreate=True)
        except EnclaveFailed as failed:
            if prepare is None:
                raise
            return str(failed)
        return None

    def __prepare_again(self, failed, prepare):
        """What stands between the two tries of an order's start: everything
        the first, which ended with `failed`, started is removed, and the
        order's bucket prepared again (`prepare`), so that nothing a
        trustedzone of the first try stored is in it. Raises `failed` where
        the removal does not read back that nothing stands, and EnclaveFailed
        where the bucket is not prepared or the deadline passes in it."""
        self.__enclave_up = True
        self.__enclave_environment_down()
        if self.__enclave_up:
            raise failed
        self.logger.warning(f"The enclave environment did not start ({failed}); it is removed, the order's bucket is "
                            f"prepared again and it is started once more")
        try:
            unprepared = prepare()
        except DeadlinePassed:
            raise EnclaveFailed(START_DEADLINE_PASSED, DEADLINE_FAILURE) from None
        if unprepared is not None:
            raise EnclaveFailed(unprepared)

    def __start_securelock(self, deadline):
        """The securelock's `up`, once the trustedzone's enclave is created or
        config.enclave_start_stagger_seconds have passed
        (utils.await_enclave_runtime), at once where that is 0."""
        if config.enclave_start_stagger_seconds > 0:
            up, waited = await_enclave_runtime(ENCLAVE_TRUSTEDZONE,
                                               self.__within(deadline, config.enclave_start_stagger_seconds))
            self.logger.info(f"Trustedzone enclave {'created' if up else 'not seen created'} after {waited:.0f} s; "
                             f"starting the securelock")
        self.__give_way()
        self.__enclave_up_run([ENCLAVE_SECURELOCK], deadline, SECURELOCK_NOT_STARTED)

    def __start_first_services(self, enclave_image_hash, compose, deadline, trustedzones, apart=False):
        """The steps of an environment's start up to the first `up`: the
        removal of an earlier environment, the images, an order's tested LAS,
        the object store's users of its enclaves (__make_store_users), and
        `up` of the compose's services, the securelock left out where it is
        started apart, after them: where
        config.enclave_start_stagger_seconds is above 0 or `apart`, and the
        compose holds both enclaves. Whether the securelock is still to be
        started (__start_securelock)."""
        logger = self.logger
        base_path = str(self.cache_config.base_path)
        self.__give_way()
        try:
            standing = remove_enclave_environment(logger, ENVIRONMENT_CONTAINER_NAMES, deadline)
        except DeadlinePassed:
            raise EnclaveFailed(START_DEADLINE_PASSED, DEADLINE_FAILURE) from None
        if standing is not None:
            raise EnclaveFailed(f"the containers of an earlier environment were not removed ({standing})")
        os.chdir(base_path)
        images = (self.__tree_references(compose.services) if trustedzones is None
                  else self.__order_references(compose.services))
        pulled = {}
        if self.__enclave_images_reused(images, enclave_image_ids(base_path, enclave_image_hash), deadline):
            logger.info(f'Enclave images of {enclave_image_hash} are loaded; the compose runs on them')
        else:
            pulled = self.__pull_enclave_images(images, enclave_image_hash, deadline)
        self.__drop_enclave_images(
            record_enclave_image_tree(base_path, enclave_image_hash, config.enclave_image_trees_kept, pulled))
        self.__give_way()
        # Docker is asked again for the tested LASes at the next read of the
        # reasons to take no order (__without_tested_las).
        self.__tested_las_ask_at = 0.0
        if trustedzones is not None and compose_form.LAS in compose.services:
            self.__tag_tested_las(trustedzones, deadline)
        self.__enclave_up = True
        self.__make_store_users(deadline)
        services = list(compose.services)
        apart = ((apart or config.enclave_start_stagger_seconds > 0)
                 and ENCLAVE_SECURELOCK in services and ENCLAVE_TRUSTEDZONE in services)
        first = [service for service in services if service != ENCLAVE_SECURELOCK] if apart else services
        self.__enclave_up_run(first, deadline, 'the enclave containers did not start')
        return apart

    def __make_store_users(self, deadline):
        """Gives each enclave of the run that uses the object store its user
        there and the file its container reads it from
        (store_access.make_users of the run's kind and bucket, __store_run),
        then reads back what the run's preparation put into its bucket, each
        object held to the bytes put (SwiftStreamService.object_size), every
        call by `deadline`. Raises EnclaveFailed: with STORE_USERS_FAILURE
        where any step fails, its detail said in one line and kept
        (__users_unmade), and with DEADLINE_FAILURE, which earns no second
        try, where the deadline has passed. The detail is kept for that one
        too where a step failed up to it, as where the store did not take the
        requests of the read-back (swift_stream_service.StoreNotReached); a
        deadline that passes while the store answers keeps none."""
        run, store = self.__store_run, self.swift_stream_service

        def unmade(why):
            self.__users_unmade = why
            self.logger.warning(f"The object store's users of the {run.kind}'s enclaves were not made: {why}")
        try:
            store_access.make_users(self.logger, run.kind, run.bucket, deadline)
            with store.within(deadline):
                for name, put in run.staged.items():
                    held = store.object_size(run.bucket, name)
                    if held != put:
                        raise store_access.AccessFailed(
                            f"{name} of the run's bucket holds {'nothing' if held is None else f'{held} bytes'}, not "
                            f"the {put} bytes put")
        except DeadlinePassed as passed:
            if isinstance(passed.__cause__, StoreNotReached):
                unmade("the read-back of what the run's bucket holds was ended at the deadline")
            raise EnclaveFailed(START_DEADLINE_PASSED, DEADLINE_FAILURE) from None
        except Exception as error:
            unmade(store_access.shown(error))
            if time.monotonic() >= deadline:
                raise EnclaveFailed(START_DEADLINE_PASSED, DEADLINE_FAILURE) from None
            raise EnclaveFailed(STORE_USERS_NOT_MADE, STORE_USERS_FAILURE) from None
        self.__users_unmade = None

    @staticmethod
    def __tree_references(services):
        """The references (compose_form.IMAGE_REFERENCES) an integration
        test and a memory probe take from the image tree they start: of
        each of `services`, the las among them."""
        return [compose_form.IMAGE_REFERENCES[name] for name in services]

    @staticmethod
    def __order_references(services):
        """The references (compose_form.IMAGE_REFERENCES) an order takes from
        its request's image tree: of its enclaves among `services` alone.
        Its las runs on a tested LAS (__tag_tested_las)."""
        return [compose_form.IMAGE_REFERENCES[name] for name in services if name != compose_form.LAS]

    def __tag_tested_las(self, trustedzones, deadline):
        """Tags the LAS reference of an order's compose from the tested LAS
        docker holds of the first of `trustedzones` (__tested_las), tried a
        second time TESTED_LAS_AGAIN_SECONDS later, within `deadline`, where
        docker holds none, gives no answer or refuses the tag. Nothing of the
        order is started by then. Raises EnclaveFailed with the reason at the
        second failure."""
        las = compose_form.IMAGE_REFERENCES[compose_form.LAS]
        for last in (False, True):
            try:
                tested = self.__tested_las(trustedzones)
            except OSError as e:
                why = str(e)
            else:
                if tested is None:
                    why = f"docker holds no tested LAS of {', '.join(trustedzones)}"
                else:
                    code, _ = run_subprocess_status(['docker', 'tag', '--', tested[1], las],
                                                    self.__within(deadline, DOCKER_CHANGE_SECONDS), self.logger)
                    if code == 0:
                        self.logger.info(f"The LAS of {tested[0]}'s tested tree runs this order's enclaves "
                                         f"({tested[1]})")
                        return
                    why = f"the tested LAS of {tested[0]} ({tested[1]}) was not tagged {las}"
            if last:
                raise EnclaveFailed(f"the order runs on no tested LAS - {why}".replace(':', ' '))
            self.logger.warning(f"The order's LAS: {why}; it is tried once more in {TESTED_LAS_AGAIN_SECONDS} s")
            time.sleep(self.__within(deadline, TESTED_LAS_AGAIN_SECONDS))

    def __enclave_up_run(self, services, deadline, step, recreate=False):
        """`docker-compose up -d` of the services `services` (names of the
        form, which none begins with `-`) of the agent's compose, with the
        options the node's docker-compose takes (_compose_up, read at the
        process's start), and where `recreate` with --force-recreate and
        --no-deps, so that the services alone are made anew from the file,
        for at most ENCLAVE_UP_SECONDS and what is left
        before `deadline`. Where that docker-compose takes no `--pull never`,
        `up` runs only once `docker image inspect` of each service's image
        reference (compose_form.IMAGE_REFERENCES) exits 0, each within
        DOCKER_INSPECT_SECONDS and `deadline`, so that `up` pulls nothing.
        Raises EnclaveFailed naming `step` and docker's error where `up`
        exits other than 0 or is ended at its bound (UP_FAILURE); naming the
        reference where its inspect exits other than 0 (docker holds no
        image under it) or gives no exit code (ended at its bound or not
        run); and with the deadline's text (__within) where `deadline` has
        passed before an inspect."""
        compose_up = _compose_up
        if not compose_up.pulls_never:
            for service in services:
                reference = compose_form.IMAGE_REFERENCES[service]
                bound = self.__within(deadline, DOCKER_INSPECT_SECONDS)
                code, _ = run_subprocess_bounded(['docker', 'image', 'inspect', '--format', '{{.Id}}', '--', reference],
                                                 bound)
                if code is None:
                    raise EnclaveFailed(f"{step} - docker's inspect of {reference} gave no answer within "
                                        f"{bound:.0f} s (ended at its bound or not run)".replace(':', ' '))
                if code != 0:
                    raise EnclaveFailed(f"{step} - docker holds no image {reference} and docker-compose "
                                        f"{compose_up.version or '(version not read)'} takes no --pull never"
                                        .replace(':', ' '))
        timeout = self.__within(deadline, ENCLAVE_UP_SECONDS)
        anew = ('--force-recreate', '--no-deps') if recreate else ()
        code, output = run_subprocess_status(self.__enclave_compose('up', '-d', *compose_up.options, *anew, *services),
                                             timeout, self.logger, env=self.__enclave_compose_env())
        if code is None:
            raise EnclaveFailed(environment_failure(step, f"docker-compose up was ended after {timeout:.0f} s"),
                                UP_FAILURE)
        if code != 0:
            raise EnclaveFailed(environment_failure(step, output), UP_FAILURE)

    def __enclave_images_reused(self, images, ids, deadline):
        """Whether the compose's images `images` (its distinct references,
        <repository>:<tag>) run on images docker holds, with no pull: `ids`
        ({reference: image ID}, the tree's entry of the record,
        utils.enclave_image_ids) gives an ID for every reference, docker holds
        an image under each of those IDs, asked by ID (__ids_held), and
        `docker tag -- <ID> <reference>` exits 0 for every reference, in
        order, each within `deadline`. No name is read. False for no
        references."""
        if not all(image in ids for image in images) or not self.__ids_held([ids[image] for image in images]):
            return False
        for image in images:
            code, _ = run_subprocess_status(['docker', 'tag', '--', ids[image], image],
                                            self.__within(deadline, DOCKER_CHANGE_SECONDS), self.logger)
            if code != 0:
                self.logger.info(f"The image {ids[image]} was not tagged {image}; the enclave images are pulled")
                return False
        return True

    def __fetch_image_tree(self, enclave_image_hash, attempts, delay, deadline=None, limit=None):
        """Fetches the image tree `enclave_image_hash`, a directory
        (utils.DIRECTORY_KIND), into its directory under this network's base
        path with Storage.download_many (`attempts` tries `delay` seconds
        apart, ended by `deadline` and bounded in bytes by `limit` as
        download_many states; utils.DeadlinePassed and utils.BoundReached
        are raised on) and names it in the agent's file of the trees whose
        directories it extracted (utils.record_extracted_image_tree) once the
        download returned. A directory of the tree that the file names is
        reused (Storage.download sets its mtime) while the cache names the
        CID, and otherwise replaced only by a complete extraction
        (utils.unpack_archive), the tree staying named through the
        replacement: its directory is at every moment absent, the earlier
        extraction or the new one. A tree the file names whose directory is
        absent is fetched and renamed in. A directory the file does not name
        is removed first (utils.remove_tree), so the download extracts the
        tree again: the agent serves no directory it did not extract. False
        for any exception of that removal or of the fetch, when the fetch
        fails and when the file is not written; a refusal of the tree's
        content (utils.ArchiveRefused, logged by Storage) is raised on.
        unpack_archive writes the answer and the tree into one staging
        directory and syncs every file, so the disk holds the answer and the
        tree, and the earlier tree too while one is replaced. Kubo is asked
        its plain `get` alone (Storage._download_from_local_ipfs).

        `enclave_image_hash` is a string of a request or the image
        registry's (the integration test's latest image): one that is no CID
        in canonical text (utils.canonical_cid) returns False before the
        file system is read or written. What this function and the download
        it calls may remove are entries directly under the network's base
        path: the entry `enclave_image_hash` itself (renamed to
        `enclave_image_hash`.<8 random characters>.removing and removed by
        utils.remove_tree, or replaced by a complete extraction and so
        renamed and removed), and the download's staging directory
        `enclave_image_hash`.<8 random characters>.unpacking."""
        if not canonical_cid(enclave_image_hash):
            self.logger.warning("The image tree to fetch is no CID in canonical text; nothing is fetched or removed")
            return False
        base_path = str(self.cache_config.base_path)
        path = os.path.join(base_path, enclave_image_hash)
        try:
            extracted = enclave_image_hash in extracted_image_trees(base_path)
            if not extracted and os.path.lexists(path):
                self.logger.info(f"The image tree {enclave_image_hash} was not extracted by this agent; it is "
                                 f"removed and fetched again")
                if os.path.isdir(path) and not os.path.islink(path):
                    remove_tree(path)
                else:
                    os.remove(path)
            if not self.storage.download_many([enclave_image_hash], kind=DIRECTORY_KIND, attempts=attempts,
                                              delay=delay, deadline=deadline, limit=limit):
                return False
            record_extracted_image_tree(base_path, enclave_image_hash)
        except ArchiveRefused:
            raise
        except Exception as e:
            self.logger.warning(f"The image tree {enclave_image_hash} was not fetched ({e!r})")
            return False
        return True

    def __pull_enclave_images(self, images, enclave_image_hash, deadline, bounded=False, asks=None):
        """Runs a docker registry serving the image tree `enclave_image_hash`
        on localhost:5000 and, once it answers `GET /v2/` there with status
        200 (registry_answers), pulls the compose's images `images` (its
        distinct references) from it, `docker pull -- <reference>` for each
        in order, reading the ID docker holds under each straight after its
        pull (__image_id_read). A pull that exits other than 0 is logged and
        run a second time ENCLAVE_PULL_RETRY_SECONDS later, within
        `deadline`; one ended at its time limit is not. The tree's directory
        is one this agent extracted, fetched here too (__fetch_image_tree),
        which reuses a tree the agent holds. The registry
        container REGISTRY_CONTAINER runs the registry image from its ID
        (held_registry_image; none held fails the start as a registry that
        does not start) with the tree mounted read-only and no restart
        policy, and is removed once the
        references are pulled and their IDs read, and on every way out of
        the pulls: no container of the compose starts while it exists. A
        `docker run` whose start fails leaves its container created, which
        that removal takes too. Each image
        whose ID was read is then tagged utils.tree_image_tag by its ID. Returns
        {reference: image ID, None when none was read}
        (utils.record_enclave_image_tree). Raises EnclaveFailed when the tree
        is not fetched or the node refuses its content, the registry does not
        start or does not answer (REGISTRY_FAILURE), or a pull fails twice
        (PULL_REFUSED where the registry answers `GET /v2/` once more after
        the second, within REGISTRY_ASK_SECONDS, REGISTRY_FAILURE where it
        does not) or is ended (PULL_ENDED), with the
        failing command's error (a pull's second);
        the references pulled before such a failure are tagged and recorded
        with the IDs read for them first (__keep_pulled and
        utils.record_enclave_image_tree), so a tree whose environment did not
        start leaves the record as any other does. The tree's fetch ends by
        `deadline` and writes at most the bound __image_limits gives the
        tree; one ended at the deadline fails the start as the
        deadline does, one that reached its bound with that bound's text.
        The registry image's pull (held_registry_image) runs for at most
        REGISTRY_PULL_SECONDS and what is left before `deadline`, `docker
        run` of the registry for at most DOCKER_CHANGE_SECONDS, the wait for
        its answer for at most REGISTRY_ANSWER_SECONDS (no answer by then:
        "the docker registry did not start", where the deadline ended the
        wait the deadline's text), each pull for what is left before
        `deadline` (__within), the removal of the registry container for
        DOCKER_CHANGE_SECONDS whatever the deadline. Where `bounded` (the
        pull before a placement, __placement_pull) the tags and the drop of
        earlier images end by `deadline` too. `asks()` (__give_way where
        None) is asked before each pull and, every
        ENCLAVE_CONTAINER_POLL_SECONDS, while the tree's fetch or a pull
        runs (__waiting): the GaveWay it raises ends what runs and is raised
        from here, the registry container removed and the references pulled
        before it recorded as at a failure. The registry image's pull, which
        every order needs whose images docker does not hold by their IDs
        (__enclave_images_reused), makes the tick alone meanwhile
        (__tick_meanwhile): nothing gives way in it."""
        logger = self.logger
        last = deadline if bounded else math.inf
        asks = self.__give_way if asks is None else asks
        try:
            with self.__waiting(asks):
                fetched = self.__fetch_image_tree(enclave_image_hash, attempts=5, delay=3, deadline=deadline,
                                                  limit=self.__image_limits()['tree'])
        except BoundReached as reached:
            raise EnclaveFailed(str(reached)) from None
        except ArchiveRefused:
            raise EnclaveFailed("the node refuses the content of the image tree") from None
        except DeadlinePassed:
            raise EnclaveFailed(START_DEADLINE_PASSED, DEADLINE_FAILURE) from None
        if not fetched:
            raise EnclaveFailed(environment_failure('the image tree was not fetched', ''))
        registry_tree = f'{self.cache_config.base_path}/{enclave_image_hash}'
        logger.debug(f'Running the docker registry on {registry_tree}')
        pulled = {}
        try:
            with self.__waiting(self.__tick_meanwhile):
                registry_image_id = held_registry_image(self.__within(deadline, REGISTRY_PULL_SECONDS))
            if registry_image_id is None:
                raise EnclaveFailed(environment_failure('the docker registry did not start',
                                                        'docker holds no registry image'))
            code, output = run_subprocess_status([
                'docker', 'run', '-d', '-p', '5000:5000', '--name', REGISTRY_CONTAINER,
                '-v', f'{registry_tree}:/var/lib/registry:ro', registry_image_id
            ], self.__within(deadline, DOCKER_CHANGE_SECONDS), logger)
            if code != 0:
                raise EnclaveFailed(environment_failure('the docker registry did not start',
                                                        output if code is not None else 'docker run was ended'),
                                    REGISTRY_FAILURE)
            # localhost:5000 is the registry the compose's references name.
            waited = self.__within(deadline, REGISTRY_ANSWER_SECONDS)
            begun = time.monotonic()
            if not registry_answers('localhost', 5000, waited):
                if waited < REGISTRY_ANSWER_SECONDS:
                    raise EnclaveFailed(START_DEADLINE_PASSED, DEADLINE_FAILURE)
                raise EnclaveFailed(environment_failure(
                    'the docker registry did not start',
                    f"it did not answer GET /v2/ within {REGISTRY_ANSWER_SECONDS} s"), REGISTRY_FAILURE)
            logger.info(f'Pulling the enclave images of {enclave_image_hash} from the registry, which answered '
                        f'{time.monotonic() - begun:.2f} s after its start')
            for image in images:
                asks()
                timeout = self.__within(deadline, math.inf)
                with self.__waiting(asks):
                    code, output = run_subprocess_status(['docker', 'pull', '--', image], timeout, logger)
                if code is not None and code != 0:
                    logger.warning(f"The pull of {image} exited {code} "
                                   f"({environment_failure('docker pull', output)}); it is run once more in "
                                   f"{ENCLAVE_PULL_RETRY_SECONDS} s")
                    time.sleep(min(ENCLAVE_PULL_RETRY_SECONDS, max(0.0, deadline - time.monotonic())))
                    timeout = self.__within(deadline, math.inf)
                    with self.__waiting(asks):
                        code, output = run_subprocess_status(['docker', 'pull', '--', image], timeout, logger)
                if code != 0:
                    kind = PULL_ENDED
                    if code is not None:
                        answered = registry_answers('localhost', 5000, REGISTRY_ASK_SECONDS)
                        kind = PULL_REFUSED if answered else REGISTRY_FAILURE
                    raise EnclaveFailed(environment_failure(
                        'the enclave images were not pulled',
                        output if code is not None else f"docker pull was ended after {timeout:.0f} s"), kind)
                pulled[image] = self.__image_id_read(image)[1]
        except (EnclaveFailed, GaveWay):
            if pulled:
                self.__keep_pulled(enclave_image_hash, pulled, last)
                self.__drop_enclave_images(record_enclave_image_tree(
                    str(self.cache_config.base_path), enclave_image_hash, config.enclave_image_trees_kept, pulled),
                    last)
            raise
        finally:
            run_subprocess_status(['docker', 'rm', '-f', '-v', REGISTRY_CONTAINER], DOCKER_CHANGE_SECONDS, logger)
        self.__keep_pulled(enclave_image_hash, pulled, last)
        # The registry container's removal is read back before any container
        # of the compose starts: a listing that does not answer, or one that
        # lists it, fails the start, the pulled references recorded first.
        code, output = run_subprocess_bounded(['docker', 'ps', '-aq', '--filter', f'name=^/?{REGISTRY_CONTAINER}$'],
                                              self.__within(deadline, DOCKER_INSPECT_SECONDS))
        if code != 0 or listed_ids(output):
            self.__drop_enclave_images(record_enclave_image_tree(
                str(self.cache_config.base_path), enclave_image_hash, config.enclave_image_trees_kept, pulled), last)
            raise EnclaveFailed(environment_failure('the docker registry was not removed',
                                                    'docker did not answer its listing' if code != 0
                                                    else 'docker still lists it'))
        return pulled

    def __keep_pulled(self, enclave_image_hash, pulled, deadline=math.inf):
        """Tags each image of `pulled` ({reference: image ID or None}, the
        references pulled for the tree `enclave_image_hash`) whose ID was
        read utils.tree_image_tag by its ID, no tag begun past `deadline`
        (time.monotonic()): the record holds the ID, and the next drop gives
        the name (__drop_enclave_images); a reference whose ID was not
        read is logged."""
        for image, pulled_id in pulled.items():
            if time.monotonic() >= deadline:
                return
            if pulled_id is None:
                self.logger.warning(f"The image ID of {image} was not read after its pull; the next order of "
                                    f"{enclave_image_hash} pulls it again")
            else:
                run_subprocess_status(['docker', 'tag', '--', pulled_id, tree_image_tag(image, enclave_image_hash)],
                                      min(DOCKER_CHANGE_SECONDS, deadline - time.monotonic()), self.logger)

    def __tested_las(self, trustedzones):
        """(name, image ID) of the first trustedzone of `trustedzones` whose
        tested LAS ID (__tested_las_file, whatever tree it names) docker
        holds, asked by ID (__ids_held); None when there is none. The
        integration test of a candidate whose kept ID docker does not hold is
        made due (__test_las_again), as __load_passed_integration_tests makes
        due a pass whose tested LAS is not kept; where docker holds no
        candidate's and that made no test of this network due (a pass whose
        LAS ID was not read keeps none), the passed test of the first
        candidate that has one is. Raises OSError where docker held none of
        the candidates' and gave no answer for one. No name is read."""
        unanswered, due = None, False
        for name in trustedzones:
            tested = self.__tested_las_file(name)
            if tested is None:
                continue
            held = self.__ids_held([tested[1]])
            if held:
                return name, tested[1]
            if held is None:
                unanswered = unanswered or name
                continue
            self.__test_las_again(name, f"The tested LAS of {name} ({tested[1]}) is not held by docker")
            due = due or name in self.__integration_images
        if unanswered is not None:
            raise OSError(f"docker gave no answer for the tested LAS of {unanswered}")
        tests = [name for name in trustedzones
                 if name in self.__integration_images and name in integration_test_passed]
        if tests and not due:
            self.__test_las_again(tests[0], f"No tested LAS of {tests[0]} is kept")
        return None

    def __test_las_again(self, name, why):
        """Makes the passed integration test of trustedzone `name` due again,
        the pass and its record standing (integration_test_remeasure), and
        logs `why`. Nothing where it is due already, and nothing under
        SKIP_INTEGRATION_TEST, which runs no test."""
        if not config.skip_integration_test and name not in integration_test_remeasure:
            self.logger.info(f"{why}; its integration test runs again")
            integration_test_remeasure.add(name)
            integration_test_retry[name] = (0, 0.0)

    def __without_tested_las(self):
        """The first trustedzone name the node runs (__runnable_trustedzones)
        for which docker holds no tested LAS (__tested_las_held), None for
        none: no order of it that has a las can be started
        (__tag_tested_las). An `-unsafe` name asks docker nothing: its
        certified builds run no LAS. The answer is kept and docker asked
        again once the names changed, once an environment was started
        (__start_first_services) or a tested LAS was kept
        (__keep_tested_las), and TESTED_LAS_ASK_SECONDS after it was last
        asked. Where docker gives no answer the one that stood stands, and
        the look counts (_tested_las_unanswered, the process's) where the
        last that counted is TESTED_LAS_ASK_SECONDS old; the
        TESTED_LAS_UNANSWERED_LOOKS-th in turn is said at WARNING, and from it
        on that is a reason to take no order (__tested_las_silent), to the
        first look docker answers. With no name to ask for docker is asked
        nothing and the count stays."""
        names = sorted(name for name in self.__runnable_trustedzones()
                       if not name.endswith(UNSAFE_TRUSTEDZONE_SUFFIX))
        asked, lacking = self.__tested_las_answer
        now = time.monotonic()
        if names != asked or now >= self.__tested_las_ask_at:
            self.__tested_las_ask_at = now + TESTED_LAS_ASK_SECONDS
            try:
                lacking = next((name for name in names if not self.__tested_las_held(name)), None)
                if names:
                    _tested_las_unanswered.pop(self.__network, None)
            except OSError as e:
                self.logger.debug(f"The tested LASes were not looked up ({e})")
                looks, at = _tested_las_unanswered.get(self.__network, (0, -math.inf))
                if now >= at + TESTED_LAS_ASK_SECONDS:
                    _tested_las_unanswered[self.__network] = (looks + 1, now)
                    if looks + 1 == TESTED_LAS_UNANSWERED_LOOKS:
                        self.logger.warning(f"Docker gave no answer to {TESTED_LAS_UNANSWERED_LOOKS} looks in turn, "
                                            f"each {TESTED_LAS_ASK_SECONDS} s or more after the one before, for the "
                                            f"tested LASes of the trustedzones this node runs: until it answers one, "
                                            f"that is a reason the node takes no order")
            self.__tested_las_answer = (names, lacking)
        return lacking

    def __tested_las_silent(self):
        """Whether docker gave no answer to TESTED_LAS_UNANSWERED_LOOKS looks
        in turn for the tested LASes of the names the node ran at the last
        one (__without_tested_las); False where it ran none that has a
        las."""
        looks, _ = _tested_las_unanswered.get(self.__network, (0, None))
        return looks >= TESTED_LAS_UNANSWERED_LOOKS and bool(self.__tested_las_answer[0])

    def __tested_las_held(self, name):
        """Whether an order of trustedzone `name` finds its LAS: docker holds
        the tested LAS of one of its candidates (utils.candidate_las_names,
        __tested_las), or the first of them whose LAS file
        (cache_config.tested_las_filepath) is read was tested with a tree
        that runs none (utils.las_of_tested_tree). Raises OSError where
        docker gave no answer."""
        names = candidate_las_names(name, self.__trustedzones, dict(integration_test_passed))
        for candidate in names:
            try:
                runs = las_of_tested_tree(self.cache_config.tested_las_filepath(candidate)) is not None
            except OSError:
                continue
            if not runs:
                return True
            break
        return self.__tested_las(names) is not None

    def __tested_las_file(self, trustedzone):
        """(tested tree, image ID) of trustedzone `trustedzone`'s tested LAS,
        kept in cache_config.tested_las_id_filepath by __keep_tested_las: the
        tree that passed its integration test and the ID of that tree's LAS
        image. None when the file is missing or cannot be read as JSON, or
        is not an object whose `tree` is a non-empty string and whose `id` is
        an image ID (utils.image_id)."""
        try:
            with open(self.cache_config.tested_las_id_filepath(trustedzone), encoding='utf-8') as fh:
                kept = json.load(fh)
        except (OSError, ValueError):
            return None
        if not isinstance(kept, dict):
            return None
        tree, las_id = kept.get('tree'), kept.get('id')
        if not isinstance(tree, str) or not tree or not isinstance(las_id, str) or image_id(las_id) != las_id:
            return None
        return tree, las_id

    def __keep_tested_las(self, trustedzone, tree, las, las_id):
        """Keeps `las_id`, the image ID of the LAS image `las` of trustedzone
        `trustedzone`'s tested tree `tree`, as its tested LAS: writes
        {"tree": `tree`, "id": `las_id`} to cache_config.tested_las_id_filepath
        beside it and over it (utils.write_beside) and tags the image
        utils.passed_las_tag by its ID. Raises
        OSError when the file is not written, the earlier one left whole."""
        write_beside(self.cache_config.tested_las_id_filepath(trustedzone), json.dumps({'tree': tree, 'id': las_id}))
        self.__tested_las_ask_at = 0.0
        run_subprocess_status(['docker', 'tag', '--', las_id, passed_las_tag(las, trustedzone)], DOCKER_CHANGE_SECONDS,
                              self.logger)

    def __tested_las_kept(self, trustedzone, tree):
        """Whether the LAS of trustedzone `trustedzone`'s tested tree `tree`
        is kept for orders: its LAS file is saved
        (cache_config.tested_las_filepath) and either the tree runs no LAS
        (utils.las_of_tested_tree), or the tested LAS file
        (__tested_las_file) names `tree` with an ID docker holds, or the
        tree's entry of the record (utils.enclave_image_ids) gives the LAS
        reference an ID docker holds, which is then kept as the tested LAS
        of `tree` (__keep_tested_las). A file that names another tree is not
        taken. Docker is asked by ID; no name is read. None where docker
        gives no answer for one of the two. False otherwise, and
        when a file is not read or the ID's file is not written."""
        path = self.cache_config.tested_las_filepath(trustedzone)
        if not os.path.exists(path):
            return False
        try:
            las = las_of_tested_tree(path)
        except OSError as e:
            self.logger.warning(f"Integration test of {trustedzone}: its tested LAS file is not read ({e})")
            return False
        if las is None:
            return True
        tested = self.__tested_las_file(trustedzone)
        las_id = enclave_image_ids(str(self.cache_config.base_path), tree).get(las)
        held = self.__ids_held([tested[1]] if tested is not None and tested[0] == tree else [])
        if held is not False:
            return held
        held = self.__ids_held([] if las_id is None else [las_id])
        if not held:
            return held
        try:
            self.__keep_tested_las(trustedzone, tree, las, las_id)
        except OSError as e:
            self.logger.warning(f"Integration test of {trustedzone}: its tested LAS ID is not kept ({e})")
            return False
        return True

    @staticmethod
    def __ids_held(ids):
        """Whether docker holds an image under every image ID of `ids`
        (utils.IMAGE_ID), asked with `docker image inspect <ID>...` within
        DOCKER_INSPECT_SECONDS. False for no IDs. Where the command exits
        non-zero docker is asked for its daemon's version, which exits 0 only
        where the daemon answers, within the same bound, and the inspect is
        made once more, whose exit decides: False where it is non-zero. None
        where the daemon does not answer, and where an inspect does not end
        in time or cannot be run. Docker refuses `sha256` as a repository
        name, so an argument of the
        form sha256:<64 hex> names no image name and is looked up as an image
        ID alone; for an ID docker does not hold the inspect exits 1 and
        prints no other image's ID, and with several arguments it exits 1
        when any of them is not held, the held ones printed."""
        if not ids:
            return False
        inspect = ['docker', 'image', 'inspect', *ids]
        code, _ = run_subprocess_bounded(inspect, DOCKER_INSPECT_SECONDS)
        if code:
            answers, _ = run_subprocess_bounded(['docker', 'version', '--format', '{{.Server.Version}}'],
                                                DOCKER_INSPECT_SECONDS)
            code = run_subprocess_bounded(inspect, DOCKER_INSPECT_SECONDS)[0] if answers == 0 else None
        return None if code is None else code == 0

    def __network_folders(self):
        """This network's folder, its base path, then the folder of every
        other network the agent defines (config.available_networks): the
        directories node/<network> beside it, whether or not one exists."""
        base_path = os.path.abspath(str(self.cache_config.base_path))
        parent = os.path.dirname(base_path)
        return [base_path] + [os.path.join(parent, name) for name in config.available_networks()
                              if os.path.join(parent, name) != base_path]

    def __remove_image(self, name, seconds=DOCKER_CHANGE_SECONDS):
        """`docker rmi -- <name>`, `name` an image name or ID, for at most
        `seconds`. Docker's refusal, and an end at that bound,
        are logged and are no failure. Whether it was removed."""
        code, output = run_subprocess_status(['docker', 'rmi', '--', name], seconds, self.logger)
        if code != 0:
            self.logger.info(f"Docker did not remove {name} ({environment_failure('docker rmi', output)})")
        return code == 0

    @staticmethod
    def __image_id_read(name, seconds=DOCKER_INSPECT_SECONDS):
        """(answered, image ID): the ID docker holds under the name or ID
        `name`, read with `docker image inspect --format {{.Id}} -- <name>`
        within `seconds`. `answered` is False where the command
        did not end in time or was not started, and the ID None then and
        where docker answers anything but exactly one image ID (an image it
        does not hold included). The agent reads it straight after a
        reference was pulled from the tree's registry (__pull_enclave_images)
        to record it, and in __drop_enclave_images to compare it with the ID
        a dropped entry recorded, which decides only whether the name is
        removed."""
        code, output = run_subprocess_bounded(['docker', 'image', 'inspect', '--format', '{{.Id}}', '--', name],
                                              seconds)
        return code is not None, image_id(output) if code == 0 else None

    @staticmethod
    def __image_has_no_name(image, seconds=DOCKER_INSPECT_SECONDS):
        """Whether docker holds the image ID `image` under no name: `docker
        image inspect --format '{{len .RepoTags}} {{len .RepoDigests}}' --
        <ID>` answers 0 and 0 within `seconds`. False when it
        answers anything else or exits non-zero (an image docker does not
        hold included)."""
        code, output = run_subprocess_bounded(['docker', 'image', 'inspect', '--format',
                                               '{{len .RepoTags}} {{len .RepoDigests}}', '--', image],
                                              seconds)
        return code == 0 and output.split() == ['0', '0']

    def __drop_enclave_images(self, dropped, deadline=math.inf):
        """Gives the images the agent keeps their holder names again, and
        removes what docker holds for the image trees whose entries left this
        network's record, `dropped` ([(tree, {reference: image ID})],
        utils.record_enclave_image_tree) with those an earlier drop could not
        finish (utils.ENCLAVE_IMAGES_LEAVING): only names the agent wrote,
        and an image only when no name holds it. Run at every environment's
        start, with or without a dropped tree.

        Docker is one for every network of the node and a record is one
        network's. Every network folder (__network_folders) is read first,
        this one's and the others' (utils.network_keeps, read-only): the
        trees their records keep, the image IDs of those entries and their
        tested LASes are kept. A folder that exists and cannot be read as
        the agent writes it keeps what it names, which is not known: nothing
        is removed, the warning names the folder's file and its error, and
        the leaving entries are kept for the next drop.

        First every (reference, image ID) of a kept entry is given its holder
        name again by its ID (`docker tag -- <ID> utils.tree_image_tag`),
        every tested LAS its holder name (utils.passed_las_tag) and the
        registry image REGISTRY_HOLDER. Then, for each leaving tree that no
        folder keeps: its holder names, the docker names that end in
        `:<tree>`, are removed by name; each of its entry's references that
        is one of compose_form.IMAGE_REFERENCES, names the agent pulls under
        localhost:5000, and still names the entry's ID (__image_id_read) is
        removed by name, unless a kept entry or a tested LAS names that ID;
        and `docker rmi -- <ID>` is issued only for an
        ID of the entry that nothing kept names and that has no name at that
        moment (__image_has_no_name), and only where the reads of the
        registry image's ID and of the object store's (OBJECT_STORE_IMAGE)
        answered. Every removal follows `--`, runs for at most
        DOCKER_CHANGE_SECONDS, and its exit code is read (__remove_image).
        Never an argument of any removal: the registry image's ID
        (registry_image) and REGISTRY_HOLDER, REGISTRY_IMAGE,
        OBJECT_STORE_IMAGE and the ID it names. No image is pruned. A leaving
        entry with an ID docker still holds afterwards, not kept, or whose
        holding did not answer, is written back to ENCLAVE_IMAGES_LEAVING
        (at most ENCLAVE_IMAGES_LEAVING_MAX entries, the newest), so the next
        drop tries it again.

        Each of its commands runs for at most its own bound, DOCKER_CHANGE_SECONDS a tag
        and a removal, DOCKER_INSPECT_SECONDS a listing and a read. It ends at
        the first tag of a kept name ended at its bound and where the listing
        does not answer; a removal ended at its bound is logged and a read so
        ended is no answer, and the drop goes on. A drop runs at most the sum
        of the bounds of the commands it issues: a tag for each kept name
        (each reference of the entries every network folder keeps, each
        tested LAS, the registry image), at most two reads of an image ID and
        one listing, and for the leaving entries (the newest
        ENCLAVE_IMAGES_LEAVING_MAX of the file and the trees this start
        dropped) a removal for each holder name, a read, at most a removal
        and a read again for each reference, and a read and at most a removal
        for each ID. Within an order's start, its next command bounded by
        the deadline (__within) ends the start where the deadline passed
        meanwhile. In a pull before a placement (__placement_pull) each
        command runs for what is left before `deadline` (time.monotonic())
        too and none is begun past it: what the drop has not done is written
        back for the next one.

        On docker 29.9.2 (containerd image store) `docker rmi` takes `--`;
        `docker rmi -- <ID>` deletes an image that has one name,
        and refuses, exit 1, an image with two or more names (in one
        repository or in two) and one a stopped container uses; removing an
        image's names one by one deletes it at its last name."""
        logger = self.logger
        base_path = str(self.cache_config.base_path)
        leaving_file = os.path.join(base_path, ENCLAVE_IMAGES_LEAVING)
        leaving = dict(enclave_image_record(base_path, ENCLAVE_IMAGES_LEAVING))
        held_over = bool(leaving)
        for tree, ids in dropped:
            leaving[tree] = {**leaving.get(tree, {}), **ids}

        def within(limit):
            return min(limit, deadline - time.monotonic())

        def over():
            return time.monotonic() >= deadline
        if over():
            if leaving:
                self.__keep_leaving(leaving_file, list(leaving.items()))
            return
        try:
            keeps = [network_keeps(folder) for folder in self.__network_folders()]
        except (OSError, ValueError) as e:
            if leaving:
                self.__keep_leaving(leaving_file, list(leaving.items()))
                logger.warning(f"Enclave images of {', '.join(leaving)} left the record; none is removed in this "
                               f"drop: a network folder cannot be read ({e})")
            return
        entries = [entry for kept_entries, _ in keeps for entry in kept_entries]
        tested = [las for _, kept_tested in keeps for las in kept_tested]
        registry_answered, registry_id = (True, registry_image['id']) if registry_image['id'] else \
            self.__image_id_read(REGISTRY_IMAGE, within(DOCKER_INSPECT_SECONDS))
        store_answered, store_id = self.__image_id_read(OBJECT_STORE_IMAGE, within(DOCKER_INSPECT_SECONDS))
        kept_names = ([(kept_id, tree_image_tag(reference, tree)) for tree, ids in entries
                       for reference, kept_id in ids.items()]
                      + [(las_id, passed_las_tag(las, trustedzone)) for trustedzone, _, las_id, las in tested
                         if las is not None]
                      + ([(registry_id, REGISTRY_HOLDER)] if registry_id is not None else []))
        for kept_id, holder in kept_names:
            limit = within(DOCKER_CHANGE_SECONDS)
            if limit <= 0 or run_subprocess_status(['docker', 'tag', '--', kept_id, holder], limit, logger)[0] is None:
                if leaving:
                    self.__keep_leaving(leaving_file, list(leaving.items()))
                logger.warning(f"docker tag of {holder} was ended after {max(0, limit):.0f} s; the rest of the "
                               f"drop is left for the next one")
                return
        kept_trees = {tree for tree, _ in entries}
        leaving = [(tree, ids) for tree, ids in leaving.items() if tree not in kept_trees]
        if not leaving:
            if held_over:
                self.__keep_leaving(leaving_file, [])
            return
        kept_ids = ({kept_id for _, ids in entries for kept_id in ids.values()}
                    | {las_id for _, _, las_id, _ in tested} | {registry_id, store_id}) - {None}
        protected = {REGISTRY_IMAGE, REGISTRY_HOLDER, OBJECT_STORE_IMAGE}
        code, output = run_subprocess_bounded(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}'],
                                              within(DOCKER_INSPECT_SECONDS))
        if code != 0:
            self.__keep_leaving(leaving_file, leaving)
            logger.warning(f"Enclave images of {', '.join(tree for tree, _ in leaving)} left the record; none is "
                           f"removed in this drop: docker did not list its images")
            return
        holders = [name for name in dict.fromkeys(output.split()) if name not in protected
                   and any(name.endswith(f':{tree}') for tree, _ in leaving)]
        for name in holders:
            if not over():
                self.__remove_image(name, within(DOCKER_CHANGE_SECONDS))
        references = set(compose_form.IMAGE_REFERENCES.values())
        for _, ids in leaving:
            for reference, dropped_id in ids.items():
                if (not over() and dropped_id not in kept_ids and reference in references
                        and self.__image_id_read(reference, within(DOCKER_INSPECT_SECONDS))[1] == dropped_id
                        and not over()):
                    self.__remove_image(reference, within(DOCKER_CHANGE_SECONDS))
        if registry_answered and store_answered:
            for dropped_id in dict.fromkeys(dropped_id for _, ids in leaving for dropped_id in ids.values()):
                if (not over() and dropped_id not in kept_ids
                        and self.__image_has_no_name(dropped_id, within(DOCKER_INSPECT_SECONDS)) and not over()):
                    self.__remove_image(dropped_id, within(DOCKER_CHANGE_SECONDS))
        remaining = []
        for tree, ids in leaving:
            held = {reference: dropped_id for reference, dropped_id in ids.items()
                    if dropped_id not in kept_ids and (over() or run_subprocess_bounded(
                        ['docker', 'image', 'inspect', dropped_id], within(DOCKER_INSPECT_SECONDS))[0] != 1)}
            if held:
                remaining.append((tree, held))
        self.__keep_leaving(leaving_file, remaining)
        logger.info(f"Enclave images of {', '.join(tree for tree, _ in leaving)} dropped"
                    f"{'' if not remaining else '; ' + str(len(remaining)) + ' of them left for the next drop'}; "
                    f"docker keeps those of the {config.enclave_image_trees_kept} trees run last")

    def __keep_leaving(self, leaving_file, leaving):
        """Writes `leaving` ([(tree, {reference: image ID})]), its newest
        ENCLAVE_IMAGES_LEAVING_MAX entries, as the file `leaving_file` beside
        and over the earlier one (utils.write_beside); a write that fails is
        logged."""
        try:
            write_beside(leaving_file, json.dumps([{'tree': tree, 'images': ids}
                                                   for tree, ids in leaving[-ENCLAVE_IMAGES_LEAVING_MAX:]]))
        except OSError as e:
            self.logger.warning(f"The enclave images left for the next drop are not written to {leaving_file} ({e})")

    def wait_for_enclave_v2(self, bucket_name, object_name, timeout=120):
        """Whether the object `object_name` of `bucket_name` is there within
        `timeout` seconds, looked for every second: the wait of an
        integration test and of the memory probe for their objects. True
        once a look saw it; False where the last look of the wait found it
        not there, None where the store gave that look no answer: an
        exception of SwiftStreamService.is_object_in_bucket, or the wait's
        end, with which a look ends too (SwiftStreamService.within). An enclave container that will not
        finish the task ends the wait (EnclaveFailed), the object looked for
        once more first, and None answered where the store gives that look no
        answer. Every ENCLAVE_CONTAINER_POLL_SECONDS, before the containers
        are looked at, a run that takes the task slot itself gives way to an
        order of the node that appeared (__give_way: GaveWay)."""
        logger = self.logger
        deadline = time.time() + timeout
        store, until = self.swift_stream_service, time.monotonic() + timeout

        def exists():
            try:
                with store.within(until):
                    return store.is_object_in_bucket(bucket_name, object_name)[0]
            except (Exception, DeadlinePassed) as e:
                logger.debug(f'{object_name} of {bucket_name} was not looked for ({e})')
                return None
        logger.info(f'Checking if object {object_name} exists in bucket {bucket_name} for {timeout} seconds')
        # The first container poll comes one interval after compose up, once
        # the containers have left 'created'.
        last_container_poll = time.time()
        seen = None
        while time.time() < deadline:
            seen = exists()
            if seen:
                logger.info('Enclave execution finished!')
                return True
            # An enclave container that will not finish the task ends the wait
            # (EnclaveFailed) instead of letting it run to the deadline. The
            # trustedzone exits once it has written the result, so the object
            # is looked for once more before its exit counts.
            if time.time() - last_container_poll >= ENCLAVE_CONTAINER_POLL_SECONDS:
                last_container_poll = time.time()
                self.__give_way()
                reason = self.__enclave_failure()
                if reason:
                    seen = exists()
                    if seen:
                        logger.info('Enclave execution finished!')
                        return True
                    logger.error(f'Enclave failed while waiting for {object_name} in {bucket_name}: {reason}')
                    if seen is None:
                        return None
                    raise EnclaveFailed(reason)
            time.sleep(1)
        logger.info('Enclave execution timed out')
        return seen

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

    def __bucket_object(self, bucket_name, name, max_bytes):
        """(True, the bytes) of the object `name` of `bucket_name` where
        SwiftStreamService.read_object reads it whole within `max_bytes`
        bytes (None where the network has none). (False, why) otherwise,
        `why` a text with no ':' that quotes nothing of the object:
        read_object's (not in the bucket, past the bound) or
        OBJECT_NOT_READ where it raises, as where the store did not answer,
        the exception logged at debug. utils.DeadlinePassed is raised
        on."""
        try:
            return self.swift_stream_service.read_object(bucket_name, name, max_bytes)
        except Exception as e:
            self.logger.debug(f"{name} of {bucket_name} was not read ({e})")
            return False, OBJECT_NOT_READ

    def __test_object(self, name, max_bytes, deadline=None):
        """__bucket_object of the object `name` of the integration bucket,
        read within TEST_STORE_SECONDS and, where given, `deadline`
        (time.monotonic(), the order's whose backstop runs the test;
        SwiftStreamService.within): a read its own bound ends answers
        OBJECT_NOT_READ, and utils.DeadlinePassed is raised where `deadline`
        has passed."""
        bound = time.monotonic() + TEST_STORE_SECONDS
        try:
            with self.swift_stream_service.within(bound if deadline is None else min(bound, deadline)):
                return self.__bucket_object(self.integration_bucket_name, name, max_bytes)
        except DeadlinePassed as passed:
            if deadline is not None and time.monotonic() >= deadline:
                raise
            self.logger.warning(f"{name} of {self.integration_bucket_name} was not read within {TEST_STORE_SECONDS} s "
                                f"({passed})")
            return False, OBJECT_NOT_READ

    def create_folder_v1(self, order_directory):
        if not os.path.exists(order_directory):
            os.makedirs(order_directory)

    def read_file(self, order_file, limit=CHALLENGE_MAX_BYTES + 1):
        """The first `limit` bytes of the file `order_file`, an order's
        challenge (CHALLENGE_MAX_BYTES + 1, enough for
        utils.order_challenge to tell a longer file) or its compose, read as
        bytes with nothing decoded or changed. None where os.lstat reads no
        regular file at the name (no entry, a directory, a link, any other
        kind). The file is opened with os.O_NOFOLLOW where os has it
        (POSIX), so that no link is followed; os has none on Windows, where
        the lstat alone decides. Any other OSError of the lstat, the open or
        the read is raised."""
        try:
            if not stat.S_ISREG(os.lstat(order_file).st_mode):
                return None
        except FileNotFoundError:
            return None
        nofollow = getattr(os, 'O_NOFOLLOW', 0)
        with open(order_file, "rb", opener=lambda path, flags: os.open(path, flags | nofollow)) as file:
            return file.read(limit)

    def __order_compose(self, compose_file, field="its compose (metadata1 field 3)"):
        """(compose_form.ComposeValues, None) of the compose stored as
        `compose_file`, read as bytes (read_file, at most
        compose_form.COMPOSE_MAX_BYTES + 1 of them, enough for the reader to
        tell a longer file) and held to the form
        (compose_form.compose_values); (None, why) otherwise, `why` naming
        the compose by `field` (an order's request field by default; an
        integration test, which has no request, names its registered
        compose) and the rule, with no ':': a name at which os.lstat reads no
        regular file, a read that raises an OSError, a compose outside the
        form."""
        try:
            stored = self.read_file(compose_file, compose_form.COMPOSE_MAX_BYTES + 1)
        except OSError as e:
            self.logger.warning(f"The compose {compose_file} is not read ({e})")
            return None, f"{field} is not read"
        if stored is None:
            return None, f"{field} is not a file"
        values, refusal = compose_form.compose_values(stored)
        if refusal is not None:
            self.logger.warning(f"The compose {compose_file} is not in the form: rule {refusal.rule}, line "
                                f"{refusal.line}")
            return None, compose_form.refusal_text(refusal, field)
        return values, None

    def build_prerequisites_v3(self, bucket_name, order_id, payload_file, input_file, compose, challenge,
                               deadline=None):
        """Prepares order `order_id`'s bucket `bucket_name` (the .env, the
        payload and the input) and writes its docker-compose.yml from
        `compose` (compose_form.ComposeValues;
        __write_order_compose). Returns None where every call of the object
        store answered Ok, in this order: the clean-up of the order's bucket
        and of the integration bucket (SwiftStreamService.delete_bucket: no
        bucket of the name exists, read back), the creation of the order's
        bucket (create_bucket: a bucket this call made), the upload of
        payload.etny, of input.txt and of
        the .env. Otherwise the text of the first call that did not
        (__object_store_step): nothing after it is asked of the store, and
        the order is not run. The store's calls and the compose's CAS
        resolution end by `deadline` (time.monotonic(), None for none;
        SwiftStreamService.within, __write_order_compose), and
        utils.DeadlinePassed is raised where it passes among them."""
        with self.swift_stream_service.within(deadline):
            return self.__prepare_order_bucket(bucket_name, order_id, payload_file, input_file, compose, challenge,
                                               deadline)

    def __prepare_order_bucket(self, bucket_name, order_id, payload_file, input_file, compose, challenge, deadline):
        """The steps of build_prerequisites_v3, in its order; the compose's
        CAS resolution (__write_order_compose) ends by `deadline` too."""
        logger = self.logger
        store = self.swift_stream_service

        self.order_folder = self.order_path(order_id, f'etny-order-{order_id}')
        self.create_folder_v1(self.order_folder)
        # The order's .env is written first: a value of it that holds a line
        # end or a NUL (utils.env_file_text) raises before the object store
        # is asked anything for the order. The first order after a new
        # capability record runs its probe plan forced (ETNY_PROBE_FIRST=1);
        # the flag is spent once the .env is uploaded, whatever the order's
        # end, and stands in the .env of the same order's second preparation
        # (__prepare_again).
        advertised = self.__advertised_record()
        forced = self.__probe_forced == order_id
        probe_first = forced or (bool(advertised) and self.__record_store.probe_first_pending(advertised[0]))
        env_content = self.get_enclave_env_dictionary(order_id, challenge, probe_first)
        self.generate_enclave_env_file(f'{self.order_folder}/.env', env_content)

        self.payload_file_name = "payload.etny"
        self.input_file_name = "input.txt"
        run = store_access.StoreRun(store_access.ORDER_RUN, bucket_name, {})
        if input_file is None:
            def upload_input():
                run.staged[self.input_file_name] = 0
                return store.put_file_content(bucket_name, self.input_file_name, "", io.BytesIO(b""))
        else:
            upload_input = lambda: self.__upload_staged(run, self.input_file_name, input_file)
        # The trustedzones read the integration bucket's .env before the
        # order's, so one left by an interrupted integration test would run
        # that test in place of this order.
        # The answers are recorded by bucket (__object_store_step,
        # record_bucket_preparation): the first step that does not answer Ok
        # holds back the orders of its bucket's trustedzone, every
        # trustedzone's for the integration bucket; one the deadline ends
        # holds back none where the store took its requests and the last had
        # waited less than STORE_REPAIR_SECONDS.
        steps = [("the clean-up of the order's bucket", bucket_name, STEP_CLEAN_UP,
                  lambda: store.delete_bucket(bucket_name)),
                 ("the clean-up of the integration bucket", INTEGRATION_BUCKET, STEP_CLEAN_UP,
                  lambda: store.delete_bucket(INTEGRATION_BUCKET)),
                 ("the creation of the order's bucket", bucket_name, STEP_CREATION,
                  lambda: store.create_bucket(bucket_name)),
                 ("the upload of payload.etny", bucket_name, STEP_UPLOAD,
                  lambda: self.__upload_staged(run, self.payload_file_name, payload_file)),
                 ("the upload of input.txt", bucket_name, STEP_UPLOAD, upload_input)]
        for step, bucket, kind, call in steps:
            failed = self.__object_store_step(order_id, step, bucket, kind, call)
            if failed is not None:
                return failed

        self.__write_order_compose(order_id, compose, run, deadline)

        failed = self.__object_store_step(order_id, "the upload of .env", bucket_name, STEP_UPLOAD,
                                          lambda: self.__upload_staged(run, ".env", f'{self.order_folder}/.env'))
        if failed is not None:
            return failed
        record_bucket_preparation(logger, INTEGRATION_BUCKET, None)
        record_bucket_preparation(logger, bucket_name, None)
        if probe_first and not forced:
            self.__probe_forced = order_id
            self.__record_store.consume_probe_first(advertised[0])
            logger.info(f"Order {order_id}: the first order after the capability record of {advertised[0]}; "
                        f"its probe plan is forced")
        return None

    def __upload_staged(self, run, name, path):
        """Uploads the file `path` as the object `name` of the bucket of
        `run` (store_access.StoreRun), its size kept among what is staged for
        the run, and answers as SwiftStreamService.upload_file."""
        run.staged[name] = os.path.getsize(path)
        return self.swift_stream_service.upload_file(run.bucket, name, path)

    def __object_store_step(self, order_id, step, bucket, kind, call):
        """None where `call`, a call of the object store that answers (ok,
        text), answers ok; otherwise `step` in the text an order's run ends
        with, which holds no ':', the store's answer, or the exception the call
        raised, logged with order `order_id`, and the bucket `bucket` held
        back for the step of `kind` (record_bucket_preparation). A deadline
        that ends the call (utils.DeadlinePassed) is raised again: where the
        store did not take the call's requests up to it
        (swift_stream_service.StoreNotReached) the bucket is held back as
        for an answer not Ok; where it took them and the last had waited
        less than STORE_REPAIR_SECONDS for its answer the deadline says
        nothing of the store and holds no bucket back; the log tells the two
        apart."""
        try:
            status, answer = call()
        except DeadlinePassed as passed:
            if isinstance(passed.__cause__, StoreNotReached):
                self.logger.error(f"Order {order_id}: the object store did not take the requests of {step} up to "
                                  f"the order's deadline ({passed.__cause__})")
                record_bucket_preparation(self.logger, bucket, f"{step} was ended at the deadline", kind)
            else:
                self.logger.error(f"Order {order_id}: {step} was ended at the order's deadline ({passed})")
            raise
        except Exception as e:
            status, answer = False, repr(e)
        if status:
            return None
        self.logger.error(f"Order {order_id}: {step} did not answer Ok ({answer})")
        record_bucket_preparation(self.logger, bucket, step, kind)
        return f"the object store did not prepare the order's bucket ({step} did not answer Ok)"

    @staticmethod
    def __names_cas(compose):
        """Whether the etny-trustedzone of `compose`
        (compose_form.ComposeValues) names SCONE_CAS_ADDR: a trustedzone
        provisioned by a CAS (an -unsafe trustedzone's names none)."""
        return any(name == 'SCONE_CAS_ADDR' for name, _ in compose.services[compose_form.TRUSTEDZONE].environment)

    def __write_order_compose(self, order_id, compose, run, deadline=None, resolve=None, probe_size=None):
        """Writes orders/<order id>/docker-compose.yml under the base path
        (self.order_docker_compose_file) for order `order_id` (or the
        integration test, or the memory probe of `probe_size` GiB, whose file
        holds EDMM off and the memory limit of the size, __compose_limited)
        from `compose` (compose_form.ComposeValues: an order's those of
        compose_form.order_values, a test's or a probe's those of its tree's
        own registered compose) by compose_form.compose_file_text:
        SCONE_QUEUES at this node's count (utils.scone_queues), and, where
        the trustedzone names a CAS (__names_cas), the SCONE_CAS_ADDR of each
        enclave that names one at the CAS resolved from the chain
        (`resolve()`, __resolve_cas_for_task by default); without a
        resolution, or with a resolved address outside the form's pattern
        of a CAS address, the compose's own address stands. For a
        trustedzone that names none (an -unsafe one) no CAS is contacted and
        none is resolved. Each service is given the device
        nodes the host holds as the file is written (utils.held_device_nodes
        over compose_form.DEVICE_NODES): the script the process's start runs
        (SGX_PROVISION_SCRIPT) or a later load of the driver may bring them.
        `run` (store_access.StoreRun, kept as __store_run) is what the run
        has of the object store: each enclave its kind gives a user holds
        the mount of that user's directory (store_access.KIND_MOUNTS).
        The resolution, its chain reads
        and its probes, takes what is left before `deadline`
        (time.monotonic(), None for none; utils.read_within): where it
        passes, utils.DeadlinePassed is raised and nothing is written."""
        cas_address = None
        resolved = (read_within(resolve or self.__resolve_cas_for_task, deadline, "the resolution of the task's CAS")
                    if self.__names_cas(compose) else None)
        if resolved is not None:
            address = str(resolved['scone_cas_addr'])
            if compose_form.CAS_ADDRESS.fullmatch(address):
                cas_address = address
                self.logger.info(f"Task CAS resolved from chain: {address} (validator {resolved['address']})")
            else:
                self.logger.warning(f"The CAS resolved from chain (validator {resolved['address']}) is no address of "
                                    f"the form; the compose's address stands")
        text = compose_form.compose_file_text(compose, scone_queues(self.__number_of_cpus),
                                              held_device_nodes(compose_form.DEVICE_NODES), cas_address, probe_size,
                                              store_access.KIND_MOUNTS[run.kind])
        self.order_docker_compose_file = self.order_path(order_id, 'docker-compose.yml')
        self.__store_run = run
        self.__compose_limited = probe_size is not None
        os.makedirs(os.path.dirname(self.order_docker_compose_file), exist_ok=True)
        with open(self.order_docker_compose_file, 'w', newline='\n') as fh:
            fh.write(text)

    def generate_enclave_env_file(self, env_file, env_dictionary):
        """Writes `env_dictionary` as the .env `env_file`
        (utils.env_file_text): one line key=value and a line feed for each
        entry. A value that holds a line end or a NUL raises ValueError
        before the file is opened."""
        text = env_file_text(env_dictionary)
        with open(env_file, 'w', newline='\n') as f:
            f.write(text)

    def get_enclave_env_dictionary(self, order_id, challenge, probe_first):
        """The order's .env (utils.order_env), ETNY_NODE_ADDRESS this node's
        wallet."""
        return order_env(order_id, challenge, self.__address, probe_first)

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
                    and cas_resolver.recheck_cas(kept['selection'], config.cas_resolver_probe_timeout, self.logger,
                                                 config.members_private_addresses):
                return kept['selection']
            selection = cas_resolver.resolve_cas(
                self.__w3, reg_address, self.logger,
                probe_timeout=config.cas_resolver_probe_timeout, admit_private=config.members_private_addresses)
            self.__cas_selection = {'selection': selection, 'at': time.time()} if selection else None
            return selection
        except Exception as e:
            self.logger.warning(f"CAS resolver failed ({e}); using the "
                                f"compose's baked-in CAS address")
            return None

    def __next_cas_for_task(self, refused):
        """The CAS of the registry's member after `refused` (a selection of
        cas_resolver.resolve_cas, None where the compose's own address stood):
        the sweep from the place after its validator's (resolve_cas
        `start_at`, the registry's order, past its end to its start), kept as
        the network's selection; None where none answers and attests or the
        network names no ValidatorRegistry. Never raises."""
        try:
            reg_address = (config.validator_registry_addresses.get(
                (self.__network_config.name or "").upper()) or "").strip()
            if not reg_address:
                return None
            import cas_resolver
            start_at = None if refused is None else int(refused['index']) + 1
            selection = cas_resolver.resolve_cas(self.__w3, reg_address, self.logger,
                                                 probe_timeout=config.cas_resolver_probe_timeout, start_at=start_at,
                                                 admit_private=config.members_private_addresses)
            self.__cas_selection = {'selection': selection, 'at': time.time()} if selection else None
            return selection
        except Exception as e:
            self.logger.warning(f"CAS resolver failed ({e}); the compose's baked-in CAS address stands")
            return None

    def __trustedzone_look(self):
        """The order's trustedzone container as order_run.Run looks at it
        (utils.container_look): whether it runs, whether the CAS refused
        it (utils.trustedzone_refused) and whether its log says so
        (utils.refused_in_log). Raises OSError where docker gives no
        answer."""
        state, log_text = container_look(ENCLAVE_TRUSTEDZONE)
        return order_run.Trustedzone(bool(state) and state.get('Status') == 'running',
                                     trustedzone_refused(state, log_text), refused_in_log(log_text))

    def __cas_member(self):
        """The validator's address of the CAS the network's selection names
        (__cas_selection), None where it names none."""
        kept = self.__cas_selection
        return None if kept is None else kept['selection']['address']

    def __restart_trustedzone(self, order_id, compose, deadline):
        """Starts the trustedzone of order `order_id` again for the registry's
        next member: its docker-compose.yml written anew from `compose`, its
        SCONE_CAS_ADDR the member after the one the network's selection names
        (__next_cas_for_task), and `docker-compose up` of the trustedzone
        alone with --force-recreate and --no-deps (__enclave_up_run), within
        `deadline`, the order's start window. Whether it was started; a step
        that fails is logged."""
        kept = self.__cas_selection
        refused = None if kept is None else kept['selection']
        try:
            self.__write_order_compose(order_id, compose, self.__store_run, deadline,
                                       resolve=lambda: self.__next_cas_for_task(refused))
            self.__enclave_up_run([ENCLAVE_TRUSTEDZONE], deadline, 'the trustedzone did not start again',
                                  recreate=True)
        except (EnclaveFailed, DeadlinePassed) as e:
            self.logger.warning(f"Order {order_id}: the trustedzone was not started again ({e})")
            return False
        return True

    def __reset_state_of_another_pox(self, network):
        """The network's state under its base path
        (CacheConfig.pox_state_paths: the replication's progress, the
        capability and bench records, the gas profile, the farm's refusal,
        the node's record, the files of the standing, the placement, the
        verdicts, the acceptance, the keeper and the node's own hand-over,
        the certified builds, the orders' folders and the tested LAS files)
        belongs to the PoX that POX_FILE beside it names. Where that file
        names another PoX than the network's, each of them is removed, a
        folder with all it holds, before the handle reads any of them, and
        the file then names the network's PoX; the pin cache and what it
        names stay. A base path without the file keeps its state and takes
        one. A removal that raises raises here, the file left as it was, so
        the next start removes again. Runs under pox_state_lock."""
        with pox_state_lock:
            marker = self.cache_config.base_path / POX_FILE
            current = str(network.contract_address).strip().lower()
            previous = marker.read_text().strip().lower() if marker.exists() else ''
            if previous and previous != current:
                for path in self.cache_config.pox_state_paths():
                    if os.path.isdir(path) and not os.path.islink(path):
                        shutil.rmtree(path)
                    elif os.path.lexists(path):
                        os.remove(path)
                logger.info(f"The PoX changed from {previous} to {current}: the network's state of {previous} "
                            f"is removed")
            if previous != current:
                marker.write_text(current)

    def __bind_pox(self):
        """Binds the PoX of this network's table and the contracts it names
        (pox20.release_addresses): the reader, the pricing, the reservation
        broker (None where the PoX names none) and the token, each under its
        ABI, the approvals contract's address, the reads of the PoX
        (pox_client.PoxClient) and, on a handle that is not replication-only,
        matching on the matching contract the PoX names (__bind_matching).
        Raises pox20.NotRelease where the PoX is not the release's, after the
        reads that tell it and before any other. The network's chain is then
        tested against its BLOCK_NUMBERS at the newest header
        (pox_client.block_numbers_refusal): where it fails, or where the
        network counts its parent chain's blocks, pox_client.
        BlockNumbersRefused is raised, before any send, and a
        replication-only handle, which goes on, makes no PoxClient (None):
        it replicates no order's result, and the intake reads no request's
        strings (intake_backend). The reads
        are tried ten times, three seconds apart, on an RPC failure; past
        that the handle raises. Bound to the contract the handle is built on
        (a changed contract address builds a new handle)."""
        logger = self.logger
        address = self.__etny.address
        self.__matching = None
        self.__pox_client = None

        def read():
            try:
                return pox20.release_addresses(self.__w3, self.__etny)
            except pox20.NotRelease as answer:
                return answer

        answered, named = retry(read, attempts=10, delay=3)
        if not answered:
            raise Exception(f"Protocol contract {address}: its VERSION() and the contracts it names were not read on "
                            f"the RPC")
        if isinstance(named, pox20.NotRelease):
            raise named
        abis = {}
        for name, path in (('reader', config.reader_abi_filepath), ('pricing', config.pricing_abi_filepath),
                           ('broker', config.broker_abi_filepath), ('token', config.erc20_abi_filepath)):
            with open(path) as f:
                abis[name] = f.read()
        self.__reader = pox20.bind(self.__w3, named['reader'], abis['reader'])
        # The pricing's params() is read by its fields' names.
        self.__pricing = pox20.bind(self.__w3, named['pricing'], abis['pricing'], decode_tuples=True)
        self.__broker = pox20.bind(self.__w3, named['broker'], abis['broker'])
        self.__token = pox20.bind(self.__w3, named['token'], abis['token'])
        self.__approvals_address = named['approvals']
        logger.info(f"Protocol contract {address}: VERSION() {pox20.RELEASE_VERSION} "
                    + ' '.join(f"{name}={value}" for name, value in named.items()))
        kind = self.__network_config.block_numbers
        answered, refusal = retry(pox_client.block_numbers_refusal, self.__w3, kind, attempts=10, delay=3)
        if not answered:
            raise Exception(f"Protocol contract {address}: the newest header was not read on the RPC")
        if refusal is None and kind == pox_client.PARENT:
            refusal = (f"stands on a chain whose contracts count its parent chain's blocks (BLOCK_NUMBERS "
                       f"{pox_client.PARENT}), which this agent does not read")
        if refusal is not None and not self.__replication_only:
            raise pox_client.BlockNumbersRefused(refusal)
        if refusal is not None:
            logger.warning(f"The PoX at {address} {refusal}: this network's orders' results are not replicated, and "
                           f"the intake answers 503 to an upload of it without the request owner's signature")
            return
        client_abis = {}
        for name, path in (('pox', config.abi_filepath), ('matching', config.matching_abi_filepath),
                           ('broker', config.broker_abi_filepath), ('reader', config.reader_abi_filepath),
                           ('pricing', config.pricing_abi_filepath), ('token', config.erc20_abi_filepath)):
            with open(path) as f:
                client_abis[name] = json.load(f)
        self.__pox_client = pox_client.PoxClient(self.__w3, address, named, client_abis,
                                                 self.__network_config.rpc_delay / 1000)
        if not self.__replication_only:
            self.__bind_matching(named['matching'])

    def __bind_matching(self, address):
        """Binds the node's standing in PoX 2.0 matching on the matching
        contract `address` the PoX names: a matching_node.MatchingNode over PoxMatching and the PoX, sending
        through the handle's sends (sends.Sender). PoxMatching answers a
        struct as a named tuple of its fields' names (a parameter set is read
        by them)."""
        with open(config.matching_abi_filepath) as f:
            matching_abi = f.read()
        matching_contract = pox20.bind(self.__w3, address, matching_abi, decode_tuples=True)
        chain = matching_node.ChainAdapter(self.__w3, matching_contract, self.__etny, self.__address,
                                           self.__sender)
        settings = matching_node.Settings(self.__network_config.minimum_score_hold,
                                          self.__network_config.beat_gas_allowance)
        self.__matching = matching_node.MatchingNode(chain, self.__address, settings, self.logger)

    def __start_matching(self):
        """Starts matching on a network that has it: the slot length and the
        parameter sets (MatchingNode.start), tried ten times three seconds
        apart; past that the handle raises."""
        if self.__matching is None:
            return
        answered, _ = retry(self.__matching.start, attempts=10, delay=3)
        if not answered:
            raise Exception("PoX 2.0 matching: the slot and the parameter sets were not read on the RPC")

    def __matching_hold_reasons(self):
        """The reasons the node takes no order on this network
        (__matching_hold_state)."""
        return self.__matching_hold_state()[0]

    def __matching_hold_state(self):
        """(reasons, wallet short): the reasons the node takes no order on
        this network, one list (MatchingNode.hold_reasons): the task slot
        taken on another network, docker holding no registry image
        (held_registry_image's last answer) or no tested LAS of a runnable
        trustedzone, or giving no answer whether it holds them
        (__without_tested_las), the object store's bucket of a
        runnable trustedzone or the integration bucket not prepared
        (_buckets_unprepared), its users of the enclaves not made
        (_store_users_unmade), the enclave environment not prepared
        (_environment_standing), the wallet under MINIMUM_GAS_AT_START, the
        fee it would offer near the fee ceiling, a leave (--leave), and under
        a set that serves by claims the score below the runners' default
        minimum, and where others place on the node's offer an acceptance of
        a hand-over that stands on another network (acceptance.ELSEWHERE);
        and whether the wallet holds less than MINIMUM_GAS_AT_START."""
        holder = get_task_running_on()
        fee = ceiling = 0
        if self.__network_config.eip1559 and self.__network_config.max_fee_per_gas:
            measure = self.__network_config.gas_price_measure
            fee = (int(self.__w3.eth.get_block('latest').baseFeePerGas * 1.1)
                   + self.__w3.to_wei(self.__network_config.max_priority_fee_per_gas, measure))
            ceiling = self.__w3.to_wei(self.__network_config.max_fee_per_gas, measure)
        wallet_short = self.__w3.eth.get_balance(self.__address) < int(self.__network_config.minimum_gas_at_start)
        with registry_image_lock:
            no_image = registry_image['held'] is False
        buckets = [order_bucket_name(name, 'v3') for name in self.__runnable_trustedzones()] + [INTEGRATION_BUCKET]
        with _buckets_unprepared_lock:
            store = any(bucket in _buckets_unprepared for bucket in buckets)
        with _store_users_unmade_lock:
            users = _store_users_unmade is not None
        with _environment_standing_lock:
            environment = _environment_standing is not None
        no_tested_las = self.__without_tested_las() is not None
        reasons = self.__matching.hold_reasons(holder is not None and holder != self.__network, fee, ceiling,
                                               self.__network_config.fee_ceiling_pause_percent, wallet_short,
                                               no_registry_image=no_image, store_unprepared=store,
                                               store_users_unmade=users, environment_unprepared=environment,
                                               no_tested_las=no_tested_las,
                                               tested_las_unanswered=self.__tested_las_silent(),
                                               tests_skipped=bool(config.skip_integration_test),
                                               leaving=self.__standing is not None and self.__standing.leaving)
        if acceptance.accepted_elsewhere(self.__network) and self.__standing is not None and self.__standing.others:
            reasons.append(acceptance.ELSEWHERE)
        return reasons, wallet_short

    def __matching_tick(self, in_order=False, run=None):
        """The tick of matching: the parameter sets read again
        (MatchingNode.read_sets), the standing's tick (standing.Standing)
        with the reasons the node takes no order, as the idle loop's, with
        whether the wallet holds less than MINIMUM_GAS_AT_START
        (__matching_hold_state), and the slot's heartbeat;
        in an order's run (order_run.Run's heartbeat, every
        order_run.BEAT_SECONDS) the sets, the standing's tick only where an
        operator's request stands or the standing's send is out
        (Standing.requests_tick), handed the run's facts `run`
        (standing.RunFacts, None for none), and the heartbeat. A duty
        that raises is logged and the next tick runs it again."""
        matching = self.__matching
        self.__ticked_at = time.monotonic()
        try:
            matching.read_sets()
            announcing, held = None, False
            if self.__standing is not None:
                if in_order:
                    ticked = self.__standing.requests_tick(self.__matching_hold_reasons, run=run)
                else:
                    reasons, wallet_short = self.__matching_hold_state()
                    ticked = self.__standing.tick(reasons, idle=True, wallet_short=wallet_short)
                if ticked is not None:
                    announcing, held = self.__standing.announcing, self.__standing.pause_held
            matching.heartbeat_tick(announcing, held)
        except Exception as e:
            self.logger.warning(f"Matching: the tick failed ({e}); next tick")

    def __bind_standing(self):
        """The node's standing on the network's PoX (standing.Standing): the
        PoX and the token, the PoX's reads, the handle's sends, the matching
        standing, the record step's tick, standing.json in the network's
        folder, the runnable trustedzones, what the offer's tip is computed
        from (__offer_tip_facts), the network's <NETWORK>_TIP_KEEP_PERCENT
        and <NETWORK>_POST_BOND; for a renewal
        the word the record step states, whether an order or a test runs (the
        task slot held), whether the start's integration tests have not run
        yet, whose passes name the templates the offer serves (no offer is
        replaced for its templates before), and the settings a
        record's word is made of (the
        bandwidth, ENCLAVE_MEMORY_GIB, EPC_MIB); the network's folder, where
        the request files of --leave, --withdraw and --unbond stand
        (standing.request_path); the reservation broker the PoX names (None
        for none) and <NETWORK>_ACCEPT_RESERVED, by which the offer accepts
        reserved orders and the node keeps its commitment to them;
        <NETWORK>_WITHDRAW_ABOVE_WEI, above which it withdraws its payout
        address's ledger balance; <NETWORK>_PAYOUT_ADDRESS, the rewards
        wallet it names on the PoX; what the node's acceptance of a
        hand-over asks of its offer (acceptance.Acceptance.facts); and the
        records of the node's own announced hand-overs, into which each
        window --handover announces is written (own_handover.HandoverFile of
        __own_handover)."""
        network = self.__network_config
        return standing.Standing(
            self.__address, self.__etny, self.__token, self.__pox_client, self.__sender, self.__matching,
            self.__record_tick, standing.StandingFile(self.cache_config.standing_filepath, network.contract_address),
            self.__runnable_trustedzones, self.__offer_tip_facts, self.logger, post_bond=network.post_bond,
            stated=None if self.__record_step is None else self.__record_step.stated_word,
            busy=lambda: get_task_running_on() is not None, tests_pending=lambda: self.__start_tests_pending,
            settings=lambda: (int(self.__bandwidth or 0), int(network.enclave_memory_gib), int(network.epc_mib)),
            request_folder=self.cache_config.base_path, keep_percent=network.tip_keep_percent,
            broker=self.__broker, accept_reserved=network.accept_reserved,
            withdraw_above=network.withdraw_above_wei,
            accepting=lambda: None if self.__acceptance is None else self.__acceptance.facts(),
            handover_file=self.__own_handover.file, logs_chunk=network.logs_chunk_blocks,
            payout_address=network.payout_address, payout_setting=f"{network.name.upper()}_PAYOUT_ADDRESS")

    def __bind_own_handover(self):
        """The void of the acceptance of the node's own announced hand-overs
        past their windows (own_handover.OwnHandover) over own_handover.json
        in the network's folder, through the PoX's reads and the handle's
        sends."""
        return own_handover.OwnHandover(
            self.__address, self.__pox_client, self.__sender,
            own_handover.HandoverFile(self.cache_config.own_handover_filepath,
                                      self.__network_config.contract_address), self.logger)

    def __bind_placement(self):
        """The node's placement on the network's PoX (placement.Placement):
        the PoX's reads, the handle's sends, placement.json in the network's
        folder, the network's do_request_max_age_seconds and
        logs_chunk_blocks, the offer the standing keeps, the parameter set in
        force of the matching standing, the trustedzones the node runs
        (__placement_trustedzone), the image registry, the network's images
        (placement.images_of), which find the certified build each tree holds
        (certified_builds.CertifiedBuilds) and begin to read the registry's
        list of them (__look_at_builds), and the requests' challenges
        (placement.challenges_of), which fetch and read through this handle, the
        task slot of the network (try_acquire_task_slot, release_task_slot),
        the run of an approved order (__placement_run), whether others
        place orders on the node's offer (standing.Standing.others) and the
        run of an order that ended while no process ran it
        (__placement_ended). From the slot's
        taking for a placement to its release at the order's end, Kubo's
        garbage collection of the process, every network's, is held off
        (utils.CollectionHold), or to the handle's end where it comes first
        (close). The slot the process's start took for the network
        (take_up_task_slot) is the placement's first take, its hold given
        back once the placement's own is taken."""
        network = self.__network_config
        images = placement.images_of(self.__network, self.logger)
        images.attach(self.__placement_fetch_compose, self.__placement_compose, self.__placement_fetch_tree,
                      self.__placement_tree_held, self.__disk_short, self.__unplaced_trees,
                      self.__remove_unplaced_tree, self.__placement_pull, self.__certified_builds)
        self.__look_at_builds()
        challenges = placement.challenges_of(self.__network, self.logger)
        challenges.attach(self.__placement_fetch_challenge, self.__placement_challenge)
        name = self.__network
        hold = self.__placement_hold = CollectionHold()

        def take():
            start_hold = take_over_task_slot(name)
            taken = start_hold is not None or try_acquire_task_slot(name)
            if taken:
                hold.take()
                acceptance.hold_order(name)
            if start_hold is not None:
                start_hold.give()
            return taken

        def free():
            release_task_slot(name)
            acceptance.free_order(name)
            hold.give()
        slot = SimpleNamespace(take=take, free=free)
        return placement.Placement(
            self.__address, self.__pox_client, self.__sender, self.__etny,
            placement.PlacementFile(self.cache_config.placement_filepath, network.contract_address), self.logger,
            network.do_request_max_age_seconds, network.logs_chunk_blocks, lambda: self.__standing.offer,
            self.__matching.params, self.__placement_trustedzone, self.__image_registry, images, challenges, slot,
            self.__placement_run, others=lambda: self.__standing.others, held_back=self.__held_back,
            ended=self.__placement_ended)

    def __epoch_seconds(self):
        """The pricing's params().epochSeconds; pox_client.NoAnswer where the
        pricing gives no answer."""
        try:
            return int(self.__pricing.functions.params().call().epochSeconds)
        except Exception as e:
            raise pox_client.NoAnswer(f"the pricing's params: {e}") from None

    def __held_back(self, seconds, now):
        """Why an order of `seconds` placed at time `now` is not placed now
        (placement.Placement's held_back): an acceptance of a hand-over of
        the node stands in the process whose successor falls due before the
        order's result deadline, its end and the pricing's epochSeconds;
        None for none."""
        due = acceptance.earliest_due()
        if due is None:
            return None
        deadline = int(now) + int(seconds) + self.__epoch_seconds()
        if deadline <= due:
            return None
        return (f"the node holds an acceptance of a hand-over whose successor falls due at {standing.utc(due)}, before "
                f"the result deadline {standing.utc(deadline)} of an order of it")

    def __placement_run(self, order_id, strings):
        """The run of the approved order `order_id` of the request whose
        strings are `strings` (process_order); a run that raises is logged
        and its enclave environment removed."""
        try:
            self.process_order(order_id, strings)
        except Exception as e:
            self.logger.error(f"Order {order_id}: its run raised ({e})")
            self.__enclave_environment_down()

    def __placement_ended(self, order_id, take):
        """The order `order_id` the placement holds, read CLOSED or CANCELED
        (placement.Placement's `ended`): where its run file holds no end (the
        process that ran it stopped before its run read the chain's end), its
        run goes on from the file (__go_on) under the task slot, which
        `take()` takes: its first read of the chain ends it, and the members'
        window of its files is opened as at any run's end. A run that raises
        is logged and its enclave environment removed. Nothing is run for an
        order with no run file or with one that holds its end: its sends the
        queue still holds, those its run's file names among them, are taken
        out or off their nonces (order_run.take_off_nonces). Whether it is
        done: False where the slot is not taken."""
        state = take_up_run(self.__network, order_id)
        if state is None:
            state = order_run.read_run(self.order_path(order_id, order_run.RUN_FILE), order_id,
                                       self.__network_config.contract_address)
        if state is None or state['end'] is not None:
            named = [] if state is None else state['sends']
            order_run.take_off_nonces(self.__sender, dict.fromkeys(order_run.order_keys(order_id, state) + named))
            return True
        if not take():
            return False
        self.logger.info(f"Order {order_id}: the chain holds its end and its run file holds none: its run goes on from "
                         f"the file to its end")
        try:
            self.__go_on(order_id, None, state, ended=True)
        except Exception as e:
            self.logger.error(f"Order {order_id}: its run raised ({e})")
            self.__enclave_environment_down()
        return True

    def __placement_fetch_compose(self, cid, deadline):
        """Fetches the compose `cid` as a file under the network's base path
        within `deadline` (time.monotonic()) and an order's bound in bytes
        (__image_limits); whether it was fetched."""
        return self.storage.download_many([cid], kind=FILE_KIND, attempts=5, delay=3, deadline=deadline,
                                          limit=self.__image_limits()['compose'])

    def __placement_compose(self, cid):
        """The compose stored as `cid` under the network's base path, held
        to the form (__order_compose): (values, None) or (None, why); None
        where no regular file there gives the CID (utils.file_gives_cid)."""
        path = os.path.join(str(self.cache_config.base_path), cid)
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode) or not file_gives_cid(path, cid):
                return None
        except OSError:
            return None
        return self.__order_compose(path)

    def __placement_fetch_challenge(self, cid, deadline):
        """Fetches the challenge `cid` of a request under the network's base
        path by `deadline` (time.monotonic()) as an order's run fetches one
        (__fetch_order_files: Storage.fetch_file within __challenge_limit,
        the validators' IPFS nodes dialled between two tries of Kubo);
        raises what the fetch raises."""
        self.storage.fetch_file(cid, deadline, self.__challenge_limit(), self.__look_between_tries)

    def __placement_challenge(self, cid):
        """The challenge stored as `cid` under the network's base path
        (utils.order_challenge): (its text, None) or (None, why); None where
        no regular file there gives the CID (utils.file_gives_cid) or its
        read raises an OSError."""
        path = os.path.join(str(self.cache_config.base_path), cid)
        try:
            stored = self.read_file(path)
            if stored is None or not file_gives_cid(path, cid):
                return None
        except OSError:
            return None
        return order_challenge(stored, cid)

    def __placement_fetch_tree(self, cid, deadline):
        """Fetches the image tree `cid` (__fetch_image_tree) within `deadline`
        and an order's bound in bytes; whether it was fetched. Kubo's
        collection is held off meanwhile (utils.hold_collection): one asked
        for, as by the tree removed for this one's room, stays asked until
        the tree is pinned."""
        with hold_collection():
            return self.__fetch_image_tree(cid, attempts=5, delay=3, deadline=deadline,
                                           limit=self.__image_limits()['tree'])

    def __placement_tree_held(self, cid):
        """Whether the image tree `cid` is held: the agent's file of the trees
        it extracted names it and its directory stands under the network's
        base path."""
        base = str(self.cache_config.base_path)
        return cid in extracted_image_trees(base) and os.path.isdir(os.path.join(base, cid))

    def __look_at_builds(self):
        """The certified builds of the network's trustedzones read on by the
        thread of its images (placement.Images.look_at_builds), at the
        handle's start and then at most once per
        INTEGRATION_TEST_REGISTRY_CHECK_SECONDS: one the registry certified
        since is read before a request that bundles it is judged."""
        now = time.monotonic()
        if self.__builds_looked_at is None or now >= (self.__builds_looked_at
                                                      + INTEGRATION_TEST_REGISTRY_CHECK_SECONDS):
            self.__builds_looked_at = now
            placement.images_of(self.__network, self.logger).look_at_builds(self.__trustedzones)

    def __certified_build_at(self, trustedzone, index):
        """(image tree, compose) of the entry `index` of the image registry's
        list of the certified builds of `trustedzone` (trustedZoneVersionsHash
        under the version "v3", trustedZoneImageDetails), both read at the
        number of one header, at or past the newest block a pass of the
        placement judged requests at (placement.Images.judged); None where
        the registry reverts at that block: the list ends before it. Raises
        where the registry gives no answer, an RPC that does not hold the
        block yet among them."""
        block = self.__pox_client.at_or_past(placement.images_of(self.__network, self.logger).judged).number
        time.sleep(self.__network_config.rpc_delay / 1000)
        try:
            tree = self.__image_registry.functions.trustedZoneVersionsHash(trustedzone, 'v3', index).call(
                block_identifier=block)
        except exceptions.ContractLogicError:
            return None
        return tree, placement.image_record(self.__image_registry, tree, block,
                                            'trustedZoneImageDetails')['dockerComposeHash']

    def __tree_reader(self, tree):
        """The files of the image tree `tree` as certified_builds.image_digest
        reads them, from the directory the node holds of it
        (__placement_tree_held); None where it holds none. A name that is no
        regular file there is one the tree does not have."""
        if not self.__placement_tree_held(tree):
            return None
        folder = os.path.join(str(self.cache_config.base_path), tree)

        def read(path, most):
            try:
                content = self.read_file(os.path.join(folder, *path.split('/')), most + 1)
            except NotADirectoryError:
                content = None
            if content is None:
                raise FileNotFoundError(path)
            return content
        return read

    def __placement_pull(self, tree, compose):
        """Has docker hold an image for every reference an order of a request
        takes from its image tree `tree` (__order_references: its enclaves',
        of the services of `compose`, compose_form.ComposeValues), the tree
        held, before the node places on it
        (placement.Images.pull), under the task slot the placement holds:
        first, whatever docker holds, the free disk (__disk_short): while it
        is short, (placement.PUT_OFF, why), and the node does not place on
        the request. Then
        (placement.HELD, whether anything was pulled), where the record
        gives an ID for every reference and docker holds each, asked by ID
        (__ids_held), or once the references are pulled from the tree's
        registry as an order's start pulls them (__pull_enclave_images, a
        registry container a process left behind removed first), the tree
        recorded with their IDs and the images of the trees that left the
        record dropped (__drop_enclave_images): the order's start then finds
        them by their IDs. Otherwise (placement.REFUSED, why) where docker
        refused a reference twice while the registry answers and the free
        disk is not short (__disk_short, docker's data directory asked of it
        again where none was read: read_docker_data_dir); (placement.BOUND, why) where a
        pull, or the whole, was ended at its bound (PLACEMENT_PULL_SECONDS
        less PLACEMENT_PULL_CLOSING_SECONDS); (placement.PUT_OFF, why) too
        where an order of the node
        appeared meanwhile (__pull_gives_way, asked between the pull's
        commands and while one runs), which ends the pull within a poll; and
        (placement.AGAIN, why) for any other end: docker that gives no answer
        for the IDs of the record, which pulls nothing, the tree not fetched,
        no registry image, a registry that does not start, does not answer or is
        still listed after its removal, the disk short after a refusal, an ID
        not read. It changes neither the
        process's working directory nor anything of the order's folder."""
        seconds = PLACEMENT_PULL_SECONDS - PLACEMENT_PULL_CLOSING_SECONDS
        deadline = time.monotonic() + seconds
        base_path = str(self.cache_config.base_path)
        short = self.__disk_short()
        if short is not None:
            return placement.PUT_OFF, short
        images = self.__order_references(compose.services)
        ids = enclave_image_ids(base_path, tree)
        held = all(image in ids for image in images) and self.__ids_held([ids[image] for image in images])
        if held:
            return placement.HELD, False
        if held is None:
            return placement.AGAIN, "docker gave no answer whether it holds its enclave images"
        self.logger.info(f"The enclave images of {tree} are pulled before the node places on a request of it")
        run_subprocess_status(['docker', 'rm', '-f', '-v', REGISTRY_CONTAINER], DOCKER_CHANGE_SECONDS, self.logger)
        try:
            pulled = self.__pull_enclave_images(images, tree, deadline, bounded=True, asks=self.__pull_gives_way)
        except GaveWay as way:
            return placement.PUT_OFF, f"the pull of its enclave images gave way: {way}"
        except EnclaveFailed as failed:
            if failed.kind == DEADLINE_FAILURE:
                return placement.BOUND, f"its enclave images were not pulled within {seconds} s"
            if failed.kind == PULL_ENDED:
                return placement.BOUND, str(failed)
            if failed.kind == PULL_REFUSED and _docker_data_dir is None:
                read_docker_data_dir(self.logger)
            refused = failed.kind == PULL_REFUSED and self.__disk_short() is None
            return (placement.REFUSED if refused else placement.AGAIN), str(failed)
        self.__drop_enclave_images(record_enclave_image_tree(base_path, tree, config.enclave_image_trees_kept, pulled),
                                   deadline)
        unread = [image for image in images if pulled.get(image) is None]
        if unread:
            return placement.AGAIN, f"docker gave no image ID of {', '.join(unread)} after its pull"
        return placement.HELD, True

    def __pull_gives_way(self):
        """What the pull before a placement asks meanwhile: the tick beside
        it (__tick_meanwhile), then GaveWay naming an order of the node that
        appeared on a network of the process (order_appeared). A network's
        orders not read end nothing."""
        self.__tick_meanwhile()
        appeared = order_appeared(self.logger)
        if appeared is not None and appeared[1] is not None:
            raise GaveWay(f"order {appeared[1]} of the node appeared on {appeared[0]}")

    def __disk_short(self):
        """Why the node fetches no image tree of a request and places on no
        request, None where it does: the free disk, the least of that of the
        filesystems of the network's folder, of `/`, of the object store's
        data directory (STORE_DATA, its parent before the store first
        started) and of docker's own data directory (docker_data_free),
        under ESR_MIN_FREE_STORAGE_GB, as the registered images' replication
        reads its floor of the first two (__registered_image_attempt); a
        collection of Kubo's is asked then (_registered_image_gc). An order's
        own image is fetched whatever the free disk (__fetch_order_image)."""
        floor = config.esr_min_free_storage_gb
        store = STORE_DATA if os.path.isdir(STORE_DATA) else os.path.dirname(STORE_DATA)
        free = min(HardwareInfoProvider.get_storage_bytes(path)[1] for path in (self.cache_config.base_path, store))
        if min(free // 1024 ** 3, HardwareInfoProvider.get_free_storage(), docker_data_free()) >= floor:
            return None
        _registered_image_gc['due'] = True
        return f"the disk holds less than {floor:g} GB free (ESR_MIN_FREE_STORAGE_GB)"

    def __unplaced_trees(self):
        """The image trees that stand under the network's folder for requests
        the node holds no placement and no order of (placement.Images), the
        oldest first by the directory's time: those the agent's file of
        extracted trees names, less the ones in use (__trees_in_use), which
        are read only where IMAGE_TREES_UNPLACED_MAX or more stand."""
        base = str(self.cache_config.base_path)
        standing = {}
        for tree in extracted_image_trees(base):
            try:
                if os.path.isdir(os.path.join(base, tree)):
                    standing[tree] = os.path.getmtime(os.path.join(base, tree))
            except OSError:
                continue
        if len(standing) >= placement.IMAGE_TREES_UNPLACED_MAX:
            used = self.__trees_in_use()
            standing = {tree: at for tree, at in standing.items() if tree not in used}
        return sorted(standing, key=standing.get)

    def __trees_in_use(self):
        """The image trees kept for more than a request that waits: the
        latest trustedzone images of the network's names, which the tests
        run and __remove_stale_image_trees keeps; that of the integration
        test or the memory probe that runs; those of the placement in flight
        and of the order held (placement.Placement.trees), whose run is the
        placement's; those of the hand-overs the node may accept
        (acceptance.Acceptance.awaited); that of the node's standing
        acceptance of a hand-over
        and those of the reservations it follows, by their template
        versions' strings (keeper_place.Strings; strings that are refused or
        no text name none). Raises where a read of
        them gives no answer, and while the handle is being built."""
        if self.__placement is None or self.__acceptance is None:
            raise RuntimeError("the handle is being built")
        latest = [self.__latest_trustedzone_image(name) for name in self.__trustedzones]
        trees = {found[0] for found in latest if found is not None}
        trees.add(self.__test_tree)
        trees |= self.__placement.trees() | set(self.__acceptance.awaited.copy().values())
        head = self.__pox_client.header().number
        record, look = self.__acceptance.record, self.__reservation_look
        followed = [] if record is None else [(self.__acceptance.strings, record['broker'], record['reservation'],
                                               record['version'])]
        followed += [(look.strings, look.broker, rid, follow['version']) for rid, follow in
                     list(look.file.follows.items())]
        for strings, contract, reservation, version in followed:
            try:
                cids, _ = request_cids((None,) + tuple(strings.of(contract, reservation, version, head)))
            except pox_client.NotText:
                continue
            if cids is not None:
                trees.add(cids.tree)
        return trees

    def __remove_unplaced_tree(self, tree):
        """The image tree `tree` removed for the bound of the trees that
        stand (placement.Images._room): taken out of the agent's file of
        extracted trees, its directory removed (utils.remove_tree), unpinned
        in Kubo and, once Kubo answered, taken out of the pin cache, and a
        collection asked (_registered_image_gc). One another record of the
        process holds (utils.pin_reasons) is taken out of this network's pin
        cache and stays pinned; one whose unpin
        was not answered stays in the pin cache, whose clean-up unpins it at
        its age."""
        base = str(self.cache_config.base_path)
        forget_extracted_image_tree(base, tree)
        remove_tree(os.path.join(base, tree))
        held, unpinned = [], False
        try:
            held = pin_reasons(tree, self.ipfs_cache)
            unpinned = not held and self.storage.pin_rm(tree)
        except Exception as e:
            self.logger.warning(f"The image tree {tree} was not unpinned ({e}); the clean-up unpins it at its age")
        if held or unpinned:
            self.ipfs_cache.rem(tree)
        if unpinned:
            _registered_image_gc['due'] = True
        self.logger.info(f"Removed the image tree {tree} for the image of another request: "
                         f"{placement.IMAGE_TREES_UNPLACED_MAX} stand at most for requests the node has not placed on")

    def __placement_trustedzone(self, image_metadata):
        """(kind, why) of a request whose trustedzone (its image metadata's
        field 2) this node does not run (__trustedzone_refusal): not now for
        a trustedzone of this network whose integration test has not passed,
        out for good for any other; None where it runs it."""
        refusal = self.__trustedzone_refusal(image_metadata)
        if refusal is None:
            return None
        if requested_trustedzone(image_metadata) in self.__trustedzones:
            return placement.NOT_NOW, refusal
        return placement.OUT, refusal

    def __trustedzone_untested(self, image_metadata):
        """What the trustedzone a request's image metadata names, which the
        node does not run (__trustedzone_refusal) for want of an integration
        test alone, waits for: (failed, seconds), the soonest of its own test
        or of those whose image needs what it needs: (False, 0.0) of one that
        is due or runs and has no failure counted (integration_test_retry),
        (True, None) of one that runs and (True, the seconds until its next
        try) of one that does not, whose failures judged nothing
        (integration_test_judged). None where the node runs it, where it is
        no trustedzone of this network and where each of those tests failed
        on the image it judged."""
        name = requested_trustedzone(image_metadata)
        if name not in self.__trustedzones or name in self.__runnable_trustedzones():
            return None
        proofs = [name] if name in self.__integration_images else [
            image for image in self.__integration_images if self.__trustedzones[image] == self.__trustedzones[name]]
        waits = []
        for image in proofs:
            failures, due_at = integration_test_retry.get(image, (0, 0.0))
            if not failures:
                waits.append((False, 0.0))
            elif image not in integration_test_judged:
                waits.append((True, None if image == self.__image_tested else max(0.0, due_at - time.monotonic())))
        return min(waits, key=lambda wait: (wait[0], -1.0 if wait[1] is None else wait[1]), default=None)

    def __placement_tick(self):
        """The placement's tick (placement.Placement.tick) with the reasons
        the node takes no order; a tick that raises is logged and the next
        runs again. The slot the process's start took for the network
        (slot_taken_up) is given back once the placement has read that the
        node holds neither an order nor a placement."""
        try:
            self.__placement.tick(self.__matching_hold_reasons())
            if self.__placement.taken_up and not self.__placement.slot_taken and slot_taken_up(self.__network):
                release_task_slot(self.__network)
        except Exception as e:
            self.logger.warning(f"The placement: the pass failed ({e}); next pass")

    def __bind_acceptance(self):
        """(acceptance, place): the node's acceptance of a hand-over of a
        reserved order (acceptance.Acceptance) over acceptance.json in the
        network's folder, through the PoX's reads and the handle's sends, the
        network's logs_chunk_blocks, <NETWORK>_FARM_ACCEPT, the announcing
        nodes of <NETWORK>_APPOINT_ACCEPT (broker.appointing_nodes) and
        <NETWORK>_ACCEPT_RESERVED, the broker the PoX names, the offer the
        standing keeps, the trustedzones the node runs
        (__placement_trustedzone, __trustedzone_untested), the image and
        the challenge a template's strings name
        (__template_content, the image ahead of every request's for the
        acceptance alone) and the free disk (__disk_short), which an
        acceptance asks before it is sent; and the node's place as its acceptor
        (keeper_place.AcceptorPlace) with the offer the standing keeps, held
        back while the placement holds an order or a placement of its own;
        beside them the node's place on a reservation in which it holds no
        acceptance (keeper_place.ReservationLook) over keeper.json in the
        network's folder."""
        network = self.__network_config
        held = acceptance.Acceptance(
            self.__address, self.__pox_client, self.__sender,
            acceptance.AcceptanceFile(self.cache_config.acceptance_filepath, network.contract_address), self.logger,
            network.logs_chunk_blocks, network=self.__network, farm_accept=network.farm_accept,
            appoint=broker.appointing_nodes(network.appoint_accept), accept_reserved=network.accept_reserved,
            broker=None if self.__broker is None else self.__broker.address,
            offer=lambda: self.__standing.offer, offer_read=lambda: self.__standing.offer_read,
            trustedzone=self.__placement_trustedzone, untested=self.__trustedzone_untested,
            content=lambda strings: self.__template_content(strings, ahead=True), disk_short=self.__disk_short)
        busy = lambda: self.__placement.placing is not None or self.__placement.order is not None
        place = keeper_place.AcceptorPlace(
            self.__address, self.__pox_client, self.__sender, held, lambda: self.__standing.offer, busy, self.logger)
        self.__reservation_look = keeper_place.ReservationLook(
            self.__address, self.__pox_client, self.__sender,
            keeper_place.KeeperFile(self.cache_config.keeper_filepath, network.contract_address), self.logger,
            None if self.__broker is None else self.__broker.address, network.accept_reserved,
            lambda: self.__standing.reserved_offer, busy, lambda: held.record is not None,
            self.__placement_trustedzone, self.__template_content, time.monotonic)
        return held, place

    def __template_content(self, strings, ahead=False):
        """The state of what the node holds of the template strings `strings`
        before it accepts a hand-over or places on a reservation, as the
        placement holds a request's: the image they name (__template_image
        with `ahead`) and the stored challenge (placement.Challenges.state of
        metadata1 field 4), each asked for where it is not held, whatever the
        other's state. (REFUSED, which is refused and why) where either is or the
        strings are not of a request's form, (NOT_NOW, why), for a place on a
        reservation (`ahead` False) alone, while the free disk is short
        (__disk_short), nothing then asked for, and for both where the node
        is kept off the image, (HELD, None) where both are held, else
        (WANTED, those of 'image' and 'challenge' that are not)."""
        cids, refusal = request_cids((None,) + tuple(strings))
        if refusal:
            return placement.REFUSED, f"its strings are refused ({refusal})"
        short = None if ahead else self.__disk_short()
        if short is not None:
            return placement.NOT_NOW, short
        states = (('image', self.__template_image(cids, requested_trustedzone(strings[0]), ahead)),
                  ('challenge', placement.challenges_of(self.__network, self.logger).state(cids.challenge)))
        for what, (state, why) in states:
            if state == placement.REFUSED:
                return state, f"its {what} is refused ({why})"
        if states[0][1][0] == placement.NOT_NOW:
            return states[0][1]
        lacking = tuple(what for what, (state, _) in states if state != placement.HELD)
        return (placement.WANTED, lacking) if lacking else (placement.HELD, None)

    def __template_image(self, cids, trustedzone, ahead):
        """The state of the image the strings of the CIDs `cids`
        (utils.RequestCids) and of the trustedzone `trustedzone` (metadata1
        field 2) name, as the placement judges a request's image: not now
        while the node is kept off its tree (placement.Images.kept_off), the
        image neither named nor asked for; refused where the image registry's
        record of its tree holds no certificate or names another compose than
        metadata1 field 3; else placement.Images.state of the network's
        images (with `ahead`, the image asked for ahead of every request's
        while it is not held); wanted while the registry gives no answer."""
        images = placement.images_of(self.__network, self.logger)

        def kept_off():
            why = images.kept_off(cids.tree, trustedzone)
            return None if why is None else (placement.NOT_NOW, why)
        kept = kept_off()
        if kept is not None:
            return kept
        try:
            record = placement.image_record(self.__image_registry, cids.tree, 'latest')
        except Exception as e:
            self.logger.debug(f"The image registry gave no record of {cids.tree} ({e})")
            return placement.WANTED, None
        if not record['certPublicKey']:
            return placement.REFUSED, "its image tree (metadata1 field 1) is not registered with a certificate"
        if record['dockerComposeHash'] != cids.compose:
            return placement.REFUSED, "the image registry names another compose of its image tree than metadata1 field 3"
        state = images.state(cids.tree, cids.compose, trustedzone, ahead=ahead)
        return state if state[0] != placement.HELD else kept_off() or state

    def __keeper_tick(self):
        """The node's acceptance of a hand-over (acceptance.Acceptance: its
        sends looked at, its look with the reasons the node takes no order
        and its leave), its place as the acceptor
        (keeper_place.AcceptorPlace.tick) and its place on a reservation in
        which it holds no acceptance (keeper_place.ReservationLook.tick); a
        pass that raises is logged and the next runs again."""
        try:
            self.__acceptance.tick()
            self.__acceptance.look(self.__matching_hold_reasons, self.__standing.leaving)
            self.__acceptor_place.tick()
            self.__reservation_look.tick(self.__matching_hold_reasons, self.__standing.leaving)
        except Exception as e:
            self.logger.warning(f"The acceptor's place: the pass failed ({e}); next pass")

    def __own_handover_tick(self):
        """The void of the acceptance of the node's own announced hand-overs
        (own_handover.OwnHandover: its sends looked at, its look); a pass
        that raises is logged and the next runs again."""
        try:
            self.__own_handover.tick()
            self.__own_handover.look()
        except Exception as e:
            self.logger.warning(f"The void of the node's own hand-over: the pass failed ({e}); next pass")

    def __bind_record(self):
        """The record step of the network's PoX (record_step.RecordStep):
        the PoX's reads (pox_client.PoxClient), the members of the approvals
        contract the PoX names (record_request.Members, under
        node/approvals.abi), the handle's sends, the wallet's key and
        record.json in the network's folder."""
        with open(config.approvals_abi_filepath) as f:
            approvals = pox20.bind(self.__w3, self.__approvals_address, f.read())
        return record_step.RecordStep(
            self.__address, self.__etny, self.__network_config.chain_id, self.__approvals_address, self.__pox_client,
            record_request.Members(self.__w3, approvals, config.members_private_addresses), self.__sender,
            bytes(self.__acct.key),
            record_step.RecordFile(self.cache_config.record_filepath, self.__network_config.contract_address),
            self.__record_held, self.__measure_again, self.logger)

    def __record_held(self):
        """What the node holds for its record (record_step.Held): the
        trustedzones it runs, its Kubo peer id (None where Kubo does not
        answer), its geography, its readings (its cores; the memory and
        storage of __offer_figures; its bandwidth; the operator's
        ENCLAVE_MEMORY_GIB and EPC_MIB; for -unsafe trustedzones alone the
        EPC claim of epc_claim.read_claim), its trustedzone record and its
        bench record."""
        names = self.__runnable_trustedzones()
        try:
            peer_id = self.storage.peer_id()
        except Exception as e:
            self.logger.debug(f"The record: Kubo gave no peer id ({e})")
            peer_id = None
        shape = self.__offer_figures()
        claim = epc_claim.read_claim(self.__network_config.epc_mib)[0] if node_record.unsafe_only(names) else None
        readings = node_record.Readings(int(HardwareInfoProvider.get_number_of_cpus()), shape.memory_gib,
                                        shape.storage_gib, int(self.__bandwidth or 0),
                                        self.__network_config.enclave_memory_gib, self.__network_config.epc_mib, claim)
        return record_step.Held(names, peer_id, self.__node_geo, readings, self.__advertised_record(),
                                self.__bench_store.record(time.time()))

    def __measure_again(self, kind, image):
        """Measures again the proof the record step names: the bench record
        ('bench'), dropped so that the memory probe runs again, or the
        trustedzone record of `image` ('trustedzone'), dropped with its test
        marked to run again (capability.RecordStore.drop_for_retest) at once."""
        if kind == 'bench':
            self.__bench_store.drop()
            self.__probe_retry = (0, 0.0)
            self.logger.info("The bench record is dropped: the memory probe runs again")
            return
        if image is None:
            return
        self.__record_store.drop_for_retest(image)
        integration_test_remeasure.add(image)
        integration_test_retry[image] = (0, 0.0)
        self.logger.info(f"The capability record of {image} is dropped: its integration test runs again")

    def __record_tick(self, renew=False):
        """The tick of the node's record (record_step.RecordStep.tick, with
        `renew`); a tick that raises is logged and the next runs again."""
        try:
            self.__record_step.tick(renew)
        except Exception as e:
            self.logger.warning(f"The record step failed ({e}); next tick")

    def resume_processing(self):
        """The handle's idle loop, a pass every block time until the
        network's stop (stop_of): the tick of matching (__matching_tick),
        whose standing ticks the node's record (__record_tick), the
        placement's tick (__placement_tick), the node's acceptance of a
        hand-over and its keeper's places (__keeper_tick), the void of the
        acceptance of its own announced hand-overs (__own_handover_tick), the
        farm's join (__farm_tick),
        the minute's read of the ended
        orders' outcomes (__verdicts_tick), and the duties on the node's own
        machine (__local_duties): the IPFS
        cleanup and peering, the storage's connection state and,
        while no task runs, the holds of the enclave environment and of the
        object store's buckets tried again (__retry_holds), then the start's integration tests where the slot
        held them back (__run_start_integration_tests), else those that are
        due (__maybe_retry_integration_tests). The tick beside what runs
        (__tick_meanwhile) is made after each of the first and from the waits
        of the others (__waiting). No duty waits for the task
        slot. A duty that raises is logged and the next pass runs it
        again."""
        stop = stop_of(self.__network)
        while not stop.is_set():

            # A network without an -unsafe trustedzone does nothing while the
            # platform runs those alone, looked at again every
            # UNSAFE_ONLY_LOOK_SECONDS, but look after the open windows of
            # its orders' files (__maybe_sync_ipfs_peers).
            if self.__stopped_on_unsafe_only_platform():
                if self.__file_windows:
                    self.__maybe_sync_ipfs_peers()
                stop.wait(UNSAFE_ONLY_LOOK_SECONDS)
                continue

            try:
                for bound, duty in ((self.__matching, self.__matching_tick), (self.__placement, self.__placement_tick),
                                    (self.__acceptor_place, self.__keeper_tick),
                                    (self.__own_handover, self.__own_handover_tick), (True, self.__farm_tick),
                                    (True, self.__verdicts_tick)):
                    if bound is not None:
                        duty()
                        self.__tick_meanwhile()
                with self.__waiting(self.__tick_meanwhile):
                    self.__local_duties()
            except Exception as e:
                self.logger.warning(f"An idle duty failed ({e}); next pass")
            stop.wait(int(self.__network_config.block_time))

    def __local_duties(self):
        """The duties of an idle pass on the node's own machine, Kubo, docker
        and the object store (resume_processing), what the pass's waits ask
        asked between them: the expired pins reclaimed, at most once per
        IPFS_CLEANUP_INTERVAL_MINUTES; the collection the free disk or a
        removed image tree asks, which waits with a clean-up pass that gave
        way; the peering with the validators' IPFS nodes,
        at most once per IPFS_PEER_SYNC_SECONDS; the Storage's connection
        state, which follows the daemon's answer; the certified builds of the
        network's trustedzones asked for (__look_at_builds); and, while no
        task runs,
        the holds tried again, then the start's integration tests while they
        are pending, else those that are due."""
        gave_way = self.__maybe_clear_ipfs_cache()
        ask_meanwhile()
        if not gave_way:
            self.__collect_asked_garbage()
            ask_meanwhile()
        self.__maybe_sync_ipfs_peers()
        self.storage.api_up = self.storage.connect(1)
        ask_meanwhile()
        self.__look_at_builds()
        if get_task_running_on():
            return
        self.__retry_holds()
        ask_meanwhile()
        if self.__start_tests_pending:
            self.__start_tests_pending = not self.__run_start_integration_tests()
        else:
            self.__maybe_retry_integration_tests()

    def get_env_for_integration_test(self):
        """The integration test's .env (utils.integration_env): the
        trustedzone writes the capability record for ETNY_NODE_ADDRESS, this
        node's wallet."""
        return integration_env(self.__address)

    def build_prerequisites_integration_test(self, bucket_name, order_id, compose, deadline, env_content=None,
                                             probe_size=None):
        """Prepares the integration test's bucket `bucket_name` (its .env:
        the integration test's, get_env_for_integration_test, or
        `env_content` where given, a memory probe's, probe_run.probe_env)
        as an order's is prepared and writes its docker-compose.yml from
        `compose` (compose_form.ComposeValues;
        __write_order_compose), the memory probe's of `probe_size` GiB where
        one is given. Returns None where every call of the object
        store answered Ok, in this order: the clean-up of the bucket
        (delete_bucket, read back), its creation (create_bucket: a bucket
        this call made) and the upload of .env; otherwise the text of the
        first call that did not (__object_store_step), nothing after it
        asked of the store. The answers are recorded for the bucket
        (record_bucket_preparation), but for a step the deadline ends where
        the store took its requests. The store's calls and the compose's CAS
        resolution end by `deadline` (time.monotonic();
        SwiftStreamService.within, __write_order_compose), and
        utils.DeadlinePassed is raised where it passes among them."""
        # The test's .env is written first: a value of it that holds a line
        # end or a NUL (utils.env_file_text) raises before the object store
        # is asked anything for the test.
        self.order_folder = self.order_path(order_id, f'etny-order-{order_id}')
        self.create_folder_v1(self.order_folder)
        self.generate_enclave_env_file(f'{self.order_folder}/.env',
                                       self.get_env_for_integration_test() if env_content is None else env_content)
        store = self.swift_stream_service
        run = store_access.StoreRun(
            store_access.INTEGRATION_TEST_RUN if probe_size is None else store_access.PROBE_RUN, bucket_name, {})
        steps = [("the clean-up of the integration bucket", STEP_CLEAN_UP, lambda: store.delete_bucket(bucket_name)),
                 ("the creation of the integration bucket", STEP_CREATION, lambda: store.create_bucket(bucket_name))]
        with store.within(deadline):
            for step, kind, call in steps:
                failed = self.__object_store_step(order_id, step, bucket_name, kind, call)
                if failed is not None:
                    return failed
            self.__write_order_compose(order_id, compose, run, deadline, probe_size=probe_size)
            failed = self.__object_store_step(order_id, "the upload of .env", bucket_name, STEP_UPLOAD,
                                              lambda: self.__upload_staged(run, ".env", f'{self.order_folder}/.env'))
        if failed is None:
            record_bucket_preparation(self.logger, bucket_name, None)
        return failed

    def __live_order(self):
        """The id of a live order of the node on this network's PoX:
        ordersOfNode at the newest header, its last order where liveOrders is
        above 0; None for none. A read that fails raises."""
        head = self.__pox_client.header()
        orders = self.__pox_client.view('ordersOfNode', self.__address, block=head.number)
        return int(orders.lastOrderId) if int(orders.liveOrders) and orders.found else None

    def __tick_meanwhile(self):
        """What the idle loop's pass makes at its own pace, made while
        something longer runs on its thread (an integration test, a memory
        probe, the steps of an enclave environment's start, the pull before a
        placement): the tick an order's run makes, with no run
        (__in_order_tick: the slot's heartbeat), order_run.BEAT_SECONDS after
        matching's last, once the standing and the acceptance are bound; and,
        while the members' window of an order's files is open, its upkeep
        with the validators' IPFS nodes (__maybe_sync_ipfs_peers). Nothing it
        raises goes on."""
        try:
            if (self.__matching is not None and self.__standing is not None and self.__acceptance is not None
                    and time.monotonic() - self.__ticked_at >= order_run.BEAT_SECONDS):
                self.__in_order_tick()
            if self.__file_windows:
                self.__maybe_sync_ipfs_peers()
        except Exception as e:
            self.logger.warning(f"The tick beside a test, a probe or a pull failed ({e}); it is made again in "
                                f"{order_run.BEAT_SECONDS} s")

    @contextlib.contextmanager
    def __waiting(self, asks):
        """While it stands, the fetches and the docker commands this thread
        waits for ask `asks()` ENCLAVE_CONTAINER_POLL_SECONDS after it last
        returned (utils.asking): where it raises GaveWay the wait ends, a
        fetch as at its deadline and a command as at its time limit
        (utils.WaitGaveWay), and GaveWay is raised from here once it
        returned."""
        asked_at = time.monotonic()

        def meanwhile():
            nonlocal asked_at
            if time.monotonic() - asked_at < ENCLAVE_CONTAINER_POLL_SECONDS:
                return
            try:
                asks()
            except GaveWay as way:
                raise WaitGaveWay(str(way)) from way
            asked_at = time.monotonic()
        try:
            with asking(meanwhile):
                yield
        except WaitGaveWay as way:
            raise GaveWay(str(way)) from None

    def __give_way(self, taking=False):
        """The tick beside what runs (__tick_meanwhile); then, where the
        integration test or memory probe that runs takes the
        task slot itself (__own_slot_run), raises GaveWay naming an order of
        the node that appeared on a network of the process
        (order_appeared), the successor of a hand-over the node accepted
        since the run began that falls due before its bounds
        (OWN_RUN_SECONDS) are over, or an announced hand-over that waits for
        the node's offer (acceptance.offer_awaited), which the standing
        replaces while no task runs; where it is about to take the slot
        (`taking`), also
        where a network's orders were not read: no slot is taken, and nothing
        of an order's enclaves removed, on a read that failed, and the next
        test or probe is started ORDERS_UNREAD_WAIT_SECONDS later
        (__own_runs_wait)."""
        self.__tick_meanwhile()
        if not self.__own_slot_run:
            return
        due = acceptance.earliest_due()
        if due is not None and self.__own_run_until is not None and due < self.__own_run_until:
            raise GaveWay(f"the successor of a hand-over the node accepted falls due at {standing.utc(due)}")
        awaited = acceptance.offer_awaited()
        if awaited is not None:
            network, order = awaited
            raise GaveWay(f"the hand-over of order {order} on {network} waits for the node's offer to state the "
                          f"order's GFLOPS")
        appeared = order_appeared(self.logger)
        if appeared is None:
            return
        network, order = appeared
        if order is not None:
            raise GaveWay(f"order {order} of the node appeared on {network}")
        if taking:
            self.__orders_unread_until = time.monotonic() + ORDERS_UNREAD_WAIT_SECONDS
            raise GaveWay(f"the orders of the node on {network} were not read",
                          f"it is tried again in {ORDERS_UNREAD_WAIT_SECONDS} s")

    def __own_runs_wait(self):
        """Whether no integration test and no memory probe that takes the task
        slot itself is started now: for ORDERS_UNREAD_WAIT_SECONDS after one
        gave way to orders not read (__give_way), while an announced
        hand-over waits for the node's offer (acceptance.offer_awaited), and
        while an acceptance of a hand-over falls due near
        (__acceptance_near)."""
        return (time.monotonic() < self.__orders_unread_until or acceptance.offer_awaited() is not None
                or self.__acceptance_near())

    def __acceptance_near(self):
        """Whether an acceptance of a hand-over stands on a network of the
        process whose successor falls due within OWN_RUN_SECONDS, or fell due
        already (acceptance.earliest_due): no integration test and no memory
        probe that takes the task slot itself is started while it does, so
        that the idle loop asks the acceptor's place (__keeper_tick) at each
        pass from the due block on. Said once a due moment."""
        due = acceptance.earliest_due()
        if due is None or due - time.time() >= OWN_RUN_SECONDS:
            return False
        if self.__near_due_said != due:
            self.__near_due_said = due
            self.logger.info(f"The successor of a hand-over the node accepted falls due at {standing.utc(due)}: no "
                             f"integration test or memory probe is started until the acceptance has ended")
        return True

    def __take_slot_for_run(self):
        """The task slot of an integration test or a memory probe that takes
        it itself (__own_slot_run), its files fetched: taken where every
        network's orders were read, none of the node appeared (__give_way)
        and it is free; GaveWay where it is
        held. Nothing where the caller holds the slot."""
        if not self.__own_slot_run:
            return
        self.__give_way(taking=True)
        if not try_acquire_task_slot(self.__network):
            raise GaveWay(f"the task slot is held by {get_task_running_on() or 'another network'}")
        self.__run_slot_taken = True

    def __end_own_slot_run(self):
        """The end of the run of an integration test or a memory probe: the
        slot given back where the run took it itself, and its image tree no
        more one in use."""
        if self.__run_slot_taken:
            release_task_slot(self.__network)
        self.__run_slot_taken = False
        self.__own_slot_run = False
        self.__own_run_until = None
        self.__test_tree = None
        self.__image_tested = None

    def __clean_up_integration_test(self):
        """Removes the environment of the integration test or memory probe
        that ran (__enclave_environment_down) and the integration bucket,
        within TEST_STORE_SECONDS (SwiftStreamService.within);
        nothing for a run that takes the task slot itself and has not taken
        it, whose environment and bucket are the slot holder's."""
        if self.__own_slot_run and not self.__run_slot_taken:
            return
        logger = self.logger
        try:
            self.__enclave_environment_down()
            logger.debug('Cleaning up swift-stream integration bucket.')
            with self.swift_stream_service.within(time.monotonic() + TEST_STORE_SECONDS):
                self.swift_stream_service.delete_bucket(self.integration_bucket_name)
        except (Exception, DeadlinePassed) as e:
            logger.warning(f"Unable to clean container: {e}")

    def __run_integration_test(self, image, deadline=None):
        """Run trustedzone `image`'s integration test on the registry's latest
        image of that name; (the IPFS hash of that image, the text of
        capability.etny, the text of capability.time.etny), the two texts
        None when the enclave wrote no such object, when its enclave produced
        the test result, None when none did or the registry holds no image of
        that name. The caller holds integration_test_lock and the task
        slot, or the test takes the slot once its files are fetched
        (__take_slot_for_run, GaveWay where it gives way). A test whose
        enclaves were started and wrote no context_test.etny within its bound
        is logged as one "this platform does not run"; one whose wait ended
        with no answer of the object store (wait_for_enclave_v2), and one
        whose context_test.etny the store did not give (OBJECT_NOT_READ), is
        logged with that and judged nothing; one whose
        environment did not start (EnclaveFailed of the start) is logged with
        the start's reason alone.

        `deadline` (time.monotonic(), None for none) is the deadline of the
        order whose backstop runs the test: the registry's read
        (utils.read_within), the fetches, the start, the enclave wait and the
        store's reads of the test's objects (SwiftStreamService.within) end
        by it as well as by their own deadlines, and utils.DeadlinePassed is
        raised where it passes outside the fetches and the preparation, whose
        end fails the test here. The removal of the test's environment and
        bucket (__clean_up_integration_test) is not ended by it."""
        logger = self.logger
        until = math.inf if deadline is None else deadline

        logger.info(f'Running integration test of {image} ({self.__trustedzones[image]}).')

        found = read_within(lambda: self.__latest_trustedzone_image(image), deadline,
                            "the read of the image registry's latest image")
        if found is None:
            logger.warning(f'Integration test of {image}: the image registry holds no such image.')
            return None
        enclave_image_hash, docker_compose_hash = found
        if integration_test_judged.get(image) != found:
            integration_test_judged.pop(image, None)
        self.__test_tree = enclave_image_hash
        self.integration_bucket_name = INTEGRATION_BUCKET
        order_id = 'integration_test'
        integration_test_file = 'context_test.etny'

        logger.info(f"Integration test of {image}: image {enclave_image_hash}, compose {docker_compose_hash}")

        # The registered compose is held to the form, as an order's is,
        # before the tree is fetched: a compose outside the form fails the
        # test. The fetches end ORDER_FETCH_SECONDS from here and carry an order's
        # bounds in bytes (__integration_limits), and the start ends
        # ORDER_START_SECONDS from their end (__order_start_deadline), each
        # at most `deadline`: a fetch ended at its deadline or its bound
        # fails the test.
        fetch_deadline = min(time.monotonic() + ORDER_FETCH_SECONDS, until)
        fetch_passed = (f"its files were not fetched within {ORDER_FETCH_SECONDS} s" if deadline is None
                        or fetch_deadline < deadline else "the order that runs it reached its deadline")
        limits = self.__integration_limits()
        compose = None
        try:
            with self.__waiting(self.__give_way):
                fetched = self.storage.download_many([docker_compose_hash], kind=FILE_KIND, attempts=10, delay=3,
                                                     deadline=fetch_deadline, limit=limits['compose'])
            if fetched:
                compose, refusal = self.__order_compose(f'{self.cache_config.base_path}/{docker_compose_hash}',
                                                        "its registered compose")
                if refusal:
                    logger.warning(f'Integration test of {image}: {refusal}')
                    self.__test_judged = found
                    self.__clean_up_integration_test()
                    return None
                with self.__waiting(self.__give_way):
                    fetched = self.__fetch_image_tree(enclave_image_hash, attempts=10, delay=3,
                                                      deadline=fetch_deadline, limit=limits['tree'])
        except BoundReached as reached:
            logger.warning(f'Integration test of {image}: {reached}')
            self.__test_judged = found
            self.__clean_up_integration_test()
            return None
        except ArchiveRefused:
            logger.warning(f'Integration test of {image}: the node refuses the content of its image.')
            self.__test_judged = found
            self.__clean_up_integration_test()
            return None
        except DeadlinePassed as passed:
            logger.warning(f'Integration test of {image}: {passed}; {fetch_passed}')
            if deadline is not None and fetch_deadline >= deadline:
                # The order's deadline ended the fetch: its backstop
                # (__run_integration_test_if_due) cleans up and leaves the
                # test's retry as it stood.
                raise
            self.__clean_up_integration_test()
            return None
        if not fetched:
            logger.warning(f'Integration test of {image}: its image could not be downloaded from IPFS.')
            self.__clean_up_integration_test()
            return None
        # Its files fetched, a test that takes the task slot itself takes it
        # here, or gives way (GaveWay).
        self.__take_slot_for_run()
        start_deadline = min(self.__order_start_deadline(time.monotonic()), until)

        os.chdir(self.cache_config.base_path)

        logger.debug("Running docker swift-stream")
        left = start_deadline - time.monotonic()
        if left > 0:
            object_store_up(logger, min(OBJECT_STORE_UP_SECONDS, left))

        logger.debug(f'Preparing prerequisites for integration test')

        # As an order's: the containers of an earlier environment are removed
        # and read back, then the bucket is prepared, every answer read; a
        # test whose bucket is not prepared fails and starts no enclave.
        try:
            standing = remove_enclave_environment(logger, ENVIRONMENT_CONTAINER_NAMES, start_deadline)
            if standing is not None:
                unprepared = f"the containers of an earlier environment were not removed ({standing})"
            else:
                unprepared = self.build_prerequisites_integration_test(self.integration_bucket_name, order_id,
                                                                       compose, start_deadline)
        except DeadlinePassed as passed:
            unprepared = str(passed)
        except Exception as e:
            logger.error("Unable to build prerequisites, cleaning up cache")
            self.storage.rm(enclave_image_hash)
            self.ipfs_cache.rem(enclave_image_hash)
            self.storage.rm(docker_compose_hash)
            self.ipfs_cache.rem(docker_compose_hash)
            raise Exception(f"Integration test initialization failed: {e}")
        if unprepared is not None:
            logger.warning(f'Integration test of {image}: {unprepared}')
            self.__clean_up_integration_test()
            return None

        # `started`: whether the test's enclaves were started. A start that
        # fails (EnclaveFailed) is logged with its reason alone.
        started = False
        try:
            self.__start_enclave_environment(enclave_image_hash, compose, start_deadline)
            started, self.__test_judged = True, found
            logger.debug('Waiting for execution of integration test enclave')
            status_enclave = self.wait_for_enclave_v2(
                self.integration_bucket_name, integration_test_file,
                min(INTEGRATION_TEST_SECONDS, time_left(deadline, "the integration test's enclave wait")))
        except EnclaveFailed as e:
            logger.warning(f'Integration test of {image}: {e}')
            status_enclave = False

        # context_test.etny is read up to CONTEXT_TEST_OBJECT_MAX_BYTES; one
        # past that is a test that produced no result, as one not written is;
        # "this platform does not run it" is said of a test whose enclaves
        # were started. One whose wait ended with no answer of the object
        # store, and one whose object the store did not give, judged nothing.
        status, unanswered = False, None
        if status_enclave is None:
            unanswered = f'whether its enclave wrote {integration_test_file} at the end of its wait'
        elif status_enclave:
            status, answer = self.__test_object(integration_test_file, CONTEXT_TEST_OBJECT_MAX_BYTES, deadline)
            if not status and answer == OBJECT_NOT_READ:
                unanswered = f'to the read of {integration_test_file}, which its enclave wrote'
        if unanswered is not None:
            logger.warning(f'Integration test of {image} produced no result: the object store gave no answer '
                           f'{unanswered}.')
            self.__test_judged = None
            self.__clean_up_integration_test()
            return None

        if not status:
            if started:
                logger.warning(f'Integration test of {image} produced no result: this platform does not run it.')
            self.__clean_up_integration_test()
            return None

        logger.info(f"Integration test of {image} passed on {self.__network} (image {enclave_image_hash})")
        # The tree's LAS, kept for the orders of this trustedzone
        # (__start_enclave_environment) in place of what an earlier pass
        # kept: the image ID the record holds for its LAS reference, read
        # when the tree was pulled (utils.enclave_image_ids), with the tree,
        # under cache_config.tested_las_id_filepath with its holder tag
        # (__keep_tested_las), then the LAS reference under
        # cache_config.tested_las_filepath (utils.las_of_tested_tree). A
        # compose without a las service removes the ID file and writes an
        # empty LAS file; one whose LAS reference the record gives no ID
        # removes both files.
        base_path = str(self.cache_config.base_path)
        las_file = self.cache_config.tested_las_filepath(image)
        id_file = self.cache_config.tested_las_id_filepath(image)
        try:
            las = compose_form.IMAGE_REFERENCES[compose_form.LAS] if compose_form.LAS in compose.services else None
            las_id = enclave_image_ids(base_path, enclave_image_hash).get(las) if las is not None else None
            if las is None:
                Path(id_file).unlink(missing_ok=True)
                write_beside(las_file, '')
            elif las_id is None:
                for kept in (id_file, las_file):
                    Path(kept).unlink(missing_ok=True)
                logger.warning(f"Integration test of {image}: the record holds no image ID for its LAS image "
                               f"{las}; the tested LAS is not kept")
            else:
                self.__keep_tested_las(image, enclave_image_hash, las, las_id)
                write_beside(las_file, f'{las}\n')
        except OSError as e:
            logger.warning(f"Integration test of {image}: its tested LAS is not kept ({e})")
        # The capability record's objects, written before context_test.etny
        # and read before the bucket is wiped, up to
        # CAPABILITY_OBJECT_MAX_BYTES and CAPABILITY_TIME_OBJECT_MAX_BYTES; a
        # trustedzone without a validator set writes no capability.time.etny.
        # An object not read whole, or not UTF-8, is taken as one not
        # written (None).
        texts = []
        for name, max_bytes in ((capability.CAPABILITY_OBJECT, CAPABILITY_OBJECT_MAX_BYTES),
                                (capability.CAPABILITY_TIME_OBJECT, CAPABILITY_TIME_OBJECT_MAX_BYTES)):
            found, raw = self.__test_object(name, max_bytes, deadline)
            try:
                texts.append(raw.decode('utf-8') if found else None)
            except UnicodeDecodeError:
                texts.append(None)
        self.__clean_up_integration_test()
        return enclave_image_hash, texts[0], texts[1]

    def __run_integration_test_if_due(self, image, deadline=None, own_slot=False):
        """Run `image`'s integration test unless it passed already with no
        re-measure pending (integration_test_remeasure) or its retry is not
        yet due, and record the outcome: the hash of the image a passed test
        ran on, replacing the standing pass and record, or the next attempt
        after a backoff that doubles from INTEGRATION_TEST_RETRY_MIN_SECONDS
        up to INTEGRATION_TEST_RETRY_MAX_SECONDS, a standing pass left as it
        is, and, of a failed test that judged its image, that image
        (integration_test_judged). A test that passes and admits no capability record where one is
        expected of it (__record_expected) moves the pass to its image,
        keeps the record that stands (capability.RecordStore.put_pass) and
        runs again after that backoff, until one admits a record. A test is
        not started while docker
        holds no registry image (held_registry_image): it waits
        REGISTRY_TEST_WAIT_SECONDS, its failure count left as it is, and the
        line logged says so with the last line the registry image's pull
        printed. Returns False where that held the test back, True where it
        ran or was not due. Without `own_slot` the caller holds the task
        slot. With it the test fetches its files without the slot, takes the
        slot then (__take_slot_for_run) and gives it back at its end; where
        the slot is held, or an order of the node appears on a network of
        the process in its fetches, its start or its wait, it gives
        way (GaveWay): its environment and the integration bucket are removed
        where it had taken the slot, nothing of the test is recorded (no
        failure, no backoff), one line says so and None is returned; it runs
        again once what held it back has ended. Nor is it started, None
        too, while the successor of a hand-over the node accepted falls due
        nearer than the test's bounds, or a minute after one gave way to
        orders not read (__own_runs_wait).

        `deadline` (time.monotonic(), None for none) is an order's, whose
        backstop runs the test (__retest_requirement): the registry image's
        pull, every step of the test (__run_integration_test) and the read of
        its record's validator seat (__admit_capability_record) take what is
        left of it. A test the deadline ends (utils.DeadlinePassed, or a test
        that did not pass once the deadline has passed) removes its
        environment and its bucket, as a test that raises does, and leaves
        the test's failure count and retry time as they stood; those
        removals have their own bounds. From the wait for another network's
        test on, what the test waits for asks the tick beside it
        (__waiting, __tick_meanwhile)."""
        logger = self.logger
        with self.__waiting(self.__tick_meanwhile), one_test_at_a_time():
            if image in integration_test_passed and image not in integration_test_remeasure:
                return True
            failures, due_at = integration_test_retry.get(image, (0, 0.0))
            if time.monotonic() < due_at:
                return True
            if own_slot and self.__own_runs_wait():
                return None
            self.__own_slot_run = bool(own_slot)
            self.__own_run_until = time.time() + OWN_RUN_SECONDS
            self.__test_judged = None
            self.__image_tested = image
            try:
                try:
                    pull_seconds = min(REGISTRY_PULL_SECONDS,
                                       time_left(deadline, "the integration test's registry image"))
                    if held_registry_image(pull_seconds) is None:
                        integration_test_retry[image] = (failures, time.monotonic() + REGISTRY_TEST_WAIT_SECONDS)
                        logger.warning(f"Integration test of {image} waits: docker holds no registry image (the "
                                       f"last pull: {registry_image['said'] or 'none yet'}); it is tried again in "
                                       f"{REGISTRY_TEST_WAIT_SECONDS} s")
                        return False
                    tested = self.__run_integration_test(image, deadline)
                except GaveWay as way:
                    logger.info(f"Integration test of {image} gives way: {way}; {way.again}, counted as no failure")
                    if self.__run_slot_taken:
                        self.__clean_up_integration_test()
                    return None
                except DeadlinePassed as passed:
                    # A run the order's deadline ends, or does not let begin,
                    # leaves the test's failure count and its retry time as
                    # they stood.
                    logger.warning(f"Integration test of {image} ended at the deadline of the order that runs it: "
                                   f"{passed}; its retry stands as it was")
                    self.__clean_up_integration_test()
                    return True
                except Exception as e:
                    # A test that raises removes its environment and its
                    # bucket as each of its other ways out does.
                    logger.warning(f"Integration test of {image} failed: {e}")
                    self.__clean_up_integration_test()
                    tested = None
                if not tested and deadline is not None and time.monotonic() >= deadline:
                    logger.warning(f"Integration test of {image} ended at the deadline of the order that runs it; "
                                   f"its retry stands as it was")
                    return True
                if tested:
                    image_hash, capability_etny, capability_time_etny = tested
                    record = self.__admit_capability_record(image, capability_etny, capability_time_etny, deadline)
                    integration_test_passed[image] = image_hash
                    integration_test_judged.pop(image, None)
                    placement.images_of(self.__network, logger).admitted(image_hash)
                    if record is not None or not self.__record_expected(image):
                        self.__record_store.put(image, image_hash, time.time(), record)
                        integration_test_remeasure.discard(image)
                        integration_test_retry.pop(image, None)
                        return True
                    self.__record_store.put_pass(image, image_hash, time.time())
                    integration_test_remeasure.add(image)
                elif self.__test_judged is not None:
                    integration_test_judged[image] = self.__test_judged
                failures += 1
                backoff = min(INTEGRATION_TEST_RETRY_MIN_SECONDS * 2 ** (failures - 1),
                              INTEGRATION_TEST_RETRY_MAX_SECONDS)
                integration_test_retry[image] = (failures, time.monotonic() + backoff)
                if tested:
                    stands = self.__record_store.get(image)['record'] is not None
                    logger.warning(f"Integration test of {image} passed and admitted no capability record; "
                                   f"{'the record that stands is kept' if stands else 'the node holds none of it'}, "
                                   f"and it runs again in {backoff // 60} min")
                    return True
                logger.warning(f"Integration test of {image} failed {failures} time(s); "
                               f"next attempt in {backoff // 60} min")
                return True
            finally:
                self.__end_own_slot_run()

    def __validator_registry_address(self):
        """This network's ValidatorRegistry (config.validator_registry_addresses),
        '' for none."""
        return (config.validator_registry_addresses.get((self.__network_config.name or "").upper()) or "").strip()

    def __record_expected(self, image):
        """Whether a passed integration test of `image` admits a capability
        record on this network: the image requires dcap and the network has a
        validator set (capability.capability_record_from)."""
        return (self.__trustedzones[image] == capability.ADMITTED_REQUIREMENT
                and bool(self.__validator_registry_address()))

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

    def __admit_capability_record(self, image, capability_etny, capability_time_etny, deadline=None):
        """The capability record of `image`'s passed integration test when it
        is admitted (capability.capability_record_from: the record names
        this wallet and this network's chain id and PoX contract, a seated
        validator signed both time statements, the image requires dcap, the
        network has a validator set, the run length, gflops, cuv and t1 are
        within the bounds, the record passes the closing checks and the rate
        bound), None otherwise, the reason logged. A registry read that
        fails, or that `deadline` (time.monotonic(), None for none;
        utils.read_within) ends, refuses the record and keeps the test's
        pass."""
        logger = self.logger
        registry = self.__validator_registry_address()
        try:
            record, reason = capability.capability_record_from(
                capability_etny, capability_time_etny, self.__address, self.__trustedzones[image], bool(registry),
                time.time(), self.__network_config.chain_id, self.__network_config.contract_address, registry,
                lambda address: read_within(lambda: self.__is_seated(address), deadline,
                                            "the read of the validator's seat"))
        except (Exception, DeadlinePassed) as e:
            record, reason = None, f"the validator seat could not be read ({e})"
        if record is None:
            logger.info(f"Integration test of {image}: no capability record admitted: {reason}")
            return None
        logger.info(f"Integration test of {image}: record admitted (gflops {record['gflops']} "
                    f"({record['gflops'] / GFLOPS_PER_CU:.2f} CU), cuv {record['cuv']}, "
                    f"validator {record['validator']}, t1 {record['t1']}, blocks {record['block0']}..{record['block1']})")
        return record

    def __say_forgotten_passes(self):
        """One line for each integration test of this network whose pass the
        record store dropped at its load (RecordStore.forgotten): the test is
        due as one that never passed."""
        for image in self.__integration_images:
            if image in self.__record_store.forgotten:
                self.logger.info(f"Integration test of {image}: its stored pass does not say that its enclaves ran "
                                 f"with users of the object store; it is dropped with its capability record, and the "
                                 f"test runs again")

    def __load_passed_integration_tests(self):
        """Loads the passed tests of this network's images from the record
        store into integration_test_passed, one due for its re-measure
        (capability.remeasure_due) or without its tested LAS kept, as docker
        answers (__tested_las_kept), or whose record the store dropped at a load
        (below CU_VERSION_MIN or without gflops) or whose last pass admitted
        none (RecordStore.retest_pending, held in the file until a record is
        admitted) into integration_test_remeasure
        as well (it runs again at once, the pass standing), and drops the records
        that reached CU_TTL_SECONDS; then marks the loaded tests the image
        registry's latest made stale."""
        now = time.time()
        for image in self.__integration_images:
            entry = self.__record_store.get(image)
            if entry is None:
                continue
            if entry.get('record') is not None and capability.record_expired(entry['record']['t1'], now):
                self.logger.info(f"The capability record of {image} reached CU_TTL_SECONDS; dropped")
                self.__record_store.drop_record(image)
            integration_test_passed[image] = entry['image_hash']
            self.logger.info(f"Integration test of {image} passed at {entry['passed_at']} on {entry['image_hash']}"
                             f"{' with a capability record' if entry.get('record') else ''}; loaded")
            if self.__record_store.retest_pending(image) and image not in integration_test_remeasure:
                self.logger.info(f"Integration test of {image}: its last pass admitted no capability record, or "
                                 f"the stored one is dropped (below CU_VERSION_MIN {CU_VERSION_MIN} or without "
                                 f"gflops); it runs again")
                integration_test_remeasure.add(image)
                integration_test_retry[image] = (0, 0.0)
            elif capability.remeasure_due(entry['passed_at'], now) and image not in integration_test_remeasure:
                self.logger.info(f"Integration test of {image}: its re-measure is due: it runs again")
                integration_test_remeasure.add(image)
                integration_test_retry[image] = (0, 0.0)
            elif (image not in integration_test_remeasure
                  and self.__tested_las_kept(image, entry['image_hash']) is False):
                self.logger.info(f"Integration test of {image}: its tested LAS is not kept; it runs again")
                integration_test_remeasure.add(image)
                integration_test_retry[image] = (0, 0.0)
        self.__mark_stale_integration_tests(self.__integration_images)

    def __maybe_retry_integration_tests(self):
        """Run this network's integration tests that are out of date
        (utils.integration_tests_due): one whose tested image is no longer
        the registry's latest of its name (read at most every
        INTEGRATION_TEST_REGISTRY_CHECK_SECONDS), one whose re-measure is
        pending, one that failed and whose backoff has elapsed. Each test,
        and then the memory probe, fetches its files without the task slot
        and then takes it itself, as an order does, never waiting for it
        (__run_integration_test_if_due with own_slot, __run_probe_if_due); a
        test that gives way ends the pass, the next pass tests again. None is
        started while the successor of a hand-over the node accepted falls
        due nearer than their bounds, or within a minute of one that gave way
        to orders not read (__own_runs_wait). The
        probe runs after the tests, whose trustedzone record its share check
        reads; the tests alone set tests_settled."""
        if self.__replication_only or config.skip_integration_test:
            return
        now = time.monotonic()
        if now - self.__last_registry_check_at >= INTEGRATION_TEST_REGISTRY_CHECK_SECONDS:
            self.__last_registry_check_at = now
            self.__mark_stale_integration_tests(self.__integration_images)
        due = integration_tests_due(self.__integration_images, integration_test_passed, integration_test_remeasure,
                                    integration_test_retry, now)
        probe = self.__probe_due(time.time(), now)
        if not (due or probe) or self.__own_runs_wait():
            return
        ran = []
        for image in due:
            outcome = self.__run_integration_test_if_due(image, own_slot=True)
            if outcome is None:
                break
            ran.append(outcome)
        else:
            if probe:
                self.__run_probe_if_due()
        if due:
            if len(ran) == len(due) and all(ran):
                tests_settled(self.__network).set()
            self.__log_runnable_trustedzones()

    def __probe_due(self, now, monotonic):
        """Whether the memory probe runs: on a network that names a
        ValidatorRegistry (the network's CAS gives the probe its
        key), with a probe name set (config probe_image) and a trustedzone
        record advertised (a bench record proves nothing beside none), while
        the stored bench record is due (bench_record.BenchStore.remeasure_due:
        none, or its re-measure margin reached) or its entry names a larger
        size that was not judged (BenchStore.unjudged), and the backoff after
        a run that admitted none or left such a size has passed."""
        if not (self.__validator_registry_address() and self.__network_config.probe_image):
            return False
        store = self.__bench_store
        if self.__advertised_record() is None or not (store.remeasure_due(now) or store.unjudged is not None):
            return False
        return monotonic >= self.__probe_retry[1]

    def __run_probe_if_due(self):
        """Runs the memory probe of the largest listed size that admits a
        bench record (probe_run.run_largest over probe_run.sizes_to_try of
        the offer's memory figure, the probes found by __find_probe and run
        by __run_probe), on the EPC claim of epc_claim.read_claim lowered by
        the network's epc_mib, and stores the record (bench_record.BenchStore).
        A claim that is not read runs no probe. A run that admits no record
        leaves the stored one standing until it expires and tries the same
        claim again after a backoff doubling from
        INTEGRATION_TEST_RETRY_MIN_SECONDS up to
        INTEGRATION_TEST_RETRY_MAX_SECONDS. A smaller size is tried
        where the larger one has no probe, where its enclave was started and
        gave no record that is admitted, and where it was not started or not
        judged (ProbeNotJudged: a read of the image registry or of a seat, a
        fetch, a step of the object store or the start that failed) and no
        stored record of its size or of a larger one stands. Where one
        stands, a size not judged ends the run, so that no smaller size's
        record takes that one's place for it, and every size is tried again
        after the backoff. The largest size above the admitted record's that
        was not judged is kept beside it (BenchStore.unjudged): while one is
        and the record is not due itself, the probe runs again after the same
        backoff, over the sizes above the record's alone, and such a run
        leaves the record as it stands, or puts a larger size's in its place,
        and keeps the largest size it did not judge, None once it judged
        each. The fetches of the sizes above the record that stands share
        probe_run.LARGER_SIZES_FETCH_SECONDS (probe_run.FetchSeconds), each
        other size's have ORDER_FETCH_SECONDS. A run that
        raises removes its environment and its bucket before it gives its
        slot back, where it had taken it (__run_probe_own_slot), as an
        integration test that raises does, and a probe it ends counts as one
        that admitted none. While docker holds no registry image
        (held_registry_image) the probe waits REGISTRY_TEST_WAIT_SECONDS, its
        backoff left as it is.
        The run of each size fetches its files without the task slot and
        takes the slot then (__take_slot_for_run), giving it back at its
        end; a run that gives way (GaveWay: the slot held, or an order of the
        node that appeared in its fetches, its start or its wait)
        removes its environment and the integration bucket where it had taken
        the slot, ends the probe with one line and leaves its backoff as it
        is: the next pass runs it again."""
        logger = self.logger
        now = time.time()
        if not self.__probe_due(now, time.monotonic()):
            return
        if held_registry_image() is None:
            self.__probe_retry = (self.__probe_retry[0], time.monotonic() + REGISTRY_TEST_WAIT_SECONDS)
            logger.warning(f"The memory probe waits: docker holds no registry image (the last pull: "
                           f"{registry_image['said'] or 'none yet'}); it is tried again in "
                           f"{REGISTRY_TEST_WAIT_SECONDS} s")
            return
        record = probe = unjudged = None
        store, searched = self.__bench_store, False
        # The size above which alone this run tries the sizes, 0 for every
        # size.
        above = 0 if store.remeasure_due(now) else store.entry['size']
        try:
            advertised = self.__advertised_record()
            claim, source = epc_claim.read_claim(self.__network_config.epc_mib)
            if claim is None:
                logger.warning(f"The memory probe does not run: no EPC claim is read ({source})")
            else:
                logger.info(f"The memory probe runs on an EPC claim of {claim} MiB ({source})")
                sizes = [size for size in probe_run.sizes_to_try(self.__offer_figures().memory_gib) if size > above]
                fetches = probe_run.FetchSeconds(sizes, store.standing_size(now), ORDER_FETCH_SECONDS)
                probe, record, unjudged = probe_run.run_largest(
                    sizes, self.__find_probe,
                    lambda found: self.__run_probe_own_slot(found, claim, fetches),
                    lambda found, objects: self.__admit_bench_record(found, objects, advertised),
                    lambda: store.standing_size(time.time()), logger.info)
                searched = True
        except GaveWay as way:
            logger.info(f"The memory probe gives way: {way}; {way.again}, its backoff as it stands")
            return
        except Exception as e:
            logger.warning(f"The memory probe failed: {e}")
            record = None
        if record is not None:
            store.put(record, probe.image_hash, now, unjudged)
            logger.info(f"Probe {probe.size} GiB ({probe.name}, release {probe.release}): bench record admitted "
                        f"(encmem {record['encmem']} GiB, custorage {record['custorage']} GiB, epc {record['epc']} "
                        f"MiB, window {record['t1'] - record['t0']} s)")
        elif above and searched:
            store.judged(unjudged)
            if unjudged is None:
                logger.info(f"The memory probe admitted no record of a size above {above} GiB and left none of them to "
                            f"judge: the bench record of {above} GiB stands")
        stands = record is not None or above > 0
        if stands and store.unjudged is None:
            self.__probe_retry = (0, 0.0)
            return
        failures = self.__probe_retry[0] + 1
        backoff = min(INTEGRATION_TEST_RETRY_MIN_SECONDS * 2 ** (failures - 1), INTEGRATION_TEST_RETRY_MAX_SECONDS)
        self.__probe_retry = (failures, time.monotonic() + backoff)
        if stands:
            logger.warning(f"The memory probe did not judge {store.unjudged} GiB ({failures} time(s)): the bench "
                           f"record of {store.entry['size']} GiB stands, and the sizes above it alone are tried again "
                           f"in {backoff // 60} min")
            return
        logger.warning(f"The memory probe admitted no bench record {failures} time(s); next run in "
                       f"{backoff // 60} min")

    def __run_probe_own_slot(self, probe, claim, fetches):
        """__run_probe of `probe` on the EPC claim `claim`, its fetches within
        `fetches` (probe_run.FetchSeconds), taking the task slot
        itself once its files are fetched, given back at its end; a run that
        raises, one that gives way (GaveWay) among them, removes its
        environment and the integration bucket first where it had taken the
        slot, and nothing where it had not (__clean_up_integration_test).
        GaveWay too, and no run, while the successor of a hand-over the node
        accepted falls due nearer than the run's bounds (__acceptance_near)."""
        if self.__acceptance_near():
            raise GaveWay("the successor of a hand-over the node accepted falls due")
        self.__own_slot_run = True
        self.__own_run_until = time.time() + OWN_RUN_SECONDS
        try:
            return self.__run_probe(probe, claim, fetches)
        except BaseException:
            if self.__run_slot_taken:
                self.__clean_up_integration_test()
            raise
        finally:
            self.__end_own_slot_run()

    def __find_probe(self, size):
        """The probe of `size` GiB (probe_run.find_probe): the newest
        ECImageRegistryV4 default release listing the size, and the image
        the registry holds under the size's name (config probe_image) as
        getLatestTrustedZoneImageCertPublicKey answers it; None when the
        registry answers neither. A registry before V4 has no default
        releases and no fallback function: their reads revert there, which is
        none too. Every other failure of a read is no answer and raises
        ProbeNotJudged, an answer that does not decode
        (BadFunctionCallOutput) among them: the RPC's node holds no code at
        the registry's address at its block."""
        registry = self.__image_registry.caller()

        def latest(name):
            try:
                return tuple(registry.getLatestTrustedZoneImageCertPublicKey(name, 'v3'))
            except exceptions.ContractLogicError:
                return None
        try:
            return probe_run.find_probe(size, self.__network_config.probe_image, registry.defaultReleaseCount,
                                        registry.probeMrenclave, latest)
        except exceptions.ContractLogicError:
            return None
        except Exception as e:
            raise ProbeNotJudged(f"probe {size} GiB: the image registry was not read ({e})") from e

    def __run_probe(self, probe, claim, fetches):
        """Runs the probe `probe` (probe_run.ProbeImage) as an integration
        test runs (__run_integration_test), in the integration bucket. Its
        registered compose is fetched as a file and its image tree as a
        directory within the integration test's bounds in bytes
        (__integration_limits; the tree by __fetch_image_tree), both ended
        the seconds `fetches` gives the size from here
        (probe_run.FetchSeconds), which counts what they took, and the
        compose is held to the form
        (__order_compose, "its registered compose") before the tree is
        fetched. ORDER_START_SECONDS from the fetches' end
        (__order_start_deadline) bound the start: the object store brought
        up, the containers of an earlier environment removed and read back
        (remove_enclave_environment), the bucket prepared and the compose
        written from the form's values, with EDMM off and the memory limit of
        the probe's size (compose_form.compose_file_text), by
        build_prerequisites_integration_test
        with the probe's .env (probe_run.probe_env: this wallet, the task
        filesystem's free bytes and the EPC claim `claim`), and the
        environment started (__start_enclave_environment). The wait for
        probe.<g>.etny lasts up to INTEGRATION_TEST_SECONDS; probe.<g>.etny is
        then read within CAPABILITY_OBJECT_MAX_BYTES and probe.time.<g>.etny
        within CAPABILITY_TIME_OBJECT_MAX_BYTES (__test_object), an object
        past its bound or not UTF-8 taken as one not written. Returns
        (probe.<g>.etny, probe.time.<g>.etny) once the environment and the
        bucket are removed (__clean_up_integration_test), None where the
        probe's enclave was started and wrote no probe.<g>.etny: the wait
        passed, or ended with the enclave (EnclaveFailed, logged). A compose
        outside the form, a fetch refused, past its bound or its deadline, a
        bucket not prepared, a start that fails, a wait whose last look at
        the store had no answer and an object the store did not give raise
        ProbeNotJudged. The run takes the task slot once its
        files are fetched, and its caller removes the environment and the
        bucket where it raises (__run_probe_own_slot)."""
        logger = self.logger
        base_path = str(self.cache_config.base_path)
        size = probe.size
        object_name = bench_record.PROBE_OBJECT.format(size=size)
        time_name = bench_record.PROBE_TIME_OBJECT.format(size=size)
        self.integration_bucket_name = INTEGRATION_BUCKET
        self.__test_tree = probe.image_hash
        order_id = f'probe_{size}'
        logger.info(f"Probe {size} GiB ({probe.name}): image {probe.image_hash}, compose {probe.compose_hash}")
        began, seconds = time.monotonic(), fetches.of(size)
        fetch_deadline = began + seconds
        limits = self.__integration_limits()
        compose = None
        try:
            with self.__waiting(self.__give_way):
                fetched = self.storage.download_many([probe.compose_hash], kind=FILE_KIND, attempts=10, delay=3,
                                                     deadline=fetch_deadline, limit=limits['compose'])
            if fetched:
                compose, refusal = self.__order_compose(f'{base_path}/{probe.compose_hash}', "its registered compose")
                if refusal:
                    raise ProbeNotJudged(f"probe {size} GiB: {refusal}")
                with self.__waiting(self.__give_way):
                    fetched = self.__fetch_image_tree(probe.image_hash, attempts=10, delay=3, deadline=fetch_deadline,
                                                      limit=limits['tree'])
        except BoundReached as reached:
            raise ProbeNotJudged(f"probe {size} GiB: {reached}") from None
        except ArchiveRefused:
            raise ProbeNotJudged(f"probe {size} GiB: the node refuses the content of its image") from None
        except DeadlinePassed as passed:
            raise ProbeNotJudged(f"probe {size} GiB: {passed}; its files were not fetched within {round(seconds)} s"
                                 ) from None
        finally:
            fetches.took(size, time.monotonic() - began)
        if not fetched:
            raise ProbeNotJudged(f"probe {size} GiB: its image could not be downloaded from IPFS")
        # Its files fetched, the probe takes the task slot here where it
        # takes it itself, or gives way (GaveWay).
        self.__take_slot_for_run()
        start_deadline = self.__order_start_deadline(time.monotonic())
        os.chdir(base_path)
        left = start_deadline - time.monotonic()
        if left > 0:
            object_store_up(logger, min(OBJECT_STORE_UP_SECONDS, left))
        _, free_storage = HardwareInfoProvider.get_storage_bytes(base_path)
        env = probe_run.probe_env(self.__address, free_storage, claim)
        try:
            standing = remove_enclave_environment(logger, ENVIRONMENT_CONTAINER_NAMES, start_deadline)
            if standing is not None:
                unprepared = f"the containers of an earlier environment were not removed ({standing})"
            else:
                unprepared = self.build_prerequisites_integration_test(INTEGRATION_BUCKET, order_id, compose,
                                                                       start_deadline, env, probe_size=size)
        except DeadlinePassed as passed:
            unprepared = str(passed)
        if unprepared is not None:
            raise ProbeNotJudged(f"probe {size} GiB: {unprepared}")
        try:
            self.__start_enclave_environment(probe.image_hash, compose, start_deadline)
        except EnclaveFailed as e:
            raise ProbeNotJudged(f"probe {size} GiB: {e}") from None
        try:
            written = self.wait_for_enclave_v2(INTEGRATION_BUCKET, object_name, INTEGRATION_TEST_SECONDS)
        except EnclaveFailed as e:
            logger.warning(f"Probe {size} GiB: {e}")
            written = False
        if written is None:
            raise ProbeNotJudged(f"probe {size} GiB: the object store gave no answer on its {object_name} at the "
                                 f"wait's end")
        texts = None
        if written is True:
            texts = []
            for name, max_bytes in ((object_name, CAPABILITY_OBJECT_MAX_BYTES),
                                    (time_name, CAPABILITY_TIME_OBJECT_MAX_BYTES)):
                found, raw = self.__test_object(name, max_bytes)
                if not found and raw == OBJECT_NOT_READ:
                    raise ProbeNotJudged(f"probe {size} GiB: its {name} {OBJECT_NOT_READ}")
                try:
                    texts.append(raw.decode('utf-8') if found else None)
                except UnicodeDecodeError:
                    texts.append(None)
            texts = tuple(texts) if texts[0] is not None else None
        self.__clean_up_integration_test()
        return texts

    def __admit_bench_record(self, probe, objects, advertised):
        """The bench record of the probe `probe`'s objects
        (bench_record.bench_record_from): this wallet's, on this network's
        chain id and PoX, its statements signed by a seated member of the
        network's registry, under the probe image's certificate and under
        none of the advertised trustedzone's, beside the advertised
        trustedzone record's GFLOPS; (None, reason) otherwise. A read of that
        certificate or of a member's seat that gives no answer raises
        ProbeNotJudged."""
        image, record = advertised
        try:
            found = tuple(self.__image_registry.caller().getLatestTrustedZoneImageCertPublicKey(image, 'v3'))
            trustedzone_certs = [found[1]] if str(found[1] or '').strip() else []
        except exceptions.ContractLogicError:
            trustedzone_certs = []
        except Exception as e:
            raise ProbeNotJudged(f"probe {probe.size} GiB: the certificate of {image} was not read on the image "
                                 f"registry ({e})") from e
        try:
            return bench_record.bench_record_from(
                objects[0], objects[1], probe.size, self.__address, time.time(), self.__network_config.chain_id,
                self.__network_config.contract_address, self.__validator_registry_address(), self.__is_seated,
                [probe.cert], trustedzone_certs, record['gflops'])
        except Exception as e:
            raise ProbeNotJudged(f"probe {probe.size} GiB: the validator seat could not be read ({e})") from e

    def __retest_requirement(self, trustedzone, deadline=None):
        """Run now, past any backoff, the failed integration tests that decide
        whether this node runs `trustedzone`: its own when it has one, else
        those of the platform requirement it names, each ending by
        `deadline` (time.monotonic(), the order's; __run_integration_test_if_due).
        Nothing under SKIP_INTEGRATION_TEST or on a replication-only handle,
        which run no test. The caller holds the task slot."""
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
            failures, _ = integration_test_retry.get(image, (0, 0.0))
            integration_test_retry[image] = (failures, 0.0)
            self.__run_integration_test_if_due(image, deadline)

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
            if integration_test_passed.get(image) == passed[image]:
                del integration_test_passed[image]
                integration_test_judged.pop(image, None)
                integration_test_remeasure.discard(image)
                integration_test_retry[image] = (0, 0.0)
                self.__record_store.drop(image)
        due = (self.__record_store.remeasure_due(now) & passed.keys()) - stale
        for image in due:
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

    def __start_tests_left(self):
        """The integration tests of the handle's construction: whether they
        are left to the idle loop (__start_tests_pending). None runs on a
        replication-only handle and under SKIP_INTEGRATION_TEST. Where they
        wait for the heartbeat (__tests_wait_for_the_heartbeat) the passed
        ones are loaded alone; else they run here
        (__run_start_integration_tests), and are left where one gave way."""
        if self.__replication_only:
            return False
        if config.skip_integration_test:
            self.logger.warning('Agent skipped SGX integration test, SGX capabilitties overwritten by configuration')
            return False
        if self.__tests_wait_for_the_heartbeat():
            self.__load_passed_integration_tests()
            self.__passes_loaded = True
            self.logger.info("The node holds an offer or an acceptance of a hand-over on this network: its start "
                             "integration tests run in the idle loop, the slot's heartbeat asked before and while "
                             "they run")
            return True
        if not self.__run_start_integration_tests():
            self.logger.info("This network's start integration tests gave way: they run once what held them back has "
                             "ended")
            return True
        return False

    def __tests_wait_for_the_heartbeat(self):
        """Whether the start's integration tests are left to the idle loop,
        whose first pass makes the tick of matching before them and whose
        ticks go on while they run (__give_way): PoxMatching counts the
        node's heartbeats (beatCounts: it holds an offer and no ban; a read
        that gives no answer counts as it), or an acceptance of a hand-over
        stands on this network. A node with neither sends no heartbeat, and
        its tests run in the construction."""
        if acceptance.accepted_on(self.__network):
            return True
        if self.__matching is None:
            return False
        try:
            return self.__matching.chain.beat_counts()
        except Exception as e:
            self.logger.debug(f"beatCounts was not read ({e})")
            return True

    def __run_start_integration_tests(self):
        """The integration tests of the handle's start: the passed ones
        loaded once (__load_passed_integration_tests), then each test
        image's run when due, its files fetched without the task slot and
        the slot taken then (__run_integration_test_if_due with own_slot),
        none on a handle that stops on an unsafe-only platform
        (__stopped_on_unsafe_only_platform); then the network's tests are
        settled (tests_settled) where each test ran or was not due, not where
        the registry image held one back (__maybe_retry_integration_tests
        settles them once it ran), and its runnable trustedzones logged.
        Whether no test gave way: where one did, the slot held by another
        network's order or test or an order of the node appeared, the tests
        after it do not run and the idle loop calls this again
        (resume_processing). No test runs, and they give way, while the task
        slot the process's start took for the network's order is held
        (slot_taken_up): no test runs before that order."""
        if not self.__passes_loaded:
            self.__load_passed_integration_tests()
            self.__passes_loaded = True
        if slot_taken_up(self.__network):
            return False
        ran = []
        if not self.__stopped_on_unsafe_only_platform():
            for image in self.__integration_images:
                outcome = self.__run_integration_test_if_due(image, own_slot=True)
                if outcome is None:
                    return False
                ran.append(outcome)
        if all(ran):
            tests_settled(self.__network).set()
        self.__log_runnable_trustedzones()
        return True

    def __stopped_on_unsafe_only_platform(self):
        """Whether this handle stops: the platform runs the -unsafe
        trustedzones alone now (platform_is_unsafe_only) and none of this
        network's trustedzones is an -unsafe one. A stopped handle runs no
        tick of matching and no integration test, and asks this again every
        UNSAFE_ONLY_LOOK_SECONDS (resume_processing). Each stop is logged
        once; a replication-only handle never stops."""
        if self.__replication_only:
            return False
        if any(name.endswith(UNSAFE_TRUSTEDZONE_SUFFIX) for name in self.__trustedzones):
            return False
        if not platform_is_unsafe_only():
            self.__unsafe_only_stop_logged = False
            return False
        if not self.__unsafe_only_stop_logged:
            self.__unsafe_only_stop_logged = True
            self.logger.warning("The platform runs the -unsafe trustedzones alone and this network has none: no "
                                "heartbeat or integration test on it until a test of a CAS-provisioned trustedzone "
                                "is due again or passes")
        return True

    def __log_runnable_trustedzones(self):
        runnable = self.__runnable_trustedzones()
        if not runnable:
            held_back = (" (docker holds no registry image, so no test is started: the last pull: "
                         f"{registry_image['said'] or 'none yet'})" if registry_image['held'] is False else "")
            self.logger.warning(f"No integration test passed{held_back}: the agent takes no request on "
                                f"this network until one does")
            return
        met = sorted({self.__trustedzones[name] for name in runnable})
        self.logger.info(f"Platform meets {' and '.join(met)}: runs {', '.join(sorted(runnable))}")

    def __retry_holds(self):
        """The holds that keep the node from every order of a trustedzone
        tried again between orders (resume_processing), each at its own pace
        while it stands: the removal of an enclave environment that was not
        read back (__environment_holds_back), the making of the object
        store's users of a run's enclaves (__users_hold_back), and the
        preparation of the store's bucket of each trustedzone the node runs,
        the integration bucket's with it (__store_holds_back)."""
        self.__environment_holds_back()
        self.__users_hold_back()
        with _buckets_unprepared_lock:
            held = bool(_buckets_unprepared)
        if held:
            for trustedzone in sorted(self.__runnable_trustedzones()):
                self.__store_holds_back(trustedzone)

    def __take_slot_for_hold(self):
        """The task slot taken for the try of a hold, which removes the
        enclaves' containers or a bucket of theirs: where every network's
        orders of the node were read and none is live (hold_try_allowed), and
        the slot is free. Whether it was taken."""
        return hold_try_allowed(self.logger) and try_acquire_task_slot(self.__network)

    def __store_holds_back(self, trustedzone):
        """Whether the object store holds back the orders of `trustedzone`:
        the last preparation of its bucket <trustedzone>-v3, or of
        INTEGRATION_BUCKET, did not answer Ok (_buckets_unprepared). Each
        such bucket whose last try is STORE_PREPARATION_RETRY_SECONDS old is
        tried again first, where the task slot is taken for it
        (__take_slot_for_hold, __retry_bucket_preparation), and its answer
        recorded (record_bucket_preparation)."""
        buckets = [order_bucket_name(trustedzone, 'v3'), INTEGRATION_BUCKET]
        with _buckets_unprepared_lock:
            due = [(b, _buckets_unprepared[b][2]) for b in buckets if b in _buckets_unprepared
                   and time.monotonic() - _buckets_unprepared[b][1] >= STORE_PREPARATION_RETRY_SECONDS]
        for bucket, kind in due:
            if not self.__take_slot_for_hold():
                break
            try:
                failed = self.__retry_bucket_preparation(bucket, kind)
            finally:
                release_task_slot(self.__network)
            record_bucket_preparation(self.logger, bucket, failed, kind, retry=True)
        with _buckets_unprepared_lock:
            return any(b in _buckets_unprepared for b in buckets)

    def __environment_holds_back(self):
        """Whether the last read-back of an enclave environment's removal
        answered that something stands (_environment_standing). Where its
        removal is ENVIRONMENT_REMOVAL_RETRY_SECONDS old, it is made again
        first (remove_enclave_environment of ENVIRONMENT_CONTAINER_NAMES and
        the project's label, which records its read-back), where the task
        slot is taken for it (__take_slot_for_hold)."""
        with _environment_standing_lock:
            due = (_environment_standing is not None
                   and time.monotonic() - _environment_standing[1] >= ENVIRONMENT_REMOVAL_RETRY_SECONDS)
        if due and self.__take_slot_for_hold():
            try:
                remove_enclave_environment(self.logger, ENVIRONMENT_CONTAINER_NAMES)
            finally:
                release_task_slot(self.__network)
        with _environment_standing_lock:
            return _environment_standing is not None

    def __users_hold_back(self):
        """Whether an environment's start made no users of the object store
        for its enclaves (_store_users_unmade). Where the last try is
        STORE_PREPARATION_RETRY_SECONDS old, one is made first
        (__retry_store_users), where the task slot is taken for it
        (__take_slot_for_hold), and its answer recorded
        (record_store_users): that try alone ends the hold, no preparation
        of a bucket and no start of an environment does."""
        with _store_users_unmade_lock:
            due = (_store_users_unmade is not None
                   and time.monotonic() - _store_users_unmade[1] >= STORE_PREPARATION_RETRY_SECONDS)
        if due and self.__take_slot_for_hold():
            try:
                failed = self.__retry_store_users()
            finally:
                release_task_slot(self.__network)
            record_store_users(self.logger, failed, retry=True)
        with _store_users_unmade_lock:
            return _store_users_unmade is not None

    def __retry_store_users(self):
        """The try of the hold of the store's users: the store brought up
        (object_store_up), whatever that answers, every user and file of the
        store's removed, the user and the file of an integration test made,
        and both removed (store_access.try_users), all within
        STORE_PREPARATION_TRY_SECONDS. None where each step passed, otherwise
        what the first that did not met."""
        until = time.monotonic() + STORE_PREPARATION_TRY_SECONDS
        object_store_up(self.logger, STORE_PREPARATION_TRY_SECONDS)
        try:
            store_access.try_users(self.logger, INTEGRATION_BUCKET, until)
        except DeadlinePassed as passed:
            return str(passed)
        except Exception as error:
            return store_access.shown(error)
        return None

    def __retry_bucket_preparation(self, bucket, kind):
        """Makes again, with no order's files, the step of `kind` that did
        not answer Ok in the preparation of `bucket`, between clean-ups: the
        clean-up alone (STEP_CLEAN_UP); the clean-up, the creation and the
        clean-up (STEP_CREATION); the clean-up, the creation, the upload of
        an empty object STORE_PROBE_OBJECT and the clean-up (STEP_UPLOAD).
        The object store is brought up first (object_store_up), whatever that
        answers. Each call answers Ok, or the next is not made; the bringing
        up and all of them end within STORE_PREPARATION_TRY_SECONDS
        (SwiftStreamService.within). None where each answered Ok, otherwise
        the text of the first that did not."""
        store = self.swift_stream_service
        until = time.monotonic() + STORE_PREPARATION_TRY_SECONDS
        object_store_up(self.logger, STORE_PREPARATION_TRY_SECONDS)
        calls = [("the clean-up", lambda: store.delete_bucket(bucket))]
        if kind in (STEP_CREATION, STEP_UPLOAD):
            calls.append(("the creation", lambda: store.create_bucket(bucket)))
        if kind == STEP_UPLOAD:
            calls.append(("the upload of an empty object",
                          lambda: store.put_file_content(bucket, STORE_PROBE_OBJECT, "", io.BytesIO(b""))))
        if kind in (STEP_CREATION, STEP_UPLOAD):
            calls.append(("the clean-up", lambda: store.delete_bucket(bucket)))
        what = calls[0][0]
        try:
            with store.within(until):
                for what, call in calls:
                    ok, answer = call()
                    if not ok:
                        return f"{what} of {bucket} ({answer})"
        except (Exception, DeadlinePassed) as e:
            return f"{what} of {bucket} ({e!r})"
        return None

    def __trustedzone_refusal(self, image_metadata):
        """Why this node does not run the trustedzone a request names in its
        image metadata, or None when it does."""
        trustedzone = requested_trustedzone(image_metadata)
        if trustedzone is None:
            return "its image metadata is not v3"
        requirement = self.__trustedzones.get(trustedzone)
        if requirement is None:
            # The request's text is shown as utils.shown shows a text from
            # outside, within REQUEST_TEXT_QUOTED_MAX characters.
            return (f"its trustedzone (metadata1 field 2) {shown(trustedzone, REQUEST_TEXT_QUOTED_MAX)} is not a "
                    f"trustedzone of this network")
        if trustedzone not in self.__runnable_trustedzones():
            if trustedzone in self.__integration_images:
                return f"the integration test of {trustedzone} has not passed on this platform"
            return (f"{trustedzone} needs {requirement} and no {requirement} "
                    f"integration test passed on this platform")
        return None

# The SGX provisioning script, ubuntu/etny-node-provision-sgx.sh of the
# agent's checkout (the directory above node/, where this file is): the file
# `../ubuntu/etny-node-provision-sgx.sh` names from node/, the directory a
# node starts the agent in.
SGX_PROVISION_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'ubuntu',
                                    'etny-node-provision-sgx.sh')


class SGXDriver:
    def __init__(self):
        try:
            subprocess.call(['bash', SGX_PROVISION_SCRIPT])
        except Exception as e:
            pass

# How long after a read of a network's PoX that found no PoX of the release
# the PoX is read again, in seconds: ten minutes, a chosen value.
UNBOUND_READ_SECONDS = 600
# What the last read of each network's PoX answered where it found no PoX of
# the release, {network: text}, so that each answer is logged once.
_unbound_said = {}
_unbound_said_lock = threading.Lock()


def say_unbound(network, answer):
    """Logs one line naming `network` (a NetworkConfig) and `answer`, the
    text of a pox20.NotRelease, where it is not the answer last logged for
    the network; None, the PoX bound, forgets the last answer."""
    with _unbound_said_lock:
        if answer is None:
            _unbound_said.pop(network.name, None)
            return
        if _unbound_said.get(network.name) == answer:
            return
        _unbound_said[network.name] = answer
    where = f"at {network.contract_address}" if network.contract_address else "of this network"
    logger.warning(f"[{network.name}] The PoX {where} {answer}; nothing is sent on this network, and its PoX is read "
                   f"again every {UNBOUND_READ_SECONDS // 60} minutes")


def process_network(network):
    """
    Processes a single network configuration.
    
    Args:
        network (NetworkConfig): The network configuration to process.
    
    Raises:
        Exception: Propagates exceptions after logging.
    """

    stop = stop_of(network.name)
    if stop.is_set():
        config.logger.warning(f"[{network.name}] Stopping network processing due to interrupt.")
        return

    app = None
    try:
        while app is None:
            try:
                app = EtnyPoXNode(network)
            except pox20.NotRelease as answer:
                # A PoX that is not the release's: nothing is sent on the
                # network, and its PoX is read again.
                say_unbound(network, str(answer))
                if stop.wait(UNBOUND_READ_SECONDS):
                    return
            except Exception:
                # A handle that could not be built does not count in the
                # unsafe-only rule; its next construction counts it again once
                # bound to its PoX.
                forget_test_images(network.name)
                raise
        say_unbound(network, None)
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

def try_acquire_task_slot(name):
    """Takes the task slot for `name` where it is free, tested and taken
    under one hold of task_lock, so two networks never both take it;
    whether it was taken. Never waits: no thread of a network waits for the
    slot."""
    global task_running_on
    with task_lock:
        if task_running_on is not None:
            return False
        task_running_on = name
        return True


def release_task_slot(name):
    """
    Releases the task slot, but only if `name` still holds it.

    The ownership test keeps a late release from clearing a slot that another
    network has since taken. Returns True when this caller released it. The
    hold of Kubo's collection taken with a slot the process's start took for
    `name` (take_up_task_slot) is given back with it.
    """
    global task_running_on
    with task_lock:
        if task_running_on != name:
            return False
        task_running_on = None
        hold = _slot_taken_up.pop(name, None)
    if hold is not None:
        hold.give()
    return True


# The task slot the process's start took (take_up_task_slot), before any
# handle is built, for the network whose order holds it: {network: the hold
# of Kubo's collection taken with it}, until that network's placement takes
# it over (take_over_task_slot) or finds that the node holds no order there
# (EtnyPoXNode.__placement_tick). A handle that ends before, or that could
# not be built, leaves it as it is (give_back_task_slot).
_slot_taken_up = {}


def give_back_task_slot(name):
    """The task slot at the end of a handle of `name`, or of a construction
    of one that failed (TaskManager.resilient_process): released where
    `name` holds it, but for the slot the process's start took for an order
    whose run has not taken it over yet (slot_taken_up), which the
    network's next handle finds held, so that no integration test, no
    memory probe and no other network's order runs before that order."""
    if not slot_taken_up(name):
        release_task_slot(name)


def take_up_task_slot(name):
    """Takes the task slot for `name` at the process's start, before any
    network's thread starts, and a hold of Kubo's collection with it
    (utils.CollectionHold)."""
    global task_running_on
    hold = CollectionHold()
    hold.take()
    with task_lock:
        task_running_on = name
        _slot_taken_up[name] = hold


def slot_taken_up(name):
    """Whether the slot the process's start took for `name` is held still,
    neither taken over nor released."""
    with task_lock:
        return name in _slot_taken_up


def take_over_task_slot(name):
    """The hold of Kubo's collection of the slot the process's start took for
    `name`, where `name` holds it: the slot is the caller's from here on, and
    the caller gives the hold back once its own is taken. None where the
    start took none for `name`."""
    with task_lock:
        if task_running_on != name:
            return None
        return _slot_taken_up.pop(name, None)


# Whether the process's start kept the containers of a run it took up
# (take_up_runs) and no removal of an enclave environment read back since
# that nothing stands (remove_enclave_environment).
_run_containers_kept = False


def store_may_start():
    """Whether no run's enclaves stand, so that a handle's construction, or
    the process's start, may start the object store, which can make its
    container anew (swift_stream_service.object_store_start): the process's
    start kept no run's containers, or that run's environment is removed,
    and the task slot is free or is held since the process's start for an
    order whose run has not taken it over (take_up_task_slot)."""
    with task_lock:
        return not _run_containers_kept and (task_running_on is None or task_running_on in _slot_taken_up)


# The open members' windows of the files of each network's orders
# (EtnyPoXNode.__open_file_window, take_up_file_windows), each with its hold
# of Kubo's collection, its end and its pins until it is over (file_window):
# {network: [window]}.
_file_windows = {}
_file_windows_lock = threading.Lock()


def file_windows_of(network):
    """The open windows of `network`, one list in the process, made at its
    first ask: the handle the daily restart builds after the one that opened
    a window takes it up with its hold."""
    with _file_windows_lock:
        return _file_windows.setdefault(network, [])


def file_window(state, pin, unpinned, counted=False, result_read=False):
    """The open window of the files of an order whose run ended, as its
    network's handles look after it (EtnyPoXNode.__file_windows_upkeep),
    from the state `state` of the order's run file, which names it
    (order_run.WINDOW_MEMBER), with a hold of Kubo's collection taken:
    `pin` the pin of result.txt, None where the posted result names none,
    and `unpinned` those of the rows' objects not recorded
    (order_rows.FilePin); `counted` whether the rows' running count, which
    the state keeps, holds every row of the order, `count` what goes on with
    it where it does not (order_rows.RowsCount) and `unread` whether a read
    of it that gave no answer was said; `result_read` whether this process
    looked for result.txt (order_run.result_file_again) and `no_answer`
    whether a store that gave none was said; `half` the middle of the window
    once its end is read, `said` whether the line of that middle is logged."""
    kept, result = state[order_run.WINDOW_MEMBER], order_run.posted_file(state)
    posted = state['end'][0] == order_run.POSTED
    hold = CollectionHold()
    hold.take()
    return SimpleNamespace(
        order=state['order'], state=state, at=kept['at'], size=kept['size'], limit=kept['limit'], end=kept['end'],
        half=None if kept['end'] is None else kept['at'] + (kept['end'] - kept['at']) / 2, counted=counted, count=None,
        unread=False, hold=hold, pin=pin, unpinned=unpinned, result_read=result_read, no_answer=False,
        cid=None if result is None else result['cid'], code=state['result']['code'] if posted else None, said=False)


def take_up_file_windows(network):
    """The process's start, before any handle is built: the members' windows
    of the files of `network`'s orders that stood open when the process
    before this one ended (order_run.open_windows), taken up for the
    network's handles (file_windows_of) with a hold of Kubo's collection
    each: the pin of result.txt from the order's folder, those of the rows'
    objects whose files the node still holds (order_rows.kept_pins). A pin
    recorded meanwhile leaves its window at the first look. Each is said in
    one line."""
    base_path = str(CacheConfig(network.name).base_path)
    orders = os.path.join(base_path, ORDERS_DIR)
    for order_id, state in order_run.open_windows(orders, network.contract_address, time.time()):
        folder, result = os.path.join(orders, str(order_id)), order_run.posted_file(state)
        path = os.path.join(folder, f'etny-order-{order_id}', order_run.RESULT_OBJECT)
        window = file_window(state, None if result is None else order_run.result_file_pin(path, result['cid'], order_id),
                             order_rows.kept_pins(folder, order_id, state[order_run.WINDOW_MEMBER]['bins'],
                                                  spooled_pins(base_path)))
        file_windows_of(network.name).append(window)
        until = ("its end is read at the first look" if window.end is None
                 else f"it is over at {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(window.end))}")
        logger.info(f"[{network.name}] Order {order_id}: the members' window of its files stands open: Kubo's "
                    f"collection is held and the pins not recorded are asked until it is over ({until})")


# The run the process's start took up from its run file (take_up_runs), its
# trustedzone running or its transaction.call read: {network: (order id,
# state)}, until that network's first run takes it (take_up_run).
_runs_taken_up = {}
_runs_taken_up_lock = threading.Lock()


def take_up_run(network, order_id):
    """The state of the run of order `order_id` the process's start took up
    for `network` (take_up_runs), None for none; whatever it answers, the
    network holds no run taken up after it."""
    with _runs_taken_up_lock:
        taken = _runs_taken_up.pop(network, None)
    return taken[1] if taken is not None and taken[0] == int(order_id) else None


def run_taken_up(network):
    """Whether the process's start took up a run for `network` that no run
    of it has taken yet."""
    with _runs_taken_up_lock:
        return network in _runs_taken_up


# The fields of the look at ENCLAVE_TRUSTEDZONE at the process's start
# (trustedzone_standing): its status, its compose project and the project's
# working directory, separated by tabs.
TRUSTEDZONE_LOOK_FORMAT = ('{{.State.Status}}\t{{index .Config.Labels "com.docker.compose.project"}}\t'
                           '{{index .Config.Labels "com.docker.compose.project.working_dir"}}')
# What that look answers.
TrustedzoneStanding = namedtuple('TrustedzoneStanding', 'status project working_dir')


def trustedzone_standing():
    """The container ENCLAVE_TRUSTEDZONE as one `docker container inspect`
    reads it, within DOCKER_INSPECT_SECONDS (TrustedzoneStanding); None
    where docker holds none or gives no answer."""
    code, output = run_subprocess_bounded(['docker', 'container', 'inspect', '--format', TRUSTEDZONE_LOOK_FORMAT,
                                           ENCLAVE_TRUSTEDZONE], DOCKER_INSPECT_SECONDS)
    if code != 0:
        return None
    fields = output.strip().split('\t')
    return TrustedzoneStanding(*fields) if len(fields) == 3 else None


def run_without_store(state, folder):
    """Why the enclaves of the run whose run file holds `state`, its order's
    folder `folder`, have no access to the object store, in words; None
    where they have it or need none. The folder's docker-compose.yml gives
    each enclave the file of its store user by a mount
    (store_access.mounted_services): one that gives none was written for
    enclaves that hold no user of the store, whatever the run file holds.
    Where it gives them, each of the files stands (store_access.file_stands),
    or the run file holds the run's transaction.call or its result, whose
    enclaves ended; no file outlives a reboot of the host."""
    services = store_access.mounted_services(os.path.join(folder, 'docker-compose.yml'))
    if not services:
        return "its compose file gives no enclave a file of the object store"
    if state['call'] is not None or state['result'] is not None:
        return None
    missing = [service for service in services if not store_access.file_stands(service)]
    return f"the object store's file of {' and '.join(missing)} does not stand" if missing else None


def take_up_runs(network_configs):
    """The process's start, before any handle is built: the run files of
    every network of `network_configs` (order_run.live_runs, of the
    network's PoX, with no end); where any stands, the trustedzone's
    container looked at once (trustedzone_standing). One run at most is
    taken up for its network (_runs_taken_up, take_up_run): the one whose
    order's folder is the working directory of the compose project
    ENCLAVE_COMPOSE_PROJECT whose ENCLAVE_TRUSTEDZONE is running, else the
    first whose file holds its transaction.call and whose order its
    network's placement.json names, which needs no container; neither where
    the run has no access to the object store (run_without_store). The task
    slot is taken for that network (take_up_task_slot); with none taken up,
    for the first network whose placement.json names an order or a placement
    in flight. Each run file found is said in one line. The members' windows
    of the files of the orders whose run ended are taken up first
    (take_up_file_windows), and each network's acceptance of a hand-over
    stands from here on (acceptance.take_up), before the tests of a handle's
    start.
    Returns the compose project the start's removal passes over
    (terminate_stale_enclave_containers): that of the run taken up where its
    trustedzone runs (_run_containers_kept from there on), None
    otherwise."""
    global _run_containers_kept
    found = []
    for network in network_configs:
        take_up_file_windows(network)
        acceptance.take_up(network.name, CacheConfig(network.name).acceptance_filepath, network.contract_address)
        orders = os.path.join(str(CacheConfig(network.name).base_path), ORDERS_DIR)
        for order_id, state in order_run.live_runs(orders, network.contract_address):
            folder = os.path.join(orders, str(order_id))
            found.append((network, order_id, state, folder, run_without_store(state, folder)))
    look = trustedzone_standing() if found else None

    def runs(run):
        return (run[4] is None and look is not None and look.status == 'running'
                and look.project == ENCLAVE_COMPOSE_PROJECT
                and os.path.normcase(os.path.normpath(look.working_dir))
                == os.path.normcase(os.path.normpath(run[3])))

    def ended(run):
        network, order_id, state, _, without_store = run
        return without_store is None and state['call'] is not None and order_id == _placement_order(
            CacheConfig(network.name).placement_filepath, network.contract_address)
    running = next((run for run in found if runs(run)), None)
    taken = running if running is not None else next((run for run in found if ended(run)), None)
    for run in found:
        network, order_id, state, _, without_store = run
        stands = f"[{network.name}] Order {order_id}: its run file stands and "
        if run is running:
            logger.info(f"{stands}its trustedzone runs: the run goes on, its enclaves kept")
        elif run is taken:
            logger.info(f"{stands}holds its {order_run.CALL_OBJECT}: the run goes on, no container needed for it")
        elif without_store is not None:
            goes_on = "" if state['call'] is None else \
                f"; it goes on from its {order_run.CALL_OBJECT} once the placement takes its order up"
            logger.warning(f"{stands}{without_store}: its run is not taken up and its enclaves are removed{goes_on}")
        elif state['call'] is not None:
            logger.info(f"{stands}holds its {order_run.CALL_OBJECT}: its run goes on once the placement takes its "
                        f"order up")
        else:
            logger.info(f"{stands}its trustedzone does not run: its run is not taken up")
    if taken is not None:
        holder, order_id, state = taken[:3]
        with _runs_taken_up_lock:
            _runs_taken_up[holder.name] = (order_id, state)
    else:
        holder = next((network for network in network_configs
                       if _placement_holds(CacheConfig(network.name).placement_filepath, network.contract_address)),
                      None)
    if holder is not None:
        take_up_task_slot(holder.name)
        logger.info(f"[{holder.name}] The task slot is taken for its order before any network's handle is built")
    _run_containers_kept = running is not None
    return ENCLAVE_COMPOSE_PROJECT if running is not None else None


def _placement_order(path, pox):
    """The id of the order the placement.json `path` of the PoX `pox` names,
    None for none."""
    order = placement.PlacementFile(path, pox).order
    return None if order is None else int(order['id'])


def _placement_holds(path, pox):
    """Whether the placement.json `path` of the PoX `pox` names an order or
    a placement in flight."""
    held = placement.PlacementFile(path, pox)
    return held.order is not None or held.placing is not None


# The look of each network's handle for a live order of the node on its PoX
# (EtnyPoXNode.__live_order), by network, set once the handle is bound to
# its PoX: an integration test or a memory probe that takes the task slot
# itself gives way to an order any of them answers, a clean-up pass's scan of
# the registry's states to one its own network's answers (order_appeared).
_order_looks = {}
_order_looks_lock = threading.Lock()


def set_order_look(network, look):
    """Sets `network`'s look for a live order of the node, replacing an
    earlier handle's."""
    with _order_looks_lock:
        _order_looks[network] = look


def order_appeared(logger, only=None):
    """(network, order id) of the first network whose look answers a live
    order of the node; where none does, (network, None) of the first whose
    look raised, logged at debug: whether the node has an order there is not
    known; None where every look answered none. Where `only` is given, that
    network's look alone is asked."""
    with _order_looks_lock:
        looks = [(network, look) for network, look in _order_looks.items() if only in (None, network)]
    unread = None
    for network, look in looks:
        try:
            order = look()
        except Exception as e:
            logger.debug(f"The orders of the node on {network} were not read ({e})")
            unread = unread or (network, None)
            continue
        if order is not None:
            return network, order
    return unread


# The networks whose orders of the node, not read, put off a due try of a hold
# (hold_try_allowed), each said once until a look reads those of every network.
_hold_tries_put_off = set()
_hold_tries_put_off_lock = threading.Lock()


def hold_try_allowed(logger):
    """Whether the due try of a hold, which removes the enclaves' containers,
    a bucket of theirs or the object store's users, may be made: every
    network's orders of the node were read and none is live (order_appeared).
    A network whose orders were not read is named by one line while it puts
    the tries off."""
    appeared = order_appeared(logger)
    with _hold_tries_put_off_lock:
        if appeared is None:
            _hold_tries_put_off.clear()
            return True
        network, order = appeared
        if order is not None or network in _hold_tries_put_off:
            return False
        _hold_tries_put_off.add(network)
    logger.warning(f"The orders of the node on {network} were not read: what holds the node's orders back is not tried "
                   f"again until the orders of every network were read")
    return False


# A container's or a network's ID as `docker ps -q` and `docker network ls
# -q` print it: 12 lower-case hex digits, or the full 64.
DOCKER_OBJECT_ID = re.compile(r'[0-9a-f]{12}|[0-9a-f]{64}')


def listed_ids(output):
    """The words of `output`, a listing's standard output, that are IDs of
    DOCKER_OBJECT_ID's form, in order, each once; every other word is left
    out."""
    return list(dict.fromkeys(word for word in output.split() if DOCKER_OBJECT_ID.fullmatch(word)))


# The buckets of the object store whose last preparation did not answer Ok,
# {bucket: [the step that did not, time.monotonic() of the last try, the
# kind of that step (STEP_CLEAN_UP, STEP_CREATION, STEP_UPLOAD), the tries
# made again that did not end the hold]}, one store for every network of the
# process: the node places and approves no order of a trustedzone while its
# bucket <trustedzone>-v3 or INTEGRATION_BUCKET stands here
# (EtnyPoXNode.__store_holds_back). A preparation that answers Ok removes its
# buckets (record_bucket_preparation); a bucket held back is tried again,
# with no order and under the task slot, by the idle loop of a network that
# runs its trustedzone (EtnyPoXNode.__retry_holds) once
# STORE_PREPARATION_RETRY_SECONDS, a chosen value,
# have passed since its last try, each try within
# STORE_PREPARATION_TRY_SECONDS (EtnyPoXNode.__retry_bucket_preparation).
# Each try past STORE_PREPARATION_TRIES_WARNED that does not end the hold is
# logged as an error.
_buckets_unprepared = {}
_buckets_unprepared_lock = threading.Lock()
STORE_PREPARATION_RETRY_SECONDS = 300
STORE_PREPARATION_TRY_SECONDS = 120
STORE_PREPARATION_TRIES_WARNED = 3
# The kinds of a preparation's steps: the clean-up of a bucket, its
# creation, an upload into it.
STEP_CLEAN_UP = 'clean-up'
STEP_CREATION = 'creation'
STEP_UPLOAD = 'upload'
# The object the try of a held bucket whose upload did not answer Ok uploads,
# empty, and removes with the bucket.
STORE_PROBE_OBJECT = 'etny-store-probe'


def record_bucket_preparation(logger, bucket, failed, kind=STEP_CLEAN_UP, retry=False):
    """Records the answer of a preparation of `bucket`: `failed` the text of
    the step that did not answer Ok, None where every step did; `kind` the
    kind of that step; `retry` True where the answer is a try of a bucket
    held back (EtnyPoXNode.__retry_bucket_preparation), which keeps the kind
    the hold names and counts the try. The change of the bucket's state is
    logged once: held back, and prepared again; each try past
    STORE_PREPARATION_TRIES_WARNED that does not end the hold is logged as
    an error."""
    with _buckets_unprepared_lock:
        entry = _buckets_unprepared.get(bucket)
        if failed is None:
            _buckets_unprepared.pop(bucket, None)
        elif retry and entry is not None:
            entry[0], entry[1], entry[3] = failed, time.monotonic(), entry[3] + 1
        else:
            _buckets_unprepared[bucket] = [failed, time.monotonic(), kind, 0]
        tries = _buckets_unprepared[bucket][3] if bucket in _buckets_unprepared else 0
    if failed is not None and entry is None:
        logger.warning(f"The object store did not prepare the bucket {bucket} ({failed}); no order of "
                       f"{'any trustedzone' if bucket == INTEGRATION_BUCKET else 'its trustedzone'} is placed or "
                       f"approved until a preparation answers Ok, tried again between orders every "
                       f"{STORE_PREPARATION_RETRY_SECONDS} s")
    elif failed is not None and tries > STORE_PREPARATION_TRIES_WARNED:
        logger.error(f"The object store's bucket {bucket} is held back after {tries} tries ({failed})")
    elif failed is None and entry is not None:
        logger.info(f"The object store prepared the bucket {bucket}; the orders it held back are placed again")


# Why an environment's start made no users of the object store for its
# enclaves (EtnyPoXNode.__make_store_users), [the step that failed and what it
# met, time.monotonic() of the last try, the tries made again that did not end
# the hold], or None where none failed since the last try that passed: one
# store for every network of the process. While it stands the node places and
# approves no order, and the users are tried again, with no order and under
# the task slot, by the idle loop (EtnyPoXNode.__users_hold_back) once
# STORE_PREPARATION_RETRY_SECONDS have passed since the last try.
_store_users_unmade = None
_store_users_unmade_lock = threading.Lock()


def record_store_users(logger, failed, retry=False):
    """Records the answer of a making of the store's users: `failed` the step
    that failed and what it met, of a start that failed for it or, where
    `retry`, of a try between orders (EtnyPoXNode.__retry_store_users), which
    counts; None where such a try passed, which ends the hold. The change is
    logged once: held back, and made again; each try past
    STORE_PREPARATION_TRIES_WARNED that does not end the hold is logged as an
    error."""
    global _store_users_unmade
    with _store_users_unmade_lock:
        held = _store_users_unmade
        tries = (0 if held is None else held[2]) + retry
        _store_users_unmade = None if failed is None else [failed, time.monotonic(), tries]
    if failed is not None and held is None:
        logger.warning(f"The object store's users of the enclaves were not made ({failed}); no order is placed or "
                       f"approved until a try between orders makes them, every {STORE_PREPARATION_RETRY_SECONDS} s")
    elif failed is not None and tries > STORE_PREPARATION_TRIES_WARNED:
        logger.error(f"The object store's users are held back after {tries} tries ({failed})")
    elif failed is None and held is not None:
        logger.info("The object store's users of the enclaves are made again; the orders held back are placed again")


# What the last read-back of an enclave environment's removal answered
# stands (remove_enclave_environment), [its text, time.monotonic() of the
# removal], or None where it answered that nothing stands: one docker for
# every network of the process. While it stands the node places and approves
# no order (EtnyPoXNode.__environment_holds_back), and the removal is made
# again, with no order and under the task slot, by the idle loop
# (EtnyPoXNode.__retry_holds) once ENVIRONMENT_REMOVAL_RETRY_SECONDS, a
# chosen value, have passed since the last one.
_environment_standing = None
_environment_standing_lock = threading.Lock()
ENVIRONMENT_REMOVAL_RETRY_SECONDS = 300

# {network: (the looks in turn for the tested LASes of the trustedzones it
# runs that docker gave no answer to, as they count, time.monotonic() of the
# last of them)}, one store for every handle of the process, those that the
# daily restart builds anew among them; a network whose last look docker
# answered stands not in it (EtnyPoXNode.__without_tested_las).
_tested_las_unanswered = {}


def record_environment_removal(logger, standing):
    """Records the read-back of an environment's removal: `standing` the
    text of what stands or of the listing that did not answer, None where
    nothing stands. The change is logged once: held back, and removed."""
    global _environment_standing
    with _environment_standing_lock:
        held = _environment_standing is not None
        _environment_standing = None if standing is None else [standing, time.monotonic()]
    if standing is not None and not held:
        logger.warning(f"The enclave environment was not removed ({standing}); no order is placed or approved "
                       f"until a removal reads back that nothing stands, made again between orders every "
                       f"{ENVIRONMENT_REMOVAL_RETRY_SECONDS} s")
    elif standing is None and held:
        logger.info("The enclave environment is removed; the orders it held back are placed again")


def remove_enclave_environment(logger, names=(), deadline=None):
    """Removes the containers named `names` with `docker rm -f -v` (their
    anonymous volumes with them), then every container that carries the
    label of the compose project ENCLAVE_COMPOSE_PROJECT
    (COMPOSE_PROJECT_LABEL), whatever its name, with `docker ps -aq --filter
    label=<label>` and `docker rm -f -v`, then every network that carries
    it, with `docker network ls -q --filter label=<label>` and `docker
    network rm`; then reads back what stands (enclave_environment_left).
    None where the read-back answers that nothing of it stands; otherwise
    the text, with no ':', of what stands or of the listing that did not
    answer.

    A listing runs for at most DOCKER_INSPECT_SECONDS and only its standard
    output's words of an ID's form are taken (listed_ids); a removal runs for
    at most DOCKER_CHANGE_SECONDS; each command for at most what is left
    before `deadline` (time.monotonic(), None for none), and none is begun
    once it has passed (utils.DeadlinePassed), which a listing of the
    read-back it ended raises too: neither is a read-back, and nothing is
    recorded of it. No compose file is read.
    docker-compose labels each container and network of a project with it,
    those an ended `up` left among them, and their removal by it leaves
    nothing."""
    global _run_containers_kept

    def bound(seconds):
        return min(seconds, time_left(deadline, "the removal of an enclave environment"))

    if names:
        run_subprocess_status(['docker', 'rm', '-f', '-v', *names], bound(DOCKER_CHANGE_SECONDS), logger)
    label = f'label={COMPOSE_PROJECT_LABEL}={ENCLAVE_COMPOSE_PROJECT}'
    for listing, removal in ((['docker', 'ps', '-aq'], ['docker', 'rm', '-f', '-v']),
                             (['docker', 'network', 'ls', '-q'], ['docker', 'network', 'rm'])):
        code, output = run_subprocess_bounded([*listing, '--filter', label], bound(DOCKER_INSPECT_SECONDS))
        found = listed_ids(output) if code == 0 else []
        if found:
            run_subprocess_status([*removal, *found], bound(DOCKER_CHANGE_SECONDS), logger)
    standing = enclave_environment_left(names, bound)
    record_environment_removal(logger, standing)
    if standing is None:
        _run_containers_kept = False
    return standing


def enclave_environment_left(names, bound):
    """What of an enclave environment docker still holds, read back: None
    where every listing answers (exit 0) and lists nothing, the listings
    being the containers named `names` (`docker ps -aq` with a `name` filter
    `^/?<name>$` for each, in one listing), and the containers and the
    networks that carry the project's label; otherwise the text, with no
    ':', of the first listing that did not answer or of the IDs listed.
    `bound(seconds)` gives each listing's time limit from
    DOCKER_INSPECT_SECONDS, and raises utils.DeadlinePassed once the
    caller's deadline has passed: asked again of a listing that did not
    answer, it tells one the deadline ended."""
    label = ['--filter', f'label={COMPOSE_PROJECT_LABEL}={ENCLAVE_COMPOSE_PROJECT}']
    listings = [('containers', ['docker', 'ps', '-aq', *label]),
                ('networks', ['docker', 'network', 'ls', '-q', *label])]
    if names:
        listings.insert(0, ('containers', ['docker', 'ps', '-aq',
                                           *(arg for name in names for arg in ('--filter', f'name=^/?{name}$'))]))
    standing = []
    for what, listing in listings:
        code, output = run_subprocess_bounded(listing, bound(DOCKER_INSPECT_SECONDS))
        if code != 0:
            bound(DOCKER_INSPECT_SECONDS)
            return f"docker did not answer the listing of the enclave {what}"
        standing.extend(listed_ids(output))
    if standing:
        return f"docker still holds the enclave containers or networks {' '.join(dict.fromkeys(standing))}"
    return None


# The project docker-compose gives a compose run from an order's folder
# (orders/<order id>/) with no project name: the folder's name.
ORDER_FOLDER_PROJECT = re.compile(r'[0-9]+')
# The listings of order_folder_projects, (what, command): the containers,
# then the networks, that carry COMPOSE_PROJECT_LABEL, each line the ID, the
# project and, of a container, the folder docker-compose ran the project's
# compose file from (its label com.docker.compose.project.working_dir),
# separated by tabs.
ORDER_FOLDER_LISTINGS = (
    ('containers', ['docker', 'ps', '-a', '--filter', f'label={COMPOSE_PROJECT_LABEL}', '--format',
                    '{{.ID}}\t{{.Label "com.docker.compose.project"}}\t'
                    '{{.Label "com.docker.compose.project.working_dir"}}']),
    ('networks', ['docker', 'network', 'ls', '--filter', f'label={COMPOSE_PROJECT_LABEL}', '--format',
                  '{{.ID}}\t{{.Label "com.docker.compose.project"}}']))


def order_folder_projects(orders_dirs, keep=None):
    """({'containers': IDs, 'networks': IDs}, None) of the compose projects
    of orders' folders that docker holds: a container whose project is a run
    of ASCII decimal digits (ORDER_FOLDER_PROJECT) or whose working directory
    lies under one of the folders `orders_dirs`, and a network whose project is such a run or the project of such a
    container; none of the project `keep` (None for none). No other
    project's container or network is listed. Each
    listing (ORDER_FOLDER_LISTINGS) runs for at most DOCKER_INSPECT_SECONDS;
    a line whose first field is no ID of DOCKER_OBJECT_ID's form is passed
    over. Where a listing does not answer (exit 0): (what the listings
    before it found, the text, with no ':', of that listing)."""
    below = tuple(os.path.join(os.path.normpath(folder), '') for folder in orders_dirs)
    found, projects = {'containers': [], 'networks': []}, set()
    for what, listing in ORDER_FOLDER_LISTINGS:
        code, output = run_subprocess_bounded(listing, DOCKER_INSPECT_SECONDS)
        if code != 0:
            return found, f"docker did not answer the listing of the {what} of compose projects"
        for line in output.splitlines():
            object_id, _, rest = line.partition('\t')
            project, _, working_dir = rest.partition('\t')
            if not DOCKER_OBJECT_ID.fullmatch(object_id) or (keep is not None and project == keep):
                continue
            if what == 'containers':
                taken = (ORDER_FOLDER_PROJECT.fullmatch(project) is not None
                         or (working_dir != '' and os.path.normpath(working_dir).startswith(below)))
                if taken and project:
                    projects.add(project)
            else:
                taken = ORDER_FOLDER_PROJECT.fullmatch(project) is not None or project in projects
            if taken and object_id not in found[what]:
                found[what].append(object_id)
    return found, None


def remove_order_folder_projects(logger, orders_dirs, keep=None):
    """Removes the containers, with `docker rm -f -v` (their anonymous
    volumes with them), and then the networks, with `docker network rm`, of
    the compose projects of orders' folders (order_folder_projects over
    `orders_dirs`, none of the project `keep`), each removal for at most
    DOCKER_CHANGE_SECONDS, and reads them back the same way. None where the
    read-back answers that none stands; otherwise the text, with no ':', of
    what stands or of the listing that did not answer."""
    found, _ = order_folder_projects(orders_dirs, keep)
    for removal, ids in ((['docker', 'rm', '-f', '-v'], found['containers']),
                         (['docker', 'network', 'rm'], found['networks'])):
        if ids:
            run_subprocess_status([*removal, *ids], DOCKER_CHANGE_SECONDS, logger)
    found, said = order_folder_projects(orders_dirs, keep)
    if said is not None:
        return said
    standing = found['containers'] + found['networks']
    if standing:
        return f"docker still holds the containers or networks of orders' compose projects {' '.join(standing)}"
    return None


_enclave_cleanup_lock = threading.Lock()
_enclave_cleanup_done = False

def terminate_stale_enclave_containers(orders_dirs=(), keep=None):
    """Removes the enclave containers and networks that stand at the
    process's start: the containers of the agent's fixed names, the
    containers and networks of its compose project (remove_enclave_environment),
    and those of the compose projects of orders' folders, `orders_dirs` the
    orders folders of the process's networks (remove_order_folder_projects).
    Where `keep` names the agent's compose project, whose order's run the
    start took up (take_up_runs), it passes over that project: of the fixed
    names it removes etny-validator and the registry container alone, by
    name, nothing by the project's label, and no container or network of the project.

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
    # The agent's fixed container names of the enclave services,
    # etny-validator and the registry the images of a tree are pulled from;
    # 'las' is the per-order Local Attestation Service,
    # distinct from the shared, always-on 'las_Qm...' service, which no exact
    # name here matches. Each command runs
    # for at most DOCKER_INSPECT_SECONDS (a listing) or DOCKER_CHANGE_SECONDS
    # (a removal).
    names = [ENCLAVE_SECURELOCK, ENCLAVE_TRUSTEDZONE, 'etny-validator', ENCLAVE_LAS, REGISTRY_CONTAINER]
    try:
        if keep is None:
            standing = remove_enclave_environment(logger, names)
            if standing is None:
                logger.info("Startup cleanup: no enclave container or network of an earlier run stands")
            else:
                logger.warning(f"Startup cleanup: {standing}; each order's start removes them again")
        else:
            run_subprocess_status(['docker', 'rm', '-f', '-v', 'etny-validator', REGISTRY_CONTAINER],
                                  DOCKER_CHANGE_SECONDS, logger)
            logger.info(f"Startup cleanup: the compose project {keep} of the order taken up is kept")
        standing = remove_order_folder_projects(logger, orders_dirs, keep)
        if standing is None:
            logger.info("Startup cleanup: no container or network of an order folder's compose project stands")
        else:
            logger.warning(f"Startup cleanup: {standing}")
    except Exception as e:
        logger.warning(f"Startup enclave-container cleanup skipped: {e}")


# Docker's own data directory (`docker info`'s DockerRootDir), read at the
# process's start (read_docker_data_dir), and, while none was read, again
# before a pull docker refuses is taken as its image's (__placement_pull);
# None before that and where docker gave none.
_docker_data_dir = None


def read_docker_data_dir(logger):
    """Reads docker's own data directory: `docker info --format
    {{.DockerRootDir}}`, for at most DOCKER_INSPECT_SECONDS, sets
    _docker_data_dir from the answer, None where docker gives no answer or
    the process reads no filesystem there, which one line says."""
    global _docker_data_dir
    code, output = run_subprocess_bounded(['docker', 'info', '--format', '{{.DockerRootDir}}'], DOCKER_INSPECT_SECONDS)
    _docker_data_dir = output.strip() or None if code == 0 else None
    if docker_data_free() == math.inf:
        _docker_data_dir = None
        logger.warning("Docker's data directory was not read: the free disk is that of the network's folder and of / "
                       "before an image is fetched or pulled for a placement")


def docker_data_free():
    """The whole GiB free on the filesystem of docker's own data directory
    (_docker_data_dir), math.inf where none was read or it is not read
    now."""
    try:
        return math.inf if _docker_data_dir is None else (
            HardwareInfoProvider.get_storage_bytes(_docker_data_dir)[1] // 1024 ** 3)
    except OSError:
        return math.inf


def read_compose_up(logger):
    """Reads the node's docker-compose once: `docker-compose version
    --short` and `docker-compose up --help`, each for at most
    DOCKER_INSPECT_SECONDS, sets _compose_up from the answers
    (utils.compose_up_of) and logs the version and the options `up` runs
    with. A node provisioned before 2026-10-01 holds docker-compose 1.25.5
    (Compose v1), whose `up` lists no --pull; one provisioned since holds the
    Compose v2 plugin (ubuntu/etny-node-provision-docker.sh). Where the
    process's environment sets COMPOSE_API_VERSION, one line says whether
    docker-compose is given it (utils.compose_api_version: `auto` or a
    version number) or not (a value of another form)."""
    global _compose_up
    code, version = run_subprocess_status(['docker-compose', 'version', '--short'], DOCKER_INSPECT_SECONDS, None)
    help_code, help_text = run_subprocess_status(['docker-compose', 'up', '--help'], DOCKER_INSPECT_SECONDS, None)
    _compose_up = compose_up_of(version if code == 0 else None, help_text if help_code == 0 else '')
    if _compose_up.pulls_never:
        logger.info(f"docker-compose {_compose_up.version or '(version not read)'}: `up` runs with "
                    f"{' '.join(_compose_up.options)}")
    else:
        logger.warning(f"docker-compose {_compose_up.version or '(version not read)'} takes no --pull never: `up` "
                       f"runs with {' '.join(_compose_up.options) or 'no option'} once docker holds every image "
                       f"the compose names, and a compose naming an image docker does not hold starts no "
                       f"environment")
    if 'COMPOSE_API_VERSION' in os.environ:
        if compose_api_version() is None:
            logger.warning("COMPOSE_API_VERSION is set to a value that is neither auto nor a version number; "
                           "docker-compose is not given it")
        else:
            logger.info(f"docker-compose is given COMPOSE_API_VERSION={compose_api_version()}")

# The payload intake of a replication-only process (ipfs_intake.PayloadIntake),
# or None. It is given the names of the process's networks when it is made;
# each network's replication handle registers its contract and Kubo with it
# as it comes up.
_payload_intake = None


def intake_names(name):
    """The names the payload intake takes the requests of network `name`
    under, the runners' names of the network (config.runner_name): that of
    the network and that of its -unsafe twin where NETWORKS defines one
    (config.unsafe_twin), whose requests are on the contract of the network
    it is named after."""
    return [config.runner_name(twin) for twin in (name, config.unsafe_twin(name)) if twin]


def start_esr_replication_for_network(network):
    """Start the replication thread of one network.

    Paired with the network's resilient_process thread: it pins what this
    network's contracts name into the node's IPFS, over the network's own
    RPC (__replication_round): on a node the current states of the Enclave
    State Registry and the latest bodies of the CAS sessions, on a mirror the
    orders' results and the registered images too. Started exactly once per network per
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
            except pox20.NotRelease as answer:
                say_unbound(network, str(answer))
                time.sleep(UNBOUND_READ_SECONDS)
            except Exception as e:
                config.logger.warning(f"[esr-replication:{net_name}] could not start ({e}); trying again in {retry_in}s")
                time.sleep(retry_in)
                retry_in = min(retry_in * 2, 1800)

        if _payload_intake is not None:
            for name in intake_names(net_name):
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
        # Pair a replication thread with THIS network's processing thread: it
        # pins what this network's contracts name into the node's IPFS, on a
        # node the current states and the latest session bodies, on a mirror
        # the results and the registered images too. Started once here, alongside the network
        # loop, rather than from EtnyPoXNode.__init__ (which is re-created every
        # cycle and blocks on the gas-wait / integration test before it could
        # launch anything). Daemon so it never blocks shutdown.
        start_esr_replication_for_network(network)
        while not stop_of(network.name).is_set():
            try:
                process_network(network)
            except Exception as e:
                logger.error(f"[{network.name}] Restarting due to error: {e}")
                give_back_task_slot(network.name)
                time.sleep(2)  # brief delay before retry
            else:
                give_back_task_slot(network.name)
                logger.info(f"[{network.name}] Process exited cleanly. Restarting.")
                time.sleep(2)  # restart after clean exit

    def start_threads(self, network_configs):
        logger.info("Starting new threads...")
        # The unsafe-only rule counts the handles bound to their PoX since
        # the agent's start (platform_is_unsafe_only).
        forget_every_test_image()
        # Each resilient_process is an infinite per-network loop that holds
        # its worker for the life of the process, so the pool has one worker
        # per network.
        worker_count = max(len(network_configs), 1)
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=worker_count)
        self.futures = [
            self.executor.submit(self.resilient_process, net) for net in network_configs
        ]

# How often the daily restart looks for a network whose thread has ended, in
# seconds.
RESTART_POLL_SECONDS = 2


def initiate_restart(network_configs, task_manager):
    """The daily restart (run_scheduler): each network's thread is stopped
    and started again by itself, and no network waits for another. Every
    network's stop (stop_of) is set; each network whose thread has
    ended, an idle one at its loop's next pass and one with a running order
    after that order (whose run reads no stop), has its test images taken
    out of the unsafe-only rule (forget_test_images), its stop cleared and its thread
    started again on the pool at once, while the others go on. The task
    slot stays with the network that holds it. `network_configs` is the
    list TaskManager.start_threads was given, in its order. Returns once
    every network's thread is started again."""
    logger.info("Initiating restart: each network's thread is started again as it ends")
    for network in network_configs:
        stop_of(network.name).set()
    waiting = list(range(len(network_configs)))
    logged = False
    while waiting:
        for index in list(waiting):
            if not task_manager.futures[index].done():
                continue
            network = network_configs[index]
            forget_test_images(network.name)
            stop_of(network.name).clear()
            task_manager.futures[index] = task_manager.executor.submit(task_manager.resilient_process, network)
            logger.info(f"[{network.name}] Its thread is started again")
            waiting.remove(index)
        if waiting:
            if not logged:
                logged = True
                logger.info(f"The restart waits for {', '.join(network_configs[i].name for i in waiting)} to end "
                            f"the run in progress; the other networks go on")
            time.sleep(RESTART_POLL_SECONDS)
    logger.info("Every network's thread is started again after the restart")

def run_scheduler(interval, network_configs, task_manager):
    """
    Runs in a background thread: every `interval` seconds, initiate_restart().
    """
    while True:
        time.sleep(interval)
        initiate_restart(network_configs, task_manager)


# The most seconds a SIGHUP waits for the tick in progress of each order's
# run before it writes the run's file (order_run.keep_running), a chosen
# value.
SIGHUP_KEEP_SECONDS = 120


def install_sighup_handler():
    """SIGHUP (the unit's KillSignal): the file of each order's run that
    ticks is written once its tick in progress is over
    (order_run.keep_running, at most SIGHUP_KEEP_SECONDS for each), and each
    queue's file (sends.keep_files); then the process exits with code 0.
    Nothing is removed: the order's containers stay, and the next process
    takes the order up (take_up_runs). Platforms without SIGHUP install
    nothing."""
    sighup = getattr(signal, 'SIGHUP', None)
    if sighup is None:
        return

    def on_sighup(signum, frame):
        logger.info(f"SIGHUP received: the state of the order's run is written and the agent exits; its containers and "
                    f"its bucket stay, and the next start takes the run up while its trustedzone runs or once its "
                    f"{order_run.CALL_OBJECT} is written")
        order_run.keep_running(SIGHUP_KEEP_SECONDS)
        sends.keep_files()
        os._exit(0)

    signal.signal(sighup, on_sighup)


def operator_command(command, argv):
    """The operator's command `etny-node.py --<command> --network <name>`,
    `command` one of standing.COMMANDS (--leave, --withdraw, --unbond,
    --handover with its --appoint): writes its request, of what it names
    (standing.command_request), into the network's <command>.json
    (standing.request_path; an -unsafe twin's is the network's it is named
    after) where no request of it stands unanswered there, which the agent
    running that network takes at its standing's next look, and prints the
    answer it writes back (standing.answer_text) within
    standing.ANSWER_SECONDS of the command. Exits 0 on an answer, 2 for an
    unknown network, an --appoint that is no address (as argparse ends, no
    request written) or without an answer, the request standing."""
    arguments = standing.command_arguments(command, argv)
    network = str(arguments.network).lower()
    if network not in config.available_networks():
        print(f"unknown network {arguments.network!r}; one of: {', '.join(sorted(config.available_networks()))}")
        return 2
    if config.is_unsafe_network(network):
        network = config.network_of_twin(network)
    path = standing.request_path(CacheConfig(network).base_path, command)
    if standing.read_request(path) is None:
        standing.write_request(path, time.time(), standing.command_request(command, arguments))
        print(f"--{command} requested on {network}; waiting for the agent's answer")
    else:
        print(f"a --{command} request stands on {network}; waiting for the agent's answer")
    seconds = standing.ANSWER_SECONDS[command]
    answer = standing.await_answer(path, seconds)
    if answer is None:
        print(f"no answer from the agent within {seconds} s (is it running on {network}?); the request stands in "
              f"{path}, the agent answers it there, and --{command} run again waits for that answer")
        return 2
    print(standing.answer_text(command, network, answer))
    return 0


if __name__ == '__main__':

    for operator_word in standing.COMMANDS:
        if f'--{operator_word}' in sys.argv[1:]:
            sys.exit(operator_command(operator_word, sys.argv[1:]))

    network_names = list(config.NETWORKS.keys())

    parser = config.parse_arguments(network_names)
    args = config.parse_command_line(parser)

    try:
        # The networks the command line names that the table holds; a word
        # that names none is passed over with one line (config.parse_networks)
        # and, with no network left, the process ends.
        network_configs = config.parse_networks(args, network_names)
        if not network_configs:
            logger.warning("No network of this agent is named; the agent ends")
            sys.exit(0)

        if config.replication_only:
            # A mirror: no SGX driver, no enclave containers, no order loop.
            # Every configured network gets its replication thread, and the
            # payload intake when IPFS_INTAKE_BIND is set.
            if config.ipfs_intake_bind:
                import ipfs_intake
                _payload_intake = ipfs_intake.PayloadIntake(
                    ledger_path=str(config.base_path / 'ipfs_intake_ledger.json'),
                    bind=config.ipfs_intake_bind, logger=config.logger,
                    networks=[name for network in network_configs for name in intake_names(network.name)],
                    max_bytes=config.ipfs_intake_max_bytes,
                    retention_seconds=config.ipfs_intake_retention_seconds,
                    max_bodies=config.ipfs_intake_max_bodies,
                    read_seconds=config.ipfs_intake_read_seconds,
                    max_chain_reads=config.ipfs_intake_max_chain_reads,
                    header_seconds=config.ipfs_intake_header_seconds,
                    body_bytes_per_second=config.ipfs_intake_body_bytes_per_second,
                    unpinned=lambda: _registered_image_gc.update(due=True))
                _payload_intake.start()
            for network in network_configs:
                start_esr_replication_for_network(network)
            logger.info("Replication-only agent running. Press Ctrl+C to stop.")
            while True:
                time.sleep(1)

        sgx = SGXDriver()

        # The run files of every network are read before any handle is
        # built: a run whose trustedzone runs, or whose file holds its
        # transaction.call, is taken up, and the task slot taken for its
        # network (take_up_runs). The enclave containers an earlier process
        # left are removed, before any network thread starts an order's
        # enclaves, but for the project of a run whose trustedzone runs.
        terminate_stale_enclave_containers([os.path.join(str(CacheConfig(network.name).base_path), ORDERS_DIR)
                                            for network in network_configs], keep=take_up_runs(network_configs))

        # The options of every enclave compose's `up` on this node.
        read_compose_up(config.logger)

        # The object store's first start, with the removal of every user an
        # earlier process left in it: made here unless the containers of a
        # run stand (store_may_start); one that does not pass is made again
        # at the construction of a handle (EtnyPoXNode.__init__).
        store_access.use_endpoint(args.endpoint)
        object_store_start(config.logger, store_may_start)

        # The filesystem the images docker pulls are written to.
        read_docker_data_dir(config.logger)

        # The first check of the registry image, pulled where docker holds
        # none: no order is placed and no integration test started while
        # it is not held (held_registry_image).
        held_registry_image()

        install_sighup_handler()

        # The wallet's sends out and mined on each chain of the networks are
        # taken up from node/sends_<chain id>.json before any handle is built,
        # and each chain's queue runs from here on (sends.take_up).
        for queue in sends.take_up(config.base_path, [network.chain_id for network in network_configs],
                                   Account.from_key(args.privatekey).address, config.logger):
            queue.start()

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
