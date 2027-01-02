"""The gas wait and the capped fees of an order's sends, which its caller
gives the queue of sends (sends.Sends.want). It counts no gas.

Every amount is an int of wei."""


def gas_wait_active(base_fee_wei, params, cap_wei, now, order_end, in_window=False):
    """The trustedzones' gas wait (chain_fee.gasWaitActive bounded as
    trustedzone.js.tmpl gasWaitActive bounds it): True while the chain's
    base fee plus the pricing's priority fee is above the order's cap, so no
    row, commit or result is sent. `params` is the pricing's params() as
    the pricing contract answers it, read by its field's name
    (priorityFeeWei). False without a base fee (bloxberg), under a cap of
    0, inside the own handover window, and once the order's end
    (`order_end`, None for unknown) has passed."""
    if base_fee_wei is None or not cap_wei or in_window:
        return False
    if order_end is not None and now >= order_end:
        return False
    return int(base_fee_wei) + int(params.priorityFeeWei) > int(cap_wei)


def capped_fee_fields(cap_wei, priority_fee_wei, ceiling_wei):
    """(price per gas, EIP-1559 fee fields) of a row, commit or result of a
    recorded 2.0 order outside a gas wait: maxFeePerGas the cap, at most the
    operator's ceiling where that is above 0 (0 bounds nothing), and
    maxPriorityFeePerGas the pricing's priority fee, at most
    maxFeePerGas."""
    max_fee = min(int(cap_wei), int(ceiling_wei)) if int(ceiling_wei) else int(cap_wei)
    priority = min(int(priority_fee_wei), max_fee)
    return max_fee, {'type': 2, 'maxFeePerGas': max_fee, 'maxPriorityFeePerGas': priority}
