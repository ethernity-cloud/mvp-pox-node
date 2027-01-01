"""An order run from process_order to the start of its environment, with
canonical strings, its image held as the placement leaves it, and
stand-ins for the fetches (Storage.fetch_file), the object store and
docker. The run's deadline is the order's approval plus its start time-out
by the newest block's time; nothing of the image is fetched, and an image
not held ends the run. The challenge is fetched first; its stored
bytes are the value of ETNY_CLIENT_CHALLENGE, byte for byte, on one line of
the order's .env where they hold clause 1 of the validators' form of a
stored challenge, the request names them by their raw CIDv1 and they decode
to the envelope of a suite 2 challenge by the tests that need no key
(utils.order_challenge; test_challenge_envelope), and any other bytes, or a
CID of another form,
refuse the order, the run's end logged at ERROR with the refusal, before
anything else of it is fetched and before the object store or docker is
asked anything for it. The cases of the CID are the table's cid_cases. The
challenge is read only where os.lstat reads a regular file at its name, and
no link is followed; any other entry, or none, refuses the order with "is
not a file"; a challenge file whose read raises refuses it with "is not
read". The cases of clause 1 of
the validators' table are held in challenge_form_clause1.json. A value of
the .env that holds a line end or a NUL raises before the object store is
asked anything. Driven on an EtnyPoXNode built without __init__; the
environment's start (__start_enclave_environment) is a stand-in that records
what it is given and ends the run. What these tests show is the same on
Windows and on POSIX: the challenge is read as bytes, and the .env is
written with a line feed as its line end. A case that needs a symbolic link
is skipped where the platform refuses to make one (Windows without the
privilege to create symbolic links)."""
import base64
import builtins
import contextlib
import importlib.util
import json
import logging
import os
import random
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from web3 import Web3

import certified_builds
import compose_form
import order_run
import pox_client
import sends
import utils
from stored_challenges import envelope, line

NODE = Path(__file__).resolve().parents[1]
# The cases of clause 1 of the validators' form of a stored challenge, copied
# from ethernity-cas with the answer the agent gives to each.
CLAUSE1 = json.loads((Path(__file__).resolve().parent / "challenge_form_clause1.json").read_text(encoding="utf-8"))
TRUSTEDZONE = "etny-pynithy-testnet"
CLIENT = "0x" + "22" * 20
NODE_ADDRESS = "0x" + "11" * 20
ORDER = 41
DO_REQUEST = 3
TREE = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
COMPOSE_TEXT = ("services:\n  etny-securelock:\n    image: localhost:5000/etny-securelock\n"
                "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n"
                "networks:\n  ethernity:\n    external: true\n")
# The SGX device nodes of the node's host (order_node).
DEVICES = [compose_form.SGX_ENCLAVE, compose_form.SGX_PROVISION]
# The mount of each enclave that is given a user of the object store: of an
# order's file both, of an integration test's the trustedzone's alone.
MOUNTS = {name: f"/run/ecld-store/{name}:/run/ecld:ro" for name in ("etny-trustedzone", "etny-securelock")}
# The compose the agent writes for COMPOSE_TEXT, an integration test's own, on
# a node of 8 CPUs.
WRITTEN_COMPOSE = compose_form.compose_file_text(compose_form.compose_values(COMPOSE_TEXT.encode())[0], 16, DEVICES,
                                                 mounts={"etny-trustedzone": MOUNTS["etny-trustedzone"]})
# The compose of the certified build of TRUSTEDZONE whose image TREE holds,
# and that build.
BUILD_TEXT = ("services:\n  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n    entrypoint: \"\"\n"
              "    command: [ \"/usr/local/bin/python\", \"-I\", \"/etny-trustedzone/trustedzone.py\" ]\n"
              "    environment:\n      - SCONE_HEAP=128M\n      - SCONE_LOG=DEBUG\n"
              "networks:\n  ethernity:\n    external: true\n")
BUILD = certified_builds.Build(utils.unixfs_cid(b"the certified build's tree"), utils.unixfs_cid(BUILD_TEXT.encode()))
# The compose the agent writes for an order whose request's compose is
# COMPOSE_TEXT on that node.
ORDER_COMPOSE = (
    "version: '3.2'\n"
    "services:\n"
    "  etny-securelock:\n"
    "    container_name: etny-securelock\n"
    "    image: localhost:5000/etny-securelock:latest\n"
    "    restart: on-failure:20\n"
    "    networks:\n"
    "      - ethernity\n"
    "    devices:\n"
    "      - \"/dev/sgx_enclave:/dev/sgx_enclave\"\n"
    "    volumes:\n"
    "      - \"/run/ecld-store/etny-securelock:/run/ecld:ro\"\n"
    "    cap_drop: [ \"ALL\" ]\n"
    "    security_opt: [ \"no-new-privileges:true\" ]\n"
    "  etny-trustedzone:\n"
    "    container_name: etny-trustedzone\n"
    "    image: localhost:5000/etny-trustedzone:latest\n"
    "    entrypoint: \"\"\n"
    "    command: [ \"/usr/local/bin/python\", \"-I\", \"/etny-trustedzone/trustedzone.py\" ]\n"
    "    environment:\n"
    "      - \"SCONE_HEAP=128M\"\n"
    "      - \"SCONE_LOG=DEBUG\"\n"
    "    restart: on-failure:20\n"
    "    networks:\n"
    "      - ethernity\n"
    "    devices:\n"
    "      - \"/dev/sgx_enclave:/dev/sgx_enclave\"\n"
    "    volumes:\n"
    "      - \"/run/ecld-store/etny-trustedzone:/run/ecld:ro\"\n"
    "networks:\n"
    "  ethernity:\n"
    "    external: true\n")
CODE_BYTES, INPUT_BYTES = b"the sealed code", b"the sealed input"
COMPOSE, CODE, INPUT = (utils.unixfs_cid(content) for content in (COMPOSE_TEXT.encode(), CODE_BYTES, INPUT_BYTES))
# A stored challenge of suite 2 whose line ends in two '=' and the CID a
# runner names it by: its raw CIDv1, as the runners' add (and
# utils.unixfs_cid) names bytes of at most one block.
CHALLENGE_TEXT = line(81).decode("ascii")
CHALLENGE = utils.unixfs_cid(CHALLENGE_TEXT.encode())
METADATA = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:cert", f"v3:{CODE}", f"v3:{INPUT}",
            "0x" + "00" * 20)
# The seconds before the newest block's time the order was approved, and the
# start time-out frozen on it.
APPROVED_AGO = 10
START_TIMEOUT = 900
# The line at ERROR the run ends with where it refuses the order, before the
# refusal's text.
REFUSED = f"Refusing order {ORDER}: "
NOT_BASE64 = REFUSED + "its challenge (metadata1 field 4) is not standard base64"
LONGER = REFUSED + "its challenge (metadata1 field 4) is longer than 65536 bytes"
NO_ENVELOPE = REFUSED + "its challenge (metadata1 field 4) is no envelope of a suite 2 challenge ({})"


class EnvironmentStarted(BaseException):
    """Raised by the stand-in of __start_enclave_environment: the run reached
    the start of its environment."""


