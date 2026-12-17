"""An order run from process_order to the start of its environment, with
canonical strings and stand-ins for the fetches (Storage.download_many),
the object store and docker. The challenge is fetched first; its stored
bytes are the value of ETNY_CLIENT_CHALLENGE, byte for byte, on one line of
the order's .env where they hold clause 1 of the validators' form of a
stored challenge and the request names them by their raw CIDv1, or on a
network that is not PoX 2.0 by their CIDv0 of one chunk
(utils.order_challenge), and any other bytes, or a CID of another form,
close the order with a refusal before anything else of it is fetched and
before the object store or docker is asked anything for it. The cases of
the CID are the table's cid_cases. The challenge is read only
where os.lstat reads a regular file at its name, and no link is followed;
any other entry, or none, closes the order with "is not a file", the run
that fetches nothing among them, which also removes an entry of the order's
files that is no regular file or directory as itself; a challenge file
whose read raises closes it with "is not read". The cases of clause 1 of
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
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import compose_form
import utils
from models import OrderStatus, RequestStatus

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
# The compose the agent writes for COMPOSE_TEXT on a node of 8 CPUs.
WRITTEN_COMPOSE = compose_form.compose_file_text(compose_form.compose_values(COMPOSE_TEXT.encode())[0], 16)
CODE_BYTES, INPUT_BYTES = b"the sealed code", b"the sealed input"
COMPOSE, CODE, INPUT = (utils.unixfs_cid(content) for content in (COMPOSE_TEXT.encode(), CODE_BYTES, INPUT_BYTES))
# A stored challenge of clause 1 and the CID a runner names it by: its raw
# CIDv1, as the runners' add (and utils.unixfs_cid) names bytes of at most
# one block.
CHALLENGE_TEXT = "eyJjaXBoZXJ0ZXh0IjoiYWIifQ=="
CHALLENGE = utils.unixfs_cid(CHALLENGE_TEXT.encode())
METADATA = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:cert", f"v3:{CODE}", f"v3:{INPUT}",
            "0x" + "00" * 20)
NOT_BASE64 = "[Warn] Order refused by the node: its challenge (metadata1 field 4) is not standard base64"
LONGER = "[Warn] Order refused by the node: its challenge (metadata1 field 4) is longer than 65536 bytes"


class EnvironmentStarted(BaseException):
    """Raised by the stand-in of __start_enclave_environment: the run reached
    the start of its environment."""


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
    metadata is METADATA and duration one hour."""

    def caller(self, **kwargs):
        return self

    def _getOrder(self, order_id):
        assert order_id == ORDER
        return (CLIENT, NODE_ADDRESS, DO_REQUEST, 7, OrderStatus.PROCESSING)

    def _getDORequestMetadata(self, request):
        assert request == DO_REQUEST
        return METADATA

    def _getDORequest(self, request):
        return (CLIENT, 1, 1, 1, 1, 1, 3, RequestStatus.BOOKED)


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


