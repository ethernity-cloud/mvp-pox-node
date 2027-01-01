"""What goes on while something long runs on the idle loop's thread (etny-node.py
__tick_meanwhile, __give_way, __waiting, __pull_gives_way; utils.asking,
WaitGaveWay): while an integration test's or a memory probe's files are
fetched, its environment starts and its result is awaited, and while the
images of a request are pulled before its placement, the slot's heartbeat is
asked every 60 s, the open members' windows of the orders' files are looked
after, and an order of the node that appears ends what runs within one poll,
the fetch as its deadline does. On a node whose heartbeats count the tests of
a handle's start are left to the idle loop. On test_tests_give_way's node and
a clock of its own, whose fetch, start and wait move it in steps as a pin's
progress lines and a command's polls do."""
import logging
import sys
import threading
import time
from types import SimpleNamespace

import pytest

import order_run
import placement
import utils
from placement_net import COMPOSE, TREE as REQUEST_TREE, Net
from test_enclave_compose_runs import IMAGE, TREE, TREE_COMPOSE, agent  # noqa: F401
from test_enclave_images_by_id import (LAS, SECURELOCK, STOCK_REGISTRY, TREE_A, TRUSTEDZONE, Docker, compose, node_on,
                                       on_docker, pulls, tree_images)
from test_integration_test_fetches import COMPOSE as COMPOSE_TEXT
from test_placement_images import IMAGE as REQUEST_IMAGE, Store, images_on
from test_pull_before_placement import disk, pull  # noqa: F401
from test_tests_give_way import ORDER, OTHER, accepted, giving_node, looks  # noqa: F401

SLOT = 600
STEP = 5


class Clock:
    """The time module as etny-node.py reads it: its clocks stand at `t`,
    which a sleep moves."""

    def __init__(self):
        self.t = 1_800_000_000.0

    def time(self):
        return self.t

    monotonic = time

    def sleep(self, seconds):
        self.t += seconds

    def __getattr__(self, name):
        return getattr(time, name)


def outlast(clock, seconds, each=lambda: None):
    """A wait of a fetch or of a command that lasts `seconds`: it asks what
    the thread's waits ask every STEP seconds."""
    for _ in range(seconds // STEP):
        clock.t += STEP
        each()
        utils.ask_meanwhile()


def ticked(node, clock):
    """The handle bound to a matching, a standing and an acceptance that
    record each heartbeat asked, by the clock."""
    beats = []
    for name, value in (
            ("matching", SimpleNamespace(read_sets=lambda: None,
                                         heartbeat_tick=lambda announcing, held: beats.append(clock.t))),
            ("standing", SimpleNamespace(requests_tick=lambda holding, run=None: None, leaving=False, others=False)),
            ("acceptance", SimpleNamespace(tick=lambda: None, look=lambda holding, leaving: None))):
        setattr(node, f"_EtnyPoXNode__{name}", value)
    return beats


def pulls_lasting(agent, monkeypatch, docker, clock, seconds, each=lambda: None):
    """The agent's start runs on docker's model `docker`, whose every pull
    lasts `seconds()` on `clock`, asking as a command's wait does, `each` run
    at each of its steps; the trustedzone's enclave is created at once."""
    on_docker(agent, monkeypatch, docker)
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds=None: STOCK_REGISTRY)
    monkeypatch.setattr(agent, "await_enclave_runtime", lambda name, timeout: (True, 0.0))
    docker.during_pull = lambda docker, reference: outlast(clock, seconds(), each)


