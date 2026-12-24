"""The ends of an order's sends (order_run.Run._want, order_rows.Service):
a start, a row or a result that ended refused or reverted is asked again at
most twice, sends.SENDS_OF_ONE_MAX sends of it in all; once the order's
sends ended so sends.ORDER_ENDS_MAX times in all, or one row's
SENDS_OF_ONE_MAX times, no further row of it is sent, said once, and its
result is sent without them. The run's file keeps the count, and a run
taken up goes on from it. On rows_net's stand-ins with the real queue."""
import json
import logging

import order_run
import sends
from chain_stand_in import Revert
from rows_net import Net, POX
from test_order_run_tick import ORDER

ROW_ZERO = f"row:{ORDER}:0"


def data_of(net, row):
    """The calldata of addOutput of `row` as the run sends it, with the
    signature of rows_net.frame."""
    return net.run.chain.output_call(row, bytes.fromhex("1b" * 65))._encode_transaction_data()


def handed(net, row):
    """The transactions of `row` handed to the RPC, each once."""
    data = data_of(net, row)
    return {t["hash"] for t in net.chain.handed if t["data"] == data}


def reverting(net, rows=None):
    """The PoX of `net` reverting every send of the rows `rows`, or, where
    None, the first send of every row."""
    always = {data_of(net, row) for row in rows or ()}
    first = set()

    def outcome(transaction):
        if transaction["name"] == "addOutput":
            data = transaction["data"]
            if data in always:
                return 0
            if rows is None and data not in first:
                first.add(data)
                return 0
        return net.outcome(transaction)
    net.chain.outcome = outcome


def test_a_row_that_reverts_three_times_is_not_asked_a_fourth(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    row = net.stage(0)
    reverting(net, {row})
    for _ in range(16):
        net.tick(mine=True)
    assert len(handed(net, row)) == sends.SENDS_OF_ONE_MAX == 3
    assert net.queue.status(ROW_ZERO).state == sends.REVERTED
    assert net.run.state["ends"] == {ROW_ZERO: 3}
    assert json.loads(net.run_file.read_text())["ends"] == {ROW_ZERO: 3}
    lines = [r.getMessage() for r in caplog.records]
    assert lines.count(f"Order {ORDER}: its send {ROW_ZERO} ended refused or reverted 3 times; it is not sent "
                       f"again") == 1
    assert lines.count(f"Order {ORDER}: its output row 0 ended refused or reverted 3 times; no output row of it is "
                       f"sent any more, and its result is sent without them") == 1


def test_eight_ended_sends_of_an_order_send_no_further_row_and_its_result_is_sent(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path)
    rows = [net.stage(position) for position in range(10)]
    reverting(net)
    for _ in range(12):
        net.tick(mine=True)
    # Rows 0 to 7 out at once, each reverted: seven asked again and landed,
    # the eighth end the order's last; rows 8 and 9 never handed.
    assert [len(handed(net, row)) for row in rows] == [2] * 7 + [1, 0, 0]
    assert len(net.session.outputs) == 7
    assert sum(net.run.state["ends"].values()) == sends.ORDER_ENDS_MAX == 8
    lines = [r.getMessage() for r in caplog.records]
    assert lines.count(f"Order {ORDER}: its sends ended refused or reverted 8 times; no output row of it is sent any "
                       f"more, and its result is sent without them") == 1
    net.finish(10)
    for _ in range(4):
        net.tick(mine=False)
    assert net.queue.status(net.run.result_key) is not None
    assert [len(handed(net, row)) for row in rows] == [2] * 7 + [1, 0, 0]


def test_a_result_refused_at_its_estimate_three_times_is_not_asked_a_fourth(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net = Net(tmp_path, session=False)
    net.finish(0)
    net.pox.estimates["_addResultToOrderV2"] = lambda args: Revert("result does not cover the outputs")
    for _ in range(10):
        net.tick(mine=False)

    def estimates():
        return sum(1 for method, params in net.chain.requests if method == "eth_estimateGas")
    assert net.queue.status(net.run.result_key).state == sends.REFUSED
    assert estimates() == 3 and net.run.state["ends"] == {net.run.result_key: 3}
    for _ in range(3):
        net.tick(mine=False)
    assert estimates() == 3 and net.chain.handed == []
    lines = [r.getMessage() for r in caplog.records]
    assert lines.count(f"Order {ORDER}: its send {net.run.result_key} ended refused or reverted 3 times; it is not "
                       f"sent again") == 1


def test_a_run_taken_up_goes_on_from_the_count_its_file_keeps(tmp_path):
    queue_file = tmp_path / "sends_31337.json"
    net = Net(tmp_path)
    net.queue.take_up(str(queue_file))
    row = net.stage(0)
    reverting(net, {row})
    for _ in range(12):
        net.tick(mine=False)
        if len(handed(net, row)) == 2:
            break
        net.chain.mine()
    # The second send is out; the process ends and starts again.
    assert len(handed(net, row)) == 2 and net.queue.status(ROW_ZERO).state == sends.OUT
    state = net.restart(str(queue_file))
    assert state["ends"] == {ROW_ZERO: 1}
    for _ in range(16):
        net.tick(mine=True)
    assert len(handed(net, row)) == 3 and net.run.state["ends"] == {ROW_ZERO: 3}


def test_the_run_file_keeps_the_ends_and_one_without_them_reads_with_none_counted():
    state = order_run.run_state(ORDER, "bucket", POX)
    assert state["ends"] == {}
    state["ends"] = {ROW_ZERO: 2, f"result:{ORDER}": 1}
    assert order_run.run_of(order_run.run_text(state).encode(), ORDER, POX) == state
    for bad in ({ROW_ZERO: 0}, {ROW_ZERO: 4}, {ROW_ZERO: True}, {ROW_ZERO: 1.0}, [], None):
        assert order_run.run_of(order_run.run_text(dict(state, ends=bad)).encode(), ORDER, POX) is None, bad
    without = {name: value for name, value in state.items() if name != order_run.ENDS_MEMBER}
    assert len(without) == 17
    assert order_run.run_of(json.dumps(without).encode(), ORDER, POX)["ends"] == {}
