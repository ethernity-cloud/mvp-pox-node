"""The sends of an order at its capped fee when the base fee passes its gas
price cap (order_run.Run._leave_nonces, _price_past_the_wait, _want,
take_off_nonces; sends.Sends.cancel, reprice), in each state of the order.
While its gas wait holds: a start, a row, a result or a closing that is out is
taken off its nonce, which a heartbeat behind it then passes, and is asked
again once the wait is over, a key cancelled three times staying out at its
cap. From the wait's end on: the order's rows and its result take the
network's price, those out signed again at it, never above MAX_FEE_PER_GAS.
Once the chain holds the order's end: each of them still out is taken off its
nonce once the base fee stands above its price, in the process that ran the
order or in the next one. On rows_net's chain, whose blocks take no
transaction priced below their base fee, with the release's queue and its
file."""
import pytest

import order_rows
import order_run
import sends
from rows_net import ACCOUNT, ORDER, POX, PRICING, Net
from chain_stand_in import abi_of
from test_ended_order_run import started
from test_order_run import agent
from test_order_run_tick import vector
from test_run_file import start_state

GWEI = 10**9
CAP = 5 * GWEI
# The network's price at a base fee of 10 gwei: that fee and a tenth, and the
# priority fee.
NETWORK_PRICE = 12 * GWEI
START, RESULT, CLOSE = f"start:{ORDER}", f"result:{ORDER}", f"close:{ORDER}"
ROW = order_rows.ROW_KEY.format(order=ORDER, position=0)
BEAT = "beat:1"


def base_fee(net, gwei):
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(gwei * GWEI)}


def capped(net, cap=CAP, max_fee=100 * GWEI, eip1559=True):
    """`net` with the order's gas price cap `cap` on a network of EIP-1559
    (`eip1559`) whose priority fee and the pricing's are 1 gwei, its ceiling
    `max_fee`, the base fee 1 gwei."""
    net.network.eip1559, net.network.max_fee_per_gas = eip1559, max_fee
    net.network.max_priority_fee_per_gas, net.network.gas_price = GWEI, 2 * GWEI
    net.chain.fee_floor = net.chain.replace_step = True
    base_fee(net, 1)
    net.chain.answer(POX, "orderTerms", {"pricePerCuHourWei": 0, "gflops": 0, "chainFeeWei": 0, "gasPriceCapWei": cap,
                                         "gasAllocated": 0, "tokenPerPol": 0})
    fields = next(f for f in abi_of("pricing") if f.get("name") == "params")["outputs"][0]["components"]
    net.chain.answer(PRICING, "params", dict({f["name"]: 0 for f in fields}, epochSeconds=3600, priorityFeeWei=GWEI))
    return net


@pytest.fixture
def net(tmp_path):
    found = capped(Net(tmp_path / "order"))
    found.queue.take_up(str(tmp_path / "sends_31337.json"))
    return found


def a_start(net):
    net.session.start_block = None
    net.store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    return START


def a_row(net):
    net.stage(0)
    return ROW


def a_result(net):
    net.finish(0)
    return RESULT


def a_closing(net):
    net.run.close("Order 7: Task execution failed")
    return CLOSE


def until_out(net, key):
    """Ticks of the run and passes of the queue until the send `key` is out,
    no block after it."""
    for _ in range(30):
        net.run.tick()
        net.queue.step()
        status = net.queue.status(key)
        if status is not None and status.state == sends.OUT:
            return
        net.chain.mine()
        net.clock.t += order_run.TICK_SECONDS
    raise AssertionError(f"{key} is out: {net.run.said}")


def beat(net):
    """The wallet's next send, a heartbeat's: another call of the wallet at
    the network's price."""
    call = net.run.chain.pox.functions.rejectOrder(99)
    return net.queue.want(BEAT, call, "beat", lambda block: None, network=net.network)


def ticks(net, count):
    """`count` ticks, a block each; the run's end."""
    end = None
    for _ in range(count):
        end = net.tick(mine=True) if end is None else end
    return end


def signed(net, name):
    """The prices of the distinct transactions of `name` handed, in their
    order: a transfer's name is None."""
    return list({t["hash"]: t["price"] for t in net.chain.handed if t["name"] == name}.values())


