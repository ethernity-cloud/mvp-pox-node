"""What the operator reads once an order is judged (verdicts.py; etny-node.py
__run_ended, __in_order_tick, __verdicts_tick, resume_processing):
verdicts.json holds the orders whose run has ended until their outcome is
read; every minute, at the newest block, settlementOutcome of each, and once
it is not 0 one line, made of verdictOf, the reader's settlementOf,
orderPaidUntil, payoutAddressOf and balanceOfLedger at that block, the order
leaving the file before it. Over the chain stand-in (chain_stand_in.Chain)
with the release's reads (pox_client.PoxClient, the reader bound): a whole
payment, a part with its hours (the specification's part word of a node
fault), a refund with its fault's name, a refund while it ran, an expiry, a
reclaim; a process ended between the post and the verdict and started
again; two orders judged in one minute; a read the chain does not answer;
an order never judged, told once a day; the file's form. On the agent the
order enters the file before the line its run ends with, a posted result's
and a closing's. The word's fields and names are held to verdict-word.json
`word`, every word of its `ends` named by them, and the outcomes to the
PoX's settlementOutcome."""
import json
import logging
import re
from types import SimpleNamespace

import pytest
from web3 import Web3

import order_run
import pox_client
import verdicts
from chain_stand_in import Chain, Revert, abi_of
from litvm_spec import SPEC_COMMIT, litvm_checkout, not_held, shown_at, spec_json
from standing import utc
from test_order_bucket import Client, bucket_node
from test_order_run import NODE_ADDRESS, ORDER, agent, order_node, run

POX = "0x" + "aa" * 20
READER = "0x" + "a2" * 20
NAMED = {"matching": "0x" + "c2" * 20, "broker": "0x" + "00" * 20, "reader": READER}
ABIS = {"pox": abi_of("pox"), "matching": abi_of("matching"), "broker": abi_of("broker"), "reader": abi_of("reader")}
NODE = NODE_ADDRESS
PAYOUT = Web3.to_checksum_address("0x" + "12" * 20)
# The time of the verdicts and the node's clock when the first order enters.
JUDGED = 1_795_467_300
T0 = 1_795_470_000
NONE = (0, 0, (0, 0, 0, 0, 0, 0), False, 0)


class Net:
    """The PoX at POX and its reader on the chain stand-in, as the minute's
    read reads them: each order's settlementOutcome, verdictOf, settlementOf
    and orderPaidUntil from `orders` ({order id: (outcome, word, judgedAt,
    settlementOf's answer, marked, paidUntil)}, an order it does not hold of
    outcome 0), the node's payout address `payout` (the node itself by
    default) and the ledger balances `balances` by lower-case address."""

    def __init__(self):
        self.chain = Chain(head=1000)
        self.chain.deploy(POX, "pox")
        self.chain.deploy(READER, "reader")
        self.client = pox_client.PoxClient(Web3(self.chain), POX, NAMED, ABIS)
        self.orders = {}
        self.payout = NODE
        self.balances = {}
        of = lambda args: self.orders.get(int(args[0]), NONE)
        self.chain.answer(POX, "settlementOutcome", lambda args, block: of(args)[0])
        self.chain.answer(POX, "verdictOf", lambda args, block: {"word": of(args)[1], "judgedAt": of(args)[2]})
        self.chain.answer(READER, "settlementOf", lambda args, block: of(args)[3])
        self.chain.answer(POX, "orderPaidUntil", lambda args, block: {"marked": of(args)[4], "paidUntil": of(args)[5]})
        self.chain.answer(POX, "payoutAddressOf", lambda args, block: self.payout)
        self.chain.answer(POX, "balanceOfLedger", lambda args, block: self.balances.get(str(args[0]).lower(), 0))

    def calls(self, name):
        """The eth_calls made of the view `name` of the PoX or the reader."""
        contracts = self.chain.contracts
        found = 0
        for method, params in self.chain.requests:
            if method != "eth_call":
                continue
            contract = contracts.get(str(params[0].get("to", "")).lower())
            entry = contract.functions.get(bytes.fromhex(params[0]["data"][2:10])) if contract else None
            found += entry is not None and entry["name"] == name
        return found


