"""The pull of a request's images before its placement (etny-node.py
__placement_pull, placement.Images.pull, Placement._ask_placement): docker
holds an image for every reference of the enclaves of the request's compose,
its ID read and recorded, before the placement's send is asked, and the
order's start then finds them by their IDs and pulls nothing; its las runs on
a tested one and is not pulled. A reference docker refuses twice
while the registry answers and the free disk is not short refuses the image
at the second pull that ends so, 300 s after the first, its requests out for
good; every other end leaves the image to be asked for
again, and at each of them no send is asked, the slot is free and
placement.json names no placement. The pull ends within
PLACEMENT_PULL_SECONDS, removes a registry container a process left behind,
and leaves the working directory as it is. On test_enclave_images_by_id's
model of docker and on placement_net's chain with the wallet's real queue."""
import logging
import os
import time

import pytest

import compose_form
import placement
import sends
import utils
from placement_net import COMPOSE, POX, TREE, Net
from test_enclave_images_by_id import (LAS, NAME, SECURELOCK, STOCK_REGISTRY, TREE_A, TREE_B, TREE_C, TRUSTEDZONE,
                                       Docker, agent, compose, image, kept_las, las_files, node_on, on_docker, pulls,
                                       ran, run_order, tree_images)
from test_placement import kind_of
from test_placement_images import IMAGE, Clock, Store, images_on, settled
from test_placement_orders import handed, placed

SHORT = "the disk holds less than 10 GB free (ESR_MIN_FREE_STORAGE_GB)"


@pytest.fixture
def disk(agent, monkeypatch):
    """The free disk in GiB as the agent reads it, of both filesystems, 100
    until a test sets it."""
    free = [100]
    monkeypatch.setattr(agent.config, "esr_min_free_storage_gb", 10.0)
    monkeypatch.setattr(agent, "_registered_image_gc", {"at": 0, "due": False})
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_storage_bytes",
                        staticmethod(lambda path: (10 ** 13, free[0] * 1024 ** 3)))
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: free[0]))
    return free


def values_of(text=None):
    values, refusal = compose_form.compose_values((text or compose()).encode())
    assert refusal is None
    return values


def pull(node, tree=TREE_A, text=None):
    return node._EtnyPoXNode__placement_pull(tree, values_of(text))


def enclaves(tree):
    """{reference: ID} the registry of `tree` serves of an order's enclaves."""
    return tree_images(tree, SECURELOCK, TRUSTEDZONE)


@pytest.mark.parametrize("served", [tree_images(TREE_A), enclaves(TREE_A)],
                         ids=["a tree with a las", "a tree without one"])
def test_the_images_are_pulled_recorded_with_their_ids_and_the_orders_start_pulls_nothing(agent, monkeypatch, tmp_path,
                                                                                         disk, served):
    docker = Docker({TREE_A: served})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.held.add(image("tested las"))
    las_files(tmp_path)[1].write_text(kept_las(TREE_C, image("tested las")))
    before = os.getcwd()
    monkeypatch.chdir(tmp_path.parent)
    assert pull(node) == (placement.HELD, True)
    assert os.getcwd() == str(tmp_path.parent) != before
    assert pulls(docker.commands) == [SECURELOCK, TRUSTEDZONE] and docker.registry() is None
    assert utils.enclave_image_ids(str(tmp_path), TREE_A) == enclaves(TREE_A) and docker.ups == []
    assert all(docker.names[utils.tree_image_tag(reference, TREE_A)] == held
               for reference, held in enclaves(TREE_A).items())
    del docker.commands[:]
    # Held: nothing is pulled and nothing tagged for a second ask.
    assert pull(node) == (placement.HELD, False)
    assert [command[:3] for command in docker.commands] == [["docker", "image", "inspect"]]
    run_order(node, tmp_path, 1, TREE_A, compose(), trustedzones=(NAME,))
    assert pulls(docker.commands) == [] and ran(docker, 1) == {**enclaves(TREE_A), LAS: image("tested las")}