def order_node(agent, monkeypatch, tmp_path, challenge, cwd=None, moved_to=None, refused=None, failed=False,
               contents=None, named=None):
    """(node, base, events, results): an EtnyPoXNode whose base path is
    tmp_path/repo/node/bloxberg_testnet, whose request names its challenge
    (metadata1 field 4 of the metadata Chain answers) `named`, the raw CIDv1
    of the bytes `challenge` by default (utils.unixfs_cid), whose fetches
    write the order's files there (the tree a directory with the registry
    layout, the challenge the bytes `challenge` under the CID the request
    names), raise the refusal of the CID `refused` when they come to it, and
    end False when `failed`, whose object store, docker commands, started
    row, ledger, handover, started row's confirmation, environment's start
    and DP request cache append to `events` in order, and whose results
    append to `results`; the working directory `cwd`, the base path by
    default, and `moved_to`, where given, from each docker command on, as
    another network's handle moves it."""
    base = tmp_path / "repo" / "node" / "bloxberg_testnet"
    base.mkdir(parents=True)
    (tmp_path / "caches").mkdir()
    events, results = [], []
    # (CIDs, deadline, limit) of each fetch, as the order gave them.
    fetch_bounds = []
    named = utils.unixfs_cid(challenge) if named is None else named
    contents = {COMPOSE: COMPOSE_TEXT.encode(), named: challenge, CODE: CODE_BYTES, INPUT: INPUT_BYTES,
                **(contents or {})}
    request = Chain._getDORequestMetadata

    def naming(chain, request_id):
        owner, image, *others = request(chain, request_id)
        fields = image.split(":")
        fields[4] = named
        return (owner, ":".join(fields), *others)

    monkeypatch.setattr(Chain, "_getDORequestMetadata", naming)

    def download_many(hashes, kind, attempts, delay, artefacts=False, deadline=None, limit=None):
        events.append(("download_many", tuple(hashes), kind, artefacts))
        fetch_bounds.append((tuple(hashes), deadline, limit))
        if refused in hashes:
            raise utils.ArchiveRefused(refused, f"the member '{refused}/a' is no regular file or directory")
        if failed:
            return False
        for cid in hashes:
            if cid == TREE:
                (base / cid / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
            else:
                (base / cid).write_bytes(contents[cid])
        return True

    def start(tree, compose, deadline, trustedzones=()):
        assert deadline - time.monotonic() > agent.ORDER_START_SECONDS - 60
        events.append(("start", tree, tuple(trustedzones), node.order_docker_compose_file, os.getcwd()))
        raise EnvironmentStarted

    def object_store_up(logger, timeout):
        assert 0 < timeout <= agent.OBJECT_STORE_UP_SECONDS
        events.append(("object store up",))
        if moved_to is not None:
            os.chdir(moved_to)

    monkeypatch.setattr(agent, "object_store_up", object_store_up)
    monkeypatch.setattr(agent, "remove_enclave_environment",
                        lambda logger, names=(), deadline=None: events.append(("environment removed", tuple(names))))
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("order-run")
    node.cache_config = SimpleNamespace(base_path=base,
                                        process_orders_cache_filepath=tmp_path / "caches" / "process_order_data.json")
    node.process_order_data = {}
    node._EtnyPoXNode__etny = Chain()
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", rpc_delay=0, block_time=5,
                                                        chain_id=8995, contract_address="0x" + "aa" * 20,
                                                        rpc_url="https://rpc.example")
    node._EtnyPoXNode__address = NODE_ADDRESS
    node._EtnyPoXNode__number_of_cpus = 8
    node._EtnyPoXNode__pox_is_20 = True
    node._EtnyPoXNode__trustedzones = {TRUSTEDZONE: "dcap"}
    node._EtnyPoXNode__integration_images = [TRUSTEDZONE]
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__send_order_started = lambda order_id: events.append(("started", order_id))
    node._EtnyPoXNode__advertised_record = lambda: None
    node._EtnyPoXNode__order_placed_at_on_chain = lambda order_id: int(time.time())
    node._EtnyPoXNode__open_order_ledger = lambda order_id, order_end, deadline: events.append(("ledger", order_id))
    node._EtnyPoXNode__begin_order_handover = lambda order_id, deadline: events.append(("handover", order_id))
    node._EtnyPoXNode__confirm_order_started = lambda: events.append(("confirmed",))
    node._EtnyPoXNode__start_enclave_environment = start
    node.add_result_to_order = lambda order_id, result, **kwargs: results.append((order_id, result)) or True
    node.calculate_reward = lambda: None
    node.dpreq_cache = SimpleNamespace(add=lambda request: events.append(("dpreq_cache", request)))
    node.storage = SimpleNamespace(download_many=download_many, fetch_bounds=fetch_bounds)
    node.swift_stream_service = Store(events)
    monkeypatch.chdir(cwd or base)
    return node, base, events, results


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
    expected_env = (f"ETNY_CHAIN_ID=8995\nETNY_SMART_CONTRACT_ADDRESS={'0x' + 'aa' * 20}\n"
                    f"ETNY_WEB3_PROVIDER=https://rpc.example\nETNY_CLIENT_CHALLENGE={CHALLENGE_TEXT}\n"
                    f"ETNY_ORDER_ID={ORDER}\nETNY_NODE_ADDRESS={NODE_ADDRESS}\n").encode()
    assert events == [
        ("started", ORDER),
        ("download_many", (CHALLENGE,), utils.FILE_KIND, True),
        ("download_many", (COMPOSE,), utils.FILE_KIND, False),
        ("download_many", (TREE,), utils.DIRECTORY_KIND, False),
        ("download_many", (CODE, INPUT), utils.FILE_KIND, True),
        ("object store up",),
        ("environment removed", agent.ENVIRONMENT_CONTAINER_NAMES),
        ("delete_bucket", bucket),
        ("delete_bucket", "etny-bucket-integration"),
        ("create_bucket", bucket),
        ("upload_file", bucket, "payload.etny", f"{base}/{CODE}", CODE_BYTES),
        ("upload_file", bucket, "input.txt", f"{base}/{INPUT}", INPUT_BYTES),
        ("upload_file", bucket, ".env", env, expected_env),
        ("ledger", ORDER),
        ("handover", ORDER),
        ("start", TREE, (TRUSTEDZONE,), os.path.join(folder, "docker-compose.yml"), str(base)),
        ("confirmed",),
    ]
    assert utils.extracted_image_trees(str(base)) == [TREE]
    assert (Path(folder) / "docker-compose.yml").read_bytes() == WRITTEN_COMPOSE.encode()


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
def test_an_order_whose_compose_is_outside_the_form_is_refused_before_its_tree_and_its_files_are_fetched(
        agent, monkeypatch, tmp_path, text, rule):
    compose = utils.unixfs_cid(text.encode())
    metadata = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{compose}:{CHALLENGE}:cert", f"v3:{CODE}", f"v3:{INPUT}",
                "0x" + "00" * 20)
    monkeypatch.setattr(Chain, "_getDORequestMetadata", lambda self, request: metadata)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(),
                                             contents={compose: text.encode()})
    run(node)
    assert results == [(ORDER, "[Warn] Order refused by the node: its compose (metadata1 field 3) is not in the "
                               f"form ({compose_form.RULES[rule]})")]
    assert events == [("started", ORDER), ("download_many", (CHALLENGE,), utils.FILE_KIND, True),
                      ("download_many", (compose,), utils.FILE_KIND, False)]
    assert not (base / "orders").exists() and not (base / TREE).exists()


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
    assert sorted(os.listdir(folder)) == ["docker-compose.yml", f"etny-order-{ORDER}"]
    assert os.listdir(node.order_folder) == [".env"]
    assert events[-2] == ("start", TREE, (TRUSTEDZONE,), os.path.join(folder, "docker-compose.yml"), str(elsewhere))
    node._EtnyPoXNode__record_order_started(ORDER, f"v1:{ORDER}:100")
    utils.record_order_placement(node.orders_dir(), ORDER, 1_700_000_000)
    assert sorted(os.listdir(folder)) == ["docker-compose.yml", f"etny-order-{ORDER}", "placed_at", "started_row"]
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
    assert nodes[1].cache_config.process_orders_cache_filepath.is_absolute()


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
    """The order is closed with `refusal` after its started row and the
    fetch of its challenge alone, the CID `named`: nothing else of it is
    fetched, nothing is uploaded, no bucket is touched, no docker command
    runs and no enclave environment is started."""
    assert results == [(ORDER, refusal)]
    assert events == [("started", ORDER), ("download_many", (named,), utils.FILE_KIND, True)]
    assert not (base / "orders").exists()