class Clocks:
    """The run's clock (`mono`) and the node's (`wall`), moved together."""

    def __init__(self):
        self.mono = 0.0
        self.wall = T0

    def after(self, seconds):
        self.mono += seconds
        self.wall += seconds


@pytest.fixture
def net():
    return Net()


@pytest.fixture
def clocks():
    return Clocks()


def file_of(tmp_path, net, clocks, logger=logging.getLogger("verdicts")):
    """The file verdicts.json under tmp_path, read through `net`'s client
    for the node NODE, on `clocks`."""
    return verdicts.Verdicts(tmp_path / "verdicts.json", POX, net.client, NODE, logger, clock=lambda: clocks.mono,
                             now=lambda: clocks.wall)


def lines(caplog):
    """(level, text) of the records at INFO and above."""
    return [(r.levelno, r.getMessage()) for r in caplog.records if r.levelno >= logging.INFO]


def held(tmp_path):
    """The orders verdicts.json under tmp_path holds."""
    return verdicts.verdicts_of((tmp_path / "verdicts.json").read_bytes(), POX)


# ------------------------------------------------------------- the word

def test_the_fields_of_the_word_and_their_names_are_the_specifications():
    word = spec_json("verdict-word.json")["word"]
    bits = {flag["name"]: flag["bit"] for flag in word["flags"]}
    assert {name: bits[name] for name in verdicts.FLAG_BITS} == verdicts.FLAG_BITS
    assert (word["fault"]["at"], word["fault"]["bits"]) == (verdicts.FAULT_AT, verdicts.FAULT_BITS)
    assert {int(kind): text.split(":")[0] for kind, text in word["fault"]["kinds"].items() if kind != "0"} == \
        verdicts.FAULTS
    assert (word["code"]["at"], word["code"]["bits"]) == (verdicts.CODE_AT, verdicts.CODE_BITS)
    assert "a code above 255 is stated as 255" in word["code"]["holds"] and verdicts.CODE_STATED_MAX == 255


def spec_names(low, word):
    """What the specification's `word` layout names in the low 24 bits `low`
    of a verdict's word, in the line's order."""
    bits = {flag["name"]: flag["bit"] for flag in word["flags"]}
    fault = (low >> word["fault"]["at"]) & ((1 << word["fault"]["bits"]) - 1)
    names = [f"fault {word['fault']['kinds'][str(fault)].split(':')[0]}"] if fault else []
    names += [name for name in ("BAN", "STRIKE", "LIVE") if low >> bits[name] & 1]
    if low >> bits["CODED"] & 1:
        code = (low >> word["code"]["at"]) & ((1 << word["code"]["bits"]) - 1)
        names.append(f"task code {code}" + (" or above" if code == 255 else ""))
    return names


def test_every_word_of_the_ends_and_of_their_parts_is_named_by_its_fault_its_flags_and_its_code():
    spec = spec_json("verdict-word.json")
    words = [end[key]["word"] if key == "part" else end[key] for end in spec["ends"] for key in ("word", "part")
             if end.get(key)]
    words += [w for entry in spec["memberRecords"]["part"]["words"] for w in (entry["without"], entry["withPart"])]
    assert len(words) >= 40
    for text in words:
        low = int(text, 16) & 0xFFFFFF
        assert verdicts.verdict_names(low) == spec_names(low, spec["word"]), text


@pytest.mark.parametrize("word, names", [
    (0x280111, ["fault NODE_FAULT", "task code 40"]), (0x000403, ["fault LIVENESS", "LIVE"]),
    (0x000015, ["BAN", "task code 0"]), (0x000018, ["STRIKE", "task code 0"]), (0x000201, ["fault NOT_RUN"]),
    (0xFF0010, ["task code 255 or above"]), (0x000501, ["fault 5"]), (0x000001, [])])
def test_a_word_names_its_fault_ban_strike_live_and_code(word, names):
    assert verdicts.verdict_names(word) == names


