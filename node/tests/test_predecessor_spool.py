"""The spool of a predecessor's input (etny-node.py
__fetch_predecessor_input, predecessor_spool_lock;
utils.remove_stagings_beside): a successor order's spool thread and its
replay staging thread spool inputs of one predecessor, the same seq among
them, at the same time. Each spool's steps in the spool's directory hold
the lock, so the second waits while the first checks its copy, its removal
of the stagings beside the spool path never meets the first's staging, and
it answers the spool the first wrote without checking the input again. The
lock is not held while the input is fetched. Driven on
test_rows_and_records's node, whose Kubo holds the input pinned and whose
cache names it; the digest check of the first spool waits on an event of
the test. What it shows is the same on Windows and on POSIX."""
import hashlib
import os
import threading

import utils
from test_rows_and_records import BLOB, GOOD, ORDER, PREDECESSOR, agent, node_on  # noqa: F401


def test_two_threads_that_spool_one_seq_spool_it_once_and_neither_removes_the_others_staging(
        agent, monkeypatch, tmp_path):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    node._EtnyPoXNode__order_handover = {"order_id": ORDER, "predecessor": {"do_req": 0, "order": PREDECESSOR}}
    node._EtnyPoXNode__pox_is_12 = True
    row = agent.replay.parse_input_row(f"v1:1:{PREDECESSOR}:{GOOD}:{hashlib.sha256(BLOB).hexdigest()}")
    spool = agent.replay.spooled_input_path(node.orders_dir(), ORDER, 1)
    checked, checking, release = [], threading.Event(), threading.Event()
    digest_matches = agent.replay.digest_matches

    def first_check_waits(path, sha256):
        checked.append(path)
        if len(checked) == 1:
            checking.set()
            release.wait(30)
        return digest_matches(path, sha256)

    monkeypatch.setattr(agent.replay, "digest_matches", first_check_waits)
    answers = {}

    def spooling(name):
        return threading.Thread(target=lambda: answers.__setitem__(
            name, node._EtnyPoXNode__fetch_predecessor_input(ORDER, row)), daemon=True)

    first, second = spooling("spool thread"), spooling("replay staging thread")
    first.start()
    assert checking.wait(30)
    second.start()
    second.join(0.5)
    try:
        assert second.is_alive()
        stagings = [name for name in os.listdir(os.path.dirname(spool)) if name.endswith(utils.UNPACKING_SUFFIX)]
        assert len(stagings) == 1 and not os.path.exists(spool)
    finally:
        release.set()
        first.join(30)
        second.join(30)
    assert answers == {"spool thread": spool, "replay staging thread": spool}
    assert len(checked) == 1
    with open(spool, "rb") as handle:
        assert handle.read() == BLOB
    assert [name for name in os.listdir(os.path.dirname(spool))] == ["1"]


def test_the_spools_lock_is_not_held_while_the_input_is_fetched_and_the_get_carries_its_bounds(
        agent, monkeypatch, tmp_path):
    node, kubo, store = node_on(agent, monkeypatch, tmp_path)
    node._EtnyPoXNode__order_handover = {"order_id": ORDER, "predecessor": {"do_req": 0, "order": PREDECESSOR}}
    node._EtnyPoXNode__pox_is_12 = True
    row = agent.replay.parse_input_row(f"v1:1:{PREDECESSOR}:{GOOD}:{hashlib.sha256(BLOB).hexdigest()}")
    fetching, release, gets = threading.Event(), threading.Event(), []

    def download(cid, kind, made=None, timed_out=None, deadline=None, limit=None):
        gets.append((deadline, limit))
        fetching.set()
        release.wait(30)
        raise utils.BoundReached(cid, limit.refusal)

    monkeypatch.setattr(node.storage, "download", download)
    answers = []
    thread = threading.Thread(target=lambda: answers.append(node._EtnyPoXNode__fetch_predecessor_input(ORDER, row)),
                              daemon=True)
    thread.start()
    try:
        assert fetching.wait(30)
        assert agent.predecessor_spool_lock.acquire(timeout=5)
        agent.predecessor_spool_lock.release()
    finally:
        release.set()
        thread.join(30)
    assert answers == [False]
    deadline, limit = gets[0]
    assert 0 < deadline - agent.time.monotonic() <= agent.ORDER_START_SECONDS
    assert limit.bound == agent.ORDER_DATA_MAX_BYTES
