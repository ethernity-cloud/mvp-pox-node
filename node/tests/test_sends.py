"""sends.Sends, the queue of one wallet on one chain, on the chain stand-in
(chain_stand_in.Chain) with a clock of the test's: the nonce is the higher
of the wallet's count and the last one signed plus one, a key waiting or
out is never sent twice, the bytes are handed again every 30 s while the
count has not passed their nonce, a send is settled by its receipt, else by
the count and its test at one block, a read that fails decides nothing, a
mined send stays until the head is RPC_REPLICA_LAG_BLOCKS past it, and the
log holds one line at a send, one at its end and one a minute between."""
import logging
from types import SimpleNamespace

import pytest
from eth_account import Account
from web3 import Web3

import sends
from chain_stand_in import Chain, Revert, abi_of
from constants import RPC_REPLICA_LAG_BLOCKS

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


class Rig:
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


def state(rig, key):
    return rig.queue.status(key).state


# ------------------------------------------------------------ the nonce

def test_a_heartbeat_asked_for_while_three_rows_are_out_takes_the_fourth_nonce():
    rig = Rig()
    rig.chain.outside(WALLET)
    for p in range(3):
        assert rig.want(f"row:{ORDER}:{p}", rig.row(p), "row").state == sends.WAITING
    rig.step()
    assert [rig.queue.status(f"row:{ORDER}:{p}").nonce for p in range(3)] == [1, 2, 3]
    assert rig.want("beat:41550", rig.beat(), "beat").state == sends.WAITING
    rig.step()
    assert rig.queue.status("beat:41550").nonce == 4
    rig.chain.mine()
    rig.step()
    keys = [f"row:{ORDER}:{p}" for p in range(3)] + ["beat:41550"]
    assert [state(rig, k) for k in keys] == [sends.MINED] * 4
    assert rig.nonces() == [0, 1, 2, 3, 4]
    assert len(rig.chain.handed) == 4


def test_a_key_waiting_or_out_is_never_sent_twice():
    rig = Rig()
    first = rig.want("beat:41550", rig.beat(), "beat")
    assert rig.want("beat:41550", rig.beat(), "beat") == first
    rig.step()
    out = rig.want("beat:41550", rig.beat(), "beat")
    assert out.state == sends.OUT and out.nonce == 0
    rig.step()
    rig.chain.mine()
    rig.step()
    assert rig.want("beat:41550", rig.beat(), "beat").state == sends.MINED
    assert len(rig.chain.handed) == 1 and rig.nonces() == [0]


def test_a_row_that_reverts_under_two_behind_it_ends_alone():
    rig = Rig()
    reverted = rig.row(0)._encode_transaction_data()
    rig.chain.outcome = lambda transaction: 0 if transaction["data"] == reverted else 1
    for p in range(3):
        rig.want(f"row:{ORDER}:{p}", rig.row(p), "row")
    rig.step()
    rig.chain.mine()
    rig.step()
    assert [state(rig, f"row:{ORDER}:{p}") for p in range(3)] == [sends.REVERTED, sends.MINED, sends.MINED]
    assert rig.queue.status(f"row:{ORDER}:0").receipt["status"] == 0
    # Its caller asks again: a new send at the next nonce.
    again = rig.want(f"row:{ORDER}:0", rig.row(0), "row")
    assert again.state == sends.WAITING
    rig.chain.outcome = lambda transaction: 1
    rig.step()
    assert rig.queue.status(f"row:{ORDER}:0").nonce == 3
    rig.chain.mine()
    rig.step()
    assert state(rig, f"row:{ORDER}:0") == sends.MINED and rig.nonces() == [0, 1, 2, 3]


def test_a_nonce_taken_from_outside_loses_the_send_and_the_next_takes_the_count():
    rig = Rig()
    rig.want("beat:41550", rig.beat(), "beat")
    rig.step()
    assert rig.queue.status("beat:41550").nonce == 0
    rig.chain.pool.clear()
    rig.chain.outside(WALLET)
    rig.step()
    assert state(rig, "beat:41550") == sends.LOST
    rig.want("beat:41550", rig.beat(), "beat")
    rig.step()
    assert rig.queue.status("beat:41550").nonce == 1
    rig.chain.mine()
    rig.step()
    assert state(rig, "beat:41550") == sends.MINED and rig.nonces() == [0, 1]


def test_the_nonce_stays_above_the_last_one_signed_while_a_replica_answers_an_older_count():
    rig = Rig()
    rig.want("row:4101:0", rig.row(0), "row")
    rig.step()
    rig.chain.mine()
    rig.step()
    rig.chain.lag = 1
    rig.want("row:4101:1", rig.row(1), "row")
    rig.step()
    assert rig.queue.status("row:4101:1").nonce == 1


# --------------------------------------------------- the RPC away, the hands

