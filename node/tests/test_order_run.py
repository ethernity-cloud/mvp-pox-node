"""An order run from process_order to the start of its environment, with
stand-ins for the fetches (Storage.download_many), the object store,
docker and the chain. The challenge's stored bytes are the value of
ETNY_CLIENT_CHALLENGE, byte for byte, on one line of the order's .env where
they hold clause 1 of the validators' form of a stored challenge
(utils.order_challenge); any other bytes close the order through
add_result_to_order (_addResultToOrder) before docker is asked anything for
it and before anything of it is written into a bucket or an .env. The
cases of clause 1 of the validators' table are held in
challenge_form_clause1.json. The challenge is read only where os.lstat
reads a regular file at its name, and no link is followed; any other entry,
or none, closes the order with "is not a file", the run that fetches
nothing among them, which also removes an entry of the order's files that
is no regular file or directory as itself. A value of an enclave's .env that
holds a line end or a NUL raises before anything is uploaded. Driven on an
EtnyPoXNode built without __init__; the environment's start
(__start_enclave_environment) is a stand-in that records what it is given
and ends the run. The .env is written in text mode, so its line end is
os.linesep. A case that needs a symbolic link is skipped where the platform
refuses to make one (Windows without the privilege to create symbolic
links)."""
import base64
import builtins
import importlib.util
import json
import logging
import os
import random
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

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
DP_REQUEST = 7
TREE = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
COMPOSE_TEXT = ("services:\n  etny-securelock:\n    image: localhost:5000/etny-securelock:latest\n"
                "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone:latest\n")
CODE_BYTES, INPUT_BYTES = b"the sealed code", b"the sealed input"
COMPOSE, CODE, INPUT = (utils.unixfs_cid(content) for content in (COMPOSE_TEXT.encode(), CODE_BYTES, INPUT_BYTES))
CHALLENGE = utils.unixfs_cid(b"the sealed challenge")
METADATA = (CLIENT, f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:cert", f"v3:{CODE}", f"v3:{INPUT}",
            "0x" + "00" * 20)
NETWORK = {"chain_id": 8995, "contract_address": "0x" + "aa" * 20, "rpc_url": "https://rpc.example"}
BUCKET = f"{TRUSTEDZONE}-v3"
# The two fetches of an order: the image tree and the compose, then the
# challenge, the code and the input as artefacts.
FETCHES = [("download_many", (TREE, COMPOSE), False), ("download_many", (CHALLENGE, CODE, INPUT), True)]
NOT_BASE64 = "[Warn] Order refused by the node: its challenge (metadata1 field 4) is not standard base64"
LONGER = "[Warn] Order refused by the node: its challenge (metadata1 field 4) is longer than 65536 bytes"
NOT_A_FILE = "[Warn] Order refused by the node: its challenge (metadata1 field 4) is not a file"
NOT_FETCHED = "Error: cannot download files from IPFS"


class EnvironmentStarted(BaseException):
    """Raised by the stand-in of __start_enclave_environment: the run reached
    the start of its environment."""


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node_order_run", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Chain:
    """The PoX of order ORDER, PROCESSING, of DO request DO_REQUEST and DP
    request DP_REQUEST, whose metadata is METADATA and duration one hour; a
    call of _addResultToOrder is appended to `events`."""

    def __init__(self, events):
        self.events = events
        self.functions = self

    def caller(self, **kwargs):
        return self

    def _getOrder(self, order_id):
        assert order_id == ORDER
        return (CLIENT, NODE_ADDRESS, DO_REQUEST, DP_REQUEST, OrderStatus.PROCESSING)

    def _getDORequestMetadata(self, request):
        assert request == DO_REQUEST
        return METADATA

    def _getDORequest(self, request):
        return (CLIENT, 1, 1, 1, 1, 1, 3, RequestStatus.BOOKED)

    def _addResultToOrder(self, order_id, result):
        self.events.append(("_addResultToOrder", order_id, result))
        return SimpleNamespace(build_transaction=lambda transaction: transaction)