def test_the_outcomes_are_the_poxs_and_a_marked_refund_is_answered_as_a_payment():
    checkout = litvm_checkout()
    pox = None if checkout is None else shown_at(checkout, "interfaces/IEthernityCloudV2.sol", SPEC_COMMIT)
    reader = None if checkout is None else shown_at(checkout, "PoxReader.sol", SPEC_COMMIT)
    if pox is None or reader is None:
        pytest.skip(not_held())
    ended = re.search(r"How order `orderId` ended: ([^;]*);", pox.decode()).group(1)
    words = {"paid": "validated", "refunded": "invalidated", "expired": "expired", "rejected": "rejected",
             "reclaimed": "reclaimed"}
    assert "0 not yet" in ended and set(verdicts.OUTCOMES) == {1, 2, 3, 4, 5}
    for value, word in verdicts.OUTCOMES.items():
        assert f"{value} {words[word]}" in ended
    assert (verdicts.VALIDATED, verdicts.INVALIDATED) == (1, 2)
    text = " ".join(" ".join(line.strip().lstrip("/").split()) for line in reader.decode().splitlines())
    assert re.search(r"but for an order of outcome 2 the verdict marked(?: \([^)]*\))?, which is answered as outcome 1",
                     text) is not None


def test_the_node_is_paid_to_its_payout_address_in_the_ledger():
    payees = [p["payee"] for p in spec_json("ledger.json")["payments"] if p["function"] == "settleVoted"]
    assert payees[0] == "the node's payout address (payoutAddressOf)"


# ------------------------------------------------------- each outcome's line

def part_word():
    """(low 24 bits, paidUntil, whole hours) of the specification's part of a
    node fault (40), its start's time T of memberRecords.part.casesRule."""
    part = spec_json("verdict-word.json")["memberRecords"]["part"]
    word = int(next(entry["withPart"] for entry in part["words"] if entry["kind"] == "a node fault (40)"), 16)
    start = int(re.search(r"its time T = ([0-9,]+)", part["casesRule"]).group(1).replace(",", ""))
    until = (word >> 32) & ((1 << 40) - 1)
    return word & 0xFFFFFF, until, (until - start) // 3600


def test_a_whole_payment_is_one_line_with_its_hours_its_work_its_gas_its_refund_and_the_balance(
        tmp_path, net, clocks, caplog):
    caplog.set_level(logging.INFO)
    net.orders[ORDER] = (1, 0x10, JUDGED, (2, 2_000_000, 140_000, 300_000, 700_000, 1), False, 0)
    net.balances[NODE.lower()] = 2_300_000
    found = file_of(tmp_path, net, clocks)
    found.enter(ORDER, order_run.POSTED)
    found.tick()
    assert lines(caplog) == [(logging.INFO, f"Order {ORDER} is paid (the verdict of {utc(JUDGED)}: task code 0): 2 hours "
                                            f"billed, its work 2000000 wei and its serving gas 300000 wei credited to the "
                                            f"payout address the node had at its settlement; 700000 wei refunded to its "
                                            f"data owner; the ledger balance of its payout address now, the node itself, "
                                            f"is 2300000 wei")]
    assert found.orders == {} and held(tmp_path) == {}


@pytest.mark.parametrize("settled_to, read", [(NODE, PAYOUT), (PAYOUT, NODE)],
                         ids=["a wallet named after the settlement", "the node again after it"])
def test_an_order_settled_before_the_payout_address_changed_is_told_with_the_address_and_the_balance_of_the_read(
        tmp_path, net, clocks, caplog, settled_to, read):
    """The credit stands in the ledger of the address of the settlement; the
    line gives the address the PoX answers at the block of the reads, as the
    one it is now, and credits nothing to it."""
    caplog.set_level(logging.INFO)
    found = file_of(tmp_path, net, clocks)
    found.enter(ORDER, order_run.POSTED)
    net.payout = settled_to
    net.orders[ORDER] = (1, 0x10, JUDGED, (2, 2_000_000, 140_000, 300_000, 700_000, 1), False, 0)
    net.balances.update({settled_to.lower(): 2_300_000, read.lower(): 9})
    net.payout = read
    found.tick()
    (level, text), = lines(caplog)
    assert text.endswith(f"its work 2000000 wei and its serving gas 300000 wei credited to the payout address the node "
                         f"had at its settlement; 700000 wei refunded to its data owner; the ledger balance of its "
                         f"payout address now, {'the node itself' if read == NODE else read}, is 9 wei")
    assert level == logging.INFO and settled_to not in text


