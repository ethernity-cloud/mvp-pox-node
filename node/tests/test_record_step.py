"""record_step.RecordStep on the chain stand-in (chain_stand_in.Chain) with
the wallet's real queue of sends (sends.Sends), the release's PoX reads
(pox_client.PoxClient), the members of the approvals contract
(record_request.Members) and members that answer as
pox-smart-contract-litvm spec/record-request.json says: the main request
replayed whole, its answers and its certificate; the node's cases (the bond
and the cancel mined, the member a judging depth behind: nothing sent, the
same request asked again after 60 s); each refusal's road; a restart
between the first signature and the send, and after the send; two
signatures of one epoch and one of the next; record.json lost with the
version signed; a record the members cancelled; and the cases in which
nothing is asked."""
import json
import logging
import socket
import urllib.parse
from types import SimpleNamespace

import pytest
from eth_abi import decode
from eth_account import Account
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple
from web3 import Web3

import cas_resolver
import node_record
import pox_client
import record_request
import record_step
import sends
from chain_stand_in import Chain, Contract, Revert, abi_of
from constants import CU_REMEASURE_MARGIN_SECONDS
from litvm_spec import module_specs
from test_node_record import ATTESTED_NAMES, GEOGRAPHY, PEER, READINGS, admitted

REQUEST = module_specs("record-request.json")
VECTORS = REQUEST["vectors"]
NETWORK = VECTORS["network"]
CHAIN_ID = NETWORK["chainId"]
POX = NETWORK["pox"]
APPROVALS = NETWORK["approvals"]
REGISTRY = NETWORK["registry"]
STORE = "0x" + "73" * 20
NODE = VECTORS["node"]["address"]
NODE_KEY = keccak(VECTORS["node"]["label"].encode())
ACCOUNT = Account.from_key(NODE_KEY)
MEMBERS = [m["address"] for m in VECTORS["members"]]
MEMBER_KEYS = {m["address"]: keccak(m["label"].encode()) for m in VECTORS["members"]}
# The fourth seat, the validator that signed the records' time statements,
# publishes no address the node can ask.
SEATS = VECTORS["seats"]
MAIN = VECTORS["main"]["body"]
BASE = VECTORS["base"]
HEAD = 2000
BLOCK_SECONDS = 5
LOG = logging.getLogger("test-record-step")
NAMED = {"matching": "0x" + "c2" * 20, "pricing": "0x" + "c4" * 20, "reader": "0x" + "c5" * 20,
         "broker": "0x" + "c3" * 20, "token": "0x" + "c6" * 20, "approvals": APPROVALS}
# One web3 for the module, its provider each test's chain: web3 binds the
# PoX's ABI in seconds.
W3 = Web3(Chain(chain_id=CHAIN_ID))
CLIENT = pox_client.PoxClient(W3, POX, NAMED, {"pox": abi_of("pox"), "matching": abi_of("matching"),
                                               "broker": abi_of("broker")})
SENT = [e for e in abi_of("pox") if e.get("type") == "function" and e["name"] in ("setRecord", "cancelRecord")]
POX_SENDS = W3.eth.contract(address=Web3.to_checksum_address(POX), abi=SENT)
APPROVALS_CONTRACT = W3.eth.contract(address=Web3.to_checksum_address(APPROVALS), abi=abi_of("approvals"))
NETWORK_PRICE = SimpleNamespace(name="local", eip1559=False, gas_price=1_000_000, gas_price_measure="wei",
                                max_fee_per_gas=0, max_priority_fee_per_gas=0, rpc_delay=0)


def host(seat):
    return f"m{SEATS.index(seat)}.example" if seat in SEATS else f"{seat}.example"


def addresses_of(seat):
    """The address the name of `seat` resolves to here."""
    return [f"198.51.100.{11 + SEATS.index(seat)}"] if seat in SEATS else []


class Clock:
    def __init__(self):
        self.t = 10_000.0

    def __call__(self):
        return self.t