def test_a_docker_that_is_away_when_it_is_asked_for_the_images_pulls_nothing_and_they_are_asked_for_again(
        agent, monkeypatch, tmp_path, disk):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    assert pull(node) == (placement.HELD, True)
    del docker.commands[:]
    docker.away = 2
    assert pull(node) == (placement.AGAIN, "docker gave no answer whether it holds its enclave images")
    assert [command[:3] for command in docker.commands] == [["docker", "image", "inspect"],
                                                            ["docker", "version", "--format"]]
    docker.away = 1
    assert pull(node) == (placement.HELD, False) and pulls(docker.commands) == []


def test_a_tree_that_leaves_the_record_for_the_pulled_one_leaves_docker_with_its_images(agent, monkeypatch, tmp_path,
                                                                                        disk):
    docker = Docker({tree: tree_images(tree) for tree in (TREE_A, TREE_B, TREE_C)})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=2)
    for tree in (TREE_A, TREE_B, TREE_C):
        assert pull(node, tree) == (placement.HELD, True)
    assert [tree for tree, _ in utils.enclave_image_record(str(tmp_path))] == [TREE_C, TREE_B]
    assert not set(tree_images(TREE_A).values()) & docker.held
    assert set(enclaves(TREE_B).values()) | set(enclaves(TREE_C).values()) <= docker.held


def test_a_reference_docker_refuses_twice_while_the_registry_answers_refuses_the_image(agent, monkeypatch, tmp_path,
                                                                                       disk):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    docker.failing_pulls = {TRUSTEDZONE}
    node = node_on(agent, monkeypatch, tmp_path, docker)
    state, why = pull(node)
    assert state == placement.REFUSED and docker.registry() is None
    assert why == (f"the enclave images were not pulled - Error response from daemon  manifest for "
                   f"{TRUSTEDZONE.replace(':', ' ')} not found (pull 2)")
    assert pulls(docker.commands) == [SECURELOCK, TRUSTEDZONE, TRUSTEDZONE]
    # What was pulled before it stands in the record, as at a start.
    assert utils.enclave_image_ids(str(tmp_path), TREE_A) == {SECURELOCK: tree_images(TREE_A)[SECURELOCK]}


@pytest.mark.parametrize("answers, free, state", [
    (True, 5, placement.AGAIN), (True, 100, placement.REFUSED), (False, 5, placement.REFUSED)],
    ids=["its filesystem short", "its filesystem not short", "docker gives none still"])
def test_dockers_data_directory_not_read_at_the_start_is_asked_for_before_a_refusal_is_taken_as_the_images(
        agent, monkeypatch, tmp_path, disk, answers, free, state):
    """Docker gave its data directory at no start of the process: the pull
    it refuses leaves the image to be asked for again where the directory,
    asked for then, stands on a filesystem under the floor, and the next
    pull is not made while it does."""
    docker = Docker({TREE_A: tree_images(TREE_A)})
    docker.failing_pulls = {SECURELOCK}
    node = node_on(agent, monkeypatch, tmp_path, docker)
    monkeypatch.setattr(agent, "_docker_data_dir", None)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_storage_bytes", staticmethod(
        lambda path: (10 ** 13, (free if str(path) == "/srv/docker" else 100) * 1024 ** 3)))
    agent.read_docker_data_dir(node.logger)
    docker.data_dir = "/srv/docker" if answers else None
    assert pull(node)[0] == state
    asked = [command for command in docker.commands if command[:2] == ["docker", "info"]]
    assert len(asked) == 2 and agent._docker_data_dir == docker.data_dir
    del docker.commands[:]
    assert pull(node)[0] == (placement.PUT_OFF if state == placement.AGAIN else state)
    assert pulls(docker.commands) == ([] if state == placement.AGAIN else [SECURELOCK, SECURELOCK])
    assert (["docker", "info", "--format", "{{.DockerRootDir}}"] in docker.commands) is not answers


def registry_silent_after_the_second_pull(agent, docker, node, disk):
    docker.failing_pulls = {SECURELOCK}

    def during(docker, reference):
        docker.registry_silent = len([r for r, _ in docker.pull_times if r == SECURELOCK]) == 1
    docker.during_pull = during


