"""A keeper's round on the suite's stand-ins: one reservation of the broker
stand-in (broker_net.Broker), the predecessor's data owner and the broker
the PoX names, through its life as two nodes see it, each with its own
wallet, queue and files. The announcer (standing_net.Net's node, whose
standing takes --handover in the run of its order, standing.RunFacts)
announces the predecessor's window to its farm and keeps it in
own_handover.json. In the first round the other node, a member of the farm
(acceptance.Acceptance), accepts it and places the successor on its own
offer at the first pass from the due block (keeper_place.AcceptorPlace),
credited the announcing order's gPlace from the announcer's deposit; its
process is started again with its place out and its queue takes the place
up. In the second the other node holds no acceptance (its FARM_ACCEPT
false) and the assigned broker leaves the placement: its look of the
reservations (keeper_place.ReservationLook) records the placement notice
one grace after the first sight, then places the successor a grace and its
blocks after the notice, the broker logging BrokerMissed and crediting it
the notice's gContest from the assigned broker's held rewards, then gPlace
from the deposit. Either way the node runs the successor (order_run.Run on
rows_net's stand-ins of its rows) and, the predecessor's window passing its
toBlock without its result, fails it (missed_window.MissedWindow),
credited gFail from the deposit. Each send once."""
import logging
from types import SimpleNamespace

import pytest
from eth_account import Account
from eth_utils import keccak

import acceptance
import keeper_place
import matching_node
import order_run
import placement
import pox20
import pox_client
import rows_net
import sends
import standing
import utils
from broker_net import ASSIGNED, NONE, Broker, table_of
from chain_stand_in import abi_of
from standing_net import ABIS, BOND_PER_OFFER, CHAIN_ID, NAMED, NODE, POX, W3, Net
from test_money_commands import QUIET
from test_order_run_tick import Containers, Store

OWNER = "0x" + "b0" * 20
FARM = "0x" + "fa" * 20
READER = NAMED["reader"]
PREDECESSOR, SUCCESSOR = 41, 7
ACCEPTOR = Account.from_key(keccak(b"the acceptor's node"))
ACCEPTOR_OFFER = 300
DEPOSIT = 5 * 10**16
DAY = 86400
LOG = logging.getLogger("test-keeper-round")
CIDS = [utils.unixfs_cid(b"the round's %s" % name) for name in (b"tree", b"compose", b"challenge", b"code", b"input")]
TEMPLATE = (f"v3:{CIDS[0]}:etny-nodenithy-testnet-pox20:{CIDS[1]}:{CIDS[2]}:certificate", f"v3:{CIDS[3]}",
            f"v4:{CIDS[4]}")
# The broker's figures at the stand-in's 5 s a block: a notice of 600 s, a
# window of 40 blocks, a claim of 300 s (60 blocks), the successor due 20
# blocks before fromBlock, a grace of 60 s (12 blocks).
PARAMS = {"handoverNoticeSeconds": 600, "handoverWindowBlocks": 40, "handoverWindowMinBlocks": 10,
          "handoverSeconds": 60, "blockMillis": 5000, "handoverGasDepositWei": DEPOSIT, "handoverPrepSeconds": 100,
          "farmClaimSeconds": 300, "appointeeClaimSeconds": 60, "brokerGraceSeconds": 60,
          "openHandoverSuspensionSeconds": 604_800, "handoverCooldownSeconds": 86_400}
NETWORK = SimpleNamespace(name="local", eip1559=False, gas_price=1_000_000, gas_price_measure="wei", max_fee_per_gas=0,
                          max_priority_fee_per_gas=0, rpc_delay=0, contract_address=POX, chain_id=CHAIN_ID)
CLIENT = pox_client.PoxClient(W3, POX, dict(NAMED, broker=OWNER),
                              dict(ABIS, reader=abi_of("reader"), pricing=abi_of("pricing")))
OFFER = matching_node.Offer(ACCEPTOR_OFFER, True, 0)
TABLE = table_of(rows_net.gas_words("bloxberg_testnet"))
# The blocks of one grace of 60 s at 5 s a block, and the blocks from a
# sight to the first block whose count from it is above one grace
# (missed_window.turn_block).
GRACE_BLOCKS = 12
TURN = 13