def test_a_part_is_one_line_with_its_whole_hours_to_its_bound_and_the_payout_address_now(
        tmp_path, net, clocks, caplog):
    caplog.set_level(logging.INFO)
    low, until, hours = part_word()
    assert (low, hours) == (0x280151, 2)
    net.orders[ORDER] = (2, low, JUDGED, (hours, 1_000_000, 70_000, 300_000, 8_000_000, 2), True, until)
    net.payout = PAYOUT
    net.balances[PAYOUT.lower()] = 1_300_005
    found = file_of(tmp_path, net, clocks)
    found.enter(ORDER, order_run.POSTED)
    found.tick()
    assert lines(caplog) == [(logging.WARNING, f"Order {ORDER} is paid a part (the verdict of {utc(JUDGED)}: fault "
                                               f"NODE_FAULT, task code 40): 2 hours billed to {utc(until)}, its work "
                                               f"1000000 wei and its serving gas 300000 wei credited to the payout "
                                               f"address the node had at its settlement; 8000000 wei refunded to its "
                                               f"data owner; the ledger balance of its payout address now, {PAYOUT}, is "
                                               f"1300005 wei")]
    assert held(tmp_path) == {}


@pytest.mark.parametrize("outcome, word, judged, refund, text", [
    (2, 0x201, JUDGED, 9_000_000, f"is refunded (the verdict of {utc(JUDGED)}: fault NOT_RUN)"),
    (2, 0x403, JUDGED, 9_100_000, f"is refunded (the verdict of {utc(JUDGED)}: fault LIVENESS, LIVE)"),
    (3, 0, 0, 9_500_000, "is expired"),
    (5, 0, 0, 10_000_000, "is reclaimed"),
], ids=["a refund with its fault", "a refund while it ran", "an expiry", "a reclaim"])
def test_an_order_not_paid_is_one_line_with_its_refund_and_its_fault_by_its_name(
        tmp_path, net, clocks, caplog, outcome, word, judged, refund, text):
    caplog.set_level(logging.INFO)
    net.orders[ORDER] = (outcome, word, judged, (0, 0, 0, 0, refund, outcome), False, 0)
    net.balances[NODE.lower()] = 7
    found = file_of(tmp_path, net, clocks)
    found.enter(ORDER, order_run.CLOSED_OWN)
    found.tick()
    assert lines(caplog) == [(logging.WARNING, f"Order {ORDER} {text}: nothing is credited to the node; {refund} wei "
                                               f"refunded to its data owner; the ledger balance of its payout address "
                                               f"now, the node itself, is 7 wei")]
    assert held(tmp_path) == {}


# ---------------------------------------------------------- the minute's read

def test_a_process_ended_between_the_post_and_the_verdict_and_started_again_tells_one_line(
        tmp_path, net, clocks, caplog):
    caplog.set_level(logging.INFO)
    first = file_of(tmp_path, net, clocks)
    first.enter(ORDER, order_run.POSTED)
    first.tick()
    assert lines(caplog) == [] and held(tmp_path) == {ORDER: {"end": "posted", "since": T0, "told": None}}
    net.orders[ORDER] = (1, 0x10, JUDGED, (1, 5, 0, 1, 0, 1), False, 0)
    clocks.after(600)
    again = file_of(tmp_path, net, clocks)
    assert again.orders == {ORDER: {"end": "posted", "since": T0, "told": None}}
    again.tick()
    clocks.after(60)
    again.tick()
    third = file_of(tmp_path, net, clocks)
    reads = net.calls("settlementOutcome")
    third.tick()
    assert [text for _, text in lines(caplog)] == [
        f"Order {ORDER} is paid (the verdict of {utc(JUDGED)}: task code 0): 1 hour billed, its work 5 wei and its "
        f"serving gas 1 wei credited to the payout address the node had at its settlement; 0 wei refunded to its data "
        f"owner; the ledger balance of its payout address now, the node itself, is 0 wei"]
    assert third.orders == {} and net.calls("settlementOutcome") == reads


