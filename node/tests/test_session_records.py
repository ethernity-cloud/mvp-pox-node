"""The rows that carry records, and a plain task's rows (order_rows.Service,
records_of, record_why, commit_of, ticked by order_run.Run): the vector
withCommits whole (its records, their state objects, the calldata of
addOutputWithCommits, the table's figure); the record form's cases of
session-commits.json whole; a row of sixteen first commits goes at the
table's figure; a .commits the store does not answer for is not sent and
not read as absent; one outside its form holds its row and those behind it
back, said once and read again; a state object not there holds its row
back, one whose bytes do not give its CID is not pinned, read again, and
the row goes; a plain task with one save, with three rows, with a row that
is no save: each send in order, then the result; a plain task whose row's
send is out when transaction.call comes: the result after it. On rows_net's
stand-ins with the real queue."""
import hashlib
import json
from collections import OrderedDict
from pathlib import Path

from web3 import Web3

import order_rows
import order_run
import pox_client
import sends
import utils
from litvm_spec import spec_json
from rows_net import Net, gas_words
from test_order_run_tick import ORDER

NODE = Path(__file__).resolve().parents[1]


def fold_records():
    """session-commits.json fold.records, each with the bytes of its state
    object (fold.recordsRule: the cid of record i the raw CIDv1 of
    "fold <i>")."""
    records = spec_json("session-commits.json")["fold"]["records"]
    for index, record in enumerate(records):
        assert utils.unixfs_cid(b"fold %d" % index) == record["cid"]
    return records


def compact(records):
    return json.dumps(records, separators=(",", ":")).encode()


def until(net, done, ticks=80, mine=True):
    for _ in range(ticks):
        if done():
            return True
        net.tick(mine=mine)
    return done()


def stage_saves(net, position, indices, data=None):
    """The row at `position` carrying the fold records `indices`, their
    state objects in the bucket; the records."""
    records = [fold_records()[i] for i in indices]
    for i in indices:
        net.store.objects[f"state.{fold_records()[i]['cid']}.enc"] = b"fold %d" % i
    net.stage(position, data=data, commits=compact(records))
    return records


def mined(net):
    return [(t["name"], net.signed.get(bytes(list(net.decoded(t).values())[1])) if t["name"] != "_addResultToOrderV2"
             else None) for t in net.chain.mined if t["status"] == 1]


def test_the_vector_with_commits_is_read_sent_and_given_its_tables_figure():
    v = spec_json("agent-objects.json")["vectors"]["withCommits"]
    records, why = order_rows.records_of(v["commitsObject"].encode())
    assert why is None and len(records) == 2 and len(v["commitsObject"].encode()) == 972
    assert [order_rows.STATE_OBJECT.format(cid=r["cid"]) for r in records] == v["stateObjects"]
    pox = Web3().eth.contract(abi=json.loads((NODE / "docker" / "pox.abi").read_text()))
    chain = order_run.OrderChain(None, pox, None, None, v["orderId"])
    order, row, signature, commits = v["calldata"]["args"]
    call = chain.output_commits_call(bytes.fromhex(row[2:]), bytes.fromhex(signature[2:]),
                                     [order_rows.commit_of(r) for r in records])
    assert call._encode_transaction_data() == v["calldata"]["data"]
    assert [list(c) for c in (order_rows.commit_of(r) for r in records)] == [
        [Web3.to_checksum_address(c[0]), bytes.fromhex(c[1][2:]), c[2], bytes.fromhex(c[3][2:]), c[4],
         bytes.fromhex(c[5][2:])] for c in commits]
    table = pox_client.gas_table_of(1, *gas_words("any").values())
    figure = sends.table_figure(table, "row", records=records)
    assert figure == int(v["tableGas"]) == 500_000
    assert sends._Send(None, "row", None, None, None, None, sends.Table(figure), False, 0, 0, 0).limit(300_000) == \
        500_000
    texts = {o["name"]: o["text"] for o in spec_json("session-commits.json")["steps"]["withCommits"]["stateObjects"]}
    assert all(utils.unixfs_cid(texts[name].encode()) == r["cid"] for name, r in zip(v["stateObjects"], records))
    assert spec_json("agent-objects.json")["output"]["agentBounds"]["commits"] == order_rows.COMMITS_BOUND
    assert list(spec_json("session-commits.json")["record"]["fields"]) == list(order_rows.RECORD_FIELDS)


