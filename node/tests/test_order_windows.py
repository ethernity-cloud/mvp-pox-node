"""The windows of a reserved order (order_windows.Windows, the `windows` of
order_run.Run): orderReport tells a reserved order, read until it answers
recorded true, and of an order that is not reserved no window and no broker
is read; a reserved order's two windows are read of its data owner under the
broker's ABI, never of the broker the PoX names; succeededHandoverOf found
false is read again at each tick and names no predecessor meanwhile, toBlock
0 names no window and any other answer the window and its predecessor
(session-rows.json suite2Inputs.reserved.windows.cases, whole); handoverOf
names the order's own window where it answers found, predecessor the order
itself and toBlock not 0 (windows.ownCases, whole), read with the order's
reads and kept for the run once a head the run read reached its fromBlock.
On rows_net's stand-ins."""
import logging
from collections import namedtuple

import order_windows
import pox_client
from litvm_spec import spec_json
from rows_net import ABIS, NAMED, NO_WINDOW, ORDER, OWNER, POX, Net

WINDOWS = spec_json("session-rows.json")["suite2Inputs"]["reserved"]["windows"]
Answer = namedtuple("Answer", "found predecessor successorPlaced successor fromBlock toBlock")


def window(predecessor, first, last):
    return dict(NO_WINDOW, predecessor=predecessor, successorPlaced=True, successor=ORDER, fromBlock=first,
                toBlock=last)


def test_the_own_window_of_each_own_case_of_the_specification():
    assert len(WINDOWS["ownCases"]) == 4
    for case in WINDOWS["ownCases"]:
        found = order_windows.own_window(Answer(**case["answer"]), case["orderId"])
        assert (found is not None) == case["expected"]["window"], case["name"]
    assert order_windows.own_window(Answer(**WINDOWS["ownCases"][0]["answer"]), 4101) == order_windows.Window(
        4101, 52690000, 52690300)


def test_the_succeeded_window_of_each_case_of_the_specification():
    cases = WINDOWS["cases"]
    assert len(cases) == 13 and len([c for c in cases if "window" in c["expected"]]) == 9
    undecided = []
    for case in cases:
        answered, found = order_windows.succeeded_window(Answer(**case["answer"]))
        expected = case["expected"]
        if expected.get("readAgain"):
            assert (answered, found) == (False, None), case["name"]
        elif "window" in expected:
            assert answered and (found is not None) == expected["window"], case["name"]
        else:
            undecided.append(case["name"])
            values = case["answer"]
            assert answered and found == order_windows.Window(values["predecessor"], values["fromBlock"],
                                                              values["toBlock"]), case["name"]
    assert sorted(undecided) == ["no-start-live", "replica-behind", "running"]


def test_an_order_that_is_not_reserved_reads_no_window_and_no_broker(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, windows=True)
    net.chain.deploy(OWNER, "broker")
    net.downer = OWNER
    for _ in range(20):
        net.tick(mine=True)
    assert net.run.windows.reserved is False and net.run.windows.predecessor is None
    assert net.calls_to(OWNER) == [] and net.calls_to(POX).count("orderReport") == 1
    assert [r.getMessage() for r in caplog.records if "reserved" in r.getMessage()] == [
        f"Order {ORDER}: it is no reserved order; no window of it is read"]


def test_order_report_is_read_at_each_tick_until_it_answers_recorded_true(tmp_path):
    net = Net(tmp_path, windows=True)
    net.reserve()
    net.chain.answer(POX, "orderReport", lambda args, block: {"reserved": True, "recorded": block >= 1003,
                                                              "commits": 0, "newKeys": 0})
    for _ in range(3):
        net.tick(mine=True)
    assert net.run.windows.reserved is None and net.calls_to(OWNER) == []
    net.tick(mine=True)
    assert net.run.windows.reserved is True and net.calls_to(POX).count("orderReport") == 4
    assert net.calls_to(OWNER)[0] == "succeededHandoverOf"


