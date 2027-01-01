"""The stored challenge before the placement (placement.Challenges, asked by
Placement._judge and _ask_placement): of a request whose placement the PoX
takes the challenge (metadata1 field 4) is fetched and held to the form of an
order's stored challenge (utils.order_challenge) before anything of its image
is named or fetched and before the node places. A line that is no envelope of
a suite 2 challenge, a content the node refuses and a bound passed put the
request out for good; a challenge nobody serves is asked for again and the
request placed on once it comes, other requests' challenges fetched
meanwhile; a placement of placement.json whose challenge is not held is
forgotten before its send. On placement_net's chain, the challenges read and
fetched through the agent's own hooks (etny-node.py
__placement_fetch_challenge, __placement_challenge) over a stand-in of
Storage.fetch_file."""
import base64
import logging
import threading
import time
from types import SimpleNamespace

import pytest

import placement
import utils
from placement_net import CODE, COMPOSE, INPUT, TREE, TRUSTEDZONE, Net
from stored_challenges import envelope, line
from test_order_run import agent
from test_placement import kind_of, taken
from test_placement_images import Clock, Store, images_on, settled
from test_placement_orders import handed

LOG = logging.getLogger("test-placement-challenge")
FIELD = "its challenge (metadata1 field 4)"
JSON_ENVELOPE = base64.b64encode(b'{"ciphertext":"ab","nonce":"00","authTag":"00","x":"1","y":"2"}')