def disk_short_after_the_second_pull(agent, docker, node, disk):
    docker.failing_pulls = {SECURELOCK}
    docker.during_pull = lambda docker, reference: disk.__setitem__(0, 5 if reference == SECURELOCK else 100)


def disk_short_before_the_pull(agent, docker, node, disk):
    disk[0] = 9


def tree_not_fetched(agent, docker, node, disk):
    node.storage.download_many = lambda *args, **bounds: False


def tree_whose_fetch_ends_at_the_bound(agent, docker, node, disk):
    def download_many(*args, **bounds):
        raise utils.DeadlinePassed("the fetch: the deadline passed")
    node.storage.download_many = download_many


def no_registry_image(agent, docker, node, disk):
    docker.forget(STOCK_REGISTRY)
    docker.hub.clear()


def registry_that_does_not_start(agent, docker, node, disk):
    docker.failing_registry = True


def registry_that_does_not_answer(agent, docker, node, disk):
    docker.registry_silent = True


def registry_still_listed_after_its_removal(agent, docker, node, disk):
    docker.during_pull = lambda docker, reference: docker.unremovable.add("registry")


def id_not_read(agent, docker, node, disk):
    docker.inspect_answers = {SECURELOCK: (0, "no image ID\n")}


def pull_ended_at_its_bound(agent, docker, node, disk):
    docker.ended_pulls = {SECURELOCK}


ENDS = {
    registry_silent_after_the_second_pull: "the enclave images were not pulled",
    disk_short_after_the_second_pull: "the enclave images were not pulled",
    disk_short_before_the_pull: SHORT,
    tree_not_fetched: "the image tree was not fetched",
    tree_whose_fetch_ends_at_the_bound: "its enclave images were not pulled within 315 s",
    no_registry_image: "the docker registry did not start - docker holds no registry image",
    registry_that_does_not_start: "the docker registry did not start",
    registry_that_does_not_answer: "the docker registry did not start - it did not answer GET /v2/ within 30 s",
    registry_still_listed_after_its_removal: "the docker registry was not removed - docker still lists it",
    id_not_read: f"docker gave no image ID of {SECURELOCK} after its pull",
    pull_ended_at_its_bound: "the enclave images were not pulled - docker pull was ended after",
}


# The state the pull answers at each of these ends, AGAIN where none is named.
STATES = {
    disk_short_before_the_pull: placement.PUT_OFF,
    tree_whose_fetch_ends_at_the_bound: placement.BOUND,
    pull_ended_at_its_bound: placement.BOUND,
}


@pytest.mark.parametrize("end", list(ENDS), ids=lambda f: f.__name__.replace("_", " "))
def test_every_other_end_of_the_pull_leaves_the_image_to_be_asked_for_again(agent, monkeypatch, tmp_path, disk, end):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    end(agent, docker, node, disk)
    state, why = pull(node)
    assert state == STATES.get(end, placement.AGAIN) and why.startswith(ENDS[end])
    assert agent._registered_image_gc["due"] is ("disk_short" in end.__name__)
    if end is disk_short_before_the_pull:
        assert pulls(docker.commands) == [] and docker.registry_runs == []


def test_the_disk_is_looked_at_before_docker_is_asked_for_images_it_holds(agent, monkeypatch, tmp_path, disk):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    assert pull(node) == (placement.HELD, True)
    del docker.commands[:]
    disk[0] = 9
    assert pull(node) == (placement.PUT_OFF, SHORT) and docker.commands == []
    assert agent._registered_image_gc["due"] is True
    disk[0] = 10
    assert pull(node) == (placement.HELD, False)


def test_a_registry_container_left_behind_is_removed_before_the_pull(agent, monkeypatch, tmp_path, disk):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.create("registry", STOCK_REGISTRY, tree=TREE_B)
    assert pull(node) == (placement.HELD, True)
    assert utils.enclave_image_ids(str(tmp_path), TREE_A) == enclaves(TREE_A)


