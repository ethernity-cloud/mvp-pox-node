"""The bucket objects of an order the agent pins, its ESR state objects and
its session's outputs (etny-node.py __pin_bucket_object,
serve_esr_state_pins, __session_staged_outputs; utils.Storage.spooled_read,
pin_spooled_read, drain_pending_pins). Each object is read into a new file
of the Storage's spool of pending pins, its CID computed from that file, and
the file filed under its CID there and pinned from it: nothing of it is
written to the order's folder, and the spool holds the one copy of its bytes
until the pin is recorded. The objects pinned for an order are recorded by
their name with the CID published for them (the .cid object of a state
object, the proof of an output), and a pair read and not pinned is set
aside: a session's output whose row waits is read, counted and queued once,
and a state object read between two commits of its key is read again once
its .cid object gives another CID, at a tick of the wait and in the sweep
before the result. A read a stopped process left in the spool is removed by
the next drain of the spool, and a read under way is not.

Driven on EtnyPoXNode objects built without __init__ over the agent's
SwiftStreamService over a MinIO client stand-in (test_order_bucket Client),
a utils.Storage built without __init__ whose spool is a temporary directory
and whose Kubo add stands in (test_bucket_object_bounds spool_storage), and
the order harness of test_order_bucket and test_order_run for the sweep
before the result; each on a PoX 2.0 network and on another. The sequence
of the two commits is the securelocks' (ethernity-cloud-sdk-js
ecld_state.js _publish and pynithy ecld_state.py _publish put
state.<key>.enc first and state.<key>.cid second). The same on Windows and
on POSIX: no test reads a file mode or a link."""
import hashlib
import importlib.util
import os
from pathlib import Path

import pytest

import utils
from test_bucket_object_bounds import COMMIT, SIGNATURE, bucket_reader, compact, spool_storage
from test_order_bucket import BUCKET, Client, bucket_node, posted, written_by_the_enclave
from test_order_run import ORDER, run

NODE = Path(__file__).resolve().parents[1]
NETWORKS = pytest.mark.parametrize("pox_is_12", [True, False], ids=["PoX 2.0", "not PoX 2.0"])


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def output(seq, blob):
    """The objects a trustedzone stages for output row `seq` of ORDER: its
    ciphertext `blob`, the names of its commits and its proof, which attests
    the raw CIDv1 of `blob`."""
    cid = utils.Storage.cidv1_raw(blob)
    proof = f"v1:{seq}:{ORDER}:0:ok:0:{cid}:{hashlib.sha256(blob).hexdigest()}:{SIGNATURE}".encode()
    return {f"session.output.{seq}.bin": blob, f"session.output.{seq}.commits": compact([COMMIT]),
            f"session.output.{seq}.proof": proof}


def gets(client, name):
    """How many times the body of `name` was asked of the client stand-in."""
    return len([call for call in client.calls if call == ("get_object", BUCKET, name)])


def spool(tmp_path):
    """The names in the directory of the spool of pending pins."""
    return sorted(os.listdir(tmp_path / "pending_pins"))


FIRST = b"an output for the data owner " * 1000
SECOND = b"the next output " * 100


@NETWORKS
def test_an_output_whose_row_waits_is_read_counted_and_queued_once(agent, tmp_path, pox_is_12):
    queued = []
    node, client, pins = bucket_reader(agent, output(0, FIRST), tmp_path, pox_is_12=pox_is_12, queued=queued)
    st = {"proof_next": 0}
    for _ in range(60):
        staged = node._EtnyPoXNode__session_staged_outputs(BUCKET, ORDER, st)
        assert [row[0] for row in staged] == [0] and st["proof_next"] == 0
    assert gets(client, "session.output.0.bin") == 1 and len(queued) == 1
    assert node._order_pinned_bytes == [len(FIRST)]
    client.buckets[BUCKET].update(output(1, SECOND))
    staged = node._EtnyPoXNode__session_staged_outputs(BUCKET, ORDER, st)
    assert [row[0] for row in staged] == [0, 1]
    assert gets(client, "session.output.0.bin") == 1 and gets(client, "session.output.1.bin") == 1
    assert len(queued) == 2 and node._order_pinned_bytes == [len(FIRST) + len(SECOND)]
    for work in queued:
        work()
    assert pins == [(f"session-output-{ORDER}-0", FIRST), (f"session-output-{ORDER}-1", SECOND)]
    assert node._order_objects_pinned == {"session.output.0.bin": utils.Storage.cidv1_raw(FIRST),
                                          "session.output.1.bin": utils.Storage.cidv1_raw(SECOND)}