class RunLogger(logging.LoggerAdapter):
    """The run's logger: each line at ERROR and above, the line each end of a
    run is logged in among them, is appended to `results` as (ORDER, its
    text), and every line is handed to the logger `order-run`."""

    def __init__(self, results):
        super().__init__(logging.getLogger("order-run"), {})
        self.results = results

    def log(self, level, msg, *args, **kwargs):
        if level >= logging.ERROR:
            self.results.append((ORDER, msg % args if args else msg))
        super().log(level, msg, *args, **kwargs)


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Chain:
    """The PoX of order ORDER, PROCESSING, of DO request DO_REQUEST, whose
    strings are those of METADATA (places 1 to 4) and duration one hour, as
    the handle reads it (__etny) and as its PoxClient does (__pox_client):
    the strings at the newest block, 1000; the order approved APPROVED_AGO
    seconds before the newest block's time and placed `placed_ago` seconds
    before it, its start time-out
    START_TIMEOUT, no start recorded, no gas price cap, a plain task that is
    no reserved order; its
    calls bound under the PoX's ABI (functions) and its newest block with no
    base fee (w3)."""

    functions = Web3().eth.contract(abi=json.loads((NODE / "docker" / "pox.abi").read_text())).functions
    w3 = SimpleNamespace(eth=SimpleNamespace(get_block=lambda tag: {}), to_checksum_address=Web3.to_checksum_address)
    status = order_run.PROCESSING
    # The seconds before the clock's time the order was placed.
    placed_ago = APPROVED_AGO
    # Its session as sessionOf answers it: no start.
    session = SimpleNamespace(taskWallet="0x" + "00" * 20, startedAt=0, startBlock=0, status=0, outputs=0, inputs=0,
                              lastOutputBlock=0, lastInputBlock=0, lastOutputAt=0, admitted=0, outputHead=bytes(32),
                              inputHead=bytes(32), node="0x" + "00" * 20, requester="0x" + "00" * 20)

    def caller(self, **kwargs):
        return self

    def view(self, name, *args, block):
        assert args in ((ORDER,), (DO_REQUEST,)) and block == 1000
        if name == "orderApprovedAt":
            return int(time.time()) - APPROVED_AGO
        if name == "orderPlacedAt":
            return int(time.time()) - self.placed_ago
        if name == "orderDeclared":
            return SimpleNamespace(commits=0, newKeys=0, startTimeoutSeconds=START_TIMEOUT)
        return {"_getOrder": SimpleNamespace(status=self.status, doRequest=DO_REQUEST), "orderTerminatedAt": 0,
                "sessionOf": self.session, "settlementOutcome": 0, "orderTerms": SimpleNamespace(gasPriceCapWei=0),
                "getDORequestImages": SimpleNamespace(session=False),
                "orderResultAt": SimpleNamespace(at=0, blockNumber=0),
                "orderReport": SimpleNamespace(reserved=False, recorded=True, commits=0, newKeys=0)}[name]

    def gas_table(self, block):
        return SimpleNamespace(gStart=150_000, gStartSession=180_000, gResult=400_000, gResultSession=450_000)

    def _getOrder(self, order_id):
        assert order_id == ORDER
        return (CLIENT, NODE_ADDRESS, DO_REQUEST, 7, order_run.PROCESSING)

    def metadata(self, request):
        assert request == DO_REQUEST
        return METADATA

    def _getDORequest(self, request):
        # Its status 1, BOOKED.
        return (CLIENT, 1, 1, 1, 1, 1, 3, 1)

    def header(self, block="latest"):
        return pox_client.Header(1000, int(time.time()))

    def request_strings(self, request, at):
        assert at == 1000
        return pox_client.RequestStrings(request, *self.metadata(request)[1:5])


class Closings:
    """The wallet's queue as an order's closing asks it: each send recorded
    in `wanted` as (key, the result's text, the cover, its kind, its gas
    limit's figure) and mined at once, the chain `chain` then holding the
    order CLOSED."""

    def __init__(self, chain=None):
        self.chain = chain
        self.wanted = []
        self.statuses = {}

    def want(self, key, call, kind, test, fees=None, gas=None, urgent=False, percent=0, after=None):
        self.wanted.append((key, call.args[1], call.args[2], kind, gas.figure))
        self.statuses[key] = sends.Status(sends.MINED, len(self.wanted), "0x01", 1000, None, None)
        if self.chain is not None:
            self.chain.status = order_run.CLOSED
        return self.statuses[key]

    def status(self, key):
        return self.statuses.get(key)


# The PoX's pricing as the run reads it (its params by name).
PRICING = SimpleNamespace(functions=SimpleNamespace(
    params=lambda: SimpleNamespace(call=lambda: SimpleNamespace(priorityFeeWei=0, epochSeconds=3600))))
ZERO_COVER = (0, 0, bytes(32), bytes(32))


def closing_stand_ins(node, monkeypatch):
    """The reads and the queue the node's own closing of an order takes:
    the pricing (PRICING) and the queue (Closings over the node's PoX
    client), on `node`; the closing's ticks follow each other with no
    pause."""
    node._EtnyPoXNode__pricing = PRICING
    node._EtnyPoXNode__sender = Closings(node._EtnyPoXNode__pox_client)
    monkeypatch.setattr(order_run, "TICK_SECONDS", 0)


class Store:
    """The object store's stand-in: each call is appended to `events` with
    what it was given; an upload with the bytes of the file at that
    moment."""

    def __init__(self, events):
        self.events = events
        self.deadline = None

    @contextlib.contextmanager
    def within(self, deadline):
        self.deadline = deadline
        try:
            yield
        finally:
            self.deadline = None

    def delete_bucket(self, bucket):
        self.events.append(("delete_bucket", bucket))
        return True, ""

    def create_bucket(self, bucket):
        self.events.append(("create_bucket", bucket))
        return True, ""

    def upload_file(self, bucket, name, path):
        self.events.append(("upload_file", bucket, name, str(path), Path(path).read_bytes()))
        return True, ""

    def put_file_content(self, bucket, name, content_type, data):
        self.events.append(("put_file_content", bucket, name, data.read()))
        return True, ""