def stored_text(case):
    """The stored text of a case of the validators' table, as bytes: its
    'stored', and its 'stored_tail' text repeated where it has one."""
    tail = case.get("stored_tail")
    return (case["stored"] + (tail["text"] * tail["times"] if tail else "")).encode("utf-8")


# The agent's refusal for each refusal of clause 1 the validators' table names.
CLAUSE1_REFUSALS = {"challenge is not base64": NOT_BASE64, "challenge is longer than 65536 bytes": LONGER}


@pytest.mark.parametrize("case", CLAUSE1["cases"], ids=[case["name"] for case in CLAUSE1["cases"]])
def test_each_case_of_clause_1_of_the_validators_table_is_written_byte_for_byte_or_refused(
        agent, monkeypatch, tmp_path, case):
    stored = stored_text(case)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    if case["answer"] == "written":
        assert case["refusal"] is None
        assert results == []
        assert written_challenge(events) == stored
        assert events[-2][0] == "start"
    else:
        assert case["answer"] == "refused"
        assert_refused_before_anything_else(base, events, results, CLAUSE1_REFUSALS[case["refusal"]],
                                            utils.unixfs_cid(stored))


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


# A stored text of clause 1, 28 bytes of standard base64; each case below
# changes it in place, so that its length stays a multiple of 4 and the
# change alone is what the rule refuses.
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


