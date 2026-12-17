"""The steps of an order that take what is left of its deadline beside its
fetches, its store calls and its chain reads (etny-node.py
__write_order_compose, build_prerequisites_v3, __open_order_ledger,
__read_order_terms, __begin_order_handover, __retest_requirement,
__run_integration_test_if_due, __run_integration_test,
__admit_capability_record):

- the CAS resolution of an order's compose ends by the preparation's
  deadline (utils.read_within): where it passes, utils.DeadlinePassed is
  raised, no compose is written and the .env is not uploaded;
- the reads that open the order's gas ledger (orderTerms, the pricing's
  params) and its handover state (orderReservation) end by the start's
  deadline: one it ends is taken as one that failed (the relay budget
  applies; the order is a spot order) and the start that follows closes the
  order;
- the backstop's re-run of an integration test ends by the order's fetch
  deadline: the registry's read, the registry image's pull, the fetches, the
  start, the enclave wait and the reads of the test's objects take what is
  left of it, and a test it ends removes its environment and its bucket and
  counts as failed.

A call that does not answer is a stand-in that waits on an event the test
sets at its end. Driven on EtnyPoXNode objects built without __init__ (the
harnesses of test_enclave_compose_runs, test_integration_test_fetches,
test_order_bucket and test_order_run); the same on Windows and on POSIX."""
import contextlib
import logging
import threading
import time
from types import SimpleNamespace

import pytest

import compose_form
import utils
from test_enclave_compose_runs import IMAGE, TREE, TREE_COMPOSE, agent, recorded_node  # noqa: F401
from test_integration_test_fetches import BEGIN, FETCH_SECONDS, integration_node
from test_order_bucket import BUCKET, Client, bucket_node
from test_order_run import CHALLENGE_TEXT, ORDER, TRUSTEDZONE, order_node, run

# A compose whose trustedzone names a CAS: the agent resolves one for it.
CAS_COMPOSE = compose_form.compose_values(
    b"services:\n  etny-securelock:\n    image: localhost:5000/etny-securelock\n"
    b"  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n    environment:\n"
    b"      - SCONE_CAS_ADDR=cas.ethernity.cloud\n"
    b"networks:\n  ethernity:\n    external: true\n")[0]
# How long a deadline of these tests is away, and the most a call that
# passes it may take beyond it.
SHORT = 0.3
MARGIN = 5.0


@pytest.fixture
def unanswered():
    """(call, released): a call that waits until the test ends (at most 60
    s) and answers None, and the event that ends its waits."""
    released = threading.Event()
    yield (lambda *args, **kwargs: released.wait(60) and None), released
    released.set()


def test_the_cas_resolution_ends_by_the_deadline_and_no_compose_is_written(agent, monkeypatch, tmp_path, unanswered):
    call, _ = unanswered
    node, _ = recorded_node(agent, monkeypatch, tmp_path, True)
    node._EtnyPoXNode__resolve_cas_for_task = call
    begun = time.monotonic()
    with pytest.raises(utils.DeadlinePassed, match="the resolution of the task's CAS"):
        node._EtnyPoXNode__write_order_compose(ORDER, CAS_COMPOSE, begun + SHORT)
    assert time.monotonic() - begun < SHORT + MARGIN
    assert not (tmp_path / "orders" / str(ORDER) / "docker-compose.yml").exists()


def test_a_cas_resolved_within_the_deadline_is_written(agent, monkeypatch, tmp_path):
    node, _ = recorded_node(agent, monkeypatch, tmp_path, True)
    node._EtnyPoXNode__resolve_cas_for_task = lambda: {"scone_cas_addr": "cas2.example:19765", "address": "0x01"}
    node._EtnyPoXNode__write_order_compose(ORDER, CAS_COMPOSE, time.monotonic() + 30)
    assert "SCONE_CAS_ADDR=cas2.example:19765" in (tmp_path / "orders" / str(ORDER) / "docker-compose.yml").read_text()


def test_the_preparation_of_an_orders_bucket_ends_at_its_deadline_in_the_cas_resolution(
        agent, monkeypatch, tmp_path, unanswered):
    call, _ = unanswered
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    node._EtnyPoXNode__resolve_cas_for_task = call
    payload = tmp_path / "payload"
    payload.write_bytes(b"the sealed code")
    begun = time.monotonic()
    with pytest.raises(utils.DeadlinePassed, match="the resolution of the task's CAS"):
        node.build_prerequisites_v3(BUCKET, ORDER, str(payload), None, CAS_COMPOSE, CHALLENGE_TEXT, begun + SHORT)
    assert time.monotonic() - begun < SHORT + MARGIN
    assert ("fput_object", BUCKET, "payload.etny") in client.calls
    assert ("fput_object", BUCKET, ".env") not in client.calls