class Pox:
    """The PoX of the stand-in: the node's record, bond and offers as its
    mined setRecord and cancelRecord transactions leave them at a block
    over the state it starts from; setRecord and cancelRecord answer an
    eth_call as `set_answer` and `cancel_answer` say (None: taken)."""

    def __init__(self, chain, version=0, admitted=False, reason=0, word=0, expiry=0, digest=b"\x00" * 32,
                 bond=int(BASE["bondWei"]), bond_per_offer=int(BASE["bondPerOfferWei"]), offers=()):
        self.chain = chain
        self.start = dict(version=version, admitted=admitted, reason=reason, word=word, expiresAt=expiry,
                          digest=digest)
        self.bond, self.bond_per_offer, self.offers = bond, bond_per_offer, dict(offers)
        self.set_answer = self.cancel_answer = None
        self.lag = 0
        inputs = {e["name"]: [collapse_if_tuple(i) for i in e["inputs"]] for e in SENT}
        self.inputs = inputs
        chain.answer(POX, "recordOf", lambda args, block: self.record_at(block - self.lag))
        chain.answer(POX, "bondOf", lambda args, block: {"amount": self.bond, "unbonding": 0, "withdrawableAt": 0})
        chain.answer(POX, "endTerms", {"bondPerOffer": self.bond_per_offer, "noticeSeconds": 0, "judgingSeconds": 0,
                                       "unbondSeconds": 0, "graceSeconds": 0})
        chain.answer(POX, "offerOf", lambda args, block: {"node": NODE, "resources": self.offers[args[0]],
                                                          "tipPerCuHourWei": 0, "acceptsReservedOrders": False,
                                                          "status": 0, "templates": 1})
        chain.answer(POX, "setRecord", lambda args, block: self.set_answer or ())
        chain.answer(POX, "cancelRecord", lambda args, block: self.cancel_answer or ())

    def record_at(self, block):
        state = dict(self.start)
        for t in self.chain.mined:
            if str(t["to"]).lower() != POX.lower() or t["block"] > block or t["status"] != 1:
                continue
            args = decode(self.inputs[t["name"]], bytes.fromhex(t["data"][10:]))
            if t["name"] == "setRecord":
                state.update(version=state["version"] + 1, admitted=True, reason=0, word=args[1], expiresAt=args[2],
                             digest=keccak(args[0]))
            else:
                state.update(version=state["version"] + 1, admitted=False, reason=0)
        return dict(state, eventBlock=0, offerIds=list(self.offers))

    def sent(self, name):
        """The transactions of `name` handed to the RPC, each once."""
        found = {}
        for t in self.chain.handed:
            if t["name"] == name:
                found.setdefault(t["hash"], t)
        return list(found.values())


class Members:
    """The members as they answer: each seat's answer of a request's body
    (a callable of the body, or None: it signs the body's digest with its
    key); every request recorded as (seat, body), and its URL. `names` are
    the addresses each name resolves to (resolve, socket.getaddrinfo as the
    test's DNS answers it), a seat known by the address of its name."""

    def __init__(self):
        self.answers = {}
        self.asked = []
        self.urls = []
        self.names = {host(seat): addresses_of(seat) for seat in SEATS}

    def resolve(self, name, port, family=0, kind=0, *rest):
        if name not in self.names:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)) for address in self.names[name]]

    def ask(self, url, text):
        address = urllib.parse.urlsplit(url).hostname
        seat = next(s for s in SEATS if address in self.names.get(host(s), []))
        body = json.loads(text)
        self.asked.append((seat, body))
        self.urls.append(url)
        answer = self.answers.get(seat)
        if answer is not None:
            outcome = answer(body)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return 200, signed(seat, body)


def digest_of(body):
    return node_record.typed_digest(CHAIN_ID, APPROVALS, body["pox"], body["node"], body["version"],
                                    body["setEpoch"], bytes.fromhex(body["record"][2:]), int(body["word"], 16),
                                    body["expiry"])


def signed(seat, body):
    """The member `seat`'s answer 200 over the body's digest."""
    signature = node_record.sign_digest(MEMBER_KEYS[seat], digest_of(body))
    return {"validator": seat, "pox": body["pox"], "node": body["node"], "version": body["version"],
            "setEpoch": body["setEpoch"], "sig": "0x" + signature.hex()}


def refusal(status, refused, **beside):
    return lambda body: (status, dict({"error": f"refused: {refused}", "refused": refused}, **beside))


def silent(body):
    return record_request.NoAnswer("the member did not answer")


class Stand:
    """A chain, its PoX, the approvals contract with its registry and key
    store, the members, the wallet's queue and a RecordStep of the node,
    its record.json under `folder`; `held` what the node holds."""

    def __init__(self, folder, epoch=BASE["setEpoch"], seats=SEATS, queue_file=None, admit_private=False, **pox):
        self.chain = Chain(chain_id=CHAIN_ID, head=HEAD, block_seconds=BLOCK_SECONDS,
                           start_time=BASE["headTime"] - HEAD * BLOCK_SECONDS)
        for address, kind in ((POX, "pox"), (APPROVALS, "approvals")):
            self.chain.deploy(address, kind)
        for address, abi in ((REGISTRY, cas_resolver.VALIDATOR_REGISTRY_ABI), (STORE, cas_resolver.CAS_KEY_STORE_ABI)):
            self.chain.contracts[address.lower()] = Contract(address, abi)
        self.seats = list(seats)
        self.chain.answer(APPROVALS, "seats", lambda args, block: [Web3.to_checksum_address(s) for s in self.seats])
        self.chain.answer(APPROVALS, "registry", REGISTRY)
        self.epoch = epoch
        self.chain.answer(REGISTRY, "setEpoch", lambda args, block: self.epoch)
        self.chain.answer(REGISTRY, "keyStore", STORE)
        # What each seat publishes, its entries' bytes.
        self.published = {seat: [] if seat == VECTORS["validator"] else [f"/dns4/{host(seat)}/tcp/19765".encode()]
                          for seat in self.seats}
        self.chain.answer(STORE, "multiaddrsOf", lambda args, block: self.published[args[0].lower()])
        W3.provider = self.chain
        self.pox = Pox(self.chain, **pox)
        self.members = Members()
        self.admit_private = admit_private
        self.clock = Clock()
        self.queue = sends.Sends(CHAIN_ID, ACCOUNT.address, LOG, self.clock)
        if queue_file is not None:
            self.queue.take_up(str(queue_file))
        self.queue.attach(W3, ACCOUNT, NETWORK_PRICE)
        self.file = record_step.RecordFile(folder / "record.json", POX)
        trustedzone, bench = admitted()
        self.holding = record_step.Held(ATTESTED_NAMES, PEER, GEOGRAPHY, READINGS,
                                        ("ecld-nodenithy-amoy", trustedzone), bench)
        self.measured = []
        self.step = self.new_step()

    def measure_again(self, kind, image):
        """As the agent measures again: the proof is dropped until a new
        measurement admits one."""
        self.measured.append((kind, image))
        self.holding = self.holding._replace(**({"bench": None} if kind == "bench" else {"advertised": None}))

    def new_step(self):
        return record_step.RecordStep(NODE, POX_SENDS, CHAIN_ID, APPROVALS, CLIENT,
                                      record_request.Members(W3, APPROVALS_CONTRACT, self.admit_private,
                                                             self.members.resolve),
                                      sends.Sender(self.queue, NETWORK_PRICE), NODE_KEY, self.file,
                                      lambda: self.holding, self.measure_again, LOG, self.clock, self.members.ask)

    def tick(self):
        """A tick and, where it began a round, the round's end and the tick
        that takes its answers; then a pass of the queue, as its thread
        makes one."""
        self.step.tick()
        if self.step.round is not None:
            for thread in self.step.round.threads:
                thread.join(5)
            self.step.tick()
        self.queue.step()

    def later(self, seconds=record_step.ASK_AGAIN_SECONDS):
        self.clock.t += seconds
        self.tick()

    def settle(self):
        """The queue's passes and new blocks until no send is held."""
        for _ in range(20):
            self.queue.step()
            self.chain.mine()
            self.clock.t += sends.PASS_SECONDS
            if not any(s.state in (sends.WAITING, sends.OUT) for s in self.queue.sends.values()):
                break
        for _ in range(sends.RPC_REPLICA_LAG_BLOCKS + 1):
            self.chain.mine()
        self.queue.step()

    def bodies(self):
        return [body for _, body in self.members.asked]


