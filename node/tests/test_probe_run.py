"""The node's memory probe run (MATCHING-SYNC-PLAN.md B02; OD17 A, OD20 A,
OD22 A; pox-smart-contract-litvm spec/bench-record.json inputs, session,
identity, read at SPEC_COMMIT by tests/litvm_spec.py; the module
skips where no checkout holds the commit): probe_run finds a size's probe in the newest
ECImageRegistryV4 default release that lists the size and the image the
registry holds under the size's name, tries the listed sizes largest first
and keeps the first admitted record, and writes only the node's three
inputs to the integration bucket's .env; etny-node.py runs it on a network
that names a ValidatorRegistry and the probe's name, beside a trustedzone
record, whatever its pricing, in
the task slot after the integration tests, never while an order holds the
slot or a claim can be approved, waits while docker holds no registry image,
keeps the admitted record, backs off on the same claim after a run that
admits none, and leaves tests_settled to the tests. A run takes the
integration test's road: its compose fetched within the compose's bound and
held to the form, its tree within ORDER_TREE_MAX_BYTES, both within
ORDER_FETCH_SECONDS, the bucket prepared by the agent's own steps with the
probe's .env, the compose the agent writes, with EDMM off and the memory
limit of the size, started within
ORDER_START_SECONDS, both objects read within 4,096 and 1,024 bytes before
the bucket is removed; a compose outside the form, a tree past its bound
and a start that fails end it, the environment and the bucket removed where
it had taken the slot. A size that was not started or not judged (a read, a
fetch, a store step, the start that failed, a wait whose last look the store
did not answer) ends the search where a record of its size or of a larger
one stands, and that record stands on; it is passed over where none does, as
one whose enclave did not pass is, and the sizes above the smaller one's
record are tried again after the backoff, their fetches within 600 s
together. The fetches, docker and the store are stand-ins."""
import contextlib
import importlib.util
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from web3 import exceptions

import bench_record
import capability
import compose_form
import probe_run
import utils
from litvm_spec import module_specs, spec_json
from test_order_bucket import Client, s3_error, store_over

NODE = Path(__file__).resolve().parents[1]
BENCH = module_specs("bench-record.json")
LISTED = b"\x11" * 32
NONE = b"\x00" * 32
PATTERN = "ecld-probe-amoy-{size}g"


class Registry:
    """An ECImageRegistryV4 stand-in: `releases` lists, per release index,
    {size: measurement}; `images` maps a name to (hash, cert, compose)."""

    def __init__(self, releases, images):
        self.releases = releases
        self.images = images
        self.read = []

    def defaultReleaseCount(self):
        return len(self.releases)

    def probeMrenclave(self, index, size):
        self.read.append((index, size))
        return self.releases[index].get(size, NONE)

    def getLatestTrustedZoneImageCertPublicKey(self, name, version):
        if name not in self.images:
            raise exceptions.ContractLogicError("execution reverted")
        return list(self.images[name])


def latest_of(registry):
    def latest(name):
        try:
            return tuple(registry.getLatestTrustedZoneImageCertPublicKey(name, "v3"))
        except exceptions.ContractLogicError:
            return None
    return latest


def test_a_sizes_name_is_the_pattern_with_the_size():
    assert probe_run.probe_image_name(PATTERN, 2) == "ecld-probe-amoy-2g"
    assert probe_run.probe_image_name("", 2) is None
    assert probe_run.probe_image_name("ecld-probe", 2) is None


def test_the_newest_release_listing_the_size_is_taken():
    registry = Registry([{2: LISTED}, {2: b"\x22" * 32, 4: b"\x44" * 32}, {4: b"\x55" * 32}], {})
    assert probe_run.newest_release_listing(3, registry.probeMrenclave, 2) == (1, b"\x22" * 32)
    assert probe_run.newest_release_listing(3, registry.probeMrenclave, 4) == (2, b"\x55" * 32)
    assert probe_run.newest_release_listing(3, registry.probeMrenclave, 8) is None
    assert probe_run.newest_release_listing(0, registry.probeMrenclave, 2) is None


def test_a_probe_is_found_with_a_listed_release_and_a_registered_image():
    images = {"ecld-probe-amoy-2g": ("QmProbe2", BENCH["probeKey"]["publicKeyPem"], "QmCompose2"),
              "ecld-probe-amoy-8g": ("QmProbe8", "", "QmCompose8")}
    registry = Registry([{2: LISTED, 8: LISTED}, {2: b"\x22" * 32}], images)
    found = probe_run.find_probe(2, PATTERN, registry.defaultReleaseCount, registry.probeMrenclave, latest_of(registry))
    assert found == probe_run.ProbeImage(2, 1, b"\x22" * 32, "ecld-probe-amoy-2g", "QmProbe2",
                                         BENCH["probeKey"]["publicKeyPem"], "QmCompose2")
    # A size no release lists, a name the registry holds no image under, an
    # image without a certificate and no name are not found.
    assert probe_run.find_probe(4, PATTERN, registry.defaultReleaseCount, registry.probeMrenclave,
                                latest_of(registry)) is None
    assert probe_run.find_probe(8, PATTERN, registry.defaultReleaseCount, registry.probeMrenclave,
                                latest_of(registry)) is None
    assert probe_run.find_probe(2, "", registry.defaultReleaseCount, registry.probeMrenclave,
                                latest_of(registry)) is None


def test_the_sizes_are_tried_largest_first_up_to_the_memory_figure():
    assert probe_run.sizes_to_try(60) == [32, 16, 8, 4, 2, 1]
    assert probe_run.sizes_to_try(64) == [64, 32, 16, 8, 4, 2, 1]
    assert probe_run.sizes_to_try(0) == []


def test_the_env_holds_the_three_node_values_and_no_session_value():
    env = probe_run.probe_env("0x470D8B388f4a0AE6bD512b74038c7e87957bb8FE", 37 * 2**30, 1024)
    assert env == {"ETNY_NODE_ADDRESS": "0x470d8b388f4a0ae6bd512b74038c7e87957bb8fe",
                   "ETNY_STORAGE_FREE_BYTES": 37 * 2**30, "ETNY_EPC_MIB": 1024}
    for key in env:
        assert key in BENCH["inputs"]["bucketEnv"]
    assert not set(env) & set(BENCH["session"]["values"])


def probe(size):
    return probe_run.ProbeImage(size, 0, LISTED, f"ecld-probe-amoy-{size}g", f"QmProbe{size}", "cert", "QmCompose")


# The fetches' seconds of a run beside no record that stands.
FETCHES = probe_run.FetchSeconds([2], None, 3600)


