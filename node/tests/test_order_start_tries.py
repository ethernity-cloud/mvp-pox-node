"""The two tries of an order's start inside its start window (etny-node.py
__start_enclave_environment, __prepare_again, __run_order): a trustedzone is
started once for an order's bucket. A registry container that does not start
or gives no answer, and an `up` of the first services that exits other than 0
or is ended at its bound, are tried a second time once everything started is
removed and the order's bucket is prepared again; an `up` of the securelock
that fails is run again for its container alone, the first services left
standing. A second failure of the registry or of the first services closes
the order; one of the securelock does not: the order runs without it, its
start is sent and what the trustedzone signs is posted, and the node is kept
off its image tree for a day, or until a run of it starts its securelock. An
order whose
compose has a las and for which docker holds no tested one is closed before
anything of it starts. An integration test's start has one try. test_order_bucket's order, its object store and
its queue, on test_enclave_images_by_id's model of docker, whose trustedzone
writes its start object into the bucket as its container starts and signs
its result once its start is sent."""
import logging
import time
from types import SimpleNamespace

import pytest

import compose_form
import order_run
import placement
import utils
from placement_net import Net
from placement_net import TREE as REQUEST_TREE
from store_standin import ORDER_STORE, AdminStore
from test_enclave_images_by_id import (LAS, SECURELOCK, STOCK_REGISTRY, TRUSTEDZONE, Docker, image, kept_las,
                                       on_docker, split_options, tree_images)
from test_order_bucket import BUCKET, Client, Mined, bucket_node, written_by_the_enclave
from test_order_run import BUILD, BUILD_TEXT, COMPOSE_TEXT, ORDER, TREE, agent, run
from test_order_run import TRUSTEDZONE as NAME
from test_placement import kind_of
from test_placement_images import HELD_IMAGE, IMAGE, Clock, Store, images_on
from test_placement_orders import placed

TZ, SL = "etny-trustedzone", "etny-securelock"
NETWORK = "bloxberg_testnet"
DOCKER_ERROR = "Error response from daemon: failed to create task for container"
NOT_STARTED = "the enclave containers did not start - Error response from daemon  failed to create task for container"
SL_NOT_STARTED = NOT_STARTED.replace("enclave containers", "securelock container")
NO_ANSWER = "the docker registry did not start - it did not answer GET /v2/ within 30 s"


class Failing(Docker):
    """The model of docker whose `up` of a service of `fails` exits 1 as
    many times as it says, none of its services started, or, where
    `started_first`, the services started before it does; `ended` as many
    `up`s are ended at their bound; `silent` as many registries give no
    answer and `unstarted` as many are not started. `tries` gets the services
    of each `up`, `anew` whether it was asked to make them anew alone."""

    def __init__(self, registries):
        super().__init__(registries)
        self.fails = {}
        self.started_first = False
        self.ended = self.silent = self.unstarted = 0
        self.tries = []
        self.anew = []
        self.on_failure = lambda: None

    def compose(self, args):
        options, operands = split_options(args[1:], valued=("-p", "-f", "--pull"))
        if operands[0] != "up" or operands[1:] == ["swift-stream"]:
            return super().compose(args)
        services = operands[1:]
        self.tries.append(services)
        self.anew.append("--force-recreate" in options and "--no-deps" in options)
        failing = [service for service in services if self.fails.get(service)]
        if self.ended:
            self.ended -= 1
            return None, ""
        if not failing or self.started_first:
            args = args if "--pull" in args else args[:-len(services)] + ["--pull", "never"] + services
            done = super().compose(args)
        if not failing:
            return done
        self.fails[failing[0]] -= 1
        self.on_failure()
        return 1, DOCKER_ERROR

    def run_registry(self, args):
        self.failing_registry = self.unstarted > 0
        self.unstarted -= self.failing_registry
        return super().run_registry(args)

    def answers(self, host, port, seconds):
        self.registry_silent = self.silent > 0
        self.silent -= self.registry_silent
        return super().answers(host, port, seconds)