def test_two_orders_judged_in_one_minute_are_two_lines_at_one_balance_and_leave_the_file(
        tmp_path, net, clocks, caplog):
    caplog.set_level(logging.INFO)
    found = file_of(tmp_path, net, clocks)
    found.enter(ORDER + 1, order_run.CLOSED_BY_CHAIN)
    found.enter(ORDER, order_run.POSTED)
    found.enter(ORDER + 2, order_run.POSTED)
    net.orders[ORDER] = (1, 0x10, JUDGED, (1, 10, 0, 2, 3, 1), False, 0)
    net.orders[ORDER + 1] = (3, 0, 0, (0, 0, 0, 0, 4, 3), False, 0)
    net.balances[NODE.lower()] = 12
    found.tick()
    told = [text for _, text in lines(caplog)]
    assert len(told) == 2
    assert told[0].startswith(f"Order {ORDER} is paid (the verdict of {utc(JUDGED)}: task code 0): 1 hour billed")
    assert told[1].startswith(f"Order {ORDER + 1} is expired: nothing is credited to the node; 4 wei refunded")
    assert all(text.endswith("the ledger balance of its payout address now, the node itself, is 12 wei")
               for text in told)
    assert net.calls("balanceOfLedger") == 1 and net.calls("payoutAddressOf") == 1
    assert set(held(tmp_path)) == {ORDER + 2}


@pytest.mark.parametrize("fails", ["the RPC is silent", "settlementOf reverts", "balanceOfLedger reverts",
                                   "the client holds no reader"])
def test_a_read_the_chain_does_not_answer_is_made_again_at_the_next_minute_with_no_line(
        tmp_path, net, clocks, caplog, fails):
    caplog.set_level(logging.INFO)
    net.orders[ORDER] = (1, 0x10, JUDGED, (1, 5, 0, 1, 0, 1), False, 0)
    found = file_of(tmp_path, net, clocks)
    found.enter(ORDER, order_run.POSTED)
    if fails == "the RPC is silent":
        net.chain.silent = True
    elif fails == "settlementOf reverts":
        net.chain.answer(READER, "settlementOf", Revert("no answer"))
    elif fails == "balanceOfLedger reverts":
        net.chain.answer(POX, "balanceOfLedger", Revert("no answer"))
    else:
        found.client = pox_client.PoxClient(Web3(net.chain), POX, NAMED, {k: v for k, v in ABIS.items() if k != "reader"})
    found.tick()
    assert lines(caplog) == [] and set(held(tmp_path)) == {ORDER}
    net.chain.silent = False
    net.chain.answer(READER, "settlementOf", lambda args, block: net.orders[ORDER][3])
    net.chain.answer(POX, "balanceOfLedger", 0)
    found.client = net.client
    requests = len(net.chain.requests)
    clocks.after(30)
    found.tick()
    assert len(net.chain.requests) == requests and lines(caplog) == []
    clocks.after(30)
    found.tick()
    told = [text for _, text in lines(caplog)]
    assert len(told) == 1 and told[0].startswith(f"Order {ORDER} is paid (the verdict of {utc(JUDGED)}")
    assert held(tmp_path) == {}


def test_an_order_never_judged_stays_in_the_file_and_is_told_once_a_day(tmp_path, net, clocks, caplog):
    caplog.set_level(logging.INFO)
    found = file_of(tmp_path, net, clocks)
    found.enter(ORDER, order_run.CLOSED_OWN)
    told = []
    for after in (60, 86_280, 59, 1, 60, 60):
        clocks.after(after)
        found.tick()
        told.append(len(lines(caplog)))
    assert told == [0, 0, 0, 1, 1, 1]
    assert lines(caplog) == [(logging.INFO, f"Order {ORDER}: the chain holds no outcome of it 1 day after its run "
                                            f"ended ({utc(T0)}); it stays in verdicts.json, its outcome read every 60 s")]
    entry = held(tmp_path)[ORDER]
    assert entry == {"end": "own", "since": T0, "told": T0 + 86_400}
    again = file_of(tmp_path, net, clocks)
    clocks.after(60)
    again.tick()
    assert len(lines(caplog)) == 1
    clocks.after(86_400 - 180)
    again.tick()
    assert lines(caplog)[-1][1].startswith(f"Order {ORDER}: the chain holds no outcome of it 2 days after its run "
                                           f"ended ({utc(T0)})")
    assert set(held(tmp_path)) == {ORDER} and held(tmp_path)[ORDER]["told"] == T0 + 2 * 86_400