def order_node(agent, monkeypatch, tmp_path, challenge, cwd=None, moved_to=None, refused=None, ended=False,
               contents=None, named=None, held=None):
    """(node, base, events, results): an EtnyPoXNode whose base path is
    tmp_path/repo/node/bloxberg_testnet, which holds the order's image as
    the placement leaves it (the composes `held`, {CID: bytes}, COMPOSE's by
    default, stored under their CIDs, the tree a directory with the
    registry layout named in the file of extracted trees, and BUILD known as
    the certified build it holds, its compose stored), whose request
    names its challenge (metadata1 field 4 of the metadata Chain answers)
    `named`, the raw CIDv1 of the bytes `challenge` by default
    (utils.unixfs_cid), whose fetches (Storage.fetch_file) write the order's
    files there (the challenge the bytes `challenge` under the CID the
    request names), raise the refusal of the CID `refused` when they come to
    it, and raise DeadlinePassed where `ended`, whose object store, docker
    commands and environment's start append to `events` in order, and whose
    log lines at ERROR append to `results` (RunLogger); the working directory
    `cwd`, the base path by default, and `moved_to`, where given, from each
    docker command on, as another network's handle moves it."""
    base = tmp_path / "repo" / "node" / "bloxberg_testnet"
    base.mkdir(parents=True)
    events, results = [], []
    # (CID, deadline, limit) of each fetch, as the order gave them.
    fetch_bounds = []
    named = utils.unixfs_cid(challenge) if named is None else named
    contents = {named: challenge, CODE: CODE_BYTES, INPUT: INPUT_BYTES, **(contents or {})}
    for cid, text in (held if held is not None else {COMPOSE: COMPOSE_TEXT.encode()}).items():
        (base / cid).write_bytes(text)
    (base / TREE / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
    utils.record_extracted_image_tree(str(base), TREE)
    (base / BUILD.compose).write_bytes(BUILD_TEXT.encode())
    builds = certified_builds.CertifiedBuilds(base / "certified_builds.json", "0x" + "e1" * 20, logging.getLogger("x"))
    builds.found[TREE] = {TRUSTEDZONE: [*BUILD, "sha256:" + "ab" * 32]}
    request = Chain.metadata

    def naming(chain, request_id):
        owner, image, *others = request(chain, request_id)
        fields = image.split(":")
        fields[4] = named
        return (owner, ":".join(fields), *others)

    monkeypatch.setattr(Chain, "metadata", naming)

    def fetch_file(cid, deadline, limit, dial=None):
        events.append(("fetch_file", cid))
        fetch_bounds.append((cid, deadline, limit))
        if cid == refused:
            raise utils.ArchiveRefused(refused, f"the member '{refused}/a' is no regular file or directory")
        if ended:
            raise utils.DeadlinePassed(f"the fetch of {cid}: the deadline passed")
        (base / cid).write_bytes(contents[cid])

    def start(tree, compose, deadline, trustedzones=(), prepare=None):
        assert deadline - time.monotonic() > agent.ORDER_START_SECONDS - 60
        events.append(("start", tree, tuple(trustedzones), node.order_docker_compose_file, os.getcwd()))
        raise EnvironmentStarted

    def object_store_up(logger, timeout):
        assert 0 < timeout <= agent.OBJECT_STORE_UP_SECONDS
        events.append(("object store up",))
        if moved_to is not None:
            os.chdir(moved_to)

    monkeypatch.setattr(agent, "object_store_up", object_store_up)
    monkeypatch.setattr(agent, "held_device_nodes", lambda paths: [path for path in paths if path in DEVICES])
    monkeypatch.setattr(agent, "remove_enclave_environment",
                        lambda logger, names=(), deadline=None: events.append(("environment removed", tuple(names))))
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = RunLogger(results)
    node.cache_config = SimpleNamespace(base_path=base)
    node._EtnyPoXNode__matching = None
    node._EtnyPoXNode__etny = Chain()
    node._EtnyPoXNode__pox_client = node._EtnyPoXNode__etny
    closing_stand_ins(node, monkeypatch)
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", rpc_delay=0, block_time=5,
                                                        chain_id=8995, contract_address="0x" + "aa" * 20,
                                                        rpc_url="https://rpc.example")
    node._EtnyPoXNode__address = NODE_ADDRESS
    node._EtnyPoXNode__file_windows = []
    node._EtnyPoXNode__number_of_cpus = 8
    node._EtnyPoXNode__trustedzones = {TRUSTEDZONE: "dcap"}
    node._EtnyPoXNode__integration_images = [TRUSTEDZONE]
    node._EtnyPoXNode__certified_builds = builds
    node._EtnyPoXNode__cas_selection = None
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__advertised_record = lambda: None
    node._EtnyPoXNode__start_enclave_environment = start
    node.storage = SimpleNamespace(fetch_file=fetch_file, fetch_bounds=fetch_bounds)
    node.swift_stream_service = Store(events)
    # An image the node does not hold: the registry's record of TREE holds a
    # certificate and COMPOSE, and the fetches of its compose and tree end
    # at the order's deadline unless a test gives its own.
    node._EtnyPoXNode__image_registry = registry_of({TREE: ("certificate", COMPOSE)})

    def fetch_ended(cid, deadline):
        raise utils.DeadlinePassed(f"the fetch of {cid}: the deadline passed")
    node._EtnyPoXNode__placement_fetch_compose = fetch_ended
    node._EtnyPoXNode__placement_fetch_tree = fetch_ended
    monkeypatch.chdir(cwd or base)
    return node, base, events, results


def registry_of(records):
    """The image registry as placement.image_record reads it: imageDetails
    of a tree answers its record of `records` ({tree: (certPublicKey,
    dockerComposeHash)}), empty texts for another."""
    outputs = [{"name": "certPublicKey"}, {"name": "dockerComposeHash"}]
    return SimpleNamespace(functions=SimpleNamespace(imageDetails=lambda tree: SimpleNamespace(
        abi={"outputs": outputs}, call=lambda block_identifier=None: records.get(tree, ("", "")))))


def run(node):
    """process_order of ORDER up to the start of its environment, or its
    end."""
    try:
        node.process_order(ORDER)
    except EnvironmentStarted:
        pass


def test_an_order_with_canonical_strings_runs_to_the_start_of_its_environment_with_these_paths_and_calls(
        agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    run(node)
    assert results == []
    folder = os.path.join(str(base), "orders", str(ORDER))
    env = f"{os.path.join(folder, f'etny-order-{ORDER}')}/.env"
    bucket = f"{TRUSTEDZONE}-v3"
    expected_env = (f"ETNY_CLIENT_CHALLENGE={CHALLENGE_TEXT}\nETNY_ORDER_ID={ORDER}\n"
                    f"ETNY_NODE_ADDRESS={NODE_ADDRESS}\n").encode()
    assert events == [
        ("fetch_file", CHALLENGE),
        ("fetch_file", CODE),
        ("fetch_file", INPUT),
        ("object store up",),
        ("environment removed", agent.ENVIRONMENT_CONTAINER_NAMES),
        ("delete_bucket", bucket),
        ("delete_bucket", "etny-bucket-integration"),
        ("create_bucket", bucket),
        ("upload_file", bucket, "payload.etny", f"{base}/{CODE}", CODE_BYTES),
        ("upload_file", bucket, "input.txt", f"{base}/{INPUT}", INPUT_BYTES),
        ("upload_file", bucket, ".env", env, expected_env),
        ("start", TREE, (TRUSTEDZONE,), os.path.join(folder, "docker-compose.yml"), str(base)),
    ]
    assert utils.extracted_image_trees(str(base)) == [TREE]
    assert (Path(folder) / "docker-compose.yml").read_bytes() == ORDER_COMPOSE.encode()


# Two enclaves provisioned by a CAS, as the SDKs' composes hold them (no
# entrypoint and no command), and the trustedzone's with a command, a session
# and sizes of its own; the compose of the certified build of each.
SDK_TEXT = ("services:\n"
            "  las:\n    image: localhost:5000/etny-las\n"
            "  etny-securelock:\n    image: localhost:5000/etny-securelock\n    environment:\n"
            "      - SCONE_CAS_ADDR=cas.example\n      - SCONE_LAS_ADDR=las\n"
            "      - SCONE_CONFIG_ID=dapp_SECURELOCK_V3_testnet_1/application\n      - SCONE_HEAP=1G\n"
            "    depends_on:\n      - las\n"
            "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n    environment:\n"
            "      - SCONE_CAS_ADDR=cas.example\n      - SCONE_LAS_ADDR=las\n"
            "      - SCONE_CONFIG_ID=etny-pynithy-trustedzone-v3-0.0.1/application\n      - SCONE_LOG=FATAL\n"
            "    depends_on:\n      - las\n"
            "networks:\n  ethernity:\n    external: true\n")
OWN_TEXT = SDK_TEXT.replace(
    "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n",
    "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n    entrypoint: \"\"\n"
    "    command: [ \"/usr/local/bin/python\", \"/other.py\" ]\n").replace(
    "etny-pynithy-trustedzone-v3-0.0.1/", "another-session/").replace("SCONE_LOG=FATAL", "SCONE_HEAP=4G")
CAS_BUILD_TEXT = ("services:\n"
                  "  las:\n    image: localhost:5000/etny-las\n    ports:\n      - target: 18766\n"
                  "        published: 18766\n        protocol: tcp\n        mode: host\n"
                  "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n    entrypoint: \"\"\n"
                  "    command: [ \"/usr/local/bin/python\", \"-I\", \"/etny-trustedzone/trustedzone.py\" ]\n"
                  "    environment:\n"
                  "      - SCONE_CAS_ADDR=cas.example\n      - SCONE_LAS_ADDR=las\n"
                  "      - SCONE_CONFIG_ID=etny-pynithy-trustedzone-v3-0.0.2/application\n"
                  "      - SCONE_HEAP=128M\n      - SCONE_LOG=DEBUG\n"
                  "    depends_on:\n      - las\n"
                  "networks:\n  ethernity:\n    external: true\n")


def hold_build(node, base, text):
    """The certified build found for TREE given the compose `text`, held
    under the base path."""
    cid = utils.unixfs_cid(text.encode())
    (base / cid).write_bytes(text.encode())
    node._EtnyPoXNode__certified_builds.found[TREE] = {
        TRUSTEDZONE: [BUILD.tree, cid, "sha256:" + "ab" * 32]}


def service_lines(text, service):
    """The lines of the block of `service` in a file the agent wrote."""
    block = text.split(f"  {service}:\n", 1)[1].splitlines()
    return block[:next((at for at, line in enumerate(block) if not line.startswith("    ")), len(block))]


@pytest.mark.parametrize("text", [SDK_TEXT, OWN_TEXT, COMPOSE_TEXT],
                         ids=["the SDK's compose", "a trustedzone of its own", "no las and no environment"])
def test_an_orders_trustedzone_and_las_are_written_from_its_certified_build_and_its_securelock_from_its_request(
        agent, monkeypatch, tmp_path, text):
    compose = utils.unixfs_cid(text.encode())
    monkeypatch.setattr(Chain, "metadata", lambda chain, request_id: (
        METADATA[0], METADATA[1].replace(COMPOSE, compose), *METADATA[2:]))
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(),
                                             held={compose: text.encode()})
    hold_build(node, base, CAS_BUILD_TEXT)
    resolved = []
    node._EtnyPoXNode__resolve_cas_for_task = lambda: resolved.append(1) or {
        "scone_cas_addr": "cas2.example:19765", "address": "0x" + "01" * 20}
    run(node)
    assert results == [] and resolved == [1] and events[-1][0] == "start"
    written = (base / "orders" / str(ORDER) / "docker-compose.yml").read_text()
    assert service_lines(written, "etny-trustedzone") == [
        "    container_name: etny-trustedzone",
        "    image: localhost:5000/etny-trustedzone:latest",
        '    entrypoint: ""',
        '    command: [ "/usr/local/bin/python", "-I", "/etny-trustedzone/trustedzone.py" ]',
        "    environment:",
        '      - "SCONE_CAS_ADDR=cas2.example:19765"',
        '      - "SCONE_LAS_ADDR=las"',
        '      - "SCONE_CONFIG_ID=etny-pynithy-trustedzone-v3-0.0.2/application"',
        '      - "SCONE_HEAP=128M"',
        '      - "SCONE_LOG=DEBUG"',
        "    restart: on-failure:20",
        "    networks:",
        "      - ethernity",
        "    devices:",
        '      - "/dev/sgx_enclave:/dev/sgx_enclave"',
        "    volumes:",
        '      - "/run/ecld-store/etny-trustedzone:/run/ecld:ro"',
        "    depends_on:",
        "      - las"]
    assert "        published: 18766" in service_lines(written, "las")
    assert "    volumes:" not in service_lines(written, "las")
    securelock = service_lines(written, "etny-securelock")
    assert securelock[-6:] == ["    volumes:", '      - "/run/ecld-store/etny-securelock:/run/ecld:ro"',
                               '    cap_drop: [ "ALL" ]', '    security_opt: [ "no-new-privileges:true" ]',
                               "    depends_on:", "      - las"]
    assert sum("/run/ecld" in line for line in securelock) == 1
    assert [line for line in securelock if "SCONE_" in line] == ([] if text == COMPOSE_TEXT else [
        '      - "SCONE_CAS_ADDR=cas2.example:19765"', '      - "SCONE_LAS_ADDR=las"',
        '      - "SCONE_CONFIG_ID=dapp_SECURELOCK_V3_testnet_1/application"', '      - "SCONE_HEAP=1G"'])


