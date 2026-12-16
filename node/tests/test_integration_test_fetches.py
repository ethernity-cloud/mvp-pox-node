"""An integration test's fetches (etny-node.py __run_integration_test,
__integration_limits, __run_integration_test_if_due): on both PoX
generations the registered compose and the image tree are fetched by
ORDER_FETCH_SECONDS from the test's begin, the compose bounded at
compose_form.COMPOSE_MAX_BYTES and one and the tree at
constants.ORDER_TREE_MAX_BYTES whatever REGISTERED_IMAGE_MAX_BYTES (the
mirror's setting) holds, and the test's start ends
ORDER_START_SECONDS from the end of the fetches: an order's deadlines on a
network that is not PoX 2.0. A fetch ended at its deadline or at its bound
fails the test: nothing of its environment is prepared or started, its
environment and its bucket are removed, its text logged, and the test counts
as failed. A test whose environment did not start (EnclaveFailed of the
start) logs that reason alone; one whose enclaves were started and gave no
context_test.etny logs "this platform does not run it"; either counts as a
failed test. Driven on test_enclave_compose_runs's recorded node, whose clock
(time.monotonic) is the test's own and moves 100 s with each fetch; the same
on Windows and on POSIX."""
import contextlib
import logging
from types import SimpleNamespace

import pytest

import compose_form
import utils
from test_enclave_compose_runs import COMPOSE, IMAGE, TREE, TREE_COMPOSE, agent, recorded_node  # noqa: F401

BEGIN = 1000.0
FETCH_SECONDS = 100


def integration_node(agent, monkeypatch, tmp_path, pox_is_12, ended=None):
    """(node, fetches, prepared, removed): the recorded node whose
    integration test of IMAGE runs on TREE on a clock that stands at BEGIN
    and moves FETCH_SECONDS with each fetch. Each fetch is recorded in
    `fetches` as (CIDs, deadline, bound, refusal), each preparation of the
    test's bucket in `prepared` as its deadline, each removal of the bucket
    in `removed`. `ended` is (CID, 'deadline' or 'bound'): that CID's fetch
    raises utils.DeadlinePassed, or reaches its bound (FetchLimit.take of one
    byte past it)."""
    node, calls = recorded_node(agent, monkeypatch, tmp_path, pox_is_12)
    clock = [BEGIN]
    monkeypatch.setattr(agent.time, "monotonic", lambda: clock[0])
    fetches, prepared, removed = [], [], []

    def download_many(hashes, kind, attempts, delay, deadline=None, limit=None, **rest):
        fetches.append((hashes, deadline, limit and limit.bound, limit and limit.refusal))
        clock[0] += FETCH_SECONDS
        if ended is not None and hashes == [ended[0]]:
            if ended[1] == "deadline":
                raise utils.DeadlinePassed(f"the fetch of {ended[0]}: the deadline passed")
            limit.take(ended[0], limit.bound + 1)
        if hashes == [TREE_COMPOSE]:
            (tmp_path / TREE_COMPOSE).write_text(COMPOSE)
        return True

    def prerequisites(bucket_name, order_id, compose, deadline):
        prepared.append(deadline)
        node._EtnyPoXNode__write_order_compose(order_id, compose)

    node.storage = SimpleNamespace(download_many=download_many)
    node.build_prerequisites_integration_test = prerequisites
    node.wait_for_enclave_v2 = lambda bucket_name, object_name, timeout: True
    node.swift_stream_service = SimpleNamespace(
        read_object=lambda bucket_name, object_name, max_bytes, path=None: (True, b"written"),
        delete_bucket=lambda bucket_name: removed.append(bucket_name),
        within=lambda deadline: contextlib.nullcontext())
    node._EtnyPoXNode__network = "bloxberg_testnet" if pox_is_12 else "bloxberg_mainnet"
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (TREE, TREE_COMPOSE)
    return node, fetches, prepared, removed


