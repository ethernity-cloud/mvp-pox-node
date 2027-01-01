"""What the replication keeps and what the clean-up takes (etny-node.py
__replication_round, __scan_current_states, __repl_pin, __mirror_pass,
__judge_pin_cache, __release_registered_images; utils.pin_reasons;
ipfs_intake.PayloadIntake._release_expired).

No unpin takes a pin another record of the process holds: a network's pin
cache, its table of current states, a registered image, an upload within its
time. The current states are a table of esr_progress each scan brings up to
the registry and the clean-up reads with no call to the chain. The mirror
makes the clean-up after its round, and the collection one asks. A pin given
up is tried again after 600 s, doubling to 21,600 s. A node's round pins the
current states and the latest session bodies alone, between orders, beside
the storage its record states; the mirror's pins a result's file within
fileMaxBytes of the set in force at its order's approval. On
test_replication_roads' node and Kubo."""
import json
import logging
import os
import threading
import time
from types import SimpleNamespace

import pytest
from web3 import Web3

import acceptance
import chain_stand_in
import node_record
import order_rows
import standing
import utils
from ipfs_intake import PayloadIntake
from test_replication_roads import (CACHES, CID, DAY, LOGGER, OLD_CID, Chain, RoundEnded, agent,
                                    cas_session_registry_of, clean_up, layout, node_on)

ENCLAVE = "0x" + "33" * 20
KEYS = [bytes([n]) * 32 for n in range(1, 5)]
CIDS = [utils.unixfs_cid(b"a state object, %d" % n) for n in range(8)]
GIB, MIB = 1024 ** 3, 1024 ** 2
NET, OTHER_NET = "bloxberg_testnet", "another_network"


class Registry:
    """An Enclave State Registry on a chain at block `head`: its commits in
    their order, each (block, key, CID, version), one of version 0 a record of
    none; getState of a key of `unread` raises, and so does a scan where
    `away` and a range of logs that reaches the block `logs_away`. Where
    `state_head` or `logs_head` is a block, getState or get_logs is the answer
    of a replica at it, and getState at a named block above it raises. The
    ranges scanned stand in `scans`, the keys read in `read`, the blocks a
    read named in `named`."""

    def __init__(self):
        self.address = "0x" + "4A" * 20
        self.head = 100_000
        self.state_head = self.logs_head = self.logs_away = None
        self.commits = []
        self.unread = set()
        self.away = False
        self.scans, self.read, self.named = [], [], []
        self.functions = SimpleNamespace(getState=lambda enclave, key: SimpleNamespace(
            call=lambda block_identifier=None: self.state(key, block_identifier)))
        self.events = SimpleNamespace(StateCommitted=lambda: SimpleNamespace(get_logs=self.logs))
        registry = self

        class Eth:
            @property
            def block_number(self):
                if registry.away:
                    raise ConnectionError("no answer")
                return registry.head
        self.w3 = SimpleNamespace(eth=Eth())

    def commit(self, key, cid, version, block=None):
        self.head += 10
        self.commits.append((self.head if block is None else block, key, cid, version))

    def taken_back(self, version):
        """The chain's reorganisation: the commits of `version` are on it no
        more."""
        self.commits = [commit for commit in self.commits if commit[3] != version]

    def state(self, key, at):
        self.read.append(key)
        if key in self.unread:
            raise ConnectionError("no answer")
        head = self.head if self.state_head is None else self.state_head
        if at is not None:
            self.named.append(at)
            if at > head:
                raise ValueError("unknown block")
            head = at
        known = [commit for commit in self.commits if commit[1] == key and commit[0] <= head]
        if not known:
            return SimpleNamespace(kind=0, digest=bytes(32), version=0, committedBlock=0)
        _, _, cid, version = known[-1]
        kind, digest = order_rows.cid_pointer(cid)
        return SimpleNamespace(kind=kind, digest=digest, version=version, committedBlock=0)

    def logs(self, from_block, to_block):
        self.scans.append((from_block, to_block))
        if self.logs_away is not None and to_block >= self.logs_away:
            raise ConnectionError("no answer")
        head = self.head if self.logs_head is None else self.logs_head
        return [{"args": {"enclave": ENCLAVE, "key": key, "version": version}, "blockNumber": block}
                for block, key, _, version in self.commits if from_block <= block <= min(to_block, head)]


def record_of(storage_gib, admitted=True, expires_at=10 ** 12):
    """recordOf's answer of a node whose word states `storage_gib`."""
    word = node_record.word_of({"cpu": 8, "memGB": 32, "storageGB": storage_gib, "bandwidthMbps": 255, "enclaveGiB": 16,
                                "epcUnits": 16, "gflops": 250})
    return SimpleNamespace(word=word, admitted=admitted, expiresAt=expires_at)


class PoxReads(Chain):
    """test_replication_roads.Chain with the node's record (an exception
    raised), and the orders' count and results of `results` ({order: text or
    None})."""

    def __init__(self, token=CID):
        super().__init__(token)
        self.record = record_of(0)
        self.results = {0: f"v3:0xdead:{token}"}

    def header(self):
        return SimpleNamespace(number=100, timestamp=1_800_000_000)

    def view(self, name, *args, block):
        if name != "recordOf":
            return super().view(name, *args, block=block)
        if isinstance(self.record, Exception):
            raise self.record
        return self.record

    def _getOrdersCount(self):
        return max(self.results) + 1

    def order_result(self, order_id, at):
        self.read.append(order_id)
        return self.results.get(order_id)


@pytest.fixture
def world(agent, monkeypatch, tmp_path):
    """A node (mirror False) or a mirror of NET made by `world(mirror)`, its
    caches the process's shared ones, its registry a Registry, the free disk
    `free` bytes of each filesystem, every block of `held` ({CID: bytes}) what
    Kubo holds of a tree; the clock `clock` seconds on from the real one."""
    def made(mirror=False, chain=None, **values):
        base = layout(tmp_path) if not (tmp_path / CACHES).exists() else tmp_path / "repo" / "node" / NET
        chain = chain or PoxReads()
        node, kubo = node_on(agent, monkeypatch, tmp_path, base, chain, mirror=mirror, **values)
        node._EtnyPoXNode__address = "0x" + "11" * 20
        node.ipfs_cache = node.storage.cache = utils.ListCacheWithTimestamp.shared(
            10_000, tmp_path / CACHES / "ipfs_cache.txt", LOGGER)
        node.esr_progress = utils.Cache.shared(10_000, str(tmp_path / CACHES / "esr_progress.json"))
        found = SimpleNamespace(node=node, kubo=kubo, chain=chain, registry=Registry(), free=[1000 * GIB], held={},
                                clock=[0.0])
        node._EtnyPoXNode__esr = found.registry
        node._EtnyPoXNode__w3 = found.registry.w3
        node._EtnyPoXNode__remove_leftover_peerings = lambda: None
        node.storage.local_size = lambda cid, ends, most, known=None: found.held.get(cid, 0)
        monkeypatch.setattr(agent.HardwareInfoProvider, "get_storage_bytes",
                            staticmethod(lambda path: (2000 * GIB, found.free[0])))
        monkeypatch.setattr(agent, "time", SimpleNamespace(time=lambda: time.time() + found.clock[0],
                                                           sleep=lambda seconds: None, monotonic=time.monotonic))
        monkeypatch.setattr(agent.config, "esr_scan_lookback_blocks", 50_000)
        monkeypatch.setattr(agent.config, "ipfs_cleanup_interval_minutes_default", 60)
        return found
    yield made
    assert agent.get_task_running_on() is None


def round_of(w):
    w.node._EtnyPoXNode__replication_round()


def table(w):
    return w.node.esr_progress.get("current_states")


def cids_of(w):
    return {state["cid"] for state in table(w).values()}


def unread_of(w):
    return w.node.esr_progress.get("states_unread")


def pair_of(key):
    """The name of ENCLAVE's `key` in the table."""
    return f"{ENCLAVE}/{key.hex()}"


def old(w, *cids, days=8):
    """The entries of `cids` in the node's pin cache, `days` days old."""
    for cid in cids:
        w.node.ipfs_cache.add(cid)
        w.node.ipfs_cache.mem[cid]["timestamp"] -= days * DAY


def asked(w, command):
    return [cid for name, cid in w.kubo.calls if name == command and cid is not None]


# -------------------------------------------- a pin another record holds

def intake_of(tmp_path, storage, **values):
    """A payload intake whose ledger the process's other roads read, over the
    Kubo of `storage`; the releases that unpinned in `collected`."""
    collected = []
    intake = PayloadIntake(str(tmp_path / "ledger.json"), "127.0.0.1:0", LOGGER, unpinned=lambda: collected.append(1),
                           **values)
    intake.register_network(NET, None, storage, LOGGER)
    utils.hold_pins("the payload intake", intake._holds)
    return intake, collected


def aged(intake, seconds, *keys):
    for key in keys:
        intake.ledger._entries[key]["accepted"] -= seconds


def test_two_requests_lodge_one_cid_a_day_apart_and_the_second_release_alone_unpins_it(world, tmp_path):
    w = world(mirror=True)
    w.kubo.pinned.add(CID)
    intake, collected = intake_of(tmp_path, w.node.storage)
    for request in (1, 2):
        intake.ledger.add(NET, request, CID)
    first, second = (intake.ledger.key(NET, request, CID) for request in (1, 2))
    aged(intake, 26 * 3600, first)
    aged(intake, 2 * 3600, second)
    intake._release_expired()
    assert asked(w, "pin/rm") == [] and [key for key, _ in intake.ledger.items()] == [second] and collected == []
    aged(intake, 24 * 3600, second)
    intake._release_expired()
    assert asked(w, "pin/rm") == [CID] and intake.ledger.items() == [] and collected == [1]


@pytest.mark.parametrize("holder", ["a current state", "a registered image", "another network's pin cache"])
def test_an_upload_past_its_time_that_another_record_names_leaves_the_ledger_and_stays_pinned(world, tmp_path,
                                                                                              holder):
    w = world(mirror=True)
    w.kubo.pinned.add(CID)
    if holder == "a current state":
        w.node.esr_progress.add("current_states", {"e/k": {"cid": CID, "version": 1}})
    elif holder == "a registered image":
        w.node.esr_progress.add("registered_images", {OLD_CID: {"compose": CID, "pinned_cids": []}})
    else:
        utils.ListCacheWithTimestamp.shared(100, tmp_path / CACHES / "other.txt", LOGGER).add(CID)
    intake, collected = intake_of(tmp_path, w.node.storage)
    intake.ledger.add(NET, 1, CID)
    aged(intake, 26 * 3600, intake.ledger.key(NET, 1, CID))
    intake._release_expired()
    assert asked(w, "pin/rm") == [] and intake.ledger.items() == [] and collected == []


