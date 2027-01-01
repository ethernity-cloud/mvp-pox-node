"""The ends where the enclave's transaction is not posted
(agent-objects.json result.notPosted; order_run.Run): agent-objects.json
vectors.notPosted replayed whole, each case's bucket, the chain's session
and termination, and the sends that land with their covers: the node's own
closing, with the cover sessionOf answers, once and only while the order is
PROCESSING, where no start object is read and none is recorded (case 1), the
stored result is above the bound (2), the PoX refuses the result and
sessionOf contradicts the call (3), the start is refused on an order
terminated before it landed (4), and no transaction.call is read by the end
of the wait (5); the enclave's result where it is posted. An order an expiry
ended at the end of the wait: nothing sent. The PoX answers each send at
once (Pox) on test_order_run_tick's chain; the clock is moved by hand."""
import re
from types import SimpleNamespace

import pytest
from web3 import Web3

import order_run
import sends
from litvm_spec import spec_json
from test_order_run_tick import EPOCH, TIME0, run_on, ticks, vector
from test_result_objects import above_bound, result_txt

ZERO_WALLET = "0x" + "00" * 20


def head_bytes(text):
    return bytes.fromhex(text[2:])


class Pox:
    """The wallet's queue as the PoX answers each send at once on the
    run's chain: a start refused ("order not live") where the order is
    terminated with no start recorded, out for good where `start_lands` is
    False, else mined, its task wallet's start recorded with the vectors'
    start head; a result or a closing refused ("result does not cover the
    outputs") where its cover is not the one the session holds
    (order_run.cover_of) or the order is not PROCESSING, else mined, the
    order then CLOSED. `mined` holds (key, the call) of each mined send."""

    def __init__(self, chain, start_lands=True):
        self.chain = chain
        self.start_lands = start_lands
        self.wanted = []
        self.mined = []
        self.statuses = {}

    def want(self, key, call, kind, test, fees=None, gas=None, urgent=False, percent=0, after=None):
        chain = self.chain
        self.wanted.append(key)
        block = chain.head().number
        if kind == "start":
            if chain.terminated and not int(chain.session.startedAt):
                status = sends.Status(sends.REFUSED, None, None, None, None, "order not live")
            elif not self.start_lands:
                status = sends.Status(sends.OUT, 1, "0x01", None, None, None)
            else:
                chain.session = session_of({"taskWallet": call[2], "outputs": 0, "inputs": 0,
                                            "outputHead": vector()["startHead"], "inputHead": "0x" + "00" * 32})
                status = sends.Status(sends.MINED, 1, "0x01", block, None, None)
                self.mined.append((key, call))
        elif chain.status != order_run.PROCESSING or tuple(call[2]) != order_run.cover_of(chain.session):
            status = sends.Status(sends.REFUSED, None, None, None, None, "result does not cover the outputs")
        else:
            chain.status = order_run.CLOSED
            status = sends.Status(sends.MINED, 2, "0x02", block, None, None)
            self.mined.append((key, call))
        self.statuses[key] = status
        return status

    def status(self, key):
        return self.statuses.get(key)

    def cancel(self, key, behind=False):
        """No send of it holds fee fields of its caller's."""
        return False


def session_of(fields):
    """sessionOf's answer of the vectors' session fields: a start where the
    task wallet is not zero."""
    started = str(fields["taskWallet"]).lower() != ZERO_WALLET
    return SimpleNamespace(taskWallet=Web3.to_checksum_address(fields["taskWallet"]), startedAt=1 if started else 0,
                           startBlock=990 if started else 0, outputs=fields["outputs"], inputs=fields["inputs"],
                           outputHead=head_bytes(fields["outputHead"]), inputHead=head_bytes(fields["inputHead"]))


def bucket_of(case):
    """The objects of the case's bucket: the vectors' start object, a
    transaction.txt whose stored result holds the case's storedBytes (the
    one above the bound; vectors.terminated's where the case's call is that
    vector's; else the session result's with a pointer, the plain one's
    without), result.txt of result-seal.json hello, its call."""
    v = spec_json("agent-objects.json")["vectors"]
    call, _ = order_run.call_object(case["call"].encode(), 7)
    transaction = (above_bound() if case["storedBytes"] == order_run.STORED_MAX_BYTES + 1
                   else v["terminated"]["stored"].split(":", 1)[1] if case["call"] == v["terminated"]["call"]
                   else v["result"]["session"]["transactionTxt"] if call.kind else v["result"]["plain"]["transactionTxt"])
    objects = {"session.wallet.proof": vector()["object"].encode(), "transaction.txt": transaction.encode(),
               "result.txt": result_txt(), "transaction.call": case["call"].encode()}
    return {name: objects[name] for name in case["bucket"] if name in objects}, transaction