@pytest.fixture
def testing(agent, monkeypatch, tmp_path, looks):
    """The node whose integration test fetches its compose at once and its
    tree in `state.fetch` seconds, starts its environment as the agent does
    (__start_enclave_environment) on docker's model `state.docker`, which
    pulls its three images in `state.start` seconds in all, and waits
    `state.wait` for its result from the trustedzone's start on, recorded in
    `state.started`; `state.each` is run at each step of the fetch of the
    tree and of a pull."""
    node, _, prepared, removed, _ = giving_node(agent, monkeypatch, tmp_path, looks)
    clock, docker, started = Clock(), Docker({TREE: tree_images(TREE)}), []
    monkeypatch.setattr(agent, "time", clock)
    state = SimpleNamespace(node=node, clock=clock, fetch=0, start=0, wait=0, each=lambda: None, started=started,
                            removed=removed, prepared=prepared, deadlines=[], docker=docker, held=set())

    def download_many(hashes, kind, attempts, delay, deadline=None, limit=None):
        if hashes == [TREE_COMPOSE]:
            (tmp_path / TREE_COMPOSE).write_text(COMPOSE_TEXT)
        elif hashes[0] not in state.held:
            try:
                outlast(clock, state.fetch, state.each)
            except utils.DeadlinePassed as ended:
                state.deadlines.append(ended)
                raise
            state.held.update(hashes)
        return True
    node.storage = SimpleNamespace(download_many=download_many)
    pulls_lasting(agent, monkeypatch, docker, clock, lambda: state.start // 3, lambda: state.each())
    docker.at_start["etny-trustedzone"] = lambda docker: started.append(clock.t)
    del node._EtnyPoXNode__start_enclave_environment, node.wait_for_enclave_v2
    node.swift_stream_service.is_object_in_bucket = lambda bucket, name: (
        clock.t >= started[-1] + state.wait, "not there")
    node._EtnyPoXNode__enclave_failure = lambda: None
    state.run = lambda: node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True)
    return state


# ------------------------------------------------- the heartbeat of each slot

