"""The states a program asks for (order_rows.Wants, ticked by the service of
the order's rows): agent-objects.json states.cases whole, each want taken in
ascending order and answered by the tests of states.casesRule in their
order; a want whose name is not its CID's text, and a state of more bytes
than its root states, are left, said once; a state
object that stands in the bucket is served and not fetched; a want found
while a message's file runs is fetched once the file is in hand, a fetch
that runs ended when one is asked for and begun again after it; a run taken
up with 600 wants counted counts none twice; the listing of a bucket's
names by a prefix (SwiftStreamService.object_names). On rows_net's
stand-ins."""
import json
from types import SimpleNamespace

import order_rows
import swift_stream_service
import utils
from litvm_spec import spec_json
from rows_net import Net, input_row

WANT = order_rows.WANT_PREFIX


def want(net, data, stated=None, served=True, gives=True, canonical=True):
    """A want of the state of the bytes `data`: its name and body in the
    bucket, Kubo serving them where `served` (`stated` its root's size, the
    bytes' own where None; other bytes where not `gives`); the name."""
    cid = utils.unixfs_cid(data)
    body = cid.upper() if not canonical else cid
    if served:
        net.node.kubo[cid] = data
        if stated is not None:
            net.node.stated[cid] = stated
        if not gives:
            net.node.given[cid] = data + b"!"
    net.store.objects[WANT + body] = body.encode()
    return WANT + body


def ticks(net, n=6):
    for _ in range(n):
        net.tick()


def test_each_case_of_the_states_is_answered_by_the_tests_in_their_order(tmp_path, monkeypatch):
    states = spec_json("agent-objects.json")["states"]
    assert len(states["cases"]) == 7
    assert "1,024 names an order" in " ".join(states["rule"]) and order_rows.STATE_NAMES_MAX == 1024
    assert "1,073,741,824 bytes together" in " ".join(states["rule"]) and order_rows.SESSION_BYTES == 1_073_741_824
    for case in states["cases"]:
        net = Net(tmp_path / case["name"])
        net.node.file_max = case["fileMaxBytes"]
        count = case.get("count", len(case["wants"]))
        names = []
        for n in range(count):
            spec = case["wants"][-1] if n == count - 1 else case["wants"][0]
            data = b"state %06d of %s" % (n, case["name"].encode())
            names.append(want(net, data, stated=spec["bytes"], served=spec["served"], gives=spec["givesCid"],
                              canonical=spec["canonical"]))
        ticks(net, 4)
        wants = net.run.rows.wants
        staged = [name for name in names if wants.answers.get(name) == "staged"]
        assert len(staged) == case["expected"]["staged"], case["name"]
        answer_of_last = wants.answers.get(sorted(names)[-1])
        assert answer_of_last == case["expected"]["last"], case["name"]


def test_a_want_whose_name_is_not_its_cids_text_is_left_said_once(tmp_path, caplog):
    net = Net(tmp_path)
    cid = utils.unixfs_cid(b"a state")
    net.node.kubo[cid] = b"a state"
    net.store.objects[WANT + "x" + cid] = cid.encode()
    ticks(net, 4)
    lines = [r.getMessage() for r in caplog.records if "is left" in r.getMessage()]
    assert lines == [f"Order 7: the state {cid!r} it asks for is left: its name is not its CID"]
    assert net.node.stats == [] and f"state.{cid}.enc" not in net.store.objects


def test_a_state_of_more_bytes_than_its_root_states_is_left_and_fetched_once(tmp_path, caplog):
    net = Net(tmp_path)
    data = b"a state whose root states fewer bytes"
    name = want(net, data, gives=False)
    ticks(net)
    cid = utils.unixfs_cid(data)
    assert net.node.fetches == [cid] and f"state.{cid}.enc" not in net.store.objects
    assert net.run.rows.wants.answers[name] == f"left: it holds more than the {len(data)} bytes its root states"
    lines = [r.getMessage() for r in caplog.records if cid in r.getMessage()]
    assert lines == [f"Order 7: the state {cid!r} it asks for is left: it holds more than the {len(data)} bytes its "
                     f"root states"]


