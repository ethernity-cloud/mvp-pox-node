"""gas_ledger.gas_wait_active holds the trustedzones' predicate (chain_fee.js
gasWaitActive, bounded as trustedzone.js.tmpl bounds it): a row, commit or
result waits while the base fee plus the pricing's priority fee is above the
order's cap, never without a base fee, under a cap of 0, inside the own
handover window or past the order's end; the fee fields of a relay outside
the wait are the cap bounded by the operator's ceiling (E22), a ceiling of 0
bounding nothing: a row and a result of an order on rows_net's chain are
signed at them (order_run.OrderChain.fees). The pricing's
params() is read by its field's name, priorityFeeWei."""
from types import SimpleNamespace

import pytest

from gas_ledger import capped_fee_fields, gas_wait_active
from test_own_window import windowed

GWEI = 10**9
CAP = 100 * GWEI
PRIORITY = 30 * GWEI
# The pricing's params() as the pricing contract answers it.
PARAMS = SimpleNamespace(priorityFeeWei=PRIORITY)
NOW = 1_700_000_000
END = NOW + 3600


def test_above_the_cap_waits_and_under_it_sends():
    assert gas_wait_active(71 * GWEI, PARAMS, CAP,NOW, END)
    assert not gas_wait_active(70 * GWEI, PARAMS, CAP,NOW, END)
    assert not gas_wait_active(60 * GWEI, PARAMS, CAP,NOW, END)


def test_no_base_fee_never_waits():
    assert not gas_wait_active(None, PARAMS, CAP,NOW, END)


def test_cap_zero_never_waits():
    assert not gas_wait_active(500 * GWEI, PARAMS, 0, NOW, END)


def test_the_own_handover_window_never_waits():
    assert not gas_wait_active(500 * GWEI, PARAMS, CAP,NOW, END, in_window=True)


def test_past_the_orders_end_never_waits():
    assert not gas_wait_active(500 * GWEI, PARAMS, CAP,END, END)
    assert not gas_wait_active(500 * GWEI, PARAMS, CAP,END + 1, END)
    assert gas_wait_active(500 * GWEI, PARAMS, CAP,END - 1, END)


def test_an_unknown_end_does_not_bound_the_wait():
    assert gas_wait_active(500 * GWEI, PARAMS, CAP,NOW, None)


def test_the_relay_fee_is_the_cap_bounded_by_the_ceiling():
    assert capped_fee_fields(CAP, PRIORITY, 500 * GWEI) == (
        CAP, {'type': 2, 'maxFeePerGas': CAP, 'maxPriorityFeePerGas': PRIORITY})
    assert capped_fee_fields(CAP, PRIORITY, 20 * GWEI) == (
        20 * GWEI, {'type': 2, 'maxFeePerGas': 20 * GWEI, 'maxPriorityFeePerGas': 20 * GWEI})


def test_a_ceiling_of_0_bounds_no_relay_fee():
    assert capped_fee_fields(CAP, PRIORITY, 0) == (
        CAP, {'type': 2, 'maxFeePerGas': CAP, 'maxPriorityFeePerGas': PRIORITY})


@pytest.mark.parametrize("ceiling, price, priority", [(0, 5 * GWEI, GWEI), (3 * GWEI, 3 * GWEI, GWEI),
                                                      (100 * GWEI, 5 * GWEI, GWEI)],
                         ids=["no ceiling", "a ceiling below the cap", "a ceiling above the cap"])
def test_an_orders_row_and_result_are_signed_at_its_cap_or_at_the_networks_ceiling_below_it(tmp_path, ceiling, price,
                                                                                           priority):
    net = windowed(tmp_path, reserved=False, eip1559=True, base=GWEI, cap=5 * GWEI, priority=GWEI, max_fee=ceiling)
    net.chain.fee_floor = True
    net.stage(0)
    net.finish(1)
    for _ in range(12):
        net.tick(mine=True)
    assert net.result_block is not None
    assert [(t["name"], t["price"], t["priority"]) for t in net.chain.mined] == [
        ("addOutput", price, priority), ("_addResultToOrderV2", price, priority)]


def test_an_orders_sends_on_a_network_that_is_not_eip1559_take_its_gas_price_whatever_the_cap(tmp_path):
    net = windowed(tmp_path, reserved=False, cap=5 * GWEI, gas_price=2_000_000, max_fee=0)
    net.stage(0)
    net.finish(1)
    for _ in range(12):
        net.tick(mine=True)
    assert [(t["name"], t["price"]) for t in net.chain.mined] == [("addOutput", 2_000_000),
                                                                  ("_addResultToOrderV2", 2_000_000)]