def test_the_windows_are_read_of_the_data_owner_and_never_of_the_broker_the_pox_names(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    named = "0x" + "b9" * 20
    net = Net(tmp_path, windows=True)
    net.chain.deploy(named, "broker")
    net.chain.answer(named, "succeededHandoverOf", window(99, 4900, 5000))
    net.chain.answer(named, "handoverOf", window(ORDER, 4900, 5000))
    net.client = pox_client.PoxClient(net.w3, POX, dict(NAMED, broker=named), ABIS)
    net.reserve(succeeded=lambda block: window(4100, 900, 1100), own=lambda block: window(ORDER, 1200, 1300))
    net.run = net.run_of()
    for _ in range(3):
        net.tick(mine=True)
    windows = net.run.windows
    assert windows.owner.lower() == OWNER.lower()
    assert windows.succeeded == order_windows.Window(4100, 900, 1100) and windows.predecessor == 4100
    assert windows.own == order_windows.Window(ORDER, 1200, 1300) and not windows.kept
    assert net.calls_to(named) == []
    assert net.calls_to(OWNER) == ["succeededHandoverOf", "handoverOf"]
    lines = [r.getMessage() for r in caplog.records]
    assert f"Order {ORDER}: it succeeds order 4100 in the window of blocks 900 to 1100; the inputs of order 4100 it " \
           f"reads no answer to are staged as its replays" in lines


def test_found_false_is_read_again_at_each_tick_and_names_no_predecessor_meanwhile(tmp_path):
    net = Net(tmp_path, windows=True)
    net.reserve(succeeded=lambda block: window(4100, 900, 1100) if block >= 1004 else dict(NO_WINDOW, found=False))
    for _ in range(4):
        net.tick(mine=True)
        assert net.run.windows.predecessor is None and not net.run.windows.succeeded_read
    assert net.calls_to(OWNER).count("succeededHandoverOf") == 4
    assert not [name for name in net.store.objects if name.startswith("session.replay.")]
    for _ in range(4):
        net.tick(mine=True)
    assert net.run.windows.predecessor == 4100
    assert net.calls_to(OWNER).count("succeededHandoverOf") == 5


def test_a_succeeded_window_of_to_block_0_names_none_and_is_read_once(tmp_path):
    net = Net(tmp_path, windows=True)
    net.reserve()
    for _ in range(5):
        net.tick(mine=True)
    windows = net.run.windows
    assert windows.succeeded_read and windows.succeeded is None and windows.predecessor is None
    assert net.calls_to(OWNER).count("succeededHandoverOf") == 1


def test_the_own_window_is_kept_once_a_head_reached_its_from_block_and_an_answer_naming_none_replaces_it_no_more(
        tmp_path):
    """handoverOf is read at the tick the data owner is read and then every
    READ_SECONDS (twelve ticks of 5 s, a block each, the first at block
    1000): a window answered before its fromBlock is replaced by an answer
    naming none; the next is kept at the tick whose head reaches its
    fromBlock, from which it is read no more, the later answers naming none
    or another order's window leaving it standing."""
    def own(block):
        if block < 1012:
            return window(ORDER, 1050, 1100)
        if block < 1024:
            return dict(NO_WINDOW)
        if block < 1036:
            return window(ORDER, 1030, 1100)
        return window(4100, 1030, 1100) if block < 1048 else dict(NO_WINDOW, found=False)
    net = Net(tmp_path, windows=True)
    net.reserve(own=own)
    windows = net.run.windows
    net.tick(mine=True)
    assert windows.own == order_windows.Window(ORDER, 1050, 1100)
    for _ in range(12):
        net.tick(mine=True)
    assert windows.own is None and not windows.kept
    for _ in range(12):
        net.tick(mine=True)
    assert windows.own == order_windows.Window(ORDER, 1030, 1100) and not windows.kept
    for _ in range(5):
        net.tick(mine=True)
    assert not windows.kept and net.run.newest.number == 1029
    net.tick(mine=True)
    assert windows.kept and net.run.newest.number == 1030
    for _ in range(30):
        net.tick(mine=True)
    assert windows.own == order_windows.Window(ORDER, 1030, 1100) and windows.kept
    assert windows.inside(1030) and windows.inside(1100) and not windows.inside(1029) and not windows.inside(1101)
    assert windows.passed(1101) and not windows.passed(1100)
    assert net.calls_to(OWNER).count("handoverOf") == 3
