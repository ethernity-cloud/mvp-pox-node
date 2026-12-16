"""Every object the agent reads from an order's or an integration test's
bucket is read through SwiftStreamService.read_object with a stated bound
(the *_OBJECT_MAX_BYTES of utils, SESSION_WALLET_PROOF_MAX_BYTES,
SESSION_OUTPUT_PROOF_MAX_BYTES, SESSION_OUTPUT_COMMITS_MAX_BYTES and
constants.ORDER_DATA_MAX_BYTES), and the store has no other read of a body.

Each bound holds the widest object the released trustedzones and
securelocks write, built here as they build it and taken by the agent's own
reader where it has one. An object one byte past its bound is not asked for
(its size is read, its body is not) and its reader takes it as one not
staged: the ESR state pins pass it over, the task wallet's row is not
broadcast, the session's staged outputs stop at a proof or a ciphertext past
it and a row whose commit names are past it names none, a commit's relay
waits, the ESR ledger and its rebuild pin nothing, an integration test whose
context_test.etny is past it produced no result, and a capability object
past it is none. Driven on EtnyPoXNode objects built without __init__ over
the agent's SwiftStreamService over a MinIO client stand-in
(test_order_bucket) and a utils.Storage whose spool of pending pins is a
temporary directory (spool_storage), the order harness of test_order_run and the integration
test harness of test_enclave_compose_runs; the same on Windows and on
POSIX."""
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import capability
import gas_ledger
import swift_stream_service
import utils
from test_enclave_compose_runs import COMPOSE, IMAGE, TREE, TREE_COMPOSE, recorded_node
from test_order_bucket import BUCKET, INTEGRATION, Client, bucket_node, store_over, written_by_the_enclave
from test_order_run import ORDER, run

NODE = Path(__file__).resolve().parents[1]
UINT256_MAX = 2 ** 256 - 1
U64_MAX = 2 ** 64 - 1
ADDRESS = "0x" + "ab" * 20
SIGNATURE = "0x" + "cd" * 65
# A CIDv1 of a sha2-256 digest in base32, as the securelocks and the
# trustedzones write one.
CID = "b" + "a" * 58
# A DER signature of ECDSA secp384r1 at its longest, 104 bytes.
DER = "ef" * 104
COMMIT = f"session.commit.255.{'a' * 16}.{UINT256_MAX}.json"


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compact(value):
    """`value` as the securelocks and the trustedzones write JSON: compact,
    as UTF-8."""
    return json.dumps(value, separators=(",", ":")).encode()


def record(cid=CID):
    """An authorization record at its widest: the nine fields of
    ecld_state.py _sign_commit, each number 2^256 - 1."""
    return {"enclave": ADDRESS, "keyHash": "0x" + "12" * 32, "cid": cid, "expectedVersion": UINT256_MAX,
            "relayNonce": UINT256_MAX, "nonce": UINT256_MAX, "signature": SIGNATURE, "callerUsed": ADDRESS,
            "owned": False}


def time_answer():
    """A validator's time answer at its widest: one JSON object of six keys,
    t and block at the most of a 64-bit unsigned integer."""
    return ('{"validator":"%s","node":"%s","nonce":"0x%s","t":%d,"block":%d,"sig":"%s"}'
            % (ADDRESS, ADDRESS, "12" * 32, U64_MAX, U64_MAX, SIGNATURE))


def capability_text():
    """capability.etny at its widest: the record line of
    capability_record.py line, its DER hex and the platform line of
    integration_record.py platform_line, the cpu model 63 characters."""
    line = "|".join(["etny-cu", "v1", f"{UINT256_MAX}:{ADDRESS}", ADDRESS, str(U64_MAX), str(U64_MAX), ADDRESS,
                     "0x" + "12" * 32, str(U64_MAX), str(U64_MAX), SIGNATURE, SIGNATURE,
                     f"heap={'9' * 13}G;workers={U64_MAX}"])
    return f"{line}\n{DER}\nplatform|cpu={'m' * 63}|cores={U64_MAX}|mhz={U64_MAX}\n"


