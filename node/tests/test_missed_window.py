"""A missed window's notice and fail (missed_window.MissedWindow) in the run
of its successor (order_run.Run, rows_net's order) on a reservation broker
stand-in at the orders' data owner (broker_net.Broker): nothing asked up to
the head whose figure is twice the broker's grace; on a chain without a
base fee the fail at the first look past it, to the data owner, at its
estimate and a quarter and the network's price, its credit said from its
receipt; another sender's fail inside the wait: nothing ever asked; on a
chain with a base fee the notice, then the fail not before twice the grace
and noticeSeconds, refused "notice required" until the notice's time and
noticeSeconds; another sender's notice; the predecessor's gas price cap:
nothing asked above it, the capped fields below it, a notice out priced
again at the network's price and reverted above it, a price above
MAX_FEE_PER_GAS, a pool that refuses the second bytes, a cap of 0, a
network that is not EIP-1559; "not failable"; orderReservation found false;
a data owner that is not the broker the PoX names; a fail reverted three
times; a fail held waiting behind a row out and taken out at the look that
ends; a process started again; the order's own rows and result beside
them."""
import logging

import pytest

import order_run
import pox_client
import sends
from broker_net import RESERVATION, Broker, table_of
from rows_net import ABIS, ACCOUNT, NAMED, NO_WINDOW, ORDER, OWNER, POX, PRICING, Net, gas_words

PREDECESSOR = 6
FIRST, LAST = 1090, 1100
# The figures of the bloxberg testnet's broker: a grace of 300 s and 31 s a
# block on the projection; the node sends from the 20th block past toBlock
# (20 x 31 = 620 s, above 600).
GRACE, MILLIS = 300, 31_000
TURN = LAST + 20
NOTICE_SECONDS = 600
GWEI = 10**9
OTHER_NODE = "0x" + "a9" * 20
FAIL_KEY, NOTICE_KEY = f"fail:{PREDECESSOR}", f"notice:{PREDECESSOR}"
TABLE = table_of(gas_words())


def window(predecessor, first, last):
    return dict(NO_WINDOW, predecessor=predecessor, successorPlaced=True, successor=ORDER, fromBlock=first,
                toBlock=last)


def missed(folder, base_fee=False, eip1559=False, base=None, cap=0, priority=0, network_priority=0, max_fee=0,
           gas_price=1_000_000, orders=None, notice_seconds=NOTICE_SECONDS, named=None, queue_file=None):
    """rows_net's order ORDER, the successor of PREDECESSOR's window FIRST to
    LAST on a broker at OWNER that names PREDECESSOR its current order and
    ORDER its successor placed, the head at 1090; the network's fields, the
    blocks' base fee `base` (with the chain's fee floor), the predecessor's
    cap `cap`, the pricing's priority fee `priority`; `named` the broker the
    PoX names (the zero address where None)."""
    net = Net(folder, windows=True)
    net.network.eip1559 = eip1559
    net.network.gas_price = gas_price
    net.network.max_fee_per_gas = max_fee
    net.network.max_priority_fee_per_gas = network_priority
    if base is not None:
        net.chain.header_fields["all"] = {"baseFeePerGas": hex(base)}
        net.chain.fee_floor = True
    params = net.chain.contracts[PRICING.lower()].answers["params"]
    net.chain.answer(PRICING, "params", dict(params, priorityFeeWei=priority))
    net.reserve(owner=OWNER, succeeded=lambda block: window(PREDECESSOR, FIRST, LAST))
    net.predecessor(PREDECESSOR)
    broker = Broker(net.chain, OWNER, POX, PRICING, orders if orders is not None else {PREDECESSOR: OTHER_NODE,
                                                                                         ORDER: ACCOUNT.address},
                    PREDECESSOR, (FIRST, LAST), successor=ORDER, base_fee=base_fee,
                    params={"brokerGraceSeconds": GRACE, "blockMillis": MILLIS}, notice_seconds=notice_seconds,
                    caps={PREDECESSOR: cap}, table=TABLE)
    if named is not None:
        net.chain.deploy(named, "broker")
        net.client = pox_client.PoxClient(net.w3, POX, dict(NAMED, broker=named), ABIS)
    if queue_file is not None:
        net.queue.take_up(queue_file)
    net.chain.head = 1090
    net.run = net.run_of()
    return net, broker