class Watched(Client):
    """test_order_bucket's Client whose get_object of `name` records the
    names of the spool's directory `spool` at that moment in `seen`, and
    whose stat_object of a name in `before_stat` runs that function once
    first."""

    def __init__(self, buckets, name=None, spool=None):
        super().__init__(buckets)
        self.name, self.spool, self.seen = name, spool, []
        self.before_stat = {}

    def stat_object(self, bucket, name):
        hook = self.before_stat.pop(name, None)
        if hook is not None:
            hook()
        return super().stat_object(bucket, name)

    def get_object(self, bucket, name):
        if name == self.name:
            self.seen.append(sorted(os.listdir(self.spool)))
        return super().get_object(bucket, name)


def watched_reader(agent, objects, tmp_path, pox_is_12, name, queued=None):
    """bucket_reader over a Watched client that records the spool's names
    at each get of `name`."""
    node, client, pins = bucket_reader(agent, {}, tmp_path, pox_is_12=pox_is_12, queued=queued)
    watched = Watched({BUCKET: dict(objects)}, name, tmp_path / "pending_pins")
    node.swift_stream_service.client = watched
    return node, watched, pins


STATE = b"the encrypted state of a key"


@NETWORKS
@pytest.mark.parametrize("kind", ["a state object", "a session's output"])
def test_an_objects_bytes_are_in_the_spool_alone_from_its_read_to_its_pins_record(agent, tmp_path, pox_is_12,
                                                                                  kind):
    queued = []
    if kind == "a state object":
        name, blob, cid = "state.k.enc", STATE, utils.unixfs_cid(STATE)
        objects = {name: blob, "state.k.cid": cid.encode()}
    else:
        name, blob, cid = "session.output.0.bin", FIRST, utils.unixfs_cid(FIRST)
        objects = output(0, FIRST)
    node, client, pins = watched_reader(agent, objects, tmp_path, pox_is_12, name, queued)
    if kind == "a state object":
        assert node.serve_esr_state_pins(BUCKET, 1e18) == {name: cid}
    else:
        assert len(node._EtnyPoXNode__session_staged_outputs(BUCKET, ORDER, {"proof_next": 0})) == 1
    # While the object is read: one file of the spool, the read's own.
    assert len(client.seen) == 1 and len(client.seen[0]) == 1
    assert client.seen[0][0].startswith(utils.SPOOL_READ_PREFIX) and client.seen[0][0].endswith(
        utils.SPOOL_READ_SUFFIX)
    # While the pin waits: the object's bytes filed under their CID, its name beside them.
    assert os.listdir(node.order_folder) == [] and spool(tmp_path) == [cid, f"{cid}.name"]
    assert (tmp_path / "pending_pins" / cid).read_bytes() == blob and len(queued) == 1
    queued[0]()
    assert spool(tmp_path) == [] and node.storage.cache.contains(cid) and os.listdir(node.order_folder) == []
    assert [pin[1] for pin in pins] == [blob]


@NETWORKS
def test_an_object_whose_bytes_do_not_give_its_cid_leaves_no_file(agent, tmp_path, pox_is_12):
    node, client, pins = bucket_reader(agent, {"state.k.enc": STATE, "state.k.cid": utils.unixfs_cid(b"x").encode()},
                                       tmp_path, pox_is_12=pox_is_12)
    assert node.serve_esr_state_pins(BUCKET, 1e18) == {}
    assert spool(tmp_path) == [] and os.listdir(node.order_folder) == [] and pins == []


def test_a_read_whose_cid_the_spool_holds_already_is_removed_and_queues_no_pin(tmp_path):
    queued = []
    storage, pins = spool_storage(tmp_path, queued)
    cid = utils.unixfs_cid(STATE)
    with storage.spooled_read() as path:
        Path(path).write_bytes(STATE)
        assert storage.pin_spooled_read(path, "first") == cid
    with storage.spooled_read() as path:
        Path(path).write_bytes(STATE)
        assert storage.pin_spooled_read(path, "second") == cid
        assert not os.path.exists(path)
    assert spool(tmp_path) == [cid, f"{cid}.name"] and len(queued) == 1
    assert (tmp_path / "pending_pins" / f"{cid}.name").read_text() == "first"


def test_the_drain_removes_the_reads_no_read_of_this_process_writes_and_no_other_file(tmp_path):
    storage, pins = spool_storage(tmp_path)
    directory = tmp_path / "pending_pins"
    directory.mkdir()
    left = f"{utils.SPOOL_READ_PREFIX}left{utils.SPOOL_READ_SUFFIX}"
    (directory / left).write_bytes(b"what a stopped process read")
    cid = utils.unixfs_cid(b"a pin that waits")
    (directory / cid).write_bytes(b"a pin that waits")
    (directory / f"{cid}.name").write_text("waits")
    (directory / f"{cid}.tmp").write_bytes(b"a spool being written")
    storage.connected = False
    storage.connect = lambda *args, **kwargs: False
    with storage.spooled_read() as path:
        Path(path).write_bytes(b"an object being read")
        assert storage.drain_pending_pins() == 0
        assert spool(tmp_path) == sorted([cid, f"{cid}.name", f"{cid}.tmp", os.path.basename(path)])
    assert spool(tmp_path) == sorted([cid, f"{cid}.name", f"{cid}.tmp"]) and pins == []


