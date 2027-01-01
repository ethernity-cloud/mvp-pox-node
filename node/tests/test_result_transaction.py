"""What the agent reads of an order's transaction.txt and result.txt
(utils.result_transaction, RESULT_TRANSACTION_REFUSALS;
SwiftStreamService.read_object; etny-node.py __run_order).

The cases of result_transaction_cases.json run result_transaction: each
case takes its 'posted' transaction or is refused by its 'rule', and the
reader prints nothing. read_object reads an object's size before its body,
asks for no body past its bound, reads the body in pieces of at most
OBJECT_READ_BYTES and ends at the first piece past the bound, and removes
what it wrote of a read that did not end whole. An order's run takes the
checked transaction, closes the order where the strict reading refuses
transaction.txt (read once), takes transaction.txt or result.txt longer
than its bound or not read as one not there, which closes the order at the
end of the wait, and copies result.txt as bytes, whatever its result's task
code. Driven on EtnyPoXNode objects built without __init__ (the
harnesses of test_order_run and test_order_bucket); the same on Windows and
on POSIX."""
import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import swift_stream_service
import utils
from litvm_spec import spec_json
from test_order_bucket import (BUCKET, Client, bucket_node, failed, missing, signed_transaction, store_over, taken,
                               written_by_the_enclave)
from test_order_run import ORDER, run

NODE = Path(__file__).resolve().parents[1]
TABLE = json.loads((Path(__file__).resolve().parent / "result_transaction_cases.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def transaction_hex(name):
    """The table's transaction `name`, its {xx*n} runs written out."""
    return re.sub(r"\{([0-9a-f]{2})\*([0-9]+)\}", lambda m: m[1] * int(m[2]), TABLE["transactions"][name])


def written(template, digits=None):
    """A case's text or posted value, its {name} written out as that
    transaction, in upper case where `digits` is 'upper'."""
    def one(m):
        hex_ = transaction_hex(m[1])
        return hex_.upper() if digits == "upper" else hex_
    return re.sub(r"\{([a-z0-9-]+)\}", one, template)


@pytest.mark.parametrize("case", TABLE["cases"], ids=[c["name"] for c in TABLE["cases"]])
def test_each_case_of_the_table_is_posted_or_refused_by_its_first_rule_and_nothing_is_printed(case, capfd):
    text = written(case["text"], case.get("digits")).encode("utf-8")
    transaction, rule = utils.result_transaction(text, TABLE["orderId"], TABLE["pox"], TABLE["chainId"])
    if case["posted"] is None:
        assert (transaction, rule) == (None, case["rule"])
    else:
        assert rule is None
        assert transaction.text == written(case["posted"])
        assert (transaction.order_id, transaction.to) == (TABLE["orderId"], TABLE["pox"])
        assert transaction.result.startswith(f"v4:0:{TABLE['orderId']}:")
    assert capfd.readouterr() == ("", "")


def test_every_rule_refuses_a_case_and_no_text_holds_a_colon():
    assert [r for r in utils.RESULT_TRANSACTION_REFUSALS if r not in {c["rule"] for c in TABLE["cases"]}] == []
    assert all(":" not in text for text in utils.RESULT_TRANSACTION_REFUSALS.values())


def test_a_case_stands_at_the_bound_and_one_past_it():
    assert utils.RESULT_TRANSACTION_MAX_BYTES == 4096 == spec_json("result-fields.json")["storedGrammar"][
        "maxTransactionBytes"]
    assert utils.TRANSACTION_TEXT_MAX_BYTES == 8194 == spec_json("agent-objects.json")["result"]["transaction"][
        "agentBound"]
    assert len(transaction_hex("at-the-bound")) == 2 * 4096
    assert {c["rule"] for c in TABLE["cases"] if c["text"] == "0x{at-the-bound}00"} == {"length"}
    assert {c["rule"] for c in TABLE["cases"] if not c["text"].startswith("0x")} == {"text"}


def test_the_chain_of_a_signature_is_0_or_the_networks():
    text = ("0x" + transaction_hex("eip155")).encode()
    assert utils.result_transaction(text, 41, TABLE["pox"], 8995)[1] is None
    assert utils.result_transaction(text, 41, TABLE["pox"], 1) == (None, "chain")
    assert utils.result_transaction(text, 41, TABLE["pox"].upper().replace("0X", "0x"), 8995)[1] is None


class Body:
    """The answer to a get as minio's get_object gives it: the headers of a
    right one, whose length is `named`, and the body `data` given in pieces
    of `amt` bytes at most; `asked` records each amt."""

    def __init__(self, data, named):
        self.data = data
        self.headers = {"ETag": '"etag"', "Content-Length": str(named)}
        self.asked = []

    def stream(self, amt, decode_content):
        assert decode_content is False
        self.asked.append(amt)
        for at in range(0, len(self.data), amt):
            yield self.data[at:at + amt]

    def close(self):
        pass

    def release_conn(self):
        pass


class SizedClient:
    """A MinIO client stand-in of one object whose stat states `size` and
    whose get answers `data`, naming `named` bytes (the length of `data`
    where None); each call is recorded."""

    def __init__(self, size, data, named=None):
        self.size, self.body, self.calls = size, Body(data, len(data) if named is None else named), []

    def stat_object(self, bucket, name):
        self.calls.append("stat_object")
        return SimpleNamespace(size=self.size, etag="etag")

    def get_object(self, bucket, name):
        self.calls.append("get_object")
        return self.body


def test_an_object_whose_size_is_past_its_bound_is_not_asked_for():
    client = SizedClient(11, b"x" * 11)
    assert store_over(client).read_object(BUCKET, "o", 10) == (False, "holds 11 bytes, more than 10")
    assert client.calls == ["stat_object"]


def test_a_body_whose_answer_names_a_length_past_the_bound_is_not_read_and_leaves_no_file(tmp_path):
    client = SizedClient(10, b"y" * 11)
    path = tmp_path / "result.txt"
    path.write_bytes(b"an earlier read's")
    assert store_over(client).read_object(BUCKET, "o", 10, str(path)) == (False, "holds 11 bytes, more than 10")
    assert not path.exists() and client.body.asked == []


def test_a_body_is_held_to_the_length_its_own_answer_names_and_not_to_the_stats():
    assert store_over(SizedClient(10, b"z" * 4)).read_object(BUCKET, "o", 10) == (True, b"z" * 4)


@pytest.mark.parametrize("given", [4, 3 * swift_stream_service.OBJECT_READ_BYTES], ids=["shorter", "longer"])
def test_a_body_of_another_length_than_its_answer_names_is_no_answer_of_the_store_and_leaves_no_file(tmp_path, given):
    """The body of a connection that ended early, which urllib3 below 2
    gives with no error, is read as no answer: neither the object nor one
    that is not there. What follows a longer one is not read."""
    client = SizedClient(10, b"z" * given, named=10)
    path = tmp_path / "result.txt"
    with pytest.raises(swift_stream_service.StoreUnanswered, match=" names 10 bytes and its body gave "):
        store_over(client).read_object(BUCKET, "o", 20, str(path))
    assert not path.exists()
    assert client.calls == ["stat_object", "get_object"]


def test_a_body_is_copied_to_its_file_in_pieces(tmp_path):
    data = bytes(range(256)) * 9000
    client = SizedClient(len(data), data)
    path = tmp_path / "result.txt"
    assert store_over(client).read_object(BUCKET, "o", len(data), str(path)) == (True, len(data))
    assert path.read_bytes() == data
    assert client.body.asked == [swift_stream_service.OBJECT_READ_BYTES]


def test_an_object_not_there_is_not_read():
    assert store_over(Client({BUCKET: {}})).read_object(BUCKET, "o", 10) == (False, "is not in the bucket")


def test_a_text_without_0x_closes_the_order_and_transaction_txt_is_read_once(agent, monkeypatch, tmp_path):
    text = signed_transaction(ORDER)
    client = Client()
    enclave = written_by_the_enclave(transaction=text[2:])
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, enclave=enclave)
    run(node)
    assert results == [(ORDER, failed("its transaction.txt " + utils.RESULT_TRANSACTION_REFUSALS["text"]))]
    assert [c for c in client.calls if c[2] == "transaction.txt" and c[0] == "get_object"] == [
        ("get_object", BUCKET, "transaction.txt")]


def test_a_transaction_txt_past_its_bound_is_not_asked_for_and_is_one_not_there(agent, monkeypatch, tmp_path):
    client = Client()
    enclave = written_by_the_enclave(transaction="0x" + "00" * 4097)
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, enclave=enclave, wait_over=True)
    run(node)
    assert results == [(ORDER, missing("its transaction.txt was not taken (holds 8196 bytes, more than 8194)"))]
    assert ("get_object", BUCKET, "transaction.txt") not in client.calls