def stored_main(stand, version=1, signatures=None):
    """record.json holding the main request's record, word and expiry at
    `version`."""
    stand.file.write({"pox": POX.lower(), "version": version, "record": bytes.fromhex(MAIN["record"][2:]),
                      "word": int(MAIN["word"], 16), "expiry": MAIN["expiry"], "signatures": signatures or {}})


# --------------------------------------------------------- the main request

def test_the_main_request_is_asked_of_every_seat_and_its_certificate_set(tmp_path):
    stand = Stand(tmp_path)
    stored_main(stand)
    by_seat = {a["validator"]: a for a in VECTORS["answers"]}
    for seat in MEMBERS:
        stand.members.answers[seat] = lambda body, seat=seat: (200, by_seat[seat])
    stand.tick()
    # Each member asked once, with the main request's body as its text.
    assert sorted(seat for seat, _ in stand.members.asked) == sorted(MEMBERS)
    assert all(body == MAIN for body in stand.bodies())
    # The fourth seat publishes no address: three of four signed, T = 3.
    held = stand.file.load()
    assert held["signatures"] == {3: {seat: bytes.fromhex(by_seat[seat]["sig"][2:]) for seat in MEMBERS}}
    (sent,) = stand.pox.sent("setRecord")
    certificate = POX_SENDS.decode_function_input(sent["data"])[1]["signatures"]
    assert "0x" + certificate.hex() == VECTORS["certificate"]["value"]
    stand.settle()
    record = stand.pox.record_at(stand.chain.head)
    assert record["admitted"] and record["version"] == 1 and record["digest"] == keccak(held["record"])
    stand.later(record_step.LOOK_SECONDS)
    assert stand.step.said == f"Record version 1 is in force until {MAIN['expiry']}"
    assert len(stand.pox.sent("setRecord")) == 1


def test_a_certificate_the_poxs_eth_call_refuses_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=LOG.name)
    stand = Stand(tmp_path)
    stand.pox.set_answer = Revert("record not admitted")
    stand.tick()
    assert len(stand.file.load()["signatures"][3]) == 3
    assert stand.chain.handed == [] and stand.queue.sends == {}
    assert stand.step.said == (f"Record version 1: setRecord is refused at block {HEAD} (record not admitted); "
                               f"nothing is sent")
    # Taken at the next look, it is sent.
    stand.pox.set_answer = None
    stand.later(record_step.LOOK_SECONDS)
    assert len(stand.pox.sent("setRecord")) == 1


def test_below_the_threshold_nothing_is_sent_and_the_others_are_asked_again(tmp_path):
    stand = Stand(tmp_path)
    stored_main(stand)
    stand.members.answers[MEMBERS[2]] = silent
    stand.tick()
    assert stand.pox.sent("setRecord") == [] and stand.chain.handed == []
    held = stand.file.load()
    assert set(held["signatures"][3]) == set(MEMBERS[:2])
    # Within 60 s nobody is asked; after them the one that has not signed.
    stand.members.asked.clear()
    stand.later(30)
    assert stand.members.asked == []
    stand.later(30)
    assert [seat for seat, _ in stand.members.asked] == [MEMBERS[2]]


# ------------------------------------------------------------ nodeCases