def form_cases():
    cases = spec_json("session-commits.json")["record"]["formCases"]["cases"]
    named = {c["name"]: c for c in cases}
    sdk = json.loads(named["the SDK's form"]["text"], object_pairs_hook=OrderedDict)
    padded = OrderedDict(sdk, pad="x" * 1_100_000)
    unowned = OrderedDict(sdk)
    unowned["owned"], unowned["callerUsed"] = False, "p" * 100_000
    built = {"extra member of 1.1 MB": padded, "callerUsed of 100,000 characters, unowned": unowned}
    for case in cases:
        text = case.get("text") or json.dumps(built[case["name"]], separators=(",", ":"))
        assert hashlib.sha256(text.encode()).hexdigest() == case["sha256"], case["name"]
        yield case, text


def test_each_case_of_the_record_form_is_read_by_its_first_failing_test():
    count = 0
    for case, text in form_cases():
        records, why = order_rows.records_of(b"[" + text.encode() + b"]")
        expected = None if case["verifies"] or case["fails"] == "signer" else case["fails"]
        found = None if why is None else why.split("(", 1)[1].rstrip(")")
        assert found == expected, case["name"]
        count += 1
    assert count == len(spec_json("session-commits.json")["record"]["formCases"]["cases"]) >= 28


def test_a_commits_object_outside_its_form_is_named_by_its_rule():
    record = fold_records()[0]
    assert order_rows.records_of(b"{}")[1] == "it is no JSON array"
    assert order_rows.records_of(b"[]")[1] == "it holds 0 records, not 1 to 16"
    assert order_rows.records_of(compact([record] * 17))[1] == "it holds 17 records, not 1 to 16"
    assert order_rows.records_of(b"\xff")[1] == "it is no JSON"
    assert order_rows.records_of(b"[NaN]")[1] == "it is no JSON"
    other = dict(record, cid=record["cid"].upper())
    assert order_rows.records_of(compact([other]))[1] == "its record 0 is outside the record form (cid)"
    version = compact([dict(record, expectedVersion=0)]).replace(b'"expectedVersion":0', b'"expectedVersion":0e0')
    assert order_rows.records_of(version)[0][0]["expectedVersion"] == 0
    assert order_rows.cid_pointer("Qm" + "1" * 44) is None and order_rows.cid_pointer(record["cid"])[0] == 2


def test_a_row_of_sixteen_first_commits_goes_at_the_tables_figure(tmp_path):
    net = Net(tmp_path)
    stage_saves(net, 0, range(16))
    sixteen = [dict(fold_records()[i], expectedVersion=0, previous="") for i in range(16)]
    net.store.objects["session.output.0.commits"] = compact(sixteen)
    assert until(net, lambda: len(net.session.outputs) == 1)
    table = pox_client.gas_table_of(1, *gas_words().values())
    figure = sends.table_figure(table, "row", records=sixteen)
    assert [t["gas"] for t in net.chain.handed if t["name"] == "addOutputWithCommits"] == [figure]
    assert figure == table.gRow + 16 * table.gCommitInRow + 16 * table.gKeyFirst > 50_000
    assert len(net.node.pins) == 16


def test_a_commits_object_the_store_does_not_answer_for_is_not_sent_and_not_read_as_absent(tmp_path):
    net = Net(tmp_path)
    stage_saves(net, 0, [0])
    net.node.unanswered.add("session.output.0.commits")
    for _ in range(4):
        net.tick()
    assert net.chain.handed == [] and net.queue.status(f"row:{ORDER}:0") is None
    net.node.unanswered.clear()
    assert until(net, lambda: len(net.session.outputs) == 1)
    assert [t["name"] for t in net.chain.handed] == ["addOutputWithCommits"]


