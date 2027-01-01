"""The result's send (order_run.Run._post, _refuted; order_rows.FilePin): the pin of
result.txt asked first and waited for at most 30 s; a start not recorded
sent before the result; _addResultToOrderV2(orderId, stored, the call's
cover) through the wallet's queue behind the start, held by the gas wait
alone, asked again at the next tick, three sends at most where each before
ended refused or reverted, late too, until the PoX holds a result; a refusal
at its estimate or a revert ends nothing until sessionOf, read at least
RPC_REPLICA_LAG_BLOCKS past the last receipt of the order's sends,
contradicts the call. On the chain stand-in (chain_stand_in.Chain) with the
release's reads (pox_client.PoxClient), a real queue (sends.Sends) and the
PoX's estimate and effects as the tests set them: a replica one block
behind, a result reverted twice past the wait's end, an RPC silent for ten
minutes, a wallet funded meanwhile, a reverted send; and with test_order_run_tick's
stand-ins for the pin's wait, and with rows_net's chain for the gas wait."""
import logging
from types import SimpleNamespace

import pytest
from eth_account import Account
from eth_utils import keccak
from web3 import Web3

import order_rows
import order_run
import pox20
import pox_client
import sends
from chain_stand_in import Chain, Revert, abi_of
from constants import RPC_REPLICA_LAG_BLOCKS
from litvm_spec import spec_json
from test_order_run_tick import Containers, Store, TIME0, run_on, vector