B1, B2, B3 = b"state after step 1", b"state after step 2", b"state after step 3"


@NETWORKS
def test_a_state_object_read_between_two_commits_is_read_again_at_its_next_cid(agent, tmp_path, pox_is_12):
    node, client, pins = watched_reader(agent, {"state.k.enc": B1, "state.k.cid": utils.unixfs_cid(B1).encode()},
                                        tmp_path, pox_is_12, None)
    objects = client.buckets[BUCKET]
    # The tick reads the .cid of commit 1, and commit 2 puts its .enc before
    # the tick reads it.
    client.before_stat["state.k.enc"] = lambda: objects.update({"state.k.enc": B2})
    assert node.serve_esr_state_pins(BUCKET, 1e18) == {}
    assert node._order_objects_refused == {("state.k.enc", utils.unixfs_cid(B1))}
    for _ in range(3):
        assert node.serve_esr_state_pins(BUCKET, 1e18) == {}
    objects["state.k.cid"] = utils.unixfs_cid(B2).encode()
    for _ in range(3):
        assert node.serve_esr_state_pins(BUCKET, 1e18) == {"state.k.enc": utils.unixfs_cid(B2)}
    objects.update({"state.k.enc": B3, "state.k.cid": utils.unixfs_cid(B3).encode()})
    for _ in range(3):
        assert node.serve_esr_state_pins(BUCKET, 1e18) == {"state.k.enc": utils.unixfs_cid(B3)}
    assert pins == [("state.k.enc", B2), ("state.k.enc", B3)] and gets(client, "state.k.enc") == 3


@NETWORKS
def test_the_state_objects_read_at_a_tick_are_at_most_its_bound(agent, tmp_path, pox_is_12):
    keys = agent.ORDER_TICK_OBJECTS_MAX + 4
    objects = {f"state.{key:03}.enc": f"state {key}".encode() for key in range(keys)}
    node, client, pins = bucket_reader(agent, objects, tmp_path, pox_is_12=pox_is_12)
    for tick in range(3):
        for key in range(keys):
            client.buckets[BUCKET][f"state.{key:03}.cid"] = utils.unixfs_cid(f"tick {tick} {key}".encode()).encode()
        before = len([call for call in client.calls if call[0] == "get_object" and call[2].endswith(".enc")])
        for _ in range(2):
            assert node.serve_esr_state_pins(BUCKET, 1e18) == {}
        read = len([call for call in client.calls if call[0] == "get_object" and call[2].endswith(".enc")])
        # The first call of the tick reads ORDER_TICK_OBJECTS_MAX objects,
        # the second the four left; a pair read once is not read again.
        assert read - before == keys
        assert node.serve_esr_state_pins(BUCKET, 1e18) == {}
        assert len([call for call in client.calls if call[0] == "get_object" and call[2].endswith(".enc")]) == read
    assert pins == [] and len(node._order_objects_refused) == 3 * keys


class Committing(Client):
    """test_order_bucket's Client whose get_object of a name in `after_get`
    runs that function once after the body is taken."""

    def __init__(self, buckets=None):
        super().__init__(buckets)
        self.after_get = {}

    def get_object(self, bucket, name):
        answer = super().get_object(bucket, name)
        hook = self.after_get.pop(name, None)
        if hook is not None:
            hook()
        return answer


@NETWORKS
def test_the_sweep_before_the_result_reads_a_state_object_by_the_same_rule(agent, monkeypatch, tmp_path, pox_is_12):
    """The run of an order whose enclave writes state.k.enc of commit 2
    beside state.k.cid of commit 1: the wait's first tick reads that pair
    and sets it aside; the enclave then puts commit 2's .cid and its
    result, which ends the wait; the sweep before the result reads the new
    pair and pins commit 2."""
    client = Committing()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client,
                                        enclave={"state.k.enc": B2, "state.k.cid": utils.unixfs_cid(B1).encode()})
    node._EtnyPoXNode__pox_is_12 = pox_is_12
    node._EtnyPoXNode__esr = object()
    node.storage.pin_bytes_deferred = lambda content, name: utils.unixfs_cid(content)
    real, pins = spool_storage(tmp_path / "spool")
    node.storage.spooled_read, node.storage.pin_spooled_read = real.spooled_read, real.pin_spooled_read

    def commit_2():
        client.buckets[BUCKET].update({"state.k.cid": utils.unixfs_cid(B2).encode(), **written_by_the_enclave()})

    client.after_get["state.k.enc"] = commit_2
    run(node)
    assert results == [(ORDER, posted(written_by_the_enclave()))]
    assert node._order_objects_refused == {("state.k.enc", utils.unixfs_cid(B1))}
    assert node._order_objects_pinned == {"state.k.enc": utils.unixfs_cid(B2)}
    assert pins == [("state.k.enc", B2)] and gets(client, "state.k.enc") == 2
