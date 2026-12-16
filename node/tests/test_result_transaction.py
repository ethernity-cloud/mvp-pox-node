"""What the agent reads of an order's transaction.txt and result.txt and how
it posts the result (utils.result_transaction, RESULT_TRANSACTION_REFUSALS;
SwiftStreamService.read_object; etny-node.py __run_order,
add_result_to_order; gas_ledger.authorization_number).

The cases of result_transaction_cases.json run result_transaction: each
case posts its 'posted' transaction or is refused by its 'rule', and the
reader prints nothing. read_object reads an object's size before its body,
asks for no body past its bound, reads the body in pieces of at most
OBJECT_READ_BYTES and ends at the first piece past the bound, and removes
what it wrote of a read that did not end whole. An order posts the checked
transaction, closes as one whose enclave delivered
no result where transaction.txt or result.txt is longer than its bound or
not read, reads transaction.txt once, copies result.txt as bytes, and reads
a task code only where it is an output row's code. The result goes through
the agent's add_result_to_order over a chain stand-in: a refusal and a
failed fetch are sent; a transaction mined with status 0 is a failed send,
followed by a wait and a read of the order before the next build; an order
no longer PROCESSING ends the send; the failed sends of one result are
bounded. Driven on EtnyPoXNode objects built without __init__ (the
harnesses of test_order_run and test_order_bucket); the same on Windows and
on POSIX."""
import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import gas_ledger
import swift_stream_service
import utils
from models import OrderStatus
from test_order_bucket import (BUCKET, Client, bucket_node, failed, posted, signed_transaction, store_over,
                               written_by_the_enclave)
from test_order_run import CHALLENGE_TEXT, NOT_BASE64, ORDER, Chain, order_node, run

NODE = Path(__file__).resolve().parents[1]
TABLE = json.loads((Path(__file__).resolve().parent / "result_transaction_cases.json").read_text(encoding="utf-8"))
TX_HASH = "0x" + "ab" * 32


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
    assert utils.RESULT_TRANSACTION_MAX_BYTES == 4096
    assert utils.TRANSACTION_TEXT_MAX_BYTES == 8194
    assert len(transaction_hex("at-the-bound")) == 2 * 4096
    assert {c["rule"] for c in TABLE["cases"] if "{at-the-bound}00" in c["text"]} == {"length"}


def test_the_chain_of_a_signature_is_0_or_the_networks():
    text = ("0x" + transaction_hex("eip155")).encode()
    assert utils.result_transaction(text, 41, TABLE["pox"], 8995)[1] is None
    assert utils.result_transaction(text, 41, TABLE["pox"], 1) == (None, "chain")
    assert utils.result_transaction(text, 41, TABLE["pox"].upper().replace("0X", "0x"), 8995)[1] is None


class Body:
    """An object's body as minio's get_object answers it: `data` given in
    pieces of `amt` bytes at most; `asked` records each amt."""

    def __init__(self, data):
        self.data = data
        self.asked = []

    def stream(self, amt):
        self.asked.append(amt)
        for at in range(0, len(self.data), amt):
            yield self.data[at:at + amt]

    def close(self):
        pass

    def release_conn(self):
        pass


class SizedClient:
    """A MinIO client stand-in of one object whose stat states `size` and
    whose body is `data`; each call is recorded."""

    def __init__(self, size, data):
        self.size, self.body, self.calls = size, Body(data), []

    def stat_object(self, bucket, name):
        self.calls.append("stat_object")
        return SimpleNamespace(size=self.size)

    def get_object(self, bucket, name):
        self.calls.append("get_object")
        return self.body


def test_an_object_whose_size_is_past_its_bound_is_not_asked_for():
    client = SizedClient(11, b"x" * 11)
    assert store_over(client).read_object(BUCKET, "o", 10) == (False, "holds 11 bytes, more than 10")
    assert client.calls == ["stat_object"]


def test_a_body_longer_than_its_size_ends_at_the_first_piece_past_the_bound_and_leaves_no_file(tmp_path):
    data = b"y" * (3 * swift_stream_service.OBJECT_READ_BYTES)
    client = SizedClient(10, data)
    path = tmp_path / "result.txt"
    assert store_over(client).read_object(BUCKET, "o", 10, str(path)) == (False, "holds more than 10 bytes")
    assert not path.exists()
    assert client.body.asked == [swift_stream_service.OBJECT_READ_BYTES]


def test_a_body_shorter_than_its_size_is_not_read():
    assert store_over(SizedClient(10, b"z" * 4)).read_object(BUCKET, "o", 10) == (
        False, "holds 4 bytes, not the 10 its size states")


def test_a_body_is_copied_to_its_file_in_pieces(tmp_path):
    data = bytes(range(256)) * 9000
    client = SizedClient(len(data), data)
    path = tmp_path / "result.txt"
    assert store_over(client).read_object(BUCKET, "o", len(data), str(path)) == (True, len(data))
    assert path.read_bytes() == data
    assert client.body.asked == [swift_stream_service.OBJECT_READ_BYTES]