class Order:
    """ORDER run by process_order on a Failing docker, its trustedzones'
    task wallets in `wallets`, each start of one in its turn; `found` what
    the bucket held of a start object as each trustedzone started; `admin`
    the object store's users (store_standin.AdminStore)."""

    def __init__(self, agent, monkeypatch, tmp_path, stagger=90.0):
        removal = agent.remove_enclave_environment
        self.client = Client()
        self.admin = AdminStore(monkeypatch)
        self.node, self.events, self.results = bucket_node(agent, monkeypatch, tmp_path, self.client, start=False)
        base = self.node.cache_config.base_path
        self.docker = docker = Failing({TREE: tree_images(TREE, SECURELOCK, TRUSTEDZONE)})
        on_docker(agent, monkeypatch, docker)
        for name, value in (("remove_enclave_environment", removal), ("_environment_standing", None),
                            ("registry_image", {"id": STOCK_REGISTRY, "held": True, "pull_after": 0.0, "said": ""}),
                            ("REGISTRY_ID_FILE", str(tmp_path / "registry-image.id")),
                            ("await_enclave_runtime", lambda name, timeout: (True, 0.0)),
                            ("_buckets_unprepared", {}), ("_store_users_unmade", None),
                            ("integration_test_passed", {})):
            monkeypatch.setattr(agent, name, value)
        monkeypatch.setattr(agent.config, "enclave_start_stagger_seconds", stagger)
        monkeypatch.setattr(agent.config, "enclave_image_trees_kept", 5)
        monkeypatch.setattr(placement, "_images", {})
        node = self.node
        del node._EtnyPoXNode__start_enclave_environment
        node.cache_config = SimpleNamespace(base_path=base, tested_las_filepath=lambda name: base / f"las-{name}.yml",
                                            tested_las_id_filepath=lambda name: base / f"las-{name}.id")
        node.storage.download_many = lambda hashes, **bounds: True
        self.wallets, self.found = [], []
        docker.at_start[TZ] = self.trustedzone_starts
        node._EtnyPoXNode__sender = Mined(node._EtnyPoXNode__etny, on_want=self.asked)

    def trustedzone_starts(self, docker):
        self.found.append(order_run.START_OBJECT in self.client.buckets[BUCKET])
        self.wallets.append("0x%040x" % (0xA0 + len(self.wallets)))
        self.client.buckets[BUCKET][order_run.START_OBJECT] = (f"v1:{ORDER}:{self.wallets[-1]}:{'ab' * 32}").encode()

    def asked(self, key):
        """The start sent: the trustedzone signs its result."""
        if key == f"start:{ORDER}":
            self.client.buckets[BUCKET].update(written_by_the_enclave())

    def run(self):
        run(self.node)
        return self

    def sent(self):
        return [key for key, *_ in self.node._EtnyPoXNode__sender.wanted]

    def prepared(self):
        """How many times the order's bucket was made."""
        return sum(call[:2] == ("make_bucket", BUCKET) for call in self.client.calls)

    def posted(self):
        """The order ended with its start of the last trustedzone's wallet
        and its result, no closing asked, and no container left."""
        wanted = self.node._EtnyPoXNode__sender.wanted
        assert self.results == [] and self.sent() == [f"start:{ORDER}", f"result:{ORDER}"]
        assert wanted[0][1].lower() == self.wallets[-1] and wanted[1][1].startswith("v3:0x")
        assert self.left() == []
        return True

    def left(self):
        """The containers docker holds but the object store's."""
        return [name for name in self.docker.containers if name != "etny-swift-stream"]

    def images(self):
        return placement.images_of(NETWORK, self.node.logger)