@pytest.mark.parametrize("case", VECTORS["nodeCases"], ids=lambda case: case["name"])
def test_a_refusal_the_nodes_own_reading_contradicts_sends_nothing_and_asks_the_same_again(tmp_path, case):
    reads = case["nodeReads"]
    stand = Stand(tmp_path, version=reads.get("recordVersion", BASE["recordVersion"]),
                  bond=int(reads.get("bondWei", BASE["bondWei"])))
    body = case["body"]
    stand.file.write({"pox": POX.lower(), "version": body["version"], "record": bytes.fromhex(body["record"][2:]),
                      "word": int(body["word"], 16), "expiry": body["expiry"], "signatures": {}})
    expected = case["expected"]
    for seat in MEMBERS:
        stand.members.answers[seat] = refusal(expected["status"], expected["refused"], **expected.get("beside", {}))
    stand.tick()
    assert [b for b in stand.bodies()] == [body] * 3
    assert stand.chain.handed == [] and stand.queue.sends == {}
    assert case["nodeDoes"] == "its own standing holds: nothing is sent, and the same request is asked again after 60 s"
    stand.members.asked.clear()
    stand.later(59)
    assert stand.members.asked == []
    stand.later(1)
    assert stand.bodies() == [body] * 3 and stand.chain.handed == []


# ----------------------------------------------------- a fresh node's road

def test_a_fresh_node_writes_its_request_before_it_asks_and_sets_its_record(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=LOG.name)
    stand = Stand(tmp_path)
    written = []
    ask = stand.members.ask

    def asking(url, text):
        written.append(stand.file.load())
        return ask(url, text)
    stand.step.ask = asking
    stand.tick()
    request = written[0]
    assert request["version"] == 1 and request["signatures"] == {}
    assert request["record"] == bytes.fromhex(VECTORS["records"]["attested"]["bytes"][2:])
    assert request["expiry"] == VECTORS["latest"]
    assert len(stand.pox.sent("setRecord")) == 1
    stand.settle()
    stand.later(record_step.LOOK_SECONDS)
    assert stand.pox.record_at(stand.chain.head)["admitted"]
    lines = [r.getMessage() for r in caplog.records if r.name == LOG.name]
    assert any(line.startswith("Record version 1: 1889 bytes") for line in lines)
    assert "Record version 1 at set epoch 3: 0 of 3 signatures; asks 4 members" in lines
    assert "Record version 1: setRecord waiting" in lines
    assert f"Record version 1 is in force until {VECTORS['latest']}" in lines


# --------------------------------------------------- the members' addresses

def test_each_member_is_asked_at_the_address_its_name_resolves_to_and_none_at_one_not_public(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=LOG.name)
    stand = Stand(tmp_path)
    stored_main(stand)
    inner = MEMBERS[0]
    stand.members.names[host(inner)] = ["198.51.100.40", "10.0.0.5"]
    stand.tick()
    assert sorted(seat for seat, _ in stand.members.asked) == sorted(MEMBERS[1:])
    assert sorted(stand.members.urls) == sorted(f"http://{addresses_of(seat)[0]}:9081/validator/record"
                                                for seat in MEMBERS[1:])
    lines = [r.getMessage() for r in caplog.records if "gave no answer" in r.getMessage()]
    assert len(lines) == 1 and lines[0].startswith("Record version 1 at set epoch 3: ")
    assert f"{inner} gave no answer ('{host(inner)} is at 10.0.0.5, in 10.0.0.0/8, which is not public')" in lines[0]
    # The setting admits it: asked at its first address.
    (tmp_path / "admitted").mkdir()
    stand = Stand(tmp_path / "admitted", admit_private=True)
    stored_main(stand)
    stand.members.names[host(inner)] = ["10.0.0.5", "198.51.100.40"]
    stand.tick()
    assert sorted(seat for seat, _ in stand.members.asked) == sorted(MEMBERS)
    assert "http://10.0.0.5:9081/validator/record" in stand.members.urls


@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside one of the form"])
def test_a_published_entry_that_is_no_text_is_passed_over_and_the_record_is_signed(tmp_path, caplog, beside):
    caplog.set_level(logging.INFO, logger=LOG.name)
    stand = Stand(tmp_path, seats=MEMBERS)
    stand.published[MEMBERS[0]] = [b"/ip4/\xff"] + stand.published[MEMBERS[0]] * beside
    stand.tick()
    answering = MEMBERS if beside else MEMBERS[1:]
    assert sorted(seat for seat, _ in stand.members.asked) == sorted(answering)
    assert set(stand.file.load()["signatures"][3]) == set(answering)
    (sent,) = stand.pox.sent("setRecord")
    assert any(f"{MEMBERS[0]} gave no answer" in message for message in caplog.messages) is not beside
    stand.settle()
    assert stand.pox.record_at(stand.chain.head)["admitted"] is True


# ------------------------------------------------------------ the epochs