def ledger_node(agent, tmp_path, etny=None, pricing=None, broker=None):
    """An EtnyPoXNode of a PoX 2.0 network whose PoX, pricing and broker
    are the stand-ins given."""
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("deadline-steps")
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    node._EtnyPoXNode__pox_is_20 = True
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node._EtnyPoXNode__network_config = SimpleNamespace(esr_relay_gas_budget_wei=10 ** 15)
    node._EtnyPoXNode__etny = etny
    node._EtnyPoXNode__pricing = pricing
    node._EtnyPoXNode__broker = broker
    return node


def contract(**functions):
    """A contract stand-in whose caller() answers `functions`."""
    return SimpleNamespace(caller=lambda: SimpleNamespace(**functions))


def test_the_order_terms_read_ends_by_the_deadline_and_the_relay_budget_applies(
        agent, tmp_path, caplog, unanswered):
    call, _ = unanswered
    node = ledger_node(agent, tmp_path, etny=contract(orderTerms=call), pricing=contract(params=call))
    begun = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="deadline-steps"):
        ledger = node._EtnyPoXNode__open_order_ledger(ORDER, None, begun + SHORT)
    assert time.monotonic() - begun < SHORT + MARGIN
    assert ledger.terms is None and ledger.params is None
    assert f"Order {ORDER}: orderTerms not read (the read of the order's terms: the deadline passed)" in [
        record.getMessage() for record in caplog.records]


def test_the_pricing_params_read_ends_by_the_deadline_and_the_relay_budget_applies(
        agent, monkeypatch, tmp_path, caplog, unanswered):
    call, _ = unanswered
    terms = object()
    monkeypatch.setattr(agent.gas_ledger, "order_terms", lambda answer: terms)
    monkeypatch.setattr(agent.gas_ledger, "OrderGasLedger", lambda order_id, terms, params, budget, path, order_end:
                        SimpleNamespace(terms=terms, params=params, budget_line=lambda: "the budget"))
    node = ledger_node(agent, tmp_path, etny=contract(orderTerms=lambda order_id: "answered"),
                       pricing=contract(params=call))
    begun = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="deadline-steps"):
        ledger = node._EtnyPoXNode__open_order_ledger(ORDER, None, begun + SHORT)
    assert time.monotonic() - begun < SHORT + MARGIN
    assert ledger.terms is terms and ledger.params is None
    assert any("pricing params not read (the read of the pricing's params: the deadline passed)" in record.getMessage()
               for record in caplog.records)


def test_the_reservation_read_ends_by_the_deadline_and_the_order_is_a_spot_order(agent, tmp_path, unanswered):
    call, _ = unanswered
    node = ledger_node(agent, tmp_path, broker=contract(orderReservation=call))
    begun = time.monotonic()
    node._EtnyPoXNode__begin_order_handover(ORDER, begun + SHORT)
    assert time.monotonic() - begun < SHORT + MARGIN
    state = node._EtnyPoXNode__order_handover
    assert state["reserved"] is False and state["reservation"] is None


def test_an_order_opens_its_ledger_and_its_handover_with_its_start_deadline(agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    given = []
    node._EtnyPoXNode__open_order_ledger = lambda order_id, order_end, deadline: given.append(("ledger", deadline))
    node._EtnyPoXNode__begin_order_handover = lambda order_id, deadline: given.append(("handover", deadline))
    run(node)
    # On this PoX 2.0 network the start's deadline is the fetches' one.
    fetch_deadline = node.storage.fetch_bounds[0][1]
    assert given == [("ledger", fetch_deadline), ("handover", fetch_deadline)]


def test_the_backstops_retest_takes_the_orders_fetch_deadline(agent, monkeypatch, tmp_path):
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    refusals = ["its integration test has not passed"]
    node._EtnyPoXNode__trustedzone_refusal = lambda metadata: refusals.pop() if refusals else None
    retested = []
    node._EtnyPoXNode__retest_requirement = lambda trustedzone, deadline: retested.append((trustedzone, deadline))
    run(node)
    assert retested == [(TRUSTEDZONE, node.storage.fetch_bounds[0][1])]


def test_a_retest_passes_the_orders_deadline_to_each_test(agent, monkeypatch, tmp_path):
    node, _ = recorded_node(agent, monkeypatch, tmp_path, True)
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent, "integration_test_retry", {})
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__integration_images = [IMAGE]
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    ran = []
    node._EtnyPoXNode__run_integration_test_if_due = lambda image, deadline=None: ran.append((image, deadline))
    node._EtnyPoXNode__retest_requirement(IMAGE, 1234.5)
    assert ran == [(IMAGE, 1234.5)]