class Store:
    """The object store's stand-in: each call is appended to `events` with
    what it was given; an upload with the bytes of the file at that
    moment."""

    def __init__(self, events):
        self.events = events

    def delete_bucket(self, bucket):
        self.events.append(("delete_bucket", bucket))

    def create_bucket(self, bucket):
        self.events.append(("create_bucket", bucket))
        return True, ""

    def upload_file(self, bucket, name, path):
        self.events.append(("upload_file", bucket, name, str(path), Path(path).read_bytes()))
        return True, ""

    def put_file_content(self, bucket, name, content_type, data):
        self.events.append(("put_file_content", bucket, name, data.read()))
        return True, ""


def order_node(agent, monkeypatch, tmp_path, challenge, failed=False):
    """(node, base, events): an EtnyPoXNode of a PoX that is not 2.0 (no
    order terms, no recorded order) on a network without matching, whose
    base path is tmp_path/node/bloxberg_testnet, whose fetches write the
    order's files there (the tree a directory, the challenge the bytes
    `challenge`) and end False when `failed`, and whose started row,
    fetches, docker commands, object store, result transaction, ledger,
    handover, environment's start, started row's confirmation and DP request
    cache append to `events` in order. The result goes through
    add_result_to_order to the Chain's _addResultToOrder, a send and a
    receipt of status 1."""
    base = tmp_path / "node" / "bloxberg_testnet"
    base.mkdir(parents=True)
    events = []
    contents = {COMPOSE: COMPOSE_TEXT.encode(), CHALLENGE: challenge, CODE: CODE_BYTES, INPUT: INPUT_BYTES}

    def download_many(hashes, attempts=1, delay=0, artefacts=False):
        events.append(("download_many", tuple(hashes), artefacts))
        if failed:
            return False
        for cid in hashes:
            if cid == TREE:
                (base / cid).mkdir()
            else:
                (base / cid).write_bytes(contents[cid])
        return True

    def start(tree, trustedzones=()):
        events.append(("start", tree, tuple(trustedzones)))
        raise EnvironmentStarted

    def send_transaction(transaction):
        events.append(("send_transaction",))
        return "0x" + "ab" * 32

    monkeypatch.setattr(agent, "run_subprocess", lambda args, logger, env=None: events.append(("run", list(args))))
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("order-run")
    node.cache_config = SimpleNamespace(base_path=base,
                                        process_orders_cache_filepath=tmp_path / "process_order_data.json")
    node.process_order_data = {}
    node._order_ledger = None
    node._EtnyPoXNode__etny = Chain(events)
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(
        wait_for_transaction_receipt=lambda tx_hash, timeout: SimpleNamespace(status=1)))
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", rpc_delay=0, block_time=5, **NETWORK)
    node._EtnyPoXNode__pox_is_20 = False
    node._EtnyPoXNode__matching = None
    node._EtnyPoXNode__address = NODE_ADDRESS
    node._EtnyPoXNode__dprequest = DP_REQUEST
    node._EtnyPoXNode__trustedzones = {TRUSTEDZONE: "dcap"}
    node._EtnyPoXNode__integration_images = [TRUSTEDZONE]
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__send_order_started = lambda order_id: events.append(("started", order_id))
    node._EtnyPoXNode__advertised_record = lambda: None
    node._EtnyPoXNode__order_placed_at_on_chain = lambda order_id: int(time.time())
    node._EtnyPoXNode__open_order_ledger = lambda order_id, order_end: events.append(("ledger", order_id))
    node._EtnyPoXNode__begin_order_handover = lambda order_id: events.append(("handover", order_id))
    node._EtnyPoXNode__confirm_order_started = lambda: events.append(("confirmed",))
    node._EtnyPoXNode__start_enclave_environment = start
    node.get_transaction_build = lambda existing_nonce=None, fee_fields=None: {"from": NODE_ADDRESS}
    node.send_transaction = send_transaction
    node.dpreq_cache = SimpleNamespace(add=lambda request: events.append(("dpreq_cache", request)))
    node.storage = SimpleNamespace(download_many=download_many)
    node.swift_stream_service = Store(events)
    monkeypatch.chdir(base)
    return node, base, events


def run(node):
    """process_order of ORDER up to the start of its environment, or its
    end."""
    try:
        node.process_order(ORDER)
    except EnvironmentStarted:
        pass