WIDEST = {
    "authorization": (compact(record()), utils.AUTHORIZATION_OBJECT_MAX_BYTES, 698),
    "esr.authorizations.json": (compact([record()] * 256), utils.ESR_LEDGER_OBJECT_MAX_BYTES, 178945),
    "state.<key>.cid": (CID.encode(), utils.STATE_CID_OBJECT_MAX_BYTES, 59),
    "session.wallet.proof": (f"v1:{UINT256_MAX}:{ADDRESS}:{DER}".encode(), utils.SESSION_WALLET_PROOF_MAX_BYTES, 333),
    "session.output.<seq>.proof": (f"v1:255:{UINT256_MAX}:255:error:54:{CID}:{'0' * 64}:{SIGNATURE}".encode(),
                                   utils.SESSION_OUTPUT_PROOF_MAX_BYTES, 356),
    "session.output.<seq>.commits": (compact([COMMIT] * 256), utils.SESSION_OUTPUT_COMMITS_MAX_BYTES, 31233),
    "context_test.etny": (b"Trusted zone status:success. Block number:" + str(U64_MAX).encode(),
                          utils.CONTEXT_TEST_OBJECT_MAX_BYTES, 62),
    "capability.etny": (capability_text().encode(), utils.CAPABILITY_OBJECT_MAX_BYTES, 1023),
    "capability.time.etny": (f"{time_answer()}\n{time_answer()}\n".encode(), utils.CAPABILITY_TIME_OBJECT_MAX_BYTES,
                             766),
}


@pytest.mark.parametrize("name", WIDEST)
def test_each_bound_holds_the_widest_object_the_released_writers_make(name):
    widest, bound, stated = WIDEST[name]
    assert len(widest) == stated <= bound


def test_the_widest_objects_are_taken_by_the_agents_readers():
    assert gas_ledger.parse_authorization(WIDEST["authorization"][0])[3:6] == (UINT256_MAX,) * 3
    assert len(json.loads(WIDEST["esr.authorizations.json"][0])) == utils.ESR_LEDGER_CAP == 256
    assert utils.session_wallet_attestation(WIDEST["session.wallet.proof"][0].decode(), UINT256_MAX) == (ADDRESS, DER)
    assert len(WIDEST["session.output.<seq>.proof"][0].decode().split(":")) == 9
    assert capability.parse_capability_etny(WIDEST["capability.etny"][0].decode())["sig_der_hex"] == DER
    assert len(capability.parse_capability_time_etny(WIDEST["capability.time.etny"][0].decode())) == 2


def test_the_object_store_reads_a_body_through_read_object_alone():
    assert not hasattr(swift_stream_service.SwiftStreamService, "get_file_content")
    assert not hasattr(swift_stream_service.SwiftStreamService, "get_file_content_bytes")


def past(content, bound):
    """`content` followed by blanks up to one byte past `bound`: what each
    reader takes as it stands where it is read (a blank is stripped, or is
    JSON's white space)."""
    return content + b" " * (bound + 1 - len(content))


def asked_for(client, name):
    """Whether the body of `name` was asked of the client stand-in."""
    return ("get_object", BUCKET, name) in client.calls or ("get_object", INTEGRATION, name) in client.calls


def spool_storage(folder, queued=None):
    """(storage, pins): a utils.Storage built without __init__ whose spool
    of pending pins is under `folder` (its target), whose Kubo add
    (add_file_raw) records (name, the bytes it reads from the spool) in
    `pins` and answers the CID Kubo's add with the runners' parameters gives
    them (unixfs_cid), and whose pin cache is a ListCacheWithTimestamp
    under `folder`. The executor runs a pin's work at once where `queued`
    is None, and appends it to `queued` otherwise."""
    storage = utils.Storage.__new__(utils.Storage)
    storage.logger = logging.getLogger("bucket-object-bounds")
    storage.target = str(folder)
    storage.cache = utils.ListCacheWithTimestamp(100, Path(folder) / "ipfs_cache.txt", storage.logger)
    storage.connected = True
    storage.provide = lambda cid: None
    storage.executor = SimpleNamespace(submit=(lambda work: work()) if queued is None else queued.append)
    pins = []

    def add_file_raw(path, name="blob"):
        data = Path(path).read_bytes()
        pins.append((name, data))
        return utils.unixfs_cid(data)

    storage.add_file_raw = add_file_raw
    return storage, pins


