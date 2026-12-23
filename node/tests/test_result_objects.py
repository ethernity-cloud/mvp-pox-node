"""The enclave's three objects and the stored result (order_run.Run,
call_object, pointer_cid, stored_result; utils.result_transaction):
transaction.call within 256 bytes by its grammar and its order,
transaction.txt within 8,194 bytes by the strict reading with 0x, result.txt
where the call names a pointer into a file within fileMaxBytes, its bytes
giving the pointer, read again until the wait ends where they do not; the
stored result v3:<T>:<CID>, or v3:<T> with no pointer, at most 2,768 bytes.
agent-objects.json vectors.result (session, plain, calls, refused,
aboveBound), endedBeforeLoop and terminated replayed whole, each stored
result with its calldata through the PoX's ABI; each object lost, late and
written twice. The chain, the store and the queue are test_order_run_tick's
stand-ins; the clock is moved by hand."""
import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_abi import encode
from eth_account import Account
from web3 import Web3

import order_rows
import order_run
import utils
from litvm_spec import spec_json
from test_order_run_tick import EPOCH, finished, run_on, ticks

NODE = Path(__file__).resolve().parents[1]
ZERO = "0x" + "00" * 32


def vectors():
    return spec_json("agent-objects.json")["vectors"]


def result_txt():
    """The bytes of result.txt of the vectors' session result."""
    return spec_json("result-seal.json")["vectors"]["hello"]["resultTxt"].encode()


def calldata(stored, cover):
    """The calldata of _addResultToOrderV2(7, stored, cover) through the
    PoX's ABI (docker/pox.abi), as the run's OrderChain binds it."""
    pox = Web3().eth.contract(abi=json.loads((NODE / "docker" / "pox.abi").read_text()))
    chain = order_run.OrderChain(SimpleNamespace(w3=Web3()), pox, None, None, 7)
    return chain.result_call(stored, cover)._encode_transaction_data()


def written(store, transaction, call, result=None):
    """The enclave's objects in the bucket: the vectors' start object,
    transaction.txt, transaction.call and, where given, result.txt."""
    store.objects["session.wallet.proof"] = vectors()["start"]["object"].encode()
    store.objects["transaction.txt"] = transaction.encode()
    store.objects["transaction.call"] = call.encode()
    if result is not None:
        store.objects["result.txt"] = result


def taken(run):
    return run.state["result"] is not None and run.state["closing"] is None


# ------------------------------------------------------------ the call

def test_the_calls_of_the_vectors_are_read_and_each_refused_one_by_its_rule():
    result = vectors()["result"]
    for case in result["calls"]:
        call, why = order_run.call_object(case["object"].encode(), 7)
        expected = case["expected"]
        assert why is None and len(case["object"].encode()) == case["objectBytes"]
        assert (call.outputs, call.inputs, "0x" + call.outputHead.hex(), "0x" + call.inputHead.hex(), call.kind,
                "0x" + call.digest.hex()) == (expected["outputs"], expected["inputs"], expected["outputHead"],
                                              expected["inputHead"], expected["kind"], expected["digest"])
    assert len(result["refused"]) == 5
    for case in result["refused"]:
        assert order_run.call_object(case["object"].encode(), 7) == (None, case["expected"]["why"]), case["name"]


def test_the_bounds_and_the_grammar_are_the_specifications():
    spec = spec_json("agent-objects.json")
    call = spec["result"]["call"]
    assert call["agentBound"] == order_run.CALL_BOUND and call["maxBytes"] <= order_run.CALL_BOUND
    assert spec["result"]["transaction"]["agentBound"] == order_run.TRANSACTION_BOUND
    assert spec["result"]["stored"]["maxBytes"] == order_run.STORED_MAX_BYTES
    assert f"at most {order_run.COUNT_MAX}" in " ".join(call["grammar"])
    assert order_run.call_object(f"v3:7:{order_run.COUNT_MAX + 1}:0:{ZERO}:{ZERO}:0:{'00' * 32}".encode(), 7) == (
        None, "grammar")
    assert order_run.call_object(f"v3:7:{order_run.COUNT_MAX}:0:{ZERO}:{ZERO}:0:{'00' * 32}".encode(), 7)[1] is None
    assert order_run.call_object(f"v3:7:0:0:{ZERO}:{ZERO}:0:{'11' * 32}".encode(), 7) == (None, "grammar")


def test_the_pointer_of_each_kind_is_its_cid_in_the_canonical_spelling():
    kinds = spec_json("session-rows.json")["pointerKinds"]["table"]
    assert {kinds["cidv1Raw"]: 0x55, kinds["cidv1DagPb"]: 0x70} == order_rows.POINTER_CODECS
    session = vectors()["result"]["session"]
    assert order_run.pointer_cid(2, hashlib.sha256(result_txt()).digest()) == session["resultTxtCid"]
    root = utils.unixfs_cid(b"a" * 262_145)
    assert order_run.pointer_cid(3, digest_of(root)) == root