def test_an_order_whose_securelock_does_not_start_at_either_try_runs_without_it_and_is_not_closed(
        agent, monkeypatch, tmp_path, caplog):
    order = Order(agent, monkeypatch, tmp_path)
    order.docker.fails = {SL: 2}
    order.run()
    assert order.posted() and len(order.wallets) == 1 and order.prepared() == 1
    assert order.docker.tries == [[TZ], [SL], [SL]] and order.docker.anew == [False, False, True]
    removed = [command for command in order.docker.commands if command == ["docker", "rm", "-f", "-v", SL]]
    assert len(removed) == 1
    assert (f"Order {ORDER}: its run goes on without its securelock ({SL_NOT_STARTED}): its start is sent and what its "
            f"trustedzone signs is posted; for 86400 s, or until a run of the image tree {TREE} starts its securelock, "
            f"the node places on no request of that tree and accepts no hand-over of it, and its place on a reservation "
            f"of it waits") in caplog.messages
    assert order.images().unstarted(TREE) == (f"the securelock's container of its image tree did not start on this "
                                              f"node for order {ORDER}")


def first_up_exits_1(docker):
    docker.fails = {TZ: 1}


def first_up_ended_at_its_bound(docker):
    docker.ended = 1


def registry_not_started(docker):
    docker.unstarted = 1


def registry_without_an_answer(docker):
    docker.silent = 1


def registry_silent_after_its_second_failed_pull(docker, times=1):
    """The registry answers before the pulls of each of the first `times`
    starts, both pulls of the securelock fail there, and it is silent from
    the second on."""
    def pulling(docker, reference):
        before = sum(pulled == reference for pulled, _ in docker.pull_times)
        docker.failing_pulls = {SECURELOCK} if before < 2 * times else set()
        if reference == SECURELOCK and before < 2 * times and before % 2:
            docker.silent = 1
    docker.during_pull = pulling


@pytest.mark.parametrize("once, tries", [(first_up_exits_1, [[TZ], [TZ], [SL]]),
                                         (first_up_ended_at_its_bound, [[TZ], [TZ], [SL]]),
                                         (registry_not_started, [[TZ], [SL]]),
                                         (registry_without_an_answer, [[TZ], [SL]]),
                                         (registry_silent_after_its_second_failed_pull, [[TZ], [SL]])],
                         ids=lambda v: v.__name__.replace("_", " ") if callable(v) else "")
def test_a_failure_of_the_registry_or_of_the_first_services_that_does_not_come_again_lets_the_run_go_on(
        agent, monkeypatch, tmp_path, once, tries):
    order = Order(agent, monkeypatch, tmp_path)
    once(order.docker)
    order.run()
    assert order.posted() and order.docker.tries == tries and order.prepared() == 2
    assert len(order.wallets) == 1 and order.images().unstarted(TREE) is None


def test_a_securelock_that_starts_at_its_second_try_leaves_the_trustedzone_standing(agent, monkeypatch, tmp_path):
    order = Order(agent, monkeypatch, tmp_path)
    order.docker.fails = {SL: 1}
    order.run()
    assert order.posted() and order.docker.tries == [[TZ], [SL], [SL]] and len(order.wallets) == 1
    assert order.prepared() == 1 and order.images().unstarted(TREE) is None


@pytest.mark.parametrize("fail, why, tries", [
    (lambda docker: docker.fails.update({TZ: 9}), NOT_STARTED, [[TZ], [TZ]]),
    (lambda docker: setattr(docker, "silent", 9), NO_ANSWER, []),
], ids=["the first services", "the registry"])
def test_a_second_failure_of_the_registry_or_of_the_first_services_closes_the_order_and_there_is_no_third_try(
        agent, monkeypatch, tmp_path, fail, why, tries):
    order = Order(agent, monkeypatch, tmp_path)
    fail(order.docker)
    order.run()
    assert order.results == [(ORDER, f"Order {ORDER}: Task execution failed, {why}")]
    assert order.sent() == [f"close:{ORDER}"] and order.docker.tries == tries and order.prepared() == 2
    assert order.left() == [] and len(order.docker.registry_runs) == (2 if tries == [] else 1)


@pytest.mark.parametrize("silent, prepared", [(True, 2), (False, 1)],
                         ids=["a registry silent after it", "a registry that answers after it"])
