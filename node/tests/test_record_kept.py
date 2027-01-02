"""An integration test that passes and admits no capability record where one is
expected of it, its trustedzone requiring dcap on a network with a validator
set (etny-node.py __run_integration_test_if_due, __record_expected;
capability.RecordStore.put_pass): the pass moves to the image the test ran on,
the record that stands is kept, and the test runs again on its backoff until
one admits a record, after a start of the agent too. On
test_tests_give_way's node with the specification's capability fixture, whose
statements a seated validator signed."""
import json
import logging
import os
import time
from types import SimpleNamespace

import pytest

import capability
from test_capability_record import (CAPABILITY, CAPABILITY_TIME, CHAIN_ID, NODE, NOW, POX, REGISTRY, VALIDATOR,
                                    with_field)
from test_enclave_compose_runs import IMAGE, TREE, agent  # noqa: F401
from test_store_start import network_with_a_store
from test_tests_give_way import giving_node

EARLIER = "Qm" + "e" * 44


@pytest.fixture
def tested(agent, monkeypatch, tmp_path):
    """The node whose test of IMAGE passes and writes the fixture's two
    objects, its record store over capability.json; `objects` what the
    bucket gives, `seated()` what the registry answers; run() is a run of
    the test, its time the fixture's."""
    monkeypatch.setattr(agent, "_order_looks", {})
    for name, value in (("integration_test_passed", {}), ("integration_test_remeasure", set()),
                        ("integration_test_retry", {}),
                        ("held_registry_image", lambda pull_seconds=None: "sha256:" + "a" * 64)):
        monkeypatch.setattr(agent, name, value)
    node, _, _, _, started = giving_node(agent, monkeypatch, tmp_path, SimpleNamespace(appeared=None))
    state = SimpleNamespace(node=node, path=tmp_path / "capability.json", seated=lambda: True, now=NOW,
                            started=started,
                            objects={capability.CAPABILITY_OBJECT: CAPABILITY.encode(),
                                     capability.CAPABILITY_TIME_OBJECT: CAPABILITY_TIME.encode(),
                                     "context_test.etny": b"written"})
    clock = [50_000.0]
    monkeypatch.setattr(agent, "time", SimpleNamespace(
        time=lambda: state.now, monotonic=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(
            0, clock[0] + seconds), strftime=time.strftime, gmtime=time.gmtime))
    state.clock = clock
    store = state.store = capability.RecordStore(state.path)
    node._EtnyPoXNode__record_store = store
    node._EtnyPoXNode__address = NODE
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", chain_id=CHAIN_ID,
                                                        contract_address=POX, rpc_delay=0)
    node._EtnyPoXNode__validator_registry_address = lambda: REGISTRY
    node._EtnyPoXNode__is_seated = lambda address: address == VALIDATOR and state.seated()

    def read_object(bucket, name, max_bytes, path=None):
        data = state.objects[name]
        return (True, data) if data is not None else (False, "was not read")
    node.swift_stream_service.read_object = read_object
    state.run = lambda: node._EtnyPoXNode__run_integration_test_if_due(IMAGE, own_slot=True)
    return state


def no_answer():
    raise Exception("isValidator failed on the RPC")


def the_seat_is_not_read(state):
    state.seated = no_answer


def the_line_names_no_validator(state):
    state.objects[capability.CAPABILITY_OBJECT] = with_field(6, "").encode()


def the_time_object_is_not_read(state):
    state.objects[capability.CAPABILITY_TIME_OBJECT] = None


ENDS = [the_seat_is_not_read, the_line_names_no_validator, the_time_object_is_not_read]


def whole(state):
    """What the objects and the registry answer once nothing keeps the record
    from being admitted."""
    state.seated = lambda: True
    state.objects.update({capability.CAPABILITY_OBJECT: CAPABILITY.encode(),
                          capability.CAPABILITY_TIME_OBJECT: CAPABILITY_TIME.encode()})


