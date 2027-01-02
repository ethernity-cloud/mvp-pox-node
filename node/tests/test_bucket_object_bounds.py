"""Every object the agent reads from an integration test's bucket is read
through SwiftStreamService.read_object with a stated bound (the
*_OBJECT_MAX_BYTES of utils), and the store has no other read of a body.

Each bound holds the widest object the released trustedzones write, built
here as they build it and taken by the agent's own reader where it has one.
An object one byte past its bound is not asked for (its size is read, its
body is not) and its reader takes it as one not written: an integration
test whose context_test.etny is past it produced no result, and a
capability object past it is none. Driven on EtnyPoXNode objects built
without __init__ over the agent's SwiftStreamService over a MinIO client
stand-in (test_order_bucket), the integration test harness of
test_enclave_compose_runs; spool_storage, a utils.Storage whose spool of
pending pins is a temporary directory, serves other modules. The same on
Windows and on POSIX."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import capability
import swift_stream_service
import utils
from store_standin import TEST_STORE
from test_enclave_compose_runs import COMPOSE, IMAGE, TREE, TREE_COMPOSE, recorded_node
from test_order_bucket import BUCKET, INTEGRATION, Client, store_over

NODE = Path(__file__).resolve().parents[1]
UINT256_MAX = 2 ** 256 - 1
U64_MAX = 2 ** 64 - 1
ADDRESS = "0x" + "ab" * 20
SIGNATURE = "0x" + "cd" * 65
# A DER signature of ECDSA secp384r1 at its longest, 104 bytes.
DER = "ef" * 104


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def time_answer():
    """A validator's time answer at its widest: one JSON object of six keys,
    t and block at the most of a 64-bit unsigned integer."""
    return ('{"validator":"%s","node":"%s","nonce":"0x%s","t":%d,"block":%d,"sig":"%s"}'
            % (ADDRESS, ADDRESS, "12" * 32, U64_MAX, U64_MAX, SIGNATURE))


def capability_text():
    """capability.etny at its widest: the v2 record line of
    capability_record.py line, its DER hex and the platform line of
    integration_record.py platform_line, the cpu model 63 characters."""
    line = "|".join(["etny-cu", "v2", f"{UINT256_MAX}:{ADDRESS}", ADDRESS, str(U64_MAX), str(U64_MAX), ADDRESS,
                     "0x" + "12" * 32, "0x" + "34" * 32, str(U64_MAX), str(U64_MAX), SIGNATURE, SIGNATURE,
                     f"heap={'9' * 13}G;workers={U64_MAX}"])
    return f"{line}\n{DER}\nplatform|cpu={'m' * 63}|cores={U64_MAX}|mhz={U64_MAX}\n"


WIDEST = {
    "context_test.etny": (b"Trusted zone status:success. Block number:" + str(U64_MAX).encode(),
                          utils.CONTEXT_TEST_OBJECT_MAX_BYTES, 62),
    "capability.etny": (capability_text().encode(), utils.CAPABILITY_OBJECT_MAX_BYTES, 1090),
    "capability.time.etny": (f"{time_answer()}\n{time_answer()}\n".encode(), utils.CAPABILITY_TIME_OBJECT_MAX_BYTES,
                             766),
}


@pytest.mark.parametrize("name", WIDEST)
def test_each_bound_holds_the_widest_object_the_released_writers_make(name):
    widest, bound, stated = WIDEST[name]
    assert len(widest) == stated <= bound


def test_the_widest_objects_are_taken_by_the_agents_readers():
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
    storage.api_up = True
    storage.provide = lambda cid: None
    storage.executor = SimpleNamespace(submit=(lambda work: work()) if queued is None else queued.append)
    pins = []

    def add_file_raw(path, name="blob"):
        data = Path(path).read_bytes()
        pins.append((name, data))
        return utils.unixfs_cid(data)

    storage.add_file_raw = add_file_raw
    return storage, pins


def integration_node(agent, monkeypatch, tmp_path, objects):
    """(node, client): test_enclave_compose_runs's recorded node whose
    integration test runs to its end on the tree TREE, its enclave having
    written `objects` into the integration bucket of the agent's
    SwiftStreamService over a client stand-in."""
    node, calls = recorded_node(agent, monkeypatch, tmp_path)

    def download_many(hashes, kind, attempts, delay, **bounds):
        if hashes == [TREE_COMPOSE]:
            (tmp_path / TREE_COMPOSE).write_text(COMPOSE)
        return True

    client = Client({INTEGRATION: dict(objects)})
    node.build_prerequisites_integration_test = lambda bucket_name, order_id, compose, deadline: (
        node._EtnyPoXNode__write_order_compose(order_id, compose, TEST_STORE))
    node.wait_for_enclave_v2 = lambda bucket_name, object_name, timeout: True
    node.storage = SimpleNamespace(download_many=download_many)
    node.swift_stream_service = store_over(client)
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (TREE, TREE_COMPOSE)
    return node, client


@pytest.mark.parametrize("read", ["past its bound", "not answered"])
def test_a_tests_object_past_its_bound_judges_its_image_and_one_the_store_does_not_give_judges_nothing(
        agent, monkeypatch, tmp_path, caplog, read):
    widest, bound, _ = WIDEST["context_test.etny"]
    node, client = integration_node(agent, monkeypatch, tmp_path, {
        "context_test.etny": past(widest, bound) if read == "past its bound" else widest})
    if read == "not answered":
        client.failing[("get_object", "context_test.etny")] = ConnectionError("no answer")
    with caplog.at_level(logging.WARNING):
        assert node._EtnyPoXNode__run_integration_test(IMAGE) is None
    assert node._EtnyPoXNode__test_judged == ((TREE, TREE_COMPOSE) if read == "past its bound" else None)
    assert [m for m in caplog.messages if m.startswith(f"Integration test of {IMAGE}")] == [
        f"Integration test of {IMAGE} produced no result: this platform does not run it." if read == "past its bound"
        else f"Integration test of {IMAGE} produced no result: the object store gave no answer to the read of "
             f"context_test.etny, which its enclave wrote."]
    assert INTEGRATION not in client.buckets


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