ACCOUNT = Account.from_key(keccak(b"the result's node"))
OTHER = "0x" + "0e" * 20
OTHER_HEAD = b"\x11" * 32
PRICING = "0x" + "c4" * 20
NAMED = {"matching": "0x" + "c2" * 20, "broker": "0x" + "00" * 20}
ABIS = {"pox": abi_of("pox"), "matching": abi_of("matching"), "broker": abi_of("broker")}
LOG = logging.getLogger("test-result-send")
ZERO = "0x" + "00" * 32
# A gas table of version 1: gStart 150,000, gStartSession 180,000, gResult
# 400,000, gResultSession 450,000 in its first word (gas-table.json layout).
FIRST = 150_000 | 180_000 << 24 | 400_000 << 48 | 450_000 << 72


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Net:
    """Order 7 of agent-objects.json's vectors on the chain stand-in: its
    PoX (the vectors' address) and the pricing, the order PROCESSING until a
    result is mined, its session the start mined (of the run's task wallet,
    or of `starter` where set) and no row; the PoX's estimate of a result
    refuses where `refuse(args)` answers a reason; the node's queue on the
    chain; and the run of the order, whose bucket holds the vectors' start
    object and plain result."""

    def __init__(self, order_end=None):
        v = spec_json("agent-objects.json")["vectors"]
        self.vectors = v
        self.chain = Chain(chain_id=v["chainId"], head=1000, block_seconds=5, start_time=TIME0 - 5000)
        self.pox = self.chain.deploy(v["pox"], "pox")
        self.pricing = self.chain.deploy(PRICING, "pricing")
        self.w3 = Web3(self.chain)
        self.client = pox_client.PoxClient(self.w3, v["pox"], NAMED, ABIS)
        self.clock = Clock()
        self.network = SimpleNamespace(name="local", eip1559=False, gas_price=1_000_000, gas_price_measure="wei",
                                       max_fee_per_gas=0, max_priority_fee_per_gas=0, rpc_delay=0,
                                       contract_address=v["pox"], chain_id=v["chainId"])
        self.queue = sends.Sends(v["chainId"], ACCOUNT.address, LOG, self.clock)
        self.queue.attach(self.w3, ACCOUNT, self.network)
        self.start_block = self.result_block = None
        self.starter = None
        self.refuse = lambda args: None
        self.answer()
        self.chain.included = self.included
        self.pox.estimates["_addResultToOrderV2"] = self.estimate
        self.store = Store()
        self.store.objects[order_run.START_OBJECT] = vector()["object"].encode()
        plain = v["result"]["plain"]
        self.store.objects[order_run.TRANSACTION_OBJECT] = plain["transactionTxt"].encode()
        self.store.objects[order_run.CALL_OBJECT] = plain["call"].encode()
        chain = order_run.OrderChain(self.client, pox20.bind(self.w3, v["pox"], ABIS["pox"]),
                                     pox20.bind(self.w3, PRICING, abi_of("pricing"), decode_tuples=True), self.network,
                                     7, 3)
        end = self.chain.time_of(1000) + 7200 if order_end is None else order_end
        self.run = order_run.Run(7, "bucket", 0, end, chain, self.store, Containers(),
                                 sends.Sender(self.queue, self.network), lambda t: None, LOG, clock=self.clock)

    def session(self, args, block):
        """sessionOf at `block`: the start mined, of the run's task wallet
        and its start head, or of `starter` and another run's head."""
        start = self.start_block is not None and block >= self.start_block
        wallet = self.starter or self.vectors["taskWallet"]
        head = OTHER_HEAD if self.starter else bytes.fromhex(self.vectors["start"]["startHead"][2:])
        return {"taskWallet": wallet if start else "0x" + "00" * 20, "startedAt": self.chain.time_of(self.start_block)
                if start else 0, "startBlock": self.start_block if start else 0, "status": 1 if start else 0,
                "outputs": 0, "inputs": 0, "lastOutputBlock": 0, "lastInputBlock": 0, "lastOutputAt": 0,
                "admitted": 0, "outputHead": head if start else bytes(32), "inputHead": bytes(32),
                "node": ACCOUNT.address, "requester": OTHER}

    def answer(self):
        pox, chain = self.pox.address, self.chain
        posted = lambda block: self.result_block is not None and block >= self.result_block
        chain.answer(pox, "_getOrder", lambda args, block: {"downer": OTHER, "dproc": ACCOUNT.address, "doRequest": 3,
                                                            "dpRequest": 0, "status": 2 if posted(block) else 1})
        chain.answer(pox, "orderTerminatedAt", 0)
        chain.answer(pox, "sessionOf", self.session)
        chain.answer(pox, "orderTerms", {"pricePerCuHourWei": 0, "gflops": 0, "chainFeeWei": 0, "gasPriceCapWei": 0,
                                         "gasAllocated": 0, "tokenPerPol": 0})
        chain.answer(pox, "getDORequestImages", {"trustedZoneIndex": 0, "secureLockIndex": 0,
                                                 "trustedZoneKey": bytes(32), "session": False, "pinnedNode": OTHER})
        chain.answer(pox, "gasTableCount", 1)
        chain.answer(pox, "gasTableOf", {"first": FIRST, "second": 0, "third": 0})
        chain.answer(pox, "orderResultAt", lambda args, block: {
            "at": chain.time_of(self.result_block) if posted(block) else 0,
            "blockNumber": self.result_block if posted(block) else 0})
        chain.answer(pox, "settlementOutcome", 0)
        params = {e["name"]: 0 for e in next(f for f in abi_of("pricing") if f.get("name") == "params")["outputs"][0][
            "components"]}
        chain.answer(self.pricing.address, "params", dict(params, epochSeconds=3600))

    def estimate(self, args):
        if self.start_block is None or args[2][2] != self.session(None, self.chain.head)["outputHead"]:
            return Revert("result does not cover the outputs")
        why = self.refuse(args)
        return 50_000 if why is None else Revert(why)

    def included(self, transaction):
        if transaction["status"] != 1:
            return
        if transaction["name"] == "start" and self.start_block is None:
            self.start_block = transaction["block"]
        if transaction["name"] == "_addResultToOrderV2" and self.result_block is None:
            self.result_block = transaction["block"]

    def step(self, mine=True):
        """A tick of the run, a pass of the queue, a block where `mine`, 5 s
        of the clock; the run's end, the result's state."""
        end = self.run.tick()
        self.queue.step()
        if mine:
            self.chain.mine()
        self.clock.t += 5
        status = self.queue.status(self.run.result_key)
        return end, None if status is None else status.state

    def until_end(self, steps=400):
        """Steps until the run ends; (end, every state of the result seen)."""
        seen = []
        for _ in range(steps):
            end, state = self.step()
            if state is not None and (not seen or seen[-1] != state):
                seen.append(state)
            if end is not None:
                return end, seen
        return None, seen

    def sent(self, name):
        return [t for t in self.chain.mined if t["name"] == name and t["status"] == 1]


def results_of(net):
    """(stored, cover) of each mined _addResultToOrderV2."""
    contract = net.w3.eth.contract(abi=ABIS["pox"])
    found = []
    for t in net.sent("_addResultToOrderV2"):
        _, args = contract.decode_function_input(t["data"])
        cover = args["cover"]
        found.append((args["result"], tuple(cover.values()) if isinstance(cover, dict) else tuple(cover)))
    return found


def plain_cover(net):
    """The cover of the vectors' plain call."""
    call = next(c for c in net.vectors["result"]["calls"] if c["name"] == "plain")["expected"]
    return (call["outputs"], call["inputs"], bytes.fromhex(call["outputHead"][2:]), bytes.fromhex(call["inputHead"][2:]))