def test_a_result_txt_past_file_max_bytes_is_one_not_there_and_leaves_no_file(agent, monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "ORDER_DATA_MAX_BYTES", 8)
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, wait_over=True)
    run(node)
    assert results == [(ORDER, missing(f"its result.txt was not taken (holds "
                                       f"{len(written_by_the_enclave()['result.txt'])} bytes, more than 8)"))]
    assert not (Path(node.order_folder) / "result.txt").exists()


def test_the_intakes_setting_bounds_no_result_txt(agent, monkeypatch, tmp_path):
    """IPFS_INTAKE_MAX_BYTES at 1: the result.txt is read within
    ORDER_DATA_MAX_BYTES and taken."""
    monkeypatch.setattr(agent.config, "ipfs_intake_max_bytes", 1)
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert taken(node, results, written_by_the_enclave())


def test_a_result_txt_of_any_bytes_is_copied_as_its_bytes(agent, monkeypatch, tmp_path):
    enclave = written_by_the_enclave(result=b"\xff\xfe not UTF-8")
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, enclave=enclave)
    run(node)
    assert taken(node, results, enclave)


@pytest.mark.parametrize("code", ["x", "", "-1", "9" * 3000, "+3", "٣"],
                         ids=["a letter", "empty", "a sign", "3000 digits", "a plus", "an Arabic-Indic digit"])
def test_a_task_code_that_is_no_output_rows_code_raises_nothing(agent, monkeypatch, tmp_path, code):
    """Whatever field 1 holds the result is taken; one whose stored result
    passes the PoX's 2,768 bytes (3,000 digits) closes the order."""
    text = signed_transaction(ORDER, args=[ORDER, f"v4:{code}:{ORDER}:challenge"])
    client = Client()
    enclave = written_by_the_enclave(transaction=text)
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, enclave=enclave)
    run(node)
    stored = f"v3:{text}:{utils.unixfs_cid(enclave['result.txt'])}"
    if len(stored) <= 2768:
        assert taken(node, results, enclave)
    else:
        assert results == [(ORDER, failed(f"its stored result holds {len(stored)} bytes, more than the 2768 the PoX "
                                          f"takes"))]