def test_an_object_not_there_is_not_read():
    assert store_over(Client({BUCKET: {}})).read_object(BUCKET, "o", 10) == (False, "is not in the bucket")


def test_the_pynithy_text_without_0x_is_posted_with_it_and_transaction_txt_is_read_once(
        agent, monkeypatch, tmp_path):
    text = signed_transaction(ORDER)
    client = Client()
    enclave = written_by_the_enclave(transaction=text[2:])
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, enclave=enclave)
    node._EtnyPoXNode__esr = object()
    node.serve_esr_state_pins = lambda bucket, deadline: {}
    run(node)
    assert results == [(ORDER, posted(written_by_the_enclave(transaction=text)))]
    assert [c for c in client.calls if c[2] == "transaction.txt" and c[0] == "get_object"] == [
        ("get_object", BUCKET, "transaction.txt")]


def test_a_transaction_txt_past_its_bound_is_not_asked_for_and_closes_the_order(agent, monkeypatch, tmp_path):
    client = Client()
    enclave = written_by_the_enclave(transaction="0x" + "00" * 4097)
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, enclave=enclave)
    run(node)
    assert results == [(ORDER, failed("its transaction.txt holds 8196 bytes, more than 8194"))]
    assert ("get_object", BUCKET, "transaction.txt") not in client.calls


def test_a_result_txt_past_its_bound_closes_the_order_and_leaves_no_file(agent, monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "ORDER_DATA_MAX_BYTES", 8)
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert results == [(ORDER, failed(f"its result.txt holds {len(written_by_the_enclave()['result.txt'])} bytes, "
                                      f"more than 8"))]
    assert not (Path(node.order_folder) / "result.txt").exists()


def test_the_intakes_setting_bounds_no_result_txt(agent, monkeypatch, tmp_path):
    """IPFS_INTAKE_MAX_BYTES at 1: the result.txt is read within
    ORDER_DATA_MAX_BYTES and posted."""
    monkeypatch.setattr(agent.config, "ipfs_intake_max_bytes", 1)
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    assert results == [(ORDER, posted(written_by_the_enclave()))]


def test_a_result_txt_of_any_bytes_is_copied_and_pinned_from_its_file(agent, monkeypatch, tmp_path):
    enclave = {**written_by_the_enclave(), "result.txt": b"\xff\xfe not UTF-8"}
    client = Client()
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, enclave=enclave)
    pinned = []
    node.storage.pin_file_deferred = lambda path, name: pinned.append(Path(path).read_bytes()) or utils.unixfs_cid(
        Path(path).read_bytes())
    run(node)
    assert results == [(ORDER, posted(enclave))]
    assert pinned == [b"\xff\xfe not UTF-8"]


@pytest.mark.parametrize("code", ["x", "", "-1", "9" * 3000, "+3", "٣"],
                         ids=["a letter", "empty", "a sign", "3000 digits", "a plus", "an Arabic-Indic digit"])
def test_a_task_code_that_is_no_output_rows_code_raises_nothing(agent, monkeypatch, tmp_path, code):
    text = signed_transaction(ORDER, args=[ORDER, f"v4:{code}:{ORDER}:challenge"])
    client = Client()
    enclave = written_by_the_enclave(transaction=text)
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client, enclave=enclave)
    run(node)
    assert results == [(ORDER, posted(enclave))]


class ResultChain(Chain):
    """Chain with the PoX's result call: _addResultToOrder records (order,
    result) in `sent`; _getOrder answers the statuses of `statuses` in turn,
    the last one after them."""

    def __init__(self, statuses=(OrderStatus.PROCESSING,)):
        self.sent = []
        self.statuses = list(statuses)
        self.functions = self

    def _getOrder(self, order_id):
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return (*super()._getOrder(order_id)[:4], status)

    def _addResultToOrder(self, order_id, result):
        self.sent.append((order_id, result))
        return SimpleNamespace(build_transaction=lambda transaction: transaction)