def test_a_retests_fetches_start_and_wait_end_by_the_orders_deadline(agent, monkeypatch, tmp_path):
    node, fetches, prepared, removed = integration_node(agent, monkeypatch, tmp_path, False)
    waits = []
    node.wait_for_enclave_v2 = lambda bucket_name, object_name, timeout: waits.append(timeout) or True
    order_deadline = BEGIN + 500
    assert node._EtnyPoXNode__run_integration_test(IMAGE, order_deadline) == (TREE, "written", "written")
    assert [deadline for _, deadline, _, _ in fetches] == [order_deadline] * 3
    assert prepared == [order_deadline]
    # Three fetches of FETCH_SECONDS each stand before the wait.
    assert waits == [order_deadline - (BEGIN + 3 * FETCH_SECONDS)]


def test_a_retest_whose_fetch_the_orders_deadline_ends_is_failed_and_says_so(agent, monkeypatch, tmp_path, caplog):
    node, fetches, prepared, removed = integration_node(agent, monkeypatch, tmp_path, False, (TREE, "deadline"))
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent, "integration_test_remeasure", set())
    monkeypatch.setattr(agent, "integration_test_retry", {})
    with caplog.at_level(logging.WARNING):
        assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, BEGIN + 500) is True
    assert f"Integration test of {IMAGE}: the fetch of {TREE}: the deadline passed; the order that runs it reached " \
           f"its deadline" in [record.getMessage() for record in caplog.records]
    assert agent.integration_test_retry == {} and prepared == [] and removed == [agent.INTEGRATION_BUCKET]


def test_a_retest_whose_registry_read_does_not_answer_ends_at_the_orders_deadline(
        agent, monkeypatch, tmp_path, unanswered):
    call, _ = unanswered
    node, _ = recorded_node(agent, monkeypatch, tmp_path, False)
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent, "integration_test_remeasure", set())
    monkeypatch.setattr(agent, "integration_test_retry", {})
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    node._EtnyPoXNode__latest_trustedzone_image = call
    cleaned = []
    node._EtnyPoXNode__clean_up_integration_test = lambda: cleaned.append(True)
    begun = time.monotonic()
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, begun + SHORT) is True
    assert time.monotonic() - begun < SHORT + MARGIN
    assert cleaned == [True] and agent.integration_test_retry == {}


def test_a_retest_past_the_orders_deadline_pulls_no_registry_image_and_leaves_its_retry_as_it_stood(
        agent, monkeypatch, tmp_path):
    node, _ = recorded_node(agent, monkeypatch, tmp_path, False)
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent, "integration_test_remeasure", set())
    monkeypatch.setattr(agent, "integration_test_retry", {IMAGE: (2, 0.0)})
    pulls = []
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds: pulls.append(pull_seconds))
    node._EtnyPoXNode__clean_up_integration_test = lambda: None
    assert node._EtnyPoXNode__run_integration_test_if_due(IMAGE, time.monotonic() - 1) is True
    assert pulls == [] and agent.integration_test_retry == {IMAGE: (2, 0.0)}


def test_the_registry_image_pull_of_a_retest_takes_what_is_left(agent, monkeypatch, tmp_path):
    node, _ = recorded_node(agent, monkeypatch, tmp_path, False)
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent, "integration_test_remeasure", set())
    monkeypatch.setattr(agent, "integration_test_retry", {})
    pulls = []
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds: pulls.append(pull_seconds))
    node._EtnyPoXNode__run_integration_test_if_due(IMAGE, time.monotonic() + 100)
    node._EtnyPoXNode__run_integration_test_if_due("another", None)
    assert 90 < pulls[0] <= 100 and pulls[1] == agent.REGISTRY_PULL_SECONDS


def test_the_seat_read_of_a_retests_record_ends_by_the_orders_deadline(agent, monkeypatch, tmp_path, caplog,
                                                                       unanswered):
    call, _ = unanswered
    node = ledger_node(agent, tmp_path)
    node._EtnyPoXNode__trustedzones = {IMAGE: "dcap"}
    node._EtnyPoXNode__address = "0x" + "11" * 20
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", chain_id=8995,
                                                        contract_address="0x" + "aa" * 20)
    node._EtnyPoXNode__validator_registry_address = lambda: "0x" + "cc" * 20
    node._EtnyPoXNode__is_seated = call

    def record_from(*args, matching_network):
        return (None, "unseated") if not args[-1]("0x" + "dd" * 20) else ({}, None)

    monkeypatch.setattr(agent.capability, "capability_record_from", record_from)
    begun = time.monotonic()
    with caplog.at_level(logging.INFO, logger="deadline-steps"):
        assert node._EtnyPoXNode__admit_capability_record(IMAGE, "text", "text", begun + SHORT) is None
    assert time.monotonic() - begun < SHORT + MARGIN
    assert any("the validator seat could not be read (the read of the validator's seat: the deadline passed)"
               in record.getMessage() for record in caplog.records)