def test_the_agents_start_removes_a_registry_container_left_behind(agent, monkeypatch):
    docker = Docker({})
    on_docker(agent, monkeypatch, docker)
    monkeypatch.setattr(agent, "_enclave_cleanup_done", False)
    docker.create("registry", STOCK_REGISTRY, tree=TREE_B)
    agent.terminate_stale_enclave_containers()
    assert docker.containers == {}


def test_the_pull_ends_within_its_bound_and_no_command_runs_past_it(agent, monkeypatch, tmp_path, disk):
    """The first pull takes the clock to the end of the pull's time: the
    pulls and the tags after it are not begun, the drop is left for the next
    one, and the registry is removed within its own bound."""
    docker = Docker({tree: tree_images(tree) for tree in (TREE_A, TREE_B)})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=1)
    assert pull(node, TREE_B) == (placement.HELD, True)
    del docker.commands[:], docker.limits[:]
    clock = [time.monotonic()]
    begun = clock[0]

    class Clock:
        def __getattr__(self, name):
            return getattr(time, name)

        def monotonic(self):
            return clock[0]

        def sleep(self, seconds):
            clock[0] += seconds
    monkeypatch.setattr(agent, "time", Clock())
    left = agent.PLACEMENT_PULL_SECONDS - agent.PLACEMENT_PULL_CLOSING_SECONDS
    assert left == 600 - 2 * 120 - 3 * 15

    def during(docker, reference):
        clock[0] = begun + left
    docker.during_pull = during
    assert pull(node) == (placement.BOUND, "its enclave images were not pulled within 315 s")
    assert pulls(docker.commands) == [SECURELOCK] and docker.registry() is None
    assert all(limit <= left for command, limit in docker.limits if command[:3] != ["docker", "rm", "-f"])
    after = docker.commands[docker.commands.index(["docker", "pull", "--", SECURELOCK]) + 1:]
    assert [command[:3] for command in after] == [["docker", "image", "inspect"], ["docker", "rm", "-f"]]
    # The tree that left the record waits for the next drop.
    assert dict(utils.enclave_image_record(str(tmp_path), utils.ENCLAVE_IMAGES_LEAVING)) == {
        TREE_B: enclaves(TREE_B)}


# ------------------------------------------------------- the placement's side

def placing(tmp_path, *pulled):
    """A Net whose images are held over a Store whose docker answers the
    pulls `pulled` in turn, with one request."""
    net, store = Net(tmp_path), Store()
    store.composes[COMPOSE] = ("compose values", None)
    store.trees.add(TREE)
    store.pulled = list(pulled)
    net.held = images_on(store)
    net.placement = net.new_placement()
    request_id = net.add()
    net.chain.mine()
    return net, store, request_id


def test_the_send_is_asked_once_docker_holds_the_images_and_after_a_pull_at_the_next_tick(tmp_path):
    net, store, request_id = placing(tmp_path, (placement.HELD, True))
    net.placement.tick(())
    assert store.pulls == [(TREE, "compose values")] and net.queue.sends == {}
    assert net.placement.file.placing["request"] == request_id and net.slot.holder == "this network"
    net.placement.tick(())
    assert store.pulls == [(TREE, "compose values")] * 2
    assert net.queue.status(net.placement.placing["key"]).state == sends.WAITING
    placed(net)
    assert net.placement.order["request"] == request_id and len(store.pulls) == 2


def test_a_reason_that_comes_during_the_pull_stops_the_placement(tmp_path):
    net, store, request_id = placing(tmp_path, (placement.HELD, True))
    net.placement.tick(())
    net.tick(("the node leaves this network",))
    assert net.placement.placing is None and net.slot.holder is None and handed(net, "_placeOrder") == set()


@pytest.mark.parametrize("ended", [(placement.AGAIN, "the docker registry did not start"),
                                   RuntimeError("docker is away")], ids=["again", "a pull that raises"])
