"""The void of the acceptance of the node's own announced hand-over past its
window (own_handover.OwnHandover over own_handover.HandoverFile) on the
chain stand-in, with the wallet's real queue of sends and the reservation
broker stand-in at the order's data owner (broker_net.Broker): the node's
result inside its window, the acceptance standing and none placed. The
order booked by another sender's send: the fail asked once from the first
head above toBlock, nothing of the data owner read before it, mined with
HandoverAcceptanceVoided and HandoverGasSettled, said with the two amounts,
the record taken out; the order not booked and no outcome held: nothing
sent until a send books it; an outcome the PoX holds: the fail, whose own
booking settles the result's share and the rest. The acceptor placed on,
an announcement nobody accepted, another sender's void first and a void the
queue let go: the call refused "not failable" and the record taken out. On
a chain with a base fee the cost held to the deposit less the share; the
sends that revert, three in all; a process started again with the void
out."""
import logging
from types import SimpleNamespace

import pytest

import own_handover
import pox_client
import sends
from broker_net import ASSIGNED, RESERVATION, Broker, table_of
from chain_stand_in import abi_of
from rows_net import gas_words
from standing_net import ABIS, NAMED, NETWORK_PRICE, NODE, POX, W3, Net

OWNER = "0x" + "b0" * 20
READER = NAMED["reader"]
ANNOUNCED = 41
ACCEPTOR = "0x" + "a8" * 20
ACCEPTOR_OFFER = 300
FROM, TO = 1040, 1080
DAY = 86400
DEPOSIT = 5 * 10**16
# The order's result gas constant, its gas price cap and its tokenPerPol:
# the result's share is 6 * 10**15.
RESULT_GAS, CAP, RATE = 1_000_000, 10**10, 6 * 10**17
SHARE = RESULT_GAS * CAP * RATE // 10**18
# The reader's quote of the token weis per 1e18 weis of the gas token.
TOKEN_PER_POL = 10**18
GWEI = 10**9
PARAMS = {"brokerGraceSeconds": 60, "blockMillis": 5000, "handoverPrepSeconds": 100,
          "handoverGasDepositWei": DEPOSIT}
TABLE = table_of(gas_words("bloxberg_testnet"))
KEY = f"handoverVoid:{ANNOUNCED}"
LOG = logging.getLogger("test-own-handover")
CLIENT = pox_client.PoxClient(W3, POX, dict(NAMED, broker=OWNER),
                              dict(ABIS, reader=abi_of("reader"), pricing=abi_of("pricing")))
# An EIP-1559 network whose priority fee is 1 gwei and whose ceiling is
# 2,000 gwei.
EIP1559 = SimpleNamespace(name="local", eip1559=True, gas_price=0, gas_price_measure="wei",
                          max_fee_per_gas=2_000 * GWEI, max_priority_fee_per_gas=GWEI, rpc_delay=0)


def zeros(entries):
    """The answer of the outputs `entries` with every field 0."""
    return {e["name"]: zeros(e["components"]) if e["type"].startswith("tuple") else 0 for e in entries}


