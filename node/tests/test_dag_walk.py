"""The agent's count of the bytes of a DAG Kubo holds (utils.Storage.
local_size, the walk of its blocks, Storage._walk_blocks) and the reader of
a dag-pb block's links (utils.dag_pb_links).

From the root each CID is asked once: a raw block by block/stat, whose Size
it counts, a dag-pb block by block/get, whose bytes it counts and whose
links the reader gives; every call carries offline=true and Kubo's timeout
of what is left of the walk's bound; a block Kubo does not hold counts
nothing and is not followed. The DAG is not read (DagNotRead) where a
block's codec is neither raw nor dag-pb, a dag-pb block passes
WALK_BLOCK_MAX_BYTES or is refused by the reader, Kubo answers another
error, the walk would ask more than WALK_MAX_BLOCKS CIDs, or its bound in
time passes; it ends with a count above `most` once the count passes it.

Kubo here is the stand-in of dag_blocks (block/stat and block/get over real
blocks with their CIDs, as Kubo 0.43.1 answered them; it raises for a
files/stat that carries with-local). The many-links trees
(dag_blocks.many_links_tree) are built as real blocks. The suite runs no
Kubo.
Each test runs the agent's function on the real clock, the constants set
small where a time or a count is the clause. The same on Windows and on
POSIX."""
import logging
import threading
import time

import pytest

import utils
from dag_blocks import Blocks, BlockKubo, content, file_dag, many_links_tree, field, varint
from utils import DagNotRead, Storage, dag_pb_links

LOGGER = logging.getLogger("dag-walk")
FAR = 1 << 62


def walking_storage(kubo):
    """A connected Storage built without __init__ whose Kubo is `kubo`."""
    storage = Storage.__new__(Storage)
    storage.logger = LOGGER
    storage.connected = True
    storage._api_call = kubo
    return storage


def count(kubo, root, seconds=10.0, most=FAR, known=None):
    return walking_storage(kubo).local_size(root, time.monotonic() + seconds, most, known)


def walk_threads():
    return [thread for thread in threading.enumerate() if thread.name.startswith("walk-")]


# ------------------------------------------------------------- the reader

def test_the_reader_takes_links_before_the_data_and_after_it():
    blocks = Blocks()
    leaf = blocks.raw(b"a")
    for data_first in (False, True):
        node = blocks.node([("n", leaf), ("m", leaf)], data_first=data_first)
        assert dag_pb_links(blocks.blocks[node]) == [leaf, leaf]
    assert dag_pb_links(field(1, 2, b"\x08\x01")) == []


def test_the_reader_takes_a_cidv0_link_and_a_cidv1_link():
    blocks = Blocks()
    v0 = blocks.node([], v0=True)
    v1 = blocks.raw(b"b")
    assert v0.startswith("Qm") and len(v0) == 46 and v1.startswith("b")
    node = blocks.node([("zero", v0), ("one", v1)])
    assert dag_pb_links(blocks.blocks[node]) == [v0, v1]


def refused_blocks():
    """Ten shapes of a dag-pb block the reader refuses."""
    blocks = Blocks()
    a = blocks.raw(b"a")
    hash_of = blocks.binary[a]
    data = field(1, 2, b"\x08\x01")
    return {
        "an empty block": b"",
        "links on both sides of the data": field(2, 2, field(1, 2, hash_of)) + data + field(2, 2, field(1, 2, hash_of)),
        "the data twice": data + data,
        "a field 3": field(3, 0, varint(1)),
        "a link without a hash": field(2, 2, field(2, 2, b"n")),
        "a link whose name precedes its hash": field(2, 2, field(2, 2, b"n") + field(1, 2, hash_of)),
        "a hash followed by one more byte": field(2, 2, field(1, 2, hash_of + b"\x00")),
        "a hash that is no CID": field(2, 2, field(1, 2, b"\x05abc")),
        "a length past the bytes left": b"\x12\x7f\x0a",
        "a varint of eleven bytes": b"\x80" * 11,
    }