def reference_env(directory, stored):
    """The bytes of ORDER's .env made from the stored challenge `stored` by a
    read and a write in text mode: the challenge file read with
    open(path, "r") and read(), the .env written with open(path, 'w') and
    f'{key}={value}\\n' for each entry of utils.order_env."""
    challenge_file = directory / "reference-challenge"
    challenge_file.write_bytes(stored)
    with open(challenge_file, "r") as file:
        challenge = file.read()
    env = utils.order_env(SimpleNamespace(**NETWORK), ORDER, challenge, NODE_ADDRESS, False)
    env_file = directory / "reference.env"
    with open(env_file, 'w') as f:
        for key, value in env.items():
            f.write(f'{key}={value}\n')
    return env_file.read_bytes()


def written_challenge(events):
    """The value of ETNY_CLIENT_CHALLENGE in the .env the object store's
    stand-in was given, as bytes, after asserting that it stands on one line
    of its own, followed by the order's id."""
    uploads = {event[2]: event[4] for event in events if event[0] == "upload_file"}
    line_end = os.linesep.encode()
    assert uploads[".env"].endswith(line_end)
    lines = uploads[".env"].split(line_end)[:-1]
    (value,) = [line[len(b"ETNY_CLIENT_CHALLENGE="):] for line in lines
                if line.startswith(b"ETNY_CLIENT_CHALLENGE=")]
    assert lines[lines.index(b"ETNY_CLIENT_CHALLENGE=" + value) + 1] == f"ETNY_ORDER_ID={ORDER}".encode()
    return value


def assert_written_byte_for_byte(tmp_path, base, events, stored):
    """The order ran to the start of its environment with these calls, its
    .env the bytes of reference_env, holding `stored` byte for byte as the
    value of ETNY_CLIENT_CHALLENGE."""
    env = f"./orders/{ORDER}/etny-order-{ORDER}/.env"
    assert events == [
        ("started", ORDER),
        *FETCHES,
        ("run", ["docker-compose", "-f", "../docker/docker-compose-swift-stream.yml", "up", "-d", "swift-stream"]),
        ("delete_bucket", BUCKET),
        ("delete_bucket", "etny-bucket-integration"),
        ("create_bucket", BUCKET),
        ("upload_file", BUCKET, "payload.etny", f"{base}/{CODE}", CODE_BYTES),
        ("upload_file", BUCKET, "input.txt", f"{base}/{INPUT}", INPUT_BYTES),
        ("upload_file", BUCKET, ".env", env, reference_env(tmp_path, stored)),
        ("ledger", ORDER),
        ("handover", ORDER),
        ("start", TREE, (TRUSTEDZONE,)),
        ("confirmed",),
    ]
    assert written_challenge(events) == stored


def assert_refused_before_anything_else(base, events, refusal):
    """The order is closed with `refusal`, sent by add_result_to_order as
    _addResultToOrder, after its started row and its fetches: no docker
    command runs, no bucket is touched, nothing is uploaded, no .env is
    written and no enclave environment is started."""
    assert events == [("started", ORDER), *FETCHES, ("_addResultToOrder", ORDER, refusal), ("send_transaction",),
                      ("dpreq_cache", DP_REQUEST)]
    assert not (base / "orders").exists()


# A stored text of clause 1: 28 bytes of standard base64 with no '=' at its
# end. A case below that changes it in place keeps its length a multiple of
# 4, so that the change alone is what the rule refuses; the others add a line
# feed or a byte to it, cut its last byte, or are texts of 4 bytes.
VALID = b"dGhlIHNlYWxlZCBjaGFsbGVuZ2Uh"


def test_an_order_whose_challenge_holds_clause_1_runs_to_the_start_of_its_environment_with_these_calls(
        agent, monkeypatch, tmp_path):
    assert base64.b64decode(VALID) == b"the sealed challenge!"
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    run(node)
    assert_written_byte_for_byte(tmp_path, base, events, VALID)
    assert sorted(os.listdir(base / "orders" / str(ORDER))) == ["docker-compose.yml", f"etny-order-{ORDER}"]
    assert os.listdir(base / "orders" / str(ORDER) / f"etny-order-{ORDER}") == [".env"]