def test_the_largest_size_that_admits_a_record_is_kept():
    ran, logged = [], []
    found = {32: None, 16: probe(16), 8: probe(8), 4: probe(4)}
    outcomes = {16: None, 8: ("p8", "t8"), 4: ("p4", "t4")}

    def admit(p, objects):
        return ({"size": p.size}, None) if p.size == 4 else (None, "share: x")
    result = probe_run.run_largest([32, 16, 8, 4], found.get, lambda p: ran.append(p.size) or outcomes[p.size], admit,
                                   None, logged.append)
    assert result == (probe(4), {"size": 4}, None)
    assert ran == [16, 8, 4] and len(logged) == 3
    assert probe_run.run_largest([], found.get, None, None, None, logged.append) == (None, None, None)


@pytest.mark.parametrize("stands, tried", [(None, [32, 16, 8]), (4, [32, 16, 8]), (16, [32, 16]), (32, [32]),
                                           (64, [32])])
def test_sizes_not_judged_are_passed_over_down_to_the_size_of_the_record_that_stands(stands, tried):
    """Every size but the 8 GiB one not judged; the 16 GiB record that
    stands is measured again at its own size and at no smaller one."""
    ran, logged = [], []

    def run(p):
        ran.append(p.size)
        if p.size != 8:
            raise probe_run.ProbeNotJudged(f"probe {p.size} GiB: not fetched")
        return "probe", "time"

    def search():
        return probe_run.run_largest([32, 16, 8, 4], probe, run, lambda p, objects: ({"size": p.size}, None),
                                     lambda: stands, logged.append)
    if 8 in tried:
        assert search() == (probe(8), {"size": 8}, 32)
    else:
        with pytest.raises(probe_run.ProbeNotJudged) as raised:
            search()
        assert str(raised.value) == f"probe {tried[-1]} GiB: not fetched"
    assert ran == tried
    assert logged == [f"Not judged: probe {size} GiB: not fetched; no bench record of {size} GiB or more stands, and "
                      f"the search goes on below the size" for size in (tried[:-1])]


# ----------------------------------------------------------- etny-node.py

@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ADVERTISED = ("ecld-nodenithy-amoy", {"gflops": 250, "sig_der_hex": "3065ab"})


def probe_node(agent, monkeypatch, tmp_path, registry="0x" + "70" * 20, pattern=PATTERN, advertised=ADVERTISED):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    node._EtnyPoXNode__matching = None
    node._EtnyPoXNode__network = "polygon_amoy"
    node._EtnyPoXNode__network_config = SimpleNamespace(probe_image=pattern, epc_mib=0, name="polygon_amoy",
                                                        chain_id=80002, contract_address="0x" + "b8" * 20)
    node._EtnyPoXNode__bench_store = bench_record.BenchStore(tmp_path / "bench.json")
    node._EtnyPoXNode__probe_retry = (0, 0.0)
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__integration_images = []
    node._EtnyPoXNode__last_registry_check_at = agent.time.monotonic()
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__validator_registry_address", lambda self: registry)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__advertised_record", lambda self: advertised)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__offer_figures",
                        lambda self: SimpleNamespace(memory_gib=20, storage_gib=100))
    # Docker holds the registry image (held_registry_image).
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds=None: "sha256:" + "a" * 64)
    return node


@pytest.mark.parametrize("changes, due", [
    ({}, True),
    ({"registry": ""}, False),
    ({"pattern": ""}, False),
    ({"advertised": None}, False),
])
def test_the_probe_is_due_only_on_a_cas_network_with_a_name_and_a_trustedzone_record(
        agent, monkeypatch, tmp_path, changes, due):
    node = probe_node(agent, monkeypatch, tmp_path, **changes)
    assert node._EtnyPoXNode__probe_due(1_800_000_000, 0.0) is due


def test_the_probe_is_not_due_while_the_stored_record_stands_or_the_backoff_runs(agent, monkeypatch, tmp_path):
    node = probe_node(agent, monkeypatch, tmp_path)
    record = {"t0": 1_799_999_980, "t1": 1_800_000_000, "size": 2}
    node._EtnyPoXNode__bench_store.put(record, "QmProbe2", 1_800_000_000)
    assert node._EtnyPoXNode__probe_due(1_800_000_100, 0.0) is False
    assert node._EtnyPoXNode__probe_due(1_800_000_000 + 7 * 86400 - 86400, 0.0) is True
    node._EtnyPoXNode__probe_retry = (1, 600.0)
    assert node._EtnyPoXNode__probe_due(1_800_000_000 + 7 * 86400, 599.0) is False


def test_the_probe_fetches_its_files_then_takes_the_slot_and_gives_way_while_an_order_holds_it(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    objects = {"probe.2.etny": b"line\nsig\nplatform\n", "probe.time.2.etny": b"a\nb\n"}
    node, events = run_node(agent, monkeypatch, tmp_path, objects=objects)
    monkeypatch.setattr(agent, "_order_looks", {})
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__mark_stale_integration_tests", lambda self, images: set())
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe", lambda self, size: probe(2) if size == 2
                        else None)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__admit_bench_record", lambda self, p, objects, advertised: (
        {"size": 2, "encmem": 2, "custorage": 37, "epc": 1024, "t0": 1, "t1": 2}, None))
    # The slot held by another network's order: the files fetched, the slot
    # tried, not waited for, nothing started and the backoff as it stands.
    slots = []
    monkeypatch.setattr(agent, "try_acquire_task_slot", lambda name: slots.append(("try", name)) and False)
    node._EtnyPoXNode__maybe_retry_integration_tests()
    assert events == fetched(agent) and slots == [("try", "polygon_amoy")]
    assert node._EtnyPoXNode__probe_retry == (0, 0.0) and node._EtnyPoXNode__bench_store.entry is None
    assert "The memory probe gives way: the task slot is held by another network" in caplog.text
    events.clear()
    slots.clear()
    monkeypatch.setattr(agent, "try_acquire_task_slot", lambda name: slots.append(("try", name)) or True)
    monkeypatch.setattr(agent, "release_task_slot", lambda name: slots.append(("release", name)))
    node._EtnyPoXNode__maybe_retry_integration_tests()
    assert slots == [("try", "polygon_amoy"), ("release", "polygon_amoy")]
    starts = [event for event in events if event[0] == "start"]
    assert events[:2] == fetched(agent) and len(starts) == 1 and events[-1] == ("removed", agent.INTEGRATION_BUCKET)
    assert node._EtnyPoXNode__bench_store.entry["size"] == 2