def bucket_reader(agent, objects, folder=None, bucket=BUCKET, pox_is_12=True, queued=None):
    """(node, client, pins): an EtnyPoXNode of a PoX 2.0 network (another
    where `pox_is_12` is False), over the agent's SwiftStreamService over a
    client stand-in whose bucket `bucket` holds `objects`, and, where
    `folder` is given, over spool_storage(`folder`, `queued`): the order's
    folder is `folder`/order, and `pins` holds (name, the bytes) of each add
    of a pin."""
    client = Client({bucket: dict(objects)})
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = agent.logger
    node.swift_stream_service = store_over(client)
    node._EtnyPoXNode__pox_is_12 = pox_is_12
    pins = []
    node.storage = SimpleNamespace()
    if folder is not None:
        node.order_folder = str(Path(folder) / "order")
        os.makedirs(node.order_folder, exist_ok=True)
        node.storage, pins = spool_storage(folder, queued)
    return node, client, pins


BLOB = b"the encrypted state of a key"


@pytest.mark.parametrize("beyond", [None, "state.k.cid", "state.k.enc"])
def test_a_state_object_or_its_cid_past_its_bound_is_passed_over_and_its_body_not_asked_for(agent, monkeypatch,
                                                                                            tmp_path, beyond):
    monkeypatch.setattr(agent, "ORDER_DATA_MAX_BYTES", len(BLOB))
    blob = BLOB + b"!" if beyond == "state.k.enc" else BLOB
    cid = utils.unixfs_cid(blob).encode()
    objects = {"state.k.enc": blob,
               "state.k.cid": past(cid, utils.STATE_CID_OBJECT_MAX_BYTES) if beyond == "state.k.cid" else cid + b"\n"}
    node, client, pins = bucket_reader(agent, objects, tmp_path)
    served = node.serve_esr_state_pins(BUCKET, 1e18)
    if beyond is None:
        assert served == {"state.k.enc": cid.decode()} and pins == [("state.k.enc", BLOB)]
    else:
        assert served == {} and pins == []
        assert not asked_for(client, beyond)


def test_the_bound_of_a_state_object_or_an_output_follows_its_network(
        agent, monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "ORDER_DATA_MAX_BYTES", 4)
    cid = utils.unixfs_cid(BLOB).encode()
    node, client, pins = bucket_reader(agent, {"state.k.enc": BLOB, "state.k.cid": cid}, tmp_path, pox_is_12=False)
    assert node.serve_esr_state_pins(BUCKET, 1e18) == {"state.k.enc": cid.decode()}
    assert pins == [("state.k.enc", BLOB)]
    objects = output_objects()
    node, client, pins = bucket_reader(agent, objects, tmp_path, pox_is_12=False)
    assert len(node._EtnyPoXNode__session_staged_outputs(BUCKET, ORDER, {"proof_next": 0})) == 1
    assert pins == [(f"session-output-{ORDER}-0", objects["session.output.0.bin"])]


def test_a_state_object_whose_bytes_do_not_give_its_cid_is_not_read_again_in_the_order(agent, tmp_path):
    node, client, pins = bucket_reader(agent, {"state.k.enc": BLOB, "state.k.cid": utils.unixfs_cid(b"x").encode()},
                                       tmp_path)
    for _ in range(3):
        assert node.serve_esr_state_pins(BUCKET, 1e18) == {}
    assert len([call for call in client.calls if call[:3] == ("get_object", BUCKET, "state.k.enc")]) == 1
    assert pins == [] and os.listdir(node.order_folder) == [] and os.listdir(tmp_path / "pending_pins") == []


def test_an_orders_tick_reads_at_most_256_state_objects(agent, tmp_path):
    objects = {}
    for key in range(300):
        blob = f"state {key}".encode()
        objects[f"state.{key:03}.enc"] = blob
        objects[f"state.{key:03}.cid"] = utils.unixfs_cid(blob).encode()
    node, client, pins = bucket_reader(agent, objects, tmp_path)
    assert len(node.serve_esr_state_pins(BUCKET, 1e18)) == agent.ORDER_TICK_OBJECTS_MAX == 256
    assert len(node.serve_esr_state_pins(BUCKET, 1e18)) == 300


def test_the_bytes_pinned_of_an_orders_objects_are_at_most_ten_times_one_objects_bound(agent, monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "ORDER_DATA_MAX_BYTES", 10)
    objects = {}
    for key in range(12):
        blob = f"{key:010}".encode()
        objects[f"state.{key:02}.enc"] = blob
        objects[f"state.{key:02}.cid"] = utils.unixfs_cid(blob).encode()
    node, client, pins = bucket_reader(agent, objects, tmp_path)
    node.serve_esr_state_pins(BUCKET, 1e18)
    assert len(pins) == agent.ORDER_PINNED_OBJECTS_FACTOR == 10
    assert node._order_objects_refused == {(f"state.{key}.enc", objects[f"state.{key}.cid"].decode())
                                           for key in ("10", "11")}