@pytest.mark.parametrize("shape", list(refused_blocks()))
def test_the_reader_refuses_every_other_block(shape):
    with pytest.raises(ValueError):
        dag_pb_links(refused_blocks()[shape])


# ------------------------------------------------------ the many-links trees

@pytest.mark.parametrize("levels, calls", [(2, 3), (3, 4)], ids=["two levels", "a third level"])
def test_a_tree_whose_directories_link_one_child_three_times_is_counted_in_one_call_a_block(levels, calls):
    blocks = Blocks()
    root = many_links_tree(blocks, levels)
    kubo = BlockKubo(blocks)
    begun = time.monotonic()
    assert count(kubo, root) == sum(blocks.size(cid) for cid in blocks.blocks)
    assert time.monotonic() - begun < 1.0
    assert len(kubo.calls) == calls == len(blocks.blocks)
    assert len(kubo.block_calls("block/stat")) == 1 and len(kubo.block_calls("block/get")) == calls - 1
    assert all(params["offline"] == "true" and "timeout" in params for _, _, params in kubo.calls)


def test_a_tree_held_in_part_counts_the_blocks_held_that_are_reached_through_blocks_held():
    blocks = Blocks()
    leaves = [blocks.raw(content(f"leaf {i}", 1000 + i)) for i in range(4)]
    left = blocks.node([("a", leaves[0]), ("b", leaves[1])], data=b"\x08\x02")
    right = blocks.node([("c", leaves[2]), ("d", leaves[3])], data=b"\x08\x02")
    root = blocks.node([("left", left), ("right", right)])
    held = {root, left, leaves[0], leaves[2], leaves[3]}
    kubo = BlockKubo(blocks, held)
    assert count(kubo, root) == blocks.size(root) + blocks.size(left) + blocks.size(leaves[0])
    assert count(kubo, root) == blocks.counted(root, held)
    asked = {cid for _, cid, _ in kubo.calls}
    # The two blocks held below the block not held are asked nothing.
    assert asked == {root, left, right, leaves[0], leaves[1]}
    assert all(params["offline"] == "true" and float(params["timeout"].rstrip("s")) > 0 for _, _, params in kubo.calls)


# -------------------------------------------------------------- the bounds

def wide_file(blocks, leaves=40, leaf_bytes=1000):
    return file_dag(blocks, "wide", leaves, leaf_bytes)


def test_a_count_past_most_ends_the_walk_within_walk_reads_further_calls():
    blocks = Blocks()
    root = wide_file(blocks, 100, 1000)
    kubo = BlockKubo(blocks)
    most = blocks.size(root) + 4_500
    answer = count(kubo, root, most=most)
    assert answer > most
    # The root and five leaves pass `most`; at most WALK_READS - 1 more calls
    # stood when the count passed it.
    assert len(kubo.calls) <= 1 + 5 + Storage.WALK_READS - 1 < len(blocks.blocks)


def test_a_dag_of_more_cids_than_walk_max_blocks_is_not_read(monkeypatch):
    monkeypatch.setattr(Storage, "WALK_MAX_BLOCKS", 10)
    for leaves, read in ((9, True), (10, False)):
        blocks = Blocks()
        root = wide_file(blocks, leaves, 100)
        kubo = BlockKubo(blocks)
        if read:
            assert count(kubo, root) == blocks.size(root) + 900
        else:
            with pytest.raises(DagNotRead, match="more than 10 blocks"):
                count(kubo, root)
            assert kubo.block_calls() == [root]


def test_a_dag_cbor_root_is_not_read_with_no_call_and_a_dag_cbor_link_ends_the_walk():
    blocks = Blocks()
    cbor = blocks.cbor(b"\xa1\x61t\x01")
    root = blocks.node([("c", cbor), ("r", blocks.raw(b"r"))])
    kubo = BlockKubo(blocks)
    with pytest.raises(DagNotRead, match="codec 0x71"):
        count(kubo, cbor)
    assert kubo.calls == []
    with pytest.raises(DagNotRead, match="codec 0x71"):
        count(kubo, root)
    assert kubo.block_calls() == [root]