def test_a_second_failed_pull_closes_the_order_at_the_first_try_only_where_the_registry_answers(agent, monkeypatch,
                                                                                               tmp_path, silent,
                                                                                               prepared):
    order = Order(agent, monkeypatch, tmp_path)
    if silent:
        registry_silent_after_its_second_failed_pull(order.docker, times=2)
    else:
        order.docker.failing_pulls = {SECURELOCK}
    order.run()
    (_, why), = order.results
    assert why.startswith(f"Order {ORDER}: Task execution failed, the enclave images were not pulled - ")
    assert order.sent() == [f"close:{ORDER}"] and order.prepared() == prepared and order.docker.tries == []
    assert order.left() == [] and len(order.docker.registry_runs) == prepared


def built_with_a_las(order):
    """The compose of the certified build the order's tree holds has a las."""
    text = BUILD_TEXT.replace("services:\n", "services:\n  las:\n    image: localhost:5000/etny-las\n", 1).encode()
    compose, base = utils.unixfs_cid(text), order.node.cache_config.base_path
    (base / compose).write_bytes(text)
    order.node._EtnyPoXNode__certified_builds.found[TREE] = {NAME: [BUILD.tree, compose, "sha256:" + "ab" * 32]}
    return base


def test_an_order_without_a_tested_las_is_closed_with_nothing_started_and_its_bucket_prepared_once(
        agent, monkeypatch, tmp_path):
    order = Order(agent, monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "TESTED_LAS_AGAIN_SECONDS", 0.05)
    built_with_a_las(order)
    order.run()
    assert order.results == [(ORDER, f"Order {ORDER}: Task execution failed, the order runs on no tested LAS - docker "
                                     f"holds no tested LAS of {NAME}")]
    assert order.sent() == [f"close:{ORDER}"] and order.docker.tries == [] and order.prepared() == 1
    assert order.left() == [] and order.images().unstarted(TREE) is None


def test_an_order_whose_tree_has_no_las_runs_on_the_tested_one_of_its_trustedzone(agent, monkeypatch, tmp_path):
    order = Order(agent, monkeypatch, tmp_path)
    (built_with_a_las(order) / f"las-{NAME}.id").write_text(kept_las("QmTested", image("tested las")))
    order.docker.held.add(image("tested las"))
    order.run()
    assert order.posted() and order.prepared() == 1 and order.docker.tries == [["las", TZ], [SL]]
    assert [images for _, images, _ in order.docker.ups][0][LAS] == image("tested las")


def test_the_start_object_of_the_first_trys_trustedzone_is_not_in_the_bucket_when_the_second_starts(
        agent, monkeypatch, tmp_path):
    order = Order(agent, monkeypatch, tmp_path)
    order.docker.fails, order.docker.started_first = {TZ: 1}, True
    order.run()
    assert len(order.wallets) == 2 and order.found == [False, False]
    assert order.posted()


def test_what_the_first_try_started_and_is_not_removed_ends_the_start_with_its_failure(agent, monkeypatch, tmp_path):
    order = Order(agent, monkeypatch, tmp_path)
    order.docker.fails, order.docker.started_first = {TZ: 1}, True
    order.docker.unremovable = {TZ}
    order.run()
    assert order.results == [(ORDER, f"Order {ORDER}: Task execution failed, {NOT_STARTED}")]
    assert order.docker.tries == [[TZ]] and order.prepared() == 1


def test_with_no_stagger_the_second_try_starts_the_securelock_apart(agent, monkeypatch, tmp_path):
    order = Order(agent, monkeypatch, tmp_path, stagger=0.0)
    order.docker.fails = {SL: 3}
    order.run()
    assert order.posted() and [sorted(tried) for tried in order.docker.tries] == [sorted([SL, TZ]), [TZ], [SL], [SL]]
    assert len(order.wallets) == 1 and order.images().unstarted(TREE) is not None