def test_an_order_whose_certified_build_has_no_las_is_written_without_one_and_contacts_no_cas(
        agent, monkeypatch, tmp_path):
    """The request's compose has a las and its enclaves name a CAS; the
    certified build's has neither: its trustedzone decides whether a CAS is
    resolved."""
    compose = utils.unixfs_cid(SDK_TEXT.encode())
    monkeypatch.setattr(Chain, "metadata", lambda chain, request_id: (
        METADATA[0], METADATA[1].replace(COMPOSE, compose), *METADATA[2:]))
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(),
                                             held={compose: SDK_TEXT.encode()})
    node._EtnyPoXNode__resolve_cas_for_task = lambda: pytest.fail("no CAS is resolved")
    run(node)
    assert results == [] and events[-1][0] == "start"
    written = (base / "orders" / str(ORDER) / "docker-compose.yml").read_text()
    assert "\n  las:\n" not in written and "depends_on" not in written
    assert service_lines(written, "etny-trustedzone") == service_lines(ORDER_COMPOSE, "etny-trustedzone")


@pytest.mark.parametrize("name", ["metadata1", "metadata2", "metadata3", "metadata4"])
def test_an_order_of_a_request_whose_strings_are_no_text_is_refused_at_their_first_read(
        agent, monkeypatch, tmp_path, name):
    """The request's log holds a byte of no encoding, read by the release's
    client of a chain: the node closes the order as one whose strings are
    refused, and nothing of it is fetched or prepared."""
    import test_request_strings as strings
    chain = strings.request_chain(logs=0)
    held = dict(zip(("metadata1", "metadata2", "metadata3", "metadata4"), METADATA[1:]))
    chain.emit(strings.POX, "DORequestData", strings.CREATED, doRequestId=strings.REQUEST,
               **dict(held, **{name: held[name].encode() + b"\xff"}))
    client = strings.client_on(chain)
    monkeypatch.setattr(Chain, "request_strings", lambda pox, request, at: client.request_strings(strings.REQUEST, at))
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    run(node)
    assert results == [(ORDER, REFUSED + f"its {name} is no UTF-8 text")]
    assert len(strings.log_queries(chain)) == 1
    assert events == [] and not (base / "orders").exists()
    assert [key for key, *_ in node._EtnyPoXNode__sender.wanted] == [f"close:{ORDER}"]


# Composes outside the form, each with the rule that refuses it: a service of
# the developer's own, a key the form does not hold, a compose that is not
# read as the form's structure, one that is no file of ASCII.
COMPOSES_OUTSIDE = [
    (COMPOSE_TEXT.replace("networks:", "  web:\n    image: localhost:5000/web\nnetworks:"), "service-name"),
    (COMPOSE_TEXT.replace("etny-trustedzone\n", "etny-trustedzone\n    volumes:\n      - /:/host\n", 1),
     "service-key"),
    (COMPOSE_TEXT.replace("    image: localhost:5000/etny-securelock\n",
                          "    environment:\n  - SCONE_HEAP=1G\n    image: localhost:5000/etny-securelock\n"),
     "indentation"),
    ("﻿" + COMPOSE_TEXT, "byte"),
]


@pytest.mark.parametrize("text, rule", COMPOSES_OUTSIDE, ids=[rule for _, rule in COMPOSES_OUTSIDE])
def test_an_order_whose_compose_is_outside_the_form_is_refused_before_its_files_are_fetched(
        agent, monkeypatch, tmp_path, text, rule):
    compose = utils.unixfs_cid(text.encode())
    metadata = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{compose}:{CHALLENGE}:cert", f"v3:{CODE}", f"v3:{INPUT}",
                "0x" + "00" * 20)
    monkeypatch.setattr(Chain, "metadata", lambda self, request: metadata)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(),
                                             held={compose: text.encode()})
    run(node)
    assert results == [(ORDER, REFUSED + "its compose (metadata1 field 3) is not in the "
                               f"form ({compose_form.RULES[rule]})")]
    assert events == []
    assert not (base / "orders").exists()


@pytest.mark.parametrize("missing, fetched", [("the compose", [("compose", COMPOSE)]), ("the tree", [("tree", TREE)]),
                                              ("the compose's bytes", [("compose", COMPOSE)])])
