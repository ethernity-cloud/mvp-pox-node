"""A keeper's round on the suite's stand-ins: one reservation of the broker
stand-in (broker_net.Broker), the predecessor's data owner and the broker
the PoX names, through its life as two nodes see it, each with its own
wallet, queue and files. The announcer (standing_net.Net's node, whose
standing takes --handover in the run of its order, standing.RunFacts)
announces the predecessor's window to its farm; the acceptor, a member of
the farm (acceptance.Acceptance), accepts it, places the successor at its due block on
its own offer (keeper_place.AcceptorPlace), runs it (order_run.Run on
rows_net's stand-ins of its rows) and, the predecessor's window passing its
toBlock without its result, fails it (missed_window.MissedWindow). Each
send once; the acceptor's process is started again with its place out and
its queue takes the place up."""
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
from broker_net import Broker, table_of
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


@pytest.fixture(autouse=True)
def process(monkeypatch):
    monkeypatch.setattr(acceptance, "_orders", {})
    monkeypatch.setattr(acceptance, "_accepted", {})


class Round:
    """The two nodes on one chain and the broker."""

    def __init__(self, folder):
        (folder / "a").mkdir()
        (folder / "b").mkdir()
        self.folder_b = folder / "b"
        self.a = a = Net(folder / "a", bond=BOND_PER_OFFER, sets=QUIET)
        a.deposit = DEPOSIT
        now = a.chain.time_of(a.chain.head)
        self.order_end = now + 3 * DAY
        self.broker = Broker(
            a.chain, OWNER, POX, NAMED["pricing"], {PREDECESSOR: NODE}, PREDECESSOR, None, pox_answers=False,
            results=True, succeeded=True, params=PARAMS, end=now + 30 * DAY, time_of_day=(now + 900) % DAY,
            end_slots={PREDECESSOR: now + 2 * DAY}, order_ends={PREDECESSOR: self.order_end},
            farms={NODE: FARM, ACCEPTOR.address: FARM}, pull=self._pull, offers={ACCEPTOR_OFFER: (ACCEPTOR.address, 250)},
            gflops={PREDECESSOR: 250}, versions={1: TEMPLATE}, table=table_of(rows_net.gas_words("bloxberg_testnet")),
            commitment=lambda node, b: {"until": 2**40} if node == ACCEPTOR.address.lower() else {},
            placed=lambda offer, node, block: SUCCESSOR, next_order=lambda block: SUCCESSOR, order_terms=True)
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
        """The acceptor's process: its queue over its file, its acceptance
        and its place over their files."""
        if take_up:
            self.queue._keep_file()
        self.queue = sends.Sends(CHAIN_ID, ACCEPTOR.address, LOG, self.clock)
        self.queue.take_up(str(self.folder_b / "sends.json"))
        self.queue.attach(W3, ACCEPTOR, NETWORK)
        self.sender = sends.Sender(self.queue, NETWORK)
        self.acceptance = acceptance.Acceptance(
            ACCEPTOR.address, CLIENT, self.sender,
            acceptance.AcceptanceFile(self.folder_b / "acceptance.json", POX), LOG, 9000, network="the acceptor's",
            farm_accept=True, accept_reserved=True, broker=OWNER, offer=lambda: OFFER,
            image=lambda strings: (placement.HELD, None), clock=self.clock)
        self.place = keeper_place.AcceptorPlace(ACCEPTOR.address, CLIENT, self.sender, self.acceptance,
                                                lambda: OFFER, lambda: self.run is not None, LOG)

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
        the acceptor's idle loop (its acceptance's sends and look, its place)
        or its run of the successor, each queue's pass, then a block, 5 s."""
        a = self.a
        a.standing.requests_tick(lambda: (), run=self.facts)
        a.queue.step()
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