@pytest.mark.parametrize("end", ENDS, ids=lambda f: f.__name__.replace("_", " "))
def test_a_pass_that_admits_no_record_runs_again_on_the_backoff_until_one_does(agent, tested, end, caplog):
    caplog.set_level(logging.INFO)
    end(tested)
    assert tested.run() is True
    # Passed, and so runnable, with no record: due again after the backoff.
    assert agent.integration_test_passed == {IMAGE: TREE} and agent.integration_test_remeasure == {IMAGE}
    assert agent.integration_test_retry[IMAGE] == (1, tested.clock[0] + agent.INTEGRATION_TEST_RETRY_MIN_SECONDS)
    assert tested.store.get(IMAGE)["record"] is None and tested.store.retest_pending(IMAGE)
    assert (f"Integration test of {IMAGE} passed and admitted no capability record; the node holds none of it, and it "
            f"runs again in 10 min") in caplog.messages
    assert tested.run() is True and len(tested.started) == 1
    tested.clock[0] += agent.INTEGRATION_TEST_RETRY_MIN_SECONDS
    assert tested.run() is True and len(tested.started) == 2 and agent.integration_test_retry[IMAGE][0] == 2
    whole(tested)
    tested.clock[0] += 2 * agent.INTEGRATION_TEST_RETRY_MIN_SECONDS
    assert tested.run() is True
    assert tested.store.get(IMAGE)["record"]["validator"].lower() == VALIDATOR.lower()
    assert not tested.store.retest_pending(IMAGE) and agent.integration_test_retry == {}
    assert agent.integration_test_remeasure == set()


@pytest.mark.parametrize("end", ENDS, ids=lambda f: f.__name__.replace("_", " "))
def test_a_re_measure_that_admits_no_record_leaves_the_record_in_force(agent, tested, end, caplog):
    caplog.set_level(logging.INFO)
    assert tested.run() is True
    record = tested.store.get(IMAGE)["record"]
    assert record is not None and tested.store.consume_probe_first(IMAGE)
    agent.integration_test_remeasure.add(IMAGE)
    agent.integration_test_passed[IMAGE] = EARLIER
    end(tested)
    assert tested.run() is True
    entry = tested.store.get(IMAGE)
    assert entry["record"] == record and entry["image_hash"] == TREE == agent.integration_test_passed[IMAGE]
    assert entry["probe_first_pending"] is False and IMAGE in agent.integration_test_remeasure
    assert tested.store.advertised({IMAGE}, NOW) == (IMAGE, record)
    assert any("the record that stands is kept, and it runs again in 10 min" in m for m in caplog.messages)
    # A start of the agent loads the pass, the record and the test's turn.
    store = capability.RecordStore(tested.path)
    assert store.get(IMAGE) == entry and store.retest_pending(IMAGE)


def test_a_start_of_the_agent_runs_the_test_again_at_once_with_its_pass_standing(agent, tested, caplog):
    caplog.set_level(logging.INFO)
    the_seat_is_not_read(tested)
    tested.run()
    for state in (agent.integration_test_passed, agent.integration_test_retry):
        state.clear()
    agent.integration_test_remeasure.clear()
    node = tested.node
    node._EtnyPoXNode__integration_images = [IMAGE]
    node._EtnyPoXNode__mark_stale_integration_tests = lambda images: None
    node._EtnyPoXNode__load_passed_integration_tests()
    assert agent.integration_test_passed == {IMAGE: TREE} and agent.integration_test_remeasure == {IMAGE}
    assert agent.integration_test_retry[IMAGE] == (0, 0.0)
    assert any("its last pass admitted no capability record, or the stored one is dropped" in m
               for m in caplog.messages)


