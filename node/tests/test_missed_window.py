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
nothing asked above it, the capped fields below it, no notice and no fail
signed above it, one out while the gas price stands above it taken off its
nonce by a transfer of 0 to the wallet and asked again under it, three sends
in all, a transfer above MAX_FEE_PER_GAS, a pool that refuses the second
bytes, a cap of 0, a network that is not EIP-1559; one out when another send
closes the window or a refusal ends the look taken off its nonce, and at the
run's end once the base fee passes it; a process started again with the
transfer out and with it mined; "not failable"; orderReservation found false;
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
    assert len(handed(net, "fail")) == 1 and said(caplog, f"the window of order {PREDECESSOR} is closed") == 0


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
    assert said(caplog, CLOSED) == 1


CLOSED = (f"Order {ORDER}: the window of order {PREDECESSOR} is closed: the broker names order {ORDER} the current order "
          f"of reservation {RESERVATION}; the node sends nothing more of it")


def test_a_window_the_nodes_own_fail_closed_before_a_restart_is_said_closed_and_no_sender_is_named(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    queue_file = str(tmp_path / "sends_31337.json")
    net, broker = missed(tmp_path, queue_file=queue_file)
    until(net, lambda: mined(net, "fail"), take=True)
    for _ in range(3):
        net.chain.mine(9)
        net.queue.step()
    assert net.queue.status(FAIL_KEY) is None
    net.restart(queue_file)
    until(net, lambda: net.run.missed.ended, 40)
    assert said(caplog, CLOSED) == 1 and len(handed(net, "fail")) == 1
    assert said(caplog, "another sender") == 0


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


def state_of(net, key):
    status = net.queue.status(key)
    return None if status is None else status.state


def base_fee(net, wei):
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(wei)}


def until(net, done, ticks=400, take=False):
    """Ticks of the net, a block each, taking the pool's transactions where
    `take`, until `done()`, within `ticks`."""
    for _ in range(ticks):
        if done():
            return
        net.tick()
        net.chain.mine(take=take)
    raise AssertionError(f"not done at block {net.chain.head}: {net.queue.sends}")


def until_out(net, key):
    """Ticks of the net until the send `key` is out, no block taking it."""
    until(net, lambda: state_of(net, key) == sends.OUT)


def next_look(net, take=False):
    """Ticks of the net up to the run's next read of the order, and one
    more, with it one pass of the queue after the look."""
    read_at = net.run.read_at
    until(net, lambda: net.run.read_at != read_at, 40, take)
    net.tick()


def notice_out(folder, max_fee=100 * GWEI, base=10 * GWEI, queue_file=None):
    """A notice signed at the cap of 5 gwei and handed, the base fee of 1
    gwei risen to `base` before a block takes it, a row of the order's own
    staged behind it."""
    net, broker = missed(folder, base_fee=True, eip1559=True, base=GWEI, cap=5 * GWEI, priority=GWEI,
                         network_priority=2 * GWEI, max_fee=max_fee, queue_file=queue_file)
    until_out(net, NOTICE_KEY)
    base_fee(net, base)
    net.stage(0)
    return net, broker


def fail_out(folder, base=10 * GWEI):
    """notice_out's net with another sender's notice standing and the node's
    fail signed at the cap and handed in the place of its notice."""
    net, broker = missed(folder, base_fee=True, eip1559=True, base=GWEI, cap=5 * GWEI, priority=GWEI,
                         network_priority=2 * GWEI, max_fee=100 * GWEI)
    broker.notice_by(LAST + 2)
    until_out(net, FAIL_KEY)
    base_fee(net, base)
    return net, broker


def transfers(net):
    """The distinct transfers of 0 from the wallet to itself handed, in
    their order."""
    found = {}
    for t in net.chain.handed:
        if t["to"] == ACCOUNT.address:
            assert t["data"] == "0x" and t["gas"] == 21_000
            found.setdefault(t["hash"], t)
    return list(found.values())