def test_a_state_object_in_the_bucket_is_served_and_not_fetched(tmp_path):
    net = Net(tmp_path)
    name = want(net, b"a state the trustedzone wrote")
    cid = name[len(WANT):]
    net.store.objects[f"state.{cid}.enc"] = b"a state the trustedzone wrote"
    ticks(net, 3)
    assert net.node.stats == [] and net.node.fetches == [] and net.run.rows.wants.answers[name] == "staged"


def test_a_want_found_while_a_messages_file_runs_is_fetched_once_the_file_is_in_hand(tmp_path):
    net = Net(tmp_path)
    net.node.hold = True
    message = b"m" * 300_000
    net.node.file(message)
    net.chain.head = 1010
    net.add_input(input_row(0, message), block=1001)
    name = want(net, b"a state asked while the message runs")
    cid = name[len(WANT):]
    ticks(net, 3)
    assert cid not in net.node.stats and len(net.node.held) == 1
    net.node.run_held()
    ticks(net, 2)
    net.node.run_held()
    ticks(net, 2)
    assert net.store.objects[f"state.{cid}.enc"] == b"a state asked while the message runs"


def test_a_state_fetch_that_runs_ends_when_a_messages_file_is_asked_for_and_begins_again_after_it(tmp_path):
    net = Net(tmp_path)
    net.node.hold = True
    name = want(net, b"a state fetched while the session waits")
    cid = name[len(WANT):]
    ticks(net, 2)
    assert len(net.node.held) == 1
    message = b"n" * 300_000
    net.node.file(message)
    net.chain.head = 1010
    net.add_input(input_row(0, message), block=1001)
    ticks(net, 1)
    wants = net.run.rows.wants
    assert wants.running is not None and wants.running.is_set()
    net.node.run_held()
    assert f"state.{cid}.enc" not in net.store.objects
    ticks(net, 2)
    net.node.run_held()
    ticks(net, 3)
    net.node.run_held()
    ticks(net, 2)
    assert net.store.objects.get(f"state.{cid}.enc") == b"a state fetched while the session waits"


def test_a_run_taken_up_with_600_wants_counted_counts_none_twice(tmp_path):
    net = Net(tmp_path)
    names = [want(net, b"counted %d" % n) for n in range(600)]
    counted = {order_rows.want_key(name): order_rows.WANT_STAGED for name in names}
    (tmp_path / order_rows.WANTS_FILE).write_text(json.dumps({"wants": counted, "bytes": 600 * 9}))
    net.run = net.run_of()
    more = [want(net, b"new %d" % n) for n in range(500)]
    ticks(net, 4)
    wants = net.run.rows.wants
    assert len(wants.wants) == 1024
    assert net.node.stats and not set(net.node.stats) & {n[len(WANT):] for n in names}
    assert sum(1 for name in more if wants.answers.get(name) == "staged") == 424
    assert sum(1 for name in more if wants.answers.get(name) == "left: past 1,024 names") == 76
    kept = json.loads((tmp_path / order_rows.WANTS_FILE).read_text())
    assert len(kept["wants"]) == 1024
    assert order_rows.wants_of(json.dumps(kept).encode()) is not None
    assert order_rows.wants_of(b'{"wants": {"x": "staged"}, "bytes": 0}') is None


def test_object_names_lists_a_buckets_names_by_their_prefix_up_to_its_bound():
    service = swift_stream_service.SwiftStreamService.__new__(swift_stream_service.SwiftStreamService)
    asked = []

    def list_objects(bucket, prefix=None, recursive=False):
        asked.append((bucket, prefix, recursive))
        return iter([SimpleNamespace(object_name=f"{prefix}{n}") for n in range(5)])
    service.client = SimpleNamespace(list_objects=list_objects)
    assert service.object_names("bucket", "state.want.", 3) == ["state.want.0", "state.want.1", "state.want.2"]
    assert asked == [("bucket", "state.want.", True)]