@pytest.mark.parametrize("store_user", [True, False], ids=["with store users", "not said"])
def test_a_stored_pass_that_does_not_say_its_enclaves_ran_with_store_users_serves_no_order_until_its_test_passes(
        agent, tested, monkeypatch, caplog, store_user):
    caplog.set_level(logging.INFO)
    node = tested.node
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    node._EtnyPoXNode__integration_images, node._EtnyPoXNode__replication_only = [IMAGE], False
    node._EtnyPoXNode__mark_stale_integration_tests = lambda images: None
    node._EtnyPoXNode__tested_las_kept = lambda image, image_hash: None
    assert tested.run() is True and len(tested.started) == 1
    entries = json.loads(tested.path.read_text())
    assert entries[IMAGE].pop("store_user") is True
    if not store_user:
        tested.path.write_text(json.dumps(entries))
    agent.integration_test_passed.clear()
    node._EtnyPoXNode__record_store = capability.RecordStore(tested.path)
    node._EtnyPoXNode__load_passed_integration_tests()
    runnable = node._EtnyPoXNode__runnable_trustedzones
    if store_user:
        assert runnable() == {IMAGE} and agent.integration_test_passed == {IMAGE: TREE}
        assert node._EtnyPoXNode__record_store.advertised({IMAGE}, NOW)[0] == IMAGE
        assert tested.run() is True and len(tested.started) == 1
        return
    assert runnable() == set() and agent.integration_test_passed == {} and not json.loads(tested.path.read_text())
    assert node._EtnyPoXNode__record_store.advertised({IMAGE}, NOW) is None
    assert tested.run() is True and len(tested.started) == 2
    assert runnable() == {IMAGE} and json.loads(tested.path.read_text())[IMAGE]["store_user"] is True
    assert node._EtnyPoXNode__record_store.advertised({IMAGE}, NOW)[0] == IMAGE


@pytest.mark.parametrize("store_user", [True, None], ids=["with store users", "not said"])
def test_a_stored_pass_that_is_dropped_is_said_once_though_the_handles_construction_fails_after_it(
        agent, monkeypatch, tmp_path, caplog, store_user):
    """The object store does not come up at two constructions in turn: the
    first drops the pass from the file."""
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(agent, "object_store_start", lambda logger, allowed: None)

    def no_store(logger, endpoint):
        raise RuntimeError("the object store does not come up")
    network = network_with_a_store(agent, monkeypatch, tmp_path, no_store)
    path = agent.CacheConfig(network.name).capability_filepath
    os.makedirs(os.path.dirname(path), exist_ok=True)
    capability.RecordStore(path).put_pass(network.integration_test_images, TREE, NOW)
    with open(path) as file:
        entries = json.load(file)
    if store_user is None:
        del entries[network.integration_test_images]["store_user"]
    with open(path, "w") as file:
        json.dump(entries, file)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="the object store does not come up"):
            agent.EtnyPoXNode(network)
    line = (f"Integration test of {network.integration_test_images}: its stored pass does not say that its enclaves ran "
            f"with users of the object store; it is dropped with its capability record, and the test runs again")
    assert sum(line in message for message in caplog.messages) == (0 if store_user else 1)
    with open(path) as file:
        assert set(json.load(file)) == ({network.integration_test_images} if store_user else set())


@pytest.mark.parametrize("requirement, registry", [("epid", REGISTRY), ("dcap", "")],
                         ids=["a trustedzone that requires no dcap", "a network with no validator set"])
def test_a_pass_no_record_is_expected_of_is_stored_as_passed_and_not_run_again(agent, tested, requirement, registry):
    tested.node._EtnyPoXNode__trustedzones = {IMAGE: requirement}
    tested.node._EtnyPoXNode__validator_registry_address = lambda: registry
    assert tested.run() is True
    assert agent.integration_test_passed == {IMAGE: TREE} and agent.integration_test_retry == {}
    assert agent.integration_test_remeasure == set() and not tested.store.retest_pending(IMAGE)
    assert tested.store.get(IMAGE)["record"] is None
