"""The one wait for transaction.call (order_run.Run, result_deadline;
agent-objects.json result.agent.wait): it ends 300 s before the order's
result deadline, the earlier of its end and its termination plus the
pricing's epochSeconds, counted by the newest header's time; a termination
read meanwhile moves it; a trustedzone that exited ends nothing, and the
object written after it is read at the next look. The chain, the store and
the queue are test_order_run_tick's stand-ins; the clock is moved by hand."""
import logging
import re

import order_run
import sends
from litvm_spec import spec_json
from test_order_run_tick import EPOCH, TIME0, ticks, run_on, vector

CALL = b"v3:7:0:0"


def started(run, store, sender):
    """The start object in the bucket and its send mined."""
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    sender.statuses["start:7"] = sends.Status(sends.MINED, 4, "0xab", 77, None, None)
    run.tick()


def test_the_wait_ends_300_s_before_the_result_deadline_as_the_specification_names_it():
    wait = spec_json("agent-objects.json")["result"]["agent"]["wait"]
    assert re.search(r"no sooner than (\d+) seconds before the order's result deadline", wait).group(1) == str(
        order_run.WAIT_BEFORE_DEADLINE_SECONDS)
    assert "orderTerminatedAt" in wait and "epochSeconds" in wait
    assert order_run.result_deadline(1000, 0, 3600) == 4600
    assert order_run.result_deadline(1000, 700, 3600) == 4300
    assert order_run.result_deadline(1000, 1200, 3600) == 4600


def test_an_object_written_2900_s_after_the_orders_end_is_read():
    run, chain, store, sender, clock = run_on(order_end=1000)
    started(run, store, sender)
    assert ticks(run, clock, 1000 + 2900) is None and run.state["closing"] is None
    store.objects[order_run.CALL_OBJECT] = CALL
    end = run.tick()
    assert end.kind == order_run.CALL and clock[0] == 3900
    assert [key for key, *rest in sender.wanted if key.startswith("close")] == []


def test_a_termination_read_meanwhile_moves_the_end_of_the_wait():
    """Terminated 400 s after the clock's 0: the wait ends at 400 + 3,600 -
    300 s, long before the order's end would end it."""
    run, chain, store, sender, clock = run_on(order_end=10_000)
    started(run, store, sender)
    ticks(run, clock, 500)
    assert run.wait_end == 10_000 + EPOCH - 300
    chain.terminated = TIME0 + 400
    ticks(run, clock, 60)
    assert run.wait_end == 400 + EPOCH - 300
    assert ticks(run, clock, 400 + EPOCH - 300 - clock[0]) is None and run.state["closing"] is None
    ticks(run, clock, 5)
    assert run.state["closing"] is not None and clock[0] == 400 + EPOCH - 300 + 5


def test_a_trustedzone_that_exited_ends_nothing_and_the_object_is_read_at_the_next_look(caplog):
    run, chain, store, sender, clock = run_on(order_end=1000)
    started(run, store, sender)
    run.containers.trustedzone_is = order_run.Trustedzone(False, False)
    with caplog.at_level(logging.WARNING):
        assert ticks(run, clock, 600) is None
    lines = [r.getMessage() for r in caplog.records if "its trustedzone does not run" in r.getMessage()]
    assert len(lines) == 1 and run.state["closing"] is None
    store.objects[order_run.CALL_OBJECT] = CALL
    assert run.tick().kind == order_run.CALL