def mined(net):
    return [t["name"] for t in net.chain.mined if t["status"] == 1]


NAMES = {START: "start", ROW: "addOutput", RESULT: "_addResultToOrderV2", CLOSE: "_addResultToOrderV2"}


# -------------------------------------------------- while the gas wait holds

@pytest.mark.parametrize("asked", [a_start, a_row, a_result, a_closing], ids=lambda f: f.__name__.replace("_", " "))
def test_a_send_out_when_the_base_fee_passes_the_cap_leaves_its_nonce_to_the_heartbeat_and_lands_once_it_is_within(
        net, asked):
    key = asked(net)
    until_out(net, key)
    nonce = net.queue.status(key).nonce
    base_fee(net, 10)
    beat(net)
    assert ticks(net, 5) is None
    assert net.queue.status(key).state == sends.CANCELLED and net.queue.status(BEAT) is not None
    transfer, heartbeat = net.chain.mined
    assert (transfer["name"], transfer["to"], transfer["nonce"]) == (None, ACCOUNT.address, nonce)
    assert (heartbeat["name"], heartbeat["nonce"]) == ("rejectOrder", nonce + 1)
    assert signed(net, NAMES[key]) == [CAP] and net.run.state[order_run.CANCELS_MEMBER] == {key: 1}
    base_fee(net, 1)
    ticks(net, 3)
    assert signed(net, NAMES[key]) == [CAP, CAP] and mined(net) == [None, "rejectOrder", NAMES[key]]
    # A row the chain holds is counted no more.
    assert order_run.run_of(order_run.run_text(net.run.state), ORDER, POX).get(order_run.CANCELS_MEMBER) == (
        None if key == ROW else {key: 1})


def test_a_row_that_landed_while_no_process_ran_leaves_the_cancels_of_the_run_taken_up(net, tmp_path):
    a_row(net)
    until_out(net, ROW)
    base_fee(net, 10)
    ticks(net, 3)
    net.session.outputs.append((net.chain.head, b"the row"))
    state = net.restart(str(tmp_path / "sends_31337.json"))
    assert state[order_run.CANCELS_MEMBER] == {ROW: 1}
    ticks(net, 1)
    assert order_run.CANCELS_MEMBER not in order_run.read_run(str(net.run_file), ORDER, POX)


def row_key(position):
    return order_rows.ROW_KEY.format(order=ORDER, position=position)


def test_a_session_of_4000_rows_each_taken_off_its_nonce_once_and_mined_keeps_a_file_the_next_start_reads(net, caplog):
    """The rows of a session with 1,024 input files staged, of 1 MiB each."""
    run, cancelled = net.run, sends.Status(sends.CANCELLED, 1, None, None, None, None)
    run.state["inputs"] = {"acked": "f" * 256, "staged": "f" * 256, "sizes": [1 << 20] * 1024}
    run.state[order_run.CANCELS_MEMBER] = {RESULT: 2}
    for first in range(0, 4000, order_rows.ROWS_A_TICK):
        positions = range(first, min(first + order_rows.ROWS_A_TICK, 4000))
        for position in positions:
            assert run._may_ask(row_key(position), "row", cancelled)
        assert run._keep()
        kept = order_run.read_run(str(net.run_file), ORDER, POX)
        assert kept[order_run.CANCELS_MEMBER] == dict({row_key(position): 1 for position in positions}, **{RESULT: 2})
        run.rows_landed(positions[-1] + 1)
    assert run._keep()
    assert order_run.read_run(str(net.run_file), ORDER, POX) == run.state
    assert run.state[order_run.CANCELS_MEMBER] == {RESULT: 2} and caplog.messages == []


def test_a_run_file_that_passes_its_bound_is_said_once_before_it_is_written(net, caplog):
    run, said = net.run, []
    keep = run.keep
    run.keep = lambda text: said.append(list(caplog.messages)) or keep(text)
    line = (f"Order {ORDER}: its run file passes 65536 bytes, the most the agent reads of it at a start: started again, "
            f"it takes the order up as one that begins")
    run.state[order_run.CANCELS_MEMBER] = {row_key(position): 1 for position in range(4000)}
    assert run._keep() and run._keep(RESULT)
    assert said == [[line]] * 2 and order_run.read_run(str(net.run_file), ORDER, POX) is None
    run.rows_landed(4000)
    assert run._keep() and order_run.read_run(str(net.run_file), ORDER, POX) == run.state
    assert caplog.messages == [line]


