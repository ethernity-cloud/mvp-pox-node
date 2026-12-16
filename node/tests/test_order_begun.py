"""The point a PoX 2.0 order's deadline counts from (etny-node.py
__order_begun, through __run_order): a run of an order whose started row
this node recorded (orders/<id>/started_row) counts ORDER_START_SECONDS from
its own begin, with no margin, so that a run that takes the order up again
(after a restart of the process, or after a send of its result that did not
confirm) is not closed as one whose environment did not start; a run of an
order whose row is not recorded counts from the approval the PoX answers
(orderApprovedAt, set on this node's clock) less STARTED_ROW_MARGIN_SECONDS;
a network that is not PoX 2.0 counts from the run's begin.

Driven through process_order on the order harnesses of test_order_run and
test_order_bucket, on the real clock: the PoX stand-in answers
orderApprovedAt as a number of seconds before the real time.time(), and the
deadline asserted is the one the order's first fetch was handed, within a
few seconds of the run's begin. The same on Windows and on POSIX."""
import os
import shutil
import time

import pytest

from test_order_bucket import Client, bucket_node, failed, posted, written_by_the_enclave
from test_order_run import (CHALLENGE, CHALLENGE_TEXT, ORDER, TREE, Chain, EnvironmentStarted, agent, order_node,
                            run)

STARTED_LATE = "the enclave environment did not start within 900 s"
# How far the deadline the test reads may lie from the one it computes: the
# seconds of the run's steps before the first fetch and of the whole second
# in which the approval stands.
SLACK = 5


class Approved(Chain):
    """test_order_run's PoX whose orderApprovedAt answers `age` seconds
    before the real time.time() (`age` read at each call)."""

    def __init__(self, age):
        self.age = age

    def orderApprovedAt(self, order_id):
        assert order_id == ORDER
        return int(time.time()) - self.age


def approved_node(agent, monkeypatch, tmp_path, age, pox_is_12=True, recorded=False):
    """(node, results, starts): test_order_run's order_node of a PoX that
    answers an approval `age` seconds old, whose started row is recorded
    (orders/<id>/started_row) where `recorded`, and whose environment's
    start appends its deadline to `starts` and ends the run."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    node._EtnyPoXNode__etny = Approved(age)
    node._EtnyPoXNode__pox_is_12 = pox_is_12
    starts = []

    def start(tree, compose, deadline, trustedzones=()):
        starts.append(deadline)
        raise EnvironmentStarted

    node._EtnyPoXNode__start_enclave_environment = start
    if recorded:
        node._EtnyPoXNode__record_order_started(ORDER, "the started row")
    return node, results, starts


def first_fetch_deadline(node):
    """The deadline the order's first fetch, its challenge's, was handed."""
    cids, deadline, limit = node.storage.fetch_bounds[0]
    assert cids == (CHALLENGE,)
    return deadline


def test_a_run_of_an_order_whose_started_row_is_recorded_counts_from_its_own_begin(agent, monkeypatch, tmp_path):
    node, results, starts = approved_node(agent, monkeypatch, tmp_path, 2_000, recorded=True)
    begun = time.monotonic()
    run(node)
    assert results == [] and len(starts) == 1
    assert begun + agent.ORDER_START_SECONDS <= first_fetch_deadline(node) <= begun + agent.ORDER_START_SECONDS + SLACK


def test_a_run_of_an_order_whose_started_row_is_not_recorded_closes_once_its_approval_is_too_old(
        agent, monkeypatch, tmp_path):
    node, results, starts = approved_node(agent, monkeypatch, tmp_path, 2_000)
    run(node)
    assert results == [(ORDER, failed(STARTED_LATE))] and starts == []


def test_a_run_of_an_order_whose_started_row_is_not_recorded_counts_from_its_approval_less_the_margin(
        agent, monkeypatch, tmp_path):
    node, results, starts = approved_node(agent, monkeypatch, tmp_path, 300)
    begun = time.monotonic()
    run(node)
    assert results == [] and len(starts) == 1
    expected = begun - 300 - agent.STARTED_ROW_MARGIN_SECONDS + agent.ORDER_START_SECONDS
    assert expected - SLACK <= first_fetch_deadline(node) <= expected + SLACK


class Answering(Chain):
    """test_order_run's PoX whose orderApprovedAt answers `answer`, or
    raises it where it is an exception (a read the RPC does not answer)."""

    def __init__(self, answer):
        self.answer = answer

    def orderApprovedAt(self, order_id):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize("chain", [Answering(OSError("the RPC did not answer")), Answering(0), Approved(-500)],
                         ids=["the approval not read", "the approval read 0", "approved 500 s after this clock"])
def test_a_run_whose_approval_gives_no_earlier_point_counts_from_its_own_begin(agent, monkeypatch, tmp_path, chain):
    node, results, starts = approved_node(agent, monkeypatch, tmp_path, 0)
    node._EtnyPoXNode__etny = chain
    begun = time.monotonic()
    run(node)
    assert results == [] and len(starts) == 1
    assert begun + agent.ORDER_START_SECONDS <= first_fetch_deadline(node) <= begun + agent.ORDER_START_SECONDS + SLACK


@pytest.mark.parametrize("recorded", [False, True], ids=["row not recorded", "row recorded"])
def test_on_a_network_that_is_not_pox_2_0_the_fetches_count_from_the_runs_begin(agent, monkeypatch, tmp_path,
                                                                                  recorded):
    node, results, starts = approved_node(agent, monkeypatch, tmp_path, 2_000, pox_is_12=False, recorded=recorded)
    begun = time.monotonic()
    run(node)
    assert results == [] and len(starts) == 1
    assert begun + agent.ORDER_FETCH_SECONDS <= first_fetch_deadline(node) <= begun + agent.ORDER_FETCH_SECONDS + SLACK


class SendFailed(Exception):
    """add_result_to_order's stand-in raises it once, as the send raises
    after RESULT_SEND_ATTEMPTS failed sends."""


def test_the_run_that_takes_an_order_up_again_after_its_results_send_raised_is_not_closed_as_not_started(
        agent, monkeypatch, tmp_path):
    """The first run begins 10 s after the approval, records its started
    row (the agent's own __record_order_started, as
    __confirm_order_started calls it) and its result's send raises; the
    next run of the order begins 2,000 s after the approval, which the PoX
    stand-in answers, and posts the enclave's result."""
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    chain = Approved(10)
    node._EtnyPoXNode__etny = chain
    node._EtnyPoXNode__confirm_order_started = lambda: node._EtnyPoXNode__record_order_started(ORDER, "row")
    record = node.add_result_to_order
    raised = []

    def add_result_to_order(order_id, result, **kwargs):
        if not raised:
            raised.append(result)
            raise SendFailed("the result's send failed 20 times")
        return record(order_id, result, **kwargs)

    node.add_result_to_order = add_result_to_order
    with pytest.raises(SendFailed):
        run(node)
    assert raised == [posted(written_by_the_enclave())] and results == []
    assert os.path.exists(node.order_path(ORDER, "started_row"))
    # The harness's fetch makes the tree's directory anew.
    shutil.rmtree(node.cache_config.base_path / TREE)
    chain.age = 2_000
    run(node)
    assert results == [(ORDER, posted(written_by_the_enclave()))]