def digest_of(cid):
    """The 32 bytes of digest of the CIDv1 text `cid` of sha2-256."""
    return base64.b32decode(cid[1:].upper() + "=" * (-len(cid[1:]) % 8))[4:]


# ------------------------------------------------------------ the vectors

CASES = {
    "session": lambda v: (v["result"]["session"], result_txt()),
    "plain": lambda v: (v["result"]["plain"], None),
    "endedBeforeLoop": lambda v: (v["endedBeforeLoop"], None),
    "terminated": lambda v: (v["terminated"], None),
}


@pytest.mark.parametrize("name", list(CASES))
def test_each_result_of_the_vectors_is_taken_with_its_stored_text_and_calldata(name, tmp_path):
    case, result = CASES[name](vectors())
    run, chain, store, sender, clock = run_on(result_path=tmp_path / "result.txt")
    transaction = case.get("transactionTxt") or case["stored"].split(":")[1]
    written(store, transaction, case["call"], result)
    run.tick()
    assert taken(run)
    stored = run.state["result"]["stored"]
    assert stored == case["stored"] and len(stored.encode()) == case["storedBytes"]
    assert run.state["result"]["cid"] == case.get("resultTxtCid", case.get("read", {}).get("cid"))
    assert run.state["result"]["code"] == int(case["read"]["code"])
    data = case["calldata"]["data"] if "data" in case["calldata"] else case["calldata"]["result"]["data"]
    args = case["calldata"]["args"] if "args" in case["calldata"] else case["calldata"]["result"]["args"]
    cover = run.call_cover
    assert (cover[0], cover[1], "0x" + cover[2].hex(), "0x" + cover[3].hex()) == tuple(args[2])
    assert calldata(stored, cover) == data and args[1] == stored
    if result is not None:
        assert (tmp_path / "result.txt").read_bytes() == result


def above_bound():
    """A transaction of vectors.result.aboveBound's form: the session result
    with field 13 padded with its 672 digits 7 (its tag not made anew),
    signed by the task wallet (session-rows.json session) with a gas limit
    of its 29 bytes; with result-seal.json hello's CID its stored result
    holds the vector's 2,769 bytes."""
    v = vectors()
    session, rule = v["result"]["session"], v["result"]["aboveBound"]
    fields = session["result"].split(":")
    fields[13] += "7" * rule["digits"]
    data = utils.ADD_RESULT_SELECTOR + encode(["uint256", "string"], [7, ":".join(fields)])
    key = spec_json("session-rows.json")["session"]["taskWalletPrivateKey"]
    signed = Account.from_key(key).sign_transaction({
        "nonce": 0, "gasPrice": 1_000_000, "gas": 2 ** (8 * rule["gasLimitBytes"]) - 1,
        "to": Web3.to_checksum_address(v["pox"]), "value": 0, "data": "0x" + data.hex(), "chainId": v["chainId"]})
    return "0x" + bytes(signed.raw_transaction).hex()


def test_a_stored_result_one_byte_above_the_bound_is_not_taken_and_the_order_is_closed(tmp_path):
    v = vectors()
    transaction = above_bound()
    stored = order_run.stored_result(transaction, v["result"]["session"]["resultTxtCid"])
    assert len(stored.encode()) == v["result"]["aboveBound"]["storedBytes"] == order_run.STORED_MAX_BYTES + 1
    assert v["result"]["aboveBound"]["expected"] == {"sent": False}
    run, chain, store, sender, clock = run_on(result_path=tmp_path / "result.txt")
    written(store, transaction, v["result"]["session"]["call"], result_txt())
    run.tick()
    assert run.state["result"] is None and run.end is None
    assert run.state["closing"] == ("v3:Order 7: Task execution failed, its stored result holds 2769 bytes, more "
                                    "than the 2768 the PoX takes")
    assert [key for key, *rest in sender.wanted] == ["close:7"]


# ------------------------------------------------------------ lost, late, twice

def session_on(tmp_path, order_end=1000):
    run, chain, store, sender, clock = run_on(order_end=order_end, result_path=tmp_path / "result.txt")
    return run, chain, store, sender, clock, vectors()["result"]["session"]