def test_an_admitted_record_is_stored_and_a_run_admitting_none_backs_off_on_the_same_claim(agent, monkeypatch,
                                                                                         tmp_path):
    node = probe_node(agent, monkeypatch, tmp_path)
    claims, tried = [], []
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe", lambda self, size: probe(size))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__run_probe",
                        lambda self, p, claim, fetches: claims.append(claim) or ("probe", "time"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__admit_bench_record",
                        lambda self, p, objects, advertised: tried.append(p.size) or (None, "share: refused"))
    node._EtnyPoXNode__run_probe_if_due()
    # The memory figure 20 GiB: sizes 16 down to 1, each refused.
    assert tried == [16, 8, 4, 2, 1] and set(claims) == {1024}
    assert node._EtnyPoXNode__bench_store.entry is None
    failures, due_at = node._EtnyPoXNode__probe_retry
    assert failures == 1 and due_at > agent.time.monotonic() + agent.INTEGRATION_TEST_RETRY_MIN_SECONDS - 5
    node._EtnyPoXNode__probe_retry = (1, 0.0)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__admit_bench_record",
                        lambda self, p, objects, advertised: ({"size": p.size, "encmem": p.size, "custorage": 37,
                                                               "epc": 1024, "t0": 1, "t1": 2}, None)
                        if p.size == 8 else (None, "share: refused"))
    node._EtnyPoXNode__run_probe_if_due()
    assert node._EtnyPoXNode__bench_store.entry["size"] == 8
    assert node._EtnyPoXNode__bench_store.entry["image_hash"] == "QmProbe8"
    assert node._EtnyPoXNode__probe_retry == (0, 0.0)


def test_an_unreadable_claim_runs_no_probe(agent, monkeypatch, tmp_path):
    node = probe_node(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (None, "no EPC"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe",
                        lambda self, size: pytest.fail("a probe was looked for"))
    node._EtnyPoXNode__run_probe_if_due()
    assert node._EtnyPoXNode__probe_retry[0] == 1


# A probe's registered compose in the form (compose_form) and one outside it,
# a service of the developer's own.
PROBE_COMPOSE = ("services:\n  etny-securelock:\n    image: localhost:5000/etny-securelock\n"
                 "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n"
                 "networks:\n  ethernity:\n    external: true\n")
OUTSIDE_COMPOSE = PROBE_COMPOSE.replace("networks:", "  web:\n    image: localhost:5000/web\nnetworks:")
PROBE_ADDRESS = "0x470D8B388f4a0AE6bD512b74038c7e87957bb8FE"


class ProbeStore:
    """The object store of a probe run: the objects the probe wrote, held to
    the bound each read names as SwiftStreamService.read_object holds them;
    each call is appended to `events`, an upload with its file's bytes."""

    def __init__(self, events, objects):
        self.events = events
        self.objects = objects

    @contextlib.contextmanager
    def within(self, deadline):
        yield

    def delete_bucket(self, bucket):
        self.events.append(("delete_bucket", bucket))
        return True, ""

    def create_bucket(self, bucket):
        self.events.append(("create_bucket", bucket))
        return True, ""

    def upload_file(self, bucket, name, path):
        self.events.append(("upload_file", bucket, name, Path(path).read_bytes()))
        return True, ""

    def read_object(self, bucket, name, max_bytes, path=None):
        self.events.append(("read_object", bucket, name, max_bytes))
        if name not in self.objects:
            return False, "is not in the bucket"
        if len(self.objects[name]) > max_bytes:
            return False, f"holds more than {max_bytes} bytes"
        return True, self.objects[name]


def run_node(agent, monkeypatch, tmp_path, compose=PROBE_COMPOSE, objects=None, written=True, tree_bound=False,
             start_failure=None):
    """(node, events): a probe_node whose fetches, object store, docker
    steps, enclave wait and removals are stand-ins appending to `events`:
    the compose `compose` stored as fetched, the tree fetched or past its
    bound (`tree_bound`), the store holding `objects`, the start raising
    EnclaveFailed(`start_failure`) where given and the wait answering
    `written`. The bucket's preparation is the agent's own
    (build_prerequisites_integration_test)."""
    node = probe_node(agent, monkeypatch, tmp_path)
    base = tmp_path / "base"
    base.mkdir()
    events = []
    node._EtnyPoXNode__address = PROBE_ADDRESS
    node._EtnyPoXNode__number_of_cpus = 8
    node._EtnyPoXNode__pox_is_20 = True
    node.cache_config = SimpleNamespace(base_path=base)

    def download_many(hashes, kind, attempts, delay, artefacts=False, deadline=None, limit=None):
        events.append(("download_many", tuple(hashes), kind, limit.bound, round(deadline - agent.time.monotonic())))
        for cid in hashes:
            (base / cid).write_bytes(compose.encode())
        return True

    def fetch_tree(self, image_hash, attempts, delay, deadline=None, limit=None):
        events.append(("tree", image_hash, limit.bound, round(deadline - agent.time.monotonic())))
        if tree_bound:
            raise utils.BoundReached(image_hash, limit.refusal)
        return True

    def start(self, image_hash, values, deadline, trustedzones=()):
        events.append(("start", image_hash, sorted(values.services), self.order_docker_compose_file,
                       round(deadline - agent.time.monotonic())))
        if start_failure is not None:
            raise agent.EnclaveFailed(start_failure)

    node.storage = SimpleNamespace(download_many=download_many)
    node.swift_stream_service = ProbeStore(events, objects or {})
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__fetch_image_tree", fetch_tree)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__start_enclave_environment", start)
    monkeypatch.setattr(agent.EtnyPoXNode, "wait_for_enclave_v2", lambda self, bucket, name, timeout: (
        events.append(("wait", bucket, name, timeout)) or written))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__clean_up_integration_test",
                        lambda self: events.append(("removed", self.integration_bucket_name)))
    monkeypatch.setattr(agent, "object_store_up", lambda logger, timeout: events.append(("object store up",)))
    monkeypatch.setattr(agent, "remove_enclave_environment",
                        lambda logger, names=(), deadline=None: events.append(("environment removed",)))
    monkeypatch.setattr(agent, "_buckets_unprepared", {})
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_storage_bytes", staticmethod(lambda path: (500, 37 * 2**30)))
    return node, events


def fetched(agent, compose=PROBE_COMPOSE):
    """The events of the probe's two fetches: its compose as a file within
    the compose's bound, its tree within ORDER_TREE_MAX_BYTES, both ending
    ORDER_FETCH_SECONDS from the run's begin."""
    return [("download_many", ("QmCompose",), utils.FILE_KIND, compose_form.COMPOSE_MAX_BYTES + 1,
             agent.ORDER_FETCH_SECONDS),
            ("tree", "QmProbe2", agent.ORDER_TREE_MAX_BYTES, agent.ORDER_FETCH_SECONDS)]