def test_a_heartbeat_is_asked_in_each_slot_while_a_tests_fetch_the_pulls_of_its_start_and_its_wait_each_outlast_one(
        agent, testing):
    begun = testing.clock.t
    testing.fetch, testing.start, testing.wait = 1500, 700, 850
    beats = ticked(testing.node, testing.clock)
    assert testing.run() is True and agent.integration_test_passed == {IMAGE: TREE}
    assert pulls(testing.docker.commands) == [LAS, SECURELOCK, TRUSTEDZONE]
    assert testing.clock.t - begun >= 3000
    slots = {int(at - begun) // SLOT for at in beats}
    assert slots == set(range(int(testing.clock.t - begun) // SLOT + 1))
    gaps = [b - a for a, b in zip([begun] + beats, beats + [testing.clock.t])]
    assert max(gaps) <= order_run.BEAT_SECONDS + agent.ENCLAVE_CONTAINER_POLL_SECONDS + STEP
    assert min(gaps[1:-1]) >= order_run.BEAT_SECONDS


def test_no_tick_is_made_before_the_standing_and_the_acceptance_are_bound_and_a_tick_that_raises_ends_nothing(
        testing, caplog):
    testing.fetch = 200
    beats = ticked(testing.node, testing.clock)
    standing = testing.node._EtnyPoXNode__standing
    testing.node._EtnyPoXNode__standing = None
    assert testing.run() is True and beats == []
    testing.node._EtnyPoXNode__standing = standing
    testing.node._EtnyPoXNode__in_order_tick = lambda: 1 / 0
    testing.node._EtnyPoXNode__tick_meanwhile()
    assert "The tick beside a test, a probe or a pull failed (division by zero)" in caplog.text


def test_the_ticks_go_on_while_an_orders_backstop_runs_the_test(agent, testing, looks):
    testing.fetch = 300
    beats = ticked(testing.node, testing.clock)
    looks.appeared = ORDER
    assert agent.try_acquire_task_slot("bloxberg_testnet")
    try:
        assert testing.node._EtnyPoXNode__run_integration_test_if_due(IMAGE, testing.clock.t + 10**6) is True
    finally:
        assert agent.release_task_slot("bloxberg_testnet")
    assert len(beats) >= 4 and looks.asked == 0


# -------------------------------------------------- the open windows' upkeep

@pytest.mark.parametrize("bound", [True, False], ids=["a bound handle", "a handle being built"])
def test_an_open_window_is_looked_after_in_the_fetch_the_pulls_of_the_start_and_the_wait(agent, testing, bound):
    looked = []
    testing.fetch, testing.start, testing.wait = 120, 120, 120
    if bound:
        ticked(testing.node, testing.clock)
    testing.node._EtnyPoXNode__maybe_sync_ipfs_peers = lambda: looked.append(testing.clock.t)
    begun = testing.clock.t
    assert testing.run() is True and looked == []
    agent.integration_test_passed.clear()
    testing.held.clear()
    for image_id in tree_images(TREE).values():
        testing.docker.forget(image_id)
    testing.node._EtnyPoXNode__file_windows = [object()]
    begun = testing.clock.t
    assert testing.run() is True and testing.clock.t - begun >= 360
    gaps = [b - a for a, b in zip([begun] + looked, looked + [testing.clock.t])]
    assert max(gaps) <= agent.ENCLAVE_CONTAINER_POLL_SECONDS + STEP


# -------------------------------------------------- an order that appears

def test_an_order_that_appears_inside_a_fetch_ends_it_within_a_poll_as_its_deadline_does(agent, testing, looks,
                                                                                         caplog):
    caplog.set_level(logging.INFO)
    testing.fetch = 3000
    begun = testing.clock.t

    def each():
        if testing.clock.t - begun >= 100:
            looks.appeared = ORDER
    testing.each = each
    assert testing.run() is None
    assert testing.clock.t - begun <= 100 + agent.ENCLAVE_CONTAINER_POLL_SECONDS + STEP
    assert [type(ended) for ended in testing.deadlines] == [utils.WaitGaveWay]
    assert testing.prepared == testing.started == testing.removed == []
    assert agent.integration_test_retry == {} and agent.integration_test_passed == {}
    assert f"Integration test of {IMAGE} gives way: order {ORDER} of the node appeared on {OTHER}" in caplog.text


def test_an_order_that_appears_inside_a_pull_of_a_tests_start_ends_the_pull_within_a_poll(agent, testing, looks,
                                                                                         caplog):
    """The pull that runs is ended and no other made, the registry container
    removed and no service started; the test counts as no failed run."""
    caplog.set_level(logging.INFO)
    testing.start = 600
    begun = testing.clock.t
    beats = ticked(testing.node, testing.clock)

    def each():
        if testing.clock.t - begun >= 300:
            looks.appeared = ORDER
    testing.each = each
    assert testing.run() is None
    assert testing.clock.t - begun <= 300 + agent.ENCLAVE_CONTAINER_POLL_SECONDS + STEP and len(beats) >= 4
    assert pulls(testing.docker.commands) == [LAS, SECURELOCK] and testing.docker.registry() is None
    assert testing.started == [] and testing.docker.ups == []
    assert agent.integration_test_retry == {} and agent.integration_test_passed == {}
    assert f"Integration test of {IMAGE} gives way: order {ORDER} of the node appeared on {OTHER}" in caplog.text


def test_an_acceptance_made_while_a_test_runs_that_falls_due_inside_its_bounds_ends_it(agent, testing, accepted,
                                                                                      caplog):
    caplog.set_level(logging.INFO)
    testing.fetch = 3000
    begun = testing.clock.t
    made = []

    def each():
        if testing.clock.t - begun >= 100 and not made:
            made.append(accepted(3000))
    testing.each = each
    assert testing.run() is None
    assert testing.clock.t - begun <= 100 + agent.ENCLAVE_CONTAINER_POLL_SECONDS + STEP
    assert agent.integration_test_retry == {} and "gives way: the successor of a hand-over the node accepted falls due" \
        in caplog.text
    # One due past the bounds of the run ends nothing.
    accepted(None)
    testing.fetch, begun = 300, testing.clock.t
    made.clear()
    testing.each = lambda: made or made.append(accepted(agent.OWN_RUN_SECONDS + 600))
    assert testing.run() is True and len(made) == 1


def probing(agent, monkeypatch, tmp_path):
    """(node, events, clock, appeared, beats): test_probe_run's node with the
    probe of 2 GiB due, an order of the node standing where `appeared` holds
    it, its start the agent's own."""
    import test_probe_run
    start = agent.EtnyPoXNode._EtnyPoXNode__start_enclave_environment
    node, events = test_probe_run.run_node(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__start_enclave_environment", start)
    clock, appeared = Clock(), []
    monkeypatch.setattr(agent, "time", clock)
    monkeypatch.setattr(agent, "_order_looks", {OTHER: lambda: appeared[0] if appeared else None})
    monkeypatch.setattr(agent.epc_claim, "read_claim", lambda setting: (1024, "sysfs sgx_total_bytes"))
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__find_probe",
                        lambda self, size: test_probe_run.probe(2) if size == 2 else None)
    return node, events, clock, appeared, ticked(node, clock)


def test_an_order_that_appears_in_a_pull_of_a_probes_start_ends_the_probe_its_backoff_as_it_stands(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    node, events, clock, appeared, beats = probing(agent, monkeypatch, tmp_path)
    docker = Docker({"QmProbe2": tree_images("QmProbe2", SECURELOCK, TRUSTEDZONE)})
    pulls_lasting(agent, monkeypatch, docker, clock, lambda: 400,
                  lambda: appeared.append(ORDER) if clock.t - begun > 500 else None)
    begun = clock.t
    node._EtnyPoXNode__run_probe_if_due()
    assert 500 < clock.t - begun <= 520 and len(beats) >= 7
    assert pulls(docker.commands) == [SECURELOCK, TRUSTEDZONE] and docker.registry() is None and docker.ups == []
    assert node._EtnyPoXNode__probe_retry == (0, 0.0) and "wait" not in [event[0] for event in events]
    assert f"The memory probe gives way: order {ORDER} of the node appeared on {OTHER}" in caplog.text


def test_an_order_that_appears_in_a_probes_fetch_ends_the_probe_its_backoff_as_it_stands(agent, monkeypatch, tmp_path,
                                                                                        caplog):
    caplog.set_level(logging.INFO)
    node, events, clock, appeared, beats = probing(agent, monkeypatch, tmp_path)

    def fetch_tree(self, image_hash, attempts, delay, deadline=None, limit=None):
        outlast(clock, 1000, lambda: appeared.append(ORDER) if clock.t - begun > 500 else None)
        return True
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__fetch_image_tree", fetch_tree)
    begun = clock.t
    node._EtnyPoXNode__run_probe_if_due()
    assert 500 < clock.t - begun <= 520 and len(beats) >= 7
    assert node._EtnyPoXNode__probe_retry == (0, 0.0) and [event[0] for event in events] == ["download_many"]
    assert f"The memory probe gives way: order {ORDER} of the node appeared on {OTHER}" in caplog.text


# ------------------------------------------------------------ the waits

class Body:
    """A streamed body of pieces, the clock moved by each read."""

    def __init__(self, pieces):
        self.pieces = list(pieces)
        self.closed = False
        self.raw = self

    def read(self, size):
        return self.pieces.pop(0) if self.pieces else b""

    def iter_lines(self):
        return iter(self.pieces)

    def close(self):
        self.closed = True


def ending(after):
    """A callable the waits ask that ends them at its ask number `after`."""
    asks = []

    def meanwhile():
        asks.append(len(asks) + 1)
        if len(asks) == after:
            raise utils.WaitGaveWay("an order of the node appeared")
    return meanwhile, asks


def test_each_piece_of_a_body_and_each_line_of_a_pins_progress_asks(monkeypatch):
    meanwhile, asks = ending(None)
    with utils.asking(meanwhile):
        assert b"".join(utils._closing_reads(Body([b"a", b"b", b"c"]))) == b"abc"
    assert len(asks) == 4
    storage = utils.Storage.__new__(utils.Storage)
    storage.logger = logging.getLogger("tick-meanwhile")
    lines = [b'{"Progress": 1}', b'{"Progress": 2}', b'{"Pins": ["x"]}']
    body = Body(lines)
    storage._api_call = lambda command, **kwargs: body
    cid = utils.unixfs_cid(b"a tree")
    with utils.asking(meanwhile):
        storage.pin_add_watched(cid, 60, lambda: None)
    assert len(asks) == 7
    meanwhile, asks = ending(2)
    body = Body(lines)
    with pytest.raises(utils.WaitGaveWay):
        with utils.asking(meanwhile):
            storage.pin_add_watched(cid, 60, lambda: None)
    assert body.closed and len(asks) == 2
    assert b"".join(utils._closing_reads(Body([b"a"]))) == b"a" and len(asks) == 2


def test_a_trees_fetch_that_gives_way_holds_what_was_fetched_as_one_its_deadline_ends(monkeypatch, tmp_path):
    import contextlib
    storage = utils.Storage.__new__(utils.Storage)
    storage.logger = logging.getLogger("tick-meanwhile")
    made = SimpleNamespace(held=False)
    storage.fetch_of = lambda data: contextlib.nullcontext(made)
    held, tries = [], []
    storage.hold_tree = lambda data: held.append(data) or True
    cid = utils.unixfs_cid(b"a tree")

    def download(data, kind, made, timed_out, deadline, limit):
        tries.append(data)
        raise ConnectionError("no peer")
    storage.download = download
    monkeypatch.setattr(utils, "time", SimpleNamespace(sleep=lambda seconds: None, monotonic=time.monotonic))
    meanwhile, asks = ending(3)
    with pytest.raises(utils.WaitGaveWay):
        with utils.asking(meanwhile):
            storage.download_many([cid], utils.DIRECTORY_KIND, attempts=10, delay=3)
    assert tries == [cid] * 2 and held == [cid] and made.held is True


def test_a_gateways_tries_ask_before_each(monkeypatch):
    storage = utils.Storage.__new__(utils.Storage)
    storage.logger = logging.getLogger("tick-meanwhile")
    asked = []
    storage.session = SimpleNamespace(get=lambda url, **kwargs: asked.append(url) or SimpleNamespace(
        status_code=503, raise_for_status=lambda: None))
    monkeypatch.setattr(utils, "time", SimpleNamespace(sleep=lambda seconds: None, monotonic=time.monotonic))
    meanwhile, asks = ending(3)
    with pytest.raises(utils.WaitGaveWay):
        with utils.asking(meanwhile):
            storage._http_request_with_retry("get", "https://gw.example/ipfs/x")
    assert len(asked) == 2


def test_a_command_asks_at_its_pace_and_is_ended_by_what_is_asked(monkeypatch):
    monkeypatch.setattr(utils, "ASK_SECONDS", 0.2)
    meanwhile, asks = ending(None)
    with utils.asking(meanwhile):
        assert utils.run_ended_at([sys.executable, "-c", "import time; time.sleep(1); print('done')"], 30, True) == (
            0, "done" + utils.os.linesep)
    assert len(asks) >= 3
    meanwhile, asks = ending(2)
    begun = time.monotonic()
    with pytest.raises(utils.WaitGaveWay):
        with utils.asking(meanwhile):
            utils.run_ended_at([sys.executable, "-c", "import time; time.sleep(60)"], 90, True)
    assert len(asks) == 2 and time.monotonic() - begun < 30


def test_the_waits_of_another_thread_ask_nothing_of_this_one():
    meanwhile, asks = ending(None)
    with utils.asking(meanwhile):
        other = threading.Thread(target=utils.ask_meanwhile)
        other.start()
        other.join()
        assert asks == []
        with utils.asking(None):
            utils.ask_meanwhile()
        assert asks == []
        utils.ask_meanwhile()
    utils.ask_meanwhile()
    assert len(asks) == 1


# ------------------------------------------------- the pull before a placement

def pulling(agent, monkeypatch, tmp_path, seconds, each=lambda clock: None):
    """(node, docker, clock, beats): docker's model whose every pull lasts
    `seconds`, asking as a command's wait does."""
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    clock = Clock()
    monkeypatch.setattr(agent, "time", clock)
    docker.during_pull = lambda docker, reference: outlast(clock, seconds, lambda: each(clock))
    return node, docker, clock, ticked(node, clock)


def test_an_order_another_party_places_during_the_pull_ends_it_within_one_poll(agent, monkeypatch, tmp_path, disk):
    appeared, at = [], []

    def each(clock):
        if clock.t - begun >= 110 and not appeared:
            appeared.append(ORDER)
            at.append(clock.t)
    monkeypatch.setattr(agent, "_order_looks", {OTHER: lambda: appeared[0] if appeared else None})
    node, docker, clock, beats = pulling(agent, monkeypatch, tmp_path, 60, each)
    begun = clock.t
    state, why = pull(node)
    assert (state, why) == (placement.PUT_OFF,
                            f"the pull of its enclave images gave way: order {ORDER} of the node appeared on {OTHER}")
    assert clock.t - at[0] <= agent.ENCLAVE_CONTAINER_POLL_SECONDS + STEP
    # The pull that ran is ended and not run again, the registry removed, the
    # reference pulled before it recorded as at a failure.
    assert pulls(docker.commands) == [SECURELOCK, TRUSTEDZONE] and docker.registry() is None
    assert utils.enclave_image_ids(str(tmp_path), TREE_A) == {SECURELOCK: tree_images(TREE_A)[SECURELOCK]}


def test_with_no_order_the_pull_runs_to_its_end_with_its_heartbeats_and_the_windows_upkeep(agent, monkeypatch,
                                                                                          tmp_path, disk):
    def unread():
        raise ConnectionError("no answer")
    monkeypatch.setattr(agent, "_order_looks", {OTHER: lambda: None, "another": unread})
    node, docker, clock, beats = pulling(agent, monkeypatch, tmp_path, 65)
    looked = []
    node._EtnyPoXNode__file_windows = [object()]
    node._EtnyPoXNode__maybe_sync_ipfs_peers = lambda: looked.append(clock.t)
    begun = clock.t
    assert pull(node) == (placement.HELD, True)
    assert pulls(docker.commands) == [SECURELOCK, TRUSTEDZONE]
    assert clock.t - begun == 2 * 65 and len(beats) >= 2
    gaps = [b - a for a, b in zip([begun] + looked, looked + [clock.t])]
    assert max(gaps) <= agent.ENCLAVE_CONTAINER_POLL_SECONDS + STEP


def placing(tmp_path, during):
    """(net, store, request): a Net where others place on the node's offer,
    whose request's pull answers what `during(net)` does and returns."""
    net, store = Net(tmp_path), Store()
    store.composes[COMPOSE] = ("compose values", None)
    store.trees.add(REQUEST_TREE)
    net.held = images_on(store)
    net.others = True
    net.placement = net.new_placement()
    request_id = net.add()
    reserved = net.add(reserved=True)
    net.chain.mine()

    def pull_images(tree, values):
        store.pulls.append(tree)
        return during(net, reserved)
    net.held.pull_images = pull_images
    return net, store, request_id, reserved


def the_broker_places(net, reserved):
    net.order = net.at("broker", request=reserved)
    net.chain.mine()
    return placement.PUT_OFF, f"the pull of its enclave images gave way: order {net.order} of the node appeared"


def test_the_order_that_ended_the_pull_is_run_in_the_same_tick(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, store, request_id, reserved = placing(tmp_path, the_broker_places)
    net.placement.tick(())
    assert [order for order, _ in net.runs] == [net.order] and len(store.pulls) == 1
    placed = net.state(net.chain.head)["orders"][net.order]["placed"]
    assert net.chain.time_of(net.chain.head) - placed < net.timeout()
    assert net.placement.placing is None and net.queue.sends == {}
    assert net.held.known[REQUEST_IMAGE][0] == placement.AGAIN
    assert not [m for m in caplog.messages if "is refused" in m]


def test_a_placement_signed_before_the_order_appeared_stands(tmp_path):
    net, store, request_id, reserved = placing(tmp_path, lambda net, reserved: (placement.HELD, False))
    net.placement.tick(())
    net.queue.step()
    key = net.placement.placing["key"]
    nonce = net.queue.status(key).nonce
    assert nonce is not None
    net.at("broker", request=reserved, before=True)
    net.placement.tick(())
    assert net.placement.placing["key"] == key and net.queue.status(key).nonce == nonce


def test_a_placement_not_signed_is_forgotten_where_the_nodes_last_order_is_a_live_one_of_another_request(tmp_path,
                                                                                                        caplog):
    caplog.set_level(logging.INFO)
    net, store, request_id, reserved = placing(tmp_path, lambda net, reserved: (placement.HELD, False))
    net.placement.tick(())
    assert net.queue.status(net.placement.placing["key"]).state == "waiting"
    order = net.at("broker", request=reserved)
    net.chain.mine()
    net.placement.tick(())
    assert net.placement.placing is None and [ran for ran, _ in net.runs] == [order] and net.queue.sends == {}
    assert (f"DO request {request_id}: no order is placed on it: the node holds order {order} of DO request "
            f"{reserved}") in caplog.messages


# ------------------------------------------------- the tests of a handle's start

def starting(agent, monkeypatch, counts, acceptance_on=None):
    """(node, ran): a handle at its construction's tests, PoxMatching
    answering `counts` (an exception raised) for its heartbeats (None: a
    network without matching)."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("tick-meanwhile")

    def beat_counts():
        if isinstance(counts, Exception):
            raise counts
        return counts
    ran = []
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    monkeypatch.setattr(agent.acceptance, "_accepted", {} if acceptance_on is None else {acceptance_on: 1})
    for name, value in (("network", "a network"), ("replication_only", False),
                        ("matching", None if counts is None else SimpleNamespace(
                            chain=SimpleNamespace(beat_counts=beat_counts))),
                        ("load_passed_integration_tests", lambda: ran.append("loaded")),
                        ("run_start_integration_tests", lambda: ran.append("run") or True)):
        setattr(node, f"_EtnyPoXNode__{name}", value)
    return node, ran


@pytest.mark.parametrize("counts, acceptance_on, left", [
    (False, None, False), (None, None, False), (False, "another network", False),
    (True, None, True), (ConnectionError("no answer"), None, True), (False, "a network", True)],
    ids=["no offer", "no matching", "an acceptance elsewhere", "an offer", "beatCounts not read", "an acceptance"])
def test_the_starts_tests_are_left_to_the_idle_loop_on_a_node_whose_heartbeat_counts(agent, monkeypatch, counts,
                                                                                    acceptance_on, left):
    node, ran = starting(agent, monkeypatch, counts, acceptance_on)
    assert node._EtnyPoXNode__start_tests_left() is left
    assert ran == (["loaded"] if left else ["run"]) and node._EtnyPoXNode__passes_loaded is left


def test_the_idle_loops_first_pass_asks_the_heartbeat_before_the_starts_tests(agent, monkeypatch):
    from test_store_preparation import held_node
    from test_order_bucket import Client
    node = held_node(agent, Client({}))
    done = []
    for name in ("farm_tick", "verdicts_tick", "maybe_clear_ipfs_cache", "collect_asked_garbage", "retry_holds",
                 "maybe_sync_ipfs_peers", "look_at_builds"):
        setattr(node, f"_EtnyPoXNode__{name}", lambda: None)
    for name, value in (("matching", object()), ("matching_tick", lambda: done.append("heartbeat")),
                        ("start_tests_pending", True), ("network_config", SimpleNamespace(block_time=5)),
                        ("stopped_on_unsafe_only_platform", lambda: False),
                        ("run_start_integration_tests", lambda: done.append("tests") or True)):
        setattr(node, f"_EtnyPoXNode__{name}", value)
    node.storage = SimpleNamespace(connect=lambda attempts: True, api_up=False)

    class OnePass(threading.Event):
        def wait(self, timeout=None):
            self.set()
            return True
    monkeypatch.setattr(agent, "stop_of", lambda name: OnePass())
    node.resume_processing()
    assert done == ["heartbeat", "tests"] and node._EtnyPoXNode__start_tests_pending is False
