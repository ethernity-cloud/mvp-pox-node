"""order_run: the run of an order once its enclaves are up, one tick every
5 s on a clock moved by hand. The start object is read whole within 1,024
bytes and by its grammar (agent-objects.json vectors.start, the refused
among them, and the start's calldata through the PoX's ABI); the start goes
through the wallet's queue, held by the order's gas wait alone, once
whatever the ticks and the objects read after it, asked again while a
refusal at its estimate stands; the order's status, orderTerminatedAt and
sessionOf are read every 60 s; the store's port closed and the RPC away for
two minutes at each step end nothing; a start mined 1,500 s after the
approval is a start; an order CLOSED on the chain (a LIVE verdict) ends the
run within 60 s, nothing sent; the enclave's stored result is taken and
sent, and at the end of the wait with none the node closes the order. The
queue, the chain and the store are stand-ins."""
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

import order_run
import pox_client
import sends
import utils
from litvm_spec import spec_json
from test_order_run import agent

NODE = Path(__file__).resolve().parents[1]
ORDER = 7
WALLET = "0x569b7ab463dfef336b1c2e51beccd2a1f0e1f837"
ZERO = "0x" + "00" * 20
LOGGER = logging.getLogger("order-run-tick")


def vector():
    return spec_json("agent-objects.json")["vectors"]["start"]


def finished(store):
    """The enclave's end in the bucket: transaction.txt and transaction.call
    of agent-objects.json vectors.result.plain (no result.txt)."""
    plain = spec_json("agent-objects.json")["vectors"]["result"]["plain"]
    store.objects[order_run.TRANSACTION_OBJECT] = plain["transactionTxt"].encode()
    store.objects[order_run.CALL_OBJECT] = plain["call"].encode()
    return plain


# The chain's time of the run's clock 0, and the pricing's epochSeconds.
TIME0 = 1_800_000_000
EPOCH = 3600