def test_a_run_that_gives_a_record_runs_on_the_integration_tests_road(agent, monkeypatch, tmp_path, caplog):
    objects = {"probe.2.etny": b"line\nsig\nplatform\n", "probe.time.2.etny": b"a\nb\n"}
    node, events = run_node(agent, monkeypatch, tmp_path, objects=objects)
    caplog.set_level(logging.INFO)
    assert node._EtnyPoXNode__run_probe(probe(2), 1024, FETCHES) == ("line\nsig\nplatform\n", "a\nb\n")
    folder = Path(node.orders_dir()) / "probe_2"
    env = (folder / "etny-order-probe_2" / ".env").read_bytes()
    assert env == (f"ETNY_NODE_ADDRESS={PROBE_ADDRESS.lower()}\nETNY_STORAGE_FREE_BYTES={37 * 2**30}\n"
                   f"ETNY_EPC_MIB=1024\n").encode()
    assert events == fetched(agent) + [
        ("object store up",), ("environment removed",),
        ("delete_bucket", agent.INTEGRATION_BUCKET), ("create_bucket", agent.INTEGRATION_BUCKET),
        ("upload_file", agent.INTEGRATION_BUCKET, ".env", env),
        ("start", "QmProbe2", ["etny-securelock", "etny-trustedzone"], str(folder / "docker-compose.yml"),
         agent.ORDER_START_SECONDS),
        ("wait", agent.INTEGRATION_BUCKET, "probe.2.etny", agent.INTEGRATION_TEST_SECONDS),
        ("read_object", agent.INTEGRATION_BUCKET, "probe.2.etny", 4096),
        ("read_object", agent.INTEGRATION_BUCKET, "probe.time.2.etny", 1024),
        ("removed", agent.INTEGRATION_BUCKET)]
    assert (agent.CAPABILITY_OBJECT_MAX_BYTES, agent.CAPABILITY_TIME_OBJECT_MAX_BYTES) == (4096, 1024)
    written = (folder / "docker-compose.yml").read_text()
    assert "localhost:5000/etny-trustedzone" in written and "restart: on-failure:20" in written
    assert '"SCONE_EDMM_MODE=disable"' in written and "memory: 4G" in written
    assert node._EtnyPoXNode__compose_limited is True
    assert "Probe 2 GiB (ecld-probe-amoy-2g): image QmProbe2, compose QmCompose" in caplog.text


def not_judged(agent, monkeypatch, node):
    """Why the run of the 2 GiB probe, which takes the task slot itself, ends
    with its size not judged."""
    monkeypatch.setattr(agent, "_order_looks", {})
    with pytest.raises(agent.ProbeNotJudged) as raised:
        node._EtnyPoXNode__run_probe_own_slot(probe(2), 1024, FETCHES)
    assert agent.get_task_running_on() is None
    return str(raised.value)


def test_a_compose_outside_the_form_runs_no_probe(agent, monkeypatch, tmp_path):
    node, events = run_node(agent, monkeypatch, tmp_path, compose=OUTSIDE_COMPOSE)
    assert not_judged(agent, monkeypatch, node) == ("probe 2 GiB: its registered compose is not in the form "
                                                    f"({compose_form.RULES['service-name']})")
    assert events == fetched(agent)[:1]
    assert not Path(node.orders_dir()).exists()


def test_a_tree_past_its_bound_runs_no_probe(agent, monkeypatch, tmp_path):
    node, events = run_node(agent, monkeypatch, tmp_path, tree_bound=True)
    assert not_judged(agent, monkeypatch, node) == (f"probe 2 GiB: its registered image tree holds more than "
                                                    f"{agent.ORDER_TREE_MAX_BYTES} bytes")
    assert events == fetched(agent)


@pytest.mark.parametrize("objects, texts", [
    ({"probe.2.etny": b"x" * 4097, "probe.time.2.etny": b"a\nb\n"}, None),
    ({"probe.2.etny": b"line\n", "probe.time.2.etny": b"t" * 1025}, ("line\n", None)),
    ({"probe.time.2.etny": b"a\nb\n"}, None)],
    ids=["probe.2.etny past 4096 bytes", "probe.time.2.etny past 1024 bytes", "no probe.2.etny"])
def test_an_object_past_its_bound_is_taken_as_one_not_written(agent, monkeypatch, tmp_path, objects, texts):
    node, events = run_node(agent, monkeypatch, tmp_path, objects=objects)
    assert node._EtnyPoXNode__run_probe(probe(2), 1024, FETCHES) == texts
    assert [event[:3] for event in events if event[0] == "read_object"] == [
        ("read_object", agent.INTEGRATION_BUCKET, "probe.2.etny"),
        ("read_object", agent.INTEGRATION_BUCKET, "probe.time.2.etny")]
    assert events[-1] == ("removed", agent.INTEGRATION_BUCKET)


def test_a_start_that_fails_reads_no_object_and_removes_the_environment(agent, monkeypatch, tmp_path):
    failure = "the enclave containers did not start - docker answered no"
    node, events = run_node(agent, monkeypatch, tmp_path, start_failure=failure,
                            objects={"probe.2.etny": b"line\n", "probe.time.2.etny": b"a\nb\n"})
    assert not_judged(agent, monkeypatch, node) == f"probe 2 GiB: {failure}"
    assert [event[0] for event in events][-3:] == ["upload_file", "start", "removed"]


def probe_on_looks(agent, monkeypatch, tmp_path, looks, ends):
    """A run_node on a store whose look at probe.2.etny answers `looks` in
    their order, the last again and again: the code of an S3 error or an
    exception of the client's. The wait is the agent's own, as long as some
    ten looks; with `ends` the trustedzone's end is found after the first."""
    wait = agent.EtnyPoXNode.wait_for_enclave_v2
    node, events = run_node(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent.EtnyPoXNode, "wait_for_enclave_v2", wait)
    sleep, left = agent.time.sleep, list(looks)
    monkeypatch.setattr(agent.time, "sleep", lambda seconds: sleep(0.01))
    monkeypatch.setattr(agent, "INTEGRATION_TEST_SECONDS", 0.2)
    client = Client()

    def stat_object(bucket, name):
        answer = left.pop(0) if len(left) > 1 else left[0]
        raise s3_error(answer) if isinstance(answer, str) else answer
    client.stat_object = stat_object
    node.swift_stream_service = store_over(client)
    if ends:
        monkeypatch.setattr(agent, "ENCLAVE_CONTAINER_POLL_SECONDS", 0)
        monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__give_way", lambda self, taking=False: None)
        monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__enclave_failure",
                            lambda self: "the trustedzone ended with status 1")
    return node, events


@pytest.mark.parametrize("looks, ends", [
    (["InternalError"], False), ([requests.ConnectionError("no answer")], False),
    (["NoSuchKey", "InternalError"], False), (["NoSuchKey", "InternalError"], True)],
    ids=["an S3 error at each look", "no connection at each look", "an S3 error from the second look on",
         "the enclave ended and the look after it had no answer"])
def test_a_wait_whose_last_look_the_store_did_not_answer_judges_no_size(agent, monkeypatch, tmp_path, looks, ends):
    node, events = probe_on_looks(agent, monkeypatch, tmp_path, looks, ends)
    assert not_judged(agent, monkeypatch, node) == ("probe 2 GiB: the object store gave no answer on its "
                                                    "probe.2.etny at the wait's end")
    assert [event[0] for event in events][-2:] == ["start", "removed"]