class Own:
    """The node's net (standing_net.Net), the broker at OWNER whose current
    order ANNOUNCED of the node has the window FROM to TO announced with the
    result's share reserved and ACCEPTOR its acceptor where `accepted`, the
    record the standing keeps of it and the node's void of its acceptance;
    the broker's pricing has a base fee where `base_fee`."""

    def __init__(self, folder, accepted=True, base_fee=False, network=NETWORK_PRICE):
        self.net = net = Net(folder, network=network)
        net.chain.deploy(READER, "reader")
        outputs = next(e for e in abi_of("reader") if e.get("name") == "quote")["outputs"]
        net.chain.answer(READER, "quote", dict(zeros(outputs), tokenPerPol=TOKEN_PER_POL))
        now = net.chain.time_of(net.chain.head)
        self.broker = broker = Broker(
            net.chain, OWNER, POX, NAMED["pricing"], {ANNOUNCED: NODE}, ANNOUNCED, None, pox_answers=False,
            results=True, order_terms=True, outcomes={}, base_fee=base_fee, params=PARAMS, table=TABLE,
            deposit=DEPOSIT, result_gas={ANNOUNCED: RESULT_GAS}, caps={ANNOUNCED: CAP}, rates={ANNOUNCED: RATE},
            offers={ACCEPTOR_OFFER: (ACCEPTOR, 250)}, gflops={ANNOUNCED: 250}, end=now + 30 * DAY)
        head = net.chain.head
        broker.announce(head, FROM, TO)
        if accepted:
            broker.accept(ACCEPTOR, head)
        net.handover_file.add(own_handover.record_of(
            {"owner": OWNER, "reservation": RESERVATION, "order": ANNOUNCED, "fromBlock": FROM, "toBlock": TO,
             "deposit": DEPOSIT, "share": SHARE, "returnsTo": NODE}, head))
        self.new_own()

    def new_own(self):
        self.own = own_handover.OwnHandover(NODE, CLIENT, self.net.sender, self.net.handover_file, LOG,
                                            self.net.clock)

    def restart(self):
        self.net.restart()
        self.new_own()

    def tick(self, look=True):
        """A pass: the void's sends looked at and its look (where `look`),
        the queue's pass, a block, a minute."""
        if look:
            self.own.tick()
            self.own.look()
        self.net.queue.step()
        self.net.chain.mine()
        self.net.clock.t += 61

    def to_head(self, head, look=True):
        while self.net.chain.head < head:
            self.tick(look)

    def landed(self, block):
        """The node's result lands in `block` and the broker's switch leaves
        the window with its acceptance: another sender's send books it."""
        self.to_head(block)
        self.broker.result(ANNOUNCED, block)
        self.tick()

    def handed(self):
        return list({t["hash"]: t for t in self.net.chain.handed if t["name"] == "fail"}.values())

    def mined(self, status=1):
        return [t for t in self.net.chain.mined if t["name"] == "fail" and t["status"] == status]

    def owner_calls(self):
        """The eth_calls asked of the data owner."""
        return [p for m, p in self.net.chain.requests if m == "eth_call"
                and str(p[0].get("to", "")).lower() == OWNER.lower()]

    @property
    def records(self):
        return self.own.file.records


def said(caplog, text):
    return len([r for r in caplog.records if text in r.getMessage()])


def asked_text(head):
    return (f"The node's fail({RESERVATION}, {ANNOUNCED}, 9), the void of the acceptance of its hand-over of order "
            f"{ANNOUNCED} (reservation {RESERVATION}) past the window's toBlock {TO}, is asked of the queue as {KEY} at "
            f"block {head}: the broker credits it nothing, and it returns the rest of the node's deposit to "
            f"{NODE.lower()}")


def settled_text(block, to_allocation, returned):
    return (f"The node's void of the acceptance of its hand-over of order {ANNOUNCED} (reservation {RESERVATION}) is "
            f"mined in block {block}: the broker settled the deposit, {to_allocation} wei of the token to the "
            f"reservation's allocation and {returned} wei returned to {NODE.lower()}")


ENDED = (f"The broker refuses fail({RESERVATION}, {ANNOUNCED}, 9) past the window's toBlock {TO} ('not failable'): no "
         f"acceptance of the node's hand-over of order {ANNOUNCED} stands to void, and the node sends nothing for its "
         f"deposit")


def test_the_order_booked_by_another_senders_send_the_void_goes_once_past_to_block_and_returns_the_rest(tmp_path,
                                                                                                        caplog):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path)
    o.landed(FROM + 5)
    assert o.broker.book(ANNOUNCED, o.net.chain.head) == []
    window = o.broker.state(o.net.chain.head)["windows"][ANNOUNCED]
    assert window["provisional"] and window["acceptedBy"] == ACCEPTOR and window["drawn"] == SHARE
    o.to_head(TO + 1)
    assert o.handed() == []
    o.tick()
    assert said(caplog, asked_text(TO + 1)) == 1 and o.records[0]["key"] == KEY
    o.to_head(TO + 4)
    (void,) = o.mined()
    assert void["block"] == TO + 2 and void["from"] == NODE.lower()
    assert o.broker.logs_of(void["hash"]) == [
        ("HandoverAcceptanceVoided", {"id": RESERVATION, "orderId": ANNOUNCED, "successorNode": ACCEPTOR}),
        ("HandoverGasSettled", {"id": RESERVATION, "orderId": ANNOUNCED, "dproc": NODE.lower(), "toAllocationWei": 0,
                                "returnedWei": DEPOSIT - SHARE})]
    assert said(caplog, settled_text(TO + 2, 0, DEPOSIT - SHARE)) == 1
    assert o.records == [] and own_handover.HandoverFile(tmp_path / "own_handover.json", POX).records == []
    o.to_head(TO + 20)
    assert len(o.handed()) == 1