def test_an_output_is_pinned_from_a_file_and_one_whose_bytes_do_not_give_its_cid_is_not_read_again(
        agent, tmp_path):
    objects = output_objects()
    objects["session.output.0.bin"] = b"other bytes"
    node, client, pins = bucket_reader(agent, objects, tmp_path)
    for _ in range(2):
        assert len(node._EtnyPoXNode__session_staged_outputs(BUCKET, ORDER, {"proof_next": 0})) == 1
    assert pins == []
    assert len([call for call in client.calls if call[:3] == ("get_object", BUCKET, "session.output.0.bin")]) == 1


@pytest.mark.parametrize("beyond", [False, True])
def test_a_wallet_proof_past_its_bound_is_taken_as_none_staged(agent, beyond):
    proof = WIDEST["session.wallet.proof"][0]
    node, client, _ = bucket_reader(agent, {"session.wallet.proof": past(proof, utils.SESSION_WALLET_PROOF_MAX_BYTES)
                                            if beyond else proof})
    sent = []
    node._EtnyPoXNode__session_broadcast_rows = lambda order_id, st, rows, ledger, label, **kw: sent.append(rows) or "sent"
    st = {"on_request": set()}
    assert node._EtnyPoXNode__session_relay_wallet(BUCKET, UINT256_MAX, st, ledger=None) is True
    if beyond:
        assert sent == [] and "wallet_sent" not in st and not asked_for(client, "session.wallet.proof")
    else:
        assert sent == [[("etny-sw", proof.decode())]] and st["wallet_sent"] is True


def output_objects(blob=b"an output for the data owner"):
    """The objects a trustedzone stages for output row 0 of ORDER: its
    ciphertext, the names of its commits and its proof."""
    cid = utils.Storage.cidv1_raw(blob)
    proof = f"v1:0:{ORDER}:0:ok:0:{cid}:{hashlib.sha256(blob).hexdigest()}:{SIGNATURE}".encode()
    return {"session.output.0.bin": blob, "session.output.0.commits": compact([COMMIT]),
            "session.output.0.proof": proof}


@pytest.mark.parametrize("beyond", [None, "proof", "bin", "commits"])
def test_a_staged_output_past_its_bound_stops_the_rows_or_names_no_commit(agent, monkeypatch, tmp_path, beyond):
    objects = output_objects()
    monkeypatch.setattr(agent, "ORDER_DATA_MAX_BYTES", len(objects["session.output.0.bin"]))
    bounds = {"proof": utils.SESSION_OUTPUT_PROOF_MAX_BYTES, "bin": agent.ORDER_DATA_MAX_BYTES,
              "commits": utils.SESSION_OUTPUT_COMMITS_MAX_BYTES}
    proof = objects["session.output.0.proof"].decode()
    if beyond is not None:
        name = f"session.output.0.{beyond}"
        objects[name] = past(objects[name], bounds[beyond])
    node, client, pins = bucket_reader(agent, objects, tmp_path)
    staged = node._EtnyPoXNode__session_staged_outputs(BUCKET, ORDER, {"proof_next": 0})
    if beyond in ("proof", "bin"):
        assert staged == [] and pins == []
    elif beyond == "commits":
        assert staged == [(0, proof, "ok", [])]
    else:
        assert staged == [(0, proof, "ok", [COMMIT])]
    if beyond is not None:
        assert not asked_for(client, f"session.output.0.{beyond}")


def relay_node(agent, objects, plan):
    """(node, client, sends): a node of an order whose ledger plans the
    relay of `plan` and whose sends of commits are recorded in `sends`."""
    node, client, _ = bucket_reader(agent, objects)
    sends = []
    ledger = SimpleNamespace(plan=lambda names: list(plan), beyond_cap=0, cap_logged=False, relayed=set(),
                             skip=lambda names: None, rows_landed={0}, commits_by_row={0: list(plan)}, kept=[])
    node._EtnyPoXNode__esr = object()
    node._EtnyPoXNode__order_ledger = lambda order_id: ledger
    node._EtnyPoXNode__gas_wait_holds = lambda ledger, label: False
    node._EtnyPoXNode__relay_fee = lambda ledger: (1, {})
    node._EtnyPoXNode__send_commits = lambda order_id, ledger, enclave, names, records, price, fees: (
        sends.append(names) or "sent")
    return node, client, sends