def test_an_image_the_node_does_not_hold_is_judged_and_fetched_within_the_orders_start_time_out(
        agent, monkeypatch, tmp_path, missing, fetched):
    """An order another party placed on the node's offer: its image, not
    held (the compose stored under its CID whose bytes give it and the tree
    named in the file of extracted trees), is judged by the registry's
    record and fetched within the order's start deadline, the compose where
    no stored file gives its CID, the tree where it is not held; the run
    then goes on to the start of its environment."""
    held = {"the compose": {}, "the tree": None, "the compose's bytes": {COMPOSE: COMPOSE_TEXT.encode() + b"#"}}
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(),
                                             held=held[missing])
    if missing == "the tree":
        utils.remove_tree(str(base / TREE))
    asked = []

    def fetch_compose(cid, deadline):
        assert 0 < deadline - time.monotonic() <= START_TIMEOUT
        asked.append(("compose", cid))
        (base / cid).write_bytes(COMPOSE_TEXT.encode())
        return True

    def fetch_tree(cid, deadline):
        assert 0 < deadline - time.monotonic() <= START_TIMEOUT
        asked.append(("tree", cid))
        (base / cid / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
        utils.record_extracted_image_tree(str(base), cid)
        return True
    node._EtnyPoXNode__placement_fetch_compose = fetch_compose
    node._EtnyPoXNode__placement_fetch_tree = fetch_tree
    run(node)
    assert results == [] and asked == fetched
    assert events[-1][0] == "start" and events[-1][1] == TREE


@pytest.mark.parametrize("record, refusal", [
    (("", COMPOSE), "its image tree (metadata1 field 1) is not registered with a certificate"),
    (("certificate", utils.unixfs_cid(b"another compose")),
     "the image registry names another compose of its image tree than metadata1 field 3"),
], ids=["no certificate", "another compose"])
def test_an_image_not_held_whose_record_refuses_it_refuses_the_order_before_anything_is_fetched(
        agent, monkeypatch, tmp_path, record, refusal):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(), held={})
    node._EtnyPoXNode__image_registry = registry_of({TREE: record})
    run(node)
    assert results == [(ORDER, REFUSED + refusal)]
    assert events == [] and not (base / "orders").exists()


@pytest.mark.parametrize("ended, text", [
    (utils.DeadlinePassed("the fetch: the deadline passed"), None),
    (utils.ArchiveRefused(TREE, "a member is no regular file or directory"),
     REFUSED + "its image names content the node refuses"),
    (utils.BoundReached(TREE, f"{TREE} holds more than its bound"), REFUSED + f"{TREE} holds more than its bound"),
], ids=["its deadline", "content refused", "its bound"])
def test_an_image_not_held_whose_fetch_does_not_end_by_the_deadline_or_is_refused_closes_the_order(
        agent, monkeypatch, tmp_path, ended, text):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    utils.remove_tree(str(base / TREE))

    def fetch_tree(cid, deadline):
        raise ended
    node._EtnyPoXNode__placement_fetch_tree = fetch_tree
    run(node)
    assert results == [(ORDER, text or DEADLINE_PASSED)]
    assert events == [] and not (base / "orders").exists()


@pytest.mark.parametrize("ago, timeout", [(10, 900), (300, 600), (899, 900)])
def test_the_runs_deadline_is_the_approval_plus_the_start_time_out_by_the_newest_blocks_time(
        agent, monkeypatch, tmp_path, ago, timeout):
    monkeypatch.setattr(sys.modules[__name__], "APPROVED_AGO", ago)
    monkeypatch.setattr(sys.modules[__name__], "START_TIMEOUT", timeout)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    deadline, approved, read_timeout = node._EtnyPoXNode__order_deadline(ORDER)
    assert read_timeout == timeout and abs(deadline - (time.monotonic() + timeout - ago)) < 2


def test_a_start_deadline_that_reads_zero_or_no_answer_is_read_again_until_it_answers(agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    answers = [pox_client.NoAnswer("orderApprovedAt: no answer"), 0, int(time.time()) - 5]
    asked = []

    def view(name, *args, block):
        asked.append(name)
        if name == "orderApprovedAt":
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return SimpleNamespace(startTimeoutSeconds=900)

    node._EtnyPoXNode__pox_client = SimpleNamespace(header=Chain().header, view=view)
    monkeypatch.setattr(agent.time, "sleep", lambda seconds: asked.append(("sleep", seconds)))
    deadline, approved, timeout = node._EtnyPoXNode__order_deadline(ORDER)
    assert asked == ["orderApprovedAt", ("sleep", 5), "orderApprovedAt", "orderDeclared", ("sleep", 5),
                     "orderApprovedAt", "orderDeclared"]
    assert timeout == 900 and abs(deadline - (time.monotonic() + 895)) < 2


def test_the_orders_folder_and_compose_are_under_the_base_path_whatever_the_working_directory(
        agent, monkeypatch, tmp_path):
    elsewhere = tmp_path / "repo" / "node" / "polygon_amoy"
    elsewhere.mkdir(parents=True)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(), cwd=elsewhere,
                                             moved_to=elsewhere)
    run(node)
    folder = os.path.join(str(base), "orders", str(ORDER))
    assert node.order_folder == os.path.join(folder, f"etny-order-{ORDER}")
    assert node.order_docker_compose_file == os.path.join(folder, "docker-compose.yml")
    assert os.listdir(elsewhere) == []
    assert sorted(os.listdir(folder)) == ["docker-compose.yml", f"etny-order-{ORDER}", order_run.RUN_FILE]
    assert os.listdir(node.order_folder) == [".env"]
    assert events[-1] == ("start", TREE, (TRUSTEDZONE,), os.path.join(folder, "docker-compose.yml"), str(elsewhere))
    assert os.listdir(elsewhere) == []


def test_a_networks_paths_are_absolute_from_its_construction_and_two_networks_keep_an_order_id_apart(
        agent, monkeypatch, tmp_path):
    """cache_config is loaded as from a relative path (its __file__
    node/cache_config.py, the working directory tmp_path); the working
    directory then moves to one network's base path, as a handle's
    os.chdir does, and each network's order paths stay under its own."""
    import cache_config
    (tmp_path / "node").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cache_config, "__file__", os.path.join("node", "cache_config.py"))
    nodes = []
    for name in ("bloxberg_testnet", "bloxberg_testnet_pox10"):
        node = object.__new__(agent.EtnyPoXNode)
        node.cache_config = cache_config.CacheConfig(name)
        nodes.append(node)
    monkeypatch.chdir(tmp_path / "node" / "bloxberg_testnet")
    first, second = (node.order_path(ORDER, "placed_at") for node in nodes)
    assert first == os.path.join(str(tmp_path), "node", "bloxberg_testnet", "orders", str(ORDER), "placed_at")
    assert second == os.path.join(str(tmp_path), "node", "bloxberg_testnet_pox10", "orders", str(ORDER), "placed_at")
    assert nodes[1].cache_config.placement_filepath.is_absolute()


def written_challenge(events):
    """The value of ETNY_CLIENT_CHALLENGE in the .env the object store's
    stand-in was given, as bytes, after asserting that it stands on one line
    of its own, followed by the order's id."""
    uploads = {event[2]: event[4] for event in events if event[0] == "upload_file"}
    lines = uploads[".env"].split(b"\n")
    assert lines[-1] == b""
    (value,) = [line[len(b"ETNY_CLIENT_CHALLENGE="):] for line in lines
                if line.startswith(b"ETNY_CLIENT_CHALLENGE=")]
    assert lines[lines.index(b"ETNY_CLIENT_CHALLENGE=" + value) + 1] == f"ETNY_ORDER_ID={ORDER}".encode()
    return value