def test_two_networks_pin_caches_name_one_cid_and_the_later_pass_alone_unpins_it(agent, monkeypatch, tmp_path, world):
    w = world()
    w.node._EtnyPoXNode__esr = None
    w.kubo.pinned.add(CID)
    other = utils.ListCacheWithTimestamp.shared(100, tmp_path / CACHES / "other.txt", LOGGER)
    other.add(CID)
    old(w, CID)
    clean_up(agent, monkeypatch, w.node)
    assert asked(w, "pin/rm") == [] and not w.node.ipfs_cache.contains(CID) and other.contains(CID)
    # The other network's pass, at its own entry's age.
    w.node.ipfs_cache = w.node.storage.cache = other
    clean_up(agent, monkeypatch, w.node, days=6)
    assert asked(w, "pin/rm") == []
    clean_up(agent, monkeypatch, w.node, days=8)
    assert asked(w, "pin/rm") == [CID] and not other.contains(CID)


def refusing(w, tree, compose):
    """The refusal of the registered image `tree` of the compose `compose`,
    both pinned for it."""
    w.node._EtnyPoXNode__registered_image_limits = lambda: "bounds"
    w.kubo.pinned.update((tree, compose))
    entry = {"name": "an image", "version": "1", "compose": compose, "peer": "", "pinned": True,
             "pinned_cids": [tree, compose]}
    w.node.esr_progress.add("registered_images", {tree: entry})
    return w.node._EtnyPoXNode__refuse_registered_image(tree, entry, "no enclave")


def unpinning(w):
    """Storage.unpin as Kubo's stand-in answers it."""
    def unpin(cid):
        assert w.node.storage.pin_rm(cid)
    w.node.storage.unpin = unpin


def test_a_refused_image_whose_compose_an_upload_holds_leaves_the_compose_pinned(world, tmp_path):
    w = world(mirror=True)
    unpinning(w)
    intake, _ = intake_of(tmp_path, w.node.storage)
    intake.ledger.add(NET, 1, CIDS[1])
    assert refusing(w, CIDS[0], CIDS[1]) is True
    assert asked(w, "pin/rm") == [CIDS[0]] and CIDS[1] in w.kubo.pinned
    # Refused under these bounds, it holds neither any more.
    assert utils.pin_reasons(CIDS[0]) == [] and utils.pin_reasons(CIDS[1]) == [f"the upload {NET}:1:{CIDS[1]}"]


def test_where_what_else_holds_a_pin_is_not_read_nothing_is_unpinned_and_the_record_stays(agent, monkeypatch, tmp_path,
                                                                                          world):
    w = world(mirror=True)
    unpinning(w)
    intake, collected = intake_of(tmp_path, w.node.storage)
    intake.ledger.add(NET, 1, CID)
    aged(intake, 26 * 3600, intake.ledger.key(NET, 1, CID))
    w.kubo.pinned.update((CID, OLD_CID))

    def unread(cid, but):
        raise OSError("not read")
    utils.hold_pins("another holder", unread)
    intake._release_expired()
    old(w, OLD_CID)
    w.node.esr_progress.add("current_states", {})
    clean_up(agent, monkeypatch, w.node)
    with pytest.raises(OSError):
        refusing(w, CIDS[0], CIDS[1])
    assert asked(w, "pin/rm") == [] and collected == []
    assert len(intake.ledger.items()) == 1 and w.node.ipfs_cache.contains(OLD_CID)
    assert w.node.esr_progress.get("registered_images")[CIDS[0]]["pinned"] is True
    utils._pin_holders.pop("another holder")
    intake._release_expired()
    clean_up(agent, monkeypatch, w.node)
    assert asked(w, "pin/rm") == [CID, OLD_CID]


# ------------------------------------------------------ the current states