@pytest.mark.parametrize("beyond", [False, True])
def test_an_authorization_past_its_bound_is_not_relayed_and_its_body_not_asked_for(agent, beyond):
    name = f"esr.commit.{'a' * 16}.1.json"
    authorization = compact(record())
    objects = {name: past(authorization, utils.AUTHORIZATION_OBJECT_MAX_BYTES) if beyond else authorization}
    node, client, sends = relay_node(agent, objects, [name])
    node._EtnyPoXNode__relay_esr_commits(BUCKET, ORDER)
    assert sends == ([] if beyond else [[name]])
    assert asked_for(client, name) is not beyond


@pytest.mark.parametrize("beyond", [False, True])
def test_a_session_commit_past_its_bound_rebuilds_no_ledger(agent, beyond):
    authorization = compact(record())
    rebuilt = utils.ledger_rebuild([authorization.decode()]).encode()
    objects = {COMMIT: past(authorization, utils.AUTHORIZATION_OBJECT_MAX_BYTES) if beyond else authorization}
    node, client, _ = relay_node(agent, objects, [COMMIT])
    answer = node._EtnyPoXNode__rebuild_esr_ledger(BUCKET, ORDER, utils.Storage.cidv1_raw(rebuilt), "staged")
    assert answer == (None if beyond else rebuilt)


@pytest.mark.parametrize("beyond", [False, True])
def test_an_esr_ledger_past_its_bound_is_not_pinned_for_the_order(agent, monkeypatch, tmp_path, beyond):
    ledger = compact([record()])
    enclave = dict(written_by_the_enclave(),
                   **{"esr.authorizations.json": past(ledger, utils.ESR_LEDGER_OBJECT_MAX_BYTES) if beyond else ledger})
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, enclave=enclave)
    node._EtnyPoXNode__esr = object()
    node.serve_esr_state_pins = lambda bucket, deadline: {}
    pins = []
    node.storage.pin_bytes_deferred = lambda content, name: pins.append((name, content)) or utils.unixfs_cid(content)
    run(node)
    assert pins == ([] if beyond else [(f"esr-ledger-{ORDER}.json", ledger)])
    assert asked_for(client, "esr.authorizations.json") is not beyond


def integration_node(agent, monkeypatch, tmp_path, objects):
    """(node, client): test_enclave_compose_runs's recorded node whose
    integration test runs to its end on the tree TREE, its enclave having
    written `objects` into the integration bucket of the agent's
    SwiftStreamService over a client stand-in."""
    node, calls = recorded_node(agent, monkeypatch, tmp_path, True)

    def download_many(hashes, kind, attempts, delay, **bounds):
        if hashes == [TREE_COMPOSE]:
            (tmp_path / TREE_COMPOSE).write_text(COMPOSE)
        return True

    client = Client({INTEGRATION: dict(objects)})
    node.build_prerequisites_integration_test = lambda bucket_name, order_id, compose, deadline: (
        node._EtnyPoXNode__write_order_compose(order_id, compose))
    node.wait_for_enclave_v2 = lambda bucket_name, object_name, timeout: True
    node.storage = SimpleNamespace(download_many=download_many)
    node.swift_stream_service = store_over(client)
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (TREE, TREE_COMPOSE)
    return node, client


@pytest.mark.parametrize("beyond", [None, "context_test.etny", "capability.etny", "capability.time.etny"])
def test_an_integration_tests_object_past_its_bound_is_taken_as_not_written(agent, monkeypatch, tmp_path, beyond):
    objects = {name: WIDEST[name][0] for name in ("context_test.etny", "capability.etny", "capability.time.etny")}
    if beyond is not None:
        objects[beyond] = past(objects[beyond], WIDEST[beyond][1])
    node, client = integration_node(agent, monkeypatch, tmp_path, objects)
    tested = node._EtnyPoXNode__run_integration_test(IMAGE)
    texts = {name: WIDEST[name][0].decode() for name in ("capability.etny", "capability.time.etny")}
    if beyond == "context_test.etny":
        assert tested is None
    else:
        if beyond is not None:
            texts[beyond] = None
        assert tested == (TREE, texts["capability.etny"], texts["capability.time.etny"])
    if beyond is not None:
        assert not asked_for(client, beyond)