@pytest.mark.parametrize("looks, ends", [(["InternalError", "NoSuchKey"], False), (["NoSuchKey"], True),
                                         (["InternalError", "NoSuchKey"], True)],
                         ids=["an S3 error at the first look alone", "the enclave ended",
                              "the enclave ended and an S3 error at the first look alone"])
def test_a_wait_whose_last_look_found_no_object_is_a_size_that_wrote_no_record(agent, monkeypatch, tmp_path, looks,
                                                                               ends):
    node, events = probe_on_looks(agent, monkeypatch, tmp_path, looks, ends)
    assert node._EtnyPoXNode__run_probe(probe(2), 1024, FETCHES) is None
    assert [event[0] for event in events][-2:] == ["start", "removed"]


# ------------------------ a larger size not judged, a smaller that would pass

BOTH = {f"probe.{kind}{size}.etny": b"line\n" for size in (16, 8) for kind in ("", "time.")}
BOTH_IMAGES = {ADVERTISED[0]: ("QmTrustedzone", "its cert", "QmItsCompose"),
               **{f"ecld-probe-amoy-{size}g": (f"QmProbe{size}", "cert", "QmCompose") for size in (16, 8)}}


def no_answer(*args):
    raise requests.ConnectionError("no answer")


def first_raises(monkeypatch, holder, name):
    """The method `name` of `holder` whose first call gives no answer."""
    made, calls = getattr(holder, name), []

    def asked(*args):
        calls.append(args)
        return no_answer() if len(calls) == 1 else made(*args)
    monkeypatch.setattr(holder, name, asked)


def larger_fails(agent, monkeypatch, node, registry, fails):
    """What fails of the 16 GiB probe's run, and why its run ends."""
    store = node.swift_stream_service
    if fails == "the image registry's read":
        first_raises(monkeypatch, registry, "defaultReleaseCount")
        return "the image registry was not read (no answer)"
    if fails == "the trustedzone's certificate":
        found, asked = registry.getLatestTrustedZoneImageCertPublicKey, []

        def latest(name, version):
            if name == ADVERTISED[0]:
                asked.append(name)
                if len(asked) == 1:
                    no_answer()
            return found(name, version)
        monkeypatch.setattr(registry, "getLatestTrustedZoneImageCertPublicKey", latest)
        return "the certificate of ecld-nodenithy-amoy was not read on the image registry (no answer)"
    if fails == "a validator's seat":
        first_raises(monkeypatch, agent.bench_record, "bench_record_from")
        return "the validator seat could not be read (no answer)"
    if fails in ("its tree's bound", "its tree's fetch"):
        def fetch_tree(self, image_hash, attempts, delay, deadline=None, limit=None):
            if image_hash != "QmProbe16":
                return True
            if fails == "its tree's bound":
                raise utils.BoundReached(image_hash, "its tree is past its bound")
            return False
        monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__fetch_image_tree", fetch_tree)
        return "its tree is past its bound" if fails == "its tree's bound" else \
            "its image could not be downloaded from IPFS"
    if fails == "its bucket":
        create, answers = store.create_bucket, [(False, "the store is full")]
        monkeypatch.setattr(store, "create_bucket", lambda bucket: answers.pop() if answers else create(bucket))
        return "the object store did not prepare the order's bucket ("
    if fails == "its start":
        start = agent.EtnyPoXNode._EtnyPoXNode__start_enclave_environment

        def starting(self, image_hash, values, deadline, trustedzones=()):
            if image_hash == "QmProbe16":
                raise agent.EnclaveFailed("docker answered no")
            start(self, image_hash, values, deadline, trustedzones)
        monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__start_enclave_environment", starting)
        return "docker answered no"
    if fails == "its wait's last look":
        monkeypatch.setattr(agent.EtnyPoXNode, "wait_for_enclave_v2",
                            lambda self, bucket, name, timeout: None if name == "probe.16.etny" else True)
        return "the object store gave no answer on its probe.16.etny at the wait's end"
    first_raises(monkeypatch, store, "read_object")
    return "its probe.16.etny was not read"


FAILS = ["the image registry's read", "the trustedzone's certificate", "a validator's seat", "its tree's bound",
         "its tree's fetch", "its bucket", "its start", "its wait's last look", "the read of what it wrote"]


def larger_stands(agent, monkeypatch, tmp_path, stored=16, age=0):
    """(node, events, registry): run_node with the probes of 16 and 8 GiB
    found in the image registry, each writing a record that is admitted, and
    the stored record of `stored` GiB, `age` seconds old (None: none), due
    for its re-measure."""
    node, events = run_node(agent, monkeypatch, tmp_path, objects=BOTH)
    registry = Registry([{16: LISTED, 8: LISTED}], BOTH_IMAGES)
    node._EtnyPoXNode__image_registry = SimpleNamespace(caller=lambda: registry)
    if stored is not None:
        node._EtnyPoXNode__bench_store.put({"size": stored, "encmem": stored, "t1": int(agent.time.time()) - age},
                                           f"QmProbe{stored}", 1)
    node._EtnyPoXNode__is_seated = lambda address: True
    monkeypatch.setattr(agent, "_order_looks", {})
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__probe_due", lambda self, now, monotonic: True)
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.bench_record, "bench_record_from", lambda etny, time_etny, size, *rest: (
        {"size": size, "encmem": size, "custorage": 37, "epc": 1024, "t0": 1, "t1": 2}, None))
    return node, events, registry


@pytest.mark.parametrize("fails", FAILS)
def test_a_larger_size_that_was_not_judged_leaves_its_standing_record_and_no_smaller_one_is_tried(
        agent, monkeypatch, tmp_path, caplog, fails):
    node, events, registry = larger_stands(agent, monkeypatch, tmp_path)
    why = larger_fails(agent, monkeypatch, node, registry, fails)
    node._EtnyPoXNode__run_probe_if_due()
    store = node._EtnyPoXNode__bench_store
    assert (store.entry["size"], store.entry["image_hash"], store.entry["passed_at"]) == (16, "QmProbe16", 1)
    assert any(m.startswith(f"The memory probe failed: probe 16 GiB: {why}") for m in caplog.messages)
    assert node._EtnyPoXNode__probe_retry[0] == 1 and agent.get_task_running_on() is None
    assert not [event for event in events if "QmProbe8" in event]


@pytest.mark.parametrize("stored, age", [(None, 0), (8, 0), (16, capability.CU_TTL_SECONDS)],
                         ids=["no record", "a record of the smaller size", "the larger size's record expired"])