def test_a_state_committed_before_the_last_scan_is_kept_and_refreshed_by_the_pass_with_no_read_of_the_chain(
        agent, monkeypatch, world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    round_of(w)
    w.registry.head += 1000
    round_of(w)
    assert cids_of(w) == {CIDS[0]} and w.node.ipfs_cache.contains(CIDS[0])
    old(w, CIDS[0], days=30)
    scans, read = len(w.registry.scans), len(w.registry.read)
    clean_up(agent, monkeypatch, w.node)
    assert asked(w, "pin/rm") == [] and time.time() - w.node.ipfs_cache.get_timestamp(CIDS[0]) < DAY
    assert (len(w.registry.scans), len(w.registry.read)) == (scans, read)
    assert asked(w, "pin/add") == [CIDS[0]]


def test_a_pair_committed_anew_keeps_the_new_object_and_the_old_one_ages_out(agent, monkeypatch, world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.registry.commit(KEYS[1], CIDS[1], 1)
    w.registry.head += 50
    round_of(w)
    w.registry.commit(KEYS[0], CIDS[2], 2)
    round_of(w)
    assert table(w) == {pair_of(KEYS[0]): {"cid": CIDS[2], "version": 2, "block": w.registry.head},
                        pair_of(KEYS[1]): {"cid": CIDS[1], "version": 1, "block": 100_020}}
    # The second scan begins 8 blocks below the end of the first and reads the
    # one pair.
    assert w.registry.scans[-1] == (w.registry.head - 18, w.registry.head) and w.registry.read[2:] == [KEYS[0]]
    old(w, *CIDS[:3])
    clean_up(agent, monkeypatch, w.node)
    assert asked(w, "pin/rm") == [CIDS[0]] and sorted(w.node.ipfs_cache.get_values) == sorted(CIDS[1:3])


def test_a_pair_whose_record_is_of_no_version_leaves_the_table(world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.registry.head += 50
    round_of(w)
    assert cids_of(w) == {CIDS[0]}
    w.registry.commit(KEYS[0], CIDS[0], 0)
    round_of(w)
    assert table(w) == {}


def test_a_scan_that_fails_leaves_the_table_and_its_block_and_a_pair_not_read_is_read_again(agent, monkeypatch,
                                                                                            world):
    """The pair not read is kept by name with the version and the block of its
    commit, and the next scan begins where the one that did not read it
    ended."""
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    round_of(w)
    held, block = table(w), w.node.esr_progress.get("esr_last_block")
    whole_at = w.node.esr_progress.get("states_scanned_at")
    w.registry.commit(KEYS[1], CIDS[1], 1)
    w.registry.away = True
    round_of(w)
    assert table(w) == held and w.node.esr_progress.get("esr_last_block") == block
    w.registry.away = False
    w.registry.unread = {KEYS[1]}
    committed = w.registry.head
    w.registry.commit(KEYS[2], CIDS[2], 1)
    round_of(w)
    assert cids_of(w) == {CIDS[0], CIDS[2]} and w.node.esr_progress.get("esr_last_block") == w.registry.head
    assert unread_of(w) == {pair_of(KEYS[1]): {"version": 1, "block": committed}}
    assert w.node.esr_progress.get("states_scanned_at") == whole_at
    w.registry.unread, w.registry.read = set(), []
    w.registry.head += 500
    w.clock[0] = 60
    scanned = w.node.esr_progress.get("esr_last_block")
    round_of(w)
    assert cids_of(w) == {CIDS[0], CIDS[1], CIDS[2]} and w.node.esr_progress.get("esr_last_block") == w.registry.head
    assert unread_of(w) == {} and w.node.esr_progress.get("states_scanned_at") > whole_at
    assert w.registry.scans[-1][0] == scanned - 8 and w.registry.read == [KEYS[1], KEYS[2]]
    assert table(w)[pair_of(KEYS[1])] == {"cid": CIDS[1], "version": 1, "block": committed}
    old(w, CIDS[0])
    w.registry.away = True
    clean_up(agent, monkeypatch, w.node)
    assert asked(w, "pin/rm") == []


@pytest.mark.parametrize("commits", [1, 2], ids=["the pair's first commit", "a later commit"])
def test_a_getstate_of_a_replica_behind_the_commit_its_event_names_is_read_again(world, commits):
    """The replica of getState two blocks behind the one of the logs."""
    w = world()
    w.registry.commit(KEYS[3], CIDS[3], 1)
    w.registry.head += 100
    round_of(w)
    for version in range(1, commits + 1):
        w.registry.head += 100
        w.registry.commit(KEYS[0], CIDS[version], version)
        before = cids_of(w)
        w.registry.state_head = w.registry.head - 2
        round_of(w)
        assert cids_of(w) == before and w.node.esr_progress.get("esr_last_block") == w.registry.head
        assert unread_of(w) == {pair_of(KEYS[0]): {"version": version, "block": w.registry.head}}
        # A replica as far behind past the 8 blocks gives no answer at the
        # scan's own head.
        w.registry.head += 100
        round_of(w)
        assert cids_of(w) == before and w.registry.named[-1] == w.registry.head and len(unread_of(w)) == 1
        w.registry.state_head = None
        round_of(w)
        assert cids_of(w) == {CIDS[3], CIDS[version]} and unread_of(w) == {}
        assert w.node.esr_progress.get("esr_last_block") == w.registry.head


def test_a_commit_the_logs_of_a_replica_behind_the_head_do_not_name_is_read_by_the_next_scan(world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.registry.logs_head = w.registry.head - 1
    w.registry.head += 7
    round_of(w)
    assert table(w) == {} and w.node.esr_progress.get("esr_last_block") == w.registry.head
    w.registry.logs_head = None
    w.registry.head += 200
    round_of(w)
    assert cids_of(w) == {CIDS[0]}


def test_an_answer_of_a_version_below_the_tables_keeps_the_tables_entry(world):
    """A scan whose logs and getState are a replica's behind the second
    commit, which the table holds: the first commit's event is inside the 8
    blocks the scan begins below the last one."""
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    first = w.registry.head
    w.registry.commit(KEYS[0], CIDS[1], 2, block=first + 2)
    w.registry.head = first + 3
    round_of(w)
    held = table(w)
    assert held == {pair_of(KEYS[0]): {"cid": CIDS[1], "version": 2, "block": first + 2}}
    w.registry.logs_head = w.registry.state_head = first + 1
    w.registry.head += 1
    round_of(w)
    assert table(w) == held and w.node.esr_progress.get("esr_last_block") == w.registry.head
    assert unread_of(w) == {pair_of(KEYS[0]): {"version": 2, "block": first + 2}} and w.registry.named == []


def test_a_commit_the_chain_took_back_leaves_the_table_to_the_state_the_registry_names_once_its_block_is_8_below(
        agent, monkeypatch, world):
    """No commit follows the one taken back: its version's entry stands while
    the head may be a replica's behind it, and then the lower version's object
    is the key's current state, pinned and kept by the pass."""
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 5)
    w.registry.head += 500
    round_of(w)
    w.registry.commit(KEYS[0], CIDS[1], 6)
    committed = w.registry.head
    round_of(w)
    assert cids_of(w) == {CIDS[1]}
    whole_at = w.node.esr_progress.get("states_scanned_at")
    w.registry.taken_back(6)
    w.registry.head = committed + 8
    round_of(w)
    assert cids_of(w) == {CIDS[1]} and w.registry.named == []
    assert w.node.esr_progress.get("states_scanned_at") == whole_at
    w.kubo.pinned.discard(CIDS[0])
    w.registry.head = committed + 9
    round_of(w)
    assert table(w) == {pair_of(KEYS[0]): {"cid": CIDS[0], "version": 5, "block": w.registry.head}}
    assert w.registry.named == [w.registry.head] and CIDS[0] in w.kubo.pinned
    old(w, *CIDS[:2])
    clean_up(agent, monkeypatch, w.node)
    assert asked(w, "pin/rm") == [CIDS[1]] and w.node.ipfs_cache.contains(CIDS[0])


def test_a_first_commit_the_chain_took_back_leaves_the_table(world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    round_of(w)
    w.registry.taken_back(1)
    w.registry.head += 9
    round_of(w)
    assert table(w) == {} == unread_of(w)


def test_an_entry_is_read_again_while_the_scan_begins_at_or_below_its_commits_block_and_no_more_after(world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.registry.head += 1
    read = []
    for blocks in (0, 7, 8, 9):
        w.registry.head += blocks
        w.registry.read = []
        round_of(w)
        read.append(len(w.registry.read))
    # The scans begin at the lookback, 7 blocks below the commit's, at it and 8
    # above it.
    assert read == [1, 1, 1, 0]


def test_the_entries_an_earlier_run_left_without_a_block_are_read_again_once(world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 5)
    w.registry.commit(KEYS[1], CIDS[1], 3)
    w.registry.head += 500
    round_of(w)
    scanned = w.registry.head
    w.node.esr_progress.add("current_states", {name: {"cid": state["cid"], "version": state["version"]}
                                               for name, state in table(w).items()})
    w.node.esr_progress.rem("states_unread")
    w.registry.read = []
    w.registry.head += 200
    round_of(w)
    assert sorted(w.registry.read) == sorted(KEYS[:2])
    assert table(w) == {pair_of(KEYS[0]): {"cid": CIDS[0], "version": 5, "block": scanned},
                        pair_of(KEYS[1]): {"cid": CIDS[1], "version": 3, "block": scanned}}
    w.registry.read = []
    w.registry.head += 200
    round_of(w)
    assert w.registry.read == []


def test_one_pair_that_fails_in_a_scan_of_many_is_read_by_the_next_with_the_new_ones_alone(world):
    w = world()
    keys = [n.to_bytes(32, "big") for n in range(1, 60)]
    for n, key in enumerate(keys):
        w.registry.commit(key, CIDS[n % 8], 1)
    w.registry.unread = {keys[30]}
    w.registry.head += 100
    round_of(w)
    assert len(table(w)) == 58 and list(unread_of(w)) == [pair_of(keys[30])]
    w.registry.unread, w.registry.read = set(), []
    w.registry.commit(KEYS[3], CIDS[3], 1)
    round_of(w)
    assert sorted(w.registry.read) == sorted([keys[30], KEYS[3]]) and len(table(w)) == 60 and unread_of(w) == {}


def test_a_range_of_the_registrys_logs_not_read_leaves_the_table_and_its_block(world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    round_of(w)
    held, block = table(w), w.node.esr_progress.get("esr_last_block")
    w.registry.commit(KEYS[1], CIDS[1], 1)
    w.registry.head += 10_000
    w.registry.commit(KEYS[2], CIDS[2], 1)
    w.registry.logs_away = w.registry.head
    round_of(w)
    assert len(w.registry.scans) > 2 and table(w) == held and w.node.esr_progress.get("esr_last_block") == block
    w.registry.logs_away = None
    round_of(w)
    assert cids_of(w) == set(CIDS[:3])


def test_a_process_started_again_reads_the_table_from_its_file(agent, monkeypatch, tmp_path, world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    round_of(w)
    block = w.registry.head
    for name in ("_shared_caches", "_shared_pin_caches"):
        monkeypatch.setattr(utils, name, {})
    again = world(kubo=w.kubo)
    assert table(again) == {pair_of(KEYS[0]): {"cid": CIDS[0], "version": 1, "block": block}}
    old(again, CIDS[0])
    clean_up(agent, monkeypatch, again.node)
    assert again.node.ipfs_cache.contains(CIDS[0]) and asked(again, "pin/rm") == []
    again.registry.head = block + 5
    round_of(again)
    assert again.registry.scans == [(block - 8, block + 5)]


def test_an_esr_progress_without_the_table_is_scanned_from_the_lookback_anew_and_unpins_nothing_before(
        agent, monkeypatch, world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.node.esr_progress.add("esr_last_block", w.registry.head + 500)
    w.registry.head += 1000
    w.kubo.pinned.add(CIDS[0])
    old(w, CIDS[0], OLD_CID)
    w.registry.away = True
    clean_up(agent, monkeypatch, w.node)
    assert asked(w, "pin/rm") == [] and w.node.ipfs_cache.contains(OLD_CID)
    w.registry.away = False
    clean_up(agent, monkeypatch, w.node)
    assert w.registry.scans[0][0] == w.registry.head - 50_000 and cids_of(w) == {CIDS[0]}
    assert asked(w, "pin/rm") == [OLD_CID] and w.node.ipfs_cache.contains(CIDS[0])


@pytest.mark.parametrize("before", ["another registry's table", "a table that names no registry"])
def test_a_process_started_with_another_registrys_address_reads_its_states_anew_and_the_old_ones_age_out(
        agent, monkeypatch, world, before):
    """The new registry's first commit stands at a block the old one's scans
    had passed; the states of both stand in the pin cache."""
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 7)
    w.registry.head += 20_000
    round_of(w)
    if before == "a table that names no registry":
        w.node.esr_progress.rem("states_registry")
    for name in ("_shared_caches", "_shared_pin_caches"):
        monkeypatch.setattr(utils, name, {})
    again = world(kubo=w.kubo)
    again.registry.address = "0x" + "4B" * 20
    again.registry.head = w.registry.head
    again.registry.commits = [(again.registry.head - 10_000, KEYS[0], CIDS[1], 1)]
    again.registry.away = True
    old(again, CIDS[0])
    assert again.node._EtnyPoXNode__current_state_cids() is None
    clean_up(agent, monkeypatch, again.node)
    assert asked(again, "pin/rm") == [] and again.node._EtnyPoXNode__current_state_cids() is None
    again.registry.away = False
    round_of(again)
    assert cids_of(again) == {CIDS[1]} == again.node._EtnyPoXNode__current_state_cids()
    assert again.registry.scans[0][0] == again.registry.head - 50_000 and CIDS[1] in again.kubo.pinned
    clean_up(agent, monkeypatch, again.node)
    assert asked(again, "pin/rm") == [CIDS[0]] and again.node.ipfs_cache.contains(CIDS[1])
    # The next process goes on from the new registry's table.
    for name in ("_shared_caches", "_shared_pin_caches"):
        monkeypatch.setattr(utils, name, {})
    third = world(kubo=w.kubo)
    third.registry.address = again.registry.address.lower()
    third.registry.commits, third.registry.head = again.registry.commits, again.registry.head + 5
    round_of(third)
    assert third.registry.scans == [(again.registry.head - 8, again.registry.head + 5)]


# ------------------------------------------ the table the clean-up judges by

def eight_days_without_a_round(w):
    """A round, then a state of the node's own committed and recorded, and a
    superseded one beside it, 8 days before the pass that follows."""
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.registry.head += 100
    round_of(w)
    w.registry.commit(KEYS[0], CIDS[1], 2)
    w.registry.commit(KEYS[1], CIDS[2], 1)
    w.registry.head += 5000
    w.kubo.pinned.update(CIDS[:3])
    for cid in CIDS[:3]:
        w.node.ipfs_cache.add(cid)


@pytest.mark.parametrize("process", ["the one that made the last round", "one started then"])
def test_the_pass_of_a_node_whose_last_round_was_8_days_ago_keeps_what_the_registry_names_then(
        agent, monkeypatch, world, process):
    w = world()
    eight_days_without_a_round(w)
    if process == "one started then":
        commits, head = w.registry.commits, w.registry.head
        for name in ("_shared_caches", "_shared_pin_caches"):
            monkeypatch.setattr(utils, name, {})
        w = world(kubo=w.kubo)
        w.registry.commits, w.registry.head = commits, head
    clean_up(agent, monkeypatch, w.node, days=8)
    assert asked(w, "pin/rm") == [CIDS[0]] and {CIDS[1], CIDS[2]} <= w.kubo.pinned
    assert set(w.node.ipfs_cache.get_values) == cids_of(w) == {CIDS[1], CIDS[2]}


def aged_tree(w, cid, days):
    """An image tree of the node's, used last `days` days ago."""
    path = w.node.cache_config.base_path / cid
    (path / utils.IMAGE_TREE_REGISTRY / "repository").mkdir(parents=True)
    os.utime(path, (time.time() - days * DAY,) * 2)
    return path


@pytest.mark.parametrize("fails", ["the head", "a range of the logs", "a pair"])
def test_a_pass_whose_scan_of_the_registry_is_not_whole_unpins_nothing_and_removes_the_trees_and_collects(
        agent, monkeypatch, caplog, world, fails):
    w = world()
    eight_days_without_a_round(w)
    collected, tree = [], aged_tree(w, CIDS[6], 3)
    unnamed = w.node.cache_config.base_path / CIDS[7]
    unnamed.write_bytes(b"a file the pin cache does not name")
    monkeypatch.setattr(agent, "collect_garbage", lambda storage, logger: collected.append(storage))
    if fails == "the head":
        w.registry.away = True
    elif fails == "a range of the logs":
        w.registry.logs_away = w.registry.head
    else:
        w.registry.unread = {KEYS[1]}
    with caplog.at_level(logging.INFO, logger=LOGGER.name):
        clean_up(agent, monkeypatch, w.node, days=8)
    assert asked(w, "pin/rm") == [] and set(w.node.ipfs_cache.get_values) == set(CIDS[:3]) and unnamed.exists()
    assert not tree.exists() and collected == [w.node.storage]
    assert caplog.messages.count("The current states of this network's registry are not read: this pass removes no pin "
                                 "and, the image trees aside, no file a CID names") == 1
    w.registry.away, w.registry.logs_away, w.registry.unread = False, None, set()
    clean_up(agent, monkeypatch, w.node, days=8)
    assert asked(w, "pin/rm") == [CIDS[0]] and not unnamed.exists()


def test_the_scan_of_a_pass_asks_the_tick_before_each_range_and_pair_and_while_another_scan_runs(agent, monkeypatch,
                                                                                                 world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.registry.commit(KEYS[1], CIDS[1], 1)
    ticks = []
    monkeypatch.setattr(utils, "ASK_SECONDS", 0.01)
    lock = threading.Lock()
    monkeypatch.setattr(agent, "_state_scan_locks", {NET: lock})
    assert lock.acquire(blocking=False)
    threading.Timer(0.2, lock.release).start()
    with utils.asking(lambda: ticks.append(len(w.registry.scans))):
        assert w.node._EtnyPoXNode__scan_current_states() is True
    assert ticks.count(0) > 3 and len(w.registry.scans) == 51
    assert set(range(51)) <= set(ticks) and ticks.count(51) == 2 and not lock.locked()


def nothing_taken(w, tree_or_file):
    """What a pass whose scan was not whole leaves, of a node of
    eight_days_without_a_round."""
    return asked(w, "pin/rm") == [] and set(w.node.ipfs_cache.get_values) == set(CIDS[:3]) and tree_or_file.exists()


def collections_of(agent, monkeypatch):
    """The storages Kubo's collection is asked of from here on (etny-node.py
    collect_garbage), in a process with no acceptance."""
    asked_of = []
    monkeypatch.delenv("IPFS_PERIODIC_GC", raising=False)
    monkeypatch.setattr(agent, "collect_garbage", lambda storage, logger: asked_of.append(storage))
    monkeypatch.setattr(acceptance, "_accepted", {})
    return asked_of


def due_in(seconds, days=8):
    """The due moment of a successor `seconds` from now on the clock of a
    pass `days` days on."""
    return int(time.time() + days * DAY + seconds)


@pytest.mark.parametrize("comes", ["an order of the node on the network", "a successor that falls due"])
@pytest.mark.parametrize("during", ["a read of a key", "a range of the logs", "another scan of the network"])
def test_a_pass_ends_at_its_scan_with_no_collection_where_an_order_of_its_network_or_a_due_successor_comes(
        agent, monkeypatch, caplog, world, during, comes):
    """What the scan read by then is kept, another network's order ends
    nothing, and the next pass reads what was left and collects."""
    w = world()
    collected = collections_of(agent, monkeypatch)
    eight_days_without_a_round(w)
    unnamed = w.node.cache_config.base_path / CIDS[7]
    unnamed.write_bytes(b"a file the pin cache does not name")
    block, read, lock, begun = w.node.esr_progress.get("esr_last_block"), len(w.registry.read), threading.Lock(), []
    scans, due = len(w.registry.scans), due_in(agent.CLEAN_UP_SECONDS - 60)

    def tick():
        if {"a read of a key": len(w.registry.read) > read, "a range of the logs": len(w.registry.scans) > scans,
                "another scan of the network": lock.locked()}[during]:
            begun.append(True)
            if comes == "a successor that falls due":
                acceptance._accepted[OTHER_NET] = due
    monkeypatch.setattr(agent, "_order_looks", {
        OTHER_NET: lambda: 5, NET: lambda: 7 if begun and comes == "an order of the node on the network" else None})
    monkeypatch.setattr(agent, "ENCLAVE_CONTAINER_POLL_SECONDS", 0)
    monkeypatch.setattr(utils, "ASK_SECONDS", 0.01)
    monkeypatch.setattr(w.node, "_EtnyPoXNode__tick_meanwhile", tick, raising=False)
    monkeypatch.setattr(agent, "_state_scan_locks", {NET: lock})
    scan = w.node._EtnyPoXNode__scan_current_states

    def beside_another(until):
        assert lock.acquire(blocking=False)
        return scan(until)
    if during == "another scan of the network":
        monkeypatch.setattr(w.node, "_EtnyPoXNode__scan_current_states", beside_another, raising=False)
    with caplog.at_level(logging.INFO, logger=LOGGER.name):
        clean_up(agent, monkeypatch, w.node, days=8)
    why = ("order 7 of the node appeared" if comes == "an order of the node on the network" else
           f"the successor of a hand-over the node accepted falls due at {standing.utc(due)}")
    assert begun and nothing_taken(w, unnamed)
    assert collected == [] and w.node._EtnyPoXNode__last_ipfs_cleanup_at == 0
    assert caplog.messages.count(f"The scan of the network's current states ended before it was whole ({why}); the next "
                                 f"one reads what it did not") == 1
    assert caplog.messages.count(f"The IPFS clean-up ends at its scan of the registry ({why}): it removes no pin and "
                                 f"asks no collection, and the next idle pass makes it") == 1
    if during == "another scan of the network":
        assert len(w.registry.scans) == scans and lock.locked()
        lock.release()
    elif during == "a range of the logs":
        assert w.node.esr_progress.get("esr_last_block") == block and not lock.locked()
    else:
        assert w.node.esr_progress.get("esr_last_block") == w.registry.head and not lock.locked()
        assert len(w.registry.read) == read + 1 and len(unread_of(w)) == 1
    monkeypatch.setattr(w.node, "_EtnyPoXNode__tick_meanwhile", lambda: None)
    monkeypatch.setattr(w.node, "_EtnyPoXNode__scan_current_states", scan, raising=False)
    begun.clear()
    acceptance._accepted.clear()
    clean_up(agent, monkeypatch, w.node, days=8)
    assert asked(w, "pin/rm") == [CIDS[0]] and not unnamed.exists() and cids_of(w) == {CIDS[1], CIDS[2]}
    assert len(w.registry.read) == read + 2
    assert collected == [w.node.storage] and w.node._EtnyPoXNode__last_ipfs_cleanup_at > time.time() + 7 * DAY


@pytest.mark.parametrize("wanted", ["an order of the node on the network", "a successor that falls due",
                                    "a successor past its due moment"])
def test_a_pass_that_has_to_scan_does_not_begin_beside_one_of_the_two_and_the_idle_pass_after_it_makes_it(
        agent, monkeypatch, caplog, world, wanted):
    """What it waits for is said once; no collection a removed tree asked for
    is made meanwhile."""
    w = world()
    collected = collections_of(agent, monkeypatch)
    eight_days_without_a_round(w)
    scans, tree, order = len(w.registry.scans), aged_tree(w, CIDS[6], 3), []
    due = due_in({"a successor that falls due": agent.CLEAN_UP_SECONDS - 60}.get(wanted, -400))
    if wanted == "an order of the node on the network":
        order.append(7)
        why = "order 7 of the node appeared"
    else:
        acceptance._accepted[OTHER_NET] = due
        why = f"the successor of a hand-over the node accepted falls due at {standing.utc(due)}"
    agent._registered_image_gc["due"] = True
    monkeypatch.setattr(agent, "_order_looks", {OTHER_NET: lambda: 5, NET: lambda: order[0] if order else None})
    for name in ("maybe_sync_ipfs_peers", "look_at_builds", "retry_holds", "maybe_retry_integration_tests"):
        monkeypatch.setattr(w.node, f"_EtnyPoXNode__{name}", lambda: None, raising=False)
    monkeypatch.setattr(w.node, "_EtnyPoXNode__start_tests_pending", False, raising=False)
    monkeypatch.setattr(w.node.storage, "connect", lambda attempts: True)
    w.clock[0] = 8 * DAY
    with caplog.at_level(logging.INFO, logger=LOGGER.name):
        for _ in range(2):
            w.node._EtnyPoXNode__local_duties()
    assert len(w.registry.scans) == scans and tree.exists() and nothing_taken(w, tree)
    assert collected == [] and w.node._EtnyPoXNode__last_ipfs_cleanup_at == 0
    assert caplog.messages.count(f"The IPFS clean-up waits: {why}") == 1
    assert "Cleaning up ipfs cache" not in caplog.messages
    order.clear()
    acceptance._accepted.clear()
    w.node._EtnyPoXNode__local_duties()
    assert asked(w, "pin/rm") == [CIDS[0]] and not tree.exists() and cids_of(w) == {CIDS[1], CIDS[2]}
    # The pass's own collection, and the one asked, whose stand-in ends none whole.
    assert collected == [w.node.storage] * 2 and w.node._EtnyPoXNode__last_ipfs_cleanup_at > time.time() + 7 * DAY


@pytest.mark.parametrize("stands", ["a successor due after the bounds of the scan and the collection",
                                    "a table no scan is to bring up"])
def test_a_pass_that_gives_way_to_neither_is_made_whole_with_its_collection(agent, monkeypatch, world, stands):
    w = world()
    collected = collections_of(agent, monkeypatch)
    eight_days_without_a_round(w)
    assert agent.CLEAN_UP_SECONDS == 1050
    w.clock[0] = 8 * DAY
    if stands == "a table no scan is to bring up":
        w.node._EtnyPoXNode__scan_current_states()
        acceptance._accepted[NET] = due_in(0)
        monkeypatch.setattr(agent, "_order_looks", {NET: lambda: 7})
    else:
        acceptance._accepted[NET] = due_in(agent.CLEAN_UP_SECONDS + 60)
    w.node._EtnyPoXNode__maybe_clear_ipfs_cache()
    assert asked(w, "pin/rm") == [CIDS[0]] and cids_of(w) == {CIDS[1], CIDS[2]} and collected == [w.node.storage]


@pytest.mark.parametrize("slow", ["a read of a key", "a range of the logs", "another scan of the network"])
def test_the_scan_a_pass_makes_ends_at_its_bound_and_the_replications_at_none(agent, monkeypatch, caplog, world, slow):
    w = world()
    eight_days_without_a_round(w)
    unnamed = w.node.cache_config.base_path / CIDS[7]
    unnamed.write_bytes(b"a file the pin cache does not name")
    block, read, lock = w.node.esr_progress.get("esr_last_block"), len(w.registry.read), threading.Lock()
    assert agent.STATES_SCAN_SECONDS * 3 == agent.ORDER_START_SECONDS
    monkeypatch.setattr(agent, "STATES_SCAN_SECONDS", 0.4)
    monkeypatch.setattr(agent, "_state_scan_locks", {NET: lock})
    for name, what in (("state", "a read of a key"), ("logs", "a range of the logs")):
        if slow == what:
            def slowly(*args, call=getattr(w.registry, name), **kwargs):
                time.sleep(0.5)
                return call(*args, **kwargs)
            monkeypatch.setattr(w.registry, name, slowly)
            w.registry.events = SimpleNamespace(
                StateCommitted=lambda: SimpleNamespace(get_logs=lambda **ends: w.registry.logs(**ends)))
    if slow == "another scan of the network":
        assert lock.acquire(blocking=False)
    with caplog.at_level(logging.INFO, logger=LOGGER.name):
        clean_up(agent, monkeypatch, w.node, days=8)
    assert nothing_taken(w, unnamed)
    ended = [text for text in caplog.messages if text.startswith("The scan of the network's current states ended")]
    if slow == "another scan of the network":
        assert ended == [] and len(w.registry.read) == read
        lock.release()
    elif slow == "a range of the logs":
        assert "its logs not read from block" in ended[0] and len(w.registry.read) == read
        assert w.node.esr_progress.get("esr_last_block") == block
    else:
        assert "(1 of 2 keys not read: the deadline passed)" in ended[0] and len(w.registry.read) == read + 1
        assert w.node.esr_progress.get("esr_last_block") == w.registry.head
    round_of(w)
    assert len(w.registry.read) == read + 2 and cids_of(w) == {CIDS[1], CIDS[2]} and unread_of(w) == {}


# ------------------------------------------------------ the mirror's pass

def a_round_of_the_loop(agent, monkeypatch, w):
    """One round of run_esr_replication_loop with what the loop makes after
    it, at the clock of `w`."""
    def sleep(seconds):
        if seconds == float(agent.config.esr_replication_interval_seconds):
            raise RoundEnded
    monkeypatch.setattr(agent, "time", SimpleNamespace(time=lambda: time.time() + w.clock[0], sleep=sleep,
                                                       monotonic=time.monotonic))
    with pytest.raises(RoundEnded):
        w.node.run_esr_replication_loop()


def test_the_mirrors_pass_takes_what_is_current_no_more_and_keeps_a_current_state_and_a_registered_image(
        agent, monkeypatch, world):
    w = world(mirror=True)
    result, body, image, latest = CIDS[4], CIDS[5], CIDS[6], CIDS[7]
    w.chain.results = {300: f"v3:0xdead:{CID}"}
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.registry.commit(KEYS[1], CIDS[1], 1)
    a_round_of_the_loop(agent, monkeypatch, w)
    w.registry.commit(KEYS[1], CIDS[2], 2)
    w.node.esr_progress.add("registered_images", {image: {"compose": "", "pinned_cids": [image]}})
    w.kubo.pinned.update((result, body, image, latest))
    # A superseded state, the result of an order past the scan, a body that
    # is the latest no more, and entries of a registered image and of a
    # current state older than any retention.
    old(w, CIDS[1], result, body, image, CIDS[0])
    w.clock[0] = 3601
    a_round_of_the_loop(agent, monkeypatch, w)
    assert sorted(asked(w, "pin/rm")) == sorted((CIDS[1], result, body))
    assert set(w.node.ipfs_cache.get_values) == {CIDS[0], CIDS[2], CID}
    assert {CIDS[0], CIDS[2], CID, image} <= w.kubo.pinned
    assert w.node.storage.removed == [] and agent._registered_image_gc["due"] is True


def test_the_mirrors_pass_is_not_made_while_its_last_whole_scan_is_older_than_the_interval(agent, monkeypatch, world,
                                                                                            caplog):
    w = world(mirror=True)
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.registry.head += 100
    a_round_of_the_loop(agent, monkeypatch, w)
    w.registry.commit(KEYS[0], CIDS[1], 2)
    w.kubo.pinned.add(OLD_CID)
    old(w, CIDS[0], OLD_CID)
    w.clock[0], w.registry.away = 3700, True
    with caplog.at_level(logging.INFO, logger=LOGGER.name):
        a_round_of_the_loop(agent, monkeypatch, w)
    assert asked(w, "pin/rm") == [] and caplog.messages.count(NO_WHOLE_SCAN) == 1
    old(w, CIDS[0])
    w.clock[0], w.registry.away = 4000, False
    a_round_of_the_loop(agent, monkeypatch, w)
    assert sorted(asked(w, "pin/rm")) == sorted((CIDS[0], OLD_CID)) and CIDS[1] in w.kubo.pinned


def test_the_mirrors_pass_is_made_once_an_interval_and_none_by_a_nodes_replication(agent, monkeypatch, world):
    w = world(mirror=True)
    passes = []
    judge = w.node._EtnyPoXNode__judge_pin_cache
    w.node._EtnyPoXNode__judge_pin_cache = lambda *args, **kwargs: passes.append(w.clock[0]) or judge(*args, **kwargs)
    for seconds in (0, 1800, 3599, 3601, 7000, 7300):
        w.clock[0] = seconds
        a_round_of_the_loop(agent, monkeypatch, w)
    assert passes == [0, 3601, 7300]
    monkeypatch.setattr(agent.config, "replication_only", False)
    w.clock[0] = 20_000
    a_round_of_the_loop(agent, monkeypatch, w)
    assert passes == [0, 3601, 7300]


STATES_ALONE = ("The results and the session bodies this network names were not all read this round: of its pins the "
                "superseded states alone are cleaned up")
NO_WHOLE_SCAN = ("The pins of this network are not cleaned up after this round: no scan of its registry's current states "
                 "was whole in the last 60 minutes")


@pytest.mark.parametrize("fails", ["a result", "the latest version of a session", "the record of a session",
                                   "a range of the sessions' logs"])
def test_after_a_round_that_did_not_read_all_its_roads_name_the_superseded_states_alone_are_unpinned(
        agent, monkeypatch, world, caplog, fails):
    """Key 0's first object is superseded; the current states, a result's
    file, a session's body and a pin no road names stay, whatever their
    entries' age, until the next round that read all."""
    w = world(mirror=True)
    mirror_of(w, CIDS[0], CIDS[5])
    w.registry.commit(KEYS[1], CIDS[1], 1)
    sessions, w3 = w.node._EtnyPoXNode__cas_session_registry.functions, w.node._EtnyPoXNode__w3
    w3.eth.block_number = w.registry.head
    a_round_of_the_loop(agent, monkeypatch, w)
    assert w.kubo.pinned == {CIDS[0], CIDS[1], CID, CIDS[5]} and not w.node.esr_progress.get("states_left")
    w.registry.commit(KEYS[0], CIDS[2], 2)
    w.kubo.pinned.add(OLD_CID)
    old(w, CIDS[0], CIDS[1], CID, CIDS[5], OLD_CID)
    w.chain.results[1] = None
    with monkeypatch.context() as away:
        owner, name = {"a result": (w.chain, "order_result"), "the latest version of a session": (sessions, "latest"),
                       "the record of a session": (sessions, "record"),
                       "a range of the sessions' logs": (w3.eth, "get_logs")}[fails]
        away.setattr(owner, name, lambda *args: 1 / 0)
        with caplog.at_level(logging.INFO, logger=LOGGER.name):
            for w.clock[0] in (3601, 3661, 3721):
                w3.eth.block_number = w.registry.head = w.registry.head + 2
                a_round_of_the_loop(agent, monkeypatch, w)
    assert asked(w, "pin/rm") == [CIDS[0]] and w.kubo.pinned == {CIDS[1], CIDS[2], CID, CIDS[5], OLD_CID}
    assert set(w.node.ipfs_cache.get_values) == w.kubo.pinned
    assert caplog.messages.count(STATES_ALONE) == 1 and agent._registered_image_gc["due"] is True
    w3.eth.block_number = w.registry.head = w.registry.head + 2
    w.clock[0] = 3781
    a_round_of_the_loop(agent, monkeypatch, w)
    assert asked(w, "pin/rm") == [CIDS[0], OLD_CID] and w.node.esr_progress.get("states_left") == []
    assert set(w.node.ipfs_cache.get_values) == {CIDS[1], CIDS[2], CID, CIDS[5]}


def test_a_result_never_answered_holds_the_superseded_states_of_no_later_start(agent, monkeypatch, world):
    """Key 0's first object leaves the table in one process, under the
    retention's age; the pass that unpins it is a later process's, whose every
    round fails to read one result."""
    def unanswered(w):
        w.chain.results = {0: f"v3:0xdead:{CID}", 1: f"v3:0xdead:{OLD_CID}"}
        order_result = w.chain.order_result
        w.chain.order_result = lambda order_id, at: 1 / 0 if order_id == 1 else order_result(order_id, at)
        return w
    w = unanswered(world(mirror=True))
    w.registry.commit(KEYS[0], CIDS[0], 1)
    a_round_of_the_loop(agent, monkeypatch, w)
    w.registry.commit(KEYS[0], CIDS[1], 2)
    w.registry.head += 100
    a_round_of_the_loop(agent, monkeypatch, w)
    assert w.node.esr_progress.get("states_left") == [CIDS[0]] and asked(w, "pin/rm") == []
    for name in ("_shared_caches", "_shared_pin_caches"):
        monkeypatch.setattr(utils, name, {})
    again = unanswered(world(mirror=True, kubo=w.kubo))
    again.registry.commits, again.registry.head = w.registry.commits, w.registry.head + 100
    again.clock[0] = 8 * DAY
    a_round_of_the_loop(agent, monkeypatch, again)
    assert asked(again, "pin/rm") == [CIDS[0]] and again.kubo.pinned == {CIDS[1], CID}
    assert set(again.node.ipfs_cache.get_values) == {CIDS[1], CID}
    assert again.chain.read == []


def test_a_state_that_left_the_table_and_is_named_again_stays_and_a_node_keeps_no_list_of_them(agent, monkeypatch,
                                                                                                 world):
    w = world(mirror=True)
    w.registry.commit(KEYS[0], CIDS[0], 1)
    round_of(w)
    w.registry.commit(KEYS[0], CIDS[1], 2)
    round_of(w)
    assert w.node.esr_progress.get("states_left") == [CIDS[0]]
    w.registry.commit(KEYS[1], CIDS[0], 1)
    round_of(w)
    assert w.node.esr_progress.get("states_left") == []
    w.registry.commit(KEYS[1], CIDS[2], 2)
    round_of(w)
    assert w.node.esr_progress.get("states_left") == [CIDS[0]]
    w.node.ipfs_cache.rem(CIDS[0])
    w.registry.commit(KEYS[2], CIDS[3], 1)
    round_of(w)
    assert w.node.esr_progress.get("states_left") == []
    monkeypatch.setattr(agent.config, "replication_only", False)
    w.node.esr_progress.rem("states_left")
    w.registry.commit(KEYS[2], CIDS[4], 2)
    round_of(w)
    assert w.node.esr_progress.get("states_left") is None and CIDS[4] in cids_of(w)


def test_a_mirror_8_days_under_its_floor_keeps_what_the_network_names_and_unpins_what_it_does_not(agent, monkeypatch,
                                                                                                   world):
    w = world(mirror=True)
    mirror_of(w, CIDS[0], CIDS[5])
    w.node._EtnyPoXNode__w3.eth.block_number = w.registry.head
    w.kubo.pinned.update((CIDS[0], CID, CIDS[5], OLD_CID))
    old(w, CIDS[0], CID, CIDS[5], OLD_CID)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 9))
    a_round_of_the_loop(agent, monkeypatch, w)
    assert asked(w, "pin/rm") == [OLD_CID] and agent._registered_image_gc["due"] is True
    kept = w.node.ipfs_cache
    assert set(kept.get_values) == {CIDS[0], CID, CIDS[5]}
    assert all(time.time() - kept.get_timestamp(cid) < DAY for cid in kept.get_values)


def test_a_result_the_round_names_stays_where_kubo_gave_no_answer_for_its_pin(agent, monkeypatch, world):
    w = world(mirror=True)
    w.kubo.pinned.update((CID, OLD_CID))
    old(w, CID, OLD_CID)
    w.node.storage.is_pinned = lambda cid: 1 / 0
    a_round_of_the_loop(agent, monkeypatch, w)
    assert asked(w, "pin/rm") == [OLD_CID] and w.node.ipfs_cache.contains(CID) and CID in w.kubo.pinned


def test_the_mirrors_collection_runs_once_in_the_hour_after_a_block_was_unpinned_and_not_beside_an_attempt(
        agent, monkeypatch, world):
    w = world(mirror=True)
    collected = []
    w.node.storage.collect_garbage = lambda: collected.append(w.clock[0]) or True
    a_round_of_the_loop(agent, monkeypatch, w)
    assert collected == []
    w.kubo.pinned.add(OLD_CID)
    old(w, OLD_CID)
    w.clock[0] = 3700
    assert agent._registered_image_lock.acquire(blocking=False)
    try:
        a_round_of_the_loop(agent, monkeypatch, w)
    finally:
        agent._registered_image_lock.release()
    assert asked(w, "pin/rm") == [OLD_CID] and collected == []
    w.clock[0] = 3760
    a_round_of_the_loop(agent, monkeypatch, w)
    agent._registered_image_gc["due"] = True
    w.clock[0] = 3800
    a_round_of_the_loop(agent, monkeypatch, w)
    w.clock[0] = 3760 + 3601
    a_round_of_the_loop(agent, monkeypatch, w)
    assert collected == [3760, 3760 + 3601]


# ------------------------------------------------------ a pin given up

def pins_asked(w, cid):
    return asked(w, "files/stat").count(f"/ipfs/{cid}")


def test_a_result_given_up_is_tried_again_after_600_s_doubling_to_21600_s(world, caplog):
    caplog.set_level(logging.INFO)
    w = world(mirror=True)
    w.kubo.unserved.add(CID)
    for _ in range(12):
        round_of(w)
    assert pins_asked(w, CID) == 10
    assert w.node.esr_progress.get("repl_pin_attempts") == {}
    assert w.node.esr_progress.get("repl_pin_failed")[CID][0] == 1
    assert f"protocol result: {CID} not fetchable after 10 attempts across rounds; it is tried again in 600 s" in \
        caplog.messages
    tries = pins_asked(w, CID)
    for delay in (600, 1200, 2400, 4800, 9600, 19_200, 21_600, 21_600):
        w.clock[0] += delay - 5
        round_of(w)
        assert pins_asked(w, CID) == tries, delay
        w.clock[0] += 10
        for _ in range(3):
            round_of(w)
        tries += 1
        assert pins_asked(w, CID) == tries, delay
    w.kubo.unserved.clear()
    w.clock[0] += 21_600
    round_of(w)
    assert CID in w.kubo.pinned and w.node.ipfs_cache.contains(CID)
    assert w.node.esr_progress.get("repl_pin_failed") == {}


def test_a_given_up_body_kubo_holds_is_recorded_and_its_entry_gone(world):
    w = world(mirror=True)
    w.chain.results = {0: None}
    registry, w3 = cas_session_registry_of(CIDS[5])
    w.node._EtnyPoXNode__cas_session_registry = registry
    w.node._EtnyPoXNode__esr = None
    w.node._EtnyPoXNode__w3 = w3
    w.node.esr_progress.add("repl_pin_failed", {CIDS[5]: [3, time.time() + 10_000]})
    round_of(w)
    assert asked(w, "pin/add") == [] and w.node.esr_progress.get("repl_pin_failed") != {}
    w.kubo.pinned.add(CIDS[5])
    w.node._EtnyPoXNode__cas_sessreg_last_block = 0
    round_of(w)
    assert w.node.ipfs_cache.contains(CIDS[5]) and w.node.esr_progress.get("repl_pin_failed") == {}


def test_what_the_roads_name_no_more_leaves_the_tries(world):
    w = world(mirror=True)
    w.kubo.unserved.update((CID, CIDS[0], CIDS[1]))
    w.registry.commit(KEYS[0], CIDS[0], 1)
    round_of(w)
    assert w.node.esr_progress.get("repl_pin_attempts") == {CID: 1}
    assert w.node.esr_progress.get("pin_attempts") == {CIDS[0]: 2}
    w.node.esr_progress.add("repl_pin_failed", {CID: [1, time.time() + 600], OLD_CID: [1, 0]})
    # An order whose result is not read leaves every try as it stands.
    w.chain.results = {250: f"v3:0xdead:{OLD_CID}", 249: None}
    order_result = w.chain.order_result
    w.chain.order_result = lambda order_id, at: 1 / 0 if order_id == 249 else order_result(order_id, at)
    w.kubo.unserved.add(OLD_CID)
    round_of(w)
    assert set(w.node.esr_progress.get("repl_pin_failed")) == {CID, OLD_CID}
    # Order 0 is past the scan of the newest 200, and the pair names another
    # object.
    w.chain.order_result = order_result
    w.registry.commit(KEYS[0], CIDS[1], 2)
    round_of(w)
    assert set(w.node.esr_progress.get("repl_pin_failed")) == {OLD_CID}
    assert w.node.esr_progress.get("repl_pin_attempts") == {} and w.node.esr_progress.get("pin_attempts") == {CIDS[1]: 2}


def test_the_lists_an_earlier_run_left_are_tried_at_the_first_round(world):
    w = world(mirror=True)
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.kubo.unserved.add(CID)
    w.node.esr_progress.add("repl_pin_failed", [CID, OLD_CID])
    w.node.esr_progress.add("pin_failed", [CIDS[0]])
    round_of(w)
    assert pins_asked(w, CID) == 1 and CIDS[0] in w.kubo.pinned
    failed = w.node.esr_progress.get("repl_pin_failed")
    assert set(failed) == {CID} and failed[CID][0] == 1 and failed[CID][1] - time.time() == pytest.approx(600, abs=30)
    assert w.node.esr_progress.get("pin_failed") == {}


# ------------------------------------------------------ a node's round

def watched(w):
    """Storage.pin_add_watched that asks its watch once before the pin
    lands."""
    def pin_add_watched(cid, timeout, watch, **values):
        w.kubo.calls.append(("watched", cid))
        why = watch()
        if why is not None:
            raise utils.PinAborted(why)
        w.kubo.pinned.add(cid)
    w.node.storage.pin_add_watched = pin_add_watched


def test_a_nodes_round_pins_the_states_and_the_latest_bodies_and_asks_no_result_and_no_image(world):
    w = world()
    registry, w3 = cas_session_registry_of(CIDS[5])
    w.node._EtnyPoXNode__cas_session_registry = registry
    w3.eth.block_number = w.registry.head
    w.registry.commit(KEYS[0], CIDS[0], 1, block=w.registry.head)
    w.node._EtnyPoXNode__w3 = w3
    w.node._EtnyPoXNode__replicate_registered_images = lambda: 1 / 0
    round_of(w)
    assert w.kubo.pinned == {CIDS[0], CIDS[5]} and w.chain.read == []
    assert set(w.node.ipfs_cache.get_values) == {CIDS[0], CIDS[5]}


def test_no_round_of_a_node_begins_while_the_slot_is_held_and_the_next_scans_from_the_block_left(agent, world):
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    round_of(w)
    block, calls, scans = w.registry.head, len(w.kubo.calls), len(w.registry.scans)
    w.registry.commit(KEYS[1], CIDS[1], 1)
    assert agent.try_acquire_task_slot(OTHER_NET)
    try:
        round_of(w)
        assert len(w.registry.scans) == scans and len(w.kubo.calls) == calls and cids_of(w) == {CIDS[0]}
    finally:
        agent.release_task_slot(OTHER_NET)
    round_of(w)
    assert w.registry.scans[scans:] == [(block - 8, block + 10)] and CIDS[1] in w.kubo.pinned


def test_a_nodes_round_pins_nothing_more_once_the_slot_is_taken(agent, world):
    w = world()
    for key, cid in zip(KEYS, CIDS):
        w.registry.commit(key, cid, 1)
    watched(w)
    pin = w.node.storage.pin_add_watched

    def taking(cid, timeout, watch, **values):
        pin(cid, timeout, watch)
        assert agent.try_acquire_task_slot(OTHER_NET)
    w.node.storage.pin_add_watched = taking
    try:
        round_of(w)
    finally:
        agent.release_task_slot(OTHER_NET)
    assert asked(w, "watched") == sorted(CIDS[:4])[:1] and w.node.esr_progress.get("pin_attempts") is None


@pytest.mark.parametrize("taken", ["in a state's first try", "in the read of a root's size", "while a pin runs"])
def test_a_node_tries_no_pin_again_and_ends_the_one_under_way_once_the_slot_is_taken(agent, world, caplog, taken):
    caplog.set_level(logging.INFO)
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    watched(w)
    storage, take = w.node.storage, lambda: agent.try_acquire_task_slot(OTHER_NET)
    pin, size = storage.pin_add_watched, storage.stated_size
    if taken == "in the read of a root's size":
        storage.stated_size = lambda cid, timeout: take() and size(cid, timeout)
    else:
        def taking(cid, timeout, watch, **values):
            assert take()
            if taken == "in a state's first try":
                w.kubo.calls.append(("watched", cid))
                raise Exception("no answer")
            pin(cid, timeout, watch)
        storage.pin_add_watched = taking
    try:
        round_of(w)
    finally:
        agent.release_task_slot(OTHER_NET)
    first = taken == "in a state's first try"
    assert w.kubo.pinned == set() and asked(w, "files/stat") == [f"/ipfs/{CIDS[0]}"]
    assert len(asked(w, "watched")) == (0 if taken == "in the read of a root's size" else 1)
    assert w.node.esr_progress.get("pin_attempts") == ({CIDS[0]: 1} if first else None)
    assert [m for m in caplog.messages if CIDS[0] in m] == (
        [f"ESR state: pin attempt 1/10 for {CIDS[0]} failed (no answer)"] if first else [])
    storage.pin_add_watched, storage.stated_size = pin, size
    round_of(w)
    assert w.kubo.pinned == {CIDS[0]}


def test_a_node_pins_no_session_body_once_the_slot_is_taken(agent, world):
    w = world()
    w.node._EtnyPoXNode__cas_session_registry, w3 = cas_session_registry_of(CIDS[5])
    w.node._EtnyPoXNode__w3 = w3
    functions = w.node._EtnyPoXNode__cas_session_registry.functions
    latest = functions.latest

    def taking(name):
        assert agent.try_acquire_task_slot(OTHER_NET)
        return latest(name)
    functions.latest = taking
    try:
        round_of(w)
    finally:
        agent.release_task_slot(OTHER_NET)
    assert w.kubo.calls == []
    functions.latest = latest
    w3.eth.block_number += 1
    round_of(w)
    assert w.kubo.pinned == {CIDS[5]}


def test_a_range_of_the_sessions_logs_not_read_is_read_by_the_next_round(world):
    """A session registered at block 2,500, whose range of 1,000 blocks the
    RPC gives no answer for at the first round."""
    w = world()
    w.node._EtnyPoXNode__cas_session_registry, w3 = cas_session_registry_of(CIDS[5])
    w.node._EtnyPoXNode__w3 = w3
    w3.eth.block_number = 10_000
    log, ranges, away = {"topics": [b"t", b"\x01" * 32]}, [], [True]

    def get_logs(query):
        ranges.append((query["fromBlock"], query["toBlock"]))
        holds = query["fromBlock"] <= 2500 <= query["toBlock"]
        if holds and away[0]:
            raise ConnectionError("no answer")
        return [log] if holds else []
    w3.eth.get_logs = get_logs
    round_of(w)
    assert ranges == [(0, 999), (1000, 1999), (2000, 2999)] and w.kubo.pinned == set()
    assert w.node._EtnyPoXNode__replicate_cas_session_registry(lambda cid: True) is None
    away[0] = False
    del ranges[:]
    round_of(w)
    assert ranges[0] == (2000, 2999) and ranges[-1] == (10_000, 10_000) and w.kubo.pinned == {CIDS[5]}


SESSION_REGISTERED = {"type": "event", "name": "SessionRegistered", "anonymous": False, "inputs": [
    {"name": "id", "type": "bytes32", "indexed": True}, {"name": "name", "type": "string", "indexed": False},
    {"name": "version", "type": "uint32", "indexed": False}, {"name": "creator", "type": "address", "indexed": False},
    {"name": "hashAlgo", "type": "uint8", "indexed": False}]}


def sessions_of(agent, w, sessions):
    """A SessionRegistry on a chain of its own at block 10,000, read by the
    agent's own ABI: `sessions`, {id: (block, name, body CID, image CID)}, the
    names and CIDs bytes, each logged, the latest of a name its last. Returns
    (the chain, the ids `record` was asked, what each record answers by id: an
    exception raised, False for a record not there)."""
    address, creator = "0x" + "44" * 20, "0x" + "22" * 20
    chain = chain_stand_in.Chain(head=10_000)
    chain.contracts[address] = chain_stand_in.Contract(
        address, json.loads(agent.CAS_SESSION_REGISTRY_ABI) + [SESSION_REGISTERED])
    records, asked, answers = {}, [], {}
    for version, (session, (block, name, body, image)) in enumerate(sessions.items(), start=1):
        records[session] = (session, creator, name, version, body, image, 0, 1_800_000_000, True)
        chain.emit(address, "SessionRegistered", block, id=session, name=name, version=version, creator=creator,
                   hashAlgo=0)

    def record(args, block):
        asked.append(args[0])
        answer = answers.get(args[0], True)
        return (chain_stand_in.Revert("no answer") if isinstance(answer, Exception) else
                records[args[0]][:-1] + (answer,))
    chain.answer(address, "record", record)
    chain.answer(address, "latest", lambda args, block: [
        session for session, entry in records.items() if entry[2] == args[0].encode()][-1])
    w3 = Web3(chain)
    w.node._EtnyPoXNode__cas_session_registry = w3.eth.contract(
        address=Web3.to_checksum_address(address), abi=agent.CAS_SESSION_REGISTRY_ABI)
    w.node._EtnyPoXNode__w3 = w3
    return chain, asked, answers


@pytest.mark.parametrize("answer", [ConnectionError("no answer"), False], ids=["no answer", "a record not there yet"])
def test_a_session_whose_record_was_not_read_is_read_by_the_next_round_and_the_later_ones_by_this(agent, world, answer):
    w = world()
    first, second = b"\x01" * 32, b"\x02" * 32
    chain, asked, answers = sessions_of(agent, w, {
        first: (2500, b"session-a", CIDS[5].encode(), b""), second: (7500, b"session-b", CIDS[6].encode(), b"")})
    answers[first] = answer
    queried = lambda: [int(params[0]["fromBlock"], 16) for method, params in chain.requests if method == "eth_getLogs"]
    assert w.node._EtnyPoXNode__replicate_cas_session_registry(w.node._EtnyPoXNode__mirror_pin()) is None
    assert w.kubo.pinned == {CIDS[6]} and asked == [first, second, second] and queried()[-1] == 10_000
    answers.clear()
    del asked[:], chain.requests[:]
    assert w.node._EtnyPoXNode__replicate_cas_session_registry(w.node._EtnyPoXNode__mirror_pin()) == {CIDS[5], CIDS[6]}
    assert w.kubo.pinned == {CIDS[5], CIDS[6]} and queried()[0] == 2000 and asked[:2] == [first, second]
    # A round at the same head reads no range and names the latest bodies; one
    # at a head below it is not whole.
    del chain.requests[:]
    assert w.node._EtnyPoXNode__replicate_cas_session_registry(w.node._EtnyPoXNode__mirror_pin()) == {CIDS[5], CIDS[6]}
    assert queried() == []
    chain.lag = 5
    assert w.node._EtnyPoXNode__replicate_cas_session_registry(w.node._EtnyPoXNode__mirror_pin()) is None


def test_a_session_whose_names_or_cids_are_no_text_names_no_body_and_counts_as_read(agent, world):
    w = world()
    sessions = {b"\x01" * 32: (100, b"session-\xff", CIDS[4].encode(), b""),
                b"\x02" * 32: (200, b"session-b", CIDS[5].encode() + b"\xfe", b""),
                b"\x03" * 32: (300, b"session-c", CIDS[6].encode(), b"\xfd")}
    chain, asked, _ = sessions_of(agent, w, sessions)
    assert w.node._EtnyPoXNode__replicate_cas_session_registry(w.node._EtnyPoXNode__mirror_pin()) == {CIDS[6]}
    assert w.kubo.pinned == {CIDS[6]} and asked[:3] == list(sessions)
    assert sorted(w.node.esr_progress.get("cas_session_names")) == ["session-b", "session-c"]
    del asked[:]
    chain.mine(1)
    assert w.node._EtnyPoXNode__replicate_cas_session_registry(w.node._EtnyPoXNode__mirror_pin()) == {CIDS[6]}
    assert asked == [b"\x02" * 32, b"\x03" * 32]


@pytest.mark.parametrize("lesser", ["/", "the network's folder"])
def test_a_node_leaves_its_storage_free_on_the_lesser_of_its_folders_filesystem_and_the_root(agent, monkeypatch, world,
                                                                                             lesser):
    w = world()
    w.chain.record = record_of(100)
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.kubo.stated[CIDS[0]] = 60 * MIB
    free = {True: 100 * GIB + 50 * MIB, False: 500 * GIB}
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_storage_bytes",
                        staticmethod(lambda path: (2000 * GIB, free[(path == "/") == (lesser == "/")])))
    round_of(w)
    assert w.kubo.pinned == set()
    free[True] += 20 * MIB
    round_of(w)
    assert w.kubo.pinned == {CIDS[0]}


def test_a_state_that_does_not_fit_beside_the_storage_the_record_states_is_not_pinned(world, caplog):
    caplog.set_level(logging.INFO)
    w = world()
    w.chain.record = record_of(100)
    w.free[0] = 100 * GIB + 50 * MIB
    for key, cid, size in zip(KEYS, CIDS, (60 * MIB, 40 * MIB)):
        w.registry.commit(key, cid, 1)
        w.kubo.stated[cid] = size
    for _ in range(3):
        round_of(w)
    assert w.kubo.pinned == {CIDS[1]} and w.node.esr_progress.get("pin_attempts") is None
    assert [m for m in caplog.messages if CIDS[0] in m] == [
        f"ESR state: {CIDS[0]} is not pinned: its root states {60 * MIB} bytes, which do not fit beside the "
        f"{100 * GIB} free bytes the node leaves"]
    w.free[0] += 20 * MIB
    round_of(w)
    assert w.kubo.pinned == {CIDS[0], CIDS[1]}


def test_a_nodes_pin_is_ended_where_the_free_bytes_fall_under_what_it_leaves(world, caplog):
    caplog.set_level(logging.INFO)
    w = world()
    w.chain.record = record_of(100)
    w.free[0] = 100 * GIB + 50 * MIB
    w.registry.commit(KEYS[0], CIDS[0], 1)
    watched(w)
    falls = w.node.storage.pin_add_watched

    def falling(cid, timeout, watch, **values):
        w.free[0] = 100 * GIB - 1
        falls(cid, timeout, watch)
    w.node.storage.pin_add_watched = falling
    round_of(w)
    assert w.kubo.pinned == set() and not w.node.ipfs_cache.contains(CIDS[0])
    assert w.node.esr_progress.get("pin_attempts") == {CIDS[0]: 1}
    assert any(f"the disk holds {100 * GIB - 1} bytes free, fewer than the {100 * GIB} the node leaves" in m
               for m in caplog.messages)


@pytest.mark.parametrize("record", [record_of(200, admitted=False), record_of(200, expires_at=1_799_999_999)],
                         ids=["not admitted", "expired"])
def test_with_no_record_in_force_the_floor_alone_stands(world, record):
    w = world()
    w.chain.record = record
    w.free[0] = 10 * GIB + 2 * MIB
    for key, cid, size in zip(KEYS, CIDS, (3 * MIB, MIB)):
        w.registry.commit(key, cid, 1)
        w.kubo.stated[cid] = size
    round_of(w)
    assert w.kubo.pinned == {CIDS[1]}


def test_a_record_that_is_not_read_pins_nothing_that_round_said_once(world, caplog):
    caplog.set_level(logging.INFO)
    w = world()
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.chain.record = ConnectionError("no answer")
    for _ in range(3):
        round_of(w)
    assert w.kubo.pinned == set() and asked(w, "files/stat") == [] and cids_of(w) == {CIDS[0]}
    assert [m for m in caplog.messages if "record was not read" in m] == [
        "The node's record was not read (no answer): no state and no session body is pinned until it is"]
    w.chain.record = record_of(37)
    round_of(w)
    assert w.kubo.pinned == {CIDS[0]}


def test_the_mirror_pins_a_state_above_the_floor_whatever_a_record_says(agent, monkeypatch, world):
    w = world(mirror=True)
    w.chain.record = record_of(255)
    w.free[0] = 20 * GIB
    w.registry.commit(KEYS[0], CIDS[0], 1)
    w.kubo.stated[CIDS[0]] = 15 * GIB
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 9))
    round_of(w)
    assert CIDS[0] not in w.kubo.pinned
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 20))
    round_of(w)
    assert CIDS[0] in w.kubo.pinned


def mirror_of(w, state, body):
    """The registry of `w` names the state `state`, its SessionRegistry one
    session of the body `body`, and its one order's result CID. Returns a
    round of it, ten blocks on."""
    w.registry.commit(KEYS[0], state, 1)
    w.node._EtnyPoXNode__cas_session_registry, sessions = cas_session_registry_of(body)
    w.node._EtnyPoXNode__w3 = sessions

    def later_round():
        w.registry.head += 10
        sessions.eth.block_number = w.registry.head
        round_of(w)
    return later_round


def test_the_mirrors_pin_of_a_state_or_a_session_body_ends_where_kubo_holds_more_than_its_root_states(world, caplog):
    caplog.set_level(logging.INFO)
    w = world(mirror=True)
    later_round = mirror_of(w, CIDS[0], CIDS[5])
    watched(w)
    # A root of `stated` bytes takes a 64th and 1 MiB more.
    for cid in (CIDS[0], CIDS[5]):
        w.kubo.stated[cid], w.held[cid] = 64 * MIB, 66 * MIB + 1
    later_round()
    assert w.kubo.pinned == {CID} and asked(w, "watched") == [CIDS[0], CIDS[0], CID, CIDS[5]]
    assert w.node.esr_progress.get("pin_attempts") == {CIDS[0]: 2}
    assert w.node.esr_progress.get("repl_pin_attempts") == {CIDS[5]: 1}
    assert [m for m in caplog.messages if CIDS[5] in m] == [
        f"CAS session body: pin attempt 1/10 for {CIDS[5]} failed (Kubo holds {66 * MIB + 1} bytes of it, more than the "
        f"{66 * MIB} a root that states {64 * MIB} bytes takes)"]
    w.held.update({CIDS[0]: 66 * MIB, CIDS[5]: 66 * MIB})
    later_round()
    assert w.kubo.pinned == {CIDS[0], CID, CIDS[5]}


def test_the_mirror_begins_no_pin_under_its_floor_and_says_so_once_a_round(agent, monkeypatch, world, caplog):
    w = world(mirror=True)
    later_round = mirror_of(w, CIDS[0], CIDS[5])
    w.registry.commit(KEYS[1], CIDS[1], 1)
    free = [9]
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: free[0]))
    said = ("Free storage 9GB is below ESR_MIN_FREE_STORAGE_GB (10GB): this round pins no state, no result and no "
            "session body Kubo does not hold")
    for rounds in (1, 2):
        later_round()
        assert w.kubo.pinned == set() and asked(w, "files/stat") == asked(w, "pin/add") == []
        assert [m for m in caplog.messages if "ESR_MIN_FREE_STORAGE_GB" in m] == [said] * rounds
    assert not any(w.node.esr_progress.get(name) for name in ("pin_attempts", "repl_pin_attempts"))
    free[0] = 10
    later_round()
    assert w.kubo.pinned == {CIDS[0], CIDS[1], CID, CIDS[5]}