def test_the_order_not_booked_and_no_outcome_held_nothing_is_sent_until_another_send_books_it(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path)
    o.landed(FROM + 5)
    o.to_head(TO + 30)
    assert o.handed() == [] and o.records[0]["key"] is None
    assert said(caplog, f"and order {ANNOUNCED} is not booked (the reservation's current order or one of its pending "
                        f"orders) and the PoX holds no outcome of it: nothing is sent") == 1
    o.broker.book(ANNOUNCED, o.net.chain.head)
    head = o.net.chain.head
    o.to_head(head + 4)
    (void,) = o.mined()
    assert said(caplog, asked_text(head)) == 1
    assert ("HandoverGasSettled", {"id": RESERVATION, "orderId": ANNOUNCED, "dproc": NODE.lower(),
                                   "toAllocationWei": 0, "returnedWei": DEPOSIT - SHARE}) in o.broker.logs_of(void["hash"])


def test_an_outcome_the_pox_holds_of_the_order_not_booked_asks_the_void_whose_booking_settles_the_share_and_the_rest(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path)
    o.landed(FROM + 5)
    o.to_head(TO + 5)
    assert o.handed() == []
    o.broker.set_outcome(ANNOUNCED, 1, o.net.chain.head)
    head = o.net.chain.head
    o.to_head(head + 4)
    (void,) = o.mined()
    assert said(caplog, asked_text(head)) == 1
    assert o.broker.logs_of(void["hash"]) == [
        ("HandoverAcceptanceVoided", {"id": RESERVATION, "orderId": ANNOUNCED, "successorNode": ACCEPTOR}),
        ("HandoverGasSettled", {"id": RESERVATION, "orderId": ANNOUNCED, "dproc": NODE.lower(),
                                "toAllocationWei": SHARE, "returnedWei": DEPOSIT - SHARE})]
    assert said(caplog, settled_text(void["block"], SHARE, DEPOSIT - SHARE)) == 1
    assert o.records == []


@pytest.mark.parametrize("case", ["placed on", "nobody accepted"])
def test_the_acceptor_placed_on_and_an_announcement_nobody_accepted_end_the_record_with_nothing_sent(tmp_path, caplog,
                                                                                                     case):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path, accepted=case == "placed on")
    if case == "placed on":
        o.to_head(FROM - 10)
        kind, _ = o.broker.place_by(o.net.chain.head, ACCEPTOR_OFFER, sender=ACCEPTOR)
        assert kind == "order"
    o.landed(FROM + 5)
    o.to_head(TO + 1)
    assert o.records != []
    o.tick()
    assert o.records == [] and said(caplog, ENDED) == 1
    o.to_head(TO + 20)
    assert o.handed() == []


def test_nothing_of_the_data_owner_is_read_at_or_below_to_block_and_the_void_is_asked_at_the_first_head_above(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path)
    o.landed(FROM + 5)
    o.broker.book(ANNOUNCED, o.net.chain.head)
    o.net.chain.requests.clear()
    o.to_head(TO + 1)
    assert o.owner_calls() == [] and o.handed() == []
    o.tick()
    assert o.owner_calls() != [] and said(caplog, asked_text(TO + 1)) == 1


@pytest.mark.parametrize("how", ["at its estimate", "reverted"])
def test_another_senders_void_first_refuses_the_nodes_and_nothing_is_asked_again(tmp_path, caplog, how):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path)
    o.landed(FROM + 5)
    o.broker.book(ANNOUNCED, o.net.chain.head)
    o.to_head(TO + 1)
    o.own.tick()
    o.own.look()
    assert o.net.queue.status(KEY).state == sends.WAITING
    if how == "at its estimate":
        assert o.broker.not_served_by(o.net.chain.head, ANNOUNCED, ASSIGNED) is None
        o.net.queue.step()
        assert o.net.queue.status(KEY).state == sends.REFUSED and o.handed() == []
    else:
        o.net.queue.step()
        assert o.broker.not_served_by(o.net.chain.head + 1, ANNOUNCED, ASSIGNED) is None
        o.net.chain.mine()
        o.net.queue.step()
        assert o.net.queue.status(KEY).state == sends.REVERTED and len(o.mined(status=0)) == 1
    o.net.clock.t += 61
    o.to_head(o.net.chain.head + 3)
    assert o.records == [] and said(caplog, ENDED) == 1
    o.to_head(o.net.chain.head + 20)
    assert len(o.handed()) == (0 if how == "at its estimate" else 1)


