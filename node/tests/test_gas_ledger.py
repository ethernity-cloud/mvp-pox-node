"""gas_ledger.OrderGasLedger holds what an order's relays need: the order's
terms and the pricing's params, the names relayed and the rows landed with
the commit names each unlocks, persisted and reloaded; it counts no gas.
orderTerms all zero is an order the PoX did not record."""
from gas_ledger import OrderGasLedger, OrderTerms, PricingParams, order_terms, pricing_params

GWEI = 10**9
CAP = 100 * GWEI
PARAMS = PricingParams(343834, 267445, 971708, 30 * GWEI)


def terms_with(chain_fee_wei):
    return OrderTerms(10**15, 100, chain_fee_wei, CAP, 0, 10**18)


def test_a_ledger_is_recorded_with_its_terms_and_the_pricings_params_alone():
    assert OrderGasLedger(1, terms_with(10**18), PARAMS).recorded
    assert not OrderGasLedger(1, terms_with(10**18), None).recorded
    assert not OrderGasLedger(1, None, PARAMS).recorded
    assert OrderGasLedger(1, terms_with(10**18), PARAMS).cap_wei == CAP
    assert OrderGasLedger(1, None, PARAMS).cap_wei == 0
    assert order_terms((0, 0, 0, 0, 0, 0)) is None


def test_a_ledger_counts_no_gas():
    ledger = OrderGasLedger(1, terms_with(10**18), PARAMS)
    for name in ("spent", "estimates", "admits", "total", "charge", "budget_wei", "reserve", "rows_cost",
                 "commit_cost", "budget_line", "legacy_budget_wei"):
        assert not hasattr(ledger, name), name


def test_the_relayed_names_and_the_rows_landed_are_persisted_and_reloaded(tmp_path):
    path = str(tmp_path / "relay.json")
    ledger = OrderGasLedger(1, terms_with(10**18), PARAMS, path=path)
    ledger.mark_relayed(["esr.commit.k.0.json", "esr.commit.k.1.json"])
    ledger.mark_relayed(["esr.commit.k.0.json"])
    ledger.row_landed(3, ["session.commit.3.k.0.json"])
    ledger.skip(["esr.commit.k.2.json"])
    reloaded = OrderGasLedger(1, terms_with(10**18), PARAMS, path=path)
    assert reloaded.relayed == ["esr.commit.k.0.json", "esr.commit.k.1.json", "esr.commit.k.2.json"]
    assert reloaded.rows_landed == [3]
    assert reloaded.commits_by_row == {3: ["session.commit.3.k.0.json"]}


def test_a_raise_is_read_into_the_ledger():
    ledger = OrderGasLedger(1, terms_with(231 * 10**15), PARAMS)
    assert ledger.terms_stale(1_800_000_000, 15)
    ledger.set_terms(terms_with(240 * 10**15), 1_800_000_000)
    assert ledger.terms.chain_fee_wei == 240 * 10**15
    assert not ledger.terms_stale(1_800_000_014, 15) and ledger.terms_stale(1_800_000_015, 15)


def test_terms_and_params_parse_from_the_contract_shapes():
    terms = order_terms({'pricePerCuHourWei': 1, 'gflops': 2, 'chainFeeWei': 3, 'gasPriceCapWei': 4,
                         'gasAllocated': 5, 'tokenPerPol': 6})
    assert terms == OrderTerms(1, 2, 3, 4, 5, 6)
    assert order_terms([1, 2, 3, 4, 5, 6]) == terms
    struct = [0] * 22
    struct[13], struct[14], struct[15], struct[17] = 343834, 267445, 971708, 30 * GWEI
    assert pricing_params(struct) == PARAMS
    assert pricing_params({'gasPerRow': 343834, 'gasPerCommit': 267445, 'gasPerResult': 971708,
                           'priorityFeeWei': 30 * GWEI}) == PARAMS