def test_an_empty_file_reads_nothing_and_writes_nothing(tmp_path, net, clocks):
    found = file_of(tmp_path, net, clocks)
    found.tick()
    clocks.after(600)
    found.tick()
    assert net.chain.requests == [] and not (tmp_path / "verdicts.json").exists()


# ------------------------------------------------------------- the file

def test_the_file_reads_back_as_it_was_written_and_an_order_in_it_keeps_its_entry(tmp_path, net, clocks):
    found = file_of(tmp_path, net, clocks)
    found.enter(ORDER, order_run.POSTED)
    clocks.after(5)
    found.enter(ORDER, order_run.CLOSED_OWN)
    text = (tmp_path / "verdicts.json").read_text()
    assert text == verdicts.verdicts_text(POX, {ORDER: {"end": "posted", "since": T0, "told": None}})
    assert held(tmp_path) == {ORDER: {"end": "posted", "since": T0, "told": None}}
    assert verdicts.verdicts_of(text.encode(), "0x" + "bb" * 20) is None


ENTRY = {"end": "posted", "since": T0, "told": None}
OUT_OF_FORM = [
    ("another PoX", {"pox": "0x" + "bb" * 20, "orders": {"41": ENTRY}}),
    ("another member", {"pox": POX, "orders": {"41": ENTRY}, "more": 1}),
    ("an id with a leading zero", {"pox": POX, "orders": {"041": ENTRY}}),
    ("an id of 21 digits", {"pox": POX, "orders": {"1" * 21: ENTRY}}),
    ("an end of no run", {"pox": POX, "orders": {"41": dict(ENTRY, end="paid")}}),
    ("a time below 0", {"pox": POX, "orders": {"41": dict(ENTRY, since=-1)}}),
    ("a time that is no count", {"pox": POX, "orders": {"41": dict(ENTRY, told=True)}}),
    ("an entry of another member", {"pox": POX, "orders": {"41": dict(ENTRY, block=3)}}),
]


@pytest.mark.parametrize("held_text", [verdicts.verdicts_text(POX, {})[:-1], "[" * 10_000 + "]" * 10_000,
                                       " " * (verdicts.FILE_MAX_BYTES + 1)]
                         + [json.dumps(value) for _, value in OUT_OF_FORM],
                         ids=["cut short", "nested 10,000 deep", "above its bound"] + [name for name, _ in OUT_OF_FORM])
def test_a_file_that_does_not_read_holds_no_order_said_in_one_line_and_is_written_anew_at_the_next_change(
        tmp_path, net, clocks, caplog, held_text):
    (tmp_path / "verdicts.json").write_text(held_text)
    found = file_of(tmp_path, net, clocks)
    assert found.orders == {}
    assert [text for level, text in lines(caplog) if level == logging.WARNING] == [
        f"verdicts.json does not read as a file of the PoX {POX} within {verdicts.FILE_MAX_BYTES} bytes; it holds no "
        f"order"]
    found.enter(ORDER, order_run.POSTED)
    assert held(tmp_path) == {ORDER: ENTRY}


def test_a_write_that_fails_is_said_once_and_made_again_at_the_next_tick(tmp_path, net, clocks, caplog, monkeypatch):
    written = verdicts.write_beside
    failures = [OSError("No space left on device")] * 2

    def write_beside(path, text):
        if failures:
            raise failures.pop()
        written(path, text)
    monkeypatch.setattr(verdicts, "write_beside", write_beside)
    found = file_of(tmp_path, net, clocks)
    found.enter(ORDER, order_run.POSTED)
    found.tick()
    assert [text for _, text in lines(caplog)] == [
        "verdicts.json was not written (No space left on device); it is written again at the next tick"]
    assert not (tmp_path / "verdicts.json").exists()
    found.tick()
    assert held(tmp_path) == {ORDER: ENTRY}


# ------------------------------------------------------------- the agent