def test_the_second_preparation_of_an_order_forces_its_probe_plan_as_its_first(agent, monkeypatch, tmp_path):
    order = Order(agent, monkeypatch, tmp_path)
    pending, spent = [True], []
    order.node._EtnyPoXNode__advertised_record = lambda: ("a trustedzone", {})
    order.node._EtnyPoXNode__record_store = SimpleNamespace(
        probe_first_pending=lambda image: pending[0],
        consume_probe_first=lambda image: (spent.append(image), pending.__setitem__(0, False)))
    order.docker.fails = {TZ: 1}
    order.run()
    assert order.posted() and order.prepared() == 2 and spent == ["a trustedzone"]
    assert b"ETNY_PROBE_FIRST=1\n" in order.client.buckets[BUCKET][".env"]


# ----------------------------------------------------- the start itself

def start(order, seconds=900, text=COMPOSE_TEXT, **prepare):
    values, refusal = compose_form.compose_values(text.encode())
    assert refusal is None
    order.node._EtnyPoXNode__write_order_compose(ORDER, values, ORDER_STORE)
    return order.node._EtnyPoXNode__start_enclave_environment(TREE, values, time.monotonic() + seconds, **prepare)


def in_the_bucket(order):
    order.client.buckets[BUCKET] = {}


def test_an_integration_tests_start_whose_securelock_does_not_start_fails_at_its_one_try(agent, monkeypatch, tmp_path):
    order = Order(agent, monkeypatch, tmp_path)
    in_the_bucket(order)
    order.docker.fails = {SL: 1}
    with pytest.raises(agent.EnclaveFailed, match=f"^{SL_NOT_STARTED}$"):
        start(order)
    assert order.docker.tries == [[TZ], [SL]] and order.docker.containers == {}
    order.docker.fails, order.docker.tries = {TZ: 1}, []
    with pytest.raises(agent.EnclaveFailed, match=f"^{NOT_STARTED}$"):
        start(order)
    assert order.docker.tries == [[TZ]]


def test_a_start_window_that_ends_between_the_securelocks_two_tries_leaves_the_first_services_up(agent, monkeypatch,
                                                                                               tmp_path):
    order = Order(agent, monkeypatch, tmp_path)
    in_the_bucket(order)
    order.docker.fails = {SL: 1}
    order.docker.on_failure = lambda: time.sleep(1.2)
    assert start(order, 1, prepare=lambda: None) == "the enclave environment did not start by its deadline"
    assert order.docker.tries == [[TZ], [SL]] and list(order.docker.containers) == [TZ]


@pytest.mark.parametrize("missing, tries", [(SECURELOCK, [[TZ]]), (TRUSTEDZONE, [])],
                         ids=["the securelock's", "the first's"])
def test_an_inspect_that_finds_no_image_is_not_tried_again(agent, monkeypatch, tmp_path, missing, tries):
    """On a docker-compose that takes no `--pull never` each service's image
    is asked of docker before its `up`."""
    order = Order(agent, monkeypatch, tmp_path)
    in_the_bucket(order)
    monkeypatch.setattr(agent, "_compose_up", utils.ComposeUp("1.25.5", ("--no-build",), False))
    prepared = []
    order.docker.at_start[TZ] = lambda docker: None
    inspected = order.docker.run

    def run_docker(args, bound):
        if (list(args) == ["docker", "image", "inspect", "--format", "{{.Id}}", "--", missing]
                and order.docker.registry() is None):
            return 1, ""
        return inspected(args, bound)
    monkeypatch.setattr(agent, "run_subprocess_bounded", run_docker)
    monkeypatch.setattr(agent.EtnyPoXNode, "_EtnyPoXNode__image_id_read", staticmethod(
        lambda name, seconds=None: (True, order.docker.names.get(name))))
    if missing == SECURELOCK:
        assert start(order, prepare=lambda: prepared.append(True)).startswith(
            "the securelock container did not start - docker holds no image")
    else:
        with pytest.raises(agent.EnclaveFailed, match="^the enclave containers did not start - docker holds no image"):
            start(order, prepare=lambda: prepared.append(True))
    assert order.docker.tries == tries and prepared == []


# ------------------------------------------------------ the placement after it