@pytest.mark.parametrize("fails", FAILS)
def test_a_larger_size_that_was_not_judged_is_passed_over_where_no_record_of_its_size_stands(
        agent, monkeypatch, tmp_path, caplog, fails, stored, age):
    caplog.set_level(logging.INFO)
    node, events, registry = larger_stands(agent, monkeypatch, tmp_path, stored, age)
    why = larger_fails(agent, monkeypatch, node, registry, fails)
    node._EtnyPoXNode__run_probe_if_due()
    store = node._EtnyPoXNode__bench_store
    assert (store.entry["size"], store.entry["image_hash"]) == (8, "QmProbe8") and store.entry["passed_at"] > 1
    assert store.unjudged == 16
    assert node._EtnyPoXNode__probe_retry[0] == 1 and agent.get_task_running_on() is None
    line = [m for m in caplog.messages if m.startswith(f"Not judged: probe 16 GiB: {why}")]
    assert len(line) == 1 and line[0].endswith(
        "; no bench record of 16 GiB or more stands, and the search goes on below the size")
    assert [event[1] for event in events if event[0] == "start"][-1] == "QmProbe8"


@pytest.mark.parametrize("ends", ["its enclave ends", "its wait passes"])
def test_a_smaller_sizes_record_takes_the_standing_ones_place_where_the_larger_ones_enclave_did_not_pass(
        agent, monkeypatch, tmp_path, ends):
    node, events, _ = larger_stands(agent, monkeypatch, tmp_path)

    def wait(self, bucket, name, timeout):
        if name == "probe.16.etny":
            if ends == "its enclave ends":
                raise agent.EnclaveFailed("the trustedzone ended with status 1")
            return False
        return True
    monkeypatch.setattr(agent.EtnyPoXNode, "wait_for_enclave_v2", wait)
    node._EtnyPoXNode__run_probe_if_due()
    store = node._EtnyPoXNode__bench_store
    assert (store.entry["size"], store.entry["image_hash"]) == (8, "QmProbe8")
    assert node._EtnyPoXNode__probe_retry == (0, 0.0) and store.unjudged is None


# --------------------------- the sizes above a record that stands, tried again

def unserved_larger(agent, monkeypatch, tmp_path):
    """(node, events, served): a node with no bench record whose first run
    finds the 16 GiB probe's image served by nobody and stores the 8 GiB
    one's record; the run over, `served` holds the trees fetched from then
    on, and the node's own question whether the probe is due is asked."""
    due = agent.EtnyPoXNode._EtnyPoXNode__probe_due
    node, events, _ = larger_stands(agent, monkeypatch, tmp_path, stored=None)
    served = {"QmProbe8"}

    def fetch_tree(self, image_hash, attempts, delay, deadline=None, limit=None):
        events.append(("tree", image_hash, limit.bound, round(deadline - agent.time.monotonic())))
        return image_hash in served
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__fetch_image_tree", fetch_tree)
    monkeypatch.setattr(agent.bench_record, "bench_record_from", lambda etny, time_etny, size, *rest: (
        {"size": size, "encmem": size, "custorage": 37, "epc": 1024, "t0": 1, "t1": int(agent.time.time())}, None))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__probe_due", due)
    node._EtnyPoXNode__run_probe_if_due()
    store = node._EtnyPoXNode__bench_store
    assert (store.entry["size"], store.unjudged) == (8, 16)
    return node, events, served


def probe_due_again(agent, node):
    """The probe due once its backoff is over, and not before; the backoff
    over from here on."""
    now, (failures, due_at) = agent.time.time(), node._EtnyPoXNode__probe_retry
    due = node._EtnyPoXNode__probe_due
    assert not due(now, due_at - 1) and due(now, due_at)
    node._EtnyPoXNode__probe_retry = (failures, 0.0)


@pytest.mark.parametrize("again", ["the same process", "a process started again"])
def test_a_larger_size_not_judged_is_tried_again_after_the_backoff_while_the_smaller_ones_record_stands_unmeasured(
        agent, monkeypatch, tmp_path, caplog, again):
    caplog.set_level(logging.INFO)
    node, events, served = unserved_larger(agent, monkeypatch, tmp_path)
    entry, minimum = node._EtnyPoXNode__bench_store.entry, agent.INTEGRATION_TEST_RETRY_MIN_SECONDS
    assert ("The memory probe did not judge 16 GiB (1 time(s)): the bench record of 8 GiB stands, and the sizes above "
            "it alone are tried again in 10 min") in caplog.messages
    failures, due_at = node._EtnyPoXNode__probe_retry
    assert failures == 1 and minimum - 5 < due_at - agent.time.monotonic() <= minimum
    probe_due_again(agent, node)
    if again == "a process started again":
        node._EtnyPoXNode__bench_store = bench_record.BenchStore(tmp_path / "bench.json")
        node._EtnyPoXNode__probe_retry = (0, 0.0)
        failures = 0
    events.clear()
    node._EtnyPoXNode__run_probe_if_due()
    store = node._EtnyPoXNode__bench_store
    assert [event[:2] for event in events] == [("download_many", ("QmCompose",)), ("tree", "QmProbe16")]
    assert store.entry == entry and node._EtnyPoXNode__probe_retry[0] == failures + 1
    assert node._EtnyPoXNode__probe_retry[1] - agent.time.monotonic() > minimum * 2 ** failures - 5
    probe_due_again(agent, node)
    served.add("QmProbe16")
    events.clear()
    node._EtnyPoXNode__run_probe_if_due()
    assert [event[1] for event in events if event[0] == "start"] == ["QmProbe16"]
    assert (store.entry["size"], store.entry["image_hash"], store.unjudged) == (16, "QmProbe16", None)
    assert node._EtnyPoXNode__probe_retry == (0, 0.0)
    assert not node._EtnyPoXNode__probe_due(agent.time.time(), agent.time.monotonic())
    assert bench_record.BenchStore(tmp_path / "bench.json").entry == store.entry


@pytest.mark.parametrize("ends", ["its enclave wrote nothing", "the run raises", "it gives way"])
def test_a_run_of_the_sizes_above_the_record_that_admits_none_leaves_the_record_and_takes_out_what_it_judged(
        agent, monkeypatch, tmp_path, caplog, ends):
    caplog.set_level(logging.INFO)
    node, events, served = unserved_larger(agent, monkeypatch, tmp_path)
    entry = node._EtnyPoXNode__bench_store.entry
    probe_due_again(agent, node)
    served.add("QmProbe16")

    def wait(self, bucket, name, timeout):
        if ends == "its enclave wrote nothing":
            return False
        raise OSError("disk") if ends == "the run raises" else agent.GaveWay("order 7 of the node appeared")
    monkeypatch.setattr(agent.EtnyPoXNode, "wait_for_enclave_v2", wait)
    events.clear()
    node._EtnyPoXNode__run_probe_if_due()
    store, failures = node._EtnyPoXNode__bench_store, node._EtnyPoXNode__probe_retry[0]
    assert [event[1] for event in events if event[0] == "start"] == ["QmProbe16"]
    judged = ends == "its enclave wrote nothing"
    assert store.entry == dict(entry, unjudged=None if judged else 16)
    assert failures == {"its enclave wrote nothing": 0, "the run raises": 2, "it gives way": 1}[ends]
    assert ("The memory probe judged each size above 8 GiB and admitted no record of one: the bench record of 8 GiB "
            "stands" in caplog.messages) is judged
    assert node._EtnyPoXNode__probe_due(agent.time.time(), agent.time.monotonic()) is (ends == "it gives way")