def test_a_mirrors_pin_under_way_ends_where_the_disk_falls_under_its_floor(agent, monkeypatch, world, caplog):
    caplog.set_level(logging.INFO)
    w = world(mirror=True)
    later_round = mirror_of(w, CIDS[0], CIDS[5])
    watched(w)
    free = [10]
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: free[0]))
    pin = w.node.storage.pin_add_watched

    def falling(cid, timeout, watch, **values):
        free[0] = 9
        pin(cid, timeout, watch)
    w.node.storage.pin_add_watched = falling
    later_round()
    assert w.kubo.pinned == set() and asked(w, "watched") == [CIDS[0]]
    assert f"ESR state: pin attempt 1/10 for {CIDS[0]} failed (the disk fell under 10GB free)" in caplog.messages


def test_a_root_whose_size_is_not_read_is_a_failed_try_of_the_mirrors_and_ten_in_a_row_probe_the_local_daemon(world):
    w = world(mirror=True)
    later_round = mirror_of(w, CIDS[0], CIDS[5])
    w.kubo.unserved.update((CIDS[0], CIDS[5]))
    storage = w.node.storage
    storage.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    restarts, kubo = [], storage._api_call
    storage.restart_ipfs_service = lambda: restarts.append(len(asked(w, "files/stat")))

    def unanswered(command, params=None, **values):
        if command == "version":
            raise ConnectionError("no answer")
        return kubo(command, params, **values)
    storage._api_call = unanswered
    # A round's tries: the state's two, the result's one, which Kubo makes in
    # the first round, and the body's one.
    later_round()
    assert w.node.esr_progress.get("pin_attempts") == {CIDS[0]: 2}
    assert w.node.esr_progress.get("repl_pin_attempts") == {CIDS[5]: 1} and w.kubo.pinned == {CID}
    for _ in range(4):
        later_round()
    # The tenth in a row since the result's is the fourth round's last.
    assert restarts == [4 + 3 * 3]