@pytest.fixture(autouse=True)
def process(monkeypatch):
    monkeypatch.setattr(acceptance, "_orders", {})
    monkeypatch.setattr(acceptance, "_accepted", {})
    monkeypatch.setattr(acceptance, "_offer_awaited", {})


class Round:
    """The two nodes on one chain and the broker; the other node, where
    `keeper`, accepts no hand-over and looks at the reservations as a
    keeper."""

    def __init__(self, folder, keeper=False):
        (folder / "a").mkdir()
        (folder / "b").mkdir()
        self.folder_b = folder / "b"
        self.keeper = keeper
        self.a = a = Net(folder / "a", bond=BOND_PER_OFFER, sets=QUIET)
        a.deposit = DEPOSIT
        now = a.chain.time_of(a.chain.head)
        self.order_end = now + 3 * DAY
        self.broker = Broker(
            a.chain, OWNER, POX, NAMED["pricing"], {PREDECESSOR: NODE}, PREDECESSOR, None, pox_answers=False,
            results=True, succeeded=True, params=PARAMS, end=now + 30 * DAY, time_of_day=(now + 900) % DAY,
            end_slots={PREDECESSOR: now + 2 * DAY}, order_ends={PREDECESSOR: self.order_end},
            farms={NODE: FARM, ACCEPTOR.address: FARM}, pull=self._pull, offers={ACCEPTOR_OFFER: (ACCEPTOR.address, 250)},
            gflops={PREDECESSOR: 250}, versions={1: TEMPLATE}, table=TABLE,
            commitment=lambda node, b: {"until": 2**40} if node == ACCEPTOR.address.lower() else {},
            placed=lambda offer, node, block: SUCCESSOR, next_order=lambda block: SUCCESSOR, order_terms=True,
            deposit=DEPOSIT)
        self._answers()
        self.sessions = {SUCCESSOR: rows_net.Session(None, SUCCESSOR), PREDECESSOR: rows_net.Session(900, PREDECESSOR)}
        self.facts = standing.RunFacts(PREDECESSOR, SimpleNamespace(reserved=True, owner=OWNER), self.order_end, None)
        self.clock = rows_net.Clock()
        self.run = None
        self.acceptor(take_up=False)

    def _pull(self, node, amount, block):
        s = self.a.state(block)
        if s["broker_allowance"] < amount:
            return "ERC20: insufficient allowance"
        return None if s["tokens"] >= amount else "ERC20: transfer amount exceeds balance"

    def _answers(self):
        chain = self.a.chain
        chain.deploy(READER, "reader")
        chain.answer(READER, "keysOf", {"trustedZoneKey": keccak(text="etny-nodenithy-testnet-pox20"),
                                        "imageKey": b"\x01" * 32})
        chain.answer(READER, "reservedOffer", {"fits": True, "dproc": ACCEPTOR.address, "gflops": 250, "status": 0})
        chain.answer(POX, "orderTerms", {"pricePerCuHourWei": 0, "gflops": 250, "chainFeeWei": 0, "gasPriceCapWei": 0,
                                         "gasAllocated": 0, "tokenPerPol": 0})
        nodes = {PREDECESSOR: NODE, SUCCESSOR: ACCEPTOR.address}
        chain.answer(POX, "_getOrder", lambda a, b: {"downer": OWNER, "dproc": nodes[int(a[0])], "doRequest": 3,
                                                     "dpRequest": ACCEPTOR_OFFER, "status": 1})
        chain.answer(POX, "orderReport", {"reserved": True, "recorded": True, "commits": 0, "newKeys": 0})
        chain.answer(POX, "gasTableCount", 1)
        chain.answer(POX, "gasTableOf", rows_net.gas_words())
        chain.answer(POX, "orderTerminatedAt", 0)
        chain.answer(POX, "sessionOf", lambda a, b: self.sessions[int(a[0])].view(a, b))
        chain.answer(POX, "getDORequestImages", {"trustedZoneIndex": 0, "secureLockIndex": 0,
                                                 "trustedZoneKey": bytes(32), "session": True,
                                                 "pinnedNode": "0x" + "00" * 20})
        outcome = chain.contracts[POX.lower()].answers["settlementOutcome"]
        chain.answer(POX, "settlementOutcome", lambda a, b: 0 if int(a[0]) in nodes else outcome(a, b))
        fields = next(e for e in abi_of("pricing") if e.get("name") == "params")["outputs"][0]["components"]
        chain.answer(NAMED["pricing"], "params", dict({f["name"]: 0 for f in fields}, epochSeconds=3600))

    def acceptor(self, take_up=True):
        """The other node's process: its queue over its file, its acceptance
        (FARM_ACCEPT true but where it is a keeper), its place as an
        acceptor and its look of the reservations over their files."""
        if take_up:
            self.queue._keep_file()
        self.queue = sends.Sends(CHAIN_ID, ACCEPTOR.address, LOG, self.clock)
        self.queue.take_up(str(self.folder_b / "sends.json"))
        self.queue.attach(W3, ACCEPTOR, NETWORK)
        self.sender = sends.Sender(self.queue, NETWORK)
        self.acceptance = acceptance.Acceptance(
            ACCEPTOR.address, CLIENT, self.sender,
            acceptance.AcceptanceFile(self.folder_b / "acceptance.json", POX), LOG, 9000, network="the acceptor's",
            farm_accept=not self.keeper, accept_reserved=True, broker=OWNER, offer=lambda: OFFER,
            content=lambda strings: (placement.HELD, None), clock=self.clock)
        self.place = keeper_place.AcceptorPlace(ACCEPTOR.address, CLIENT, self.sender, self.acceptance,
                                                lambda: OFFER, lambda: self.run is not None, LOG)
        self.look = keeper_place.ReservationLook(
            ACCEPTOR.address, CLIENT, self.sender, keeper_place.KeeperFile(self.folder_b / "keeper.json", POX), LOG,
            OWNER, True, lambda: ACCEPTOR_OFFER, lambda: self.run is not None,
            lambda: self.acceptance.record is not None, lambda metadata1: None,
            lambda strings: (placement.HELD, None), self.clock)

    def run_of(self):
        """The acceptor's run of the successor, as its placement runs an
        order another party placed."""
        chain = order_run.OrderChain(CLIENT, pox20.bind(W3, POX, ABIS["pox"]),
                                     pox20.bind(W3, NAMED["pricing"], abi_of("pricing"), decode_tuples=True), NETWORK,
                                     SUCCESSOR, 3)
        store = Store()
        return order_run.Run(SUCCESSOR, "bucket", 0, self.order_end, chain, store, Containers(), self.sender,
                             lambda t: None, LOG, clock=self.clock,
                             state=order_run.run_state(SUCCESSOR, "bucket", POX),
                             keep=lambda text: utils.write_beside(str(self.folder_b / "run.json"), text),
                             rows=rows_net.Node(store, self.folder_b), windows=True, file_max_bytes=104_857_600)

    def tick(self, take=True):
        """A tick of both nodes: the announcer's standing in its order's run,
        the other node's idle loop (as a keeper its look of the
        reservations, which looks at its sends while its order runs; its
        acceptance's sends and look and its place as an acceptor) or its run
        of the successor, each queue's pass, then a block, 5 s."""
        a = self.a
        a.standing.requests_tick(lambda: (), run=self.facts)
        a.queue.step()
        if self.keeper:
            self.look.tick(lambda: ())
        if self.run is None:
            self.acceptance.tick()
            self.acceptance.look(lambda: ())
            self.place.tick()
            if self.broker.state(a.chain.head)["successor"] == SUCCESSOR and self.acceptance.record is None:
                self.run = self.run_of()
        else:
            self.run.tick()
        self.queue.step()
        a.chain.mine(take=take)
        a.clock.t += 5
        self.clock.t += 5

    def handed(self, name):
        return {t["hash"] for t in self.a.chain.handed if t["name"] == name}

    def mined(self, name):
        return [t for t in self.a.chain.mined if t["name"] == name and t["status"] == 1]

    def credits(self, transaction):
        """The amounts of the KeeperRefunded logs of `transaction`'s
        receipt, in their order."""
        return [args["amountWei"] for name, args in self.broker.logs_of(transaction["hash"])
                if name == "KeeperRefunded"]