def genuine_shaped(length, seed):
    """Standard base64 of `length` random bytes: no '=' at its end where
    `length` is a multiple of 3, one where it leaves 2, two where it leaves
    1."""
    return base64.b64encode(random.Random(seed).getrandbits(8 * length).to_bytes(length, "big"))


@pytest.mark.parametrize("stored", [genuine_shaped(441, 1), genuine_shaped(452, 2), genuine_shaped(451, 3),
                                    genuine_shaped(3, 4), genuine_shaped(2, 5), genuine_shaped(1, 6),
                                    b"+/+/" * 150, b""],
                         ids=["no '='", "one '='", "two '='", "4 bytes", "one '=' in 4 bytes", "two '=' in 4 bytes",
                              "+ and /", "the empty text"])
def test_a_challenge_of_the_genuine_vectors_shape_is_written_byte_for_byte(agent, monkeypatch, tmp_path, stored):
    """The validators' 64 genuine vectors are standard base64 of 468 to 604
    bytes, 13 with no '=' at their end, 24 with one and 27 with two; the
    empty text holds clause 1 as well."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert results == []
    assert written_challenge(events) == stored


def test_a_challenge_of_at_most_65536_bytes_is_written_and_a_longer_one_refused(agent, monkeypatch, tmp_path):
    longest = genuine_shaped(65536 // 4 * 3, 7)
    assert len(longest) == utils.CHALLENGE_MAX_BYTES == 65536
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, longest)
    run(node)
    assert results == [] and written_challenge(events) == longest
    other = tmp_path / "other"
    other.mkdir()
    node, base, events, results = order_node(agent, monkeypatch, other, longest + b"AAAA")
    run(node)
    assert_refused_before_anything_else(base, events, results, LONGER, utils.unixfs_cid(longest + b"AAAA"))


@pytest.mark.parametrize("length, padding", [(49151, b"="), (49150, b"==")], ids=["one '='", "two '='"])
def test_a_challenge_of_65536_bytes_with_padding_is_written_byte_for_byte(agent, monkeypatch, tmp_path, length,
                                                                          padding):
    longest = genuine_shaped(length, 7)
    assert len(longest) == utils.CHALLENGE_MAX_BYTES and longest.endswith(padding)
    assert not longest[:len(longest) - len(padding)].endswith(b"=")
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, longest)
    run(node)
    assert results == [] and written_challenge(events) == longest


REFUSED = "[Warn] Order refused by the node: "


@pytest.mark.parametrize("pox_is_20, answer", [(True, "refusal_pox20"), (False, "refusal_pox10")],
                         ids=["PoX 2.0", "another network"])
@pytest.mark.parametrize("case", CLAUSE1["cid_cases"], ids=[case["name"] for case in CLAUSE1["cid_cases"]])
def test_a_challenge_is_written_only_where_the_request_names_it_by_a_cid_its_network_takes(
        agent, monkeypatch, tmp_path, case, pox_is_20, answer):
    """The table's cid_cases, on a PoX 2.0 network and on another: a CID in
    canonical text the network does not take, or of other bytes, is refused
    after the challenge's fetch, before anything else of the order is
    fetched; a text that is no CID in canonical text is refused with the
    request's strings, before anything is fetched."""
    stored = case["stored"].encode()
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored, named=case["cid"])
    node._EtnyPoXNode__pox_is_20 = pox_is_20
    run(node)
    refusal = case[answer]
    if refusal is None:
        assert case["cid"] in ([utils.unixfs_cid(stored)] if pox_is_20 else
                               [utils.unixfs_cid(stored), utils.dag_pb_file_cidv0(stored)])
        assert results == [] and written_challenge(events) == stored
        assert events[-2][0] == "start"
    elif refusal.endswith("is not a CID in canonical text"):
        assert results == [(ORDER, REFUSED + refusal)]
        assert events == [("started", ORDER)]
    else:
        assert_refused_before_anything_else(base, events, results, REFUSED + refusal, case["cid"])


