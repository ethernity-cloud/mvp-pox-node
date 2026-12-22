"""gas_ledger.order_terms reads orderTerms(orderId) as the contract answers
it, a sequence in the ABI's order or a mapping by name; orderTerms all zero
is an order the PoX did not record."""
from gas_ledger import OrderTerms, order_terms


def test_terms_all_zero_are_an_order_the_pox_did_not_record():
    assert order_terms((0, 0, 0, 0, 0, 0)) is None


def test_terms_parse_from_the_contract_shapes():
    terms = order_terms({'pricePerCuHourWei': 1, 'gflops': 2, 'chainFeeWei': 3, 'gasPriceCapWei': 4,
                         'gasAllocated': 5, 'tokenPerPol': 6})
    assert terms == OrderTerms(1, 2, 3, 4, 5, 6)
    assert order_terms([1, 2, 3, 4, 5, 6]) == terms