def test_a_notice_out_when_the_base_fee_passes_the_cap_is_taken_off_its_nonce_and_asked_again_under_the_cap(tmp_path,
                                                                                                          caplog):
    caplog.set_level(logging.INFO)
    net, broker = notice_out(tmp_path)
    to_head(net, net.chain.head + 30)
    (notice,), (transfer,) = handed(net, "notice"), transfers(net)
    assert notice["price"] == 5 * GWEI and transfer["nonce"] == notice["nonce"]
    assert transfer["price"] == int(10 * GWEI * 1.1) + 2 * GWEI
    # The transfer is mined at the notice's nonce, the order's row behind it.
    assert state_of(net, NOTICE_KEY) == sends.CANCELLED and not net.run.missed.noticed
    assert [t["name"] for t in net.chain.mined] == [None, "addOutput"]
    assert net.session.view(None, net.chain.head)["outputs"] == 1
    assert said(caplog, f"Order {ORDER}: the gas price stands above the gas price cap of {5 * GWEI} wei of order "
                        f"{PREDECESSOR}: no notice or fail of it is asked while it does, and one out is taken off its "
                        f"nonce") == 1
    to_head(net, net.chain.head + 40)
    assert len(handed(net, "notice")) == 1 and len(transfers(net)) == 1 and handed(net, "fail") == []
    base_fee(net, GWEI)
    until(net, lambda: net.run.missed.noticed, 40, take=True)
    again = handed(net, "notice")[1]
    assert again["price"] == 5 * GWEI and again["nonce"] == notice["nonce"] + 2 and len(mined(net, "notice")) == 1
    assert len(handed(net, "notice")) == 2 and len(transfers(net)) == 1


def test_no_transfer_is_signed_above_the_ceiling_and_it_is_signed_at_the_first_pass_within_it(tmp_path):
    net, broker = notice_out(tmp_path, max_fee=11 * GWEI)
    next_look(net)
    for _ in range(3):
        net.tick()
    assert len(handed(net, "notice")) == 1 and transfers(net) == []
    net.network.max_fee_per_gas = 100 * GWEI
    net.queue.step()
    assert [t["price"] for t in transfers(net)] == [int(10 * GWEI * 1.1) + 2 * GWEI]
    assert len(handed(net, "notice")) == 1


@pytest.mark.parametrize("out, key, base", [(notice_out, NOTICE_KEY, 10 * GWEI), (notice_out, NOTICE_KEY, GWEI),
                                            (fail_out, FAIL_KEY, 10 * GWEI)],
                         ids=["a notice above the cap", "a notice under the cap", "a fail above the cap"])
def test_a_send_out_when_another_send_closes_the_window_is_taken_off_its_nonce_at_that_look(tmp_path, out, key, base):
    net, broker = out(tmp_path, base=base)
    broker.fail_by(net.chain.head + 1)
    next_look(net)
    assert net.run.missed.ended and len(transfers(net)) == 1
    until(net, lambda: state_of(net, key) == sends.CANCELLED, 5, take=True)
    kind = key.split(":")[0]
    assert len(handed(net, kind)) == 1 and handed(net, kind)[0]["price"] == 5 * GWEI
    assert [t["name"] for t in net.chain.mined if t["name"] in ("notice", "fail")] == []