@pytest.mark.parametrize("case", CLAUSE1["cases"], ids=[case["name"] for case in CLAUSE1["cases"]])
def test_each_case_of_clause_1_of_the_validators_table_is_written_byte_for_byte_or_refused(
        agent, monkeypatch, tmp_path, case):
    stored = case["stored"].encode("utf-8")
    node, base, events = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    if case["answer"] == "written":
        assert case["refusal"] is None
        assert_written_byte_for_byte(tmp_path, base, events, stored)
    else:
        assert case["answer"] == "refused" and case["refusal"] == "challenge is not base64"
        assert_refused_before_anything_else(base, events, NOT_BASE64)


def test_standard_base64_takes_and_refuses_the_texts_the_validators_base64_strict_does():
    """The texts of client_challenge.rs's test of base64_strict, each with
    the answer it gets there."""
    for text in ["", "QUJD", "QUI=", "QQ==", "+/+/", "AAAA"]:
        assert utils.standard_base64(text.encode()), text
    for text in ["QQ", "QQ=", "QUJ", "QUJD\n", "Q===", "====", "QQ==QQ==", "=QQ=", "QUJ=QUJD", "QUJ=", "QR==", "QZ==",
                 "-_-_", "QUJ!", "QU J", "QUJ\n", "\tQUJ", "QUJD\r\n", "\N{NARROW NO-BREAK SPACE}Q",
                 "\N{ZERO WIDTH NO-BREAK SPACE}Q"]:
        assert not utils.standard_base64(text.encode()), repr(text)


@pytest.mark.parametrize("stored", [
    VALID[:8] + b"\n" + VALID[9:], VALID[:8] + b"\r\n" + VALID[10:], VALID[:8] + b"\r" + VALID[9:],
    VALID[:-1] + b"\n", VALID + b"\n", b" " + VALID[1:], VALID[:-1] + b" ",
    VALID[:8] + "\N{LINE SEPARATOR}".encode() + VALID[11:], VALID[:8] + "\x85".encode() + VALID[10:],
    VALID[:8] + b"#" + VALID[9:], VALID[:8] + b'"' + VALID[9:], VALID[:8] + b"'" + VALID[9:],
    VALID[:8] + b"\0" + VALID[9:], VALID[:8] + b"\xff" + VALID[9:],
    VALID[:8] + "\N{LATIN SMALL LETTER E WITH ACUTE}".encode() + VALID[10:],
    VALID[:8] + b"=" + VALID[9:], VALID[:-3] + b"===", VALID[:-1], VALID + b"A", b"QR==", b"QUJ="],
    ids=["a line feed inside", "a carriage return and a line feed inside", "a lone carriage return",
         "a line feed at its end", "a line feed after it", "a space at its start", "a space at its end", "U+2028",
         "U+0085", "#", "a double quote", "a single quote", "a NUL", "a byte that is no UTF-8",
         "a UTF-8 letter outside ASCII", "'=' in the middle", "three '=' at its end", "27 bytes", "29 bytes",
         "nonzero bits under two '='", "nonzero bits under one '='"])
def test_a_challenge_that_is_no_standard_base64_closes_the_order_before_anything_of_it_is_written(
        agent, monkeypatch, tmp_path, stored):
    assert utils.standard_base64(VALID) and stored != VALID
    node, base, events = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert_refused_before_anything_else(base, events, NOT_BASE64)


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
    node, base, events = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert_written_byte_for_byte(tmp_path, base, events, stored)


@pytest.mark.parametrize("length, padding", [(49152, b""), (49151, b"="), (49150, b"==")],
                         ids=["no '='", "one '='", "two '='"])
def test_a_challenge_of_65536_bytes_is_written_byte_for_byte(agent, monkeypatch, tmp_path, length, padding):
    longest = genuine_shaped(length, 7)
    assert len(longest) == utils.CHALLENGE_MAX_BYTES == 65536
    assert longest.endswith(padding) and not longest[:len(longest) - len(padding)].endswith(b"=")
    node, base, events = order_node(agent, monkeypatch, tmp_path, longest)
    run(node)
    assert_written_byte_for_byte(tmp_path, base, events, longest)


@pytest.mark.parametrize("stored", [genuine_shaped(49152, 8) + b"A", genuine_shaped(49155, 9)],
                         ids=["65537 bytes", "65540 bytes of standard base64"])
def test_a_challenge_longer_than_65536_bytes_closes_the_order_before_anything_of_it_is_written(
        agent, monkeypatch, tmp_path, stored):
    assert len(stored) > utils.CHALLENGE_MAX_BYTES
    node, base, events = order_node(agent, monkeypatch, tmp_path, stored)
    run(node)
    assert_refused_before_anything_else(base, events, LONGER)