def test_a_record_due_for_its_re_measure_is_measured_again_beside_a_larger_size_not_judged(agent, monkeypatch,
                                                                                         tmp_path):
    node, events, served = unserved_larger(agent, monkeypatch, tmp_path)
    store = node._EtnyPoXNode__bench_store
    store.entry["passed_at"] = 1
    probe_due_again(agent, node)
    events.clear()
    node._EtnyPoXNode__run_probe_if_due()
    assert [event[1] for event in events if event[0] == "tree"] == ["QmProbe16", "QmProbe8"]
    assert store.entry["passed_at"] > 1 and (store.entry["size"], store.unjudged) == (8, 16)


def test_the_sizes_above_the_record_share_their_seconds_and_each_other_size_has_its_own():
    fetches = probe_run.FetchSeconds([64, 32, 16, 8, 4], 16, 3600)
    assert [fetches.of(size) for size in (64, 16, 8, 4)] == [300, 3600, 3600, 3600]
    fetches.took(64, 20)
    assert fetches.of(32) == 580
    fetches.took(32, 590)
    fetches.took(16, 1000)
    assert fetches.of(32) == 0.0 and fetches.of(16) == 3600
    alone = probe_run.FetchSeconds([64, 32], None, 3600)
    alone.took(64, 3600)
    assert alone.of(32) == 3600


@pytest.mark.parametrize("took, seconds", [(None, [300, 300]), (20, [300, 580])],
                         ids=["the first served by nobody", "the first fetched in 20 s"])
def test_two_sizes_above_the_record_that_stands_are_fetched_within_600_s_together(agent, monkeypatch, tmp_path, took,
                                                                                 seconds):
    """The 32 and the 16 GiB probe beside the 8 GiB record, which is due for
    its re-measure: each fetch of a tree takes `took` seconds, or as long as
    it may."""
    node, events, registry = larger_stands(agent, monkeypatch, tmp_path, stored=8)
    registry.releases[0][32] = LISTED
    registry.images = dict(BOTH_IMAGES, **{"ecld-probe-amoy-32g": ("QmProbe32", "cert", "QmCompose")})
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__offer_figures",
                        lambda self: SimpleNamespace(memory_gib=40, storage_gib=100))
    clock, given = [5000.0], []
    monkeypatch.setattr(agent.time, "monotonic", lambda: clock[0])

    def fetch_tree(self, image_hash, attempts, delay, deadline=None, limit=None):
        left = deadline - clock[0]
        given.append((image_hash, left))
        if image_hash == "QmProbe8":
            return True
        clock[0] += left if took is None else took
        if took is None:
            raise utils.DeadlinePassed("its fetch: the deadline passed")
        return False
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__fetch_image_tree", fetch_tree)
    began = clock[0]
    node._EtnyPoXNode__run_probe_if_due()
    assert given == [("QmProbe32", seconds[0]), ("QmProbe16", seconds[1]), ("QmProbe8", agent.ORDER_FETCH_SECONDS)]
    assert clock[0] - began == (600 if took is None else 40)
    store = node._EtnyPoXNode__bench_store
    assert (store.entry["size"], store.unjudged) == (8, 32)


def test_the_probe_waits_while_docker_holds_no_registry_image(agent, monkeypatch, tmp_path, caplog):
    node = probe_node(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds=None: None)
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: pytest.fail("the claim was read"))
    node._EtnyPoXNode__run_probe_if_due()
    failures, due_at = node._EtnyPoXNode__probe_retry
    assert failures == 0 and due_at > agent.time.monotonic() + agent.REGISTRY_TEST_WAIT_SECONDS - 5
    assert "The memory probe waits: docker holds no registry image" in caplog.text


@pytest.mark.parametrize("held, steps", [(False, ["environment down", "bucket deleted", "slot given back"]),
                                         (True, [])], ids=["the slot taken", "the slot another network's"])
@pytest.mark.parametrize("raised", [OSError("disk"), utils.DeadlinePassed("a step: the deadline passed")],
                         ids=["an OSError", "a deadline"])
def test_a_probe_that_raises_removes_its_environment_before_its_slot_is_given_back_and_nothing_without_it(
        agent, monkeypatch, tmp_path, held, steps, raised):
    """The removal through __clean_up_integration_test itself: the
    environment and the bucket of a run that had taken the slot; where the
    slot is another network's, its environment and its bucket stand."""
    node = probe_node(agent, monkeypatch, tmp_path)
    made = []
    node.integration_bucket_name = agent.INTEGRATION_BUCKET
    node.swift_stream_service = SimpleNamespace(within=lambda deadline: contextlib.nullcontext(),
                                                delete_bucket=lambda name: made.append("bucket deleted"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__enclave_environment_down",
                        lambda self: made.append("environment down"))
    monkeypatch.setattr(agent, "release_task_slot", lambda name: made.append("slot given back"))

    def run_probe(self, p, claim, fetches):
        self._EtnyPoXNode__run_slot_taken = not held
        raise raised
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__run_probe", run_probe)
    with pytest.raises(type(raised)):
        node._EtnyPoXNode__run_probe_own_slot(probe(2), 1024, FETCHES)
    assert made == steps and not node._EtnyPoXNode__run_slot_taken and not node._EtnyPoXNode__own_slot_run


def test_a_probe_that_raises_backs_off_and_removes_nothing_after_its_slot_was_given_back(agent, monkeypatch, tmp_path,
                                                                                         caplog):
    node = probe_node(agent, monkeypatch, tmp_path)
    removed = []
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe", lambda self, size: probe(size))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__run_probe",
                        lambda self, p, claim, fetches: (_ for _ in ()).throw(OSError("disk")))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__clean_up_integration_test",
                        lambda self: removed.append(True))
    node._EtnyPoXNode__run_probe_if_due()
    assert removed == [] and node._EtnyPoXNode__probe_retry[0] == 1
    assert "The memory probe failed: disk" in caplog.messages


@pytest.mark.parametrize("failure", [requests.ConnectionError("no answer"),
                                     exceptions.BadFunctionCallOutput("no answer")],
                         ids=["no connection", "the empty answer of an RPC without the registry's code"])