def test_a_commits_object_outside_its_form_holds_its_row_and_those_behind_back_said_once(tmp_path, caplog):
    net = Net(tmp_path)
    records = stage_saves(net, 0, [0, 1])
    net.stage(1)
    net.store.objects["session.output.0.commits"] = compact([dict(records[0], owned="yes")])
    for _ in range(4):
        net.tick()
    assert net.chain.handed == []
    lines = [r.getMessage() for r in caplog.records if "outside its form" in r.getMessage()]
    assert lines == ["Order 7: its session.output.0.commits is outside its form (its record 0 is outside the record "
                     "form (owned)); its row and those behind it wait, and it is read again at each tick"]
    net.store.objects["session.output.0.commits"] = compact(records)
    assert until(net, lambda: len(net.session.outputs) == 2)
    assert [t["name"] for t in net.sent("addOutputWithCommits") + net.sent("addOutput")] == [
        "addOutputWithCommits", "addOutput"]


def test_a_state_object_not_there_holds_its_row_and_one_of_other_bytes_is_not_pinned_and_the_row_goes(
        tmp_path, caplog):
    net = Net(tmp_path)
    records = stage_saves(net, 0, [0, 2])
    missing = f"state.{records[1]['cid']}.enc"
    held = net.store.objects.pop(missing)
    for _ in range(3):
        net.tick()
    assert net.chain.handed == []
    assert any(f"its output row 0 waits: its {missing} is not in the bucket" in r.getMessage()
               for r in caplog.records)
    net.store.objects[missing] = held + b"!"
    net.tick(mine=False)
    reads = net.store.reads.count(missing)
    for _ in range(2):
        net.tick(mine=False)
    assert net.store.reads.count(missing) == reads + 2
    assert until(net, lambda: len(net.session.outputs) == 1)
    assert [cid for cid, _ in net.node.pins] == [records[0]["cid"]]
    assert [r.getMessage() for r in caplog.records if "do not give" in r.getMessage()] == [
        f"Order 7: the bytes of its {missing} do not give {records[1]['cid']}; it is not pinned and is read again "
        f"at each tick, and its row is sent"]


def test_a_plain_task_with_one_save_sends_it_with_its_records_and_then_the_result(tmp_path):
    net = Net(tmp_path, session=False)
    stage_saves(net, 0, [0])
    net.finish(1)
    end = None
    for _ in range(80):
        end = net.tick(mine=True)
        if end is not None:
            break
    assert end.kind == order_run.POSTED
    assert mined(net) == [("addOutputWithCommits", 0), ("_addResultToOrderV2", None)]
    assert [cid for cid, _ in net.node.pins] == [fold_records()[0]["cid"]]


def test_a_plain_task_with_three_rows_one_of_them_no_save_sends_each_in_order_then_the_result(tmp_path):
    net = Net(tmp_path, session=False)
    stage_saves(net, 0, [0, 2])
    net.stage(1, data=b"the program's output that is no save")
    stage_saves(net, 2, [4])
    net.finish(3)
    end = None
    for _ in range(100):
        end = net.tick(mine=True)
        if end is not None:
            break
    assert end.kind == order_run.POSTED
    assert mined(net) == [("addOutputWithCommits", 0), ("addOutput", 1), ("addOutputWithCommits", 2),
                          ("_addResultToOrderV2", None)]


def test_a_plain_tasks_row_out_when_transaction_call_comes_goes_before_the_result(tmp_path):
    net = Net(tmp_path, session=False)
    stage_saves(net, 0, [0])
    net.tick(mine=False)
    net.tick(mine=False)
    assert net.queue.status(f"row:{ORDER}:0").state == sends.OUT
    net.finish(1)
    for _ in range(3):
        net.tick(mine=False)
    assert net.queue.status(net.run.result_key) is None
    end = None
    for _ in range(80):
        end = net.tick(mine=True)
        if end is not None:
            break
    assert mined(net) == [("addOutputWithCommits", 0), ("_addResultToOrderV2", None)]