@pytest.mark.parametrize("pox_is_12", [False, True])
def test_the_fetches_take_an_orders_deadline_and_bounds_and_the_start_counts_from_their_end(
        agent, monkeypatch, tmp_path, pox_is_12):
    node, fetches, prepared, removed = integration_node(agent, monkeypatch, tmp_path, pox_is_12)
    monkeypatch.setattr(agent.config, "registered_image_max_bytes", 1)
    assert node._EtnyPoXNode__run_integration_test(IMAGE) == (TREE, "written", "written")
    fetched_by = BEGIN + agent.ORDER_FETCH_SECONDS
    started_by = BEGIN + 2 * FETCH_SECONDS + agent.ORDER_START_SECONDS
    assert fetches[:2] == [
        ([TREE_COMPOSE], fetched_by, compose_form.COMPOSE_MAX_BYTES + 1,
         f"its registered compose holds more than {compose_form.COMPOSE_MAX_BYTES + 1} bytes"),
        ([TREE], fetched_by, 2_147_483_648, "its registered image tree holds more than 2147483648 bytes")]
    assert agent.ORDER_TREE_MAX_BYTES == 2_147_483_648
    assert agent.ORDER_FETCH_SECONDS == 3600 and agent.ORDER_START_SECONDS == 900
    assert prepared == [started_by]
    # The start fetches the tree again (__pull_enclave_images) by the
    # start's deadline.
    assert [deadline for hashes, deadline, _, _ in fetches[2:]] == [started_by]


@pytest.mark.parametrize("ended, text", [
    ((TREE_COMPOSE, "deadline"), f"the fetch of {TREE_COMPOSE}: the deadline passed; its files were not fetched "
                                 f"within 3600 s"),
    ((TREE_COMPOSE, "bound"), f"its registered compose holds more than {compose_form.COMPOSE_MAX_BYTES + 1} bytes"),
    ((TREE, "deadline"), f"the fetch of {TREE}: the deadline passed; its files were not fetched within 3600 s"),
    ((TREE, "bound"), "its registered image tree holds more than {} bytes"),
], ids=["compose at its deadline", "compose at its bound", "tree at its deadline", "tree at its bound"])
def test_a_fetch_ended_at_its_deadline_or_its_bound_fails_the_test_and_nothing_starts(
        agent, monkeypatch, tmp_path, caplog, ended, text):
    node, fetches, prepared, removed = integration_node(agent, monkeypatch, tmp_path, False, ended)
    with caplog.at_level(logging.WARNING):
        assert node._EtnyPoXNode__run_integration_test(IMAGE) is None
    assert f"Integration test of {IMAGE}: {text.format(agent.ORDER_TREE_MAX_BYTES)}" in [
        record.getMessage() for record in caplog.records]
    assert prepared == [] and removed == [agent.INTEGRATION_BUCKET]
    assert fetches[-1][0] == [ended[0]]


@pytest.mark.parametrize("ended", [(TREE_COMPOSE, "deadline"), (TREE, "bound")], ids=["deadline", "bound"])
def test_a_test_whose_fetch_is_ended_counts_as_a_failed_test(agent, monkeypatch, tmp_path, ended):
    node, fetches, prepared, removed = integration_node(agent, monkeypatch, tmp_path, False, ended)
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent, "integration_test_remeasure", set())
    monkeypatch.setattr(agent, "integration_test_retry", {})
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE) is True
    assert agent.integration_test_passed == {}
    assert agent.integration_test_retry[IMAGE][0] == 1


START_FAILURE = "the docker registry did not start - it did not answer GET /v2/ within 30 s"


@pytest.mark.parametrize("ending, platform", [("start", False), ("wait", True), ("nothing written", True)],
                         ids=["the environment did not start", "an enclave failed in the wait",
                              "the enclaves wrote nothing"])
def test_the_platform_sentence_is_said_only_of_a_test_whose_enclaves_were_started(
        agent, monkeypatch, tmp_path, caplog, ending, platform):
    node, fetches, prepared, removed = integration_node(agent, monkeypatch, tmp_path, False)
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent, "integration_test_remeasure", set())
    monkeypatch.setattr(agent, "integration_test_retry", {})

    def start(enclave_image_hash, compose, deadline):
        if ending == "start":
            raise agent.EnclaveFailed(START_FAILURE)

    def wait(bucket_name, object_name, timeout):
        if ending == "wait":
            raise agent.EnclaveFailed("the enclave container etny-trustedzone exited with code 1")
        return ending != "nothing written"

    node._EtnyPoXNode__start_enclave_environment = start
    node.wait_for_enclave_v2 = wait
    with caplog.at_level(logging.WARNING):
        assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE) is True
    messages = [record.getMessage() for record in caplog.records]
    sentence = f"Integration test of {IMAGE} produced no result: this platform does not run it."
    assert (sentence in messages) is platform
    if ending == "start":
        assert f"Integration test of {IMAGE}: {START_FAILURE}" in messages
    assert removed[:1] == [agent.INTEGRATION_BUCKET]
    assert agent.integration_test_passed == {} and agent.integration_test_retry[IMAGE][0] == 1
    assert any(message.startswith(f"Integration test of {IMAGE} failed 1 time(s); next attempt in ")
               for message in messages)