# ------------------------------------------------------------ the post

def test_the_start_goes_first_and_the_result_after_it_with_the_calls_cover():
    net = Net()
    end, seen = net.until_end()
    assert end.kind == order_run.POSTED and net.run.state["posted"] == net.result_block
    assert [t["name"] for t in net.chain.mined if t["status"] == 1] == ["start", "_addResultToOrderV2"]
    assert results_of(net) == [(net.vectors["result"]["plain"]["stored"], plain_cover(net))]
    assert net.run.state["posted_at"] == net.chain.time_of(net.result_block)
    assert net.run.state["closing"] is None


def test_a_replica_one_block_behind_refuses_the_results_estimate_and_it_goes_at_the_tables_figure_behind_the_start():
    """The estimate is answered by a replica one block behind the one that
    answered the start's receipt: it refuses the result, which follows the
    start, mined and within RPC_REPLICA_LAG_BLOCKS of the head: the result
    goes at the gas table's figure (gResult) at once and is mined."""
    net = Net()
    net.refuse = lambda args: "result does not cover the outputs" if net.chain.head - 2 < net.start_block else None
    end, seen = net.until_end()
    assert seen[0] == sends.OUT and seen[-1] == sends.MINED and sends.REFUSED not in seen
    assert end.kind == order_run.POSTED and net.run.state["closing"] is None
    (sent,) = net.sent("_addResultToOrderV2")
    assert sent["gas"] == 400_000 and net.run.state["ends"] == {}


def test_a_result_reverted_twice_while_the_session_holds_the_calls_cover_ends_nothing_and_its_third_send_lands_late():
    """The order of one hour ends; the wait for transaction.call ends 300 s
    before its result deadline meanwhile, the start not yet mined: the result
    taken is sent once the start lands, past the wait's end, reverted twice
    and asked again at the next ticks, its third send mined."""
    net = Net(order_end=0)
    net.run.order_end = net.chain.time_of(1000) + 600 - 3600
    reverted = []

    def outcome(transaction):
        if transaction["name"] == "_addResultToOrderV2" and len(reverted) < 2:
            reverted.append(transaction["hash"])
            return 0
        return 1
    net.chain.outcome = outcome
    for _ in range(200):
        if net.run.wait_end is not None and net.clock.t > net.run.wait_end:
            break
        # Blocks are made and the start is not taken into them.
        assert net.run.tick() is None
        net.queue.step()
        net.chain.mine(take=False)
        net.clock.t += 5
    assert net.clock.t > net.run.wait_end and net.queue.status(net.run.result_key) is None
    assert net.run.state["result"] is not None and net.run.state["closing"] is None
    end, seen = net.until_end()
    assert end.kind == order_run.POSTED and net.run.state["closing"] is None
    assert len(reverted) == 2 and len(net.sent("_addResultToOrderV2")) == 1
    assert net.run.state["ends"] == {net.run.result_key: 2}


def test_an_rpc_silent_for_ten_minutes_ends_nothing():
    net = Net()
    net.step()
    assert len(net.sent("start")) == 1
    net.chain.silent = True
    for _ in range(120):
        assert net.step(mine=False)[0] is None
    net.chain.silent = False
    end, seen = net.until_end()
    assert end.kind == order_run.POSTED and net.run.state["closing"] is None


def test_a_wallet_funded_meanwhile_sends_the_result():
    """The RPC refuses the result's bytes for want of funds for ten minutes:
    they are handed again until it takes them."""
    net = Net()
    while getattr(net.queue.status(net.run.start_key), "state", None) != sends.MINED:
        net.step()
    net.chain.refuse_sends = "Insufficient funds. The account you tried to send transaction from does not have enough funds."
    for _ in range(120):
        end, state = net.step()
        assert end is None and state == sends.OUT
    net.chain.refuse_sends = None
    end, seen = net.until_end()
    assert end.kind == order_run.POSTED and len(net.sent("_addResultToOrderV2")) == 1


def test_a_reverted_result_is_sent_again_at_the_next_tick_and_its_block_is_the_last_receipt():
    net = Net()
    reverted = []

    def outcome(transaction):
        if transaction["name"] == "_addResultToOrderV2" and not reverted:
            reverted.append(transaction)
            return 0
        return 1
    net.chain.outcome = outcome
    end, seen = net.until_end()
    assert sends.REVERTED in seen and end.kind == order_run.POSTED
    reverted = next(t for t in net.chain.mined if t["status"] == 0)
    assert net.run.state["receipt"] >= reverted["block"] and net.run.state["closing"] is None


