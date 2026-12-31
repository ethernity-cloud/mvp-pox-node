"""A reserved order in its own hand-over window (order_run.Run with its
order_windows.Windows): inside the window no gas wait holds a send and each
takes the network's price whatever the order's cap, a send out at the first
head inside it is priced anew at that tick, one whose network price stands
above MAX_FEE_PER_GAS waits, and above toBlock the cap and the wait stand
again; on a network without a base fee nothing of a send changes; each
session end of session-rows.json windows.ownEnds and the forced vector's
result lands below toBlock; once the kept window's toBlock is passed no row
not signed yet is sent until transaction.call is read, and then none at or
above its count of outputs, the rows below it before the result; a row out
when the call is read and mined after it makes the PoX refuse the result,
and the node closes the order. On rows_net's stand-ins."""
from types import SimpleNamespace

from chain_stand_in import abi_of
import order_run
import sends
from litvm_spec import spec_json
from rows_net import NO_WINDOW, ORDER, POX, PRICING, START_HEAD, Net, pointer_of

GWEI = 10**9


def window(first, last):
    return dict(NO_WINDOW, predecessor=ORDER, successorPlaced=True, successor=ORDER + 1, fromBlock=first, toBlock=last)


def windowed(folder, first=1010, last=1030, reserved=True, eip1559=False, base=None, cap=0, priority=0,
             network_priority=0, max_fee=0, gas_price=2_000_000):
    """A Net of ORDER, reserved with the own window `first` to `last` where
    `reserved`, on a network of EIP-1559 where `eip1559` (its priority fee
    `network_priority` and its ceiling `max_fee`, wei), whose blocks carry
    the base fee `base`; the order's gas price cap `cap` and the pricing's
    priority fee `priority`."""
    net = Net(folder, windows=reserved)
    net.network.eip1559 = eip1559
    net.network.gas_price = gas_price
    net.network.max_fee_per_gas = max_fee
    net.network.max_priority_fee_per_gas = network_priority
    if base is not None:
        net.chain.header_fields["all"] = {"baseFeePerGas": hex(base)}
    net.chain.answer(POX, "orderTerms", {"pricePerCuHourWei": 0, "gflops": 0, "chainFeeWei": 0, "gasPriceCapWei": cap,
                                         "gasAllocated": 0, "tokenPerPol": 0})
    fields = next(f for f in abi_of("pricing") if f.get("name") == "params")["outputs"][0]["components"]
    net.chain.answer(PRICING, "params", dict({f["name"]: 0 for f in fields}, epochSeconds=3600, priorityFeeWei=priority))
    if reserved:
        net.reserve(own=lambda block: window(first, last))
    return net


def handed(net, name):
    """The distinct transactions of `name` handed to the RPC, in their
    order."""
    found = {}
    for transaction in net.chain.handed:
        if transaction["name"] == name:
            found.setdefault(transaction["hash"], transaction)
    return list(found.values())


def ticks_to(net, head):
    while net.chain.head < head:
        net.tick(mine=True)


def test_inside_its_own_window_a_row_goes_at_the_networks_price_and_above_to_block_the_cap_and_the_wait_stand(
        tmp_path):
    net = windowed(tmp_path, eip1559=True, base=10 * GWEI, cap=5 * GWEI, priority=GWEI, network_priority=2 * GWEI,
                   max_fee=100 * GWEI)
    net.stage(0)
    ticks_to(net, 1010)
    assert handed(net, "addOutput") == []
    net.tick(mine=True)
    rows = handed(net, "addOutput")
    assert len(rows) == 1 and rows[0]["price"] == int(10 * GWEI * 1.1) + 2 * GWEI
    assert net.session.view(None, net.chain.head)["outputs"] == 1
    # The window handoverOf no longer answers once kept: it stands.
    net.own = lambda block: dict(NO_WINDOW, found=False)
    ticks_to(net, 1035)
    assert net.run.windows.kept and net.run.windows.own.toBlock == 1030
    net.stage(1)
    net.finish(2)
    for _ in range(3):
        net.tick(mine=True)
    assert len(handed(net, "addOutput")) == 1
    net.chain.header_fields["all"] = {"baseFeePerGas": hex(GWEI)}
    for _ in range(4):
        net.tick(mine=True)
    rows = handed(net, "addOutput")
    results = handed(net, "_addResultToOrderV2")
    assert len(rows) == 2 and rows[1]["price"] == 5 * GWEI
    assert len(results) == 1 and results[0]["price"] == 5 * GWEI and net.result_block is not None