def away(rig, seconds):
    rig.chain.silent = True
    for _ in range(int(seconds // sends.PASS_SECONDS)):
        rig.step()
    rig.chain.silent = False


@pytest.mark.parametrize("when", ["before the hand", "between hand and receipt", "after the receipt"])
def test_the_rpc_away_for_two_minutes_decides_nothing(when):
    rig = Rig()
    rig.want("beat:41550", rig.beat(), "beat")
    if when == "before the hand":
        away(rig, 120)
        assert rig.chain.handed == [] and state(rig, "beat:41550") == sends.WAITING
    rig.step()
    if when == "between hand and receipt":
        rig.chain.mine()
        away(rig, 120)
        assert state(rig, "beat:41550") == sends.OUT
    rig.chain.mine()
    rig.step()
    assert state(rig, "beat:41550") == sends.MINED
    if when == "after the receipt":
        rig.chain.mine(RPC_REPLICA_LAG_BLOCKS)
        away(rig, 120)
        assert state(rig, "beat:41550") == sends.MINED
        rig.step()
        assert rig.queue.status("beat:41550") is None
    assert rig.nonces() == [0]


def test_the_bytes_are_handed_again_every_30_seconds_while_the_count_is_not_past_their_nonce():
    rig = Rig()
    rig.want("beat:41550", rig.beat(), "beat")
    rig.step(seconds=10)
    rig.chain.pool.clear()
    rig.step(seconds=10)
    rig.step(seconds=10)
    assert len(rig.chain.handed) == 1
    rig.step()
    assert len(rig.chain.handed) == 2 and len({t["hash"] for t in rig.chain.handed}) == 1
    rig.chain.mine()
    rig.step()
    assert state(rig, "beat:41550") == sends.MINED


def test_a_mined_send_stays_until_the_lag_and_one_whose_receipt_is_gone_is_handed_again():
    rig = Rig()
    rig.want("beat:41550", rig.beat(), "beat")
    rig.step()
    rig.chain.mine()
    rig.step()
    mined = rig.queue.status("beat:41550")
    rig.chain.unmine(mined.tx_hash)
    rig.step()
    assert state(rig, "beat:41550") == sends.OUT and len(rig.chain.handed) == 2
    rig.chain.mine()
    rig.step()
    block = rig.queue.status("beat:41550").block
    rig.chain.mine(RPC_REPLICA_LAG_BLOCKS - 1)
    rig.step()
    assert state(rig, "beat:41550") == sends.MINED
    rig.chain.mine()
    rig.step()
    assert rig.queue.status("beat:41550") is None and rig.chain.head == block + RPC_REPLICA_LAG_BLOCKS
    assert rig.nonces() == [0]


def test_a_send_found_by_the_count_and_its_test_is_mined_with_no_receipt():
    rig = Rig()
    rig.want("beat:41550", rig.beat(), "beat")
    rig.step()
    rig.chain.mine()
    rig.chain.receipts.clear()
    rig.step()
    found = rig.queue.status("beat:41550")
    assert found.state == sends.MINED and found.receipt is None and found.block == rig.chain.head


# ------------------------------------------------------------- the estimate

def test_an_estimate_refused_alone_ends_the_send_and_sends_nothing():
    rig = Rig()
    rig.chain.contracts[MATCHING.lower()].estimates["beat"] = Revert("beat counted")
    rig.want("beat:41550", rig.beat(), "beat")
    rig.step()
    refused = rig.queue.status("beat:41550")
    assert (refused.state, refused.reason, refused.nonce) == (sends.REFUSED, "beat counted", None)
    assert rig.chain.handed == []


# ----------------------------------------------------------- two handles

def test_two_handles_of_one_chain_share_one_queue_and_its_nonces():
    first = sends.queue_of(8995, WALLET, LOG)
    assert sends.queue_of(8995, WALLET.lower(), LOG) is first
    assert sends.queue_of(80002, WALLET, LOG) is not first
    rig = Rig()
    unsafe = network(name="bloxberg_testnet_unsafe_pox20")
    other = Web3(rig.chain)
    rig.want("beat:41550", rig.beat(), "beat")
    rig.queue.attach(other, ACCOUNT, unsafe)
    rig.queue.want("beat:41551", rig.beat(), "beat", rig.carried(rig.beat()), network=unsafe)
    rig.step()
    assert [rig.queue.status(k).nonce for k in ("beat:41550", "beat:41551")] == [0, 1]
    rig.chain.mine()
    rig.step()
    assert rig.nonces() == [0, 1]


# ------------------------------------------------------------------ the log

def test_one_line_at_a_send_at_its_end_and_one_a_minute_between(caplog):
    rig = Rig()
    caplog.set_level(logging.INFO, logger=LOG.name)
    rig.want("beat:41550", rig.beat(), "beat")
    for _ in range(90):
        rig.step()
    rig.chain.mine()
    rig.step()
    lines = [r.getMessage() for r in caplog.records if "beat:41550" in r.getMessage()]
    assert "nonce 0" in lines[0] and "mined in block" in lines[-1]
    # Out from 0 s to 180 s: the minute lines at 60 s and 120 s; at 180 s it
    # is mined.
    assert len(lines) == 4 and all("out, transaction" in line for line in lines[1:3])