class Steps(logging.Handler):
    """Each line of the run's logger as ('line', text), and each write of
    verdicts.json as ('write', the orders it holds), in their order."""

    def __init__(self, monkeypatch):
        super().__init__(logging.DEBUG)
        self.steps = []
        written = verdicts.write_beside

        def write_beside(path, text):
            written(path, text)
            self.steps.append(("write", set(verdicts.verdicts_of(text.encode(), POX))))
        monkeypatch.setattr(verdicts, "write_beside", write_beside)
        logging.getLogger("order-run").addHandler(self)

    def emit(self, record):
        self.steps.append(("line", record.getMessage()))

    def first(self, step):
        return next(i for i, found in enumerate(self.steps) if step(found))

    def close(self):
        logging.getLogger("order-run").removeHandler(self)
        super().close()


def test_a_posted_order_enters_the_file_before_its_line_and_a_process_started_again_tells_its_verdict(
        agent, monkeypatch, tmp_path, net, clocks, caplog):
    caplog.set_level(logging.INFO)
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, Client())
    path = tmp_path / "verdicts.json"
    node._EtnyPoXNode__verdicts = verdicts.Verdicts(path, POX, None, NODE, node.logger)
    steps = Steps(monkeypatch)
    try:
        run(node)
    finally:
        steps.close()
    entered = steps.first(lambda s: s[0] == "write" and ORDER in s[1])
    posted = steps.first(lambda s: s[0] == "line" and s[1].startswith(f"Order {ORDER}: its result is posted in block"))
    window = steps.first(lambda s: s[0] == "line" and "the members may refund the order for its file" in s[1])
    assert entered < posted < window
    assert {order: entry["end"] for order, entry in held(tmp_path).items()} == {ORDER: order_run.POSTED}
    caplog.clear()
    net.orders[ORDER] = (1, 0x10, JUDGED, (1, 5, 0, 1, 0, 1), False, 0)
    file_of(tmp_path, net, clocks).tick()
    assert [text.split(" (")[0] for _, text in lines(caplog)] == [f"Order {ORDER} is paid"]
    assert held(tmp_path) == {}


def test_an_order_the_node_closes_before_its_enclaves_enters_the_file_before_its_line(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, b"not base64!")
    node._EtnyPoXNode__verdicts = verdicts.Verdicts(tmp_path / "verdicts.json", POX, None, NODE, node.logger)
    steps = Steps(monkeypatch)
    try:
        run(node)
    finally:
        steps.close()
    entered = steps.first(lambda s: s[0] == "write" and ORDER in s[1])
    closed = steps.first(lambda s: s[0] == "line" and s[1].startswith(f"Order {ORDER}: the node's closing is posted"))
    assert results[0][1].startswith(f"Refusing order {ORDER}: its challenge") and entered < closed
    assert {order: entry["end"] for order, entry in held(tmp_path).items()} == {ORDER: order_run.CLOSED_OWN}


class Ticked:
    """A Verdicts as the handle ticks it: each tick counted; `then()` after
    each."""

    def __init__(self, then=lambda: None):
        self.ticks = 0
        self.then = then

    def tick(self):
        self.ticks += 1
        self.then()


def test_an_orders_run_and_the_idle_loop_tick_the_minutes_read_and_a_tick_that_raises_is_logged(
        agent, caplog):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("verdicts-agent")
    node._EtnyPoXNode__matching = None
    ticked = Ticked()
    node._EtnyPoXNode__verdicts = ticked
    node._EtnyPoXNode__in_order_tick()
    assert ticked.ticks == 1
    name = "verdicts_idle_loop"
    stop = agent.stop_of(name)
    try:
        node._EtnyPoXNode__network = name
        node._EtnyPoXNode__replication_only = False
        node._EtnyPoXNode__trustedzones = {"etny-nodenithy-testnet-pox20-unsafe": "sgx"}
        node._EtnyPoXNode__network_config = SimpleNamespace(block_time=0)
        node._EtnyPoXNode__verdicts = Ticked(then=stop.set)
        node.resume_processing()
        assert node._EtnyPoXNode__verdicts.ticks == 1
    finally:
        agent.network_stops.pop(name, None)
    caplog.set_level(logging.WARNING)

    def fails():
        raise ValueError("a broken answer")
    node._EtnyPoXNode__verdicts = Ticked(then=fails)
    node._EtnyPoXNode__in_order_tick()
    assert "The read of the ended orders' outcomes failed (a broken answer); next minute" in caplog.text