@pytest.mark.parametrize("length", [1, 2, 3, 441, 451, 452, 604, 49150, 49151, 49152])
def test_every_challenge_a_runner_stores_is_named_by_the_cid_of_its_add_and_written(
        agent, monkeypatch, tmp_path, length):
    """The runners of both lines (ethernity-cloud-runner-js ipfs.js and
    ethernity-cloud-runner-py ipfs.py, main and pox-1.0) store a challenge,
    the base64 text of the sealed client challenge, with Kubo's add
    --cid-version=1 --raw-leaves and the chunker size-262144, and name it by
    the CID that add answers, or, through the intake, by unixfsCid /
    unixfs_cid of the bytes, the computation utils.unixfs_cid holds: for at
    most 262,144 bytes the raw CIDv1. A text of clause 1 is at most 65,536
    bytes, one block: every such text, base64 of 1 to 49,152 bytes, is
    written."""
    stored = genuine_shaped(length, length)
    named = utils.unixfs_cid(stored)
    assert len(stored) <= utils.CHALLENGE_MAX_BYTES <= utils.BLOCK_SIZE
    assert named.startswith("bafkrei") and len(named) == 59
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, stored, named=named)
    run(node)
    assert results == [] and written_challenge(events) == stored


@pytest.mark.parametrize("stored", [genuine_shaped(49152, 8) + b"A", b"\n" * 65537, b"#" * 65540],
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


def stored_order(monkeypatch, base, challenge, code=CODE_BYTES):
    """The order's files as earlier runs stored them under `base`: the
    challenge `challenge` named in the request by its CID, the compose, the
    input, and the code `code` under the CID of CODE_BYTES."""
    stored_challenge = utils.unixfs_cid(challenge)
    metadata = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{stored_challenge}:cert", f"v3:{CODE}", f"v3:{INPUT}",
                "0x" + "00" * 20)
    monkeypatch.setattr(Chain, "_getDORequestMetadata", lambda self, request: metadata)
    for cid, content in ((stored_challenge, challenge), (COMPOSE, COMPOSE_TEXT.encode()), (CODE, code),
                         (INPUT, INPUT_BYTES)):
        (base / cid).write_bytes(content)


