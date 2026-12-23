"""A whole order with rows on the suite's stand-ins (rows_net: the chain
stand-in, the real queue of sends, the run of the order and the service of
its rows), the agent's process ended and started again once in the middle:
a session with input rows of both kinds, its answers, a step of 2 records
and one of 40 (two save rows of 16, then its answer with 8), its close, the
process ended while its files run and between a row's send and its
receipt; a plain task with a save, the process ended between the save's
send and its receipt. The same rows stand on the chain in their order,
each sent once, every object pinned once, no file staged twice, and the
run's file read back at each start."""
import json
from collections import Counter

import order_rows
import order_run
import sends
import utils
from litvm_spec import spec_json
from rows_net import Net, input_row, pointer_of
from test_order_run_tick import ORDER


def record(i):
    """A record of the form for a key of its own, its state object the bytes
    b"state <i>"."""
    base = spec_json("session-commits.json")["fold"]["records"][0]
    return dict(base, keyHash="0x%064x" % (i + 1), cid=utils.unixfs_cid(b"state %d" % i), expectedVersion=0,
                previous="")


def stage_records(net, position, ack, records, data=None):
    for r in records:
        i = int(r["keyHash"], 16) - 1
        net.store.objects[f"state.{r['cid']}.enc"] = b"state %d" % i
    return net.stage(position, ack=ack, data=data, commits=json.dumps(records, separators=(",", ":")).encode())


def until(net, done, ticks=120, mine=True):
    for _ in range(ticks):
        if done():
            return True
        net.tick(mine=mine)
    return done()


def end_of(net, ticks=160):
    for _ in range(ticks):
        end = net.tick(mine=True)
        if end is not None:
            return end
    return None


def rows_mined(net):
    return [bytes(list(net.decoded(t).values())[1]) for t in net.chain.mined
            if t["status"] == 1 and t["name"] in ("addOutput", "addOutputWithCommits")]


def name_of(data):
    kind, digest = pointer_of(data)
    return f"session.input.{kind}.{digest.hex()}"


def test_a_session_of_both_kinds_of_inputs_its_steps_and_its_close_across_a_restart_lands_each_row_once(tmp_path):
    net = Net(tmp_path)
    queue_file = str(tmp_path / "sends_31337.json")
    net.queue.take_up(queue_file)
    net.node.hold = True
    net.chain.head = 1010
    messages = [b"a small message", b"L" * 300_000, b"a second small message"]
    for position, data in enumerate(messages):
        net.node.file(data)
        net.add_input(input_row(position, data), block=1001 + position)
    net.tick()
    assert len(net.node.held) == 2
    state = net.restart(queue_file)
    assert state["inputs"]["staged"] == "0" and net.run.state["inputs"] == state["inputs"]
    net.node.hold = False
    assert until(net, lambda: all(name_of(d) in net.store.objects for d in messages), mine=False)
    records = [record(i) for i in range(42)]
    rows = [net.stage(0, ack=0, data=b"the answer to message 0"),
            stage_records(net, 1, 1, records[:2], data=b"the answer to message 1")]
    assert until(net, lambda: net.queue.status(f"row:{ORDER}:1") is not None
                 and net.queue.status(f"row:{ORDER}:1").state == sends.OUT, mine=False)
    state = net.restart(queue_file)
    assert state["rows"]["next"] == 2 and state["inputs"]["acked"] == "3"
    rows += [stage_records(net, 2, order_rows.NO_ACK, records[2:18]),
             stage_records(net, 3, order_rows.NO_ACK, records[18:34]),
             stage_records(net, 4, 2, records[34:], data=b"the answer to message 2")]
    net.add_input(b"\x02" + ORDER.to_bytes(8, "big"))
    net.finish(5)
    end = end_of(net)
    assert end is not None and end.kind == order_run.POSTED
    assert [row for _, row in net.session.outputs] == rows == rows_mined(net)
    assert [t["name"] for t in net.chain.mined if t["status"] == 1][-1] == "_addResultToOrderV2"
    pins = Counter(cid for cid, _ in net.node.pins)
    assert len(pins) == 3 + 42 and set(pins.values()) == {1}
    assert Counter(net.node.puts) == Counter({name_of(d): 1 for d in messages})
    assert sorted(net.node.removes) == sorted(name_of(d) for d in messages)
    assert order_run.read_run(str(net.run_file), ORDER, net.network.contract_address)["end"][0] == order_run.POSTED


def test_a_plain_task_with_a_save_across_a_restart_between_its_send_and_its_receipt_lands_it_once(tmp_path):
    net = Net(tmp_path, session=False)
    queue_file = str(tmp_path / "sends_31337.json")
    net.queue.take_up(queue_file)
    row = stage_records(net, 0, order_rows.NO_ACK, [record(0)])
    assert until(net, lambda: net.queue.status(f"row:{ORDER}:0") is not None
                 and net.queue.status(f"row:{ORDER}:0").state == sends.OUT, mine=False)
    state = net.restart(queue_file)
    assert state["rows"]["next"] == 1
    net.finish(1)
    end = end_of(net)
    assert end is not None and end.kind == order_run.POSTED
    assert rows_mined(net) == [row] and [r for _, r in net.session.outputs] == [row]
    assert [t["name"] for t in net.chain.mined if t["status"] == 1] == ["addOutputWithCommits", "_addResultToOrderV2"]
    assert [cid for cid, _ in net.node.pins] == [record(0)["cid"]]
