"""utils.unixfs_cid and Storage: content is named by the CID Kubo's `add
--cid-version=1 --raw-leaves` gives it with the default 256 KiB chunker, which
Storage.add_bytes_raw passes, computed from the bytes (bloxberg testnet order
2011: a 1 MiB result was published under its raw CID, which Kubo, storing it
in four blocks, did not use). No daemon: the API is a stand-in that records its
calls."""
import logging

import pytest

import utils
from utils import BLOCK_SIZE, LINKS_PER_NODE, Storage, unixfs_cid, unixfs_file_cid


def pattern(n):
    """The first n bytes of the byte values 0..250 repeated: the files Kubo
    0.36.0 and 0.42.0 named the CIDs below, through `add --cid-version=1
    --raw-leaves`, with the default chunker and with the chunker passed."""
    unit = bytes(range(251))
    return (unit * (n // len(unit) + 1))[:n]


def storage_recording():
    storage = Storage.__new__(Storage)
    storage.logger = logging.getLogger("test")
    storage.connected = True
    storage.calls = []

    def api_call(command, params=None, files=None, **kwargs):
        storage.calls.append((command, params))
        return {"Hash": "bafkreiaaaa"}
    storage._api_call = api_call
    return storage


def test_content_up_to_one_block_is_named_by_its_raw_cid():
    content = pattern(BLOCK_SIZE)
    assert BLOCK_SIZE == 262144
    assert unixfs_cid(content) == Storage.cidv1_raw(content) == "bafkreibruh455iawsviqslif5c7uurdcfdemh22mtnytyzvnzn75kpejxy"


def test_content_above_one_block_is_named_by_its_unixfs_root():
    assert unixfs_cid(pattern(BLOCK_SIZE + 1)) == "bafybeiexg2oqkfnj56l7fcmawswqbijt5shq4b5rg6a546uwpkqqzwjioi"
    assert unixfs_cid(pattern(648000)) == "bafybeicnawjqvxvtindqftaj5acjkqb6lh5sove2uqkdrzjkwooypl56zu"
    assert unixfs_cid(pattern(1048576)) == "bafybeiedpcapwld4tkgtzwahfofgn4wex5ryysf4se6hwpmlrsh4ntnrau"
    assert unixfs_cid(pattern(2621440)) == "bafybeichq3thyi62tokqze6l4467yvja3nw7w34y7w52vn6h7lyo7qgxoy"


def test_more_blocks_than_a_node_links_make_a_second_level():
    """184330 bytes in 1 KiB blocks are 181 leaves: 174 under one node and 7
    under another, both under the root (Kubo, chunker=size-1024)."""
    assert unixfs_cid(pattern(184330), block_size=1024) == "bafybeids2yxkrcqqq6cpa7lgs6hv5xpsfn2bctwvljcrq73hhhzhszxkvy"


@pytest.mark.parametrize("size", [0, 1, 4, 5, 4 * LINKS_PER_NODE, 4 * LINKS_PER_NODE + 1,
                                  4 * LINKS_PER_NODE * LINKS_PER_NODE, 4 * LINKS_PER_NODE * LINKS_PER_NODE + 1,
                                  2 * 4 * LINKS_PER_NODE * LINKS_PER_NODE + 3])
def test_a_files_cid_read_in_blocks_is_the_cid_of_its_bytes(tmp_path, size):
    """unixfs_file_cid reads the file one block at a time; with blocks of 4
    bytes the sizes cross one, two and three levels of the tree."""
    path = tmp_path / "file"
    path.write_bytes(pattern(size))
    assert unixfs_file_cid(str(path), block_size=4) == unixfs_cid(pattern(size), block_size=4)


def test_a_files_cid_read_in_blocks_is_kubos_cid_of_its_bytes(tmp_path):
    for size, cid in ((BLOCK_SIZE, "bafkreibruh455iawsviqslif5c7uurdcfdemh22mtnytyzvnzn75kpejxy"),
                      (1048576, "bafybeiedpcapwld4tkgtzwahfofgn4wex5ryysf4se6hwpmlrsh4ntnrau"),
                      (2621440, "bafybeichq3thyi62tokqze6l4467yvja3nw7w34y7w52vn6h7lyo7qgxoy")):
        path = tmp_path / str(size)
        path.write_bytes(pattern(size))
        assert unixfs_file_cid(str(path)) == cid


def balanced_root(leaves):
    """A reference of boxo's balanced layout written apart from
    utils._unixfs_root, built from the top: a single leaf is the root;
    otherwise the depth is the least d with LINKS_PER_NODE**d leaves or
    more, and a node of depth d links, in order, the nodes of depth d - 1
    over each run of LINKS_PER_NODE**(d - 1) leaves (a node over a single
    leaf included). The node's encoding is utils._pb_file_node's."""
    if len(leaves) == 1:
        return leaves[0]
    depth = 1
    while LINKS_PER_NODE ** depth < len(leaves):
        depth += 1

    def node(run, level):
        if level == 0:
            return run[0]
        width = LINKS_PER_NODE ** (level - 1)
        return utils._pb_file_node([node(run[i:i + width], level - 1) for i in range(0, len(run), width)])

    return node(leaves, depth)


@pytest.mark.parametrize("leaves", [2, LINKS_PER_NODE, LINKS_PER_NODE + 1, 2 * LINKS_PER_NODE,
                                    LINKS_PER_NODE ** 2 - 1, LINKS_PER_NODE ** 2, LINKS_PER_NODE ** 2 + 1,
                                    LINKS_PER_NODE ** 2 + LINKS_PER_NODE + 1])
def test_the_tree_of_one_node_full_two_levels_and_three_levels_is_the_balanced_layouts(leaves):
    """One byte a block: a node of exactly 174 links, 174 squared leaves and
    three levels (174 squared and more), compared with a reference written
    apart. A CID Kubo gives such a file is not in the tests."""
    content = pattern(leaves)
    root = balanced_root([(utils._pb_raw_cid(content[i:i + 1]), 1, 1) for i in range(leaves)])
    assert unixfs_cid(content, block_size=1) == utils._cid_b32(root[0])


def test_content_is_added_with_kubos_default_chunk_size():
    storage = storage_recording()
    storage.add_bytes_raw(b"payload")
    command, params = storage.calls[0]
    assert command == "add"
    assert params["chunker"] == "size-262144" and params["raw-leaves"] == "true" and params["cid-version"] == "1"
    assert params["pin"] == "true"


def test_a_result_is_published_under_the_cid_kubo_stores_it_under(tmp_path):
    storage = storage_recording()
    storage.target = str(tmp_path)
    queued = []
    storage.executor = type("Executor", (), {"submit": lambda self, fn: queued.append(fn)})()
    content = pattern(1048576)
    assert storage.pin_bytes_deferred(content, name="result-1.txt") == "bafybeiedpcapwld4tkgtzwahfofgn4wex5ryysf4se6hwpmlrsh4ntnrau"
    assert (tmp_path / "pending_pins" / "bafybeiedpcapwld4tkgtzwahfofgn4wex5ryysf4se6hwpmlrsh4ntnrau").exists()
    assert storage.calls == []
    assert len(queued) == 1