def test_the_challenge_file_is_read_as_bytes_up_to_one_byte_past_the_bound(agent, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    path = tmp_path / "challenge"
    path.write_bytes(b"A\r\n" * 100_000)
    assert node.read_file(str(path)) == (b"A\r\n" * 100_000)[:65537]


def test_the_challenge_is_checked_where_the_eleventh_run_fetches_nothing(agent, monkeypatch, tmp_path):
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    (base / CHALLENGE).write_bytes(VALID + b"\n")
    Path(node.cache_config.process_orders_cache_filepath).write_text(
        json.dumps({"order_id": ORDER, "process_order_retry_counter": 10}))
    run(node)
    assert events == [("started", ORDER), ("_addResultToOrder", ORDER, NOT_BASE64), ("send_transaction",),
                      ("dpreq_cache", DP_REQUEST)]
    assert not (base / "orders").exists()


def test_a_refused_challenge_closes_the_order_through_add_result_to_order_as_a_failed_fetch_does(
        agent, monkeypatch, tmp_path):
    """Both send their result with _addResultToOrder from add_result_to_order,
    whose confirmed receipt caches the DP request; the failed fetch
    (ipfs_timeout_cancel) caches it once more."""
    node, base, events = order_node(agent, monkeypatch, tmp_path / "refused", VALID + b"\n")
    run(node)
    assert events[len(FETCHES) + 1:] == [("_addResultToOrder", ORDER, NOT_BASE64), ("send_transaction",),
                                         ("dpreq_cache", DP_REQUEST)]
    node, base, events = order_node(agent, monkeypatch, tmp_path / "failed", VALID, failed=True)
    run(node)
    assert events == [("started", ORDER), FETCHES[0], ("_addResultToOrder", ORDER, NOT_FETCHED),
                      ("send_transaction",), ("dpreq_cache", DP_REQUEST), ("dpreq_cache", DP_REQUEST)]


def symlink_or_skip(link, target):
    """A symbolic link `link` to `target`; the test is skipped where the
    platform refuses to make one."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"the platform refuses to make a symbolic link ({getattr(e, 'strerror', None) or e})")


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
    fetch = node.storage.download_many

    def download_many(hashes, attempts=1, delay=0, artefacts=False):
        fetched = fetch(hashes, attempts, delay, artefacts)
        if CHALLENGE in hashes:
            (base / CHALLENGE).unlink()
            make(base / CHALLENGE)
        return fetched

    node.storage = SimpleNamespace(download_many=download_many)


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
    assert utils.order_challenge(None) == (None, "its challenge (metadata1 field 4) is not a file")


def test_a_directory_at_the_challenges_name_closes_the_order_on_its_first_run(agent, monkeypatch, tmp_path):
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    with_challenge_entry(node, base, Path.mkdir)
    run(node)
    assert_refused_before_anything_else(base, events, NOT_A_FILE)
    assert runs(node) == 1


@pytest.mark.parametrize("entry", ["no entry", "a directory"])
def test_no_regular_file_at_the_challenges_name_on_the_run_that_fetches_nothing_closes_the_order(
        agent, monkeypatch, tmp_path, entry):
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    if entry == "a directory":
        (base / CHALLENGE).mkdir()
    eleventh_run(node)
    run(node)
    assert events == [("started", ORDER), ("_addResultToOrder", ORDER, NOT_A_FILE), ("send_transaction",),
                      ("dpreq_cache", DP_REQUEST)]
    assert not (base / "orders").exists()


@pytest.mark.parametrize("which", ["first", "eleventh"])
def test_a_link_at_the_challenges_name_closes_the_order_and_its_target_is_not_opened(
        agent, monkeypatch, tmp_path, which):
    """The link's target holds a challenge of clause 1. On the run that
    fetches nothing the link is removed as itself before the read."""
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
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
    assert events == [("started", ORDER), *(FETCHES if which == "first" else []),
                      ("_addResultToOrder", ORDER, NOT_A_FILE), ("send_transaction",), ("dpreq_cache", DP_REQUEST)]
    assert os.path.normpath(str(base / CHALLENGE)) not in opened and os.path.normpath(str(target)) not in opened
    assert target.read_bytes() == VALID
    assert os.path.islink(base / CHALLENGE) == (which == "first")


def test_the_run_that_fetches_nothing_removes_a_link_at_a_files_name_as_itself(agent, monkeypatch, tmp_path):
    """The code's name holds a link; the run fetches nothing, so it fails
    where it reads the code, with nothing read through the link."""
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    target = tmp_path / "outside" / "code"
    target.parent.mkdir()
    target.write_bytes(b"the bytes behind the link")
    symlink_or_skip(base / CODE, target)
    (base / TREE).mkdir()
    for cid, content in ((COMPOSE, COMPOSE_TEXT.encode()), (CHALLENGE, VALID), (INPUT, INPUT_BYTES)):
        (base / cid).write_bytes(content)
    eleventh_run(node)
    with pytest.raises(FileNotFoundError):
        run(node)
    assert not os.path.lexists(base / CODE)
    assert target.read_bytes() == b"the bytes behind the link"
    assert [event for event in events if event[0] in ("download_many", "upload_file")] == []


ENV_KEYS = ("ETNY_CHAIN_ID", "ETNY_SMART_CONTRACT_ADDRESS", "ETNY_WEB3_PROVIDER", "ETNY_CLIENT_CHALLENGE",
            "ETNY_ORDER_ID", "ETNY_NODE_ADDRESS", "ETNY_PROBE_FIRST", "ETNY_RUN_INTEGRATION_TEST")


@pytest.mark.parametrize("refused", list(utils.ENV_VALUE_REFUSED),
                         ids=[f"U+{ord(character):04X}" for character in utils.ENV_VALUE_REFUSED])
@pytest.mark.parametrize("key", ENV_KEYS)
def test_a_value_with_a_line_end_or_a_nul_handed_to_the_env_writer_raises_and_writes_nothing(
        agent, tmp_path, key, refused):
    node = object.__new__(agent.EtnyPoXNode)
    env = dict(utils.order_env(SimpleNamespace(**NETWORK), ORDER, VALID.decode(), NODE_ADDRESS, True),
               **utils.integration_env(SimpleNamespace(**NETWORK), NODE_ADDRESS))
    assert sorted(env) == sorted(ENV_KEYS)
    env[key] = f"{env[key]}{refused}tail"
    with pytest.raises(ValueError, match=key):
        node.generate_enclave_env_file(str(tmp_path / ".env"), env)
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("refused", ["\n", "\0", "\N{LINE SEPARATOR}"], ids=["a line feed", "a NUL", "U+2028"])
@pytest.mark.parametrize("field", ["chain_id", "contract_address", "rpc_url", "address"])
def test_an_orders_env_value_with_a_line_end_or_a_nul_raises_before_anything_is_uploaded(
        agent, monkeypatch, tmp_path, field, refused):
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    if field == "address":
        node._EtnyPoXNode__address = f"{NODE_ADDRESS}{refused}ETNY_MODE=x"
    else:
        setattr(node._EtnyPoXNode__network_config, field, f"{NETWORK[field]}{refused}ETNY_MODE=x")
    with pytest.raises(ValueError):
        run(node)
    assert events == [("started", ORDER), *FETCHES,
                      ("run", ["docker-compose", "-f", "../docker/docker-compose-swift-stream.yml", "up", "-d",
                               "swift-stream"])]
    assert not (base / "orders" / str(ORDER) / f"etny-order-{ORDER}" / ".env").exists()


def test_the_integration_tests_env_with_a_line_end_raises_before_anything_is_uploaded(
        agent, monkeypatch, tmp_path):
    node, base, events = order_node(agent, monkeypatch, tmp_path, VALID)
    (base / COMPOSE).write_bytes(COMPOSE_TEXT.encode())
    node._EtnyPoXNode__network_config.rpc_url = "https://rpc.example\nETNY_MODE=x"
    with pytest.raises(Exception, match="ETNY_WEB3_PROVIDER"):
        node.build_prerequisites_integration_test("etny-bucket-integration", "integration_test", str(base / COMPOSE))
    assert [event[0] for event in events] == ["delete_bucket", "create_bucket"]
    assert not (base / "orders" / "integration_test" / "etny-order-integration_test" / ".env").exists()