def test_the_challenge_is_checked_where_the_eleventh_run_fetches_nothing(agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    stored_order(monkeypatch, base, VALID + b"\n")
    Path(node.cache_config.process_orders_cache_filepath).write_text(
        json.dumps({"order_id": ORDER, "process_order_retry_counter": 10}))
    run(node)
    assert results == [(ORDER, NOT_BASE64)]
    assert events == [("started", ORDER)]
    assert not (base / "orders").exists()


def test_the_eleventh_run_runs_the_files_it_stored_where_each_gives_its_cid(agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    stored_order(monkeypatch, base, VALID)
    (base / TREE / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
    eleventh_run(node)
    run(node)
    assert results == [] and events[-2][0] == "start"
    assert [event for event in events if event[0] == "download_many"] == []
    assert written_challenge(events) == VALID


def test_the_eleventh_run_runs_a_compose_named_by_the_cidv0_its_bytes_give(agent, monkeypatch, tmp_path):
    """The compose of one block named by its CIDv0, as Kubo's default add
    names it (utils.dag_pb_file_cidv0)."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    stored_order(monkeypatch, base, VALID)
    compose = utils.dag_pb_file_cidv0(COMPOSE_TEXT.encode())
    (base / compose).write_bytes(COMPOSE_TEXT.encode())
    metadata = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{compose}:{CHALLENGE}:cert", f"v3:{CODE}", f"v3:{INPUT}",
                "0x" + "00" * 20)
    monkeypatch.setattr(Chain, "_getDORequestMetadata", lambda self, request: metadata)
    (base / TREE / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
    eleventh_run(node)
    run(node)
    assert results == [] and events[-2][0] == "start"
    assert compose.startswith("Qm") and [event for event in events if event[0] == "download_many"] == []


@pytest.mark.parametrize("which", ["the code", "the input", "the challenge", "the compose"])
def test_the_eleventh_run_closes_an_order_whose_stored_file_does_not_give_its_cid(agent, monkeypatch, tmp_path,
                                                                                  which):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    stored_order(monkeypatch, base, VALID)
    name = {"the code": CODE, "the input": INPUT, "the challenge": utils.unixfs_cid(VALID),
            "the compose": COMPOSE}[which]
    (base / name).write_bytes((base / name).read_bytes() + b" changed")
    eleventh_run(node)
    run(node)
    assert results == [(ORDER, "Error: cannot download files from IPFS")]
    assert events == [("started", ORDER), ("dpreq_cache", 7)]
    assert not (base / "orders").exists()


NOT_READ = "[Warn] Order refused by the node: its challenge (metadata1 field 4) is not read"
NOT_A_FILE = "[Warn] Order refused by the node: its challenge (metadata1 field 4) is not a file"


def eleventh_run(node):
    """The order's run counter as ten runs leave it: the next run fetches
    nothing."""
    Path(node.cache_config.process_orders_cache_filepath).write_text(
        json.dumps({"order_id": ORDER, "process_order_retry_counter": 10}))


def runs(node):
    """The order's run counter."""
    return json.loads(Path(node.cache_config.process_orders_cache_filepath).read_text())["process_order_retry_counter"]


def with_challenge_entry(node, base, make):
    """`node`'s fetches write the order's files, then `make(path)` puts what
    stands at the challenge's name in place of its file."""
    download_many = node.storage.download_many

    def fetch(hashes, kind, attempts, delay, artefacts=False, **bounds):
        done = download_many(hashes, kind, attempts, delay, artefacts, **bounds)
        if CHALLENGE in hashes:
            (base / CHALLENGE).unlink()
            make(base / CHALLENGE)
        return done

    node.storage.download_many = fetch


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
    assert runs(node) == 1


@pytest.mark.parametrize("entry", ["no entry", "a directory"])
def test_no_regular_file_at_the_challenges_name_on_the_run_that_fetches_nothing_closes_the_order(
        agent, monkeypatch, tmp_path, entry):
    """The stored challenge is held to its CID first (utils.stored_as_cid):
    no regular file there closes the order as one whose files IPFS did not
    give."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    if entry == "a directory":
        (base / CHALLENGE).mkdir()
    eleventh_run(node)
    run(node)
    assert results == [(ORDER, "Error: cannot download files from IPFS")]
    assert events == [("started", ORDER), ("dpreq_cache", 7)]
    assert not (base / "orders").exists()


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


@pytest.mark.parametrize("which", ["first", "eleventh"])
def test_a_link_at_the_challenges_name_closes_the_order_and_its_target_is_not_opened(
        agent, monkeypatch, tmp_path, which):
    """The link's target holds a challenge of clause 1. On the run that
    fetches nothing the link is removed as itself before the read."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    target = tmp_path / "outside" / "challenge"
    target.parent.mkdir()
    target.write_bytes(VALID)
    symlink_or_skip(tmp_path / "probe", target)
    if which == "first":
        with_challenge_entry(node, base, lambda path: os.symlink(target, path))
    else:
        os.symlink(target, base / CHALLENGE)
        eleventh_run(node)
    opened = recorded_opens(monkeypatch)
    run(node)
    assert results == [(ORDER, NOT_A_FILE if which == "first" else "Error: cannot download files from IPFS")]
    assert events == [("started", ORDER)] + (
        [("download_many", (CHALLENGE,), utils.FILE_KIND, True)] if which == "first" else [("dpreq_cache", 7)])
    assert os.path.normpath(str(base / CHALLENGE)) not in opened and os.path.normpath(str(target)) not in opened
    assert target.read_bytes() == VALID
    assert os.path.islink(base / CHALLENGE) == (which == "first")


def test_the_run_that_fetches_nothing_removes_a_link_at_a_files_name_as_itself(agent, monkeypatch, tmp_path):
    """The code's name holds a link whose target holds the code's bytes; the
    run fetches nothing: the link is removed as itself, and the code, held
    to its CID, is then no regular file, so the order closes as one whose
    files IPFS did not give, with nothing read through the link."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    stored_order(monkeypatch, base, VALID)
    target = tmp_path / "outside" / "code"
    target.parent.mkdir()
    target.write_bytes(CODE_BYTES)
    (base / CODE).unlink()
    symlink_or_skip(base / CODE, target)
    (base / TREE).mkdir()
    eleventh_run(node)
    run(node)
    assert results == [(ORDER, "Error: cannot download files from IPFS")]
    assert not os.path.lexists(base / CODE)
    assert target.read_bytes() == CODE_BYTES
    assert [event for event in events if event[0] in ("download_many", "upload_file")] == []


ENV_KEYS = ("ETNY_CHAIN_ID", "ETNY_SMART_CONTRACT_ADDRESS", "ETNY_WEB3_PROVIDER", "ETNY_CLIENT_CHALLENGE",
            "ETNY_ORDER_ID", "ETNY_NODE_ADDRESS", "ETNY_PROBE_FIRST", "ETNY_RUN_INTEGRATION_TEST")


@pytest.mark.parametrize("refused", list(utils.ENV_VALUE_REFUSED),
                         ids=[f"U+{ord(character):04X}" for character in utils.ENV_VALUE_REFUSED])
@pytest.mark.parametrize("key", ENV_KEYS)
def test_a_value_with_a_line_end_or_a_nul_handed_to_the_env_writer_raises_and_writes_nothing(
        agent, tmp_path, key, refused):
    node = object.__new__(agent.EtnyPoXNode)
    env = dict(utils.order_env(SimpleNamespace(chain_id=8995, contract_address="0x" + "aa" * 20,
                                               rpc_url="https://rpc.example"), ORDER, CHALLENGE_TEXT, NODE_ADDRESS,
                               True), ETNY_RUN_INTEGRATION_TEST=1)
    env[key] = f"{env[key]}{refused}tail"
    with pytest.raises(ValueError, match=key):
        node.generate_enclave_env_file(str(tmp_path / ".env"), env)
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("refused", ["\n", "\r", "\0", "\N{LINE SEPARATOR}"],
                         ids=["a line feed", "a carriage return", "a NUL", "U+2028"])
@pytest.mark.parametrize("field", ["chain_id", "contract_address", "rpc_url", "address"])
def test_an_orders_env_value_with_a_line_end_raises_before_the_object_store_is_asked_anything(
        agent, monkeypatch, tmp_path, field, refused):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, VALID)
    if field == "address":
        node._EtnyPoXNode__address = f"{NODE_ADDRESS}{refused}ETNY_MODE=x"
    else:
        config = node._EtnyPoXNode__network_config
        setattr(config, field, f"{getattr(config, field)}{refused}ETNY_MODE=x")
    with pytest.raises(ValueError):
        run(node)
    assert [event[0] for event in events] == (["started"] + ["download_many"] * 4
                                              + ["object store up", "environment removed"])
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
    node._EtnyPoXNode__network_config.rpc_url = "https://rpc.example\nETNY_MODE=x"
    with pytest.raises(Exception, match="ETNY_WEB3_PROVIDER"):
        node.build_prerequisites_integration_test("etny-bucket-integration", "integration_test",
                                                  compose_form.compose_values(COMPOSE_TEXT.encode())[0],
                                                  time.monotonic() + 60)
    assert events == []


@pytest.mark.parametrize("refused, field, fetches", [
    (CHALLENGE, "challenge (metadata1 field 4)", 1), (COMPOSE, "compose (metadata1 field 3)", 2),
    (TREE, "image tree (metadata1 field 1)", 3), (CODE, "code (metadata2 field 1)", 4),
    (INPUT, "input (metadata3 field 1)", 4)],
    ids=["the challenge", "the compose", "the tree", "the code", "the input"])
def test_an_order_whose_content_the_node_refuses_is_closed_with_the_refusal_and_nothing_after_it_is_fetched(
        agent, monkeypatch, tmp_path, refused, field, fetches):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(), refused=refused)
    run(node)
    assert results == [(ORDER, f"[Warn] Order refused by the node: its {field} names content the node refuses")]
    assert [event[0] for event in events] == ["started"] + ["download_many"] * fetches
    assert not (base / "orders").exists()
    assert utils.extracted_image_trees(str(base)) == ([] if refused in (CHALLENGE, COMPOSE, TREE) else [TREE])


@pytest.mark.parametrize("shared, field, fetches", [
    ("compose", "compose (metadata1 field 3)", 2), ("code", "code (metadata2 field 1)", 4),
    ("input", "input (metadata3 field 1)", 4)],
    ids=["the compose", "the code", "the input"])
def test_a_refusal_names_the_field_whose_fetch_was_refused_where_an_earlier_field_names_the_same_cid(
        agent, monkeypatch, tmp_path, shared, field, fetches):
    """The field names the tree's CID too: the tree is fetched as a
    directory, and the fetch of the field, a file, is refused."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    fields = {"compose": COMPOSE, "code": CODE, "input": INPUT}
    fields[shared] = TREE
    metadata = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{fields['compose']}:{CHALLENGE}:cert", f"v3:{fields['code']}",
                f"v3:{fields['input']}", "0x" + "00" * 20)
    monkeypatch.setattr(Chain, "_getDORequestMetadata", lambda self, request: metadata)
    download_many = node.storage.download_many

    def refusing(hashes, kind, attempts, delay, artefacts=False, **bounds):
        if kind == utils.FILE_KIND and TREE in hashes:
            events.append(("download_many", tuple(hashes), kind, artefacts))
            raise utils.ArchiveRefused(TREE, f"{TREE} is a directory, and a file is asked")
        return download_many(hashes, kind, attempts, delay, artefacts, **bounds)

    node.storage.download_many = refusing
    run(node)
    assert results == [(ORDER, f"[Warn] Order refused by the node: its {field} names content the node refuses")]
    assert [event[0] for event in events] == ["started"] + ["download_many"] * fetches


def test_an_order_whose_fetch_fails_is_closed_as_an_order_ipfs_did_not_serve(agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode(), failed=True)
    run(node)
    assert results == [(ORDER, "Error: cannot download files from IPFS")]
    assert events == [("started", ORDER), ("download_many", (CHALLENGE,), utils.FILE_KIND, True),
                      ("dpreq_cache", 7)]