def replay(case, tmp_path):
    """The case run to its end or for 600 s, or past the end of the wait
    where `waitOver`: (run, its end, pox, the stored result of its
    bucket)."""
    run, chain, store, sender, clock = run_on(order_end=1000 if case.get("waitOver") else 20_000,
                                              result_path=tmp_path / "result.txt")
    chain.session = session_of(case["chain"]["session"])
    chain.terminated = TIME0 - 100 if case["chain"]["terminated"] else 0
    pox = Pox(chain, start_lands=case["name"] != "start-never-recorded")
    run.sender = pox
    store.objects, transaction = bucket_of(case)
    end = ticks(run, clock, 1000 + EPOCH if case.get("waitOver") else 600)
    call, _ = order_run.call_object(case["call"].encode(), 7)
    return run, end, pox, order_run.stored_result(transaction, order_run.pointer_cid(call.kind, call.digest)
                                                  if call.kind else None)


def test_the_cases_are_the_vectors_eleven():
    names = [c["name"] for c in spec_json("agent-objects.json")["vectors"]["notPosted"]["cases"]]
    assert names == ["no-start-object", "above-bound", "another-run", "row-not-landed", "row-landed",
                     "terminated-before-start", "start-then-result", "terminated-row-not-landed", "no-call",
                     "start-never-recorded", "run-ended-before-the-call"]


@pytest.mark.parametrize("case", spec_json("agent-objects.json")["vectors"]["notPosted"]["cases"],
                         ids=lambda case: case["name"])
def test_each_case_posts_or_closes_with_the_sends_and_covers_it_names(case, tmp_path):
    run, end, pox, stored = replay(case, tmp_path)
    expected = case["expected"]
    landed = [("start", None) if key.startswith("start:") else
              ("_addResultToOrderV2", [call[2][0], call[2][1], "0x" + call[2][2].hex(), "0x" + call[2][3].hex()])
              for key, call in pox.mined]
    assert landed == [(s["send"], s.get("cover")) for s in expected["sends"]]
    posted = [call for key, call in pox.mined if key == "result:7"]
    assert bool(posted) is expected["posted"]
    if expected["posted"]:
        assert posted[0][1] == stored and len(stored.encode()) == case["storedBytes"]
        assert run.state["closing"] is None and end.kind == order_run.POSTED
    elif expected["sends"]:
        closing, = [call for key, call in pox.mined if key == "close:7"]
        assert closing[1] == run.state["closing"] and closing[1].startswith("v3:Order 7: Task execution failed, ")
        assert pox.wanted.count("close:7") == 1 and end.kind == order_run.CLOSED_OWN
    else:
        assert run.state["closing"] is None and pox.mined == [] and end is None


def test_a_start_refused_on_an_order_terminated_before_it_landed_closes_the_order_once_read_past_the_lag(tmp_path):
    """Case 4: the closing is asked once the head is RPC_REPLICA_LAG_BLOCKS
    past the last receipt of the order's own sends; before it the start is
    asked again. The closing's text is the one result.notPosted.cases[3]
    quotes, <id> the order and <reason> the refusal its start met."""
    case = next(c for c in spec_json("agent-objects.json")["vectors"]["notPosted"]["cases"]
                if c["name"] == "terminated-before-start")
    run, chain, store, sender, clock = run_on(result_path=tmp_path / "result.txt")
    chain.terminated = TIME0 - 100
    pox = Pox(chain)
    run.sender = pox
    run.state["receipt"] = chain.head().number + 2
    store.objects, _ = bucket_of(case)
    ticks(run, clock, 5 * (2 + order_run.RPC_REPLICA_LAG_BLOCKS) - 5)
    assert run.state["closing"] is None and pox.wanted.count("start:7") > 1
    ticks(run, clock, 10)
    stated = spec_json("agent-objects.json")["result"]["notPosted"]["cases"][3]
    assert stated["case"] == 4
    text = re.search(r'the text "([^"]+)"', stated["when"]).group(1)
    assert run.state["closing"] == "v3:" + text.replace("<id>", "7").replace("<reason>", "order not live")
    assert [key for key, call in pox.mined] == ["close:7"]


def test_an_order_an_expiry_ended_at_the_end_of_the_wait_is_sent_nothing(tmp_path):
    run, chain, store, sender, clock = run_on(order_end=1000, result_path=tmp_path / "result.txt")
    pox = Pox(chain, start_lands=False)
    run.sender = pox
    store.objects[order_run.START_OBJECT] = vector()["object"].encode()
    assert ticks(run, clock, 1000 + EPOCH - 300 - 60) is None
    chain.status = order_run.CANCELED
    end = ticks(run, clock, 120)
    assert end is not None and end.kind == order_run.CLOSED_BY_CHAIN
    assert run.state["closing"] is None and "close:7" not in pox.wanted