def test_a_reservation_announced_accepted_placed_at_its_due_block_and_its_missed_window_failed(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    r = Round(tmp_path)
    standing.write_request(standing.request_path(r.a.folder, standing.HANDOVER), 1_800_000_000)
    restarted = False
    for _ in range(600):
        r.tick()
        status = r.queue.status(f"acceptorPlace:1:{PREDECESSOR}")
        if not restarted and status is not None and status.state == sends.OUT:
            restarted = True
            r.acceptor()
        if r.mined("fail"):
            break
    (announced,) = r.mined("requestHandover")
    (accepted,) = r.mined("acceptHandover")
    (placed,) = r.mined("place")
    (failed,) = r.mined("fail")
    assert restarted
    for name in ("approve", "requestHandover", "acceptHandover", "place", "fail"):
        assert len(r.handed(name)) == 1, name
    window = r.broker.state(announced["block"])["windows"][PREDECESSOR]
    assert announced["block"] < accepted["block"] < placed["block"] < window["fromBlock"]
    due = window["fromBlock"] - 20
    assert placed["block"] == due + 1 and failed["block"] > window["toBlock"] + 24
    assert accepted["from"] == placed["from"] == failed["from"] == ACCEPTOR.address.lower()
    assert announced["from"] == NODE.lower()
    final = r.broker.state(r.a.chain.head)
    assert final["current"] == SUCCESSOR and final["windows"][PREDECESSOR]["switched"]
    assert r.acceptance.record is None
    assert len([m for m in caplog.messages if "is served: order 7 of the reservation is placed" in m]) == 1
    answer = standing.read_answer(standing.request_path(r.a.folder, standing.HANDOVER))
    assert answer["announced"]["appointee"] == "0x" + "00" * 20 and not answer["announced"]["open"]
    factor = r.broker.factor
    assert r.credits(placed) == [int(TABLE.gPlace) * factor] and r.credits(failed) == [int(TABLE.gFail) * factor]
    assert final["windows"][PREDECESSOR]["drawn"] == (int(TABLE.gPlace) + int(TABLE.gFail)) * factor
    (kept,) = r.a.handover_file.records
    assert (kept["order"], kept["fromBlock"], kept["toBlock"], kept["deposit"], kept["announced"]) == (
        PREDECESSOR, window["fromBlock"], window["toBlock"], DEPOSIT, announced["block"])


def test_a_reservation_the_assigned_broker_leaves_is_noticed_then_placed_by_a_node_that_holds_no_acceptance(
        tmp_path, caplog):
    caplog.set_level(logging.INFO)
    r = Round(tmp_path, keeper=True)
    standing.write_request(standing.request_path(r.a.folder, standing.HANDOVER), 1_800_000_000)
    for _ in range(600):
        r.tick()
        if r.mined("fail"):
            break
    (announced,) = r.mined("requestHandover")
    notice, placed = r.mined("place")
    (failed,) = r.mined("fail")
    node = ACCEPTOR.address.lower()
    assert r.mined("acceptHandover") == [] and r.acceptance.record is None
    for name in ("approve", "requestHandover", "fail"):
        assert len(r.handed(name)) == 1, name
    assert len(r.handed("place")) == 2
    assert notice["from"] == placed["from"] == failed["from"] == node
    window = r.broker.state(announced["block"])["windows"][PREDECESSOR]
    due = window["fromBlock"] - 20
    assert r.broker.logs_of(notice["hash"]) == [
        ("OrderNoticed", {"id": 1, "orderId": NONE, "reason": 9, "keeper": node})]
    assert notice["block"] > due + TURN and placed["block"] > notice["block"] + GRACE_BLOCKS
    logs = r.broker.logs_of(placed["hash"])
    assert [name for name, _ in logs] == ["BrokerMissed", "OrderPlaced", "KeeperRefunded", "KeeperRefunded"]
    assert logs[0][1] == {"id": 1, "broker": ASSIGNED, "keeper": node, "misses": 1}
    assert (logs[1][1]["orderId"], logs[1][1]["dproc"]) == (SUCCESSOR, node)
    factor = r.broker.factor
    assert r.credits(placed) == [int(TABLE.gContest) * factor, int(TABLE.gPlace) * factor]
    assert r.credits(failed) == [int(TABLE.gFail) * factor] and failed["block"] > window["toBlock"] + 2 * GRACE_BLOCKS
    final = r.broker.state(r.a.chain.head)
    assert final["current"] == SUCCESSOR and final["windows"][PREDECESSOR]["switched"]
    assert r.look.file.follows == {}
    assert len([m for m in caplog.messages if f"order {SUCCESSOR} is placed on its offer" in m]) == 1