def test_a_pull_that_does_not_end_with_the_images_asks_no_send_and_the_image_is_asked_for_again(tmp_path, ended):
    net, store, request_id = placing(tmp_path, ended)
    net.tick()
    assert net.placement.placing is None and net.slot.holder is None and net.queue.sends == {}
    assert placement.PlacementFile(tmp_path / "placement.json", POX).placing is None
    assert net.held.known[IMAGE][0] == placement.AGAIN
    net.ticks(3)
    assert len(store.pulls) == 1 and kind_of(net, request_id) is None and handed(net, "_placeOrder") == set()
    # Asked for again at its time, pulled and placed on.
    net.held.known[IMAGE] = (placement.AGAIN, 0)
    end = time.monotonic() + 10
    while net.placement.order is None and time.monotonic() < end:
        net.tick()
    assert net.placement.order["request"] == request_id


def test_a_request_whose_images_docker_holds_is_not_placed_on_while_the_disk_is_short_said_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, store, request_id = placing(tmp_path, *[(placement.PUT_OFF, SHORT)] * 3)
    clock = net.held.clock = Clock()
    for asked in range(1, 4):
        net.ticks(3)
        assert len(store.pulls) == asked and net.placement.placing is None and net.slot.holder is None
        assert kind_of(net, request_id) is None and net.queue.sends == {}
        clock.t += placement.IMAGE_AGAIN_SECONDS
        net.held.state(*IMAGE)
        settled(net.held, TREE)
    assert caplog.messages.count(f"The image {TREE}: the node places on no request of it now ({SHORT}); it is looked "
                                 f"at again every 300 s") == 1
    assert f"DO request {request_id}: no order is placed on it: {SHORT}" in caplog.messages
    end = time.monotonic() + 10
    while net.placement.order is None and time.monotonic() < end:
        net.tick()
    assert net.placement.order["request"] == request_id


def test_an_image_docker_refuses_in_two_pulls_300_s_apart_takes_its_requests_out_for_good(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    why = "the enclave images were not pulled - Error response from daemon  unexpected EOF"
    net, store, request_id = placing(tmp_path, (placement.REFUSED, why), (placement.REFUSED, why))
    clock = net.held.clock = Clock()
    net.tick()
    assert net.placement.placing is None and net.slot.holder is None and net.queue.sends == {}
    assert f"DO request {request_id}: no order is placed on it: {why}" in caplog.messages
    net.ticks(3)
    assert len(store.pulls) == 1 and kind_of(net, request_id) is None
    clock.t += placement.IMAGE_AGAIN_SECONDS
    net.held.state(*IMAGE)
    settled(net.held, TREE)
    net.ticks(2)
    assert len(store.pulls) == 2 and net.placement.placing is None and net.slot.holder is None
    assert kind_of(net, request_id) == placement.OUT and net.placement.file.out[request_id][1] == why
    another = net.add()
    net.chain.mine()
    net.ticks(3)
    assert kind_of(net, another) == placement.OUT and handed(net, "_placeOrder") == set() and len(store.pulls) == 2


def test_a_process_ended_in_the_pull_pulls_again_before_the_send_is_asked(tmp_path):
    net, store, request_id = placing(tmp_path, (placement.HELD, True))
    net.placement.tick(())
    assert net.queue.sends == {}
    net.restart()
    store.pulled = [(placement.AGAIN, "docker holds no registry image")]
    net.tick()
    assert len(store.pulls) == 2 and net.placement.placing is None and net.slot.holder is None
    assert handed(net, "_placeOrder") == set()


def test_the_pull_waits_for_the_slot_another_network_holds(tmp_path):
    net, store, request_id = placing(tmp_path, (placement.HELD, True))
    net.placement.tick(())
    net.restart()
    assert net.slot.of("another network").take()
    del store.pulls[:]
    net.tick()
    assert store.pulls == [] and net.placement.placing["request"] == request_id


def test_an_image_whose_tree_does_not_stand_any_more_is_not_pulled(tmp_path):
    net, store, request_id = placing(tmp_path)
    store.trees.discard(TREE)
    assert net.held.pull(*IMAGE) == (placement.AGAIN, "its image is not held") and store.pulls == []
