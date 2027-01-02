"""sends.Sends, the queue of one wallet on one chain, on the chain stand-in
(chain_stand_in.Chain) with a clock of the test's: the nonce is the higher
of the wallet's count and the last one signed plus one, a key waiting or
out is never sent twice, the bytes are handed again every 30 s while the
count has not passed their nonce, a send is settled by its receipt, else by
the count and its test at one block, a read that fails decides nothing, a
mined send stays until the head is RPC_REPLICA_LAG_BLOCKS past it, and the
log holds one line at a send, one at its end and one a minute between.

The gas limit: a start's, a row's and a result's the larger of the gas
table's figure and the estimate, the figure alone where the estimate is
refused behind a send still out (agent-objects.json output.gasLimit and its
vector withCommits, over gas-table.json's tables); a heartbeat's
beat_gas_limit; any other the estimate and a quarter. The price: the
network's, an order's fee fields where given, a wait where the base fee
sets it above the ceiling; a send with a deadline starts at
full_block_price, and a send still out after two full blocks is signed
again at its nonce at twice its price, up to the ceiling, but for one with
fee fields of its caller's, which starts at them and is signed at another
price by its caller's reprice alone. On an EIP-1559
network a send out at its network's price is signed again at its nonce at
the pass whose base fee and priority fee stand above the max fee of its
newest bytes, each fee field at least a tenth above them, up to the
ceiling, 0 bounding nothing; an order's capped send and a send on a network
that is not EIP-1559 are not; the queue's file holds every version, the
calldata of each send and the fee fields its caller gave it, so that a send
taken up from it is priced as any other of its kind though its caller does
not ask its key. A send its caller cancels gives its nonce to a transfer of
0 from the wallet to itself, a tenth above the bytes out at least and within
the ceiling, followed by the queue alone; it ends cancelled where the
transfer is mined and mined where its own bytes are, in the process that
signed them as in the next."""
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_account import Account
from web3 import Web3

import matching_rules
import pox_client
import sends
from chain_stand_in import Chain, Revert, abi_of
from constants import RPC_REPLICA_LAG_BLOCKS
from litvm_spec import spec_json

# A key of the tests alone.
ACCOUNT = Account.from_key("0x" + "01" * 32)
WALLET = ACCOUNT.address
POX = "0x" + "c1" * 20
MATCHING = "0x" + "c2" * 20
ORDER = 4101
LOG = logging.getLogger("test-sends")


class Clock:
    """time.monotonic as the queue reads it, moved by the test."""

    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def network(**overrides):
    """A network's price as config.NetworkConfig holds it: bloxberg's."""
    fields = dict(name="bloxberg_testnet_pox20", eip1559=False, gas_price=2_000_000, gas_price_measure="wei",
                  max_fee_per_gas=128_000_000, max_priority_fee_per_gas=0, rpc_delay=0)
    fields.update(overrides)
    return SimpleNamespace(**fields)


# The functions of the release's ABIs the tests send, bound alone: web3
# validates a whole ABI at each bind.
SENT = {"pox": ("addOutput", "addOutputWithCommits", "start", "_addResultToOrderV2"),
        "matching": ("beat", "announce", "pause")}


def entries(kind, names):
    return [e for e in abi_of(kind) if e.get("type") == "function" and e["name"] in names]


class Stand:
    """A chain, a queue of WALLET on it, the PoX and PoxMatching bound."""

    def __init__(self, net=None, head=1000):
        self.chain = Chain(chain_id=8995, head=head)
        self.chain.deploy(POX, "pox")
        self.chain.deploy(MATCHING, "matching")
        self.w3 = Web3(self.chain)
        self.clock = Clock()
        self.queue = sends.Sends(8995, WALLET, LOG, self.clock)
        self.network = net or network()
        self.queue.attach(self.w3, ACCOUNT, self.network)
        self.pox = self.w3.eth.contract(address=Web3.to_checksum_address(POX), abi=entries("pox", SENT["pox"]))
        self.matching = self.w3.eth.contract(address=Web3.to_checksum_address(MATCHING),
                                             abi=entries("matching", SENT["matching"]))

    def row(self, position):
        return self.pox.functions.addOutput(ORDER, bytes([position]) * 8, b"\x01" * 65)

    def beat(self):
        return self.matching.functions.beat()

    def carried(self, call):
        """The test of `call`: whether a transaction of its data is mined at
        or below the block."""
        data = call._encode_transaction_data()
        return lambda block: any(t["data"] == data and t["block"] <= block and t["status"] == 1
                                 for t in self.chain.mined)

    def want(self, key, call, kind, **kwargs):
        return self.queue.want(key, call, kind, self.carried(call), network=self.network, **kwargs)

    def step(self, seconds=sends.PASS_SECONDS):
        self.queue.step()
        self.clock.t += seconds

    def nonces(self):
        return sorted(t["nonce"] for t in self.chain.mined if t["from"] == WALLET.lower())


def state(stand, key):
    return stand.queue.status(key).state


# ------------------------------------------------------------ the nonce

def test_a_heartbeat_asked_for_while_three_rows_are_out_takes_the_fourth_nonce():
    stand = Stand()
    stand.chain.outside(WALLET)
    for p in range(3):
        assert stand.want(f"row:{ORDER}:{p}", stand.row(p), "row").state == sends.WAITING
    stand.step()
    assert [stand.queue.status(f"row:{ORDER}:{p}").nonce for p in range(3)] == [1, 2, 3]
    assert stand.want("beat:41550", stand.beat(), "beat").state == sends.WAITING
    stand.step()
    assert stand.queue.status("beat:41550").nonce == 4
    stand.chain.mine()
    stand.step()
    keys = [f"row:{ORDER}:{p}" for p in range(3)] + ["beat:41550"]
    assert [state(stand, k) for k in keys] == [sends.MINED] * 4
    assert stand.nonces() == [0, 1, 2, 3, 4]
    assert len(stand.chain.handed) == 4


def test_a_key_waiting_or_out_is_never_sent_twice():
    stand = Stand()
    first = stand.want("beat:41550", stand.beat(), "beat")
    assert stand.want("beat:41550", stand.beat(), "beat") == first
    stand.step()
    out = stand.want("beat:41550", stand.beat(), "beat")
    assert out.state == sends.OUT and out.nonce == 0
    stand.step()
    stand.chain.mine()
    stand.step()
    assert stand.want("beat:41550", stand.beat(), "beat").state == sends.MINED
    assert len(stand.chain.handed) == 1 and stand.nonces() == [0]


def test_a_row_that_reverts_under_two_behind_it_ends_alone():
    stand = Stand()
    reverted = stand.row(0)._encode_transaction_data()
    stand.chain.outcome = lambda transaction: 0 if transaction["data"] == reverted else 1
    for p in range(3):
        stand.want(f"row:{ORDER}:{p}", stand.row(p), "row")
    stand.step()
    stand.chain.mine()
    stand.step()
    assert [state(stand, f"row:{ORDER}:{p}") for p in range(3)] == [sends.REVERTED, sends.MINED, sends.MINED]
    assert stand.queue.status(f"row:{ORDER}:0").receipt["status"] == 0
    # Its caller asks again: a new send at the next nonce.
    again = stand.want(f"row:{ORDER}:0", stand.row(0), "row")
    assert again.state == sends.WAITING
    stand.chain.outcome = lambda transaction: 1
    stand.step()
    assert stand.queue.status(f"row:{ORDER}:0").nonce == 3
    stand.chain.mine()
    stand.step()
    assert state(stand, f"row:{ORDER}:0") == sends.MINED and stand.nonces() == [0, 1, 2, 3]


def test_a_nonce_taken_from_outside_loses_the_send_and_the_next_takes_the_count():
    stand = Stand()
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step()
    assert stand.queue.status("beat:41550").nonce == 0
    stand.chain.pool.clear()
    stand.chain.outside(WALLET)
    stand.step()
    assert state(stand, "beat:41550") == sends.LOST
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step()
    assert stand.queue.status("beat:41550").nonce == 1
    stand.chain.mine()
    stand.step()
    assert state(stand, "beat:41550") == sends.MINED and stand.nonces() == [0, 1]


def test_the_nonce_stays_above_the_last_one_signed_while_a_replica_answers_an_older_count():
    stand = Stand()
    stand.want("row:4101:0", stand.row(0), "row")
    stand.step()
    stand.chain.mine()
    stand.step()
    stand.chain.lag = 1
    stand.want("row:4101:1", stand.row(1), "row")
    stand.step()
    assert stand.queue.status("row:4101:1").nonce == 1


# --------------------------------------------------- the RPC away, the hands