def test_a_dag_pb_block_one_byte_past_its_bound_is_not_read_and_no_more_of_it_is_read(monkeypatch):
    monkeypatch.setattr(Storage, "WALK_BLOCK_MAX_BYTES", 300)
    blocks = Blocks()
    leaf = blocks.raw(b"x" * 10)
    at = blocks.node([("a", leaf)], size=300)
    past = blocks.node([("b", leaf)], size=301)
    assert blocks.size(at) == 300 and blocks.size(past) == 301
    kubo = BlockKubo(blocks)
    assert count(kubo, at) == 310
    with pytest.raises(DagNotRead, match="more than 300 bytes"):
        count(kubo, past)
    assert kubo.answers[-1].given == 301 and kubo.answers[-1].closed


@pytest.mark.parametrize("error", ["context canceled", "merkledag: not a dag-pb node"])
def test_an_error_kubo_answers_other_than_a_block_not_held_is_not_read(error):
    blocks = Blocks()
    leaf = blocks.raw(b"y")
    root = blocks.node([("y", leaf)])
    kubo = BlockKubo(blocks)
    kubo.errors[leaf] = error
    with pytest.raises(DagNotRead, match=error.split(":")[0]):
        count(kubo, root)


@pytest.mark.parametrize("size", [-1, "3", True, 3.0, None], ids=["negative", "text", "bool", "float", "none"])
def test_a_block_stat_answer_with_no_whole_size_is_not_read(size):
    blocks = Blocks()
    leaf = blocks.raw(b"z")
    root = blocks.node([("z", leaf)])
    kubo = BlockKubo(blocks)
    kubo.sizes[leaf] = size
    with pytest.raises(DagNotRead, match="names no size"):
        count(kubo, root)


def test_a_walk_whose_calls_wait_ends_once_its_bound_has_passed_within_one_calls_time():
    blocks = Blocks()
    root = wide_file(blocks, 64, 100)
    kubo = BlockKubo(blocks)
    kubo.seconds = 0.2
    begun = time.monotonic()
    with pytest.raises(DagNotRead):
        count(kubo, root, seconds=0.5)
    assert 0.5 <= time.monotonic() - begun < 0.5 + 0.2 + 0.2
    assert all(float(params["timeout"].rstrip("s")) <= 0.5 for _, _, params in kubo.calls)
    assert walk_threads() == []


def test_at_most_walk_reads_calls_stand_at_once_and_no_thread_outlives_the_walk():
    blocks = Blocks()
    root = wide_file(blocks, 40, 100)
    kubo = BlockKubo(blocks)
    kubo.seconds = 0.05
    assert count(kubo, root) == sum(blocks.size(cid) for cid in blocks.blocks)
    assert kubo.most_standing == Storage.WALK_READS
    assert walk_threads() == []


def test_a_walk_that_ends_early_waits_for_its_calls_in_flight():
    blocks = Blocks()
    root = wide_file(blocks, 40, 100)
    kubo = BlockKubo(blocks)
    kubo.seconds = 0.2
    kubo.errors[blocks.children[root][0]] = "context canceled"
    with pytest.raises(DagNotRead):
        count(kubo, root)
    assert kubo.standing == 0 and walk_threads() == []


def test_the_raw_blocks_known_are_counted_with_no_call_and_the_walk_adds_its_own():
    blocks = Blocks()
    root = wide_file(blocks, 10, 100)
    kubo = BlockKubo(blocks)
    known = {}
    whole = count(kubo, root, known=known)
    leaves = blocks.children[root]
    assert set(known) == set(leaves) and all(known[cid] == 100 for cid in leaves)
    kubo.calls.clear()
    assert count(kubo, root, known=known) == whole
    assert kubo.block_calls() == [root]