def to_head(net, head):
    while net.chain.head < head:
        net.tick(mine=True)


def handed(net, name):
    """The distinct transactions of `name` handed to the RPC, in their
    order."""
    found = {}
    for transaction in net.chain.handed:
        if transaction["name"] == name:
            found.setdefault(transaction["hash"], transaction)
    return list(found.values())


def mined(net, name, status=1):
    return [t for t in net.chain.mined if t["name"] == name and t["status"] == status]


def said(caplog, text):
    return len([r for r in caplog.records if text in r.getMessage()])


def asked_at(net, key):
    """The head at the tick the queue first holds `key`, ticking a block a
    tick; None where it never does within 400 ticks."""
    for _ in range(400):
        head = net.chain.head
        net.tick(mine=True)
        if net.queue.status(key) is not None:
            return head
    return None


def test_on_a_chain_without_a_base_fee_the_fail_goes_at_the_first_look_past_twice_the_grace(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = missed(tmp_path)
    head = asked_at(net, FAIL_KEY)
    assert head is not None and TURN <= head < TURN + 13
    # The looks before it, every 12 ticks, asked nothing.
    assert [m for m in caplog.messages if "is asked of the queue as fail:6" in m] == [
        f"Order {ORDER}: its fail of order {PREDECESSOR} (reservation {RESERVATION}) is asked of the queue as "
        f"{FAIL_KEY} at block {head}, at the network's price"]
    to_head(net, net.chain.head + 3)
    (fail,) = handed(net, "fail")
    assert fail["to"].lower() == OWNER.lower() and fail["gas"] == 50_000 + 50_000 // 4 and fail["price"] == 1_000_000
    assert [t["block"] for t in mined(net, "fail")] and handed(net, "notice") == []
    assert broker.state(net.chain.head)["current"] == ORDER
    assert said(caplog, f"Order {ORDER}: the window of order {PREDECESSOR} passed its toBlock {LAST} with reservation "
                        f"{RESERVATION} still naming it current; the node sends its fail from block {TURN}") == 1
    block = mined(net, "fail")[0]["block"]
    assert said(caplog, f"Order {ORDER}: its fail of order {PREDECESSOR} is mined in block {block}; the broker "
                        f"credited {TABLE.gFail * 10**9} wei of the token to the node's wallet") == 1
    assert net.run.state["ends"] == {} and FAIL_KEY in net.run.state["sends"]
    to_head(net, net.chain.head + 30)
    assert len(handed(net, "fail")) == 1 and said(caplog, "another sender closed") == 0


def test_a_fail_whose_receipt_names_no_credit_says_the_source_held_none(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = missed(tmp_path)
    broker.write(net.chain.head, lambda s: s["windows"][PREDECESSOR].__setitem__("deposit", 0))
    to_head(net, TURN + 15)
    (fail,) = mined(net, "fail")
    assert said(caplog, f"its fail of order {PREDECESSOR} is mined in block {fail['block']}; its receipt names no "
                        f"credit: the source held none") == 1


def test_a_fail_of_another_sender_mined_inside_the_wait_leaves_nothing_asked(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = missed(tmp_path)
    broker.fail_by(LAST + 8)
    to_head(net, TURN + 40)
    assert net.queue.status(FAIL_KEY) is None and handed(net, "fail") == [] and handed(net, "notice") == []
    assert said(caplog, f"Order {ORDER}: another sender closed the window of order {PREDECESSOR} first: reservation "
                        f"{RESERVATION} names order {ORDER} its current order; the node sends nothing of it") == 1


def test_with_a_base_fee_the_notice_goes_then_the_fail_refused_notice_required_until_its_time(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = missed(tmp_path, base_fee=True)
    head = asked_at(net, NOTICE_KEY)
    assert TURN <= head < TURN + 13
    to_head(net, net.chain.head + 2)
    (notice,) = mined(net, "notice")
    noticed_at = net.chain.time_of(notice["block"])
    # The fail's count, twice the grace and noticeSeconds: 39 blocks past
    # toBlock on the projection; the chain's 5 s blocks reach the notice's
    # time plus noticeSeconds 120 blocks after the notice.
    fail_turn = LAST + 39
    head = asked_at(net, FAIL_KEY)
    assert fail_turn <= head < fail_turn + 13
    while not mined(net, "fail"):
        net.tick(mine=True)
    (fail,) = mined(net, "fail")
    assert net.chain.time_of(fail["block"]) >= noticed_at + NOTICE_SECONDS
    assert len(handed(net, "notice")) == 1 and said(caplog, "('notice required'); it is asked again at the next "
                                                            "look") == 1
    assert said(caplog, f"its notice from block {TURN} and its fail from block {fail_turn} once a notice stands") == 1
    assert said(caplog, f"its notice of order {PREDECESSOR} is mined in block {notice['block']}; the broker credited "
                        f"{TABLE.gNotice * 10**9} wei") == 1


def test_another_senders_notice_stands_and_the_fail_goes_at_its_count(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = missed(tmp_path, base_fee=True)
    broker.notice_by(LAST + 2)
    head = asked_at(net, FAIL_KEY)
    assert head >= LAST + 39 and handed(net, "notice") == [] and net.queue.status(NOTICE_KEY) is None
    while not mined(net, "fail"):
        net.tick(mine=True)
    assert net.chain.time_of(mined(net, "fail")[0]["block"]) >= net.chain.time_of(LAST + 2) + NOTICE_SECONDS
    assert said(caplog, f"a notice of order {PREDECESSOR} stands; its fail follows the count of the notice's wait") == 1


def test_a_base_fee_above_the_predecessors_cap_asks_nothing_and_below_it_the_fields_are_capped(tmp_path):
    net, broker = missed(tmp_path, base_fee=True, eip1559=True, base=10 * GWEI, cap=5 * GWEI, priority=GWEI,
                         network_priority=2 * GWEI, max_fee=100 * GWEI)
    # The successor's own end passed: the cap's wait stands all the same.
    net.run.order_end = net.chain.time_of(1000)
    to_head(net, TURN + 30)
    assert net.queue.status(NOTICE_KEY) is None and handed(net, "notice") == []
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(GWEI)}
    head = asked_at(net, NOTICE_KEY)
    assert head is not None
    to_head(net, net.chain.head + 2)
    (notice,) = handed(net, "notice")
    assert notice["price"] == 5 * GWEI and notice["priority"] == GWEI and mined(net, "notice")


def notice_out(folder, max_fee=100 * GWEI):
    """A notice signed at the cap of 5 gwei and handed, the base fee of 1
    gwei risen to 10 gwei before a block takes it, a row of the order's own
    staged behind it."""
    net, broker = missed(folder, base_fee=True, eip1559=True, base=GWEI, cap=5 * GWEI, priority=GWEI,
                         network_priority=2 * GWEI, max_fee=max_fee)
    for _ in range(400):
        net.run.tick()
        net.queue.step()
        if net.queue.status(NOTICE_KEY) is not None and net.queue.status(NOTICE_KEY).state == sends.OUT:
            break
        net.chain.mine()
        net.clock.t += order_run.TICK_SECONDS
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(10 * GWEI)}
    net.stage(0)
    return net, broker


def test_a_notice_out_when_the_base_fee_rises_is_priced_again_reverts_and_the_row_behind_it_lands(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = notice_out(tmp_path)
    to_head(net, net.chain.head + 30)
    notices = handed(net, "notice")
    assert [t["price"] for t in notices] == [5 * GWEI, int(10 * GWEI * 1.1) + 2 * GWEI]
    assert len({t["nonce"] for t in notices}) == 1
    assert [t["status"] for t in net.chain.mined if t["name"] == "notice"] == [0]
    assert net.session.view(None, net.chain.head)["outputs"] == 1
    assert said(caplog, f"its notice of order {PREDECESSOR} reverted: its price stood above the gas price cap of "
                        f"{5 * GWEI} wei of order {PREDECESSOR}") == 1
    to_head(net, net.chain.head + 40)
    assert len(handed(net, "notice")) == 2 and handed(net, "fail") == []


def test_a_notice_whose_network_price_stands_above_the_ceiling_at_one_look_is_signed_again_at_the_next(tmp_path):
    net, broker = notice_out(tmp_path, max_fee=11 * GWEI)
    read_at = net.run.read_at
    while net.run.read_at == read_at:
        net.tick()
    for _ in range(3):
        net.tick()
    assert len(handed(net, "notice")) == 1
    net.network.max_fee_per_gas = 100 * GWEI
    read_at = net.run.read_at
    while net.run.read_at == read_at:
        net.tick()
    net.tick()
    assert [t["price"] for t in handed(net, "notice")] == [5 * GWEI, int(10 * GWEI * 1.1) + 2 * GWEI]


def test_a_pool_that_refuses_the_second_bytes_is_said_and_nothing_more_is_done(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = notice_out(tmp_path)
    net.chain.refuse_sends = ("Transaction gas price 13000000000wei is too low. There is another transaction with "
                              "same nonce in the queue.")
    for _ in range(40):
        net.tick()
    assert net.queue.status(NOTICE_KEY).state == sends.OUT and handed(net, "fail") == []
    assert said(caplog, f"send {NOTICE_KEY} (notice): out") >= 1 and said(caplog, "the pool holds other bytes") >= 1


def test_a_cap_of_0_takes_the_networks_price(tmp_path):
    net, broker = missed(tmp_path, base_fee=True, eip1559=True, base=10 * GWEI, cap=0, network_priority=2 * GWEI,
                         max_fee=100 * GWEI)
    head = asked_at(net, NOTICE_KEY)
    assert TURN <= head < TURN + 13
    to_head(net, net.chain.head + 2)
    assert [t["price"] for t in handed(net, "notice")] == [int(10 * GWEI * 1.1) + 2 * GWEI] and mined(net, "notice")


def test_on_a_network_that_is_not_eip1559_a_gas_price_above_the_cap_asks_nothing(tmp_path):
    net, broker = missed(tmp_path, base_fee=True, cap=GWEI // 2, gas_price=GWEI)
    to_head(net, TURN + 60)
    assert net.queue.status(NOTICE_KEY) is None and net.queue.status(FAIL_KEY) is None


@pytest.mark.parametrize("at", [FIRST + 5, LAST + 5], ids=["a result inside the window", "a result above toBlock"])
def test_a_predecessors_result_not_applied_makes_the_fail_not_failable_said_once_and_never_asked_again(tmp_path,
                                                                                                    caplog, at):
    caplog.set_level(logging.INFO)
    net, broker = missed(tmp_path)
    broker.result(PREDECESSOR, at)
    head = asked_at(net, FAIL_KEY)
    assert head is not None
    to_head(net, net.chain.head + 60)
    assert net.queue.status(FAIL_KEY).state == sends.REFUSED and handed(net, "fail") == []
    assert said(caplog, f"the broker refused its fail of order {PREDECESSOR} ('not failable'); no notice or fail of "
                        f"it is sent again") == 1
    assert net.run.missed.ended


def test_a_reservation_found_false_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = missed(tmp_path, orders={ORDER: ACCOUNT.address})
    to_head(net, TURN + 40)
    assert net.queue.status(FAIL_KEY) is None
    assert said(caplog, "names no reservation of it (orderReservation found false): no notice or fail of it is "
                        "sent") == 1


def test_every_read_and_send_is_of_the_data_owner_not_of_the_broker_the_pox_names(tmp_path):
    named = "0x" + "b8" * 20
    net, broker = missed(tmp_path, named=named)
    to_head(net, TURN + 15)
    assert mined(net, "fail") and mined(net, "fail")[0]["to"].lower() == OWNER.lower()
    assert net.calls_to(named) == []
    assert {"orderReservation", "pricing", "reservationOf", "params"} <= set(net.calls_to(OWNER))
    assert "hasBaseFee" in net.calls_to(PRICING)


def test_a_fail_that_reverts_is_asked_again_twice_at_most(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = missed(tmp_path)
    outcome = broker.outcome
    net.chain.outcome = lambda t: 0 if t["name"] == "fail" else outcome(t)
    to_head(net, TURN + 120)
    assert [t["status"] for t in net.chain.mined if t["name"] == "fail"] == [0, 0, 0]
    assert said(caplog, f"its fail of order {PREDECESSOR} reverted {sends.SENDS_OF_ONE_MAX} times; it is not sent "
                        f"again") == 1
    assert said(caplog, f"its fail of order {PREDECESSOR} reverted: another sender's send landed first") >= 1
    assert net.run.state["ends"] == {}


def held(net, ticks):
    """`ticks` ticks of the run and passes of the queue in which the chain
    makes blocks that include nothing: what is handed stays out."""
    for _ in range(ticks):
        net.run.tick()
        net.queue.step()
        net.chain.mine(take=False)
        net.clock.t += order_run.TICK_SECONDS


def test_a_fail_refused_behind_a_row_out_is_held_waiting_and_taken_out_at_the_look_that_ends(tmp_path):
    net, broker = missed(tmp_path)
    broker.result(PREDECESSOR, LAST + 1)
    net.stage(0)
    for _ in range(400):
        held(net, 1)
        if net.queue.status(FAIL_KEY) is not None:
            break
    held(net, 4)
    assert net.queue.status(f"row:{ORDER}:0").state == sends.OUT and net.queue.status(FAIL_KEY).state == sends.WAITING
    broker.fail_by(net.chain.head + 1)
    held(net, 14)
    assert net.queue.status(FAIL_KEY) is None and handed(net, "fail") == [] and net.run.missed.ended


def test_a_process_started_again_with_the_notice_mined_hands_the_fail_once(tmp_path):
    queue_file = str(tmp_path / "sends_31337.json")
    net, broker = missed(tmp_path, base_fee=True, queue_file=queue_file)
    to_head(net, TURN + 14)
    assert mined(net, "notice") and net.queue.status(FAIL_KEY) is None
    net.restart(queue_file)
    while not mined(net, "fail"):
        net.tick(mine=True)
    assert len(handed(net, "notice")) == 1 and len(handed(net, "fail")) == 1


def test_a_process_started_again_with_the_fail_out_hands_it_once_and_says_its_credit_not_read(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    queue_file = str(tmp_path / "sends_31337.json")
    net, broker = missed(tmp_path, queue_file=queue_file)
    for _ in range(400):
        net.run.tick()
        net.queue.step()
        if net.queue.status(FAIL_KEY) is not None and net.queue.status(FAIL_KEY).state == sends.OUT:
            break
        net.chain.mine()
        net.clock.t += order_run.TICK_SECONDS
    net.restart(queue_file)
    to_head(net, net.chain.head + 3)
    assert len(handed(net, "fail")) == 1 and len(mined(net, "fail")) == 1
    # Mined, then taken up from the queue's file by a process started
    # again: its receipt holds no logs.
    net.restart(queue_file)
    net.tick()
    assert said(caplog, f"its fail of order {PREDECESSOR} is mined in block {mined(net, 'fail')[0]['block']}; its "
                        f"credit is not read: its receipt is the queue file's, which holds no logs") == 1


def test_the_orders_own_rows_and_result_go_beside_them_their_ends_unchanged(tmp_path):
    net, broker = missed(tmp_path)
    net.stage(0)
    to_head(net, TURN + 4)
    net.stage(1)
    to_head(net, TURN + 16)
    net.finish(2)
    to_head(net, TURN + 30)
    rows = mined(net, "addOutput")
    assert len(rows) == 2 and rows[0]["block"] <= rows[1]["block"] and net.result_block is not None
    assert len(mined(net, "fail")) == 1 and net.run.state["ends"] == {}
    assert set(net.run.state["sends"]) >= {f"result:{ORDER}", FAIL_KEY}