def test_a_key_cancelled_three_times_is_cancelled_no_more_and_stays_out_at_its_cap(net, tmp_path):
    key = a_start(net)
    for count in range(1, 4):
        until_out(net, key)
        base_fee(net, 10)
        ticks(net, 3)
        assert net.run.state[order_run.CANCELS_MEMBER] == {key: count}
        base_fee(net, 1)
    until_out(net, key)
    base_fee(net, 10)
    assert ticks(net, 4) is None
    assert net.queue.status(key).state == sends.OUT and mined(net) == [None] * 3
    state = net.restart(str(tmp_path / "sends_31337.json"))
    assert state[order_run.CANCELS_MEMBER] == {key: 3}
    ticks(net, 4)
    assert net.queue.status(key).state == sends.OUT and signed(net, "start") == [CAP] * 4
    base_fee(net, 1)
    ticks(net, 2)
    assert mined(net) == [None] * 3 + ["start"]


def test_the_rows_out_and_those_waiting_leave_the_queue_and_land_in_their_order_before_the_result(net):
    """Ten rows, of which eight are out at most: no row is signed while the
    wait holds, and the result goes once the rows its cover counts
    landed."""
    rows = [net.stage(position) for position in range(10)]
    net.finish(10)
    until_out(net, ROW)
    out = signed(net, "addOutput")
    assert 1 < len(out) < 10
    base_fee(net, 10)
    assert ticks(net, 4) is None
    assert signed(net, "addOutput") == out and net.session.outputs == [] and signed(net, "_addResultToOrderV2") == []
    base_fee(net, 1)
    end = ticks(net, 20)
    assert end.kind == order_run.POSTED and [row for _, row in net.session.outputs] == rows
    assert set(signed(net, "addOutput")) | set(signed(net, "_addResultToOrderV2")) == {CAP}


# ------------------------------------------------- from the gas wait's end on

def wait_ends(net, seconds=0):
    """The order's end set so that the gas wait of its rows and of its
    result ends `seconds` after the newest block."""
    now = net.chain.time_of(net.chain.head)
    net.run.order_end = now + seconds + (order_run.HARD_DEADLINE_SECONDS if net.is_session else 0)


@pytest.mark.parametrize("session", [False, True], ids=["a plain task", "a session"])
@pytest.mark.parametrize("asked", [a_row, a_result], ids=["a row", "a result"])
def test_a_send_out_at_the_waits_end_is_signed_again_at_the_networks_price_and_mined(net, asked, session):
    net.is_session = session
    key = asked(net)
    until_out(net, key)
    base_fee(net, 10)
    wait_ends(net)
    ticks(net, 3)
    assert signed(net, NAMES[key]) == [CAP, NETWORK_PRICE] and mined(net) == [NAMES[key]]
    assert order_run.CANCELS_MEMBER not in net.run.state


def test_a_header_that_sets_the_time_back_across_the_waits_end_holds_no_send_at_the_cap_again(net):
    """The chain's time between two headers is the last one's carried on by
    the node's clock: it passes the wait's end, and the next header stands
    before it. A row out then keeps its nonce and the network's price, and
    one first asked then takes that price."""
    a_row(net)
    until_out(net, ROW)
    net.run.read_at = None
    net.run.tick()
    base_fee(net, 10)
    wait_ends(net, seconds=20)
    net.clock.t += 30
    net.run.tick()
    assert net.run.past_the_wait
    net.run.read_at = None
    net.run.tick()
    assert net.run._chain_time(net.run.clock()) < net.run.order_end - order_run.HARD_DEADLINE_SECONDS
    second = net.stage(1)
    net.queue.step()
    net.run.tick()
    net.queue.step()
    assert net.queue.sends[ROW].cancel is None and order_run.CANCELS_MEMBER not in net.run.state
    net.chain.mine()
    net.queue.step()
    net.chain.mine()
    assert signed(net, "addOutput") == [CAP, NETWORK_PRICE, NETWORK_PRICE] and net.session.outputs[-1][1] == second


