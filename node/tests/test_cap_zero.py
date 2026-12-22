"""gas_ledger under a gasPriceCapWei of 0 (PHASE-D-PLAN.md divergence 22: a
2.0 order on a chain without a base fee): no gas wait holds."""
from types import SimpleNamespace

from gas_ledger import gas_wait_active

GWEI = 10**9
# The pricing's params() as the pricing contract answers it, read by name.
PARAMS = SimpleNamespace(priorityFeeWei=30 * GWEI)


def test_no_gas_wait_holds_under_a_zero_cap():
    assert gas_wait_active(200 * GWEI, PARAMS, 0, 1_800_000_000, None) is False