def assert_refused_before_anything_else(base, events, results, refusal, named=CHALLENGE):
    """The run ends with the line `refusal` after the fetch of its challenge
    alone, the CID `named`: nothing else of it is fetched, nothing is
    uploaded, no bucket is touched, no docker command runs and no enclave
    environment is started."""
    assert results == [(ORDER, refusal)]
    assert events == [("fetch_file", named)]
    assert not (base / "orders").exists()


def stored_text(case):
    """The stored text of a case of the validators' table, as bytes: its
    'stored', and its 'stored_tail' text repeated where it has one."""
    tail = case.get("stored_tail")
    return (case["stored"] + (tail["text"] * tail["times"] if tail else "")).encode("utf-8")


# The agent's refusal for each refusal of clause 1 the validators' table names.
CLAUSE1_REFUSALS = {"challenge is not base64": NOT_BASE64, "challenge is longer than 65536 bytes": LONGER}


@pytest.mark.parametrize("case", CLAUSE1["cases"], ids=[case["name"] for case in CLAUSE1["cases"]])
def test_each_case_of_clause_1_of_the_validators_table_is_refused_by_it_or_after_it_for_its_envelope(
        agent, monkeypatch, tmp_path, case):
    """A text that holds clause 1 is a JSON envelope in base64, which is no
    challenge of a suite 2 order."""
    stored = stored_text(case)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert case["answer"] == ("no envelope" if case["refusal"] is None else "refused")
    refusal = NO_ENVELOPE.format("form") if case["refusal"] is None else CLAUSE1_REFUSALS[case["refusal"]]
    assert_refused_before_anything_else(base, events, results, refusal, utils.unixfs_cid(stored))


def test_the_table_holds_the_29_cases_of_clause_1():
    """The 29 cases of clause 1 (the source's cases 1 to 18, 85, 86, 97 to
    104 and 119), their stored texts of 4 to 65,540 bytes."""
    assert len(CLAUSE1["cases"]) == 29
    assert [len(stored_text(case)) for case in CLAUSE1["cases"]][18:21] == [496, 65536, 65540]


def test_standard_base64_takes_and_refuses_the_texts_the_validators_base64_strict_does():
    """The texts of client_challenge.rs's test of base64_strict, each with
    the answer it gets there."""
    for text in ["", "QUJD", "QUI=", "QQ==", "+/+/", "AAAA"]:
        assert utils.standard_base64(text.encode()), text
    for text in ["QQ", "QQ=", "QUJ", "QUJD\n", "Q===", "====", "QQ==QQ==", "=QQ=", "QUJ=QUJD", "QUJ=", "QR==", "QZ==",
                 "-_-_", "QUJ!", "QU J", "QUJ\n", "\tQUJ", "QUJD\r\n", "\N{NARROW NO-BREAK SPACE}Q",
                 "\N{ZERO WIDTH NO-BREAK SPACE}Q"]:
        assert not utils.standard_base64(text.encode()), repr(text)


# A stored challenge the agent takes, standard base64 that ends in two '=';
# each case below changes it in place, so that its length stays a multiple of
# 4 and the change alone is what the rule refuses.
VALID = CHALLENGE_TEXT.encode()


@pytest.mark.parametrize("stored", [
    VALID[:8] + b"\n" + VALID[9:], VALID[:8] + b"\r\n" + VALID[10:], VALID[:8] + b"\r" + VALID[9:],
    VALID[:-1] + b"\n", b" " + VALID[1:], VALID[:8] + "\N{LINE SEPARATOR}".encode() + VALID[11:],
    VALID[:8] + "\x85".encode() + VALID[10:], VALID[:8] + b"#" + VALID[9:], VALID[:8] + b'"' + VALID[9:],
    VALID[:8] + b"'" + VALID[9:], VALID[:8] + b"\0" + VALID[9:], VALID[:8] + b"\xff" + VALID[9:]],
    ids=["a line feed", "a carriage return and a line feed", "a lone carriage return", "a line feed at its end",
         "a space at its start", "U+2028", "U+0085", "#", "a double quote", "a single quote", "a NUL",
         "a byte that is no UTF-8"])
def test_a_challenge_that_is_no_standard_base64_closes_the_order_before_anything_else_is_fetched(
        agent, monkeypatch, tmp_path, stored):
    assert len(stored) == len(VALID) and utils.standard_base64(VALID)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert_refused_before_anything_else(base, events, results, NOT_BASE64, utils.unixfs_cid(stored))


@pytest.mark.parametrize("stored", [
    VALID + b"\n", VALID[:-1] + b" ", VALID[:8] + "\N{LATIN SMALL LETTER E WITH ACUTE}".encode() + VALID[10:],
    VALID[:8] + b"=" + VALID[9:], VALID[:-3] + b"===", VALID[:-1], VALID + b"A", b"QR==", b"QUJ="],
    ids=["a line feed after it", "a space at its end", "a UTF-8 letter outside ASCII", "'=' in the middle",
         "three '=' at its end", "one byte short", "one byte more", "nonzero bits under two '='",
         "nonzero bits under one '='"])
def test_a_challenge_of_another_length_or_padding_closes_the_order_before_anything_else_is_fetched(
        agent, monkeypatch, tmp_path, stored):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert_refused_before_anything_else(base, events, results, NOT_BASE64, utils.unixfs_cid(stored))


def random_text(length, seed):
    """Standard base64 of `length` random bytes: no '=' at its end where
    `length` is a multiple of 3, one where it leaves 2, two where it leaves
    1."""
    return base64.b64encode(random.Random(seed).getrandbits(8 * length).to_bytes(length, "big"))


@pytest.mark.parametrize("ciphertext, padding", [(80, 0), (82, 1), (81, 2), (17, 0), (4112, 0)],
                         ids=["no '='", "one '='", "two '='", "a plaintext of one byte", "a plaintext of 4,096 bytes"])
def test_a_suite_2_challenge_is_written_byte_for_byte(agent, monkeypatch, tmp_path, ciphertext, padding):
    stored = line(ciphertext, seed=ciphertext)
    assert len(stored) - len(stored.rstrip(b"=")) == padding and b"+" in stored and b"/" in stored
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert results == []
    assert written_challenge(events) == stored


@pytest.mark.parametrize("why, stored", [
    ("form", b"AAAA"), ("form", b""), ("form", random_text(1776, 7)), ("suite", line(suite="005100020001")),
    ("kind", line(kind=2)), ("orderId", line(order=ORDER)), ("lengths", line(16)),
    ("point", line(point=b"\x04" + bytes(96)))],
    ids=["AAAA", "the empty text", "bytes of no envelope", "another suite", "a payload's kind", "the order's own id",
         "a ciphertext of its tag alone", "no point of the curve"])
def test_a_line_that_is_no_envelope_of_a_suite_2_challenge_closes_the_order_before_anything_else_is_fetched(
        agent, monkeypatch, tmp_path, why, stored):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert_refused_before_anything_else(base, events, results, NO_ENVELOPE.format(why), utils.unixfs_cid(stored))


@pytest.mark.parametrize("length, padding", [(49152, b""), (49151, b"="), (49150, b"==")],
                         ids=["no '='", "one '='", "two '='"])
def test_a_line_of_65536_bytes_is_judged_as_an_envelope_and_a_longer_one_by_its_length(agent, monkeypatch, tmp_path,
                                                                                       length, padding):
    """An envelope of a challenge is at most 5,808 bytes."""
    longest = base64.b64encode(envelope(length - 1696))
    assert len(longest) == utils.CHALLENGE_MAX_BYTES == 65536
    assert longest.endswith(padding) and not longest[:len(longest) - len(padding)].endswith(b"=")
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, longest)
    run(node)
    assert_refused_before_anything_else(base, events, results, NO_ENVELOPE.format("lengths"),
                                        utils.unixfs_cid(longest))
    other = tmp_path / "other"
    other.mkdir()
    node, base, events, results = order_node(agent, monkeypatch, other, longest + b"AAAA")
    run(node)
    assert_refused_before_anything_else(base, events, results, LONGER, utils.unixfs_cid(longest + b"AAAA"))