class Chain:
    """The order's chain as the run reads it: its status, its termination
    (0 for none), its session, the newest block's base fee and the newest
    header, block 1000 and one more every 5 s of the run's clock (`clock`,
    a list the test moves), its time TIME0 and the clock; `away` while the
    RPC gives no answer."""

    def __init__(self, clock=None):
        self.clock = clock or [0.0]
        self.status = order_run.PROCESSING
        self.terminated = 0
        self.session = SimpleNamespace(taskWallet=ZERO, startedAt=0, outputs=0, inputs=0, outputHead=bytes(32),
                                       inputHead=bytes(32))
        self.base = None
        self.cap = 10 ** 9
        self.priority = 0
        self.away = False
        self.reads = []

    def _answer(self):
        if self.away:
            raise pox_client.NoAnswer("the RPC: Connection refused")

    def head(self):
        self._answer()
        return pox_client.Header(1000 + int(self.clock[0]) // 5, TIME0 + int(self.clock[0]))

    def view(self, name, block, *args):
        self._answer()
        self.reads.append(name)
        return {"_getOrder": SimpleNamespace(status=self.status), "orderTerminatedAt": self.terminated,
                "sessionOf": self.session, "settlementOutcome": 5, "orderResultAt": SimpleNamespace(at=0)}[name]

    def base_fee(self):
        self._answer()
        return self.base

    def pricing_params(self):
        self._answer()
        return SimpleNamespace(priorityFeeWei=self.priority, epochSeconds=EPOCH)

    def facts(self, block):
        self._answer()
        return self.cap, False, SimpleNamespace(gStart=150_000, gStartSession=180_000, gResult=400_000,
                                                gResultSession=450_000)

    def fees(self, cap, priority, in_window=False):
        return None

    def start_call(self, wallet, attestation):
        return ("start", ORDER, wallet, attestation)

    def result_call(self, text, cover):
        return ("close", text, cover)

    def transaction(self, text):
        vectors = spec_json("agent-objects.json")["vectors"]
        return utils.result_transaction(text, ORDER, vectors["pox"], vectors["chainId"])


class Sender:
    """The wallet's queue as the run asks it: each want recorded; a key's
    status as the test sets it."""

    def __init__(self):
        self.wanted = []
        self.statuses = {}

    def want(self, key, call, kind, test, fees=None, gas=None, urgent=False, percent=0, after=None):
        self.wanted.append((key, call, kind, gas, percent))
        self.statuses[key] = sends.Status(sends.WAITING, None, None, None, None, None)
        self.test = test
        return self.statuses[key]

    def status(self, key):
        return self.statuses.get(key)

    def drop(self, key):
        """A waiting send taken out of the queue; whether it was."""
        waiting = key in self.statuses and self.statuses[key].state == sends.WAITING
        if waiting:
            del self.statuses[key]
        return waiting

    def cancel(self, key, behind=False):
        """No send of it holds fee fields of its caller's."""
        return False

    def reprice(self, key, fees):
        return False


class Store:
    """The order's bucket: its objects by name, each read recorded in
    `reads`; `down` while its port is closed, `unanswered` the names a read
    of which it gives no answer. An object read into a file `path` is
    written there and its count answered."""

    def __init__(self):
        self.objects = {}
        self.down = False
        self.unanswered = set()
        self.reads = []

    def __call__(self, name, max_bytes, path=None):
        self.reads.append(name)
        if self.down:
            raise ConnectionError("the object store's port is closed")
        if name in self.unanswered:
            raise ConnectionError(f"the object store gave no answer for {name}")
        data = self.objects.get(name)
        if data is None:
            return False, "is not in the bucket"
        if max_bytes is not None and len(data) > max_bytes:
            return False, f"holds {len(data)} bytes, more than {max_bytes}"
        if path is None:
            return True, data
        Path(path).write_bytes(data)
        return True, len(data)


class Containers:
    """The order's containers: the trustedzone runs, refused by no CAS; its
    compose names a CAS; each restart recorded."""

    def __init__(self):
        self.trustedzone_is = order_run.Trustedzone(True, False)
        self.names_cas = True
        self.restarts = []

    def trustedzone(self):
        return self.trustedzone_is

    def restart(self):
        self.restarts.append(True)
        return True


def run_on(order_end=20_000, beats=None, deadline=900, result_path=None, file_max_bytes=104_857_600):
    """(run, chain, store, sender, clock): a Run of ORDER whose start window
    ends at `deadline`, whose order ends `order_end` seconds after the
    chain's time of the clock's 0, whose result.txt is read into
    `result_path` within `file_max_bytes`, and whose clock is a list the test
    moves; its containers are run.containers."""
    clock = [0.0]
    chain, store, sender = Chain(clock), Store(), Sender()
    run = order_run.Run(ORDER, "etny-pynithy-testnet-v3", deadline, TIME0 + order_end, chain, store, Containers(),
                        sender, lambda t: SimpleNamespace(fullBlockPercent=95), LOGGER,
                        heartbeat=None if beats is None else (lambda run: beats.append(clock[0])),
                        clock=lambda: clock[0],
                        result_path=None if result_path is None else str(result_path), file_max_bytes=file_max_bytes)
    return run, chain, store, sender, clock


def ticks(run, clock, seconds):
    """Ticks every 5 s of the clock for `seconds`; the end, or None."""
    end = None
    for _ in range(int(seconds // order_run.TICK_SECONDS)):
        end = run.tick()
        if end is not None:
            return end
        clock[0] += order_run.TICK_SECONDS
    return end


# ------------------------------------------------------------ the object

def test_the_start_object_of_the_vectors_is_read_and_each_refused_one_is_refused_by_its_rule():
    v = vector()
    wallet, attestation, why = order_run.start_object(v["object"].encode(), 7)
    assert len(v["object"].encode()) == v["objectBytes"]
    assert (wallet, attestation, why) == (v["expected"]["taskWallet"], v["expected"]["attestation"], None)
    assert len(v["refused"]) == 7
    for case in v["refused"]:
        assert order_run.start_object(case["object"].encode(), 7)[2] == case["expected"]["why"], case["name"]


def test_the_starts_calldata_is_the_vectors():
    v = vector()
    pox = Web3().eth.contract(abi=json.loads((NODE / "docker" / "pox.abi").read_text()))
    chain = order_run.OrderChain(SimpleNamespace(w3=Web3()), pox, None, None, 7, 3)
    call = chain.start_call(v["expected"]["taskWallet"], v["expected"]["attestation"])
    assert call._encode_transaction_data() == v["calldata"]["data"]
    assert v["calldata"]["data"].startswith(v["calldata"]["selector"])


def test_the_bounds_of_the_objects_are_the_specifications():
    table = {row["object"]: row["agent"] for row in spec_json("agent-objects.json")["bounds"]["table"]}
    assert table["session.wallet.proof"] == order_run.START_BOUND == 1024
    assert table["transaction.call"] == order_run.CALL_BOUND == 256
    assert spec_json("agent-objects.json")["start"]["agentBound"] == order_run.START_BOUND


def test_an_object_above_its_bound_is_one_not_there():
    run, chain, store, sender, clock = run_on()
    store.objects[order_run.START_OBJECT] = vector()["object"].encode() + b"0" * 1024
    ticks(run, clock, 60)
    assert run.state["start"] is None and sender.wanted == []


# ------------------------------------------------------------ the start

def test_the_start_is_asked_once_through_the_queue_whatever_the_ticks_and_a_second_object():
    run, chain, store, sender, clock = run_on()
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    ticks(run, clock, 30)
    other = vector()["object"].replace(WALLET[2:], "11" * 20).encode()
    store.objects[order_run.START_OBJECT] = other
    sender.statuses["start:7"] = sends.Status(sends.OUT, 4, "0xab", None, None, None)
    ticks(run, clock, 60)
    assert [(key, call[2], kind, gas.figure, percent) for key, call, kind, gas, percent in sender.wanted] == [
        ("start:7", WALLET, "start", 150_000, 95)]
    assert run.state["start"] == {"wallet": WALLET, "attestation": vector()["expected"]["attestation"]}


def test_the_starts_test_reads_the_session_of_the_runs_wallet():
    run, chain, store, sender, clock = run_on()
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    run.tick()
    assert sender.test(1000) is False
    chain.session = SimpleNamespace(taskWallet=Web3.to_checksum_address(WALLET), startedAt=99)
    assert sender.test(1000) is True
    chain.away = True
    assert sender.test(1000) is None


def test_a_start_refused_at_its_estimate_is_asked_again_and_ends_nothing():
    run, chain, store, sender, clock = run_on()
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    run.tick()
    sender.statuses["start:7"] = sends.Status(sends.REFUSED, None, None, None, None, "order not live")
    clock[0] += 5
    assert run.tick() is None
    assert [key for key, *rest in sender.wanted] == ["start:7", "start:7"]


def test_a_start_recorded_is_not_asked_again():
    run, chain, store, sender, clock = run_on()
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    chain.session = SimpleNamespace(taskWallet=Web3.to_checksum_address(WALLET), startedAt=99)
    ticks(run, clock, 120)
    assert sender.wanted == []


def test_the_gas_wait_alone_holds_the_start():
    run, chain, store, sender, clock = run_on()
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    chain.base, chain.cap, chain.priority = 2 * 10 ** 9, 10 ** 9, 1
    ticks(run, clock, 60)
    assert sender.wanted == []
    chain.base = 10 ** 8
    ticks(run, clock, 10)
    assert [key for key, *rest in sender.wanted] == ["start:7"]


def test_a_start_mined_1500_s_after_the_approval_is_a_start_and_the_run_goes_on():
    """The start window of 900 s from the approval ends nothing once the
    enclaves are up: the object read at 1,490 s is sent, mined, and the run
    waits for transaction.call."""
    run, chain, store, sender, clock = run_on()
    clock[0] = 1490
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    run.tick()
    sender.statuses["start:7"] = sends.Status(sends.MINED, 4, "0xab", 77, None, None)
    clock[0] = 1500
    chain.session = SimpleNamespace(taskWallet=Web3.to_checksum_address(WALLET), startedAt=1500)
    assert ticks(run, clock, 600) is None
    finished(store)
    assert run.tick() is None and run.state["result"] is not None
    assert [key for key, *rest in sender.wanted] == ["start:7", "result:7"]


# ------------------------------------------------------------ outages

@pytest.mark.parametrize("step", ["before the start object", "after the start is asked", "after the start is mined"])
@pytest.mark.parametrize("outage", ["the store's port closed", "the RPC away"])
def test_an_outage_of_two_minutes_at_each_step_ends_nothing(step, outage):
    run, chain, store, sender, clock = run_on()
    if step != "before the start object":
        store.objects[order_run.START_OBJECT] = vector()["object"].encode()
        run.tick()
        clock[0] += 5
    if step == "after the start is mined":
        sender.statuses["start:7"] = sends.Status(sends.MINED, 4, "0xab", 77, None, None)
    if outage == "the RPC away":
        chain.away = True
    else:
        store.down = True
    assert ticks(run, clock, 120) is None
    chain.away = store.down = False
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    assert ticks(run, clock, 60) is None
    assert [key for key, *rest in sender.wanted] == ["start:7"]
    finished(store)
    assert run.tick() is None and run.state["result"] is not None


# ------------------------------------------------------------ the ends

@pytest.mark.parametrize("status, name", [(order_run.CLOSED, "CLOSED"), (order_run.CANCELED, "CANCELED")])
def test_an_order_others_closed_ends_the_run_within_60_s_and_nothing_is_sent(status, name):
    """A LIVE verdict, an expire, the broker's fail: the order's status read
    at least once a minute."""
    run, chain, store, sender, clock = run_on()
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    sender.statuses["start:7"] = sends.Status(sends.MINED, 4, "0xab", 77, None, None)
    ticks(run, clock, 30)
    chain.status = status
    closed_at = clock[0]
    end = ticks(run, clock, 120)
    assert end == order_run.End(order_run.CLOSED_BY_CHAIN, f"Order 7: the order is {name} on the chain (outcome 5); "
                                                           f"its run ends and nothing is sent")
    assert clock[0] - closed_at <= 60 and sender.wanted == []


def test_the_order_its_termination_and_its_session_are_read_once_a_minute():
    run, chain, store, sender, clock = run_on()
    ticks(run, clock, 300)
    assert chain.reads.count("_getOrder") == 5 and chain.reads.count("orderTerminatedAt") == 5
    assert chain.reads.count("sessionOf") == 5


def test_the_end_of_the_wait_closes_the_order_with_a_start_object_read_or_none():
    """The wait ends 300 s before the result deadline, the order's end plus
    one epoch; the node's own closing is asked then, whether a start object
    was read or not."""
    for start in (False, True):
        run, chain, store, sender, clock = run_on(order_end=100)
        if start:
            store.objects[order_run.START_OBJECT] = vector()["object"].encode()
            sender.statuses["start:7"] = sends.Status(sends.MINED, 4, "0xab", 77, None, None)
        assert ticks(run, clock, 100 + EPOCH - 300) is None and run.state["closing"] is None
        ticks(run, clock, 10)
        assert run.state["closing"] == ("v3:Order 7: Task execution failed, no transaction.call was read by the end "
                                        "of the wait for it, 300 s before the order's result deadline")
        assert [key for key, *rest in sender.wanted][-1] == "close:7"


def test_the_agents_run_sends_the_start_its_enclave_wrote_and_then_its_result(agent, monkeypatch, tmp_path):
    """etny-node's run of test_order_bucket's order: once its enclaves are
    up, the start object the enclave wrote is sent through the wallet's
    queue with the PoX's start call; transaction.call, written once the
    start is asked, has its objects read and its result sent once the start
    is mined."""
    from test_order_bucket import BUCKET, Client, Mined, bucket_node, written_by_the_enclave
    import test_order_run
    attestation = vector()["expected"]["attestation"]
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, start=False,
                                        enclave={order_run.START_OBJECT: f"v1:41:{WALLET}:{attestation[2:]}".encode()})
    abi = json.loads((NODE / "docker" / "pox.abi").read_text())

    class PoxReads(test_order_run.Chain):
        w3 = SimpleNamespace(eth=SimpleNamespace(get_block=lambda tag: {}), to_checksum_address=Web3.to_checksum_address)

        def view(self, name, *args, block):
            if name == "orderTerms":
                return SimpleNamespace(gasPriceCapWei=0)
            if name == "getDORequestImages":
                assert args == (test_order_run.DO_REQUEST,)
                return SimpleNamespace(session=False)
            return super().view(name, *args, block=block)

        def gas_table(self, block):
            return SimpleNamespace(gStart=150_000, gStartSession=180_000, gResult=400_000, gResultSession=450_000)

    reads = PoxReads()
    node._EtnyPoXNode__pox_client = reads
    node._EtnyPoXNode__etny.functions = Web3().eth.contract(abi=abi).functions
    node._EtnyPoXNode__pricing = SimpleNamespace(functions=SimpleNamespace(
        params=lambda: SimpleNamespace(call=lambda: SimpleNamespace(priorityFeeWei=0, epochSeconds=3600))))

    def written(key):
        if key.startswith("start:"):
            client.buckets[BUCKET].update(written_by_the_enclave())

    sender = Mined(reads, on_want=written)
    node._EtnyPoXNode__sender = sender
    test_order_run.run(node)
    assert [(key, kind, gas) for key, second, third, kind, gas in sender.wanted] == [
        ("start:41", "start", 150_000), ("result:41", "result", 400_000)]
    assert sender.wanted[0][1:3] == (Web3.to_checksum_address(WALLET), bytes.fromhex(attestation[2:]))
    assert results == [] and (Path(node.order_folder) / "result.txt").exists()


def test_the_heartbeat_ticks_once_a_minute_through_the_run():
    beats = []
    run, chain, store, sender, clock = run_on(beats=beats)
    ticks(run, clock, 185)
    assert beats == [60, 120, 180]