def strings_of(stored):
    """A request's strings that name the challenge of the bytes `stored`."""
    return (f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{utils.unixfs_cid(stored)}:certificate", f"v3:{CODE}", f"v4:{INPUT}", "")


class Lodged:
    """The network's challenges over the agent's hooks, its base path
    `folder`: Storage.fetch_file writes the bytes `served` holds of a CID,
    raises what `raises` holds of it, waits for its Event of `hold` first,
    and passes its deadline for any other; each ask recorded in `fetched`
    with the bound and the time it was given."""

    def __init__(self, agent, folder):
        folder.mkdir()
        self.folder = folder
        self.served, self.raises, self.hold, self.fetched = {}, {}, {}, []
        self.clock = Clock()
        node = object.__new__(agent.EtnyPoXNode)
        node.logger = LOG
        node.cache_config = SimpleNamespace(base_path=folder)
        node.storage = SimpleNamespace(fetch_file=self.fetch_file)
        self.node = node
        self.challenges = placement.Challenges(LOG, self.clock)
        self.challenges.attach(node._EtnyPoXNode__placement_fetch_challenge, node._EtnyPoXNode__placement_challenge)

    def fetch_file(self, cid, deadline, limit, dial=None):
        assert dial is not None
        self.fetched.append((cid, limit.bound, deadline - self.clock()))
        if cid in self.hold:
            assert self.hold[cid].wait(10)
        if cid in self.raises:
            raise self.raises[cid]
        if cid not in self.served:
            raise utils.DeadlinePassed(f"the fetch of {cid}: the deadline passed")
        (self.folder / cid).write_bytes(self.served[cid])

    def serve(self, *stored):
        self.served.update((utils.unixfs_cid(data), data) for data in stored)

    def asked(self):
        return [cid for cid, _, _ in self.fetched]

    def settle(self):
        """Waits until no fetch runs."""
        end = time.monotonic() + 10
        while time.monotonic() < end:
            with self.challenges.lock:
                if not self.challenges.fetching:
                    return
            time.sleep(0.01)
        raise AssertionError("the fetches of the challenges did not end")


@pytest.fixture
def lodged(agent, tmp_path):
    return Lodged(agent, tmp_path / "node")


def net_of(tmp_path, lodged):
    """A Net whose challenges are `lodged`'s and whose images a Store's, held
    by nobody yet."""
    net = Net(tmp_path)
    net.store = Store()
    net.held = images_on(net.store)
    net.challenges = lodged.challenges
    net.placement = net.new_placement()
    return net


def ask(net, stored):
    request_id = net.add(strings=strings_of(stored))
    net.chain.mine()
    return request_id


LINES = {"AAAA": ("form", b"AAAA"), "the JSON envelope of suite 1": ("form", JSON_ENVELOPE),
         "another suite": ("suite", line(suite="005000020002")), "another kind": ("kind", line(kind=3)),
         "an order's id": ("orderId", line(order=7)), "another length": ("lengths", line(16)),
         "no point of the curve": ("point", line(point=b"\x04" + bytes(96)))}


def test_a_request_whose_stored_line_is_no_envelope_is_out_for_good_and_nothing_of_its_image_is_fetched(
        tmp_path, lodged):
    net = net_of(tmp_path, lodged)
    requests = {}
    for name, (why, stored) in LINES.items():
        lodged.serve(stored)
        requests[ask(net, stored)] = why
    for _ in range(3):
        net.tick()
        lodged.settle()
    assert {i: net.placement.file.out[i][1] for i in requests} == {
        i: f"{FIELD} is no envelope of a suite 2 challenge ({why})" for i, why in requests.items()}
    assert sorted(lodged.asked()) == sorted(utils.unixfs_cid(stored) for _, stored in LINES.values())
    assert net.store.fetched == [] and net.held.known == {} and net.held.named == set()
    assert handed(net, "_placeOrder") == set() and net.slot.holder is None


@pytest.mark.parametrize("stored, why", [
    (line() + b"\n", "is not standard base64"), (b"A" * 65_540, "is longer than 65536 bytes")],
    ids=["a line feed after it", "65,540 bytes"])
def test_a_request_whose_stored_line_is_outside_its_base64_form_is_out_for_good(tmp_path, lodged, stored, why):
    net = net_of(tmp_path, lodged)
    lodged.serve(stored)
    request_id = ask(net, stored)
    taken(net)
    lodged.settle()
    assert taken(net) == [] and net.placement.file.out[request_id][1] == f"{FIELD} {why}"


def test_a_challenge_not_served_is_judged_again_and_its_request_placed_on_once_it_is(tmp_path, lodged, caplog):
    caplog.set_level(logging.INFO)
    net = net_of(tmp_path, lodged)
    stored = line()
    cid = utils.unixfs_cid(stored)
    request_id = ask(net, stored)
    for _ in range(3):
        assert taken(net) == []
        lodged.settle()
    assert kind_of(net, request_id) is None and net.store.fetched == []
    assert f"DO request {request_id}: not now: its challenge is not held: it is fetched before the node places" in \
        caplog.messages
    assert f"The challenge {cid} is not held (the fetch of {cid}: the deadline passed); it is fetched again in 300 s" \
        in caplog.messages
    # Within the bound of an order's challenge and a try's time, once in 300 s.
    assert lodged.fetched == [(cid, 65_537, 120)] and placement.CHALLENGE_TRY_SECONDS <= placement.ORDER_FETCH_SECONDS
    lodged.serve(stored)
    lodged.clock.t += placement.IMAGE_AGAIN_SECONDS
    assert taken(net) == []
    lodged.settle()
    assert lodged.asked() == [cid] * 2
    # Held: only now is its image asked for, and the node places once it holds it.
    assert taken(net) == [] and net.held.named == {TREE}
    assert settled(net.held, TREE)[0] == placement.HELD
    for _ in range(4):
        net.tick()
    assert len(handed(net, "_placeOrder")) == 1 and net.placement.order["request"] == request_id
    assert lodged.asked() == [cid] * 2


@pytest.mark.parametrize("raised, why", [
    (utils.BoundReached("c", f"{FIELD} holds more than 65537 bytes"), f"{FIELD} holds more than 65537 bytes"),
    (utils.OtherBytes("c", "Kubo's copy gives another CID"), f"no bytes of {FIELD} give its CID"),
    (utils.ArchiveRefused("c", "a directory"), f"{FIELD} names content the node refuses")],
    ids=["a bound reached", "Kubo's copy of other bytes", "content refused"])
def test_a_challenge_whose_fetch_is_refused_takes_its_request_out_for_good(tmp_path, lodged, raised, why):
    net = net_of(tmp_path, lodged)
    stored = line()
    lodged.raises[utils.unixfs_cid(stored)] = raised
    request_id = ask(net, stored)
    taken(net)
    lodged.settle()
    assert taken(net, 2) == [] and net.placement.file.out[request_id][1] == why and len(lodged.fetched) == 1
    assert net.store.fetched == [] and lodged.challenges.known == {}


def test_challenges_nobody_serves_hold_no_other_back(tmp_path, lodged):
    """Three hang; the fourth thread serves those after them, each at its
    first try before any that was tried."""
    net = net_of(tmp_path, lodged)
    hanging = [line(seed=n) for n in range(3)]
    for stored in hanging:
        lodged.hold[utils.unixfs_cid(stored)] = threading.Event()
        ask(net, stored)
    assert taken(net) == []
    served = [line(seed=10 + n) for n in range(5)]
    lodged.serve(*served)
    for stored in served:
        ask(net, stored)
    end = time.monotonic() + 10
    while len(list(lodged.folder.iterdir())) < 5 and time.monotonic() < end:
        taken(net)
        time.sleep(0.01)
    assert sorted(path.name for path in lodged.folder.iterdir()) == sorted(map(utils.unixfs_cid, served))
    assert lodged.challenges.fetching >= 3
    for event in lodged.hold.values():
        event.set()
    lodged.settle()


def test_challenges_whose_threads_do_not_start_are_fetched_at_a_later_ask(monkeypatch, lodged):
    """No thread starts for five challenges, more than are fetched at once:
    each ask raises what the start raised, and the first ask once threads
    start fetches them all."""
    challenges, stored = lodged.challenges, [line(seed=n) for n in range(5)]
    cids = [utils.unixfs_cid(data) for data in stored]
    lodged.serve(*stored)

    class Unstarted:
        def __init__(self, **kwargs):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")
    with monkeypatch.context() as patched:
        patched.setattr(placement, "threading", SimpleNamespace(Thread=Unstarted))
        for cid in cids:
            with pytest.raises(RuntimeError, match="can't start new thread"):
                challenges.state(cid)
    assert lodged.asked() == [] and challenges.fetching == 0
    assert challenges.state(cids[4]) == (placement.WANTED, None)
    lodged.settle()
    assert sorted(lodged.asked()) == sorted(cids)
    assert [challenges.state(cid) for cid in cids] == [(placement.HELD, None)] * 5


def test_at_most_four_are_fetched_at_once_and_those_not_tried_yet_go_before_those_tried(lodged):
    challenges, cids = lodged.challenges, [utils.unixfs_cid(line(seed=n)) for n in range(7)]
    for cid in cids[:2]:
        assert challenges.state(cid) == (placement.WANTED, None)
    lodged.settle()
    lodged.hold.update((cid, threading.Event()) for cid in cids[2:6])
    for cid in cids[2:6]:
        challenges.state(cid)
    lodged.clock.t += placement.IMAGE_AGAIN_SECONDS
    for cid in cids[:2] + cids[6:]:
        challenges.state(cid)
    assert challenges.fetching == placement.CHALLENGES_AT_ONCE == 4
    assert (challenges.untried, challenges.tried) == (cids[6:], cids[:2])
    for cid in cids[2:6]:
        lodged.hold[cid].set()
    lodged.settle()
    assert lodged.asked()[6] == cids[6] and sorted(lodged.asked()[7:]) == sorted(cids[:2])


def test_nothing_is_fetched_of_a_request_the_pox_refuses_or_while_the_node_takes_no_order(tmp_path, lodged):
    net = net_of(tmp_path, lodged)
    request_id = net.add(strings=strings_of(line()), bid=1)
    net.chain.mine()
    assert taken(net, 2) == []
    net.at("bid", request=request_id, bid=10 ** 12)
    net.chain.mine()
    assert taken(net, 2, holding=("the node leaves this network",)) == []
    assert lodged.fetched == [] and lodged.challenges.known == {}


@pytest.mark.parametrize("stored, kind", [(line(), None), (b"AAAA", placement.OUT)],
                         ids=["not fetched yet", "no envelope"])
def test_a_placement_of_placement_json_whose_challenge_is_not_held_is_forgotten_before_its_send(tmp_path, lodged,
                                                                                               stored, kind):
    """A placement.json an earlier process wrote names the placement, of whose
    send nothing is signed."""
    net = net_of(tmp_path, lodged)
    net.store.composes[COMPOSE] = ("compose values", None)
    net.store.trees.add(TREE)
    request_id = ask(net, stored)
    created = net.client.view("getDORequestStamp", request_id, block=net.chain.head).createdAt
    net.placement.file.hold(placing={"request": request_id, "offer": 100, "key": f"place:{request_id}:100",
                                     "created": int(created)})
    lodged.serve(stored)
    if kind is not None:
        (lodged.folder / utils.unixfs_cid(stored)).write_bytes(stored)
    net.restart()
    net.tick()
    assert net.placement.placing is None and net.slot.holder is None and net.queue.sends == {}
    assert net.placement.file.placing is None and net.store.pulls == []
    lodged.settle()
    for _ in range(4):
        net.tick()
    assert kind_of(net, request_id) == kind
    assert (net.placement.order is not None) == (kind is None)


def test_the_agents_read_of_a_stored_challenge_holds_it_to_its_cid_and_its_form(lodged):
    read = lodged.node._EtnyPoXNode__placement_challenge
    stored = line()
    cid = utils.unixfs_cid(stored)
    assert read(cid) is None
    (lodged.folder / cid).write_bytes(stored[:-4])
    assert read(cid) is None
    (lodged.folder / cid).write_bytes(stored)
    assert read(cid) == (stored.decode(), None)
    (lodged.folder / TREE).mkdir()
    assert read(TREE) is None
    named = utils.dag_pb_file_cidv0(stored)
    (lodged.folder / named).write_bytes(stored)
    assert read(named) == (None, f"{FIELD} is not the raw CIDv1 of its bytes")
    assert len(envelope()) == 1776 and lodged.fetched == []


def test_the_challenges_of_a_network_are_one_in_the_process():
    assert placement.challenges_of("a network", LOG) is placement.challenges_of("a network", LOG)
    assert placement.challenges_of("a network", LOG) is not placement.challenges_of("another network", LOG)