@pytest.mark.parametrize("case", CLAUSE1["cid_cases"], ids=[case["name"] for case in CLAUSE1["cid_cases"]])
def test_a_challenge_named_by_a_cid_its_network_does_not_take_is_refused_for_it(
        agent, monkeypatch, tmp_path, case):
    """The table's cid_cases on a PoX 2.0 network: a CID in canonical text
    the network does not take, or of other bytes, is refused after the
    challenge's fetch, before anything else of the order is fetched; a text
    that is no CID in canonical text is refused with the request's strings,
    before anything is fetched; of one named by its raw CIDv1 the envelope
    decides."""
    stored = case["stored"].encode()
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored, named=case["cid"])
    run(node)
    refusal = case["refusal_pox20"]
    assert refusal.endswith("(form)") == (case["cid"] == utils.unixfs_cid(stored))
    if refusal.endswith("is not a CID in canonical text"):
        assert results == [(ORDER, REFUSED + refusal)]
        assert events == []
    else:
        assert_refused_before_anything_else(base, events, results, REFUSED + refusal, case["cid"])


@pytest.mark.parametrize("ciphertext", [17, 18, 19, 1730, 4110, 4111, 4112])
def test_every_challenge_a_runner_stores_is_named_by_the_cid_of_its_add_and_written(
        agent, monkeypatch, tmp_path, ciphertext):
    """The runners of both lines (ethernity-cloud-runner-js ipfs.js and
    ethernity-cloud-runner-py ipfs.py, main and pox-1.0) store a challenge,
    the base64 text of the sealed client challenge, with Kubo's add
    --cid-version=1 --raw-leaves and the chunker size-262144, and name it by
    the CID that add answers, or, through the intake, by unixfsCid /
    unixfs_cid of the bytes, the computation utils.unixfs_cid holds: for at
    most 262,144 bytes the raw CIDv1. A challenge of 1 to 4,096 bytes of
    plaintext is a line of 2,284 to 7,744 characters, one block: every such
    line is written."""
    stored = line(ciphertext, seed=ciphertext)
    assert 2284 <= len(stored) <= 7744
    named = utils.unixfs_cid(stored)
    assert len(stored) <= utils.CHALLENGE_MAX_BYTES <= utils.BLOCK_SIZE
    assert named.startswith("bafkrei") and len(named) == 59
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored, named=named)
    run(node)
    assert results == [] and written_challenge(events) == stored


@pytest.mark.parametrize("stored", [random_text(49152, 8) + b"A", b"\n" * 65537, b"#" * 65540],
                         ids=["65537 bytes", "65537 line feeds", "65540 bytes of '#'"])
def test_a_challenge_longer_than_65536_bytes_that_is_no_standard_base64_is_refused_as_longer(
        agent, monkeypatch, tmp_path, stored):
    """The bound is judged before the form, as parse_stored judges them."""
    assert len(stored) > utils.CHALLENGE_MAX_BYTES and not utils.standard_base64(stored)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert_refused_before_anything_else(base, events, results, LONGER, utils.unixfs_cid(stored))