def test_two_signatures_of_one_epoch_and_one_of_the_next_make_no_certificate(tmp_path):
    stand = Stand(tmp_path)
    stored_main(stand)
    stand.members.answers[MEMBERS[2]] = silent
    stand.tick()
    assert set(stand.file.load()["signatures"][3]) == set(MEMBERS[:2])
    # The registry's epoch moves: the members of epoch 3 refuse `epoch`
    # until they read it, the third signs at 4.
    stand.epoch = 4
    for seat in MEMBERS[:2]:
        stand.members.answers[seat] = refusal(409, "epoch", setEpoch=4)
    del stand.members.answers[MEMBERS[2]]
    stand.members.asked.clear()
    stand.later()
    # Every seat that has not signed at epoch 4 is asked, over its digest.
    assert {seat for seat, _ in stand.members.asked} == set(MEMBERS)
    assert all(body["setEpoch"] == 4 for body in stand.bodies())
    assert all(body["sig"] == "0x" + node_record.sign_digest(NODE_KEY, digest_of(body)).hex()
               for body in stand.bodies())
    held = stand.file.load()
    assert set(held["signatures"][3]) == set(MEMBERS[:2]) and set(held["signatures"][4]) == {MEMBERS[2]}
    assert stand.pox.sent("setRecord") == []
    # Signed again at epoch 4: the certificate is of epoch 4 alone.
    for seat in MEMBERS[:2]:
        del stand.members.answers[seat]
    stand.later()
    (sent,) = stand.pox.sent("setRecord")
    certificate = POX_SENDS.decode_function_input(sent["data"])[1]["signatures"]
    held = stand.file.load()
    ordered = sorted(MEMBERS, key=lambda a: int(a, 16))
    assert certificate == b"".join(held["signatures"][4][seat] for seat in ordered)
    assert node_record.recover(digest_of(dict(stand.bodies()[-1], setEpoch=4)), certificate[:65]) == ordered[0]


# --------------------------------------------------------- the refusals

@pytest.mark.parametrize("reason", sorted(record_step.MEASURED_AGAIN))
def test_a_record_refused_for_its_proofs_is_measured_again_while_nobody_signed(tmp_path, reason):
    stand = Stand(tmp_path)
    stand.members.answers[MEMBERS[0]] = refusal(403, "record", reason=reason)
    for seat in MEMBERS[1:]:
        stand.members.answers[seat] = refusal(403, "record", reason=reason)
    stand.tick()
    assert stand.file.load() is None
    assert stand.measured == [("trustedzone", "ecld-nodenithy-amoy")]
    # Its record dropped, the node holds none: nothing is asked.
    assert stand.holding.advertised is None
    stand.members.asked.clear()
    stand.later()
    assert stand.members.asked == [] and stand.chain.handed == []
    assert stand.step.said.startswith("No record is asked for: no trustedzone record is admitted")


@pytest.mark.parametrize("reason, field, lowered", [(13, "gflops", 249), (10, "enclaveGiB", 1), (11, "storageGB", 36),
                                                    (12, "epcUnits", 15)])
def test_a_figure_refused_is_lowered_one_step_while_nobody_signed(tmp_path, reason, field, lowered):
    stand = Stand(tmp_path)
    for seat in MEMBERS:
        stand.members.answers[seat] = refusal(403, "record", reason=reason)
    stand.tick()
    held = stand.file.load()
    assert held["version"] == 1 and node_record.fields_of(held["word"])[field] == lowered
    assert held["record"] == bytes.fromhex(VECTORS["records"]["attested"]["bytes"][2:])
    for seat in MEMBERS:
        del stand.members.answers[seat]
    stand.members.asked.clear()
    stand.later()
    assert all(node_record.fields_of(int(body["word"], 16))[field] == lowered for body in stand.bodies())
    assert len(stand.pox.sent("setRecord")) == 1


def test_an_expiry_refused_takes_the_latest_the_member_names(tmp_path):
    stand = Stand(tmp_path)
    latest = VECTORS["latest"] - 100
    for seat in MEMBERS:
        stand.members.answers[seat] = refusal(403, "expiry", latest=latest)
    stand.tick()
    assert stand.file.load()["expiry"] == latest


def test_an_expiry_refused_by_the_seat_sorted_first_beside_the_rounds_signatures_changes_nothing_they_signed(
        tmp_path):
    stand = Stand(tmp_path)
    stored_main(stand)
    first, *after = sorted(MEMBERS)
    stand.members.answers[first] = refusal(403, "expiry", latest=MAIN["expiry"] - 100)
    stand.tick()
    held = stand.file.load()
    assert held["expiry"] == MAIN["expiry"] and set(held["signatures"][3]) == set(after)
    assert stand.pox.sent("setRecord") == []
    # The seat signs at the next round: the certificate is over the request
    # record.json holds, the one the others signed.
    del stand.members.answers[first]
    stand.later()
    (sent,) = stand.pox.sent("setRecord")
    args = POX_SENDS.decode_function_input(sent["data"])[1]
    assert args["expiry"] == MAIN["expiry"] == stand.file.load()["expiry"]
    certificate = args["signatures"]
    ordered = sorted(MEMBERS, key=lambda a: int(a, 16))
    assert [node_record.recover(digest_of(MAIN), certificate[i * 65:(i + 1) * 65]) for i in range(3)] == ordered