def terminate(net):
    """The order terminated by its data owner at the time of the newest
    block, 7,000 s and more before its end."""
    at = net.chain.time_of(net.chain.head)
    assert net.run.order_end - at > 7000
    net.chain.answer(POX, "orderTerminatedAt", lambda args, block: at if net.chain.time_of(block) >= at else 0)


@pytest.mark.parametrize("session", [False, True], ids=["a plain task", "a session"])
@pytest.mark.parametrize("asked", [a_row, a_result], ids=["a row", "a result"])
def test_a_send_out_at_its_cap_is_signed_again_at_the_networks_price_once_the_order_is_read_terminated(net, asked,
                                                                                                       session):
    """The members' gas wait ends at the earlier of the order's end and its
    termination: hours before its end, the send is priced anew at the next
    read of the chain."""
    net.is_session = session
    key = asked(net)
    until_out(net, key)
    base_fee(net, 10)
    terminate(net)
    for _ in range(40):
        net.tick(mine=True)
        if net.run.terminated_at:
            break
        assert signed(net, NAMES[key]) == [CAP]
    assert net.run.terminated_at
    ticks(net, 3)
    assert signed(net, NAMES[key]) == [CAP, NETWORK_PRICE] and mined(net)[-1] == NAMES[key]


@pytest.mark.parametrize("asked", [a_row, a_result], ids=["a row", "a result"])
def test_a_send_first_asked_once_the_order_is_terminated_is_signed_at_the_networks_price(net, asked):
    base_fee(net, 10)
    terminate(net)
    key = asked(net)
    ticks(net, 6)
    assert signed(net, NAMES[key]) == [NETWORK_PRICE] and mined(net) == [NAMES[key]]


@pytest.mark.parametrize("asked", [a_start, a_closing], ids=["a start", "a closing"])
def test_the_start_and_the_closing_keep_their_cap_past_a_termination(net, asked):
    key = asked(net)
    until_out(net, key)
    base_fee(net, 10)
    terminate(net)
    net.run.read_at = None
    ticks(net, 4)
    assert signed(net, NAMES[key]) == [CAP] and net.queue.status(key).state == sends.CANCELLED


def test_from_the_waits_end_on_a_price_above_max_fee_per_gas_waits_for_the_base_fee(net):
    net.network.max_fee_per_gas = 8 * GWEI
    key = a_result(net)
    until_out(net, key)
    base_fee(net, 10)
    wait_ends(net)
    assert ticks(net, 4) is None
    assert signed(net, "_addResultToOrderV2") == [CAP] and mined(net) == []
    base_fee(net, 6)
    ticks(net, 3)
    assert signed(net, "_addResultToOrderV2") == [CAP, int(6 * GWEI * 1.1) + GWEI] and mined(net) == [NAMES[key]]


@pytest.mark.parametrize("session", [False, True], ids=["a plain task", "a session"])
@pytest.mark.parametrize("asked", [a_row, a_result], ids=["a row", "a result"])
def test_a_send_first_asked_after_the_waits_end_is_signed_at_the_networks_price_and_none_before_it(net, asked,
                                                                                                    session):
    net.is_session = session
    key = asked(net)
    base_fee(net, 10)
    wait_ends(net, seconds=40)
    for _ in range(7):
        net.tick(mine=True)
        assert net.chain.handed == [] and net.queue.status(key) is None
    ticks(net, 5)
    assert signed(net, NAMES[key]) == [NETWORK_PRICE] and mined(net) == [NAMES[key]]


@pytest.mark.parametrize("asked", [a_start, a_closing], ids=["a start", "a closing"])
def test_the_start_and_the_closing_keep_their_cap_past_the_orders_end(net, asked):
    key = asked(net)
    until_out(net, key)
    base_fee(net, 10)
    wait_ends(net)
    ticks(net, 4)
    assert signed(net, NAMES[key]) == [CAP] and net.queue.status(key).state == sends.CANCELLED


# ------------------------------------------------ once the order has ended