def test_a_registry_that_gives_no_answer_judges_no_size_and_admits_no_record(agent, monkeypatch, tmp_path, failure):
    """A read that fails is no answer on the size: neither that the registry
    holds no probe of it, nor that its record is not admitted."""
    node = probe_node(agent, monkeypatch, tmp_path)
    images = {"ecld-probe-amoy-2g": ("QmProbe2", "cert2", "QmCompose2")}

    def no_answer(*args):
        raise failure

    def raises(call, text):
        with pytest.raises(agent.ProbeNotJudged) as raised:
            call()
        assert str(raised.value) == text
    for name in ("defaultReleaseCount", "probeMrenclave", "getLatestTrustedZoneImageCertPublicKey"):
        registry = Registry([{2: LISTED}], images)
        monkeypatch.setattr(registry, name, no_answer)
        node._EtnyPoXNode__image_registry = SimpleNamespace(caller=lambda: registry)
        raises(lambda: node._EtnyPoXNode__find_probe(2), "probe 2 GiB: the image registry was not read (no answer)")
    monkeypatch.setattr(agent.bench_record, "bench_record_from", lambda *args: pytest.fail("a record was made"))
    raises(lambda: node._EtnyPoXNode__admit_bench_record(probe(2), ("probe", "time"), ADVERTISED),
           "probe 2 GiB: the certificate of ecld-nodenithy-amoy was not read on the image registry (no answer)")


def test_the_probe_alone_leaves_tests_settled_as_it_stands(agent, monkeypatch, tmp_path):
    node = probe_node(agent, monkeypatch, tmp_path)
    ran = []
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__run_probe_if_due", lambda self: ran.append(True))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__mark_stale_integration_tests", lambda self, images: set())
    monkeypatch.setattr(agent, "try_acquire_task_slot", lambda name: True)
    monkeypatch.setattr(agent, "release_task_slot", lambda name: None)
    monkeypatch.setattr(agent, "integration_tests_settled", {})
    node._EtnyPoXNode__maybe_retry_integration_tests()
    assert ran == [True] and not agent.tests_settled("polygon_amoy").is_set()


def test_the_registry_finds_the_newer_releases_probe_and_none_on_a_registry_before_v4(agent, monkeypatch, tmp_path):
    node = probe_node(agent, monkeypatch, tmp_path)
    images = {"ecld-probe-amoy-2g": ("QmProbe2", "cert2", "QmCompose2")}
    registry = Registry([{2: LISTED}, {2: b"\x22" * 32}], images)
    node._EtnyPoXNode__image_registry = SimpleNamespace(caller=lambda: registry)
    found = node._EtnyPoXNode__find_probe(2)
    assert (found.release, found.image_hash, found.cert) == (1, "QmProbe2", "cert2")
    assert node._EtnyPoXNode__find_probe(4) is None

    class Before:
        """A registry before V4: the calls of the bundled ABI revert."""
        def defaultReleaseCount(self):
            raise exceptions.ContractLogicError("execution reverted")

        def probeMrenclave(self, index, size):
            raise exceptions.ContractLogicError("execution reverted")

        def getLatestTrustedZoneImageCertPublicKey(self, name, version):
            return ["QmProbe2", "cert2", "QmCompose2"]
    node._EtnyPoXNode__image_registry = SimpleNamespace(caller=lambda: Before())
    assert node._EtnyPoXNode__find_probe(2) is None


def test_the_bundled_registry_abi_holds_the_v4_release_reads():
    abi = json.loads((NODE / "image_registry.abi").read_text())
    names = {e.get("name"): e for e in abi}
    assert [i["type"] for i in names["probeMrenclave"]["inputs"]] == ["uint256", "uint8"]
    assert names["probeMrenclave"]["outputs"][0]["type"] == "bytes32"
    assert names["defaultReleaseCount"]["outputs"][0]["type"] == "uint256"
    selectors = spec_json("abi-selectors.json")["entries"]
    listed = {e["signature"] for e in selectors if e["abi"] == "IECImageRegistryV4.json"}
    assert {"probeMrenclave(uint256,uint8)", "defaultReleaseCount()"} <= listed


def test_the_record_made_from_a_probes_run_carries_its_tag_into_the_nodes_record(agent, monkeypatch, tmp_path):
    """spec/record-request.json's attested record: its probe wrote
    probe.2.etny with the tag pbtag as its fourth line and probe.time.2.etny;
    the run reads both from the bucket, the agent admits the bench record
    and stores it, and the node's record made from the stored bench record
    beside its trustedzone record (node_record.record_bytes) is the
    vector's, pbtag directly after pbsig."""
    import time

    import node_record
    from test_node_record import ATTESTED, CAPABILITY, NETWORK, NODE as RECORD_NODE, VECTORS, admitted, \
        attested_bytes, keys_of, objects
    _, _, probe_etny, probe_time = objects()
    node, events = run_node(agent, monkeypatch, tmp_path, objects={"probe.2.etny": probe_etny.encode(),
                                                                    "probe.time.2.etny": probe_time.encode()})
    node._EtnyPoXNode__address = RECORD_NODE
    node._EtnyPoXNode__network_config = SimpleNamespace(probe_image=PATTERN, epc_mib=0, name="polygon_amoy",
                                                        chain_id=NETWORK["chainId"], contract_address=NETWORK["pox"])
    trustedzone, _ = admitted()
    trustedzone_key = CAPABILITY["trustedzoneKey"]["publicKeyPem"]
    node._EtnyPoXNode__image_registry = SimpleNamespace(caller=lambda: SimpleNamespace(
        getLatestTrustedZoneImageCertPublicKey=lambda name, version: ["QmTrustedzone", trustedzone_key, "QmC"]))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__validator_registry_address", lambda self: NETWORK["registry"])
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__is_seated",
                        lambda self, address: address.lower() == VECTORS["validator"])
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__advertised_record",
                        lambda self: ("ecld-nodenithy-amoy", trustedzone))
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe", lambda self, size: probe_run.ProbeImage(
        2, 0, LISTED, "ecld-probe-amoy-2g", "QmProbe2", BENCH["probeKey"]["publicKeyPem"], "QmCompose")
        if size == 2 else None)
    now = int(keys_of(ATTESTED["metadata3"])["pbt1"]) + 60
    monkeypatch.setattr(agent, "time", SimpleNamespace(time=lambda: now, monotonic=time.monotonic, sleep=time.sleep))
    node._EtnyPoXNode__run_probe_if_due()
    bench = node._EtnyPoXNode__bench_store.record(now)
    assert bench is not None and node._EtnyPoXNode__bench_store.entry["image_hash"] == "QmProbe2"
    assert node_record.tag_of(bench["probe_etny"]) == ATTESTED["bench"]["pbtag"]
    data = attested_bytes(trustedzone, bench)
    assert data == bytes.fromhex(ATTESTED["bytes"][2:])
    assert ";pbsig=" + ATTESTED["bench"]["pbsig"] + ";pbtag=" + ATTESTED["bench"]["pbtag"] + ";" in data.decode()