def test_the_challenge_file_is_read_as_bytes_up_to_one_byte_past_the_bound(agent, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    path = tmp_path / "challenge"
    path.write_bytes(b"A\r\n" * 100_000)
    assert node.read_file(str(path)) == (b"A\r\n" * 100_000)[:65537]


NOT_READ = REFUSED + "its challenge (metadata1 field 4) is not read"
NOT_A_FILE = REFUSED + "its challenge (metadata1 field 4) is not a file"
# The line the run ends with where a fetch reached the order's deadline.
DEADLINE_PASSED = (f"Order {ORDER}: Task execution failed, the enclave environment did not start within the order's "
                   f"start time-out of {START_TIMEOUT} s from its approval")


def with_challenge_entry(node, base, make):
    """`node`'s fetches write the order's files, then `make(path)` puts what
    stands at the challenge's name in place of its file."""
    fetch_file = node.storage.fetch_file

    def fetch(cid, deadline, limit, dial=None):
        fetch_file(cid, deadline, limit, dial)
        if cid == CHALLENGE:
            (base / CHALLENGE).unlink()
            make(base / CHALLENGE)

    node.storage.fetch_file = fetch


def symlink_or_skip(link, target):
    """A symbolic link `link` to `target`; the test is skipped where the
    platform refuses to make one."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"the platform refuses to make a symbolic link ({getattr(e, 'strerror', None) or e})")


def recorded_opens(monkeypatch):
    """The paths open() and os.open() are given from here on, normalized."""
    opened = []
    real_open, real_os_open = builtins.open, os.open

    def recording_open(file, *args, **kwargs):
        opened.append(os.path.normpath(str(file)))
        return real_open(file, *args, **kwargs)

    def recording_os_open(path, flags, *args, **kwargs):
        opened.append(os.path.normpath(str(path)))
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording_open)
    monkeypatch.setattr(os, "open", recording_os_open)
    return opened


def test_the_challenges_read_answers_none_for_a_directory_or_no_entry_at_the_name(agent, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    (tmp_path / "directory").mkdir()
    assert node.read_file(str(tmp_path / "directory")) is None
    assert node.read_file(str(tmp_path / "absent")) is None
    assert utils.order_challenge(None, CHALLENGE) == (None, "its challenge (metadata1 field 4) is not a file")
    assert utils.order_challenge(None, CHALLENGE, PermissionError(13, "denied")) == (
        None, "its challenge (metadata1 field 4) is not read")
    assert utils.order_challenge(VALID, CHALLENGE, PermissionError(13, "denied")) == (
        None, "its challenge (metadata1 field 4) is not read")


def test_a_directory_at_the_challenges_name_closes_the_order_on_its_first_run(agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    with_challenge_entry(node, base, Path.mkdir)
    run(node)
    assert_refused_before_anything_else(base, events, results, NOT_A_FILE)


def test_a_challenge_file_whose_read_raises_closes_the_order_as_a_refused_challenge_does(agent, monkeypatch, tmp_path):
    """The challenge is a regular file whose open raises PermissionError."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    real_os_open = os.open

    def refusing_open(path, flags, *args, **kwargs):
        if os.path.normpath(str(path)) == os.path.normpath(str(base / CHALLENGE)):
            raise PermissionError(13, "Permission denied", str(path))
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", refusing_open)
    run(node)
    assert_refused_before_anything_else(base, events, results, NOT_READ)


def test_a_link_at_the_challenges_name_closes_the_order_and_its_target_is_not_opened(agent, monkeypatch, tmp_path):
    """The link's target holds a challenge of clause 1."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    target = tmp_path / "outside" / "challenge"
    target.parent.mkdir()
    target.write_bytes(VALID)
    symlink_or_skip(tmp_path / "probe", target)
    with_challenge_entry(node, base, lambda path: os.symlink(target, path))
    opened = recorded_opens(monkeypatch)
    run(node)
    assert results == [(ORDER, NOT_A_FILE)]
    assert events == [("fetch_file", CHALLENGE)]
    assert os.path.normpath(str(base / CHALLENGE)) not in opened and os.path.normpath(str(target)) not in opened
    assert target.read_bytes() == VALID
    assert os.path.islink(base / CHALLENGE)


ENV_KEYS = ("ETNY_CLIENT_CHALLENGE", "ETNY_ORDER_ID", "ETNY_NODE_ADDRESS", "ETNY_PROBE_FIRST",
            "ETNY_RUN_INTEGRATION_TEST")


@pytest.mark.parametrize("refused", list(utils.ENV_VALUE_REFUSED),
                         ids=[f"U+{ord(character):04X}" for character in utils.ENV_VALUE_REFUSED])
@pytest.mark.parametrize("key", ENV_KEYS)
def test_a_value_with_a_line_end_or_a_nul_handed_to_the_env_writer_raises_and_writes_nothing(
        agent, tmp_path, key, refused):
    node = object.__new__(agent.EtnyPoXNode)
    env = dict(utils.order_env(ORDER, CHALLENGE_TEXT, NODE_ADDRESS, True), ETNY_RUN_INTEGRATION_TEST=1)
    assert sorted(env) == sorted(ENV_KEYS)
    env[key] = f"{env[key]}{refused}tail"
    with pytest.raises(ValueError, match=key):
        node.generate_enclave_env_file(str(tmp_path / ".env"), env)
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("refused", ["\n", "\r", "\0", "\N{LINE SEPARATOR}"],
                         ids=["a line feed", "a carriage return", "a NUL", "U+2028"])
def test_an_orders_env_value_with_a_line_end_raises_before_the_object_store_is_asked_anything(
        agent, monkeypatch, tmp_path, refused):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    node._EtnyPoXNode__address = f"{NODE_ADDRESS}{refused}ETNY_MODE=x"
    with pytest.raises(ValueError):
        run(node)
    assert [event[0] for event in events] == ["fetch_file"] * 3 + ["object store up", "environment removed"]
    assert not (base / "orders" / str(ORDER) / f"etny-order-{ORDER}" / ".env").exists()


def test_the_integration_tests_folder_compose_and_env_are_under_the_base_path_whatever_the_working_directory(
        agent, monkeypatch, tmp_path):
    elsewhere = tmp_path / "repo" / "node" / "polygon_amoy"
    elsewhere.mkdir(parents=True)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID, cwd=elsewhere)
    assert node.build_prerequisites_integration_test("etny-bucket-integration", "integration_test",
                                                     compose_form.compose_values(COMPOSE_TEXT.encode())[0],
                                                     time.monotonic() + 60) is None
    folder = os.path.join(str(base), "orders", "integration_test")
    env = f"{os.path.join(folder, 'etny-order-integration_test')}/.env"
    assert node.order_folder == os.path.join(folder, "etny-order-integration_test")
    assert node.order_docker_compose_file == os.path.join(folder, "docker-compose.yml")
    assert [event[:4] for event in events] == [("delete_bucket", "etny-bucket-integration"),
                                               ("create_bucket", "etny-bucket-integration"),
                                               ("upload_file", "etny-bucket-integration", ".env", f"{env}")]
    assert Path(env).read_bytes() == events[-1][4]
    assert b"ETNY_RUN_INTEGRATION_TEST=1\n" in events[-1][4]
    assert os.listdir(elsewhere) == [] and Path(folder, "docker-compose.yml").read_bytes() == WRITTEN_COMPOSE.encode()


def test_the_integration_tests_env_with_a_line_end_raises_before_the_object_store_is_asked_anything(
        agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    node._EtnyPoXNode__address = f"{NODE_ADDRESS}\nETNY_MODE=x"
    with pytest.raises(Exception, match="ETNY_NODE_ADDRESS"):
        node.build_prerequisites_integration_test("etny-bucket-integration", "integration_test",
                                                  compose_form.compose_values(COMPOSE_TEXT.encode())[0],
                                                  time.monotonic() + 60)
    assert events == []


@pytest.mark.parametrize("refused, field, fetches", [
    (CHALLENGE, "challenge (metadata1 field 4)", 1), (CODE, "code (metadata2 field 1)", 2),
    (INPUT, "input (metadata3 field 1)", 3)],
    ids=["the challenge", "the code", "the input"])
def test_an_order_whose_content_the_node_refuses_is_closed_with_the_refusal_and_nothing_after_it_is_fetched(
        agent, monkeypatch, tmp_path, refused, field, fetches):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(), refused=refused)
    run(node)
    assert results == [(ORDER, REFUSED + f"its {field} names content the node refuses")]
    assert [event[0] for event in events] == ["fetch_file"] * fetches
    assert not (base / "orders").exists()


@pytest.mark.parametrize("refusal, text", [
    (utils.BoundReached(CODE, "its code (metadata2 field 1) holds more than 104857600 bytes"),
     REFUSED + "its code (metadata2 field 1) holds more than 104857600 bytes"),
    (utils.OtherBytes(CODE, "Kubo's copy gives another CID"),
     REFUSED + "no bytes of its code (metadata2 field 1) give its CID")],
    ids=["a bound reached", "Kubo's copy of other bytes"])
def test_a_bound_reached_and_kubos_copy_of_other_bytes_close_the_order(agent, monkeypatch, tmp_path, refusal,
                                                                      text):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    fetch_file = node.storage.fetch_file

    def refusing(cid, deadline, limit, dial=None):
        if cid == CODE:
            events.append(("fetch_file", cid))
            raise refusal
        fetch_file(cid, deadline, limit, dial)

    node.storage.fetch_file = refusing
    run(node)
    assert results == [(ORDER, text)]
    assert [event for event in events] == [("fetch_file", CHALLENGE), ("fetch_file", CODE)]


@pytest.mark.parametrize("shared, field, fetches", [
    ("code", "code (metadata2 field 1)", 2), ("input", "input (metadata3 field 1)", 3)],
    ids=["the code", "the input"])
def test_a_refusal_names_the_field_whose_fetch_was_refused_where_the_tree_names_the_same_cid(
        agent, monkeypatch, tmp_path, shared, field, fetches):
    """The field names the tree's CID too, whose held directory stands at
    its name: the fetch of the field, a file, is refused."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    fields = {"code": CODE, "input": INPUT}
    fields[shared] = TREE
    metadata = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:cert", f"v3:{fields['code']}",
                f"v3:{fields['input']}", "0x" + "00" * 20)
    monkeypatch.setattr(Chain, "metadata", lambda self, request: metadata)
    fetch_file = node.storage.fetch_file

    def refusing(cid, deadline, limit, dial=None):
        if cid == TREE:
            events.append(("fetch_file", cid))
            raise utils.ArchiveRefused(TREE, f"{TREE} is a directory, and a file is asked")
        fetch_file(cid, deadline, limit, dial)

    node.storage.fetch_file = refusing
    run(node)
    assert results == [(ORDER, REFUSED + f"its {field} names content the node refuses")]
    assert [event[0] for event in events] == ["fetch_file"] * fetches


def test_a_fetch_the_orders_deadline_ends_closes_the_order_as_one_whose_environment_did_not_start(
        agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(), ended=True)
    run(node)
    assert results == [(ORDER, DEADLINE_PASSED)]
    assert events == [("fetch_file", CHALLENGE)]


def test_the_code_and_the_input_each_have_file_max_bytes_of_the_set_in_force_at_the_approval(
        agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    asked = []

    def params(t):
        asked.append(t)
        return SimpleNamespace(fileMaxBytes=62_914_560)

    node._EtnyPoXNode__matching = SimpleNamespace(params=params)
    run(node)
    bounds = {cid: limit for cid, deadline, limit in node.storage.fetch_bounds}
    assert len(asked) == 1 and abs(asked[0] - (time.time() - APPROVED_AGO)) <= 2
    assert bounds[CODE] is not bounds[INPUT]
    assert (bounds[CODE].bound, bounds[INPUT].bound) == (62_914_560, 62_914_560)
    assert bounds[CHALLENGE].bound == utils.CHALLENGE_MAX_BYTES + 1
    assert bounds[CODE].refusal == "its code (metadata2 field 1) holds more than 62914560 bytes"