def test_a_void_mined_that_no_look_saw_ends_the_record_by_the_next_looks_refusal(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path)
    o.landed(FROM + 5)
    o.broker.book(ANNOUNCED, o.net.chain.head)
    o.to_head(TO + 2)
    assert o.net.queue.status(KEY) is not None
    o.to_head(o.net.chain.head + 12, look=False)
    assert len(o.mined()) == 1 and o.net.queue.status(KEY) is None
    o.tick()
    assert o.records == [] and said(caplog, ENDED) == 1 and said(caplog, "is mined in block") == 0
    o.to_head(o.net.chain.head + 20)
    assert len(o.handed()) == 1


def based(folder, base_fee):
    """An Own on EIP1559 whose blocks carry the base fee `base_fee` gwei."""
    o = Own(folder, base_fee=True, network=EIP1559)
    o.net.chain.header_fields["all"] = {"baseFeePerGas": hex(base_fee * GWEI)}
    return o


def test_on_a_chain_with_a_base_fee_the_void_waits_while_its_cost_is_not_below_the_deposit_less_the_share(tmp_path,
                                                                                                         caplog):
    caplog.set_level(logging.INFO)
    o = based(tmp_path, 1_000)
    o.landed(FROM + 5)
    o.broker.book(ANNOUNCED, o.net.chain.head)
    o.to_head(TO + 20)
    assert o.handed() == []
    price = int(1_000 * GWEI * 1.1) + GWEI
    cost = 62_500 * price * TOKEN_PER_POL // 10**18
    assert cost >= DEPOSIT - SHARE
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == [
        f"The node's void of the acceptance of its hand-over of order {ANNOUNCED} (reservation {RESERVATION}) would "
        f"cost {cost} wei of the token at block {TO + 1} (62500 gas at {price} wei a gas), not below the "
        f"{DEPOSIT - SHARE} wei of the deposit it returns at least: it is not sent while that holds, and "
        f"fail({RESERVATION}, {ANNOUNCED}, 9) from any wallet returns the rest of the deposit to {NODE.lower()}"]
    o.net.chain.header_fields["all"] = {"baseFeePerGas": hex(100 * GWEI)}
    head = o.net.chain.head
    o.to_head(head + 4)
    assert len(o.mined()) == 1 and said(caplog, asked_text(head)) == 1
    assert 62_500 * (int(100 * GWEI * 1.1) + GWEI) * TOKEN_PER_POL // 10**18 < DEPOSIT - SHARE


def test_without_a_base_fee_the_same_figures_ask_the_void_at_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path, base_fee=False, network=EIP1559)
    o.net.chain.header_fields["all"] = {"baseFeePerGas": hex(1_000 * GWEI)}
    o.landed(FROM + 5)
    o.broker.book(ANNOUNCED, o.net.chain.head)
    o.to_head(TO + 2)
    assert said(caplog, asked_text(TO + 1)) == 1
    assert [r for r in caplog.records if r.levelno == logging.WARNING] == []


def test_a_void_that_reverts_is_asked_again_three_sends_in_all(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path)
    outcome = o.net.chain.outcome
    o.net.chain.outcome = lambda t: 0 if t["name"] == "fail" else outcome(t)
    o.landed(FROM + 5)
    o.broker.book(ANNOUNCED, o.net.chain.head)
    o.to_head(TO + 40)
    assert len(o.handed()) == sends.SENDS_OF_ONE_MAX == len(o.mined(status=0))
    assert o.records[0]["reverts"] == sends.SENDS_OF_ONE_MAX
    assert said(caplog, f"The node's void of the acceptance of its hand-over of order {ANNOUNCED} (reservation "
                        f"{RESERVATION}) reverted {sends.SENDS_OF_ONE_MAX} times; it is not sent again") == 1


def test_a_process_started_again_with_the_void_out_hands_it_once_and_reads_its_record_back(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    o = Own(tmp_path)
    o.landed(FROM + 5)
    o.broker.book(ANNOUNCED, o.net.chain.head)
    o.to_head(TO + 1)
    o.own.tick()
    o.own.look()
    o.net.queue.step()
    assert o.net.queue.status(KEY).state == sends.OUT
    o.restart()
    assert o.records[0]["key"] == KEY
    o.to_head(o.net.chain.head + 4)
    assert len(o.handed()) == 1 and len(o.mined()) == 1 and o.records == []
    assert said(caplog, "is mined in block") == 1