def test_on_a_network_without_a_base_fee_a_reserved_orders_sends_are_those_of_a_spot_order(tmp_path):
    """The row of bloxberg_testnet_pox20 (no EIP-1559, GAS_PRICE 2,000,000):
    the same rows and result, their calldata, price and block, for an order
    with its own window and for a spot order."""
    mined = []
    for reserved in (True, False):
        net = windowed(tmp_path / str(reserved), reserved=reserved)
        net.chain.head = 1005
        net.stage(0)
        ticks_to(net, 1015)
        net.stage(1)
        ticks_to(net, 1020)
        net.finish(2)
        ticks_to(net, 1026)
        assert net.result_block is not None
        mined.append([(t["name"], t["data"], t["price"], t["block"]) for t in net.chain.mined])
    assert mined[0] == mined[1] and {price for _, _, price, _ in mined[0]} == {2_000_000}


def test_a_send_out_at_from_block_is_priced_anew_at_that_tick_and_one_above_the_ceiling_waits(tmp_path):
    net = windowed(tmp_path, eip1559=True, base=2 * GWEI, cap=5 * GWEI, priority=GWEI, network_priority=3 * GWEI,
                   max_fee=100 * GWEI)
    net.chain.head = 1005
    net.stage(0)
    net.tick()
    rows = handed(net, "addOutput")
    assert len(rows) == 1 and rows[0]["price"] == 5 * GWEI
    net.chain.mine(blocks=5, take=False)
    net.tick()
    rows = handed(net, "addOutput")
    assert len(rows) == 2 and rows[1]["nonce"] == rows[0]["nonce"]
    # The network's price, 5.2 gwei, is not a tenth above the 5 gwei out:
    # the second bytes take 5.5 gwei.
    assert rows[1]["price"] == max(int(2 * GWEI * 1.1) + 3 * GWEI, 5 * GWEI * 11 // 10) == 5 * GWEI * 11 // 10
    net.chain.mine()
    assert net.session.view(None, net.chain.head)["outputs"] == 1
    net.network.max_fee_per_gas = 5 * GWEI
    net.stage(1)
    for _ in range(3):
        net.tick(mine=True)
    assert len(handed(net, "addOutput")) == 2
    assert net.queue.status(f"row:{ORDER}:1").state == sends.WAITING


def test_on_a_network_without_a_base_fee_the_window_changes_no_fee_field(tmp_path):
    net = windowed(tmp_path)
    net.chain.head = 1005
    net.stage(0)
    net.tick()
    net.chain.mine(blocks=5, take=False)
    net.tick()
    net.chain.mine()
    net.stage(1)
    ticks_to(net, 1036)
    net.stage(2)
    net.finish(3)
    ticks_to(net, 1045)
    assert [t["price"] for t in handed(net, "addOutput")] == [2_000_000] * 3
    assert [t["price"] for t in handed(net, "_addResultToOrderV2")] == [2_000_000]


def test_each_session_end_of_the_own_window_cases_lands_its_result_below_to_block(tmp_path):
    cases = spec_json("session-rows.json")["suite2Inputs"]["reserved"]["windows"]["ownEnds"]["cases"]
    assert len(cases) == 6
    for n, case in enumerate(cases):
        net = windowed(tmp_path / str(n), first=case["fromBlock"], last=case["toBlock"])
        net.chain.head = case["expected"]["signedAt"] - 1
        net.tick()
        net.chain.head = case["expected"]["signedAt"]
        net.finish(0)
        net.tick(mine=True)
        assert net.result_block == case["expected"]["signedAt"] + 1 < case["toBlock"], case["name"]


def test_the_forced_vectors_result_asked_after_its_pin_wait_lands_below_to_block_at_31_s_a_block(tmp_path):
    vector = spec_json("session-rows.json")["times"]["forcedVector"]
    net = windowed(tmp_path, first=1110, last=vector["toBlock"])
    net.chain.block_seconds = vector["blockSeconds"]
    net.order_end = net.chain.time_of(vector["toBlock"]) + 7200
    net.pins = SimpleNamespace(pin=lambda path, name: None, pinning=lambda cid: False, pinned=lambda cid: False)
    net.result_path = str(tmp_path / "result.txt")
    net.run = net.run_of()
    net.chain.head = vector["controlAtHead"] - 1
    net.tick()
    data = b"the forced transfer's result"
    kind, digest = pointer_of(data)
    plain = spec_json("agent-objects.json")["vectors"]["result"]["plain"]
    net.store.objects["result.txt"] = data
    net.store.objects["transaction.txt"] = plain["transactionTxt"].encode()
    net.store.objects["transaction.call"] = (f"v3:{ORDER}:0:0:0x{START_HEAD.hex()}:0x{'00' * 32}:{kind}:"
                                             f"{digest.hex()}").encode()
    net.chain.mine()
    assert net.chain.head == vector["controlAtHead"]
    read_at = next_block = net.clock.t
    asked_at = None
    while net.result_block is None and net.clock.t - read_at < 600:
        net.tick()
        if asked_at is None and net.queue.status(f"result:{ORDER}") is not None:
            asked_at = net.clock.t - order_run.TICK_SECONDS
        if net.clock.t - next_block >= vector["blockSeconds"]:
            next_block += vector["blockSeconds"]
            net.chain.mine()
    assert asked_at - read_at >= order_run.order_rows.PIN_WAIT_SECONDS
    assert net.result_block is not None and net.result_block < vector["toBlock"]


def test_rows_staged_after_to_block_are_not_sent_and_the_result_of_the_calls_cover_is_taken(tmp_path):
    """A transfer: rows 0 and 1 landed, the frames 2 and 3 staged once the
    kept window's toBlock is passed, transaction.call covering 2 rows."""
    net = windowed(tmp_path)
    net.stage(0)
    net.stage(1)
    ticks_to(net, 1032)
    assert net.session.view(None, net.chain.head)["outputs"] == 2
    net.stage(2)
    net.stage(3)
    for _ in range(3):
        net.tick(mine=True)
    net.finish(2)
    ticks_to(net, net.chain.head + 4)
    assert len(handed(net, "addOutput")) == 2
    assert [t["status"] for t in net.sent("_addResultToOrderV2")] == [1]


def test_on_an_end_that_is_no_transfer_the_rows_held_after_to_block_go_before_the_result(tmp_path):
    net = windowed(tmp_path)
    ticks_to(net, 1032)
    net.stage(0)
    net.stage(1)
    for _ in range(3):
        net.tick(mine=True)
    assert handed(net, "addOutput") == []
    net.finish(2)
    ticks_to(net, net.chain.head + 6)
    rows = [t["block"] for t in net.sent("addOutput")]
    results = [t["block"] for t in net.sent("_addResultToOrderV2")]
    assert len(rows) == 2 and len(results) == 1 and max(rows) <= results[0]


def test_a_spot_orders_last_pass_sends_its_rows_before_its_result_as_on_any_order(tmp_path):
    net = windowed(tmp_path, reserved=False)
    ticks_to(net, 1032)
    net.stage(0)
    net.stage(1)
    net.finish(2)
    ticks_to(net, net.chain.head + 6)
    rows = [t["block"] for t in net.sent("addOutput")]
    results = [t["block"] for t in net.sent("_addResultToOrderV2")]
    assert len(rows) == 2 and len(results) == 1 and max(rows) <= results[0]


def test_a_row_out_when_the_call_is_read_and_mined_after_it_makes_the_pox_refuse_the_result_and_the_node_closes(
        tmp_path):
    net = windowed(tmp_path)
    net.stage(0)
    ticks_to(net, 1015)
    net.stage(1)
    net.tick()
    assert net.queue.status(f"row:{ORDER}:1").state == sends.OUT
    net.finish(1)
    net.tick()
    assert net.queue.status(f"result:{ORDER}").state == sends.OUT
    net.chain.mine()
    results = [t for t in net.chain.mined if t["name"] == "_addResultToOrderV2"]
    assert [t["status"] for t in results] == [0]
    end = None
    for _ in range(30):
        end = net.tick(mine=True)
        if end is not None:
            break
    assert end is not None and end.kind == order_run.CLOSED_OWN
    closing = [t for t in net.sent("_addResultToOrderV2")]
    assert len(closing) == 1 and net.run.state["closing"].startswith("v3:")
