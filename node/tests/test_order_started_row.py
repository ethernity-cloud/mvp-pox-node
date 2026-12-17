"""utils: the row a node adds to its DP request when it starts running an
order, 'v1:<order>:<block>' under the key etny-st, and the capability a DP
request's metadata4 carries for it. A client reads the row to know within
blocks that its order is being worked on."""
from utils import DP_STARTED_ROW_CAPABILITY, ORDER_STARTED_KEY, order_started_row


def test_the_row_names_the_order_and_the_block():
    assert ORDER_STARTED_KEY == "etny-st"
    assert order_started_row(2053, 30783036) == "v1:2053:30783036"


def test_the_capability_is_one_metadata4_entry():
    metadata4 = f"trustedzones=etny-pynithy-testnet;ipfs=12D3KooWKJZN;{DP_STARTED_ROW_CAPABILITY}"
    assert DP_STARTED_ROW_CAPABILITY in metadata4.split(";")