@pytest.mark.parametrize("latest", ["before the head", "at the head", "at the expiry", "after the expiry"])
def test_a_latest_not_after_the_heads_time_or_not_before_the_expiry_lowers_nothing(tmp_path, latest):
    stand = Stand(tmp_path)
    head_time = stand.chain.time_of(stand.chain.head)
    value = {"before the head": head_time - 1, "at the head": head_time, "at the expiry": VECTORS["latest"],
             "after the expiry": VECTORS["latest"] + 1}[latest]
    for seat in MEMBERS:
        stand.members.answers[seat] = refusal(403, "expiry", latest=value)
    stand.tick()
    held = stand.file.load()
    assert held["expiry"] == VECTORS["latest"] and held["signatures"] == {}
    stand.members.asked.clear()
    stand.later()
    assert {body["expiry"] for body in stand.bodies()} == {VECTORS["latest"]}


def test_a_signature_record_json_holds_over_another_expiry_is_dropped_and_its_seat_asked_again(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=LOG.name)
    stand = Stand(tmp_path)
    seat = MEMBERS[0]
    other = node_record.sign_digest(MEMBER_KEYS[seat], digest_of(dict(MAIN, expiry=MAIN["expiry"] - 100)))
    stored_main(stand, signatures={3: {seat: other}})
    stand.members.answers[MEMBERS[1]] = silent
    stand.tick()
    assert seat in [s for s, _ in stand.members.asked]
    held = stand.file.load()
    assert set(held["signatures"][3]) == {seat, MEMBERS[2]}
    assert node_record.recover(digest_of(MAIN), held["signatures"][3][seat]) == seat
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name == LOG.name]
    assert warnings == [f"Record version 1: the signature of {seat} at set epoch 3 does not recover over the request "
                        f"record.json holds; it is dropped and that seat is asked again"]
    assert stand.pox.sent("setRecord") == []


@pytest.mark.parametrize("answer", [
    refusal(403, "record", reason=[]), refusal(403, "record", reason={}), refusal(403, "record", reason=True),
    refusal(403, "record", reason=1.5), refusal(403, "record", reason="13"), refusal(403, 7), refusal(403, ["form"]),
    refusal(403, "expiry", latest=str(VECTORS["latest"] - 100)), lambda body: (403, ["refused", "expiry"]),
    lambda body: (200, ["validator"]),
], ids=["reason []", "reason {}", "reason true", "reason 1.5", "reason a text", "refused a number",
        "refused a list", "latest a text", "an array", "an array answered 200"])
def test_an_answer_of_other_types_from_the_seat_sorted_first_leaves_the_signatures_after_it_taken(tmp_path, answer):
    stand = Stand(tmp_path)
    stored_main(stand)
    first, *after = sorted(MEMBERS)
    stand.members.answers[first] = answer
    stand.tick()
    held = stand.file.load()
    assert set(held["signatures"][3]) == set(after)
    assert (held["word"], held["expiry"]) == (int(MAIN["word"], 16), MAIN["expiry"])
    assert stand.step.refused == {} and stand.step.signed_elsewhere == set() and stand.measured == []


def test_a_seat_whose_answer_raises_is_said_and_the_round_goes_on(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger=LOG.name)
    stand = Stand(tmp_path)
    stored_main(stand)
    first, *after = sorted(MEMBERS)
    taken = node_record.answer_signature

    def answer_signature(answer, body, seat, digest):
        if seat == first:
            raise ValueError("a check of the answer raised")
        return taken(answer, body, seat, digest)
    monkeypatch.setattr(node_record, "answer_signature", answer_signature)
    stand.tick()
    assert set(stand.file.load()["signatures"][3]) == set(after)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name == LOG.name]
    assert warnings == [f"Record version 1: the answer of {first} was not taken (ValueError: 'a check of the answer "
                        f"raised'); the round's other answers are"]


def test_a_signed_version_changes_never_and_a_refusal_of_it_keeps_the_member_from_it(tmp_path):
    stand = Stand(tmp_path)
    stand.members.answers[MEMBERS[1]] = silent
    stand.members.answers[MEMBERS[2]] = silent
    stand.tick()
    signed_word = stand.file.load()["word"]
    stand.members.answers[MEMBERS[1]] = refusal(403, "record", reason=11)
    stand.members.answers[MEMBERS[2]] = refusal(403, "expiry", latest=VECTORS["latest"] - 100)
    stand.later()
    held = stand.file.load()
    assert held["word"] == signed_word and held["expiry"] == VECTORS["latest"]
    assert stand.step.refused[1] == {MEMBERS[1], MEMBERS[2]}
    # One seat of four signs and two never will: T = 3 cannot be met. No
    # record is in force, so the node passes the version over itself.
    stand.later()
    (cancel,) = stand.pox.sent("cancelRecord")
    assert POX_SENDS.decode_function_input(cancel["data"])[1] == {"node": Web3.to_checksum_address(NODE),
                                                                   "reason": 0}


@pytest.mark.parametrize("refused", record_step.SAID_ONCE)
def test_form_signature_and_pox_are_said_once_and_that_member_is_not_asked_again(tmp_path, caplog, refused):
    caplog.set_level(logging.WARNING, logger=LOG.name)
    stand = Stand(tmp_path)
    stand.members.answers[MEMBERS[0]] = refusal({"form": 400, "signature": 403, "pox": 404}[refused], refused)
    stand.members.answers[MEMBERS[1]] = silent
    stand.tick()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name == LOG.name]
    assert len(warnings) == 1 and f"refused the request as `{refused}`" in warnings[0]
    stand.members.asked.clear()
    stand.later()
    assert [seat for seat, _ in stand.members.asked] == [MEMBERS[1]]