@pytest.mark.parametrize("status", [order_run.CLOSED, order_run.CANCELED], ids=["CLOSED", "CANCELED"])
def test_the_next_process_takes_the_result_of_an_ended_order_off_its_nonce_at_its_first_pass(net, tmp_path, status):
    key = a_result(net)
    until_out(net, key)
    nonce = net.queue.status(key).nonce
    net.end(status)
    base_fee(net, 10)
    net.restart(str(tmp_path / "sends_31337.json"))
    beat(net)
    handed = len(net.chain.handed)
    assert net.tick(mine=True) is None
    transfer = next(t for t in net.chain.handed[handed:] if t["name"] is None)
    assert (transfer["to"], transfer["nonce"], transfer["price"]) == (ACCOUNT.address, nonce, NETWORK_PRICE)
    end = ticks(net, 3)
    assert end.kind == order_run.CLOSED_BY_CHAIN and net.queue.status(key).state == sends.CANCELLED
    assert mined(net) == [None, "rejectOrder"] and signed(net, "_addResultToOrderV2") == [CAP]


@pytest.mark.parametrize("asked", [a_start, a_row, a_closing], ids=["a start", "a row", "a closing"])
def test_at_the_runs_end_a_send_out_is_taken_off_its_nonce_once_the_base_fee_passes_it(net, asked):
    """The order ends with the base fee within the cap: the run marks its
    send, whose own bytes may be mined, and the transfer is signed at the
    first pass whose base fee stands above them."""
    key = asked(net)
    until_out(net, key)
    net.end()
    net.run.read_at = None
    end = net.run.tick()
    assert (end is None) is (key == CLOSE)
    net.queue.step()
    assert signed(net, None) == [] and net.queue.sends[key].cancel.behind
    base_fee(net, 10)
    net.chain.mine()
    beat(net)
    net.queue.step()
    net.chain.mine()
    net.queue.step()
    assert net.queue.status(key).state == sends.CANCELLED and signed(net, None) == [NETWORK_PRICE]
    net.chain.mine()
    assert mined(net) == [None, "rejectOrder"]
    assert (end or net.run.tick()).kind == order_run.CLOSED_BY_CHAIN


def test_with_the_base_fee_within_the_cap_nothing_is_signed_and_the_sends_own_receipt_settles_it(net):
    key = a_result(net)
    until_out(net, key)
    net.end()
    net.run.read_at = None
    assert net.run.tick() is None
    net.queue.step()
    net.chain.mine()
    net.queue.step()
    assert net.queue.status(key).state == sends.REVERTED and signed(net, None) == []
    assert net.run.tick().kind == order_run.CLOSED_BY_CHAIN


def test_a_send_of_an_ended_order_at_the_networks_price_is_priced_by_the_queue(net):
    capped(net, cap=0)
    key = a_result(net)
    until_out(net, key)
    first, = signed(net, "_addResultToOrderV2")
    net.end()
    net.run.read_at = None
    net.run.tick()
    assert net.queue.sends[key].cancel is None
    base_fee(net, 10)
    net.chain.mine()
    net.queue.step()
    assert signed(net, "_addResultToOrderV2") == [first, NETWORK_PRICE] and signed(net, None) == []


def test_a_send_waiting_at_the_orders_end_leaves_the_queue_unsigned(net):
    a_result(net)
    net.run.tick()
    assert net.queue.status(RESULT).state == sends.WAITING
    net.end()
    net.run.read_at = None
    assert net.run.tick().kind == order_run.CLOSED_BY_CHAIN
    net.queue.step()
    assert net.queue.status(RESULT) is None and net.chain.handed == []


@pytest.mark.parametrize("ended", [False, True], ids=["while the order runs", "once it has ended"])
def test_on_a_network_that_is_not_eip1559_no_send_is_taken_off_its_nonce(net, ended):
    capped(net, eip1559=False)
    key = a_result(net)
    until_out(net, key)
    if ended:
        net.end()
        net.run.read_at = None
    base_fee(net, 10)
    net.run.tick()
    net.queue.step()
    assert net.queue.sends[key].cancel is None and signed(net, None) == []


def test_an_ended_order_with_no_run_file_has_its_closing_taken_off_its_nonce(started):
    """The closing of an order before its run file stood: the placement of
    the next process reads the order ended, and runs nothing."""
    p = started
    net = capped(p.net)
    a_closing(net)
    until_out(net, CLOSE)
    net.end()
    net.run_file.unlink()
    p.start()
    p.placement.tick()
    assert p.net.queue.sends[CLOSE].cancel.behind and not net.run_file.exists()
    assert p.placement.order is None and p.errors == []
