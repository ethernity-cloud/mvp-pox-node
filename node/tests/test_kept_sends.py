"""What an RPC's refusal of a send tells (utils.nonce_held,
utils.transaction_refused), in OpenEthereum's texts, the node bloxberg runs,
and geth's and Hardhat's: "Transaction with the same hash was already
imported." for a pool that holds the bytes, "another transaction with same
nonce in the queue" for other bytes at a nonce it holds, "Transaction nonce
is too low" for a nonce below the wallet's count and for bytes it has mined,
and "Insufficient funds", each raised as web3 7.6.0's Web3RPCError raises an
RPC's error object (its text the object's repr). A refusal that shows the
transaction was not taken is told apart from an answer that does not tell
whether the bytes reached a pool or were mined."""
import pytest
import requests
from web3.exceptions import TimeExhausted, Web3RPCError

import utils

ALREADY = "Transaction with the same hash was already imported."
SAME_NONCE = ("Transaction gas price 1000000000wei is too low. There is another transaction with same nonce in the "
              "queue. Try increasing the gas price or incrementing the nonce.")
NONCE_LOW = "Transaction nonce is too low. Try incrementing the nonce."
FUNDS = ("Insufficient funds. The account you tried to send transaction from does not have enough funds. Required "
         "100 and got: 0.")


def rpc_error(message, code=-32010):
    """The error web3 7.6.0 raises for an RPC's error object (manager.py
    _validate_response: Web3RPCError(repr(error)))."""
    return Web3RPCError(repr({"code": code, "message": message}))


@pytest.mark.parametrize("message, held", [
    (SAME_NONCE, True), ("replacement transaction underpriced", True),
    ("Replacement transaction underpriced. A gasPrice/maxFeePerGas of at least 44000000000 is necessary to replace "
     "the existing transaction with nonce 0.", True),
    (ALREADY, False), (NONCE_LOW, False), (FUNDS, False), ("transaction underpriced", False)])
def test_a_refusal_for_another_transaction_at_the_nonce_is_told(message, held):
    assert utils.nonce_held(rpc_error(message)) is held


@pytest.mark.parametrize("message", [
    FUNDS, "insufficient funds for gas * price + value",
    "Transaction gas price is too low. It does not satisfy your node's minimal gas price (minimal: 2, got: 1). "
    "Try increasing the gas price.",
    SAME_NONCE, "transaction underpriced", "replacement transaction underpriced",
    "max fee per gas less than block base fee: address 0x1, maxFeePerGas: 1 baseFee: 2"])
def test_a_refusal_that_shows_the_transaction_was_not_taken_is_told(message):
    assert utils.transaction_refused(rpc_error(message))


@pytest.mark.parametrize("error", [
    rpc_error(ALREADY), rpc_error("already known"), rpc_error("request timed out"),
    rpc_error(NONCE_LOW), rpc_error("nonce too low: address 0x1, tx: 3 state: 4", -32000),
    rpc_error("Nonce too low. Expected nonce to be 3 but got 2.", -32000),
    requests.exceptions.ConnectionError("Connection aborted"), requests.exceptions.ReadTimeout("read timed out"),
    rpc_error("There are too many transactions in the queue. Your transaction was dropped due to limit."),
    TimeExhausted("Transaction 0x1 is not in the chain after 180 seconds")])
def test_an_answer_that_does_not_tell_is_no_refusal(error):
    assert not utils.transaction_refused(error)