@pytest.mark.parametrize("refused", ["unavailable", "bond", "version"])
def test_every_other_refusal_is_asked_again_after_60_seconds(tmp_path, refused):
    stand = Stand(tmp_path)
    for seat in MEMBERS:
        stand.members.answers[seat] = refusal(503, refused)
    stand.tick()
    first = stand.bodies()
    stand.members.asked.clear()
    stand.later()
    assert stand.bodies() == first and stand.chain.handed == []


def test_record_json_lost_with_the_version_signed_passes_the_version_over(tmp_path):
    stand = Stand(tmp_path)
    # Two members hold version 1 of another record (the bytes record.json
    # held before it was lost).
    other = {"version": 1, "record": "0x" + "11" * 32, "word": "0x" + "00" * 16, "expiry": VECTORS["latest"]}
    for seat in MEMBERS[:2]:
        stand.members.answers[seat] = refusal(409, "signed", **other)
    stand.tick()
    assert stand.step.signed_elsewhere == {1}
    stand.later()
    (cancel,) = stand.pox.sent("cancelRecord")
    assert stand.pox.sent("setRecord") == []
    stand.settle()
    assert stand.pox.record_at(stand.chain.head)["version"] == 1
    # The next version: asked anew and set.
    stand.members.answers.clear()
    stand.members.asked.clear()
    stand.later(record_step.LOOK_SECONDS)
    assert {body["version"] for body in stand.bodies()} == {2}
    assert stand.file.load()["version"] == 2 and len(stand.pox.sent("setRecord")) == 1


def test_a_signed_refusal_of_the_stored_request_itself_is_asked_again(tmp_path):
    stand = Stand(tmp_path)
    stored_main(stand)
    ours = {"version": 1, "record": VECTORS["main"]["recordKeccak256"], "word": MAIN["word"], "expiry": MAIN["expiry"]}
    for seat in MEMBERS:
        stand.members.answers[seat] = refusal(409, "signed", **ours)
    stand.tick()
    assert stand.step.refused == {} and stand.step.signed_elsewhere == set()


def test_a_version_nobody_signed_and_nobody_would_is_made_anew_at_the_same_version(tmp_path):
    stand = Stand(tmp_path)
    stored_main(stand, signatures={})
    stand.file.write(dict(stand.file.load(), expiry=BASE["headTime"]))
    stand.tick()
    # Its expiry passed and nobody signed it: made anew, asked and set.
    assert stand.pox.sent("cancelRecord") == []
    stand.later(0)
    assert stand.file.load()["version"] == 1 and stand.file.load()["expiry"] == VECTORS["latest"]
    assert len(stand.pox.sent("setRecord")) == 1


# -------------------------------------------------------------- restarts

def test_a_restart_between_the_first_signature_and_the_send(tmp_path):
    stand = Stand(tmp_path)
    stand.members.answers[MEMBERS[1]] = silent
    stand.members.answers[MEMBERS[2]] = silent
    stand.tick()
    assert set(stand.file.load()["signatures"][3]) == {MEMBERS[0]}
    # The process ends; a new step reads record.json and asks the others.
    stand.members.answers.clear()
    stand.members.asked.clear()
    stand.step = stand.new_step()
    stand.tick()
    assert sorted(seat for seat, _ in stand.members.asked) == sorted(MEMBERS[1:])
    assert len(stand.pox.sent("setRecord")) == 1


def test_a_restart_after_the_send_sends_it_once(tmp_path):
    queue_file = tmp_path / "sends_31337.json"
    stand = Stand(tmp_path, queue_file=queue_file)
    stand.tick()
    (sent,) = stand.pox.sent("setRecord")
    assert json.loads(queue_file.read_text())["sends"][0]["key"] == "setRecord:1"
    # The process ends before the send is mined; the queue takes it up.
    queue = sends.Sends(CHAIN_ID, ACCOUNT.address, LOG, stand.clock)
    queue.take_up(str(queue_file))
    queue.attach(W3, ACCOUNT, NETWORK_PRICE)
    stand.queue = queue
    stand.members.asked.clear()
    stand.step = stand.new_step()
    stand.tick()
    assert stand.members.asked == []
    assert queue.status("setRecord:1").state == sends.OUT
    stand.settle()
    assert stand.pox.record_at(stand.chain.head)["admitted"]
    assert {t["nonce"] for t in stand.pox.sent("setRecord")} == {sent["nonce"]}
    assert len([t for t in stand.chain.mined if t["name"] == "setRecord"]) == 1


# ------------------------------------------------- the members' cancel

@pytest.mark.parametrize("reason, kind", [(1, "trustedzone"), (7, "trustedzone"), (13, "trustedzone"),
                                          (11, "bench"), (12, "bench")])
def test_a_record_the_members_cancelled_has_its_proof_measured_again(tmp_path, reason, kind):
    request, _ = node_record.request_of(*Stand(tmp_path).holding, BASE["headTime"])
    stand = Stand(tmp_path, version=2, admitted=False, reason=reason)
    stand.file.write({"pox": POX.lower(), "version": 1, "record": request.record, "word": request.word,
                      "expiry": request.expiry, "signatures": {3: {}}})
    stand.tick()
    assert stand.measured == [(kind, "ecld-nodenithy-amoy" if kind == "trustedzone" else None)]
    stand.later(record_step.LOOK_SECONDS)
    assert len(stand.measured) == 1