def test_the_registered_images_of_an_earlier_run_are_released_once_on_a_node(agent, world, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    w = world()
    unpinning(w)
    shared = utils.ListCacheWithTimestamp.shared(100, tmp_path / CACHES / "other.txt", LOGGER)
    shared.add(CIDS[2])
    w.kubo.pinned.update(CIDS[:4])
    images = {CIDS[0]: {"compose": CIDS[1], "pinned_cids": [CIDS[0], CIDS[1]], "verified_under": "bounds"},
              CIDS[2]: {"compose": CIDS[1], "pinned_cids": [CIDS[2]]}, CIDS[3]: {"compose": "", "pinned": True}}
    w.node.esr_progress.add("registered_images", images)
    fails = w.node.storage.unpin
    w.node.storage.unpin = lambda cid: 1 / 0
    round_of(w)
    assert set(w.node.esr_progress.get("registered_images")) == set(images)
    w.node.storage.unpin = fails
    round_of(w)
    # The image another network's pin cache names, and the one whose entry
    # says no pin of this road, stay as they are and are named.
    assert asked(w, "pin/rm") == CIDS[:2] and w.node.esr_progress.get("registered_images") is None
    assert (f"The 3 registered image(s) an earlier run of the agent recorded are the mirror's to keep: 2 CID(s) of "
            f"them are unpinned; {CIDS[2]} stay pinned for another record of the node; the record names no pin of "
            f"{CIDS[3]}, and what was pinned of them stays") in caplog.messages
    assert agent._registered_image_gc["due"] is True
    round_of(w)
    assert asked(w, "pin/rm") == CIDS[:2]


# ------------------------------------------- the files of the results

def test_a_results_file_is_pinned_up_to_file_max_bytes_of_the_set_in_force_at_its_orders_approval(world, caplog):
    caplog.set_level(logging.INFO)
    w = world(mirror=True)
    w.chain.results = {n: f"v3:0xdead:{CIDS[n]}" for n in range(4)}
    sizes = (104_857_600, 104_857_601, 62_914_560, 62_914_561)
    w.kubo.stated = dict(zip(CIDS, sizes))
    # Orders 2 and 3 were approved under a set, the two before them under none.
    w.chain.params = lambda t: SimpleNamespace(fileMaxBytes=62_914_560) if t >= 1_700_000_002 else None
    for _ in range(3):
        round_of(w)
    assert w.kubo.pinned == {CIDS[0], CIDS[2]} and w.node.esr_progress.get("repl_pin_attempts") is None
    assert [m for m in caplog.messages if "is not pinned" in m] == [
        f"protocol result: {CIDS[3]} is not pinned: its root states 62914561 bytes, more than the 62914560 of "
        f"fileMaxBytes",
        f"protocol result: {CIDS[1]} is not pinned: its root states 104857601 bytes, more than the 104857600 of "
        f"fileMaxBytes"]


def test_a_result_whose_size_is_not_read_pins_nothing_that_round_and_is_asked_again(world, caplog):
    caplog.set_level(logging.INFO)
    w = world(mirror=True)
    w.kubo.unserved.add(CID)
    round_of(w)
    assert asked(w, "pin/add") == [] and pins_asked(w, CID) == 1
    assert len([m for m in caplog.messages if CID in m]) == 1
    w.kubo.unserved.clear()
    round_of(w)
    assert asked(w, "pin/add") == [CID] and w.node.ipfs_cache.contains(CID)


def test_a_results_tree_that_holds_more_than_its_root_states_ends_at_the_watch(world, caplog):
    caplog.set_level(logging.INFO)
    w = world(mirror=True)
    watched(w)
    w.kubo.stated[CID] = 640
    allowance = 640 + 10 + MIB
    w.held[CID] = allowance + 1
    round_of(w)
    assert asked(w, "watched") == [CID] and w.kubo.pinned == set() and not w.node.ipfs_cache.contains(CID)
    assert any(f"Kubo holds {allowance + 1} bytes of it, more than the {allowance} a root that states 640 bytes takes"
               in m for m in caplog.messages)
    w.held[CID] = allowance
    round_of(w)
    assert w.kubo.pinned == {CID}


def test_the_forms_of_the_tries_stay_json(world):
    w = world(mirror=True)
    w.kubo.unserved.add(CID)
    for _ in range(11):
        round_of(w)
    with open(w.node.esr_progress.filepath, encoding="utf-8") as f:
        held = json.load(f)
    assert list(held["repl_pin_failed"]) == [CID] and held["current_states"] == {}