@pytest.mark.parametrize("lost", ["transaction.txt", "result.txt"])
def test_an_object_lost_is_read_again_until_the_wait_ends_and_the_order_closed_then(lost, tmp_path):
    run, chain, store, sender, clock, session = session_on(tmp_path)
    written(store, session["transactionTxt"], session["call"], result_txt())
    del store.objects[lost]
    assert ticks(run, clock, 1000 + EPOCH - 300) is None and run.state["closing"] is None
    assert store.reads.count(lost) == (1000 + EPOCH - 300) // 5
    ticks(run, clock, 5)
    assert run.state["closing"] == (f"v3:Order 7: Task execution failed, its {lost} was not taken (is not in the "
                                    f"bucket) by the end of the wait for it, 300 s before the order's result "
                                    f"deadline")


@pytest.mark.parametrize("late", ["transaction.txt", "result.txt"])
def test_an_object_written_late_is_taken_at_the_next_look(late, tmp_path):
    run, chain, store, sender, clock, session = session_on(tmp_path)
    written(store, session["transactionTxt"], session["call"], result_txt())
    held = store.objects.pop(late)
    assert ticks(run, clock, 600) is None
    store.objects[late] = held
    run.tick()
    assert taken(run) and run.state["result"]["stored"] == session["stored"]


def test_a_call_written_twice_keeps_the_first_read():
    v = vectors()["result"]
    run, chain, store, sender, clock = run_on()
    store.objects["session.wallet.proof"] = vectors()["start"]["object"].encode()
    store.objects["transaction.call"] = v["plain"]["call"].encode()
    run.tick()
    store.objects["transaction.call"] = v["session"]["call"].encode()
    store.objects["transaction.txt"] = v["plain"]["transactionTxt"].encode()
    ticks(run, clock, 10)
    assert taken(run) and run.state["result"]["stored"] == v["plain"]["stored"]
    assert run.call_cover[0] == 0 and store.reads.count("transaction.call") == 1


def test_a_transaction_txt_written_twice_after_the_result_is_taken_changes_nothing(tmp_path):
    run, chain, store, sender, clock, session = session_on(tmp_path)
    written(store, session["transactionTxt"], session["call"], result_txt())
    run.tick()
    store.objects["transaction.txt"] = vectors()["result"]["plain"]["transactionTxt"].encode()
    ticks(run, clock, 30)
    assert run.state["result"]["stored"] == session["stored"] and store.reads.count("transaction.txt") == 1


def test_a_result_of_two_blocks_with_one_byte_changed_is_read_again_until_its_bytes_give_the_pointer(tmp_path):
    session = vectors()["result"]["session"]
    good = bytes(range(256)) * 1024 + b"!"
    root = utils.unixfs_cid(good)
    call = session["call"].rsplit(":", 2)[0] + f":3:{digest_of(root).hex()}"
    bad = good[:1000] + bytes([good[1000] ^ 1]) + good[1001:]
    run, chain, store, sender, clock = run_on(order_end=1000, result_path=tmp_path / "result.txt")
    written(store, session["transactionTxt"], call, bad)
    assert ticks(run, clock, 60) is None and run.state["result"] is None
    assert not (tmp_path / "result.txt").exists()
    store.objects["result.txt"] = good
    run.tick()
    assert taken(run) and run.state["result"]["cid"] == root
    assert run.state["result"]["stored"] == f"v3:{session['transactionTxt']}:{root}"
    assert (tmp_path / "result.txt").read_bytes() == good


def test_a_result_txt_above_file_max_bytes_is_one_not_there(tmp_path):
    session = vectors()["result"]["session"]
    run, chain, store, sender, clock = run_on(result_path=tmp_path / "result.txt", file_max_bytes=len(result_txt()) - 1)
    written(store, session["transactionTxt"], session["call"], result_txt())
    assert ticks(run, clock, 60) is None and run.state["result"] is None
    assert run.missing == f"its result.txt was not taken (holds {len(result_txt())} bytes, more than " \
                          f"{len(result_txt()) - 1})"


@pytest.mark.parametrize("call, text", [
    (lambda v: v["result"]["refused"][0]["object"], "its transaction.call is outside its grammar"),
    (lambda v: v["result"]["refused"][4]["object"], "its transaction.call names another order"),
], ids=["grammar", "order"])
def test_a_call_outside_its_grammar_or_of_another_order_closes_the_order(call, text):
    run, chain, store, sender, clock = run_on()
    store.objects["transaction.call"] = call(vectors()).encode()
    run.tick()
    assert run.state["closing"] == f"v3:Order 7: Task execution failed, {text}" and run.state["call"] is None


def test_a_transaction_txt_the_strict_reading_refuses_closes_the_order():
    run, chain, store, sender, clock = run_on()
    plain = finished(store)
    store.objects["transaction.txt"] = plain["transactionTxt"][2:].encode()
    run.tick()
    assert run.state["closing"] == ("v3:Order 7: Task execution failed, its transaction.txt "
                                    + utils.RESULT_TRANSACTION_REFUSALS["text"])