@pytest.mark.parametrize("end", ["a day later", "a run of it started its securelock", "the next process"])
def test_no_request_of_a_tree_run_without_its_securelock_is_placed_on_until_the_mark_ends(tmp_path, caplog, end):
    caplog.set_level(logging.INFO)
    net, store, clock = Net(tmp_path), Store(), Clock()
    compose = next(iter(net.images.values()))["dockerComposeHash"]
    store.composes[compose] = ("compose values", None)
    store.trees.add(REQUEST_TREE)
    net.held = images_on(store, clock)
    net.placement = net.new_placement()
    net.held.ran_without_securelock(REQUEST_TREE, 9)
    request_id = net.add()
    net.chain.mine()
    net.ticks(3)
    assert net.placement.order is None and net.placement.placing is None and kind_of(net, request_id) is None
    assert [m for m in caplog.messages if m.startswith(f"DO request {request_id}: ")] == [
        f"DO request {request_id}: not now: the securelock's container of its image tree did not start on this node "
        f"for order 9"]
    assert REQUEST_TREE not in net.held.named
    # An acceptance reads what keeps the node off the tree beside the image's
    # state, which stays as it is.
    assert net.held.kept_off(REQUEST_TREE, IMAGE[2]) is not None
    assert net.held.state(*IMAGE) == (placement.HELD, HELD_IMAGE)
    clock.t += 86399
    net.held.securelock_started("another image tree")
    net.ticks(3)
    assert net.placement.order is None and net.placement.placing is None
    if end == "a day later":
        clock.t += 1
    elif end == "the next process":
        net.held = images_on(store, clock)
        net.restart()
    else:
        net.held.securelock_started(REQUEST_TREE)
    placed(net)
    assert net.placement.order["request"] == request_id


@pytest.mark.parametrize("of", ["an order", "an order whose securelock starts at its second try", "a test",
                                "a test whose compose has no securelock"])
def test_a_run_that_starts_the_securelock_of_a_tree_ends_its_mark(agent, monkeypatch, tmp_path, of):
    order = Order(agent, monkeypatch, tmp_path)
    for tree in (TREE, "another tree"):
        order.images().ran_without_securelock(tree, 9)
    if of.startswith("a test"):
        in_the_bucket(order)
        start(order, text=BUILD_TEXT if "no securelock" in of else COMPOSE_TEXT)
    else:
        order.docker.fails = {SL: 1} if "second try" in of else {}
        order.run()
        assert order.posted()
    assert (order.images().unstarted(TREE) is not None) == ("no securelock" in of)
    assert order.images().unstarted("another tree") is not None


@pytest.mark.parametrize("end", ["a day later", "its integration test passed"])
def test_a_request_of_a_certified_build_every_member_refused_is_placed_on_once_the_refusal_counts_no_more(
        tmp_path, caplog, end):
    caplog.set_level(logging.INFO)
    net, store, clock = Net(tmp_path), Store(), Clock()
    compose = next(iter(net.images.values()))["dockerComposeHash"]
    store.composes[compose] = ("compose values", None)
    store.trees.add(REQUEST_TREE)
    net.held = images_on(store, clock)
    net.placement = net.new_placement()
    build = net.held.state(*IMAGE)[1].build
    net.held.refused_by_members(build, 9)
    request_id = net.add()
    net.chain.mine()
    net.ticks(3)
    assert net.placement.order is None and net.placement.placing is None and kind_of(net, request_id) is None
    assert [m for m in caplog.messages if m.startswith(f"DO request {request_id}: ")] == [
        f"DO request {request_id}: not now: the CAS of every member asked refused the trustedzone of the certified "
        f"build {build.tree} its image tree holds, for order 9"]
    clock.t += 86399
    net.held.admitted("another build's tree")
    net.ticks(3)
    assert net.placement.order is None and net.placement.placing is None
    if end == "a day later":
        clock.t += 1
    else:
        net.held.admitted(build.tree)
    placed(net)
    assert net.placement.order["request"] == request_id