def test_a_notice_out_at_a_refusal_that_ends_the_look_is_taken_off_its_nonce(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = notice_out(tmp_path, base=GWEI)
    broker.result(PREDECESSOR, FIRST + 5)
    next_look(net)
    assert net.run.missed.ended and said(caplog, "('not failable'); no notice or fail of it is sent again") == 1
    assert len(transfers(net)) == 1
    until(net, lambda: state_of(net, NOTICE_KEY) == sends.CANCELLED, 5, take=True)
    assert mined(net, "notice") == [] and mined(net, "notice", status=0) == []


def closed_by_the_chain(net):
    """The order closed by another's result, its run's end at the next read
    of the chain, no block taking what is out meanwhile."""
    net.result_block = net.chain.head
    for _ in range(40):
        end = net.run.tick()
        if end is not None:
            return end
        net.clock.t += order_run.TICK_SECONDS
    raise AssertionError("the run did not end")


@pytest.mark.parametrize("out, key", [(notice_out, NOTICE_KEY), (fail_out, FAIL_KEY)], ids=["a notice", "a fail"])
def test_at_the_runs_end_a_capped_send_out_stays_until_the_base_fee_passes_it_and_is_then_cancelled_by_the_queue(
        tmp_path, out, key):
    net, broker = out(tmp_path, base=GWEI)
    assert closed_by_the_chain(net).kind == order_run.CLOSED_BY_CHAIN and not net.run.missed.ended
    for _ in range(5):
        net.queue.step()
        net.chain.mine(take=False)
    assert transfers(net) == [] and state_of(net, key) == sends.OUT
    base_fee(net, 10 * GWEI)
    net.chain.mine(take=False)
    net.queue.step()
    assert len(transfers(net)) == 1
    net.chain.mine()
    net.queue.step()
    assert state_of(net, key) == sends.CANCELLED and len(handed(net, key.split(":")[0])) == 1


@pytest.mark.parametrize("out, key", [(notice_out, NOTICE_KEY), (fail_out, FAIL_KEY)], ids=["a notice", "a fail"])
def test_at_the_runs_end_under_a_base_fee_below_the_cap_nothing_is_cancelled_and_the_receipt_is_the_sends(tmp_path, out,
                                                                                                       key):
    net, broker = out(tmp_path, base=GWEI)
    closed_by_the_chain(net)
    net.queue.step()
    net.chain.mine()
    net.queue.step()
    status = net.queue.status(key)
    assert status.state == sends.MINED and status.block == mined(net, key.split(":")[0])[0]["block"]
    assert transfers(net) == [] and "KeeperRefunded" in [name for name, _ in broker.logs_of(status.tx_hash)]


def test_a_process_started_again_after_the_transfer_is_mined_reads_no_notice_mined(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    queue_file = str(tmp_path / "sends_31337.json")
    net, broker = notice_out(tmp_path, queue_file=queue_file)
    next_look(net)
    assert len(transfers(net)) == 1
    net.chain.mine()
    net.restart(queue_file)
    for _ in range(3):
        net.tick(mine=True)
    assert state_of(net, NOTICE_KEY) == sends.CANCELLED and not net.run.missed.noticed
    assert said(caplog, f"its notice of order {PREDECESSOR} is mined") == 0
    # The node's notice is asked again under the cap, and stands then.
    base_fee(net, GWEI)
    until(net, lambda: net.run.missed.noticed, 40, take=True)
    assert len(mined(net, "notice")) == 1 and [t["price"] for t in handed(net, "notice")] == [5 * GWEI] * 2


def test_a_process_started_again_with_the_transfer_out_goes_on_with_it(tmp_path):
    queue_file = str(tmp_path / "sends_31337.json")
    net, broker = notice_out(tmp_path, queue_file=queue_file)
    next_look(net)
    net.restart(queue_file)
    base_fee(net, 20 * GWEI)
    net.chain.mine()
    net.tick()
    first, second = transfers(net)
    assert second["nonce"] == first["nonce"] and second["price"] == int(20 * GWEI * 1.1) + 2 * GWEI
    until(net, lambda: state_of(net, NOTICE_KEY) == sends.CANCELLED, 5, take=True)
    assert len(handed(net, "notice")) == 1


def test_the_key_of_a_notice_cancelled_three_times_is_asked_no_more(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    net, broker = notice_out(tmp_path)
    for count in range(1, sends.SENDS_OF_ONE_MAX + 1):
        until(net, lambda: state_of(net, NOTICE_KEY) == sends.CANCELLED, 40, take=True)
        assert len(transfers(net)) == len(handed(net, "notice")) == count
        base_fee(net, GWEI)
        if count < sends.SENDS_OF_ONE_MAX:
            until_out(net, NOTICE_KEY)
            base_fee(net, 10 * GWEI)
    to_head(net, net.chain.head + 60)
    assert len(handed(net, "notice")) == len(transfers(net)) == sends.SENDS_OF_ONE_MAX and mined(net, "notice") == []
    assert {t["price"] for t in handed(net, "notice")} == {5 * GWEI}
    assert said(caplog, f"its notice of order {PREDECESSOR} ended reverted or cancelled {sends.SENDS_OF_ONE_MAX} times; "
                        f"it is not sent again") == 1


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
    assert said(caplog, f"its fail of order {PREDECESSOR} ended reverted or cancelled {sends.SENDS_OF_ONE_MAX} times; it "
                        f"is not sent again") == 1
    assert said(caplog, f"its fail of order {PREDECESSOR} reverted, and the broker's reason is not read: reservation "
                        f"{RESERVATION} names order {PREDECESSOR} its current order still") == 3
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
