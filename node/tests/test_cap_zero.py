"""gas_ledger under a gasPriceCapWei of 0 (PHASE-D-PLAN.md divergence 22: a
2.0 order on a chain without a base fee): no gas wait holds."""
from gas_ledger import PricingParams, gas_wait_active

GWEI = 10**9
PARAMS = PricingParams(343834, 267445, 971708, 30 * GWEI)


def test_no_gas_wait_holds_under_a_zero_cap():
    assert gas_wait_active(200 * GWEI, PARAMS.priority_fee_wei, 0, 1_800_000_000, None) is False