# ------------------------------------------------------ nothing is asked

def test_nothing_is_asked_without_the_bond_of_one_offer(tmp_path):
    stand = Stand(tmp_path, bond=int(BASE["bondPerOfferWei"]) - 1)
    stand.tick()
    assert stand.members.asked == [] and stand.file.load() is None
    assert stand.step.said.startswith("No record is asked for: the bond holds")


@pytest.mark.parametrize("count, why", [(10, "above 9"), (2, "below 3")])
def test_nothing_is_asked_of_more_than_nine_seats_or_fewer_than_three(tmp_path, count, why):
    seats = (SEATS * 3)[:count] if count < 4 else SEATS + ["0x" + f"{i:040x}" for i in range(1, count - 3)]
    stand = Stand(tmp_path, seats=seats)
    stand.tick()
    assert stand.members.asked == [] and stand.file.load() is None and why in stand.step.said


def test_a_record_in_force_with_more_than_72_hours_left_asks_nothing_and_its_renewal_waits_for_new_proofs(tmp_path):
    left = CU_REMEASURE_MARGIN_SECONDS + 60
    stand = Stand(tmp_path, version=1, admitted=True, expiry=BASE["headTime"] + left)
    stand.tick()
    assert stand.members.asked == [] and stand.step.said.startswith("Record version 1 is in force until")
    # Within 72 hours the renewal is due; proofs that expire no later than
    # the record in force wait.
    stand = Stand(tmp_path, version=1, admitted=True, expiry=VECTORS["latest"])
    stand.chain.start_time = VECTORS["latest"] - CU_REMEASURE_MARGIN_SECONDS - HEAD * BLOCK_SECONDS
    stand.tick()
    assert stand.members.asked == [] and "waits for proofs that expire after" in stand.step.said


def test_a_renewal_the_standing_asks_for_is_asked_with_more_than_72_hours_left_on_the_proofs_held(tmp_path):
    """tick(renew=True), the standing's renewal of a changed setting: the
    next version is asked for while the record in force has more than 72
    hours left, its expiry the proofs' that the record in force holds."""
    left = CU_REMEASURE_MARGIN_SECONDS + 60
    stand = Stand(tmp_path, version=1, admitted=True, expiry=VECTORS["latest"])
    stand.chain.start_time = VECTORS["latest"] - left - HEAD * BLOCK_SECONDS
    stand.step.tick(renew=True)
    for thread in stand.step.round.threads:
        thread.join(5)
    assert [body["version"] for body in stand.bodies()] == [2] * len(stand.bodies()) and stand.bodies()
    assert stand.file.load()["version"] == 2


def test_the_word_the_node_states_is_its_requests(tmp_path):
    stand = Stand(tmp_path)
    request, _ = node_record.request_of(*stand.holding, BASE["headTime"])
    assert stand.step.stated_word(BASE["headTime"]) == request.word
    stand.holding = stand.holding._replace(peer_id=None)
    assert stand.step.stated_word(BASE["headTime"]) is None


def test_nothing_is_asked_where_the_word_does_not_cover_the_standing_offers(tmp_path):
    big = node_record.word_of({"cpu": 8, "memGB": 32, "storageGB": 38, "bandwidthMbps": 1, "enclaveGiB": 1,
                               "epcUnits": 1, "gflops": 100})
    stand = Stand(tmp_path, offers={7: big})
    stand.tick()
    assert stand.members.asked == [] and "does not cover its standing offers" in stand.step.said


def test_no_peer_id_builds_no_record_and_asks_nothing(tmp_path):
    stand = Stand(tmp_path)
    stand.holding = stand.holding._replace(peer_id=None)
    stand.tick()
    assert stand.members.asked == [] and stand.file.load() is None and "peer id" in stand.step.said


def test_a_read_that_fails_waits_for_the_next_look(tmp_path):
    stand = Stand(tmp_path)
    stand.chain.silent = True
    stand.tick()
    assert stand.step.said.startswith("The record step waits: a read failed")
    stand.chain.silent = False
    stand.later(record_step.LOOK_SECONDS - 1)
    assert stand.members.asked == []
    stand.later(1)
    assert stand.members.asked


def test_the_file_holds_the_signatures_by_set_epoch_and_reads_none_of_another_pox(tmp_path):
    path = tmp_path / "record.json"
    one = record_step.RecordFile(path, POX)
    request = {"pox": POX.lower(), "version": 3, "record": b"r", "word": 5, "expiry": 9,
               "signatures": {3: {MEMBERS[0]: b"\x01" * 65}, 4: {}}}
    one.write(request)
    assert one.load() == request
    held = json.loads(path.read_text())
    assert held["signatures"] == {"3": {MEMBERS[0]: "0x" + "01" * 65}, "4": {}} and held["word"] == "0x" + "0" * 31 + "5"
    assert record_step.RecordFile(path, "0x" + "b3" * 20).load() is None
    path.write_text("{")
    assert one.load() is None
    one.drop()
    one.drop()
    assert not path.exists()