def test_a_refusal_read_past_the_lag_as_another_task_wallets_start_closes_the_order_with_its_cover():
    """The start the chain records is of another task wallet: the run's own
    start is not sent, the result is refused at its estimate, and once
    sessionOf is read RPC_REPLICA_LAG_BLOCKS past that start's block the
    node closes the order with the session's cover."""
    net = Net()
    net.starter = OTHER
    net.start_block = 1001
    net.chain.mine()
    end, seen = net.until_end()
    assert net.sent("start") == [] and sends.REFUSED in seen
    assert net.run.state["closing"].startswith("v3:Order 7: Task execution failed, its result was refused (result "
                                                "does not cover the outputs) and a start of another task wallet")
    closing, = results_of(net)
    assert closing == (net.run.state["closing"], (0, 0, OTHER_HEAD, bytes(32)))
    closed_at = next(t["block"] for t in net.chain.mined if t["name"] == "_addResultToOrderV2")
    assert closed_at >= 1001 + RPC_REPLICA_LAG_BLOCKS


# ------------------------------------------------------------ the pin and the gas wait

class Pin:
    """The agent's side of the pin of result.txt (order_rows.FilePin): each
    ask recorded with the clock, no attempt of it waiting or running after
    it; recorded where `done`."""

    def __init__(self, clock):
        self.clock = clock
        self.asks = []
        self.done = False

    def pin(self, path, name):
        self.asks.append(self.clock[0])

    def pinning(self, cid):
        return False

    def pinned(self, cid):
        return self.done


def session_result(tmp_path, pin_done_at=None):
    from test_result_objects import result_txt, written
    run, chain, store, sender, clock = run_on(result_path=tmp_path / "result.txt")
    pin = Pin(clock)
    run.pins = pin
    session = spec_json("agent-objects.json")["vectors"]["result"]["session"]
    written(store, session["transactionTxt"], session["call"], result_txt())
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    sender.statuses["start:7"] = sends.Status(sends.MINED, 4, "0xab", 77, None, None)
    asked = None
    for _ in range(100):
        if pin_done_at is not None and clock[0] >= pin_done_at:
            pin.done = True
        run.tick()
        if asked is None and any(key == "result:7" for key, *rest in sender.wanted):
            asked = clock[0]
        clock[0] += 5
    return pin, asked


def test_the_result_waits_for_its_pin_until_it_is_recorded(tmp_path):
    pin, asked = session_result(tmp_path, pin_done_at=10)
    assert pin.asks == [0] and asked == 10


def test_the_result_waits_at_most_30_s_for_its_pin_which_is_asked_again_once_its_attempts_are_over(tmp_path):
    pin, asked = session_result(tmp_path)
    figures = {f["name"]: f.get("seconds") for f in spec_json("session-rows.json")["times"]["figures"]}
    assert asked == order_rows.PIN_WAIT_SECONDS == figures["pinWaitSeconds"]
    assert pin.asks == [0, order_rows.PIN_ATTEMPTS * order_rows.PIN_RETRY_SECONDS]


@pytest.mark.parametrize("session", [False, True], ids=["a plain task", "a session"])
def test_the_gas_wait_holds_the_result_until_the_orders_end_and_a_sessions_until_its_hard_deadline(tmp_path, session):
    """Under a base fee above the order's cap all along, in blocks that take
    no transaction priced below it: no result is asked up to the wait's end,
    and from it on the result goes at the network's price, above the cap, and
    is mined."""
    import rows_net
    from test_capped_order_sends import CAP, NETWORK_PRICE, base_fee, capped
    figures = {f["name"]: f.get("seconds") for f in spec_json("session-rows.json")["times"]["figures"]}
    assert figures["hardDeadline"] == order_run.HARD_DEADLINE_SECONDS
    net = capped(rows_net.Net(tmp_path, session=session))
    base_fee(net, 10)
    until = net.chain.time_of(net.chain.head) + 600
    net.run.order_end = until + (order_run.HARD_DEADLINE_SECONDS if session else 0)
    net.finish(0)
    while net.chain.time_of(net.chain.head) < until:
        assert net.queue.status("result:7") is None and net.chain.handed == []
        assert net.tick(mine=True) is None
    net.tick(mine=True)
    result, = [t for t in net.chain.mined if t["status"] == 1]
    assert (result["name"], result["price"]) == ("_addResultToOrderV2", NETWORK_PRICE) and NETWORK_PRICE > CAP
    assert net.chain.time_of(result["block"]) <= until + 2 * net.chain.block_seconds