def sending_node(agent, monkeypatch, tmp_path, receipts=(1,), statuses=(OrderStatus.PROCESSING,), failed=False,
                 challenge=CHALLENGE_TEXT.encode()):
    """(node, chain, log): test_order_run's order_node of the stored
    challenge `challenge` whose results go through the agent's
    add_result_to_order to a ResultChain; the receipts' statuses are
    `receipts` in turn (the last one after them); `log` records each send,
    each order read and each sleep."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, challenge, failed=failed)
    del node.add_result_to_order
    chain = ResultChain(statuses)
    node._EtnyPoXNode__etny = chain
    log = []
    receipts = list(receipts)
    read = chain._getOrder

    def get_order(order_id):
        log.append("read")
        return read(order_id)

    chain._getOrder = get_order

    def receipt(tx_hash, timeout):
        return SimpleNamespace(status=receipts.pop(0) if len(receipts) > 1 else receipts[0])

    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(wait_for_transaction_receipt=receipt))
    node._EtnyPoXNode__dprequest = 7
    node._order_ledger = None
    node.get_transaction_build = lambda existing_nonce=None, fee_fields=None: {}
    node.send_transaction = lambda transaction: log.append("send") or TX_HASH
    monkeypatch.setattr(agent.time, "sleep", lambda seconds: seconds and log.append(("sleep", seconds)))
    return node, chain, log


def test_a_refusal_is_sent_by_add_result_to_order(agent, monkeypatch, tmp_path):
    node, chain, log = sending_node(agent, monkeypatch, tmp_path, challenge=b"not base64 !")
    run(node)
    assert chain.sent == [(ORDER, NOT_BASE64)]
    assert log.count("send") == 1


def test_a_failed_fetch_is_sent_by_add_result_to_order(agent, monkeypatch, tmp_path):
    node, chain, log = sending_node(agent, monkeypatch, tmp_path, failed=True)
    run(node)
    assert chain.sent == [(ORDER, "Error: cannot download files from IPFS")]
    assert log.count("send") == 1


def test_a_send_mined_with_status_0_is_a_failed_send_followed_by_a_wait_and_a_read_of_the_order(
        agent, monkeypatch, tmp_path):
    node, chain, log = sending_node(agent, monkeypatch, tmp_path, receipts=(0, 1))
    assert node.add_result_to_order(ORDER, "v3:x:y") is True
    assert log == ["send", ("sleep", agent.RESULT_SEND_RETRY_SECONDS), "read", "send"]
    assert chain.sent == [(ORDER, "v3:x:y")] * 2


@pytest.mark.parametrize("status", [OrderStatus.CLOSED, OrderStatus.CANCELLED])
def test_an_order_closed_or_cancelled_ends_the_send(agent, monkeypatch, tmp_path, status):
    node, chain, log = sending_node(agent, monkeypatch, tmp_path, receipts=(0,), statuses=(status,))
    assert node.add_result_to_order(ORDER, "v3:x:y") is False
    assert log == ["send", ("sleep", agent.RESULT_SEND_RETRY_SECONDS), "read"]


def test_an_order_read_open_after_a_failed_send_lets_the_send_go_on(agent, monkeypatch, tmp_path):
    """OPEN is what an RPC replica behind the chain answers for an order the
    node saw PROCESSING."""
    node, chain, log = sending_node(agent, monkeypatch, tmp_path, receipts=(0, 1), statuses=(OrderStatus.OPEN,))
    assert node.add_result_to_order(ORDER, "v3:x:y") is True
    assert log == ["send", ("sleep", agent.RESULT_SEND_RETRY_SECONDS), "read", "send"]


@pytest.mark.parametrize("statuses, recorded", [((OrderStatus.CLOSED,), []), ((OrderStatus.PROCESSING,), [7])],
                         ids=["the send ended unconfirmed", "the send confirmed"])
def test_a_request_is_recorded_as_done_only_once_its_result_was_sent(agent, monkeypatch, tmp_path, statuses,
                                                                      recorded):
    node, chain, log = sending_node(agent, monkeypatch, tmp_path, receipts=(0, 1), statuses=statuses, failed=True)
    cached = []
    node.dpreq_cache = SimpleNamespace(add=cached.append)
    run(node)
    assert sorted(set(cached)) == recorded


def test_the_failed_sends_of_one_result_are_bounded(agent, monkeypatch, tmp_path):
    node, chain, log = sending_node(agent, monkeypatch, tmp_path, receipts=(0,))
    with pytest.raises(RuntimeError, match="mined with status 0"):
        node.add_result_to_order(ORDER, "v3:x:y")
    assert log.count("send") == agent.RESULT_SEND_ATTEMPTS
    assert log.count(("sleep", agent.RESULT_SEND_RETRY_SECONDS)) == agent.RESULT_SEND_ATTEMPTS - 1


@pytest.mark.parametrize("value, number", [(5, 5), ("5", 5), ("0" * 78, 0), (2**256 - 1, 2**256 - 1)])
def test_an_authorizations_number_is_a_json_integer_or_ascii_digits(value, number):
    assert gas_ledger.authorization_number(value) == number


@pytest.mark.parametrize("value", [True, 5.0, -1, 2**256, "+5", " 5", "5 ", "1_000", "٥", "1" * 79, "", None])
def test_any_other_number_of_an_authorization_is_refused(value):
    with pytest.raises(ValueError):
        gas_ledger.authorization_number(value)
    record = {"enclave": "0x" + "11" * 20, "keyHash": "0x" + "22" * 32, "cid": "c", "expectedVersion": value,
              "relayNonce": 1, "nonce": 1, "signature": "0x" + "33" * 65}
    with pytest.raises(ValueError):
        gas_ledger.parse_authorization(json.dumps(record))


def test_a_commit_name_whose_relay_nonce_is_no_ascii_digits_sorts_last():
    assert gas_ledger.commit_file_key("esr.commit.k.7.json") == ("k", 7)
    assert gas_ledger.commit_file_key("esr.commit.k.+7.json") == ("~", 0)
    assert gas_ledger.commit_file_key("esr.commit.٧.json") == ("~", 0)