def away(stand, seconds):
    stand.chain.silent = True
    for _ in range(int(seconds // sends.PASS_SECONDS)):
        stand.step()
    stand.chain.silent = False


@pytest.mark.parametrize("when", ["before the hand", "between hand and receipt", "after the receipt"])
def test_the_rpc_away_for_two_minutes_decides_nothing(when):
    stand = Stand()
    stand.want("beat:41550", stand.beat(), "beat")
    if when == "before the hand":
        away(stand, 120)
        assert stand.chain.handed == [] and state(stand, "beat:41550") == sends.WAITING
    stand.step()
    if when == "between hand and receipt":
        stand.chain.mine()
        away(stand, 120)
        assert state(stand, "beat:41550") == sends.OUT
    stand.chain.mine()
    stand.step()
    assert state(stand, "beat:41550") == sends.MINED
    if when == "after the receipt":
        stand.chain.mine(RPC_REPLICA_LAG_BLOCKS)
        away(stand, 120)
        assert state(stand, "beat:41550") == sends.MINED
        stand.step()
        assert stand.queue.status("beat:41550") is None
    assert stand.nonces() == [0]


def test_the_bytes_are_handed_again_every_30_seconds_while_the_count_is_not_past_their_nonce():
    stand = Stand()
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step(seconds=10)
    stand.chain.pool.clear()
    stand.step(seconds=10)
    stand.step(seconds=10)
    assert len(stand.chain.handed) == 1
    stand.step()
    assert len(stand.chain.handed) == 2 and len({t["hash"] for t in stand.chain.handed}) == 1
    stand.chain.mine()
    stand.step()
    assert state(stand, "beat:41550") == sends.MINED


def test_a_pool_holding_other_bytes_at_the_nonce_is_noted_and_decides_nothing():
    stand = Stand()
    stand.chain.pool[(WALLET.lower(), 0)] = {"hash": "0x" + "77" * 32, "from": WALLET.lower(), "nonce": 0, "to": None,
                                           "name": None, "data": "0x", "gas": 21000, "price": 10 ** 12}
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step()
    send = stand.queue.sends["beat:41550"]
    assert send.state == sends.OUT and "the pool holds other bytes at nonce 0" in send.note


def test_a_mined_send_stays_until_the_lag_and_one_whose_receipt_is_gone_is_handed_again():
    stand = Stand()
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step()
    stand.chain.mine()
    stand.step()
    mined = stand.queue.status("beat:41550")
    stand.chain.unmine(mined.tx_hash)
    stand.step()
    assert state(stand, "beat:41550") == sends.OUT and len(stand.chain.handed) == 2
    stand.chain.mine()
    stand.step()
    block = stand.queue.status("beat:41550").block
    stand.chain.mine(RPC_REPLICA_LAG_BLOCKS - 1)
    stand.step()
    assert state(stand, "beat:41550") == sends.MINED
    stand.chain.mine()
    stand.step()
    assert stand.queue.status("beat:41550") is None and stand.chain.head == block + RPC_REPLICA_LAG_BLOCKS
    assert stand.nonces() == [0]


def test_the_queue_holds_the_sends_of_a_prefix_waiting_out_and_mined_up_to_the_lag_and_none_that_ended():
    stand = Stand()
    sender = sends.Sender(stand.queue, stand.network)
    assert not sender.holds("beat:")
    stand.want("beat:41550", stand.beat(), "beat")
    found = []
    for _ in range(RPC_REPLICA_LAG_BLOCKS + 4):
        status = stand.queue.status("beat:41550")
        found.append((status and status.state, sender.holds("beat:"), sender.holds("row:")))
        stand.step()
        stand.chain.mine()
    assert found[:3] == [(sends.WAITING, True, False), (sends.OUT, True, False), (sends.MINED, True, False)]
    assert set(found[3:-1]) == {(sends.MINED, True, False), (None, False, False)} and found[-1][0] is None
    stand.chain.contracts[MATCHING.lower()].estimates["beat"] = Revert("BeatRefused")
    stand.want("beat:41551", stand.beat(), "beat")
    stand.step()
    assert state(stand, "beat:41551") == sends.REFUSED and not sender.holds("beat:")


def test_a_send_found_by_the_count_and_its_test_is_mined_with_no_receipt():
    stand = Stand()
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step()
    stand.chain.mine()
    stand.chain.receipts.clear()
    stand.step()
    found = stand.queue.status("beat:41550")
    assert found.state == sends.MINED and found.receipt is None and found.block == stand.chain.head


# ------------------------------------------------------------- the estimate

def test_an_estimate_refused_alone_ends_the_send_and_sends_nothing():
    stand = Stand()
    stand.chain.contracts[MATCHING.lower()].estimates["beat"] = Revert("beat counted")
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step()
    refused = stand.queue.status("beat:41550")
    assert (refused.state, refused.reason, refused.nonce) == (sends.REFUSED, "beat counted", None)
    assert stand.chain.handed == []


# ----------------------------------------------------------- two handles

def test_the_wallets_count_and_its_sends_stand_in_sends_alone():
    node = Path(sends.__file__).parent
    calls = ("send_raw_transaction", "get_transaction_count", "wait_for_transaction_receipt", "sign_transaction")
    for source in node.glob("*.py"):
        text = source.read_text(encoding="utf-8")
        found = [name for name in calls if name in text]
        if source.name == "sends.py":
            assert found == ["send_raw_transaction", "get_transaction_count", "sign_transaction"]
        else:
            assert found == [], source.name


def test_two_handles_of_one_chain_share_one_queue_and_its_nonces():
    first = sends.queue_of(8995, WALLET, LOG)
    assert sends.queue_of(8995, WALLET.lower(), LOG) is first
    assert sends.queue_of(80002, WALLET, LOG) is not first
    stand = Stand()
    unsafe = network(name="bloxberg_testnet_unsafe_pox20")
    other = Web3(stand.chain)
    stand.want("beat:41550", stand.beat(), "beat")
    stand.queue.attach(other, ACCOUNT, unsafe)
    sends.Sender(stand.queue, unsafe).want("beat:41551", stand.beat(), "beat", stand.carried(stand.beat()))
    assert stand.queue.sends["beat:41551"].network is unsafe and stand.queue.sends["beat:41550"].network is stand.network
    stand.step()
    assert [stand.queue.status(k).nonce for k in ("beat:41550", "beat:41551")] == [0, 1]
    stand.chain.mine()
    stand.step()
    assert stand.nonces() == [0, 1]


# ------------------------------------------------------------------ the log

def test_one_line_at_a_send_at_its_end_and_one_a_minute_between(caplog):
    stand = Stand()
    caplog.set_level(logging.INFO, logger=LOG.name)
    stand.want("beat:41550", stand.beat(), "beat")
    for _ in range(90):
        stand.step()
    stand.chain.mine()
    stand.step()
    lines = [r.getMessage() for r in caplog.records if "beat:41550" in r.getMessage()]
    assert "nonce 0" in lines[0] and "mined in block" in lines[-1]
    # Out from 0 s to 180 s: the minute lines at 60 s and 120 s; at 180 s it
    # is mined.
    assert len(lines) == 4 and all("out, transaction" in line for line in lines[1:3])


# --------------------------------------------------------------- the gas

def gas_table(network):
    """The GasTable of gas-table.json's table of `network` ("any": the
    placeholder), from its three words."""
    found = next(t for t in spec_json("gas-table.json")["tables"] if t["network"] == network)
    return pox_client.gas_table_of(1, int(found["first"], 16), int(found["second"], 16), int(found["third"], 16))


def handed_gas(stand, key):
    tx_hash = stand.queue.status(key).tx_hash
    return next(t["gas"] for t in stand.chain.handed if t["hash"] == tx_hash)


@pytest.mark.parametrize("estimate, limit", [(300_000, 500_000), (600_000, 600_000)])
def test_a_row_with_records_takes_the_larger_of_the_tables_figure_and_its_estimate(estimate, limit):
    vector = spec_json("agent-objects.json")["vectors"]["withCommits"]
    records = json.loads(vector["commitsObject"])
    figure = sends.table_figure(gas_table("any"), "row", records=records)
    assert figure == int(vector["tableGas"])
    stand = Stand()
    stand.chain.contracts[POX.lower()].estimates["addOutput"] = estimate
    stand.want("row:4101:5", stand.row(5), "row", gas=sends.Table(figure))
    stand.step()
    assert handed_gas(stand, "row:4101:5") == limit


def test_the_figures_of_a_start_a_result_and_a_row_of_sixteen_first_records():
    table = gas_table("bloxberg_testnet")
    c = next(t for t in spec_json("gas-table.json")["tables"] if t["network"] == "bloxberg_testnet")["constants"]
    assert sends.table_figure(table, "start") == int(c["gStart"])
    assert sends.table_figure(table, "start", session=True) == int(c["gStartSession"])
    assert sends.table_figure(table, "result") == int(c["gResult"])
    assert sends.table_figure(table, "result", session=True) == int(c["gResultSession"])
    first = [{"expectedVersion": 0}] * 16
    assert sends.table_figure(table, "row", records=first) == (
        int(c["gRow"]) + 16 * int(c["gCommitInRow"]) + 16 * int(c["gKeyFirst"]))
    assert sends.table_figure(table, "row") == int(c["gRow"])
    with pytest.raises(ValueError):
        sends.table_figure(table, "beat")


def test_an_estimate_refused_behind_the_row_it_follows_takes_the_tables_figure_and_another_send_waits():
    stand = Stand()
    stand.want("row:4101:0", stand.row(0), "row", gas=sends.Table(200_000), after="start:4101")
    stand.step()
    pox = stand.chain.contracts[POX.lower()]
    matching = stand.chain.contracts[MATCHING.lower()]
    pox.estimates["addOutput"] = Revert("position not reached")
    matching.estimates["beat"] = Revert("not yet")
    stand.want("row:4101:1", stand.row(1), "row", gas=sends.Table(200_000), after="row:4101:0")
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step()
    assert state(stand, "row:4101:1") == sends.OUT and handed_gas(stand, "row:4101:1") == 200_000
    assert state(stand, "beat:41550") == sends.WAITING
    # Once no send is out a refusal is the send's end.
    stand.chain.mine()
    stand.step()
    stand.step()
    assert state(stand, "beat:41550") == sends.REFUSED and stand.queue.status("beat:41550").reason == "not yet"


@pytest.mark.parametrize("before", ["a heartbeat", "another order's row", "a row of its key on another PoX",
                                    "nothing"])
def test_an_estimate_refused_behind_any_send_but_the_one_it_follows_ends_refused_and_sends_nothing(before):
    stand = Stand()
    other = "0x" + "c7" * 20
    stand.chain.deploy(other, "pox")
    other_pox = stand.w3.eth.contract(address=Web3.to_checksum_address(other), abi=entries("pox", SENT["pox"]))
    if before == "a heartbeat":
        stand.want("beat:41550", stand.beat(), "beat")
    elif before == "another order's row":
        stand.want("row:4102:0", stand.pox.functions.addOutput(4102, b"\x02" * 8, b"\x01" * 65), "row",
                   gas=sends.Table(200_000), after="start:4102")
    elif before == "a row of its key on another PoX":
        stand.want(f"row:{ORDER}:0", other_pox.functions.addOutput(ORDER, b"\x00" * 8, b"\x01" * 65), "row",
                   gas=sends.Table(200_000), after=f"start:{ORDER}")
    stand.step()
    handed = len(stand.chain.handed)
    assert handed == (0 if before == "nothing" else 1)
    stand.chain.contracts[POX.lower()].estimates["addOutput"] = Revert("row signature invalid")
    stand.want(f"row:{ORDER}:1", stand.row(1), "row", gas=sends.Table(200_000), after=f"row:{ORDER}:0")
    stand.step()
    refused = stand.queue.status(f"row:{ORDER}:1")
    assert (refused.state, refused.reason, refused.nonce) == (sends.REFUSED, "row signature invalid", None)
    assert len(stand.chain.handed) == handed


def test_an_estimate_refused_behind_the_row_it_follows_mined_and_not_past_the_lag_takes_the_tables_figure():
    stand = Stand()
    stand.want(f"row:{ORDER}:0", stand.row(0), "row", gas=sends.Table(200_000), after=f"start:{ORDER}")
    stand.step()
    stand.chain.mine()
    stand.step()
    assert state(stand, f"row:{ORDER}:0") == sends.MINED
    stand.chain.contracts[POX.lower()].estimates["addOutput"] = Revert("position not reached")
    stand.want(f"row:{ORDER}:1", stand.row(1), "row", gas=sends.Table(200_000), after=f"row:{ORDER}:0")
    stand.step()
    assert state(stand, f"row:{ORDER}:1") == sends.OUT and handed_gas(stand, f"row:{ORDER}:1") == 200_000
    # Row 0 past the lag leaves the queue; row 1, mined a block later, stands.
    for _ in range(RPC_REPLICA_LAG_BLOCKS):
        stand.chain.mine()
    stand.step()
    stand.step()
    assert stand.queue.status(f"row:{ORDER}:0") is None and state(stand, f"row:{ORDER}:1") == sends.MINED
    stand.want(f"row:{ORDER}:2", stand.row(2), "row", gas=sends.Table(200_000), after=f"row:{ORDER}:1")
    stand.step()
    assert state(stand, f"row:{ORDER}:2") == sends.OUT


def test_the_two_bounds_of_an_orders_ended_sends_stand_beside_max_out():
    assert (sends.SENDS_OF_ONE_MAX, sends.ORDER_ENDS_MAX, sends.MAX_OUT) == (3, 8, 8)


def test_a_heartbeat_takes_beat_gas_limit_and_any_other_send_its_estimate_and_a_quarter():
    stand = Stand()
    stand.want("beat:41550", stand.beat(), "beat", gas=lambda e: matching_rules.beat_gas_limit(e, 3, 690_000))
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    assert handed_gas(stand, "beat:41550") == 50_000 + 690_000
    assert handed_gas(stand, "pause:3") == 62_500


# ------------------------------------------------------------- the price

AMOY = network(name="polygon_amoy_pox20", eip1559=True, gas_price=0, gas_price_measure="gwei", max_fee_per_gas=500,
               max_priority_fee_per_gas=32)
GWEI = 10 ** 9


def test_a_base_fee_above_the_ceiling_makes_a_send_wait_and_raises_nothing():
    stand = Stand(AMOY)
    stand.chain.header_fields["all"] = {"baseFeePerGas": hex(425_500 * 10 ** 6)}
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step()
    stand.step()
    assert state(stand, "beat:41550") == sends.WAITING and stand.chain.handed == []
    stand.chain.header_fields["all"] = {"baseFeePerGas": hex(251 * GWEI)}
    stand.chain.mine()
    stand.step()
    assert stand.chain.handed[0]["price"] == 308_100_000_000
    assert sends.network_price(AMOY, 251 * GWEI) == {"type": "0x2", "maxFeePerGas": 308_100_000_000,
                                                     "maxPriorityFeePerGas": 32 * GWEI}
    assert sends.network_price(AMOY, 425_454_545_455)["maxFeePerGas"] == 500 * GWEI
    assert sends.network_price(AMOY, 425_454_545_456) is None
    assert sends.network_price(network(), None) == {"gasPrice": 2_000_000}


def test_an_orders_fee_fields_take_the_place_of_the_networks_price():
    stand = Stand(AMOY)
    stand.chain.header_fields["all"] = {"baseFeePerGas": hex(10 * GWEI)}
    stand.want("row:4101:0", stand.row(0), "row", fees={"type": 2, "maxFeePerGas": 90 * GWEI,
                                                    "maxPriorityFeePerGas": 30 * GWEI})
    stand.step()
    assert stand.chain.handed[0]["price"] == 90 * GWEI


def full(stand, blocks):
    stand.chain.mine(blocks, take=False, gas_used=9_500_000)


def test_a_send_with_a_deadline_starts_at_the_full_block_price():
    stand = Stand()
    full(stand, 3)
    stand.want("row:4101:0", stand.row(0), "row", percent=90)
    stand.want("beat:41550", stand.beat(), "beat", percent=90)
    stand.want("beat:41551", stand.beat(), "beat", percent=90, urgent=True)
    stand.step()
    prices = {k: next(t["price"] for t in stand.chain.handed if t["hash"] == stand.queue.status(k).tx_hash)
              for k in ("row:4101:0", "beat:41550", "beat:41551")}
    assert prices == {"row:4101:0": 16_000_000, "beat:41550": 2_000_000, "beat:41551": 16_000_000}


def test_two_full_blocks_sign_the_send_anew_at_its_nonce_at_twice_its_price_up_to_the_ceiling():
    stand = Stand()
    stand.want("row:4101:0", stand.row(0), "row", percent=90)
    stand.step()
    for _ in range(8):
        full(stand, 1)
        stand.step()
        full(stand, 1)
        stand.step()
    prices = [t["price"] for t in stand.chain.handed if t["nonce"] == 0]
    assert sorted(set(prices)) == [2_000_000 * 2 ** n for n in range(7)]
    assert max(prices) == 128_000_000 == 64 * 2_000_000
    # Whichever of its bytes is mined ends it: here the first.
    first = next(t for t in stand.chain.handed if t["price"] == 2_000_000)
    stand.chain.pool.clear()
    stand.chain.pool[(first["from"], 0)] = first
    stand.chain.mine()
    stand.step()
    mined = stand.queue.status("row:4101:0")
    assert mined.state == sends.MINED and mined.receipt["transactionHash"].hex().endswith(first["hash"][2:])
    assert stand.nonces() == [0]


def test_a_ceiling_of_0_raises_no_send():
    stand = Stand(network(max_fee_per_gas=0))
    full(stand, 3)
    stand.want("row:4101:0", stand.row(0), "row", percent=90)
    stand.step()
    for _ in range(4):
        full(stand, 2)
        stand.step()
    assert {t["price"] for t in stand.chain.handed} == {2_000_000}
    assert len(stand.queue.sends["row:4101:0"].versions) == 1


def test_a_ceiling_of_0_bounds_no_price_on_an_eip1559_network():
    stand = Stand(network(eip1559=True, gas_price=0, max_fee_per_gas=0, max_priority_fee_per_gas=2 * GWEI))
    stand.chain.header_fields["all"] = {"baseFeePerGas": hex(10 * GWEI)}
    stand.want("beat:41550", stand.beat(), "beat")
    stand.step()
    assert [(t["price"], t["priority"]) for t in stand.chain.handed] == [(13 * GWEI, 2 * GWEI)]


# ------------------------------------------------------ an own send seen

def test_a_read_of_what_an_own_send_changed_stands_at_or_past_its_block():
    stand = Stand()
    stand.want("row:4101:0", stand.row(0), "row")
    stand.step()
    assert stand.queue.last_mined(POX) is None
    stand.chain.mine()
    stand.step()
    block = stand.queue.status("row:4101:0").block
    assert stand.queue.last_mined(POX.upper().replace("0X", "0x")) == block and stand.queue.last_mined(MATCHING) is None
    stand.chain.answer(POX, "bondOf", lambda args, at: {"amount": 10 ** 18 if at >= block else 0, "unbonding": 0,
                                                      "withdrawableAt": 0})
    client = pox_client.PoxClient(stand.w3, POX, {"matching": MATCHING, "broker": "0x" + "00" * 20},
                                  {"pox": entries("pox", ("bondOf",)), "matching": [], "broker": []})
    # A replica behind the block answers "not yet", never the figure before
    # the send.
    stand.chain.lag = 1
    with pytest.raises(pox_client.NotYet):
        client.at_or_past(stand.queue.last_mined(POX))
    with pytest.raises(pox_client.NotYet):
        client.view("bondOf", WALLET, block=block)
    stand.chain.lag = 0
    head = client.at_or_past(stand.queue.last_mined(POX))
    assert head.number >= block and client.view("bondOf", WALLET, block=head.number).amount == 10 ** 18


# ------------------------------------------------------- the order of sends

def out_keys(stand):
    return [k for k, s in stand.queue.sends.items() if s.state == sends.OUT]


def test_of_nine_sends_wanted_eight_go_out_and_the_ninth_when_one_is_mined():
    stand = Stand()
    for p in range(9):
        stand.want(f"row:4101:{p}", stand.row(p), "row")
    stand.step()
    assert len(out_keys(stand)) == sends.MAX_OUT == 8 and state(stand, "row:4101:8") == sends.WAITING
    stand.chain.mine()
    stand.step()
    assert state(stand, "row:4101:8") == sends.OUT and stand.queue.status("row:4101:8").nonce == 8
    stand.chain.mine()
    stand.step()
    assert stand.nonces() == list(range(9))


@pytest.mark.parametrize("block_gas, out", [(10_000_000, 2), (3_000_000, 1)])
def test_rows_of_sixteen_first_records_take_half_a_blocks_gas_limit_and_one_alone_more(block_gas, out):
    stand = Stand()
    stand.chain.header_fields["all"] = {"gasLimit": hex(block_gas)}
    figure = sends.table_figure(gas_table("bloxberg_testnet"), "row", records=[{"expectedVersion": 0}] * 16)
    assert figure == 1_903_742
    for p in range(3):
        stand.want(f"row:4101:{p}", stand.row(p), "row", gas=sends.Table(figure))
    stand.step()
    assert out_keys(stand) == [f"row:4101:{p}" for p in range(out)]
    assert stand.queue.sends["row:4101:0"].gas == figure
    stand.chain.mine()
    stand.step()
    assert len(out_keys(stand)) == min(3 - out, out)


def test_an_urgent_heartbeat_goes_first_then_the_rows_in_order_then_a_heartbeat_then_the_rest():
    stand = Stand()
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.want("beat:41550", stand.beat(), "beat")
    stand.want("row:4101:0", stand.row(0), "row")
    stand.want("row:4101:1", stand.row(1), "row")
    stand.want("beat:41551", stand.beat(), "beat", urgent=True)
    stand.step()
    order = ["beat:41551", "row:4101:0", "row:4101:1", "beat:41550", "pause:3"]
    assert [stand.queue.status(k).nonce for k in order] == [0, 1, 2, 3, 4]


def test_a_heartbeat_waits_behind_the_rows_until_the_last_quarter_of_its_slot():
    stand = Stand()
    for p in range(8):
        stand.want(f"row:4101:{p}", stand.row(p), "row")
    stand.step()
    stand.want("beat:41550", stand.beat(), "beat")
    for p in range(8, 24):
        stand.want(f"row:4101:{p}", stand.row(p), "row")
    stand.chain.mine()
    stand.step()
    assert state(stand, "beat:41550") == sends.WAITING
    assert out_keys(stand) == [f"row:4101:{p}" for p in range(8, 16)]
    # Its tick in the last quarter of the slot marks it urgent: it goes
    # before the rows waiting with it.
    stand.want("beat:41550", stand.beat(), "beat", urgent=True)
    stand.chain.mine()
    stand.step()
    assert stand.queue.status("beat:41550").nonce == 16 and stand.queue.status("row:4101:16").nonce == 17
    assert state(stand, "row:4101:23") == sends.WAITING


# --------------------------------------------------------------- a restart

class Ended(BaseException):
    """The process ended at a step of a pass."""


def restarted(stand, monkeypatch, base):
    """The stand's queue after the process ended: a new process's queue of
    the wallet, taken up from the file under `base` (sends.take_up) before
    any handle, then attached as a handle attaches."""
    made = sends.Sends(8995, WALLET, LOG, stand.clock)
    monkeypatch.setattr(sends, "_queues", {(8995, WALLET.lower()): made})
    (queue,) = sends.take_up(base, [8995], WALLET, LOG)
    assert queue is made is sends.queue_of(8995, WALLET, LOG) and queue.w3 is None
    queue.attach(stand.w3, ACCOUNT, stand.network)
    stand.queue = queue
    return queue


def file_stand(monkeypatch, tmp_path):
    stand = Stand()
    restarted(stand, monkeypatch, tmp_path)
    return stand


@pytest.mark.parametrize("step", ["asked for", "signed and written", "handed", "mined"])
def test_the_process_ended_at_each_step_sends_each_nonce_once(monkeypatch, tmp_path, step):
    stand = file_stand(monkeypatch, tmp_path)
    path = tmp_path / "sends_8995.json"
    stand.want("row:4101:0", stand.row(0), "row")
    if step == "signed and written":
        def ended(send):
            assert stand.queue._keep_file() and send.key in path.read_text()
            raise Ended()
        stand.queue._hand = ended
        with pytest.raises(Ended):
            stand.step()
        assert stand.chain.handed == []
    elif step in ("handed", "mined"):
        stand.step()
        if step == "mined":
            stand.chain.mine()
            stand.step()
            assert state(stand, "row:4101:0") == sends.MINED
    restarted(stand, monkeypatch, tmp_path)
    held = stand.queue.status("row:4101:0")
    assert (held is None) == (step == "asked for")
    # Its caller asks for its key again after the restart: the send the
    # file held answers, and none is made anew.
    again = stand.want("row:4101:0", stand.row(0), "row")
    if held is not None:
        assert again.state == held.state and again.nonce == 0
    stand.step()
    stand.chain.mine()
    stand.step()
    assert state(stand, "row:4101:0") == sends.MINED and stand.nonces() == [0]
    assert len({t["hash"] for t in stand.chain.handed}) == 1
    stand.chain.mine(RPC_REPLICA_LAG_BLOCKS)
    stand.step()
    assert stand.queue.status("row:4101:0") is None
    assert json.loads(path.read_text())["sends"] == []


def test_a_send_taken_up_that_no_caller_asks_for_is_settled_by_its_receipt_or_lost_without_one(monkeypatch,
                                                                                                tmp_path):
    stand = file_stand(monkeypatch, tmp_path)
    stand.want("row:4101:0", stand.row(0), "row")
    stand.want("row:4101:1", stand.row(1), "row")
    stand.step()
    stand.chain.mine()
    mined_hash = stand.queue.status("row:4101:0").tx_hash
    # The bytes of the second are mined from elsewhere at their nonce; the
    # first's are mined as they are.
    lost = stand.queue.status("row:4101:1")
    stand.chain.unmine(next(t["hash"] for t in stand.chain.mined if t["hash"] == lost.tx_hash))
    stand.chain.outside(WALLET)
    restarted(stand, monkeypatch, tmp_path)
    stand.step()
    assert state(stand, "row:4101:0") == sends.MINED and stand.queue.status("row:4101:0").tx_hash == mined_hash
    assert state(stand, "row:4101:1") == sends.OUT
    stand.chain.mine(RPC_REPLICA_LAG_BLOCKS)
    stand.step()
    assert state(stand, "row:4101:1") == sends.LOST
    # The next send takes the nonce after the file's floor and the count.
    stand.want("row:4101:2", stand.row(2), "row")
    stand.step()
    assert stand.queue.status("row:4101:2").nonce == 2


def test_a_file_of_another_wallet_or_that_does_not_read_is_taken_up_as_none(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=LOG.name)
    path = tmp_path / "sends_8995.json"
    path.write_text(json.dumps({"chainId": 8995, "wallet": "0x" + "99" * 20, "floor": 7, "sends": [
        {"key": "row:1:0", "kind": "row", "to": POX, "state": "out", "nonce": 6, "gas": 1, "fields": {},
         "signedHead": 1, "percent": 0, "block": None, "minedHash": None, "versions": [["0x00", "0x01"]]}]}))
    monkeypatch.setattr(sends, "_queues", {})
    (queue,) = sends.take_up(tmp_path, [8995], WALLET, LOG)
    assert queue.sends == {} and queue.floor == 0
    path.write_text("{")
    monkeypatch.setattr(sends, "_queues", {})
    (queue,) = sends.take_up(tmp_path, [8995], WALLET, LOG)
    assert queue.sends == {}
    assert sum("none is taken up" in r.getMessage() for r in caplog.records) == 2


def test_bytes_the_file_does_not_hold_are_not_handed(monkeypatch, tmp_path):
    stand = file_stand(monkeypatch, tmp_path)
    monkeypatch.setattr(sends, "write_beside", lambda path, text: (_ for _ in ()).throw(OSError("disk full")))
    stand.want("row:4101:0", stand.row(0), "row")
    stand.step()
    assert state(stand, "row:4101:0") == sends.OUT and stand.chain.handed == []
    monkeypatch.undo()
    monkeypatch.setattr(sends, "_queues", {})
    stand.clock.t += sends.HAND_AGAIN_SECONDS
    stand.step()
    assert len(stand.chain.handed) == 1 and "row:4101:0" in (tmp_path / "sends_8995.json").read_text()


# ---------------------------------------------- a send priced anew, taken out

def test_a_waiting_send_is_taken_out_and_one_out_or_mined_is_not():
    stand = Stand()
    stand.want(f"row:{ORDER}:0", stand.row(0), "row")
    stand.step()
    stand.want(f"row:{ORDER}:1", stand.row(1), "row")
    assert stand.queue.drop(f"row:{ORDER}:1") is True and stand.queue.status(f"row:{ORDER}:1") is None
    assert stand.queue.drop(f"row:{ORDER}:0") is False and state(stand, f"row:{ORDER}:0") == sends.OUT
    stand.step()
    assert [t["nonce"] for t in stand.chain.handed] == [0]
    assert stand.want(f"row:{ORDER}:1", stand.row(1), "row").state == sends.WAITING
    stand.step()
    assert [t["nonce"] for t in stand.chain.handed] == [0, 1]


def test_a_send_out_priced_anew_is_signed_again_at_its_nonce_at_the_next_pass_where_the_price_is_higher():
    net = network(eip1559=True, max_fee_per_gas=10**12, max_priority_fee_per_gas=3 * 10**9)
    stand = Stand(net)
    stand.chain.header_fields["all"] = {"baseFeePerGas": hex(2 * 10**9)}
    capped = {"type": 2, "maxFeePerGas": 5 * 10**9, "maxPriorityFeePerGas": 10**9}
    stand.want(f"row:{ORDER}:0", stand.row(0), "row", fees=capped)
    stand.step()
    assert [t["price"] for t in stand.chain.handed] == [5 * 10**9]
    assert stand.queue.reprice(f"row:{ORDER}:0", None) is True
    stand.step()
    # The network's price, 5.2 gwei, is not a tenth above the 5 gwei out:
    # the second bytes take 5.5 gwei.
    prices = [t["price"] for t in stand.chain.handed]
    assert int(2 * 10**9 * 1.1) + 3 * 10**9 < 5 * 10**9 * 11 // 10
    assert prices == [5 * 10**9, 5 * 10**9 * 11 // 10]
    assert len({t["nonce"] for t in stand.chain.handed}) == 1
    # A price not above its own signs nothing again; a key not held is not
    # priced.
    assert stand.queue.reprice(f"row:{ORDER}:0", capped) is True
    stand.step()
    assert len({t["hash"] for t in stand.chain.handed}) == 2
    assert stand.queue.reprice(f"row:{ORDER}:9", None) is False
    stand.chain.mine()
    stand.step()
    assert state(stand, f"row:{ORDER}:0") == sends.MINED and stand.queue.reprice(f"row:{ORDER}:0", None) is False


# ------------------------------------------------- a send taken off its nonce

def capped_notice(stand, folder=None, monkeypatch=None):
    """The notice "notice:7" signed at CAPPED under a base fee of 10 gwei and
    handed, no block having taken it; its test answers True (a notice
    stands), what the queue hands on_mined is in `stand.told`. With `folder`
    the queue has its file there."""
    if folder is not None:
        restarted(stand, monkeypatch, folder)
    stand.told = []
    stand.queue.attach(stand.w3, ACCOUNT, stand.network, lambda kind, receipt: stand.told.append(kind))
    call = bound(stand, "broker", BROKER, "notice", 5, 7, 8)
    stand.queue.want("notice:7", call, "notice", lambda block: True, network=stand.network, fees=CAPPED)
    stand.step()
    assert signed(stand, "notice:7") == [(15 * GWEI, GWEI)]
    return call


def transfers(stand):
    """The distinct transfers handed, in their order: each of 0, with no
    calldata and an estimate of 21,000 gas, from the wallet to itself."""
    found = {}
    for t in stand.chain.handed:
        if t["to"] == WALLET:
            assert (t["data"], t["gas"], t["from"]) == ("0x", 21_000, WALLET.lower())
            found.setdefault(t["hash"], t)
    return list(found.values())


def test_a_send_out_that_is_cancelled_gives_its_nonce_to_a_transfer_and_the_sends_behind_it_go():
    stand = rising()
    call = capped_notice(stand)
    for p in range(8):
        stand.want(f"row:{ORDER}:{p}", stand.row(p), "row")
    block(stand, 40 * GWEI, take=True)
    assert stand.queue.cancel("notice:7") is True and state(stand, "notice:7") == sends.OUT
    stand.step()
    transfer, = transfers(stand)
    price = sends.network_price(RISING, 40 * GWEI)
    assert (transfer["nonce"], transfer["price"], transfer["priority"]) == (0, price["maxFeePerGas"],
                                                                             price["maxPriorityFeePerGas"])
    assert signed(stand, "notice:7") == [(15 * GWEI, GWEI)] and len(out_keys(stand)) == sends.MAX_OUT
    block(stand, 40 * GWEI, take=True)
    stand.step()
    ended = stand.queue.status("notice:7")
    assert (ended.state, ended.block, ended.receipt, ended.nonce) == (sends.CANCELLED, stand.chain.head, None, 0)
    assert "notice" not in stand.told and stand.queue.last_mined(BROKER) is None
    assert stand.nonces() == list(range(8)) and state(stand, f"row:{ORDER}:7") == sends.OUT
    # Its key asked again is a new send at the next nonce.
    stand.queue.want("notice:7", call, "notice", lambda block: True, network=stand.network, fees=CAPPED)
    assert state(stand, "notice:7") == sends.WAITING
    block(stand, 10 * GWEI, take=True)
    stand.step()
    block(stand, 10 * GWEI, take=True)
    stand.step()
    assert stand.queue.status("notice:7").nonce == 9 and state(stand, "notice:7") == sends.MINED
    assert "notice" in stand.told and len(transfers(stand)) == 1


def test_the_sends_own_bytes_mined_first_end_it_as_mined():
    stand = rising()
    capped_notice(stand)
    own = next(t for t in stand.chain.handed if t["name"] == "notice")
    stand.queue.cancel("notice:7")
    stand.step()
    assert len(transfers(stand)) == 1
    stand.chain.pool[(own["from"], 0)] = own
    stand.chain.mine()
    stand.step()
    mined = stand.queue.status("notice:7")
    assert mined.state == sends.MINED and mined.receipt["transactionHash"].hex().endswith(own["hash"][2:])
    assert stand.told == ["notice"] and stand.queue.last_mined(BROKER) == mined.block


def test_a_transfer_is_signed_again_behind_the_base_fee_alone_and_no_caller_moves_the_send():
    stand = rising()
    call = capped_notice(stand)
    stand.queue.cancel("notice:7")
    stand.step()
    stand.step()
    assert [t["price"] for t in transfers(stand)] == [15 * GWEI * 11 // 10]
    # Cancelled again, priced anew or asked again, it is left as it is.
    assert stand.queue.cancel("notice:7") is True and stand.queue.cancel("notice:7", behind=True) is True
    assert stand.queue.reprice("notice:7", None) is False
    assert stand.queue.want("notice:7", call, "notice", None, network=stand.network).state == sends.OUT
    stand.step()
    assert len(transfers(stand)) == 1 and stand.queue.sends["notice:7"].fees == CAPPED
    for base in (30 * GWEI, 30 * GWEI, 33 * GWEI, 60 * GWEI):
        block(stand, base)
        stand.step()
    fees = [(t["price"], t["priority"]) for t in transfers(stand)]
    assert len(fees) == 3 and all(stepped_from(after, before) for before, after in zip(fees, fees[1:]))
    assert fees[1][0] == sends.network_price(RISING, 30 * GWEI)["maxFeePerGas"] and signed(stand, "notice:7") == [
        (15 * GWEI, GWEI)]
    assert {t["nonce"] for t in transfers(stand)} == {0}


def test_no_transfer_is_signed_above_the_ceiling_and_the_pass_where_it_is_within_signs():
    stand = rising(network(eip1559=True, gas_price=0, gas_price_measure="gwei", max_fee_per_gas=16,
                           max_priority_fee_per_gas=2))
    capped_notice(stand)
    stand.queue.cancel("notice:7")
    # A tenth above the 15 gwei out is 16.5 gwei.
    stand.step()
    assert transfers(stand) == [] and "stands above the ceiling" in stand.queue.sends["notice:7"].note
    stand.network.max_fee_per_gas = 17
    stand.step()
    assert [t["price"] for t in transfers(stand)] == [16_500_000_000]


def test_a_cancel_that_waits_signs_at_the_first_pass_whose_base_fee_passes_the_bytes_and_none_before_it():
    stand = rising()
    capped_notice(stand)
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    assert stand.queue.cancel("notice:7", behind=True) is True
    # A send at its network's price is the queue's to price.
    assert stand.queue.cancel("pause:3", behind=True) is False
    for _ in range(3):
        block(stand, 13 * GWEI)
        stand.step()
    assert transfers(stand) == []
    block(stand, 14 * GWEI)
    stand.step()
    assert len(transfers(stand)) == 1
    block(stand, 14 * GWEI, take=True)
    stand.step()
    assert state(stand, "notice:7") == sends.CANCELLED and state(stand, "pause:3") == sends.MINED


def test_a_cancel_that_waits_leaves_a_send_mined_meanwhile_as_mined():
    stand = rising()
    capped_notice(stand)
    stand.queue.cancel("notice:7", behind=True)
    stand.step()
    block(stand, 13 * GWEI, take=True)
    stand.step()
    assert state(stand, "notice:7") == sends.MINED and transfers(stand) == [] and stand.told == ["notice"]


def test_on_a_network_that_is_not_eip1559_a_send_is_cancelled_a_tenth_above_its_gas_price():
    stand = Stand()
    stand.chain.replace_step = True
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    assert stand.queue.cancel("pause:3") is False and stand.queue.cancel("pause:9") is False
    stand.step()
    assert stand.queue.cancel("pause:3") is True
    for _ in range(3):
        stand.step()
    assert [t["price"] for t in transfers(stand)] == [2_200_000]
    stand.chain.mine()
    stand.step()
    assert state(stand, "pause:3") == sends.CANCELLED and stand.queue.cancel("pause:3") is False
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    stand.chain.mine()
    stand.step()
    assert state(stand, "pause:3") == sends.MINED and stand.queue.cancel("pause:3") is False


@pytest.mark.parametrize("when", ["its transfer signed and not mined", "its transfer mined and not read",
                                  "a cancel that waits, nothing signed"])
def test_a_process_started_again_goes_on_with_a_cancelled_send_and_ends_it_cancelled_at_its_transfer(
        monkeypatch, tmp_path, when):
    stand = rising()
    capped_notice(stand, tmp_path, monkeypatch)
    waits = when == "a cancel that waits, nothing signed"
    stand.queue.cancel("notice:7", behind=waits)
    stand.step()
    assert len(transfers(stand)) == (0 if waits else 1)
    if when == "its transfer mined and not read":
        block(stand, 10 * GWEI, take=True)
    restarted(stand, monkeypatch, tmp_path)
    stand.told = []
    stand.queue.attach(stand.w3, ACCOUNT, stand.network, lambda kind, receipt: stand.told.append(kind))
    count = len(stand.chain.handed)
    if when != "its transfer mined and not read":
        block(stand, 40 * GWEI)
        stand.step()
        handed = stand.chain.handed[count:]
        assert handed[-1]["to"] == WALLET and handed[-1]["nonce"] == 0
        assert len(transfers(stand)) == (1 if waits else 2)
        block(stand, 40 * GWEI, take=True)
    stand.step()
    assert state(stand, "notice:7") == sends.CANCELLED
    assert stand.told == [] and stand.queue.last_mined(BROKER) is None
    stand.step()
    assert json.loads((tmp_path / "sends_8995.json").read_text())["sends"] == []


def test_a_process_started_again_reads_a_cancelled_send_whose_own_bytes_were_mined_meanwhile_as_mined(
        monkeypatch, tmp_path):
    """Its transfer is signed and handed; a block takes its own bytes while
    no process runs: the send is mined, and its caller is told once."""
    stand = rising()
    capped_notice(stand, tmp_path, monkeypatch)
    own = next(t for t in stand.chain.handed if t["name"] == "notice")
    stand.queue.cancel("notice:7")
    stand.step()
    assert len(transfers(stand)) == 1 and stand.told == []
    stand.chain.pool[(own["from"], 0)] = own
    block(stand, 10 * GWEI, take=True)
    restarted(stand, monkeypatch, tmp_path)
    stand.queue.attach(stand.w3, ACCOUNT, stand.network, lambda kind, receipt: stand.told.append(kind))
    for _ in range(3):
        stand.step()
    mined = stand.queue.status("notice:7")
    assert mined.state == sends.MINED and mined.receipt["transactionHash"].hex().endswith(own["hash"][2:])
    assert stand.told == ["notice"] and stand.queue.last_mined(BROKER) == mined.block
    stand.chain.mine(RPC_REPLICA_LAG_BLOCKS)
    stand.step()
    assert stand.told == ["notice"] and len(transfers(stand)) == 1
    assert json.loads((tmp_path / "sends_8995.json").read_text())["sends"] == []


def test_a_cancelled_send_whose_nonce_the_count_passed_with_no_receipt_is_lost_whatever_its_test_answers():
    stand = rising()
    capped_notice(stand)
    stand.queue.cancel("notice:7")
    stand.step()
    stand.chain.mine()
    stand.chain.receipts.clear()
    stand.step()
    assert state(stand, "notice:7") == sends.OUT
    stand.chain.mine(RPC_REPLICA_LAG_BLOCKS)
    stand.step()
    assert state(stand, "notice:7") == sends.LOST


# ------------------------------------------- a send out behind a base fee that rose

RISING = network(name="polygon_amoy_pox20", eip1559=True, gas_price=0, gas_price_measure="gwei", max_fee_per_gas=500,
                 max_priority_fee_per_gas=2)
PRIORITY = 2 * GWEI
BROKER = "0x" + "c3" * 20


def rising(net=RISING):
    """A Stand on an EIP-1559 network whose blocks take no transaction below
    their base fee (fee_floor) and whose pool takes bytes at a nonce it
    holds only where each fee field stands a tenth above its own
    (replace_step); the base fee 10 gwei in every block `block` does not
    make."""
    stand = Stand(net)
    stand.chain.fee_floor = True
    stand.chain.replace_step = True
    stand.chain.header_fields["all"] = {"baseFeePerGas": hex(10 * GWEI)}
    return stand


def block(stand, base, full=False, take=False):
    """The next block, its base fee `base` wei and, where `full`, its gas
    used 9,500,000 of 10,000,000; where `take` it takes the pool's
    transactions at or above its base fee."""
    fields = {"baseFeePerGas": hex(int(base))}
    if full:
        fields["gasUsed"] = hex(9_500_000)
    stand.chain.header_fields[stand.chain.head + 1] = fields
    stand.chain.mine(take=take)


def signed(stand, key):
    """(maxFeePerGas or gasPrice, maxPriorityFeePerGas) of each version of
    the send `key`, in their order."""
    by_hash = {t["hash"]: t for t in stand.chain.handed}
    return [(by_hash[tx_hash]["price"], by_hash[tx_hash]["priority"]) for _, tx_hash in stand.queue.sends[key].versions]


def stepped_from(after, before):
    """Whether each fee field of `after` stands at least a tenth above
    `before`'s."""
    return all(new * 10 >= old * 11 for new, old in zip(after, before) if old is not None)


def test_a_send_out_behind_a_base_fee_that_rose_is_signed_again_at_its_nonce_and_mined():
    stand = rising()
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    block(stand, 20 * GWEI, take=True)
    assert state(stand, "pause:3") == sends.OUT
    stand.step()
    first, second = signed(stand, "pause:3")
    assert stepped_from(second, first)
    assert second[0] >= sends.network_price(RISING, 20 * GWEI)["maxFeePerGas"]
    block(stand, 20 * GWEI, take=True)
    stand.step()
    assert state(stand, "pause:3") == sends.MINED and stand.nonces() == [0]
    assert len([t for t in stand.chain.mined if t["nonce"] == 0]) == 1


def test_a_base_fee_that_rises_by_less_signs_nothing_again():
    stand = rising()
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    (first,) = signed(stand, "pause:3")
    block(stand, first[0] - PRIORITY)
    stand.step()
    stand.step()
    assert len(signed(stand, "pause:3")) == 1


def test_a_price_above_the_ceiling_signs_nothing_again_and_the_pass_where_it_is_within_signs():
    stand = rising()
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    block(stand, 460 * GWEI)
    assert sends.network_price(RISING, 460 * GWEI) is None
    stand.step()
    assert len(signed(stand, "pause:3")) == 1 and "above the ceiling" in stand.queue.sends["pause:3"].note
    block(stand, 400 * GWEI)
    stand.step()
    assert [price for price, _ in signed(stand, "pause:3")][1] == sends.network_price(RISING, 400 * GWEI)[
        "maxFeePerGas"]


def test_a_base_fee_rising_an_eighth_a_block_signs_once_each_time_it_passes_the_bytes_out_each_a_tenth_above():
    stand = rising()
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    base = 10 * GWEI
    for _ in range(20):
        base = base * 9 // 8
        before = signed(stand, "pause:3")
        block(stand, base)
        stand.step()
        passed = base + PRIORITY > before[-1][0]
        assert len(signed(stand, "pause:3")) == len(before) + (1 if passed else 0)
    fees = signed(stand, "pause:3")
    assert len(fees) > 10 and all(stepped_from(after, before) for before, after in zip(fees, fees[1:]))


def test_a_heartbeat_signed_again_behind_the_base_fee_is_raised_after_two_full_blocks_since_its_own_count():
    """The rule's signing leaves the block _raise counts its full blocks
    from: one full block before it and one after raise the heartbeat."""
    stand = rising()
    stand.want("beat:41550", stand.beat(), "beat", percent=90)
    stand.step()
    block(stand, 10 * GWEI, full=True)
    stand.step()
    assert len(signed(stand, "beat:41550")) == 1
    block(stand, 20 * GWEI)
    stand.step()
    assert len(signed(stand, "beat:41550")) == 2
    block(stand, 20 * GWEI, full=True)
    stand.step()
    fees = signed(stand, "beat:41550")
    assert len(fees) == 3 and fees[2][0] == 2 * fees[1][0]


def test_a_send_that_started_at_the_full_block_price_keeps_at_least_its_priority_fee_when_signed_again():
    stand = rising()
    for _ in range(3):
        block(stand, 10 * GWEI, full=True)
    stand.want("row:4101:0", stand.row(0), "row", percent=90)
    stand.step()
    (first,) = signed(stand, "row:4101:0")
    assert first[1] > PRIORITY
    block(stand, first[0])
    stand.step()
    first, second = signed(stand, "row:4101:0")
    assert second[1] >= first[1] and stepped_from(second, first)


def test_an_orders_capped_send_out_with_the_base_fee_above_its_cap_is_not_signed_again_by_the_queue():
    stand = rising()
    stand.want("row:4101:0", stand.row(0), "row", fees={"type": 2, "maxFeePerGas": 15 * GWEI,
                                                    "maxPriorityFeePerGas": GWEI})
    stand.step()
    for _ in range(3):
        block(stand, 40 * GWEI)
        stand.step()
    assert len(signed(stand, "row:4101:0")) == 1 and state(stand, "row:4101:0") == sends.OUT


def capped_result(stand):
    return stand.pox.functions._addResultToOrderV2(ORDER, "v3:0x00", (0, 0, bytes(32), bytes(32)))


@pytest.mark.parametrize("key, kind, call", [
    (f"result:{ORDER}", "result", capped_result),
    ("notice:7", "notice", lambda stand: bound(stand, "broker", BROKER, "notice", 5, 7, 8)),
], ids=["an order's result", "a notice"])
def test_a_send_with_its_callers_fee_fields_is_signed_at_them_whatever_blocks_are_full_and_moves_by_reprice_alone(
        key, kind, call):
    """Three full blocks before its first signing and two times two after
    it: it is signed once, at its caller's fee fields. A heartbeat beside it
    with none is raised after two full blocks."""
    stand = rising()
    for _ in range(3):
        block(stand, 10 * GWEI, full=True)
    stand.want(key, call(stand), kind, fees=CAPPED, percent=90)
    stand.want("beat:41550", stand.beat(), "beat", percent=90)
    stand.step()
    for _ in range(2):
        block(stand, 10 * GWEI, full=True)
        block(stand, 10 * GWEI, full=True)
        stand.step()
    assert signed(stand, key) == [(15 * GWEI, GWEI)] and state(stand, key) == sends.OUT
    assert [price for price, _ in signed(stand, "beat:41550")] == [13 * GWEI, 26 * GWEI, 52 * GWEI]
    fees = {"type": 2, "maxFeePerGas": 20 * GWEI, "maxPriorityFeePerGas": 2 * GWEI}
    assert stand.queue.reprice(key, fees) is True
    stand.step()
    assert signed(stand, key) == [(15 * GWEI, GWEI), (20 * GWEI, 2 * GWEI)]
    assert len({t["nonce"] for t in stand.chain.handed if t["hash"] in [
        tx_hash for _, tx_hash in stand.queue.sends[key].versions]}) == 1
    block(stand, 10 * GWEI, full=True, take=True)
    stand.step()
    assert state(stand, key) == sends.MINED and len(signed(stand, key)) == 2


def test_a_notice_its_caller_priced_anew_is_signed_again_by_the_rule_with_no_look_of_its_caller_between():
    stand = rising()
    stand.chain.deploy(BROKER, "broker")
    broker = stand.w3.eth.contract(address=Web3.to_checksum_address(BROKER), abi=entries("broker", ("notice",)))
    notice = broker.functions.notice(5, 7, 8)
    stand.want("notice:7", notice, "notice", fees={"type": 2, "maxFeePerGas": 30 * GWEI,
                                                   "maxPriorityFeePerGas": GWEI})
    stand.step()
    block(stand, 40 * GWEI)
    assert stand.queue.reprice("notice:7", None) is True
    stand.step()
    assert len(signed(stand, "notice:7")) == 2
    block(stand, 50 * GWEI)
    stand.step()
    fees = signed(stand, "notice:7")
    assert len(fees) == 3 and fees[2][0] >= sends.network_price(RISING, 50 * GWEI)["maxFeePerGas"]
    assert stepped_from(fees[2], fees[1]) and stepped_from(fees[1], fees[0])


def test_on_a_network_that_is_not_eip1559_no_base_fee_signs_a_send_again():
    stand = Stand()
    stand.chain.header_fields["all"] = {"baseFeePerGas": hex(10 * GWEI)}
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    for _ in range(3):
        block(stand, 10**6 * GWEI)
        stand.step()
    assert len(stand.queue.sends["pause:3"].versions) == 1


def bound(stand, kind, address, name, *args):
    """The call `name` with `args` of the contract at `address` under the
    ABI of `kind`, deployed where it is not."""
    if address.lower() not in stand.chain.contracts:
        stand.chain.deploy(address, kind)
    contract = stand.w3.eth.contract(address=Web3.to_checksum_address(address), abi=entries(kind, (name,)))
    return getattr(contract.functions, name)(*args)


FARM = "0x" + "fa" * 20
# The sends their callers do not ask again while the queue holds them: the
# key, the kind and the call of a heartbeat of a slot that is over, of the
# node's reject of an order and of its join of a farm.
NOT_ASKED_AGAIN = {
    "beat:41550": ("beat", lambda stand: stand.beat()),
    f"reject:{ORDER}": ("reject", lambda stand: bound(stand, "pox", POX, "rejectOrder", ORDER)),
    f"joinFarm:{FARM}": ("joinFarm", lambda stand: bound(stand, "broker", BROKER, "joinFarm",
                                                         Web3.to_checksum_address(FARM), 1_900_000_000,
                                                         b"\x1c" * 65)),
}


@pytest.mark.parametrize("key", list(NOT_ASKED_AGAIN))
def test_a_send_taken_up_and_not_asked_again_is_signed_again_behind_the_base_fee_and_those_behind_it_are_handed(
        monkeypatch, tmp_path, key):
    kind, call = NOT_ASKED_AGAIN[key]
    stand = rising()
    restarted(stand, monkeypatch, tmp_path)
    stand.want(key, call(stand), kind)
    stand.step()
    restarted(stand, monkeypatch, tmp_path)
    block(stand, 40 * GWEI, take=True)
    for p in range(8):
        stand.want(f"row:{ORDER}:{p}", stand.row(p), "row")
    stand.step()
    send = stand.queue.sends[key]
    first, second = [next(t for t in stand.chain.handed if t["hash"] == tx_hash) for _, tx_hash in send.versions]
    assert send.call is None and [second[name] for name in ("name", "to", "data", "nonce")] == [
        first[name] for name in ("name", "to", "data", "nonce")]
    assert second["nonce"] == 0 and stepped_from((second["price"], second["priority"]), (first["price"],
                                                                                        first["priority"]))
    assert len(out_keys(stand)) == sends.MAX_OUT and state(stand, f"row:{ORDER}:7") == sends.WAITING
    block(stand, 40 * GWEI, take=True)
    stand.step()
    assert state(stand, key) == sends.MINED and state(stand, f"row:{ORDER}:7") == sends.OUT
    assert stand.nonces() == list(range(8))


CAPPED = {"type": 2, "maxFeePerGas": 15 * GWEI, "maxPriorityFeePerGas": GWEI}


@pytest.mark.parametrize("key, kind, percent, call", [
    (f"result:{ORDER}", "result", 90, lambda stand: stand.pox.functions._addResultToOrderV2(
        ORDER, "v3:0x00", (0, 0, bytes(32), bytes(32)))),
    ("notice:7", "notice", 0, lambda stand: bound(stand, "broker", BROKER, "notice", 5, 7, 8)),
], ids=["an order's result", "a notice"])
def test_a_capped_send_taken_up_is_priced_by_its_cap_alone_until_its_caller_asks_its_key(monkeypatch, tmp_path, key,
                                                                                       kind, percent, call):
    stand = rising()
    restarted(stand, monkeypatch, tmp_path)
    stand.want(key, call(stand), kind, fees=CAPPED, percent=percent)
    stand.step()
    restarted(stand, monkeypatch, tmp_path)
    for _ in range(3):
        block(stand, 40 * GWEI, full=True)
        stand.step()
    assert signed(stand, key) == [(15 * GWEI, GWEI)] and state(stand, key) == sends.OUT
    # Its caller asks its key at the network's price: it is taken as any.
    stand.want(key, call(stand), kind)
    stand.step()
    assert len(signed(stand, key)) == 2


def test_a_capped_send_taken_up_that_its_caller_prices_anew_is_signed_at_the_networks_price(monkeypatch, tmp_path):
    stand = rising()
    restarted(stand, monkeypatch, tmp_path)
    stand.want("notice:7", bound(stand, "broker", BROKER, "notice", 5, 7, 8), "notice", fees=CAPPED)
    stand.step()
    restarted(stand, monkeypatch, tmp_path)
    block(stand, 40 * GWEI)
    assert stand.queue.reprice("notice:7", None) is True
    stand.step()
    assert len(signed(stand, "notice:7")) == 2
    restarted(stand, monkeypatch, tmp_path)
    block(stand, 80 * GWEI)
    stand.step()
    assert len(signed(stand, "notice:7")) == 3


def test_a_heartbeat_taken_up_is_raised_after_two_full_blocks_with_its_call(monkeypatch, tmp_path):
    stand = file_stand(monkeypatch, tmp_path)
    stand.want("beat:41550", stand.beat(), "beat", percent=90)
    stand.step()
    restarted(stand, monkeypatch, tmp_path)
    full(stand, 2)
    stand.step()
    assert [price for price, _ in signed(stand, "beat:41550")] == [2_000_000, 4_000_000]
    assert {(t["name"], t["data"], t["nonce"]) for t in stand.chain.handed} == {
        ("beat", stand.beat()._encode_transaction_data(), 0)}


def test_a_heartbeat_taken_up_3000_blocks_after_it_was_signed_reads_64_headers_a_pass_and_the_others_are_handed(
        monkeypatch, tmp_path):
    """Two full blocks older than those headers are none of the count; two
    among the newest raise it."""
    stand = file_stand(monkeypatch, tmp_path)
    stand.want("beat:41550", stand.beat(), "beat", percent=90)
    stand.step()
    full(stand, 2)
    stand.chain.mine(3000, take=False)
    restarted(stand, monkeypatch, tmp_path)
    stand.want("row:4101:0", stand.row(0), "row", percent=90)
    stand.chain.requests.clear()
    stand.step()
    headers = [params[0] for method, params in stand.chain.requests if method == "eth_getBlockByNumber"]
    assert len(headers) <= sends.HEADERS_KEPT and len(set(headers)) == len(headers)
    assert stand.queue.status("row:4101:0").state == sends.OUT
    assert [price for price, _ in signed(stand, "beat:41550")] == [2_000_000]
    full(stand, 2)
    stand.step()
    assert [price for price, _ in signed(stand, "beat:41550")] == [2_000_000, 4_000_000]


def test_an_entry_of_the_queues_file_without_calldata_keeps_its_bytes_until_its_key_is_asked(monkeypatch, tmp_path):
    stand = rising()
    restarted(stand, monkeypatch, tmp_path)
    stand.want("pause:3", stand.matching.functions.pause(), "pause", percent=90)
    stand.step()
    path = tmp_path / "sends_8995.json"
    held = json.loads(path.read_text())
    for name in ("data", "fees"):
        del held["sends"][0][name]
    path.write_text(json.dumps(held))
    restarted(stand, monkeypatch, tmp_path)
    for _ in range(3):
        block(stand, 40 * GWEI, full=True)
        stand.step()
    assert len(stand.queue.sends["pause:3"].versions) == 1
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    assert len(stand.queue.sends["pause:3"].versions) == 2


def test_an_entry_of_the_queues_file_without_calldata_priced_anew_is_signed_once_its_key_is_asked(monkeypatch,
                                                                                                  tmp_path):
    stand = rising()
    restarted(stand, monkeypatch, tmp_path)
    stand.want("notice:7", bound(stand, "broker", BROKER, "notice", 5, 7, 8), "notice", fees=CAPPED)
    stand.step()
    path = tmp_path / "sends_8995.json"
    held = json.loads(path.read_text())
    del held["sends"][0]["data"]
    path.write_text(json.dumps(held))
    restarted(stand, monkeypatch, tmp_path)
    block(stand, 40 * GWEI)
    assert stand.queue.reprice("notice:7", None) is True
    signatures = []
    sign = stand.queue._signed
    monkeypatch.setattr(stand.queue, "_signed", lambda transaction: signatures.append(transaction) or sign(transaction))
    for _ in range(2):
        stand.step()
    send = stand.queue.sends["notice:7"]
    assert signatures == [] and len(send.versions) == 1 and "holds no calldata" in send.note
    stand.want("notice:7", bound(stand, "broker", BROKER, "notice", 5, 7, 8), "notice")
    stand.step()
    assert len(signatures) == 1 and len(send.versions) == 2 and state(stand, "notice:7") == sends.OUT


def test_a_pool_that_refuses_the_second_bytes_is_noted_and_they_are_handed_again_and_nothing_more():
    stand = rising()
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    stand.chain.refuse_sends = "replacement transaction underpriced"
    block(stand, 40 * GWEI)
    stand.step()
    send = stand.queue.sends["pause:3"]
    assert len(send.versions) == 2 and send.note.startswith("the pool holds other bytes at nonce 0")
    newest = send.versions[-1][1]
    count = sum(1 for t in stand.chain.handed if t["hash"] == newest)
    stand.step(sends.HAND_AGAIN_SECONDS)
    stand.step()
    assert sum(1 for t in stand.chain.handed if t["hash"] == newest) == count + 1 and len(send.versions) == 2


def test_the_queues_file_holds_each_version_and_a_process_started_again_hands_the_newest(monkeypatch, tmp_path):
    stand = rising()
    restarted(stand, monkeypatch, tmp_path)
    stand.want("pause:3", stand.matching.functions.pause(), "pause")
    stand.step()
    block(stand, 40 * GWEI)
    stand.step()
    versions = [tx_hash for _, tx_hash in stand.queue.sends["pause:3"].versions]
    (held,) = json.loads((tmp_path / "sends_8995.json").read_text())["sends"]
    assert len(versions) == 2 and [tx_hash for _, tx_hash in held["versions"]] == versions
    restarted(stand, monkeypatch, tmp_path)
    count = len(stand.chain.handed)
    stand.step()
    assert [t["hash"] for t in stand.chain.handed[count:]] == [versions[-1]]
