"""An order's terms, the gas wait and the capped fees, and a transaction
handed to the RPC whose outcome is not known (KeptSend). It counts no gas.

Every amount is an int of wei."""
from collections import namedtuple

OrderTerms = namedtuple('OrderTerms', 'price_per_cu_hour_wei gflops chain_fee_wei gas_price_cap_wei gas_allocated token_per_pol')

TERMS_FIELDS = ('pricePerCuHourWei', 'gflops', 'chainFeeWei', 'gasPriceCapWei', 'gasAllocated', 'tokenPerPol')


def _field(raw, name, index):
    if isinstance(raw, dict):
        return raw[name]
    if hasattr(raw, name):
        return getattr(raw, name)
    return raw[index]


def order_terms(raw):
    """OrderTerms from orderTerms(orderId) (a sequence in the ABI's order, or
    a mapping by name); None when every field is zero: an order the PoX did
    not record (a 1.1 placement on a 2.0 PoX) is judged as legacy."""
    values = [int(_field(raw, name, index)) for index, name in enumerate(TERMS_FIELDS)]
    if not any(values):
        return None
    return OrderTerms(*values)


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
    operator's ceiling, and maxPriorityFeePerGas the pricing's priority fee,
    at most maxFeePerGas."""
    max_fee = min(int(cap_wei), int(ceiling_wei))
    priority = min(int(priority_fee_wei), max_fee)
    return max_fee, {'type': 2, 'maxFeePerGas': max_fee, 'maxPriorityFeePerGas': priority}


class KeptSend:
    """A signed transaction of this node's wallet that was handed to the RPC
    and whose outcome is not known: its receipt did not come within the
    send's wait, after a send the RPC took or answered that its pool holds
    already, or the call failed in a way that does not tell whether the
    bytes reached a pool or were mined (EtnyPoXNode.__hand_over). It stays
    in the list of kept transactions it was put in (EtnyPoXNode.__keep)
    until it is settled (EtnyPoXNode.__settle_kept).

    `raw` is the signed transaction, `tx_hash` its hash in hex, `nonce` its
    nonce and `label` the text the log names it by. `rows` and `seqs` are
    what a transaction of rows carries, `names`, `records` and `head` what
    a transaction of commits carries (its commit files, their records by
    name, and the chain's head read before it was handed). `now`
    (time.monotonic()) is when it was handed.
    The settlement keeps `handed_at`, when its bytes were last handed;
    `logged_at`, when it was last logged; and `used_head`, the first block
    at which the wallet's count was read past its nonce (None until then)."""

    def __init__(self, raw, tx_hash, nonce, label, now, rows=(), seqs=(), names=(), records=None, head=None):
        self.raw = raw
        self.tx_hash = tx_hash
        self.nonce = int(nonce)
        self.label = label
        self.rows = list(rows)
        self.seqs = list(seqs)
        self.names = list(names)
        self.records = dict(records or {})
        self.head = head
        self.kept_at = now
        self.handed_at = now
        self.logged_at = now
        self.used_head = None
