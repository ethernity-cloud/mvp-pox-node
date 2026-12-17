"""
Helpers of the Ethernity CLOUD node agent (EtnyPoXNode).

- Storage: the agent's IPFS client, over a Kubo daemon's HTTP API. Checks and
  upgrades a local daemon's version, keeps the swarm peering list and the
  connections to the configured peers, fetches content from the daemon or
  from an HTTP gateway (a tar archive of a file or a directory from each,
  unpacked by unpack_archive), adds, pins, announces and garbage-collects,
  and spools
  result pins that have not landed yet. Version upgrades and the shared
  version cache are serialized across the network threads with module-level
  locks.
- Cache, ListCache, MergedOrdersCache, ResourceRefusals: file-backed caches
  with an item limit, rewritten whole on each change. ListCacheWithTimestamp,
  a network's pin cache: written whole at each write asked, the changes of a
  batch at its end or with an earlier write another thread asks for.
- HardwareInfoProvider: CPU count, free memory and free storage.
- Functions on CIDs, enclave container states, order records, compose files
  and image trees, used by the agent.
- result_transaction: reads an order's transaction.txt.
"""

import base64
import errno
import hashlib
import json
import os
import io
import shutil
import socket
import stat
import subprocess
import uuid
import math
import urllib.request
import time
import re
import secrets
import signal
import requests
from pathlib import Path
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor, as_completed
from requests.adapters import HTTPAdapter
import urllib3.exceptions
from urllib3.fields import RequestField
from urllib3.filepost import choose_boundary
from collections import OrderedDict
from collections import deque, namedtuple
import psutil
import tarfile
import tempfile
import contextlib

import threading

from constants import CANCEL_ATTEMPTS, DP_REFRESH_MARGIN_SECONDS, ESR_LEDGER_CAP, MAX_TIP, RESULT_SEND_GRACE_SECONDS, TIP_HOURS
from cache_config import IPFS_CACHE_FILE, TESTED_LAS_PREFIX, tested_las_files
import compose_form
import json_bound

upgrade_lock = threading.Lock()
global_version_lock = threading.Lock()
# Serializes `systemctl restart ipfs` across network threads
# (Storage.restart_ipfs_service): the lock covers the decision, the stamp and
# the restart command alone, and no call to Kubo's API is made while it is
# held. The list holds the time.monotonic() of the last restart, -inf before
# the first, so it can be mutated under the lock without a global declaration
# at each use; a clock set back or forward moves no restart.
_ipfs_restart_lock = threading.Lock()
_ipfs_last_restart = [-math.inf]
IPFS_RESTART_COOLDOWN = 60
# The most seconds `systemctl restart ipfs` runs before it is ended: the
# bounds systemd gives a unit's stop and its start where the unit sets none
# (DefaultTimeoutStopSec and DefaultTimeoutStartSec, 90 s each). The node's
# ipfs.service (ubuntu/etc/systemd/system/ipfs.service) sets no
# TimeoutStopSec and sets TimeoutStartSec=infinity with Type=notify, so
# systemctl's own wait for the restart has no bound. The bound ends the
# systemctl process; the unit's job it asked for goes on in systemd.
IPFS_RESTART_COMMAND_SECONDS = 180
# A Kubo version as Storage._is_version_outdated compares it: one to four
# numbers of one to nine ASCII digits separated by dots (Kubo's version
# endpoint answers such as 0.43.1).
KUBO_VERSION_TEXT = re.compile(r'[0-9]{1,9}(?:\.[0-9]{1,9}){0,3}')
# Whether the last restart command was ended at IPFS_RESTART_COMMAND_SECONDS:
# the next restart is decided only after systemd's ActiveState of the unit is
# read (Storage.restart_ipfs_service), under _ipfs_restart_lock.
_ipfs_restart_ended = [False]
# The most seconds `systemctl show -p ActiveState --value ipfs` runs.
IPFS_UNIT_STATE_SECONDS = 10
# The ActiveState values of a unit whose job is in progress (systemd's
# unit_active_state_to_string): no restart command is issued over them.
IPFS_UNIT_IN_PROGRESS = ('activating', 'deactivating', 'reloading')
# The most seconds a thread waits for _ipfs_restart_lock: the restart
# command's bound, and 10 s for the decision, the stamp and the end of the
# command that subprocess.run makes after the bound.
IPFS_RESTART_LOCK_WAIT_SECONDS = IPFS_RESTART_COMMAND_SECONDS + 10
# Bookkeeping of the local daemon's self-heal, shared by every Storage instance
# in the process (one daemon): the last redial and the current cooldown per
# swarm peer. A peer is redialed at most once per its cooldown, which doubles
# on each failed redial up to IPFS_HEAL_MAX_COOLDOWN and resets on success.
# The lock is held only while these stamps are read and written, never across
# an API call.
_ipfs_heal_lock = threading.Lock()
_ipfs_last_redial = {}
_ipfs_redial_cooldown = {}
IPFS_HEAL_COOLDOWN = 120
IPFS_HEAL_MAX_COOLDOWN = 1800
# Serializes the read-compare-write of Datastore.StorageMax across the Storage
# instances of the process; held across the two bounded API calls it covers.
_ipfs_storage_lock = threading.Lock()
# The CIDs a holder of this process holds (Storage.fetch_of): {cid: [the
# holders, whether one of them made its pin]}. A holder is a fetch (from
# before its first ask of Kubo to its end), a replication road and the
# node's own pins (pin_bytes_deferred, drain_pending_pins) across their pin
# and their record; the pin a fetch made is released by the last holder of
# the CID to end. _releases_in_flight names the CIDs whose release runs; a
# new holder waits on _fetches_holding_changed for its end. The registry is
# keyed by the CID alone: one Kubo serves the Storage of every network of
# the process, since the process has one IPFS connect URL (IPFS_CONNECT_URL,
# --ipfs_connect_url, config.ipfs_connect_url_default) and no network sets
# another. Another process on the same Kubo keeps a registry and pin caches
# of its own, which this one does not read; a release removes only a pin
# its own fetch made after Kubo answered pin/ls that the CID was not pinned.
_fetches_holding = {}
_releases_in_flight = set()
_fetches_holding_changed = threading.Condition()
# The holds that keep Kubo's garbage collection of this process from running
# (hold_collection, Storage.collect_garbage): their count.
_collection_holds = [0]
_collection_holds_lock = threading.Lock()
# The files Storage.spooled_read makes in the directory of the spool of
# pending pins (Storage._pending_pin_dir), each named SPOOL_READ_PREFIX, a
# random part and SPOOL_READ_SUFFIX: an object of an order's bucket read
# there before Storage.pin_spooled_read files it under its CID. The reads
# of this process under way are _spool_reads (their absolute paths), under
# _spool_reads_lock; drain_pending_pins removes every other file of those
# names in the directory, which a process stopped between a read and its
# filing leaves.
SPOOL_READ_PREFIX = 'bucket-object.'
SPOOL_READ_SUFFIX = '.read'
_spool_reads = set()
_spool_reads_lock = threading.Lock()
# The MFS folder of the trees the agent holds (Storage.hold_tree), one for
# the Storages of the process, which share one Kubo. A hold is the MFS
# reference <TREE_HOLD_FOLDER>/<time.time() of the hold, in whole
# seconds>-<cid> of a tree's root (files/cp of /ipfs/<cid>); it keeps the
# blocks of the tree Kubo holds through every garbage collection while the
# collection of everything else goes on, and its files/rm ends it. Measured on
# Kubo 0.43.1: such a reference of a 3 GiB tree fetched in part kept the
# tree's 345,076,855 local bytes through a collection that collected an
# unpinned file; after its files/rm a collection left the tree's root block
# alone; the files/cp took 0.01 s and fetched nothing; the blocks a pin
# fetched after the files/cp were kept through a collection too, and a
# collection asked while a pin ran
# answered only after that pin had ended. The holds stand in Kubo, so a
# restart of the process keeps them; every entry of the folder is a hold.
#
# One pass bounds the holds (Storage._pass_tree_holds), run before every
# garbage collection the agent asks (Storage.collect_garbage) and before a
# hold is made (Storage.hold_tree): it lists the holds in Kubo and measures
# the trees of those that stand (local_size: the agent's walk of a tree's
# blocks, each call the read of one block Kubo holds, asking no peer, each
# block asked once however many links reach it; a tree the walk does not
# read ends its hold, or is not held), and after it at most
# TREE_HOLDS_MAX holds stand whose trees held, as measured in that pass, at
# most TREE_HOLDS_MAX_BYTES of Kubo's blocks together. The end of every
# fetch of a held tree (Storage.fetch_of), of either kind and whatever that
# end, ends its holds, but the end by its deadline of a directory's fetch,
# which makes the tree's hold anew (Storage.download_many).
TREE_HOLD_FOLDER = '/ecld-held'
# A hold ends at the first pass after it is this old: 24 h, the default age
# past which the agent places no order on a DO request
# (DO_REQUEST_MAX_AGE_SECONDS).
TREE_HOLD_SECONDS = 24 * 3600
# The most holds at once: 4, a chosen value; an order fetches one tree, and
# the holds are the trees of the latest fetches a deadline ended.
TREE_HOLDS_MAX = 4
# The most bytes the holds keep together, each hold counted by the bytes of
# its tree Kubo holds (Storage.local_size): 3 GiB, the default of
# REGISTERED_IMAGE_MAX_BYTES (the largest registered tree the mirror pins),
# so that one such tree is held whole.
TREE_HOLDS_MAX_BYTES = 3 * 1024 ** 3
# The bound in all of one pass over the holds (Storage._pass_tree_holds), in
# seconds: its listing and its measurements each take what is left of it as
# Kubo's own time-out of the call, and a hold whose tree is not measured by
# then ends. They end within it where Kubo ends its calls at their time-out,
# and at most Storage.KUBO_ANSWER_MARGIN_SECONDS later (90 s) where Kubo
# gives no answer then. A taker of _tree_holds_lock waits for it at most
# this long.
# 60, the bound of one call of a hold (Storage.TREE_HOLD_CALL_SECONDS).
# Measured on Kubo 0.43.1: files/cp took 0.01 s; the agent's walk of a
# tree's blocks (Storage.local_size, Storage.WALK_READS calls at once) took
# 1.5 s for a 1 GiB tree and 5.1 s for a 3 GiB tree, each held whole, with
# their blocks in memory, and 1.8 s and 5.4 s with their blocks out of the
# page cache of a non-rotational disk. A hold whose tree a pass does not
# measure within this bound ends.
TREE_HOLDS_PASS_SECONDS = 60
# Taken by the pass over the holds (before a collection, where a hold is
# made) and by the end of a fetch's holds (Storage.release_tree_hold); each
# taker waits for it at most TREE_HOLDS_PASS_SECONDS, goes on without it
# where it does not come, and holds it for one pass at most.
_tree_holds_lock = threading.Lock()
# The holds as this process last listed TREE_HOLD_FOLDER in Kubo and changed
# it since (Storage.tree_holds' form), None before its first listing: the
# end of a fetch's holds reads it, so that after that listing a CID no hold
# names costs no call; the pass lists the folder in Kubo each time.
_tree_holds_known = {'holds': None}


@contextlib.contextmanager
def hold_collection():
    """Holds Kubo's garbage collection of this process off
    (Storage.collect_garbage) from the block's start to its end: an add
    whose blocks are not pinned until its pin is asked, or a pin a
    collection must not queue behind. Holds of several threads stand side
    by side. A collection already running is not stopped."""
    with _collection_holds_lock:
        _collection_holds[0] += 1
    try:
        yield
    finally:
        with _collection_holds_lock:
            _collection_holds[0] -= 1


def collection_held():
    """Whether a hold_collection of this process holds collections off."""
    with _collection_holds_lock:
        return _collection_holds[0] > 0

def looks_like_cid(value):
    """True for the text forms of an IPFS CID: CIDv0 is 46 characters starting
    "Qm"; CIDv1 is 'b' followed by at least 58 characters of the lowercase
    base32 alphabet (a-z and 2-7). An empty value, a 0x hex digest or the repr
    of a bytes value is not a CID."""
    cid = value.strip() if isinstance(value, str) else ""
    if cid.startswith("Qm") and len(cid) == 46:
        return True
    return (cid.startswith("b") and len(cid) >= 59
            and set(cid[1:]) <= set("abcdefghijklmnopqrstuvwxyz234567"))


# Content is stored as Kubo's `add --cid-version=1 --raw-leaves` stores it with
# its default chunker: in raw sha256 blocks of BLOCK_SIZE bytes (the last one
# shorter), a single block as it is, several under a balanced UnixFS tree of
# at most LINKS_PER_NODE blocks per node. unixfs_cid() computes the resulting
# CID from the bytes alone, as the runners and the enclaves do, and an IPFS
# node adding the same bytes with its default settings names them the same;
# Storage.add_bytes_raw passes the chunker all the same, for a Kubo whose
# default was changed.
BLOCK_SIZE = 262144
LINKS_PER_NODE = 174


def _cid_b32(cid):
    return 'b' + base64.b32encode(cid).decode('ascii').lower().rstrip('=')


def _pb_varint(n):
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _pb_field(number, wire, payload):
    """A protobuf field: varint (wire 0) or length-delimited (wire 2)."""
    tag = _pb_varint((number << 3) | wire)
    return tag + (_pb_varint(len(payload)) + payload if wire == 2 else payload)


# The codecs of the blocks the walk of a DAG's blocks reads
# (Storage._walk_blocks): raw, a block of bytes with no links, and dag-pb,
# the codec of every CIDv0 and of a UnixFS node.
CODEC_RAW = 0x55
CODEC_DAG_PB = 0x70


def _pb_varint_at(raw, i):
    """(the protobuf varint at raw[i], the index after it): at most ten
    bytes, the tenth at most 1, so that the value fits 64 bits. ValueError
    for a varint that runs past the bytes, passes 64 bits or does not end
    within ten bytes."""
    value = 0
    for n in range(10):
        if i + n >= len(raw):
            raise ValueError("a varint runs past the bytes")
        byte = raw[i + n]
        value |= (byte & 0x7F) << (7 * n)
        if byte < 0x80:
            if n == 9 and byte > 1:
                raise ValueError("a varint passes 64 bits")
            return value, i + n + 1
    raise ValueError("a varint does not end within ten bytes")


def _pb_message(raw):
    """Yields the fields of the protobuf message `raw`, read to its last
    byte, as (number, wire type, value): a varint field's (wire type 0)
    value is its number, a length-delimited field's (wire type 2) the start
    and the end of its bytes in `raw`, its length checked against the bytes
    left before they are taken. Every tag, varint and length is read by
    _pb_varint_at. ValueError for a field of another wire type, a length
    past the bytes left, and a varint _pb_varint_at refuses."""
    i = 0
    while i < len(raw):
        tag, i = _pb_varint_at(raw, i)
        number, wire = tag >> 3, tag & 7
        if wire == 0:
            value, i = _pb_varint_at(raw, i)
        elif wire == 2:
            length, i = _pb_varint_at(raw, i)
            if length > len(raw) - i:
                raise ValueError("a field's length passes the bytes left")
            value, i = (i, i + length), i + length
        else:
            raise ValueError(f"a field of wire type {wire}")
        yield number, wire, value


# The fields a PBLink holds, in their order (dag_pb_links): its Hash alone,
# or followed by its Name, its Tsize, or both.
_PB_LINK_FORMS = ([(1, 2)], [(1, 2), (2, 2)], [(1, 2), (3, 0)], [(1, 2), (2, 2), (3, 0)])


def dag_pb_links(block):
    """The CIDs, in canonical text and in their order, that the dag-pb block
    `block` links, read by one strict rule. The block is a PBNode, read to
    its last byte and not empty: Links, field 2, length-delimited, any
    number, standing in one run, all before the Data or all after it; Data,
    field 1, length-delimited, at most once; no other field and no other
    wire type. Each link is a PBLink, read to its last byte: Hash, field 1,
    length-delimited, exactly once; Name, field 2, length-delimited, at most
    once; Tsize, field 3, a varint, at most once; in that order. Tags,
    varints and lengths are read by _pb_message. A link's Hash is a binary
    CID whose text canonical_cid takes (_binary_cid_text). The UnixFS
    message the Data holds is not read. ValueError for any other block.

    Kubo 0.43.1's decoder (go-codec-dagpb v1.7.0) refuses links in two
    runs, a link's fields out of order and a link's hash go-cid does not
    read, as this rule does; this rule takes every CID canonical_cid takes
    as a link's hash."""
    if not block:
        raise ValueError("an empty block")
    links, texts = [], {}
    data = runs = 0
    last = None
    for number, wire, value in _pb_message(block):
        if (number, wire) == (2, 2):
            if last != 2:
                runs += 1
                if runs > 1:
                    raise ValueError("links on both sides of the data")
            link = block[value[0]:value[1]]
            fields = []
            for field in _pb_message(link):
                fields.append(field)
                if len(fields) > 3:
                    break
            form = [(field, kind) for field, kind, _ in fields]
            if form not in _PB_LINK_FORMS:
                raise ValueError("a link outside the rule: its fields are " + repr(form)[:80])
            start, end = fields[0][2]
            raw = link[start:end]
            if raw not in texts:
                texts[raw] = _binary_cid_text(raw)
            links.append(texts[raw])
        elif (number, wire) == (1, 2):
            data += 1
            if data > 1:
                raise ValueError("the data twice")
        else:
            raise ValueError(f"a field {number} of wire type {wire}")
        last = number
    return links


def _binary_cid_text(raw):
    """The text of the binary CID `raw`: the base58btc text of the 34 bytes
    of a sha2-256 multihash (a CIDv0), the base32 text of any other bytes (a
    CIDv1); ValueError where canonical_cid does not take that text (another
    version, a multihash that does not end with `raw`'s last byte, a text
    longer than CID_TEXT_MAX_LENGTH)."""
    text = _base58btc(raw) if len(raw) == 34 and raw[:2] == b'\x12\x20' else _cid_b32(raw)
    if not canonical_cid(text):
        raise ValueError("a link's hash is no CID in canonical text")
    return text


def _cid_codec(cid):
    """The codec of `cid`, a CID in canonical text (canonical_cid): dag-pb
    for a CIDv0, the codec a CIDv1 names otherwise."""
    if cid.startswith('Qm'):
        return CODEC_DAG_PB
    body = cid[1:]
    raw = base64.b32decode(body.upper() + '=' * (-len(body) % 8))
    return _varint(raw, _varint(raw, 0)[1])[0]


def _pb_raw_cid(content):
    """CIDv1, codec raw (0x55), sha2-256 (0x12, 32 bytes)."""
    return bytes([0x01, 0x55, 0x12, 0x20]) + hashlib.sha256(content).digest()


def raw_file_cid(path, block_size=BLOCK_SIZE):
    """Storage.cidv1_raw of the bytes of the file `path` (CIDv1, codec raw,
    sha2-256 of the whole file, in base32), read one block of `block_size`
    bytes at a time."""
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(block_size), b''):
            digest.update(block)
    return _cid_b32(bytes([0x01, 0x55, 0x12, 0x20]) + digest.digest())


def _pb_file_node(children):
    """A dag-pb UnixFS File node over `children`, each (cid, tsize, filesize);
    returns (cid, tsize, filesize). Links come before Data in dag-pb; a link
    carries the child's CID, an empty Name and its Tsize, the size of the
    child's subtree; Data is UnixFS Type=File(2), filesize, blocksizes."""
    links = b"".join(
        _pb_field(2, 2, _pb_field(1, 2, cid) + _pb_field(2, 2, b"") + _pb_field(3, 0, _pb_varint(tsize)))
        for cid, tsize, _ in children)
    filesize = sum(size for _, _, size in children)
    data = _pb_field(1, 0, _pb_varint(2)) + _pb_field(3, 0, _pb_varint(filesize))
    data += b"".join(_pb_field(4, 0, _pb_varint(size)) for _, _, size in children)
    block = links + _pb_field(1, 2, data)
    cid = bytes([0x01, 0x70, 0x12, 0x20]) + hashlib.sha256(block).digest()
    return cid, len(block) + sum(tsize for _, tsize, _ in children), filesize


def unixfs_cid(content, block_size=BLOCK_SIZE):
    """The CID Kubo gives `content` for `add` with Storage.RAW_ADD_PARAMS: the
    raw block's CID up to one block, else the root of the balanced UnixFS tree
    over the blocks, LINKS_PER_NODE to a node, every node full but the last."""
    return _unixfs_root(content[i:i + block_size] for i in range(0, len(content), block_size))


def unixfs_file_cid(path, block_size=BLOCK_SIZE):
    """unixfs_cid of the bytes of the file `path`, read one block of
    `block_size` bytes at a time: no more than one block of the file is held
    at once."""
    with open(path, 'rb') as fh:
        return _unixfs_root(iter(lambda: fh.read(block_size), b''))


def _base58btc(raw):
    """The base58btc text (_BASE58) of the bytes `raw`, a '1' for each
    leading zero byte."""
    number, text = int.from_bytes(raw, 'big'), ''
    while number:
        number, digit = divmod(number, 58)
        text = _BASE58[digit] + text
    return '1' * (len(raw) - len(raw.lstrip(b'\0'))) + text


def dag_pb_file_cidv0(content):
    """The CIDv0 Kubo's default add (CIDv0, the chunker size-262144, no raw
    leaves) gives `content` of at most BLOCK_SIZE bytes, one chunk: the
    base58btc text of the sha2-256 multihash (0x12 0x20 and the digest) of
    the dag-pb node whose Data is the UnixFS message of Type File (2), the
    bytes (left out where there are none) and their filesize, with no link.
    A longer `content` is several chunks under a root this does not
    compute."""
    unixfs = _pb_field(1, 0, _pb_varint(2)) + (_pb_field(2, 2, content) if content else b'')
    node = _pb_field(1, 2, unixfs + _pb_field(3, 0, _pb_varint(len(content))))
    return _base58btc(bytes([0x12, 0x20]) + hashlib.sha256(node).digest())


def file_gives_cid(path, cid):
    """Whether the bytes of the file `path` give `cid`: a CIDv0 ('Qm') as
    Kubo's default add names a file of at most BLOCK_SIZE bytes
    (dag_pb_file_cidv0), for which at most BLOCK_SIZE + 1 bytes are read and
    a longer file is False; any other CID as unixfs_file_cid computes it."""
    if cid.startswith('Qm'):
        with open(path, 'rb') as fh:
            content = fh.read(BLOCK_SIZE + 1)
        return len(content) <= BLOCK_SIZE and dag_pb_file_cidv0(content) == cid
    return unixfs_file_cid(path) == cid


def _unixfs_root(blocks):
    """The CID unixfs_cid gives the bytes the blocks `blocks` yields in
    order, each a leaf of the tree: the raw block's CID for one block (for
    none, the empty block's), else the root of the balanced UnixFS tree,
    built while the blocks arrive. levels[k] holds the nodes of level k not
    yet linked under a node of level k+1; LINKS_PER_NODE of them make a node
    of level k+1 at once, so each level holds fewer than LINKS_PER_NODE, and
    at the end each level's rest makes the last node of the level above,
    the top level's one node being the root."""
    first, levels = None, []

    def push(level, node):
        if len(levels) == level:
            levels.append([])
        levels[level].append(node)
        if len(levels[level]) == LINKS_PER_NODE:
            linked, levels[level] = levels[level], []
            push(level + 1, _pb_file_node(linked))

    for block in blocks:
        leaf = (_pb_raw_cid(block), len(block), len(block))
        if first is None and not levels:
            first = leaf
            continue
        if first is not None:
            push(0, first)
            first = None
        push(0, leaf)
    if not levels:
        return _cid_b32(first[0] if first is not None else _pb_raw_cid(b''))
    level = 0
    while level < len(levels):
        rest = levels[level]
        if level == len(levels) - 1 and len(rest) == 1:
            return _cid_b32(rest[0][0])
        if rest:
            levels[level] = []
            push(level + 1, _pb_file_node(rest))
        level += 1


_BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _varint(raw, i):
    """The unsigned varint at raw[i] and the index after it, read as go-varint
    reads one: at most 9 bytes, and minimally encoded."""
    value = shift = 0
    for n in range(9):
        if i >= len(raw):
            break
        byte = raw[i]
        i += 1
        if byte < 0x80:
            if byte == 0 and shift > 0:
                raise ValueError("not a minimal varint")
            return value | byte << shift, i
        if n == 8:
            break
        value |= (byte & 0x7F) << shift
        shift += 7
    raise ValueError("not a varint")


# A registrant's IPFS peer, as the SDKs write it into an image registry entry
# (`ipfsPeer`): a multiaddr ending in a canonical base58 peer id, an RSA one
# (Qm...) or an Ed25519 one (12D3KooW...), with or without a transport before
# `/p2p/`. A publisher behind NAT registers the bare `/p2p/<id>`, which Kubo's
# swarm/connect and swarm/peering/add dial through peer routing.
PEER_MULTIADDR = re.compile(r'(?:/\S+)?/p2p/(Qm[1-9A-HJ-NP-Za-km-z]{44}|12D3KooW[1-9A-HJ-NP-Za-km-z]{44})')


def next_registered_image(images, now):
    """The registered image a mirror attempts this round, from `images`
    (hash -> entry, in registration order): one not refused or unverifiable
    under the current bounds, not pinned and verified, and due; the fewest
    attempts first and, among those, the most recently registered, so a new
    registration is pinned ahead of an older one that keeps failing. None
    when none is due."""
    due = [(entry.get('attempts', 0), -order, ipfs_hash) for order, (ipfs_hash, entry) in enumerate(images.items())
           if not entry.get('refused_under') and not entry.get('unverifiable_under')
           and not (entry.get('pinned') and entry.get('verified_under'))
           and entry.get('next_at', 0) <= now]
    return min(due)[2] if due else None


# Type of a `routing/findprovs` response line that carries providers
# (go-libp2p-kad-dht routing.QueryEventType Provider).
FINDPROVS_PROVIDER = 4


def providers_in(lines):
    """The peer ids a `routing/findprovs` response names as providers: the
    `Responses[].ID` of its lines of Type FINDPROVS_PROVIDER. Lines that are
    not JSON objects are skipped."""
    found = set()
    for line in lines:
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict) and message.get('Type') == FINDPROVS_PROVIDER:
            found.update(r['ID'] for r in message.get('Responses') or [] if isinstance(r, dict) and r.get('ID'))
    return found


# Written by the SCONE runtime on an enclave's stderr when the CAS refuses its
# attestation; the process exits right after.
CAS_REFUSAL_MARKER = 'CAS sent an error: '
ENCLAVE_FAILURE_TEXT_MAX = 160


def enclave_failure(name, state, log_text, awaited=True):
    """Why the enclave container `name` will not finish its task, or None while
    it still can. `state` is its docker inspect .State (Status, ExitCode,
    RestartCount) or None when it could not be read, which counts as still
    running; `log_text` the tail of its log. A CAS refusal in the log (the
    last such line) is the reason whatever the state. When `awaited`, the
    task's result comes from this container, so its exit with any code (the
    composes run it under restart: on-failure, which restarts no clean exit
    and leaves it exited after the restart cap) and a container never started
    are reasons too; a container that is not awaited (the securelock: the
    trustedzone consumes its result, and it exits with any code once it has
    written it) fails on a CAS refusal alone. The text carries no ':', the
    order result it goes into being colon-separated."""
    refusal = None
    for line in (log_text or '').splitlines():
        if CAS_REFUSAL_MARKER in line:
            refusal = line.split(CAS_REFUSAL_MARKER, 1)[1].strip()
    if refusal is not None:
        reason = f"{name} was refused by the CAS - {refusal[:ENCLAVE_FAILURE_TEXT_MAX]}"
    elif awaited and state and state.get('Status') in ('exited', 'dead'):
        reason = f"{name} exited with code {state.get('ExitCode') or 0} after {state.get('RestartCount') or 0} restarts"
    elif awaited and state and state.get('Status') == 'created':
        reason = f"{name} was not started"
    else:
        return None
    return reason.replace(':', ' ')


def enclave_may_have_failed(state):
    """True when the docker inspect .State `state` shows the container other
    than running untroubled: not 'running', restarted, or exited with a code.
    Its log is read for a CAS refusal only then; None (no state read) is
    False."""
    if not state:
        return False
    return (state.get('Status') != 'running' or int(state.get('RestartCount') or 0) > 0
            or int(state.get('ExitCode') or 0) != 0)


# One line per container docker inspect finds: its name with the leading '/',
# its restart count (a field of the container, not of its .State) and its
# .State as JSON.
CONTAINER_STATE_FORMAT = '{{.Name}} {{.RestartCount}} {{json .State}}'


def container_states_in(text):
    """{container name: .State with RestartCount} from the output of `docker
    inspect --format CONTAINER_STATE_FORMAT`. Lines of another shape are
    skipped."""
    states = {}
    for line in text.splitlines():
        fields = line.split(' ', 2)
        if len(fields) != 3 or not fields[0].startswith('/') or not fields[1].isdigit():
            continue
        try:
            state = json.loads(fields[2])
        except ValueError:
            continue
        if isinstance(state, dict):
            state['RestartCount'] = int(fields[1])
            states[fields[0][1:]] = state
    return states


def docker_container_states(names, timeout=5):
    """The docker inspect .State (Status, ExitCode, ...) with the RestartCount
    of each of the containers `names` docker knows, {name: state}, from one
    inspect call (run_ended_at, its stdout alone); {} when docker does not
    answer within `timeout` seconds, the command's group then ended."""
    code, output = run_ended_at(['docker', 'inspect', '--format', CONTAINER_STATE_FORMAT, *names], timeout, False)
    return container_states_in(output) if code is not None else {}


def docker_container_log_tail(name, lines=500, timeout=5):
    """The last `lines` lines of container `name`'s output, stdout and stderr
    merged (run_ended_at), or '' when docker does not answer within `timeout`
    seconds, the command's group then ended, or knows no such container."""
    code, output = run_ended_at(['docker', 'logs', '--tail', str(lines), name], timeout, True)
    return output if code == 0 else ''


def stale_integration_tests(passed, latest):
    """The trustedzone names whose passed integration test ran on an image the
    registry no longer certifies as that name's latest: `passed` is {name:
    tested IPFS hash}, `latest` {name: latest IPFS hash, None when the
    registry holds no image of that name} for the names that were read; a name
    absent from `latest` keeps its test."""
    return {name for name, tested in passed.items() if name in latest and latest[name] != tested}


def integration_tests_due(images, passed, remeasure, retry, now):
    """The `images` whose integration test runs now: one without a pass in
    `passed` ({name: tested hash}) or with its re-measure pending in
    `remeasure` (the names whose passed test runs again for a new capability
    record), once its retry time in `retry` ({name: (failures, due_at)}, due
    at once when absent) has come at `now`."""
    return [image for image in images
            if (image not in passed or image in remeasure) and retry.get(image, (0, 0.0))[1] <= now]


# The name suffix of the trustedzones that run without a CAS (an -unsafe
# network's, config.check_trustedzone_names): debug-signed, they obtain no
# validator's time statement, so their node never carries a capability record.
UNSAFE_TRUSTEDZONE_SUFFIX = "-unsafe"


def runnable_trustedzones(trustedzones, tested, passed):
    """The names of `trustedzones` ({name: platform requirement}) a node
    runs: one among the `tested` integration images once its own test is in
    `passed` ({name: tested hash}), any other once a passed test's image
    meets its requirement."""
    tested = set(tested)
    met = {trustedzones[image] for image in tested if image in passed}
    return {name for name, requirement in trustedzones.items()
            if (name in passed if name in tested else requirement in met)}


def unsafe_only_platform(images, passed, retry, now):
    """Whether the platform runs the -unsafe trustedzones alone: of the
    integration test `images` (those of the handles the rule counts), one
    whose name ends in UNSAFE_TRUSTEDZONE_SUFFIX holds a pass in `passed`
    ({name: tested hash}), and every other holds none, has failed at least
    once (a failure count in `retry`, {name: (failures, due_at)}) and is not
    due to run again at `now`, so no test of a CAS-provisioned trustedzone is
    running or waiting to run."""
    unsafe = [image for image in images if image.endswith(UNSAFE_TRUSTEDZONE_SUFFIX)]
    provisioned = [image for image in images if not image.endswith(UNSAFE_TRUSTEDZONE_SUFFIX)]

    def failed(image):
        failures, due_at = retry.get(image, (0, 0.0))
        return image not in passed and failures >= 1 and due_at > now

    return any(image in passed for image in unsafe) and all(failed(image) for image in provisioned)


# The Docker registry layout of an enclave image tree, which the node mounts at
# /var/lib/registry and scone_image reads.
IMAGE_TREE_REGISTRY = os.path.join('docker', 'registry', 'v2', 'repositories')


def image_trees(base_path, misnamed=None):
    """The enclave image trees under `base_path`, {cid: mtime}: each directory
    named by a CID in canonical text (canonical_cid) that holds
    IMAGE_TREE_REGISTRY. A directory that holds it under another name is no
    tree: its name is added to the set `misnamed`, where one is given, but
    for a name of the leftover pass's own form, <cid>.<8 characters>
    .removing or .unpacking (removal_leftovers), which that pass removes.
    Storage.download sets a tree's mtime when it extracts the tree and when
    it reuses it."""
    trees = {}
    for name in os.listdir(base_path):
        path = os.path.join(base_path, name)
        if not os.path.isdir(os.path.join(path, IMAGE_TREE_REGISTRY)):
            continue
        if canonical_cid(name):
            trees[name] = os.path.getmtime(path)
        elif misnamed is not None:
            leftover = _LEFTOVER_NAME.fullmatch(name)
            if not (leftover and canonical_cid(leftover.group(1))):
                misnamed.add(name)
    return trees


# The file under the cache base path that names the image trees whose
# directories this agent extracted: a JSON list of tree hashes. etny-node.py
# __fetch_image_tree names a tree once the download returned, and a tree
# stays named through a replacement of its directory (unpack_archive), so
# the directory under a name the file holds is at every moment absent or
# one complete extraction. A tree is forgotten where its directory is
# removed or absent: __remove_stale_image_trees forgets a stale tree before
# it removes its directory and a named tree whose directory is absent;
# __remove_unnamed_entries and Storage.rm forget a directory they remove.
EXTRACTED_TREES_MARKER = '.extracted-image-trees'


def extracted_image_trees(base_path):
    """The image trees EXTRACTED_TREES_MARKER under `base_path` names: the
    non-empty strings of its JSON list. A file that is missing, cannot be
    read as UTF-8, is not JSON or is no list names none."""
    try:
        with open(os.path.join(base_path, EXTRACTED_TREES_MARKER), encoding='utf-8') as marker:
            trees = json.load(marker)
    except (OSError, ValueError):
        return []
    return [tree for tree in trees if isinstance(tree, str) and tree] if isinstance(trees, list) else []


def record_extracted_image_tree(base_path, tree):
    """Names the image tree `tree` in EXTRACTED_TREES_MARKER under
    `base_path`, after the trees it names. Raises OSError when the file is
    not written."""
    trees = extracted_image_trees(base_path)
    if tree not in trees:
        _write_extracted_image_trees(base_path, trees + [tree])


def forget_extracted_image_tree(base_path, tree):
    """Removes the image tree `tree` from EXTRACTED_TREES_MARKER under
    `base_path`. Raises OSError when the file is not written."""
    trees = extracted_image_trees(base_path)
    if tree in trees:
        _write_extracted_image_trees(base_path, [named for named in trees if named != tree])


def _write_extracted_image_trees(base_path, trees):
    """Writes `trees` as EXTRACTED_TREES_MARKER under `base_path`
    (write_beside)."""
    write_beside(os.path.join(base_path, EXTRACTED_TREES_MARKER), json.dumps(trees))


def write_beside(path, text, sync=True):
    """Writes `text` (UTF-8) as the file `path`: into a file of another name
    in the same directory, <name>.<8 random characters>.writing (created
    with mode 0o600, read by the agent alone), flushed and, where `sync`,
    synced, then moved over `path` with os.replace. A write that raises
    leaves `path` as it was, and the other file is removed; a stop of the
    process before the move leaves the other file, which the leftover pass
    removes once it is an hour old (earlier_files). Raises what the write,
    the sync or the move raises."""
    path = os.fspath(path)
    descriptor, written = tempfile.mkstemp(prefix=f'{os.path.basename(path)}.', suffix='.writing',
                                           dir=os.path.dirname(path) or '.')
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as fh:
            fh.write(text)
            fh.flush()
            if sync:
                os.fsync(fh.fileno())
        os.replace(written, path)
    except BaseException:
        try:
            os.remove(written)
        except OSError:
            pass
        raise


def stale_image_trees(trees, keep, now, retention_seconds, since=0.0):
    """The cids of `trees` ({cid: mtime}) not in `keep` last used more than
    `retention_seconds` before `now`, oldest first. A tree's last use is its
    mtime, and no earlier than `since`: the node passes its start time, so no
    tree counts as unused for longer than the node has been running."""
    last_used = {cid: max(mtime, since) for cid, mtime in trees.items()}
    return sorted((cid for cid, used in last_used.items() if cid not in keep and now - used > retention_seconds),
                  key=last_used.get)


def directory_size(path):
    """The bytes of the regular files under `path`; symlinks are not followed."""
    return sum(os.lstat(os.path.join(root, f)).st_size for root, _, files in os.walk(path) for f in files)


# The suffix of the name a directory remove_tree removes, or an entry a
# replacement moves aside (_replace_path), is renamed to first:
# <name>.<8 random characters>.removing (_aside_path).
REMOVING_SUFFIX = '.removing'
# The suffix of the staging directory a fetch writes into beside its
# destination, <name>.<8 random characters>.unpacking: it holds IPFS's
# answer and what is made of it until the result is complete
# (unpack_archive).
UNPACKING_SUFFIX = '.unpacking'
# The characters of the random part of a name the agent gives an entry
# beside another: those of tempfile's names (mkstemp, mkdtemp).
RANDOM_NAME_CHARACTERS = 'abcdefghijklmnopqrstuvwxyz0123456789_'


def _aside_path(path):
    """A path beside `path` that names no entry: `path`, a dot, 8 random
    characters of RANDOM_NAME_CHARACTERS and REMOVING_SUFFIX."""
    while True:
        aside = f"{path}.{''.join(secrets.choice(RANDOM_NAME_CHARACTERS) for _ in range(8))}{REMOVING_SUFFIX}"
        if not os.path.lexists(aside):
            return aside


def remove_tree(path):
    """Remove the directory `path`, renamed beside it to a name of its own
    first (_aside_path), so a removal that fails part-way leaves nothing
    under the original name (image_trees lists no such directory;
    removal_leftovers gives it once it is an hour old), and a directory left
    so stops no later removal or replacement of `path`. Raises what the
    rename or the removal raises."""
    removing = _aside_path(path)
    os.rename(path, removing)
    shutil.rmtree(removing)


# How old an entry removal_leftovers or earlier_files gives is at the least,
# in seconds, by the newest modification time of the entry and, for a
# directory, of the entries directly in it. A staging directory's answer,
# and a file's result, change their own
# modification time while they are written (measured on ext4: the
# directory's stays at the file's creation), while the writes of a tree's
# result stand below result/ and are not read. What keeps a tree's staging
# directory from the pass is that the leftover pass and every fetch of a tree
# run on the network's order thread (EtnyPoXNode).
LEFTOVER_MIN_AGE_SECONDS = 3600

# The name of what a removal, a replacement or a fetch of this agent leaves
# beside an entry `<name>` (_aside_path, _staging): <name>, a dot, 8
# characters of RANDOM_NAME_CHARACTERS and REMOVING_SUFFIX or
# UNPACKING_SUFFIX.
_LEFTOVER_NAME = re.compile(f"(.+)\\.[{re.escape(RANDOM_NAME_CHARACTERS)}]{{8}}"
                            f"({re.escape(REMOVING_SUFFIX)}|{re.escape(UNPACKING_SUFFIX)})")


def removal_leftovers(base_path, now):
    """The entries directly under `base_path` that a removal, a replacement
    or a fetch of this agent left, of these names and kinds and no other,
    <cid> a CID in canonical text (canonical_cid): <cid>.<8 characters of
    RANDOM_NAME_CHARACTERS>.removing, a directory, a regular file or a
    symbolic link (what remove_tree or a replacement moved aside,
    _aside_path); and <cid>.<8 characters>.unpacking, a directory (a
    fetch's staging directory, _staging). Each is given only once it is
    older than LEFTOVER_MIN_AGE_SECONDS at `now` by the newest modification
    time (os.lstat) of the entry and, for a directory, of the entries
    directly in it: a staging directory whose answer, or whose file result,
    is being written is younger; one whose tree result is being written
    below result/ is not made younger by those writes (see
    LEFTOVER_MIN_AGE_SECONDS). An entry that cannot be read is left out."""
    found = []
    for name in sorted(os.listdir(base_path)):
        match = _LEFTOVER_NAME.fullmatch(name)
        if not match or not canonical_cid(match.group(1)):
            continue
        path = os.path.join(base_path, name)
        try:
            status = os.lstat(path)
            if stat.S_ISDIR(status.st_mode):
                newest = max([status.st_mtime] + [os.lstat(os.path.join(path, entry)).st_mtime
                                                  for entry in os.listdir(path)])
            elif match.group(2) == REMOVING_SUFFIX and (stat.S_ISREG(status.st_mode) or stat.S_ISLNK(status.st_mode)):
                newest = status.st_mtime
            else:
                continue
        except OSError:
            continue
        if now - newest > LEFTOVER_MIN_AGE_SECONDS:
            found.append(path)
    return found


def earlier_files(base_path, now):
    """The regular files directly under `base_path`, older than
    LEFTOVER_MIN_AGE_SECONDS at `now` by their own modification time
    (os.lstat), of these names and no other: <cid>.tar.gz and
    temp_<cid>.tar, <cid> a CID in canonical text, the names the released
    agent wrote the answer of Kubo's compressed `get` and the gateway's
    archive under; and <name>.<8 characters of RANDOM_NAME_CHARACTERS>
    .writing, the file write_beside writes beside <name> and leaves where
    the process stops before its rename, <name> one of the files it writes
    under a network's base path: EXTRACTED_TREES_MARKER,
    ENCLAVE_IMAGES_MARKER, the pin cache (cache_config.IPFS_CACHE_FILE) and
    a tested LAS's ID file and block (cache_config.TESTED_LAS_PREFIX
    <trustedzone>.id and .yml)."""
    beside = '|'.join(re.escape(name) for name in (EXTRACTED_TREES_MARKER, ENCLAVE_IMAGES_MARKER, IPFS_CACHE_FILE))
    writing = re.compile(f"(?:{beside}|{re.escape(TESTED_LAS_PREFIX)}.+\\.(?:id|yml))"
                         f"\\.[{re.escape(RANDOM_NAME_CHARACTERS)}]{{8}}\\.writing")
    found = []
    for name in sorted(os.listdir(base_path)):
        if not ((name.endswith('.tar.gz') and canonical_cid(name[:-len('.tar.gz')]))
                or (name.startswith('temp_') and name.endswith('.tar') and canonical_cid(name[len('temp_'):-len('.tar')]))
                or writing.fullmatch(name)):
            continue
        path = os.path.join(base_path, name)
        try:
            status = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISREG(status.st_mode) and now - status.st_mtime > LEFTOVER_MIN_AGE_SECONDS:
            found.append(path)
    return found


# How old, by the time its name records, a pin cache file the load set aside
# (ListCacheWithTimestamp._set_aside) is at the least before the leftover
# pass removes it, where a newer one stays: 30 days. A chosen value: the time
# an operator is given to read a set-aside file.
UNREADABLE_MIN_AGE_SECONDS = 30 * 24 * 3600
# The name a pin cache file that does not parse is set aside under:
# <IPFS_CACHE_FILE>.<time.time_ns() of the set-aside>.unreadable. A
# time.time_ns() between 2001-09-09 and 2286-11-20 has 19 digits.
_UNREADABLE_PIN_CACHE = re.compile(f"{re.escape(IPFS_CACHE_FILE)}\\.([1-9][0-9]{{18}})\\.unreadable")


def unreadable_pin_caches(base_path, now):
    """The regular files directly under `base_path` that a load of the pin
    cache set aside, IPFS_CACHE_FILE.<ns>.unreadable with <ns> the decimal
    time.time_ns() of the set-aside, that the leftover pass may remove: each
    but the newest by <ns>, once `now` is more than
    UNREADABLE_MIN_AGE_SECONDS after its <ns>. The newest stays whatever its
    age. A name counts only where <ns> is a time the agent can have
    written: 19 digits, the length of time.time_ns() in this era, and not
    later than `now`; any other such name, an entry that cannot be read,
    and an entry of another kind are left out, and left."""
    found = []
    for name in os.listdir(base_path):
        match = _UNREADABLE_PIN_CACHE.fullmatch(name)
        if not match or int(match.group(1)) / 1e9 > now:
            continue
        path = os.path.join(base_path, name)
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode):
                continue
        except OSError:
            continue
        found.append((int(match.group(1)), path))
    found.sort()
    return [path for set_aside_ns, path in found[:-1] if now - set_aside_ns / 1e9 > UNREADABLE_MIN_AGE_SECONDS]


class ArchiveRefused(Exception):
    """IPFS content the node refuses: an archive of Kubo or of the gateway
    that unpack_archive does not unpack, content of the other kind than the
    fetch asks for among it, refused at the archive's first member that
    shows it; a gateway's answer of the media type of a symbolic link
    (refuse_symlink_answer); a member of Kubo's release archive that is no
    regular file or directory (regular_members). `cid` is the CID whose
    content it is, or the URL of Kubo's release archive; str() is the
    reason, which quotes at most 120 characters of a member's name."""

    def __init__(self, cid, reason):
        super().__init__(reason)
        self.cid = cid


class BrokenAnswer(Exception):
    """IPFS answered, and its answer is no whole archive of the kind the
    fetch asked for: an error status of Kubo's `get`; a body that is not
    read as a plain tar archive, holds no member, holds bytes other than
    zero between a file member's data and its block boundary, or ends
    otherwise than with an end-of-archive block after its last member; any
    exception of reading
    or unpacking it that is no refusal (ArchiveRefused) and no OSError of
    the node's disk (AnswerNotStored); a `get` that ended in a connection
    error or a time-out while the daemon answered its probe
    (Storage._download_through_kubo). It is no refusal: the fetch of that
    attempt failed, and the gateway may still be asked. str() is the reason."""


class GetTimedOut(BrokenAnswer):
    """The fetch of a CID ends in its order: Kubo's `get` of it timed out
    after it was sent while the daemon answered its probe, and the
    gateway's one try did not serve it, or that happened in an earlier call
    of the order (Storage.download). No further attempt of the order asks
    Kubo or the gateway for it."""


class AnswerNotStored(Exception):
    """The node did not store IPFS's answer or what is made of it: writing it
    to the node's disk, or reading back what was written there, raised an
    OSError that no member's name or kind causes (no space, no inode, an I/O
    error), which is its cause. The fetch failed; it is no refusal and no
    failure of IPFS."""


class DeadlinePassed(BaseException):
    """A step of an order reached the order's deadline (a time.monotonic()
    value) before it ended: the step is not begun, or it is ended there. It
    derives from BaseException, so that no `except Exception` of a step it
    crosses (a fetch's attempt, a call of the object store) takes it for the
    step's own failure; the order's run closes the order where it catches
    it. str() names the step."""


def time_left(deadline, step):
    """The seconds left before `deadline` (time.monotonic()), math.inf where
    `deadline` is None. Raises DeadlinePassed naming `step` where none is
    left."""
    if deadline is None:
        return math.inf
    left = deadline - time.monotonic()
    if left <= 0:
        raise DeadlinePassed(f"{step}: the deadline passed")
    return left


def read_within(call, deadline, step):
    """What `call()`, a read that changes nothing, returns, waited for until
    `deadline` (time.monotonic(); for as long as the call takes where None).
    The call runs on a daemon thread of its own; where `deadline` passes
    before it ends, DeadlinePassed naming `step` is raised and the thread is
    left to end by the call's own bounds, its answer unread. What the call
    raises is raised as it is.

    The calls given a deadline are an order's chain reads and its backstop
    test's (etny-node.py), on the network's HTTPProvider: each request at
    most five tries of 3 s to connect and 30 s a read (a read restarts its
    30 s with each piece the RPC sends), 1.875 s of waits between them; the
    CAS resolution's probes add 10 s a socket operation for each endpoint of
    the registry. A thread is started for each call, a deadline passed or
    not, and an order makes at most two calls once its deadline has passed
    before it closes (the CAS resolution, then the read of the order; the
    order's terms or params, then its reservation); orders run one at a
    time, and one whose deadline passed ran for at least ORDER_START_SECONDS
    from its begin."""
    if deadline is None:
        return call()
    outcome = {}
    ended = threading.Event()

    def reading():
        try:
            outcome['value'] = call()
        except BaseException as e:
            outcome['error'] = e
        finally:
            ended.set()

    threading.Thread(target=reading, name=f"read-{step[:24]}", daemon=True).start()
    if not ended.wait(time_left(deadline, step)):
        raise DeadlinePassed(f"{step}: the deadline passed")
    if 'error' in outcome:
        raise outcome['error']
    return outcome['value']


# The bytes an archive's framing adds to the content of one get's answer: a
# member's header (512), a pax header of one block of records with its own
# header (1,024), the padding of the member's data to its block (at most
# 511) and the two end-of-archive blocks (1,024), 3,071 bytes in all,
# rounded up.
ARCHIVE_FRAMING_BYTES = 4096
# The bytes each further member of a directory's archive adds: its header
# (512), a pax header of one block of records with its own header (1,024)
# and the padding of its data (at most 511), 2,047 bytes, rounded up.
ARCHIVE_MEMBER_FRAMING_BYTES = 2048
# The bytes of the object's own DAG Kubo holds (Storage.local_size: the
# agent's walk of its blocks, each distinct block Kubo holds counted once)
# beyond what is left of the object's bound that the watch of a swarm pin
# made for an order's object lets stand (FetchLimit.pin_allowance): a 64th
# of the bound and 1 MiB, a chosen value above the framing of a UnixFS DAG
# of that size (a parent node's link of about 48 bytes for each leaf of
# 262,144 bytes, a 5,461st of the content).
PIN_FRAMING_DIVISOR = 64
PIN_FRAMING_MIN_BYTES = 1024 * 1024


class FetchMade(set):
    """The CIDs whose pin one fetch made (Storage.fetch_of's `made`), and
    `held`: whether that fetch's end by its deadline made its tree's hold
    (Storage.hold_tree, set by download_many), which the fetch's own end
    then leaves standing."""
    held = False


class FetchLimit:
    """The bound in bytes of the gets of one of an order's objects, or of
    the objects that share it: at most `bound` bytes of content in all (the
    data of the regular files their unpacks write, unpack_archive), and of
    each get's answer (the archive written into its staging directory) at
    most what is left of `bound` plus its framing (answer_allowance). The
    bytes are counted as they are written, each block before it is
    written, never from a size a root or a member's header states; a get
    that does not end with its content gives back what it counted
    (attempt). Where `stated` is True the size the object's root states
    (Storage.stated_size: Kubo's files/stat of the root, its CumulativeSize
    for a directory and its Size for a file) is held to `bound` too, read
    through Kubo before the first get of each CID, and a root that states
    more is refused (BoundReached) before its get. A file
    the cache holds and a fetch reuses is no get and counts nothing.
    `refusal` is the text, with no ':', an order closes with where a get
    reaches the bound (BoundReached)."""

    def __init__(self, bound, refusal, stated=False):
        self.bound = bound
        self.refusal = refusal
        self.stated = stated
        self.content = 0
        # The CIDs whose stated size was read and held to the bound.
        self.stated_read = set()
        # The CIDs whose swarm pin gave no count of the bytes Kubo holds of
        # them (PinUncounted): no further swarm pin of them is made under
        # this limit.
        self.uncounted = set()
        # The CIDs whose fetch under this limit download_many ended at once
        # for another cause than content not found: an answer the node's
        # disk did not take, a get that timed out while the daemon answered,
        # a swarm pin that gave no count with no gateway (an order's fetch on
        # a network with matching is not made again, etny-node.py
        # __fetch_again).
        self.ended = set()

    def answer_allowance(self, kind):
        """The bytes the next get's answer of a `kind` may hold: what is left
        of the bound and ARCHIVE_FRAMING_BYTES, and for a directory
        ARCHIVE_MEMBER_FRAMING_BYTES for each member up to
        ARCHIVE_MAX_MEMBERS, the most members an unpack takes."""
        members = ARCHIVE_MAX_MEMBERS * ARCHIVE_MEMBER_FRAMING_BYTES if kind == DIRECTORY_KIND else 0
        return self.bound - self.content + ARCHIVE_FRAMING_BYTES + members

    def answer_refusal(self, allowance):
        """The text, with no ':', a get closes with where its answer passes
        `allowance` (answer_allowance)."""
        return (f"{self.refusal.partition(' hold')[0]} was sent as an archive longer than {allowance} bytes, what is "
                f"left of its bound with the archive's framing")

    def pin_allowance(self):
        """The bytes of the object's own DAG Kubo holds (Storage.local_size,
        the agent's walk of its blocks, each distinct block Kubo holds
        counted once) that the watch of a swarm pin made for the next get
        lets stand (Storage._download_through_kubo): what is left of the
        bound, a PIN_FRAMING_DIVISOR-th of the bound and
        PIN_FRAMING_MIN_BYTES."""
        return self.bound - self.content + self.bound // PIN_FRAMING_DIVISOR + PIN_FRAMING_MIN_BYTES

    def take(self, cid, count):
        """Counts `count` bytes of content about to be written for `cid`;
        raises BoundReached, the bytes not counted, where they would pass
        the bound."""
        if self.content + count > self.bound:
            raise BoundReached(cid, self.refusal)
        self.content += count

    @contextlib.contextmanager
    def attempt(self):
        """One get: where the block raises anything but BoundReached, the
        bytes it counted are given back."""
        counted = self.content
        try:
            yield
        except BoundReached:
            raise
        except BaseException:
            self.content = counted
            raise


class BoundReached(ArchiveRefused):
    """A get of an order's object reached its bound in bytes (FetchLimit):
    it is ended before the block that passes the bound is written, and what
    it staged is removed. It is content the node refuses, as an
    ArchiveRefused is: no further attempt and no gateway is asked. str() is
    the FetchLimit's refusal, which names the object and the bound."""


@contextlib.contextmanager
def _on_disk(cid):
    """Raises an OSError of the block it wraps, the node's writing or reading
    of what the fetch of `cid` wrote, as AnswerNotStored."""
    try:
        yield
    except OSError as e:
        raise AnswerNotStored(f"{cid}: the node did not store what it fetched: {e}") from e


# The errno values of an OSError that an archive member's own name or kind
# causes while unpack_archive creates it: a name or a path too long, an
# entry that exists (on a file system that folds case, a name that differs
# from an earlier one in case alone), a path component that is no directory,
# one that is a directory, and too many levels of symbolic links in the
# path's resolution (ELOOP; the unpack makes no link, and os.mkdir and
# os.open follow a link that stands in a path's directories).
MEMBER_REFUSAL_ERRNOS = frozenset({errno.ENAMETOOLONG, errno.EEXIST, errno.ENOTDIR, errno.EISDIR, errno.ELOOP})


@contextlib.contextmanager
def _creating(name, cid):
    """Raises an OSError of the block it wraps, the creation of the archive
    member named `name`, as ArchiveRefused naming the member where its errno
    is one of MEMBER_REFUSAL_ERRNOS; any other OSError as it is."""
    try:
        yield
    except OSError as e:
        if e.errno in MEMBER_REFUSAL_ERRNOS:
            raise ArchiveRefused(cid, f"the member {name[:120]!r} of {cid} is not created: "
                                      f"{os.strerror(e.errno)}") from e
        raise


# What a caller of a fetch expects a CID to name (Storage.download,
# download_artefact, download_many, unpack_archive), and the kinds of the
# entries unpack_archive makes: a file or a directory.
FILE_KIND = 'file'
DIRECTORY_KIND = 'directory'


def _kind_refusal(cid, found, asked):
    """The reason a fetch refuses `cid`, which names a `found` where the
    caller asks for an `asked` (FILE_KIND, DIRECTORY_KIND)."""
    return f"{cid} is a {found}, and a {asked} is asked"


def _holds(path, kind):
    """Whether an entry of `kind` stands at `path`, read with os.lstat,
    which follows no symbolic link: a directory for DIRECTORY_KIND, a
    regular file for FILE_KIND. No entry, an entry that cannot be read, and
    an entry of any other kind (a symbolic link, a FIFO, a socket, a device)
    is False."""
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return False
    return stat.S_ISDIR(mode) if kind == DIRECTORY_KIND else stat.S_ISREG(mode)


def _reusable(path, cid, kind):
    """Whether the entry `path`, named by `cid`, is reused for a fetch of a
    `kind`: an entry of that kind stands there (_holds), and, for a file,
    its bytes give `cid` (file_gives_cid): as Kubo's add with
    Storage.RAW_ADD_PARAMS names them (unixfs_file_cid), or, for a CIDv0,
    as Kubo's default add names a file of one block (dag_pb_file_cidv0). A
    file whose bytes give another CID (an earlier agent's entry, a CID of a
    form neither computes, such as the CIDv0 of a file of several blocks)
    or that cannot be read is not reused: the CID is fetched again. A
    directory, an image tree, is reused as _holds reads it; etny-node.py
    __fetch_image_tree takes one only where the agent's file of extracted
    trees names it."""
    if not _holds(path, kind):
        return False
    if kind == DIRECTORY_KIND:
        return True
    try:
        return file_gives_cid(path, cid)
    except OSError:
        return False


def stored_as_cid(path, cid):
    """Whether the entry `path` is, as os.lstat reads it, a regular file whose
    bytes give `cid` (file_gives_cid), as a fetch's reuse holds a cached
    file (_reusable): an order's challenge, compose, code or input that the
    run that fetches nothing reads as stored (etny-node.py __run_order).
    False for no entry, an entry of another kind, a file that cannot be read
    and a CID of a form file_gives_cid does not compute."""
    return _reusable(path, cid, FILE_KIND)


def remove_other_entry(path, logger):
    """Removes the entry `path`, a CID's <base path>/<cid>, where os.lstat
    reads it as neither a regular file nor a directory (a symbolic link, a
    FIFO, a socket, a device), and logs it once on `logger`: it is not
    reused, and nothing is done through it. os.remove removes the entry
    itself and follows no link, as rm removes a link of that name; a fetch
    then fetches the CID again. That one entry is all it removes; a regular
    file, a directory and no entry are left as they are. What the removal
    raises is raised."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISREG(mode) or stat.S_ISDIR(mode):
        return
    logger.warning(f"{path} is no regular file or directory; it is removed")
    os.remove(path)


# The modes unpack_archive creates directories and files with, whatever the
# archive records (less the process's umask): every user of the node may
# traverse the directories and read the files, the owner alone writes them.
# The agent reads them as root, and the registry container reads a tree
# mounted read-only as whatever user its image runs.
UNPACKED_DIRECTORY_MODE = 0o755
UNPACKED_FILE_MODE = 0o644

# The longest path below an image tree's CID that a docker registry's layout
# holds, in segments and in bytes. distribution's filesystem storage driver
# keeps a registry under docker/registry/v2 (registry/storage/paths.go), and
# the deepest entries of its layout are a tag's index links,
#   docker/registry/v2/repositories/<name>/_manifests/tags/<tag>/index/<algorithm>/<hex digest>/link,
# 11 segments and the k components of <name>. A repository name is at most
# 255 characters (reference.NameTotalLengthMax) of components of at least
# one character joined by '/', so k is at most 128 and such a path at most
# 139 segments. Every character of these names is one byte, so its bytes are
# at most 32 (docker/registry/v2/repositories/) + 255 (<name>) + 17
# (/_manifests/tags/) + 128 (<tag>, `[\w][\w.-]{0,127}`) + 7 (/index/) + 6
# (sha512, the longest algorithm name of go-digest) + 1 + 128 (a sha512 hex
# digest) + 5 (/link) = 579. The other entries of the layout are shorter:
# _manifests/revisions/<algorithm>/<hex digest>/link, _layers/<algorithm>/
# <hex digest>/link, _uploads/<id>/hashstates/<algorithm>/<offset> and
# blobs/<algorithm>/<two hex digits>/<hex digest>/data. A registry tree of
# the SDK images etny-las, etny-securelock and etny-trustedzone (tag latest)
# held 268 entries of at most 12 segments and
# 154 bytes below its root.
MEMBER_PATH_MAX_SEGMENTS = 139
MEMBER_PATH_MAX_BYTES = 579
# The longest segment of a member's path, in bytes as the file system
# receives them (os.fsencode): NAME_MAX of ext4, a node's file system.
MEMBER_SEGMENT_MAX_BYTES = 255
# The most members unpack_archive takes from one archive: 65,536, a chosen
# value; a published trustedzone tree as Kubo 0.43.1 answered it held 187
# members.
ARCHIVE_MAX_MEMBERS = 65536


def _archive_member_path(name, cid):
    """The path of the archive member named `name` below the CID `cid`: ''
    for `cid` itself, the part after `cid`/ otherwise. Raises
    ArchiveRefused, before anything else is made from the name, for a path
    below `cid` of more than MEMBER_PATH_MAX_SEGMENTS segments or of more
    than MEMBER_PATH_MAX_BYTES bytes as the file system receives it
    (os.fsencode), and for one of whose segments has more than
    MEMBER_SEGMENT_MAX_BYTES bytes; and for a name that is neither `cid`
    nor below it, or one of whose segments is empty, `.` or `..`, or holds
    NUL."""
    if name == cid:
        return ''
    if not name.startswith(cid + '/'):
        raise ArchiveRefused(cid, f"the member {name[:120]!r} is not {cid} or below it")
    if name.count('/', len(cid) + 1) >= MEMBER_PATH_MAX_SEGMENTS:
        raise ArchiveRefused(cid, f"the member {name[:120]!r} has more than {MEMBER_PATH_MAX_SEGMENTS} "
                                  f"segments below {cid}")
    # A character is at least one byte as the file system receives it, so a
    # name of more characters is refused before it is encoded.
    if len(name) - len(cid) - 1 > MEMBER_PATH_MAX_BYTES:
        raise ArchiveRefused(cid, f"the member {name[:120]!r} is longer than {MEMBER_PATH_MAX_BYTES} bytes "
                                  f"below {cid}")
    relative = name[len(cid) + 1:]
    if len(os.fsencode(relative)) > MEMBER_PATH_MAX_BYTES:
        raise ArchiveRefused(cid, f"the member {name[:120]!r} is longer than {MEMBER_PATH_MAX_BYTES} bytes "
                                  f"below {cid}")
    for segment in relative.split('/'):
        if segment in ('', '.', '..') or '\0' in segment:
            raise ArchiveRefused(cid, f"the member {name[:120]!r} is no path of plain segments below {cid}")
        if len(os.fsencode(segment)) > MEMBER_SEGMENT_MAX_BYTES:
            raise ArchiveRefused(cid, f"a segment of the member {name[:120]!r} is longer than "
                                      f"{MEMBER_SEGMENT_MAX_BYTES} bytes")
    return relative


def _write_all(descriptor, data):
    """Writes the bytes `data` to the open file `descriptor` in full."""
    view = memoryview(data)
    while view:
        view = view[os.write(descriptor, view):]


def _write_new_file(path, chunks, cid, kind, limit=None):
    """Writes the bytes of `chunks`, what the fetch of `cid` (a `kind`)
    read, into the new file `path`, made with exclusive creation and
    UNPACKED_FILE_MODE (less the umask). Where `limit` (FetchLimit) is
    given, a chunk that would take the file past the limit's answer
    allowance raises BoundReached, naming that allowance, before it is
    written. Raises what reading `chunks` raises as it is, and an OSError of
    the file's creation or its writes as AnswerNotStored."""
    allowance = limit.answer_allowance(kind) if limit is not None else None
    written = 0
    with _on_disk(cid):
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0),
                             UNPACKED_FILE_MODE)
    try:
        for chunk in chunks:
            written += len(chunk)
            if allowance is not None and written > allowance:
                raise BoundReached(cid, limit.answer_refusal(allowance))
            with _on_disk(cid):
                _write_all(descriptor, chunk)
    finally:
        os.close(descriptor)


def _sync_directories(result, kinds):
    """On POSIX, syncs (os.fsync) each directory `kinds` names (_unpack:
    '' is `result` itself), so the entries an unpack made in it are on disk.
    Windows opens no directory as a file; there none is synced."""
    if os.name != 'posix':
        return
    for relative, kind in kinds.items():
        if kind == DIRECTORY_KIND:
            descriptor = os.open(os.path.join(result, *relative.split('/')) if relative else result, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)


# The entries of a staging directory (_staging): the answer a fetch wrote,
# and the result made of it, a file or a directory, which is renamed to the
# fetch's destination once complete.
STAGED_ANSWER = 'answer'
STAGED_RESULT = 'result'


@contextlib.contextmanager
def _staging(destination, cid, logger):
    """A new, empty directory beside `destination`, for what the fetch of
    `cid` writes before it is complete: <name of destination>.<8 random
    characters> + UNPACKING_SUFFIX (tempfile.mkdtemp; an OSError of its
    creation is raised as AnswerNotStored). It is removed on the way out,
    whatever the outcome; a removal that raises anything is logged on
    `logger`, does not replace an exception on its way, and leaves the
    directory to the leftover pass (removal_leftovers gives it once it is
    an hour old)."""
    with _on_disk(cid):
        staging = tempfile.mkdtemp(suffix=UNPACKING_SUFFIX, prefix=f'{os.path.basename(destination)}.',
                                   dir=os.path.dirname(destination) or '.')
    try:
        yield staging
    finally:
        try:
            shutil.rmtree(staging)
        except Exception as e:
            logger.warning(f"The staging directory {staging} was not removed ({e!r}); the leftover pass removes it")


def remove_stagings_beside(destination, logger):
    """Removes the staging directories _staging made beside `destination`
    and a stop of the process left: the entries of its directory that are
    directories named <name of destination>.<8 characters of tempfile's
    names> + UNPACKING_SUFFIX, and nothing else. A removal that raises is
    logged on `logger`; the entry stays. A staging another thread of the
    process is writing beside `destination` is such an entry too: the caller
    holds what keeps any other from being made meanwhile (etny-node.py
    __fetch_predecessor_input, predecessor_spool_lock)."""
    folder = os.path.dirname(destination) or '.'
    pattern = re.compile(re.escape(os.path.basename(destination)) + r'\.[a-z0-9_]{8}' + re.escape(UNPACKING_SUFFIX))
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return
    for name in names:
        path = os.path.join(folder, name)
        if pattern.fullmatch(name) and os.path.isdir(path) and not os.path.islink(path):
            try:
                shutil.rmtree(path)
            except Exception as e:
                logger.warning(f"The staging directory {path} was not removed ({e!r})")


@contextlib.contextmanager
def private_copy(path, cid, logger, destination=None):
    """A copy of the file `path`, the fetched file of `cid`, made with one
    open of `path` (shutil.copyfile) into a staging directory of its own
    beside it, or beside `destination` where given (_staging: <name>.<8
    random characters>.unpacking, removed on the way out, and by the
    leftover pass where a stop of the process leaves it beside `path`);
    yields the copy's path. Nothing writes the copy but this function, so a
    check made over the copy and an upload of the copy read the same bytes,
    whatever replaces `path` meanwhile. The block may move the copy with
    os.replace to `destination`, whose directory holds the staging, so the
    move is a rename within one file system. An OSError of the copy raises
    AnswerNotStored."""
    with _staging(path if destination is None else destination, cid, logger) as staging:
        copy = os.path.join(staging, STAGED_RESULT)
        with _on_disk(cid):
            shutil.copyfile(path, copy)
        yield copy


def _remove_entry(path):
    """Removes `path`: a directory with what it holds (shutil.rmtree), any
    other entry with os.remove. Raises what the removal raises."""
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def _replace_path(source, destination, logger):
    """Renames `source` to `destination`. Where neither is a directory, the
    file is moved over the earlier one with os.replace. Otherwise a
    destination that exists is renamed beside it to a name of its own
    (_aside_path) first, renamed back when the rename of `source` raises,
    and removed once `source` is in its place: a removal of it that raises
    anything is logged on `logger` and the entry stays beside, where
    removal_leftovers gives it once it is an hour old. Raises what the
    renames raise."""
    if not os.path.lexists(destination):
        os.rename(source, destination)
        return
    if not os.path.isdir(destination) and not os.path.isdir(source):
        os.replace(source, destination)
        return
    aside = _aside_path(destination)
    os.rename(destination, aside)
    try:
        os.rename(source, destination)
    except BaseException:
        os.rename(aside, destination)
        raise
    try:
        _remove_entry(aside)
    except Exception as e:
        logger.warning(f"{aside}, which {destination} replaced, was not removed ({e!r}); the leftover pass "
                       f"removes it")


def unpack_archive(chunks, cid, destination, kind, logger, limit=None):
    """Writes `chunks`, the bytes of IPFS's answer for the CID `cid`, and
    unpacks it to the path `destination` by the agent's own rule; tarfile's
    extract and extractall are not called. Everything it writes stands in
    one staging directory beside the destination (_staging: <name>.<8
    random characters>.unpacking) until it is complete: the answer, as
    STAGED_ANSWER, and the result made of it, as STAGED_RESULT, which is
    renamed to `destination`; the staging directory is removed whatever the
    outcome, a removal that raises being logged on `logger`. After a stop of
    the process the staging directory is left beside the destination; a
    stop between the two renames of a replacement (_replace_path) leaves
    also the earlier destination under <name>.<8 random characters>
    .removing and no entry under the destination's name. removal_leftovers
    gives each once it is an hour old. The answer is read as a plain tar
    archive (tarfile mode r:) and no other format.

    The answer is whole only where the 512 bytes at the place where tarfile
    stopped reading members are an end-of-archive block, all zero. The first
    end-of-archive block ends the reading: the members before it are the
    archive, and what stands after it (a further member, other bytes) is not
    read as the archive. After each file member's data, the bytes up to the
    next 512-byte boundary are read and are all zero (_padding_is_zero). An
    answer that ends any other way (no further byte, a short block, a block
    that is no header and not zero), that is not read as a plain tar
    archive, whose member's data ends early, that holds bytes other than
    zero between a file member's data and its block boundary, that holds
    no member, or whose reading raises any other exception that
    is no OSError of the node's disk (tarfile's ValueError over a pax record
    it does not parse, a MemoryError) raises BrokenAnswer and nothing is
    renamed. The whole answer is written to the staging directory before
    any of it is read as the archive.

    A member is taken only where it is a directory or a regular file, and
    its name is `cid`, or `cid`/ followed by a relative path of plain
    segments within the bounds of _archive_member_path whose parent (`cid`
    itself, or the directory of that path) an earlier member of the archive
    named as a directory. A regular file is a member of type REGTYPE or
    AREGTYPE that carries no sparse map. A name stands once, a directory
    excepted, which may be named again as a directory. Any other member
    refuses the whole archive with ArchiveRefused: a symbolic or a hard
    link, a device, a FIFO, a contiguous file, a sparse file of the old GNU
    form or of pax sparse records, a member of any other type, a name
    outside the rule, a name that stands twice, a file where a directory
    stood or the reverse, a member below a file, a member below a directory
    that no earlier member names, a member whose
    creation raises an OSError of MEMBER_REFUSAL_ERRNOS
    (which its own name or kind causes); so does an archive of more than
    ARCHIVE_MAX_MEMBERS members, at the member that passes the bound.

    `kind` is what the caller expects, FILE_KIND or DIRECTORY_KIND. Where a
    file is asked, the archive is one member, a regular file named `cid`
    (the shape measured on Kubo 0.43.1's API and gateway for a raw leaf, a
    dag-pb CIDv1 and a CIDv0 file), which gives the file
    `destination`: before the rules above, a first member of another name
    or a member after the file raises BrokenAnswer; `cid` as a directory is
    refused as the other kind. Where a directory is asked, a first member
    of another name than `cid` raises BrokenAnswer before the rules above,
    `cid` as a file is refused as the other kind, and the archive gives the
    directory its members describe. The other kind is refused at the first member that shows it,
    before anything is renamed. Python's tarfile reads a pax extended
    header into the member it describes and yields no member for it: the
    members of Kubo 0.43.1's answers to `get` for a tree, read with Python
    3.10.12, are the tree's entries alone, so no member is skipped.

    Every byte of the result is written here: each directory a directory
    member names with mkdir, and no other directory, and each file with
    exclusive creation from the member's own data
    (UNPACKED_DIRECTORY_MODE, UNPACKED_FILE_MODE, less the umask); the
    archive's modes, owners and times are not applied. Each file is synced
    (os.fsync) before it is closed and, on POSIX, each directory the unpack
    made is synced once every member is written (_sync_directories), so
    what it wrote is on disk before the result is renamed. Then the result
    is renamed to `destination` (_replace_path: a
    destination that exists is renamed aside to a name of its own, renamed
    back when the result's rename raises, and removed once the result is in
    its place, a removal that raises being logged on `logger`). Nothing else
    changes `destination`, so it is at every moment absent, what it held, or
    the complete result.

    Where `limit` (FetchLimit) is given, the answer is written only up to
    the limit's answer allowance and the files' data only up to its bound,
    each counted before the block that would pass it is written; a block
    that would pass either raises BoundReached, nothing is renamed and the
    staging directory is removed. The call is one get of the limit
    (FetchLimit.attempt): where it raises anything but BoundReached, the
    bytes it counted are given back.

    Raises what reading `chunks` raises, as it is; ArchiveRefused (a
    BoundReached among them); BrokenAnswer; and AnswerNotStored for any
    other OSError of the node's disk while it writes, reads back, syncs or
    renames (no space, no inode, an I/O error)."""
    with (limit.attempt() if limit is not None else contextlib.nullcontext()), \
            _staging(destination, cid, logger) as staging:
        answer = os.path.join(staging, STAGED_ANSWER)
        _write_new_file(answer, chunks, cid, kind, limit)
        result = os.path.join(staging, STAGED_RESULT)
        with _on_disk(cid):
            with open(answer, 'rb') as archive:
                kinds = _unpack(archive, cid, result, kind, limit)
            _sync_directories(result, kinds)
            _replace_path(result, destination, logger)


def _padding_is_zero(archive, member, cid):
    """Raises BrokenAnswer unless the bytes of the tar archive `archive` (a
    seekable binary file) between the end of the data of the file member
    `member` and the next 512-byte boundary are all there and all zero, as
    Go's and Python's tar writers write them. tarfile seeks to its own
    offset before it reads the next header."""
    padding = -member.size % tarfile.BLOCKSIZE
    if not padding:
        return
    archive.seek(member.offset_data + member.size)
    found = archive.read(padding)
    if found != tarfile.NUL * padding:
        raise BrokenAnswer(f"the answer for {cid} holds after the data of the member {member.name[:120]!r} "
                           f"{len(found)} of its {padding} bytes up to the block boundary, "
                           f"{'not all zero' if len(found) == padding else 'and ends'}")


def _unpack(archive, cid, result, asked, limit=None):
    """Writes what the plain tar archive `archive` (a seekable binary file)
    holds for the CID `cid` as the new entry `result`, by the rule
    unpack_archive states, `asked` the kind the caller expects (FILE_KIND,
    DIRECTORY_KIND); {path below `cid`: FILE_KIND or DIRECTORY_KIND} of
    what it made, '' naming `result`. Each block of a file's data is counted
    on `limit` (FetchLimit.take) before it is written, where one is given.
    Raises ArchiveRefused (a BoundReached among them), BrokenAnswer, and
    what the file system raises."""
    kinds = {}
    try:
        with tarfile.open(fileobj=archive, mode='r:') as tar:
            for count, member in enumerate(tar, 1):
                if count > ARCHIVE_MAX_MEMBERS:
                    raise ArchiveRefused(cid, f"the archive of {cid} holds more than {ARCHIVE_MAX_MEMBERS} members")
                if asked == FILE_KIND and (kinds or member.name != cid):
                    # The archive of a file's CID is one member named `cid`;
                    # a first member of another name, or a member after the
                    # file, is a shape of the answer and not of the content.
                    raise BrokenAnswer(f"the answer for {cid} is no archive of one member named {cid}: it holds "
                                       f"the member {member.name[:120]!r}")
                if not kinds and member.name != cid:
                    # Where a directory is asked, the first member is `cid`
                    # itself, the root as the server names it (the first
                    # member of every tree's archive measured on Kubo
                    # 0.43.1's API and gateway, and on the project's gateway
                    # for its published tree): a first member of another
                    # name, or below `cid` with no member `cid`, is a shape
                    # of the answer and not of the content.
                    raise BrokenAnswer(f"the answer for {cid} is no archive whose first member is {cid}: it holds "
                                       f"the member {member.name[:120]!r} first")
                relative = _archive_member_path(member.name, cid)
                if member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and member.sparse is None:
                    kind = FILE_KIND
                elif member.isdir():
                    kind = DIRECTORY_KIND
                else:
                    raise ArchiveRefused(cid, f"the member {member.name[:120]!r} is no regular file or directory")
                # `cid` itself is the member named `cid`, or a directory where
                # a member stands below it.
                found = kind if not relative else DIRECTORY_KIND
                if found != asked:
                    raise ArchiveRefused(cid, _kind_refusal(cid, found, asked))
                seen = kinds.get(relative)
                if seen is not None and not seen == kind == DIRECTORY_KIND:
                    raise ArchiveRefused(cid, f"the member {member.name[:120]!r} stands twice"
                                         if seen == kind else
                                         f"the member {member.name[:120]!r} is a {kind} where a {seen} stood")
                if relative:
                    # The parent of a member below `cid`: `cid` itself ('')
                    # or the directory of its path, which an earlier member
                    # named as a directory.
                    parent = relative.rpartition('/')[0]
                    if kinds.get(parent) == FILE_KIND:
                        raise ArchiveRefused(cid, f"the member {member.name[:120]!r} stands below a file")
                    if parent not in kinds:
                        raise ArchiveRefused(cid, f"the member {member.name[:120]!r} stands below a directory that "
                                                  f"no earlier member names")
                path = os.path.join(result, *relative.split('/')) if relative else result
                if kind == DIRECTORY_KIND:
                    if seen is None:
                        with _creating(member.name, cid):
                            os.mkdir(path, UNPACKED_DIRECTORY_MODE)
                else:
                    with _creating(member.name, cid):
                        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                                             | getattr(os, 'O_BINARY', 0), UNPACKED_FILE_MODE)
                    try:
                        source = tar.extractfile(member)
                        for block in iter(lambda: source.read(1 << 20), b''):
                            if limit is not None:
                                limit.take(cid, len(block))
                            _write_all(descriptor, block)
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
                    _padding_is_zero(archive, member, cid)
                kinds[relative] = kind
            # tarfile stops at the first block that is no header and keeps
            # its offset (TarFile.offset).
            tar.fileobj.seek(tar.offset)
            end = tar.fileobj.read(tarfile.BLOCKSIZE)
            if end != tarfile.NUL * tarfile.BLOCKSIZE:
                raise BrokenAnswer(f"the answer for {cid} does not end with an end-of-archive block after its "
                                   f"last member: {len(end)} bytes follow it"
                                   + (", not all zero" if len(end) == tarfile.BLOCKSIZE else ""))
    except tarfile.TarError as e:
        raise BrokenAnswer(f"the answer for {cid} is no whole plain tar archive ({e})") from e
    except (ArchiveRefused, BrokenAnswer, OSError):
        raise
    except Exception as e:
        # Any other exception of reading the archive: tarfile's ValueError
        # over a pax sparse record that is no number, a MemoryError.
        raise BrokenAnswer(f"the answer for {cid} is not read as a tar archive ({e!r})") from e
    if not kinds:
        raise BrokenAnswer(f"the answer for {cid} holds no member")
    return kinds


# The longest CID text canonical_cid takes, in characters: the longest tag
# docker's reference grammar takes (distribution/reference, grammar line
# `tag := /[\w][\w.-]{0,127}/`), since a kept tree's holder name carries the
# tree's CID as its tag (tree_image_tag). A CIDv0 has 46 characters and a
# CIDv1 of a sha2-256 digest 59.
CID_TEXT_MAX_LENGTH = 128


def canonical_cid(value):
    """True when `value` is a CID in the one text form Kubo prints for it: a
    CIDv0 whose base58btc text decodes to a 34-byte sha2-256 multihash, or a
    CIDv1 ('b' base32) that is well formed and re-encodes to the same text, so
    its padding bits are zero, of at most CID_TEXT_MAX_LENGTH characters.
    pin/ls and files/stat name CIDs in that form. A 46-character base58 text
    starting "Qm" decodes to less than 2**269 and has no leading zero digit,
    so it is the only text of its 34 bytes."""
    if not isinstance(value, str) or len(value) > CID_TEXT_MAX_LENGTH:
        return False
    if value.startswith("Qm") and len(value) == 46:
        number = 0
        for c in value:
            digit = _BASE58.find(c)
            if digit < 0:
                return False
            number = number * 58 + digit
        return number.to_bytes(34, "big")[:2] == b"\x12\x20"
    if not looks_like_cid(value) or value != value.strip():
        return False
    body = value[1:]
    try:
        raw = base64.b32decode(body.upper() + "=" * (-len(body) % 8))
        version, i = _varint(raw, 0)
        _, i = _varint(raw, i)
        _, i = _varint(raw, i)
        length, i = _varint(raw, i)
    except ValueError:
        return False
    return (version == 1 and i + length == len(raw)
            and base64.b32encode(raw).decode().rstrip("=").lower() == body)


# What require_cid's message says of a call of Storage that hands a CID to
# Kubo's API as its argument.
KUBO_NOT_ASKED = "Kubo is not asked"


def require_cid(value, outcome="nothing is fetched"):
    """Raises ValueError unless `value` is a CID in canonical text
    (canonical_cid); the message quotes at most 80 characters of it and ends
    with `outcome`."""
    if not canonical_cid(value):
        raise ValueError(f"{str(value)[:80]!r} is not a CID in canonical text; {outcome}")


# The CIDs an order of a DO request fetches, read from the request's metadata
# (_getDORequestMetadata: [owner, metadata1, metadata2, metadata3, node]):
# metadata1 is v3:<image tree>:<trustedzone>:<compose>:<challenge>:<certificate>,
# field 1 of metadata2 is the code and field 1 of metadata3 the input, empty
# for a request without one.
RequestCids = namedtuple('RequestCids', 'tree compose challenge code input')
# The fields of RequestCids in the order they are checked, and how a refusal
# names each.
REQUEST_CID_FIELDS = (('tree', "image tree (metadata1 field 1)"), ('compose', "compose (metadata1 field 3)"),
                      ('challenge', "challenge (metadata1 field 4)"), ('code', "code (metadata2 field 1)"),
                      ('input', "input (metadata3 field 1)"))


def request_cids(metadata):
    """(RequestCids, None) of the DO request whose metadata is `metadata`
    when every string an order of it fetches is a CID in canonical text
    (canonical_cid): fields 1, 3 and 4 of metadata1, which is exactly six
    fields separated by ':' of which the first is v3, field 1 of metadata2
    and field 1 of metadata3 where it is not empty. (None, why) otherwise,
    `why` naming the field without quoting it and holding no ':'. Nothing
    is trimmed; metadata2 and metadata3 each need a field 1, so a value with
    no ':' is refused.

    canonical_cid checks these five strings. Field 2 of metadata1, the
    trustedzone, is checked otherwise: etny-node.py takes a request, and
    runs an order of it, only where it is one of the names the network runs
    (__trustedzone_refusal), and the order then joins it into its object
    store bucket (<trustedzone>-v3) and into the tested LAS files
    las-tested-<trustedzone>.id and .yml under the base path. The CIDs the
    rows of a session and of a hand-over, the ESR records and the tokens the
    replication pins name are checked with canonical_cid where they are
    read, before Kubo is asked or an object is named after them: in
    etny-node.py for a session's input rows, a predecessor's rows the spool
    reads, a fence's state CIDs, the ESR records and the replication's
    tokens; in replay.py (replay_set) for the hand-over's replay set; in
    broker.py (template_cids) for the reservation templates' tokens."""
    image, code, data = (value if isinstance(value, str) else None for value in metadata[1:4])
    fields = image.split(':') if image is not None else []
    if len(fields) != 6 or fields[0] != 'v3':
        return None, "its image metadata (metadata1) is not six fields of which the first is v3"
    code_fields = code.split(':') if code is not None else []
    if len(code_fields) < 2:
        return None, "its code metadata (metadata2) has no field 1"
    data_fields = data.split(':') if data is not None else []
    if len(data_fields) < 2:
        return None, "its input metadata (metadata3) has no field 1"
    cids = RequestCids(fields[1], fields[3], fields[4], code_fields[1], data_fields[1])
    for field, what in REQUEST_CID_FIELDS:
        value = getattr(cids, field)
        if (value or field != 'input') and not canonical_cid(value):
            return None, f"its {what} is not a CID in canonical text"
    return cids, None


def refused_content(cids, cid, fetched):
    """The reason an order of the request whose CIDs are `cids` (RequestCids)
    is refused when the node refuses the content of `cid` in the fetch of
    the fields `fetched` (names of RequestCids, in the order that fetch
    asked them): the first of them that names `cid`, the field whose fetch
    was refused, as REQUEST_CID_FIELDS names it, not quoted; the text holds
    no ':'."""
    names = dict(REQUEST_CID_FIELDS)
    field = next(field for field in fetched if getattr(cids, field) == cid)
    return f"its {names[field]} names content the node refuses"


def get_or_generate_uuid(filename):
    if os.path.exists(filename):
        with open(filename) as f:
            return f.read()
    _uuid = uuid.uuid4().hex
    os.makedirs(os.path.dirname(filename))
    with open(filename, "w+") as f:
        f.write(_uuid)
    return _uuid

# The seconds between the SIGTERM a command's process group is sent at its
# time limit and the SIGKILL that follows (run_ended_at). Measured on docker
# 29.9.2 and docker-compose v5.6.1: a `docker pull` and a `docker-compose up`
# whose groups got SIGTERM had no process left 1 s later, and none needed a
# SIGKILL; 10 s is a chosen bound above that, which a program that takes no
# SIGTERM waits out.
COMMAND_KILL_SECONDS = 10


def _signal_group(process, kill):
    """Sends the process group of `process` (a session leader:
    start_new_session) SIGKILL where `kill`, SIGTERM otherwise; where os
    has no killpg (Windows), the process alone is killed or terminated. A
    group or process that is gone is no error."""
    try:
        if hasattr(os, 'killpg'):
            os.killpg(process.pid, signal.SIGKILL if kill else signal.SIGTERM)
        elif kill:
            process.kill()
        else:
            process.terminate()
    except OSError:
        pass


def run_ended_at(args, timeout, errors, env=None):
    """Runs the command `args`, in a session and process group of its own
    (start_new_session; on Windows the process alone), until it ends or
    `timeout` seconds pass, and returns (exit code, output): its standard
    output, with its error stream merged in where `errors` and discarded
    otherwise, decoded. At `timeout` its group is sent SIGTERM and,
    COMMAND_KILL_SECONDS later, SIGKILL, and the exit code is None, the
    output read until then returned; the output of a group whose pipe stays
    open COMMAND_KILL_SECONDS after the SIGKILL is not waited for, so a
    command ended at `timeout` returns at most 2 x COMMAND_KILL_SECONDS
    after it. (None, '')
    for a command that cannot be started and for a `timeout` of 0 or less,
    which starts nothing. `env` is the command's environment, the process's
    own when None. Its standard input is the null device."""
    if timeout <= 0:
        return None, ''
    try:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT if errors else subprocess.DEVNULL, env=env,
                                   start_new_session=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, ''
    code = None
    try:
        out, _ = process.communicate(timeout=timeout)
        code = process.returncode
    except subprocess.TimeoutExpired:
        _signal_group(process, kill=False)
        try:
            out, _ = process.communicate(timeout=COMMAND_KILL_SECONDS)
        except subprocess.TimeoutExpired:
            _signal_group(process, kill=True)
            try:
                out, _ = process.communicate(timeout=COMMAND_KILL_SECONDS)
            except subprocess.TimeoutExpired:
                out = b''
    return code, out.decode(errors='replace') if out else ''


def run_subprocess_status(args, timeout, logger, env=None):
    """Runs the command `args` for at most `timeout` seconds (run_ended_at)
    and returns (exit code, output), the output being its stdout and stderr
    merged and decoded, logged at DEBUG on `logger` where one is given; the
    exit code is None for a command ended at `timeout` or not started. `env`
    is the command's environment, the process's own when None."""
    code, output = run_ended_at(args, timeout, True, env)
    if output and logger is not None:
        logger.debug(output)
    return code, output


def run_subprocess_bounded(args, timeout):
    """Runs the command `args` for at most `timeout` seconds (run_ended_at)
    and returns (exit code, stdout decoded); its stderr is discarded. The
    exit code is None when the command cannot be run or does not end within
    `timeout`."""
    return run_ended_at(args, timeout, False)


# The file under the cache base path that records the image trees whose enclave
# images docker holds (record_enclave_image_tree / enclave_image_record): a JSON
# list, the tree run most recently first, of objects {"tree": <tree hash>,
# "images": {<reference>: <image ID>}}, each reference one a compose of that
# tree ran (<repository>:<tag>, compose_form.IMAGE_REFERENCES; an earlier
# agent recorded the references a compose named) and its ID that of the image
# the agent pulled for it from the tree's registry. No entry is a string, so a
# reader that takes the list's strings as tree hashes reads no tree.
ENCLAVE_IMAGES_MARKER = '.enclave-images'
# The file under the cache base path that holds, in the record's form, the
# entries that left the record and whose images a drop has not removed yet
# (etny-node.py __drop_enclave_images), at most ENCLAVE_IMAGES_LEAVING_MAX of
# them, the newest: a chosen bound, three times the default count of kept
# trees (config.enclave_image_trees_kept).
ENCLAVE_IMAGES_LEAVING = '.enclave-images-leaving'
ENCLAVE_IMAGES_LEAVING_MAX = 15

# A docker image ID, as `docker image inspect --format '{{.Id}}'` prints it:
# sha256: and 64 lower-case hex digits.
IMAGE_ID = re.compile(r'sha256:[0-9a-f]{64}')


def image_id(text):
    """The docker image ID (IMAGE_ID) the text `text` is, followed by at most
    one line end; None for any other text: an empty one, two lines,
    upper-case digits, another number of digits, no `sha256:`."""
    found = IMAGE_ID.fullmatch(text[:-1] if text.endswith('\n') else text)
    return found.group(0) if found else None


def enclave_image_record(base_path, name=ENCLAVE_IMAGES_MARKER):
    """[(tree hash, {reference: image ID})]: the image trees whose enclave
    images docker holds, the tree run most recently first, as
    record_enclave_image_tree recorded them under `base_path` (or the
    entries of the file `name` there written in the record's form,
    ENCLAVE_IMAGES_LEAVING). A record of an
    earlier agent, a JSON list of tree hashes or one bare hash (a text that
    looks_like_cid), gives those trees with no image IDs, in its order. An
    entry that is neither a non-empty string nor an object whose `tree` is a
    non-empty string and whose `images` is an object, an image whose ID is
    not an IMAGE_ID, and a tree recorded again further down the list are left
    out; a record that cannot be read as UTF-8, is not JSON or is no list
    gives no trees."""
    try:
        with open(os.path.join(base_path, name), encoding='utf-8') as marker:
            text = marker.read().strip()
    except (OSError, ValueError):
        return []
    if looks_like_cid(text):
        return [(text, {})]
    try:
        entries = json.loads(text)
    except ValueError:
        return []
    if not isinstance(entries, list):
        return []
    record = []
    for entry in entries:
        if isinstance(entry, str):
            tree, images = entry, {}
        elif isinstance(entry, dict) and isinstance(entry.get('images'), dict):
            tree = entry.get('tree')
            images = {reference: image for reference, image in entry['images'].items()
                      if isinstance(image, str) and IMAGE_ID.fullmatch(image)}
        else:
            continue
        if isinstance(tree, str) and tree and all(tree != known for known, _ in record):
            record.append((tree, images))
    return record


def enclave_image_ids(base_path, tree):
    """{reference: image ID} of the image tree `tree` in the record under
    `base_path` (enclave_image_record); {} when it holds none."""
    return dict(enclave_image_record(base_path)).get(tree, {})


def network_keeps(base_path):
    """What the network folder `base_path` keeps in docker, read as the agent
    writes it: ([(tree, {reference: image ID})] of its record,
    ENCLAVE_IMAGES_MARKER, the list of an earlier agent and its one bare
    hash included; [(trustedzone, tested tree, image ID, LAS reference or
    None)] of its tested LAS ID files, cache_config.tested_las_files, the
    LAS reference read from the las service block beside each). A folder
    that does not exist keeps nothing. Raises OSError when the folder or one
    of those files exists and cannot be read, and ValueError when one holds
    anything the agent does not write: what such a folder keeps is not
    known. Each error names the file it is about."""
    if not os.path.lexists(base_path):
        return [], []
    tested_files = tested_las_files(base_path)
    entries = []
    marker_file = os.path.join(base_path, ENCLAVE_IMAGES_MARKER)
    try:
        with open(marker_file, encoding='utf-8') as marker:
            text = marker.read().strip()
    except FileNotFoundError:
        text = None
    except ValueError as e:
        raise ValueError(f"{marker_file} is not read as UTF-8 ({e})") from e
    if text is not None and looks_like_cid(text):
        entries.append((text, {}))
    elif text is not None:
        try:
            listed = json.loads(text)
        except ValueError as e:
            raise ValueError(f"{marker_file} is no JSON ({e})") from e
        if not isinstance(listed, list):
            raise ValueError(f"{ENCLAVE_IMAGES_MARKER} under {base_path} is no list")
        for entry in listed:
            if isinstance(entry, str) and entry:
                entries.append((entry, {}))
            elif (isinstance(entry, dict) and isinstance(entry.get('tree'), str) and entry['tree']
                  and isinstance(entry.get('images'), dict)
                  and all(isinstance(found, str) and IMAGE_ID.fullmatch(found) for found in entry['images'].values())):
                entries.append((entry['tree'], dict(entry['images'])))
            else:
                raise ValueError(f"{ENCLAVE_IMAGES_MARKER} under {base_path} holds an entry of another shape")
    tested = []
    for trustedzone, id_file, block_file in tested_files:
        try:
            with open(id_file, encoding='utf-8') as fh:
                kept = json.load(fh)
        except ValueError as e:
            raise ValueError(f"{id_file} is no JSON of UTF-8 ({e})") from e
        if not (isinstance(kept, dict) and isinstance(kept.get('tree'), str) and kept['tree']
                and isinstance(kept.get('id'), str) and IMAGE_ID.fullmatch(kept['id'])):
            raise ValueError(f"{id_file} holds no tested LAS")
        las = las_of_tested_tree(block_file) if os.path.exists(block_file) else None
        tested.append((trustedzone, kept['tree'], kept['id'], las))
    return entries, tested


def las_of_tested_tree(las_file):
    """The LAS reference a tested trustedzone tree runs, from its LAS file
    `las_file` (cache_config.tested_las_filepath) as an agent writes it:
    None where the file holds white space alone (the tree runs no LAS),
    compose_form.IMAGE_REFERENCES of las otherwise. The agent writes that
    reference into the file, or nothing; an earlier agent wrote the las
    service block of the tested compose, whose image the form admits only as
    that reference. The file is not read as a compose. Raises OSError where
    it cannot be read."""
    with open(las_file, 'rb') as fh:
        text = fh.read()
    return compose_form.IMAGE_REFERENCES[compose_form.LAS] if text.strip() else None


def record_enclave_image_tree(base_path, image_hash, keep, pulled):
    """Records the image tree `image_hash` under `base_path` as the tree whose
    enclave images docker holds and ran last, ahead of the trees recorded
    before (enclave_image_record), keeping the `keep` most recent; returns the
    entries dropped from the record, [(tree, {reference: image ID})].
    `pulled` ({reference: image ID, or None when none was read}) are the
    references pulled for the tree by the order that ran it: the tree's entry
    takes their IDs, a reference with None losing the ID it held, and keeps
    the IDs it held for the other references; {} leaves them as they are.
    The record is written beside and moved over the earlier one
    (write_beside)."""
    record = enclave_image_record(base_path)
    images = dict(dict(record).get(image_hash, {}))
    for reference, image in pulled.items():
        if image is None:
            images.pop(reference, None)
        else:
            images[reference] = image
    trees = [(image_hash, images)] + [(tree, ids) for tree, ids in record if tree != image_hash]
    kept, dropped = trees[:keep], trees[keep:]
    write_beside(os.path.join(base_path, ENCLAVE_IMAGES_MARKER),
                 json.dumps([{'tree': tree, 'images': ids} for tree, ids in kept]))
    return dropped


def tree_image_tag(image, tree):
    """<repository>:<tree>: the name the agent tags the image it pulled for
    the reference `image` (<repository>:<tag>) of the image tree `tree` with,
    by the image's ID, a holder that keeps a name on the image while the tree
    is in the record (record_enclave_image_tree), which a `docker image
    prune` run on the node leaves (the agent runs none). The agent runs an
    order's images by their IDs and pulls the references the tree's
    registry names. While a network's record
    keeps the tree, etny-node.py __drop_enclave_images tags it again by the
    ID the record names before it removes anything; once the tree leaves
    the record and no network's record keeps it, it removes every name
    ending in `:<tree>`, whatever image it points at."""
    return f"{image.rsplit(':', 1)[0]}:{tree}"


def passed_las_tag(image, trustedzone):
    """<repository>:tested-<trustedzone>: the name the agent tags the LAS
    image `image` (<repository>:<tag>) of the tree that passed this node's
    integration test for trustedzone `trustedzone` with, by the image's ID
    (etny-node.py __keep_tested_las), a holder that keeps a name on the
    image, which a `docker image prune` run on the node leaves (the agent
    runs none). The agent runs the tested LAS by the image ID kept in
    las-tested-<trustedzone>.id."""
    return f"{image.rsplit(':', 1)[0]}:tested-{trustedzone}"


def candidate_las_names(trustedzone, requirements, passed):
    """The trustedzone names whose tested LAS an order of `trustedzone` runs,
    the order's own first, then the others among `passed` ({name: tested
    tree}) with its platform requirement (`requirements`, {name:
    requirement}), sorted."""
    requirement = requirements.get(trustedzone)
    others = sorted(name for name in passed if name != trustedzone and requirements.get(name) == requirement)
    return [trustedzone] + others


# What the SCONE runtime prints once the enclave exists: the starter's line on
# the enclave's creation (SCONE_LOG=DEBUG, which the composes set), and the
# message with which the runtime applies the session's configuration after the
# attestation (WARN level). Everything before them, the layout lines and the
# resolver's dump of the CAS address lookup, precedes the creation.
ENCLAVE_RUNTIME_UP_MARKERS = ('enclave created in', 'Applying process working directory')


def enclave_runtime_up(log_text):
    """Whether the enclave container output `log_text` shows the enclave
    created (ENCLAVE_RUNTIME_UP_MARKERS)."""
    return any(marker in log_text for marker in ENCLAVE_RUNTIME_UP_MARKERS)


# How often await_enclave_runtime reads the container, seconds.
ENCLAVE_RUNTIME_POLL_SECONDS = 2


def await_enclave_runtime(name, timeout, states=None, log_tail=None, sleep=time.sleep, now=time.monotonic):
    """Waits up to `timeout` seconds for the enclave container `name` to print
    a line from inside the enclave (enclave_runtime_up), reading its state and
    output every ENCLAVE_RUNTIME_POLL_SECONDS. Returns (up, waited): `up` is
    False when the container is not running any more or the timeout passes.
    `states` and `log_tail` default to docker_container_states and
    docker_container_log_tail."""
    states = states or docker_container_states
    log_tail = log_tail or docker_container_log_tail
    started = now()
    while True:
        state = states([name]).get(name)
        if state is not None and state.get('Status') != 'running':
            return False, now() - started
        if enclave_runtime_up(log_tail(name, lines=200)):
            return True, now() - started
        if now() - started >= timeout:
            return False, now() - started
        sleep(min(ENCLAVE_RUNTIME_POLL_SECONDS, timeout - (now() - started)))


# How many transactions, at the configured gas limit and price, a node's wallet
# must cover before the node takes a request: the RPC refuses a transaction
# whose sender cannot pay gas limit times price up front, and an order's first
# two are the DP request and the placement.
WALLET_GAS_TRANSACTIONS = 2


def wallet_covers(balance_wei, gas_limit, gas_price_wei, transactions=WALLET_GAS_TRANSACTIONS):
    """Whether `balance_wei` pays `transactions` transactions of `gas_limit`
    gas at `gas_price_wei`."""
    return int(balance_wei) >= int(transactions) * int(gas_limit) * int(gas_price_wei)


def placement_block_of(logs, order_id):
    """The block number of the _placeOrderEV log in `logs` (web3 event logs,
    args._orderNumber) that placed `order_id`; None when none did."""
    for log in logs:
        if int(log['args']['_orderNumber']) == int(order_id):
            return int(log['blockNumber'])
    return None


def block_ranges(from_block, to_block, chunk):
    """The inclusive block ranges (start, stop) that cover [from_block,
    to_block] in ascending order, each of at most `chunk` blocks: the ranges
    the agent's scans request from the RPC one eth_getLogs at a time
    (config.NetworkConfig.logs_chunk_blocks; the LiteForge RPC refuses a
    range of more than 3000 blocks). A from_block below 0 starts at 0, a
    to_block below from_block yields no range, a chunk below 1 is refused."""
    chunk = int(chunk)
    if chunk < 1:
        raise ValueError(f"block_ranges: chunk {chunk} is below 1 block")
    start = max(0, int(from_block))
    end = int(to_block)
    while start <= end:
        stop = min(start + chunk - 1, end)
        yield start, stop
        start = stop + 1


def transaction_known(error):
    """Whether `error` is a transaction pool's answer that it holds the
    transaction already: OpenEthereum's "Transaction with the same hash was
    already imported", geth's "already known". The send that put it there
    succeeded, and its receipt is to be waited for."""
    text = str(error).lower()
    return 'already imported' in text or 'already known' in text


def insufficient_funds(error):
    """Whether `error` is an RPC's refusal of a transaction for its sender's
    balance: OpenEthereum's code -32010 "Insufficient funds. The account you
    tried to send transaction from does not have enough funds", geth's
    "insufficient funds for gas * price + value"."""
    return 'insufficient funds' in str(error).lower()


def transaction_refused(error):
    """Whether `error` is an RPC's answer to eth_sendRawTransaction that its
    node did not take the transaction into its pool, by one of two causes:
    the sender's balance (insufficient_funds); a gas price below the node's
    floor or below that of the transaction its pool holds at the same nonce
    (OpenEthereum's code -32010 "Transaction gas price is too low. It does
    not satisfy your node's minimal gas price" and "Transaction gas price
    <price> is too low. There is another transaction with same nonce in the
    queue", geth's and Bor's "transaction underpriced", "replacement
    transaction underpriced" and "max fee per gas less than block base
    fee"). web3 raises such an answer as Web3RPCError, whose text holds the
    answer's code and message. Any other error is no such answer: a pool's
    answer that it holds the transaction already (transaction_known), and an
    answer that the transaction's nonce is below the sender's count
    (OpenEthereum's "Transaction nonce is too low", geth's and Bor's "nonce
    too low"), which a node gives for bytes it has mined: web3's provider
    hands eth_sendRawTransaction to the RPC again after a time-out, a closed
    connection or an HTTP error status, and its caller reads the last
    answer alone."""
    text = str(error).lower()
    return (insufficient_funds(error)
            or ('transaction gas price' in text and 'too low' in text)
            or 'transaction underpriced' in text
            or 'less than block base fee' in text)


def nonce_held(error):
    """Whether `error` is an RPC's refusal of a transaction because its pool
    holds another transaction of the sender at the same nonce:
    OpenEthereum's code -32010 "Transaction gas price <price> is too low.
    There is another transaction with same nonce in the queue", geth's and
    Bor's "replacement transaction underpriced" (Hardhat's "Replacement
    transaction underpriced. A gasPrice/maxFeePerGas of at least <price> is
    necessary to replace the existing transaction with nonce <nonce>.")."""
    text = str(error).lower()
    return 'same nonce' in text or 'replacement transaction underpriced' in text


def revert_reason(error):
    """The reason a contract revert carried, from a web3 ContractLogicError
    whose args are the message web3 builds, 'execution reverted: <reason>',
    and the revert data; None when the revert carried no data (web3 gives
    the data as '0x' or 'Reverted 0x'), which an RPC replica that lags
    behind the chain answers for a call about a request it has not seen yet.
    Revert data without a reason string (a custom error) is returned as its
    hex."""
    message = str(error.args[0]) if error.args else str(error)
    if message.startswith('execution reverted'):
        reason = message[len('execution reverted'):].lstrip(':').strip()
    else:
        reason = message.strip()
    if reason:
        return reason
    data = str(error.args[1]).strip() if len(error.args) > 1 and error.args[1] is not None else ''
    if data.startswith('Reverted '):
        data = data[len('Reverted '):]
    return data if data not in ('', '0x') else None


def environment_failure(step, output):
    """The reason an order's enclave environment did not come up: `step` says
    what did not start, `output` is the failing docker command's output, of
    which the last line that reports an error (or the last line at all) is
    kept, its final ENCLAVE_FAILURE_TEXT_MAX characters. The text carries no
    ':' (enclave_failure)."""
    lines = [line.strip() for line in (output or '').splitlines() if line.strip()]
    errors = [line for line in lines if 'error' in line.lower()]
    detail = (errors or lines or ['no output'])[-1][-ENCLAVE_FAILURE_TEXT_MAX:]
    return f"{step} - {detail}".replace(':', ' ')


# What `docker-compose up` of an enclave compose runs with on a node: the
# version docker-compose states (`version --short`; None where it is not
# read), the options of `up` the agent gives where that `up` lists them, and
# whether `up` takes `--pull never`.
ComposeUp = namedtuple('ComposeUp', 'version options pulls_never')
# The longest version text the agent logs.
COMPOSE_VERSION_MAX = 64


# An option of a command's help (help_options): its `head`, the words of its
# first line before the first run of two or more spaces (its names and the
# name of its value), and its `text`, every word of its lines.
HelpOption = namedtuple('HelpOption', 'head text')


def help_options(help_text):
    """{option name: HelpOption} of a command's `--help` answer, read so
    that no wrapping of the help changes it: a line whose first character
    that is no white space is '-' begins an option, named by each of the
    words of its head that begin with '-' (a trailing ',' dropped: '-d,
    --detach'), and every later line that begins no option, up to the next
    one that does, is joined to its text with one space; a line that is
    empty or begins with no white space ends the options' text. Words are
    split at white space."""
    options, text = {}, None
    for line in help_text.splitlines():
        words = line.split()
        if words and words[0].startswith('-'):
            head = re.split(r'\s{2,}', line.strip(), maxsplit=1)[0].split()
            text = [' '.join(words)]
            for name in (word.rstrip(',') for word in head if word.startswith('-')):
                options[name] = (head, text)
        elif text is not None and words and line[:1].isspace():
            text.append(' '.join(words))
        else:
            text = None
    return {name: HelpOption(' '.join(head), ' '.join(text)) for name, (head, text) in options.items()}


def compose_up_of(version_text, help_text):
    """ComposeUp of docker-compose's answers to `version --short`
    (`version_text`, None where it was not read) and to `up --help`
    (`help_text`, '' where it was not read), its options read by
    help_options. `up` takes `--pull never` where it lists the option
    `--pull` with a value (a word of its head that begins no option:
    Compose v2's `--pull string`) and the option's text names no list of
    values in parentheses joined by '|', or one that holds `never` (Compose
    v2 writes `("always"|"missing"|"never")`, on the option's line or on the
    next one where it wraps; `up -d --pull never --no-build` measured on
    v5.6.1); it then runs with `--pull never --no-build`. Otherwise `up`
    runs with `--no-build` where it lists that option (Compose v1 1.25.5
    lists it and no `--pull`), and with no option where it does not."""
    options = help_options(help_text)
    pull = options.get('--pull')
    takes_value = pull is not None and any(not word.startswith('-') for word in pull.head.split())
    values = re.findall(r'\(([^()]*\|[^()]*)\)', pull.text) if pull is not None else []
    pulls_never = takes_value and (not values or any('never' in group for group in values))
    options_given = ('--pull', 'never') if pulls_never else ()
    options_given += ('--no-build',) if '--no-build' in options else ()
    version = version_text.strip()[:COMPOSE_VERSION_MAX] if version_text and version_text.strip() else None
    return ComposeUp(version, options_given, pulls_never)

def pinned_within(storage, cid, deadline, now=time.monotonic, made=None):
    """Whether `cid` is pinned in `storage`'s Kubo, pinning it from the network
    when it is not, until `deadline` (a `now()` value) at the latest. Returns
    None when it is pinned, otherwise why it is not. Where Kubo answered
    pin/ls that it does not pin `cid` (Storage.pin_state False) and the pin
    made here landed, `cid` is added to the set `made`, so the fetch the
    caller makes next (Storage.download's `made`) knows the pin as its own;
    a pin that stood, and one whose state pin/ls did not answer, is not
    added. Raises ValueError, before Kubo is asked, when `cid` is no CID in
    canonical text (require_cid)."""
    require_cid(cid, KUBO_NOT_ASKED)
    state = storage.pin_state(cid)
    if state:
        return None
    remaining = int(deadline - now())
    if remaining < 1:
        return "not pinned here, and no time is left to fetch it"
    try:
        storage.pin_add_watched(cid, remaining, lambda: None, interval=5)
    except Exception as e:
        return f"not pinned here, and not fetched within {remaining} s ({e})"
    if state is False and made is not None:
        made.add(cid)
    return None


# A state object no node served when an order's staging asked for it is asked
# for again this many seconds later, doubling per failed attempt up to the
# maximum.
ESR_FETCH_DEFER_SECONDS = 600
ESR_FETCH_DEFER_MAX_SECONDS = 6 * 3600


class FetchDeferrals:
    """For each CID whose network fetch failed, when it is fetched again."""

    def __init__(self, now=time.monotonic):
        self._now = now
        # cid -> (time of the next attempt, the wait that set it)
        self._next = {}

    def deferred(self, cid):
        """True while `cid`'s next attempt lies ahead."""
        entry = self._next.get(cid)
        return entry is not None and self._now() < entry[0]

    def failed(self, cid):
        """Record that `cid` was not served and return the wait, in seconds,
        before its next attempt: ESR_FETCH_DEFER_SECONDS after the first
        failure, twice the previous wait after each further one, at most
        ESR_FETCH_DEFER_MAX_SECONDS."""
        entry = self._next.get(cid)
        wait = ESR_FETCH_DEFER_SECONDS if entry is None else min(entry[1] * 2, ESR_FETCH_DEFER_MAX_SECONDS)
        self._next[cid] = (self._now() + wait, wait)
        return wait

    def served(self, cid):
        """Forget `cid`'s failures: it was fetched."""
        self._next.pop(cid, None)


def staging_plan(cids, is_pinned, deferrals):
    """(local, remote): the CIDs of `cids` pinned here, which an order's
    staging writes first, and the ones to fetch from the network, without
    those whose fetch `deferrals` holds back. Each list is sorted."""
    local, remote = [], []
    for cid in cids:
        if is_pinned(cid):
            local.append(cid)
        elif not deferrals.deferred(cid):
            remote.append(cid)
    return sorted(local), sorted(remote)


# A uint256 in the text of a row's field (an order id, a block number): 1 to
# 78 ASCII digits, the digits of 2**256 - 1, as the intake reads a request id
# (ipfs_intake._PATH).
UINT256_TEXT = re.compile(r'[0-9]{1,78}')


def uint256_of(text):
    """The number the text `text` of a row's field names, read with int()
    only where it is 1 to 78 ASCII digits (UINT256_TEXT); None for any other
    text (a sign, a blank, an underscore, a digit outside ASCII, more
    digits) and for a value that is no str."""
    if not isinstance(text, str) or not UINT256_TEXT.fullmatch(text):
        return None
    return int(text)


# A session's task wallet attestation, staged by the trustedzone as
# session.wallet.proof and broadcast by the node as the 'etny-sw' row:
# 'v1:<orderId>:<taskWallet>:<sigDerHex>', the signature being the enclave's
# certificate key's over 'etny-sw|<orderId>|<taskWallet>'.
SESSION_WALLET_ROW_VERSION = 'v1'


def session_wallet_attestation(value, order_id):
    """(wallet, signature hex) from a session.wallet.proof value staged for
    `order_id`, its order id read as uint256_of reads it; None for a value
    of any other shape or order."""
    parts = str(value or '').strip().split(':')
    if len(parts) != 4 or parts[0] != SESSION_WALLET_ROW_VERSION:
        return None
    wallet, sig = parts[2], parts[3]
    try:
        if uint256_of(parts[1]) != int(order_id):
            return None
        if len(wallet) != 42 or not wallet.startswith('0x'):
            return None
        int(wallet[2:], 16)
        if len(sig) < 16 or len(bytes.fromhex(sig)) * 2 != len(sig):
            return None
    except ValueError:
        return None
    return wallet, sig


# The .env the agent uploads for the trustedzones (PHASE-E-PLAN.md E5). The
# trustedzones admit ETNY_MODE, ETNY_ORDER_ID, ETNY_CLIENT_CHALLENGE,
# ETNY_RUN_INTEGRATION_TEST, ETNY_NODE_ADDRESS and ETNY_PROBE_FIRST and log
# every other key as ignored; the chain, contract and provider keys stay for
# the images that predate the allowlist.

def integration_env(network_config, node_address):
    """The integration test's .env: ETNY_NODE_ADDRESS is the wallet the DP
    requests are added with (the capability record's node); never
    ETNY_PROBE_FIRST."""
    return {
        "ETNY_CHAIN_ID": network_config.chain_id,
        "ETNY_SMART_CONTRACT_ADDRESS": network_config.contract_address,
        "ETNY_WEB3_PROVIDER": network_config.rpc_url,
        "ETNY_RUN_INTEGRATION_TEST": 1,
        "ETNY_ORDER_ID": 0,
        "ETNY_NODE_ADDRESS": node_address,
    }


# The most bytes of an order's stored challenge the agent takes: MAX_STORED
# of the validators' form of a stored challenge (ethernity-cas
# rust/src/client_challenge.rs, clause 1).
CHALLENGE_MAX_BYTES = 64 * 1024
# The 64 characters of the standard base64 alphabet (RFC 4648 section 4).
BASE64_ALPHABET = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def standard_base64(text):
    """True when the bytes `text` are strict standard base64 (RFC 4648
    section 4), as client_challenge.rs base64_strict takes it: a length
    that is a multiple of 4; every byte one of the 64 characters of
    BASE64_ALPHABET, but for one or two '=' that end the text; and the bits
    of the last character before the padding that stand under it zero (2
    bits under one '=', 4 under two). The empty text is one."""
    if len(text) % 4:
        return False
    body = text.rstrip(b"=")
    padding = len(text) - len(body)
    if padding > 2 or body.translate(None, BASE64_ALPHABET):
        return False
    return padding == 0 or (BASE64_ALPHABET.index(body[-1]) & ((1 << (2 * padding)) - 1)) == 0


def order_challenge(stored, cid, read_error=None, cidv0=False):
    """(challenge, None): the bytes `stored` of an order's challenge file,
    nothing trimmed, cut or changed, as the text of the value of
    ETNY_CLIENT_CHALLENGE in the order's .env, where they hold clause 1 of
    the validators' form of a stored challenge (client_challenge.rs
    parse_stored): at most CHALLENGE_MAX_BYTES bytes of strict standard
    base64 (standard_base64), and where `cid`, the challenge's field of the
    request (metadata1 field 4), is the raw CIDv1 of the bytes: the CIDv1
    of the bytes as one raw block with their sha2-256 digest, 'b' and the
    lowercase base32 of 0x01 0x55 0x12 0x20 and the digest; with `cidv0`,
    the agent's rule on a
    network that is not PoX 2.0, also where `cid` is the CIDv0 Kubo's
    default add gives the bytes as one chunk (dag_pb_file_cidv0), as runner
    releases before 2026-10-01 name a challenge. `cid` is compared whole: a
    CID with anything around it is refused (request_cids refuses it before
    the fetch). Such a text is ASCII and holds no white space, line end,
    NUL, '#' or quote.
    (None, why) for any other bytes, in the order parse_stored judges them:
    more than CHALLENGE_MAX_BYTES bytes, then any text that is no such
    base64; then for a `cid` of any other form, or of other bytes; for
    `read_error`, the OSError the read of the challenge file raised, a file
    that was not read; and for `stored` None, a name at which os.lstat reads
    no regular file. `why` names the field as REQUEST_CID_FIELDS does and
    holds no ':'."""
    field = dict(REQUEST_CID_FIELDS)['challenge']
    if read_error is not None:
        return None, f"its {field} is not read"
    if stored is None:
        return None, f"its {field} is not a file"
    if len(stored) > CHALLENGE_MAX_BYTES:
        return None, f"its {field} is longer than {CHALLENGE_MAX_BYTES} bytes"
    if not standard_base64(stored):
        return None, f"its {field} is not standard base64"
    if cid == _cid_b32(_pb_raw_cid(stored)) or (cidv0 and cid == dag_pb_file_cidv0(stored)):
        return stored.decode('ascii'), None
    if cidv0:
        return None, f"its {field} is not the raw CIDv1 or the one-block CIDv0 of its bytes"
    return None, f"its {field} is not the raw CIDv1 of its bytes"


# What no value of an enclave's .env holds: the characters at which
# str.splitlines ends a line (LF, CR, VT, FF, FS, GS, RS, NEL, U+2028,
# U+2029) and NUL.
ENV_VALUE_REFUSED = "\n\r\v\f\x1c\x1d\x1e\x85\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}\0"


def env_file_text(env):
    """The text of an enclave's .env holding `env` (key: value): one line
    key=value and a line feed for each entry, the value as str() gives it.
    Raises ValueError, naming the key, where a value holds a character of
    ENV_VALUE_REFUSED, so that each value stands on its own line."""
    lines = []
    for key, value in env.items():
        text = str(value)
        if any(character in ENV_VALUE_REFUSED for character in text):
            raise ValueError(f"the value of {key} holds a line end or a NUL; no .env is written with it")
        lines.append(f"{key}={text}\n")
    return "".join(lines)


def order_env(network_config, order_id, challenge, node_address, probe_first):
    """An order's .env: ETNY_NODE_ADDRESS as the integration test's and, with
    `probe_first`, ETNY_PROBE_FIRST=1 (the order's probe plan forced, the
    first order after a new capability record)."""
    env = {
        "ETNY_CHAIN_ID": network_config.chain_id,
        "ETNY_SMART_CONTRACT_ADDRESS": network_config.contract_address,
        "ETNY_WEB3_PROVIDER": network_config.rpc_url,
        "ETNY_CLIENT_CHALLENGE": challenge,
        "ETNY_ORDER_ID": order_id,
        "ETNY_NODE_ADDRESS": node_address,
    }
    if probe_first:
        env["ETNY_PROBE_FIRST"] = "1"
    return env


def order_bucket_name(image_name: str, protocol: str) -> str:
    """The object-store bucket of an order's enclaves, "<image name>-<protocol>"
    from fields 2 and 0 of the request's image metadata: etny-pynithy-v3 for
    a v3 request that names the trustedzone etny-pynithy."""
    return f'{image_name}-{protocol}'


# The protocol version a DP request's metadata2 names.
DP_REQUEST_PROTOCOL = 'v3'
# The DP request adds the agent sends, by signature: the legacy add, the V2
# add of a PoX whose VERSION() is "1.2" (gflops uint32, selector 0x6e01d461)
# and the V2 add of one whose VERSION() is "2.0" (gflops uint40, selector
# 0x72a6bda7; pox20.EPC_VERSION).
DP_ADD_LEGACY = '_addDPRequest(uint8,uint8,uint8,uint8,uint16,uint8,string,string,string,string)'
DP_ADD_V2 = 'addDPRequestV2(uint8,uint8,uint8,uint8,uint16,uint32,uint256,string,string,string,string)'
DP_ADD_V2_EPC = 'addDPRequestV2(uint8,uint8,uint8,uint8,uint16,uint40,uint256,string,string,string,string)'
# The agent's bound on each of a DP request's four metadata strings, in UTF-8
# bytes: the PoX bounds a DO request's strings at 2,048 bytes and none of a DP
# request's, and the agent holds its own to the same figure.
DP_METADATA_MAX_BYTES = 2048
# GFLOPS per CU, the contracts' GFLOPS_PER_CU; a DP request with gflops 0 is
# recorded at 100 (one CU).
GFLOPS_PER_CU = 100
# A 2.0 DP request's terms, as dpTerms(id) answers them; gflops is the GFLOPS
# the offer was added with (dp_request_arguments' gflops, 100 for one added
# with 0).
DPTerms = namedtuple('DPTerms', 'gflops tip accepts_reserved expires_at recorded')
# The reader's settlementOf(orderId) answer.
Settlement = namedtuple('Settlement', 'hours_billed work_wei fees_wei chain_paid_wei refund_wei outcome')
# Why a DO request is not taken (do_request_verdict): the kind, one of
# 'legacy', 'reserved', 'price', 'gflops' and 'legacy-price', and the text
# logged.
Refusal = namedtuple('Refusal', 'kind text')
# The refusals the pre-filter caches against the DO request, which they hold
# for: the legacy compare's, a reserved request's and a maxGflops refusal. A
# price refusal is not cached: the quote moves every epoch.
CACHED_REFUSALS = ('legacy', 'reserved', 'gflops')

# The gas limit of a DP request __send_dp_request sends, in percent over its
# estimate: the estimate is made at the head block and the request is mined
# in a later one, where the call needs up to 1.5 % more (Amoy, 2026-11-13).
DP_REQUEST_GAS_HEADROOM_PERCENT = 25


def gas_with_headroom(estimate, percent=DP_REQUEST_GAS_HEADROOM_PERCENT):
    """The gas limit `estimate` takes with `percent` of headroom, rounded
    up."""
    return (int(estimate) * (100 + int(percent)) + 99) // 100


def resource_refusal_holds(needs, offer):
    """Whether a DO request needing `needs` (cpu, memory, storage, bandwidth)
    is refused by this node's `offer` of the same four: it is while any need
    exceeds the offer."""
    return any(int(need) > int(have) for need, have in zip(needs, offer))


def dp_terms(raw):
    """DPTerms from a dpTerms(id) answer (gflops, tipPerCuHourWei,
    acceptsReservedOrders, expiresAt, recorded)."""
    return DPTerms(int(raw[0]), int(raw[1]), bool(raw[2]), int(raw[3]), bool(raw[4]))


def tip_per_cu_hour_wei(configured_tip, profile_gas, avg_gas_price_wei, token_per_pol, gflops, hours=TIP_HOURS):
    """A 2.0 DP request's tip in token wei per CU-hour: the operator's
    `configured_tip` plus the node's own gas, the sum of `profile_gas`
    ({kind: gas} of the gas profile) at `avg_gas_price_wei` converted at
    `token_per_pol` (token wei per 1e18 gas-token wei), spread over
    `gflops` / GFLOPS_PER_CU CU (`gflops` the node's GFLOPS, 0: one CU) for
    `hours` and rounded up; at most MAX_TIP."""
    gas = sum(int(value) for value in profile_gas.values())
    gflops = int(gflops) or GFLOPS_PER_CU
    numerator = gas * int(avg_gas_price_wei) * int(token_per_pol) * GFLOPS_PER_CU
    denominator = 10**18 * gflops * int(hours)
    own = (numerator + denominator - 1) // denominator
    return min(int(configured_tip) + own, MAX_TIP)


def dp_request_arguments(legacy, resources, duration, price, gflops, tip, uuid, metadata3, metadata4,
                         epc_forms=False):
    """(function signature, arguments) of the node's DP request:
    DP_ADD_LEGACY with the uint8 `price` on a legacy contract; on a 2.0 one
    the V2 add with `gflops` (its bits 0 to 15 the advertised record's
    GFLOPS, 0 without one, which the contract stores as 100) and `tip`,
    DP_ADD_V2_EPC on a PoX that takes the EPC forms (`epc_forms`,
    pox20.takes_epc_forms) and DP_ADD_V2 on any other.
    `resources` is (cpu, memory, storage, bandwidth), `uuid` the node's
    metadata1 and DP_REQUEST_PROTOCOL its metadata2. Raises ValueError when
    a metadata string is above DP_METADATA_MAX_BYTES, or when `gflops` does
    not fit the add's width."""
    cpu, memory, storage, bandwidth = resources
    for index, value in ((1, uuid), (2, DP_REQUEST_PROTOCOL), (3, metadata3), (4, metadata4)):
        size = len(str(value).encode('utf-8'))
        if size > DP_METADATA_MAX_BYTES:
            raise ValueError(f"the DP request's metadata{index} is {size} bytes, above {DP_METADATA_MAX_BYTES}")
    if legacy:
        return DP_ADD_LEGACY, [cpu, memory, storage, bandwidth, duration, price, uuid, DP_REQUEST_PROTOCOL,
                               metadata3, metadata4]
    width = 40 if epc_forms else 32
    if not 0 <= int(gflops) < 2**width:
        raise ValueError(f"the DP request's gflops argument {gflops} does not fit uint{width}")
    return DP_ADD_V2_EPC if epc_forms else DP_ADD_V2, [cpu, memory, storage, bandwidth, duration, int(gflops),
                                                       int(tip), uuid, DP_REQUEST_PROTOCOL, metadata3, metadata4]


def metadata_key(metadata, key):
    """The value of `key` among the ;-separated key=value pairs of a DP
    request's metadata3 / metadata4, None when absent."""
    for part in (metadata or '').split(';'):
        name, separator, value = part.partition('=')
        if separator and name == key:
            return value
    return None


def record_key(record):
    """What identifies a capability record on the chain: its cusig value, the
    DER signature hex lower-cased without 0x; None for no record."""
    if record is None:
        return None
    hex_value = record['sig_der_hex']
    if hex_value.lower().startswith('0x'):
        hex_value = hex_value[2:]
    return hex_value.lower()


def refresh_due(expires_at, now):
    """Whether a DP request expiring at `expires_at` is refreshed now: within
    DP_REFRESH_MARGIN_SECONDS of its expiry, or past it."""
    return expires_at - now <= DP_REFRESH_MARGIN_SECONDS


def has_standing_dp_request(dp_request_id):
    """Whether the agent holds a standing DP request: its chain id is stored,
    None before one is adopted. Request ids count from 0, so the first
    request on a storage is a standing request too."""
    return dp_request_id is not None


def read_cursor(path, name):
    """The value recorded under `name` in the JSON object of `path` (a
    network's broker_cursor.json), None when the file, its object or the
    name is absent or the file is unreadable."""
    try:
        with open(path) as f:
            cursors = json.load(f)
    except (OSError, ValueError):
        return None
    return cursors.get(name) if isinstance(cursors, dict) else None


def write_cursor(path, name, value):
    """Records `value` (JSON) under `name` in the JSON object of `path`, the
    other names kept; the file is replaced whole through a temporary file."""
    try:
        with open(path) as f:
            cursors = json.load(f)
    except (OSError, ValueError):
        cursors = {}
    if not isinstance(cursors, dict):
        cursors = {}
    cursors[name] = value
    temporary = f"{path}.tmp"
    with open(temporary, 'w') as f:
        json.dump(cursors, f)
    os.replace(temporary, path)


# The enclave images of the networks on PoX 2.0 are signed with 64 TCS
# (scone-signer --tcs=64) and ship /etc/sgx-musl.conf with four queues, the
# floor SCONE accepts.
SCONE_QUEUES_MIN = 4
SCONE_QUEUES_MAX = 64
# An enclave image signed without --tcs takes at most eight queues; the
# trustedzones of the networks on a legacy PoX are such images.
SCONE_QUEUES_LEGACY_MAX = 8


def scone_queues(cpus, legacy=False):
    """The SCONE queue count (enclave threads) of the trustedzone and the
    securelock on a node with `cpus` CPUs: twice the CPUs, at least
    SCONE_QUEUES_MIN and at most SCONE_QUEUES_LEGACY_MAX on a network whose
    PoX is legacy (`legacy`), SCONE_QUEUES_MAX on one whose PoX is 2.0. The
    compose the agent writes gives it as SCONE_QUEUES to each enclave whose
    compose names SCONE_QUEUES (compose_form.compose_file_text); inside the
    enclave the SCONE runtime
    reports that count as the CPUs, so the trustedzone's benchmark runs the
    same count of workers (benchmark.json workersPerCpu 1, workersMax 64)."""
    return max(SCONE_QUEUES_MIN, min(SCONE_QUEUES_LEGACY_MAX if legacy else SCONE_QUEUES_MAX, 2 * int(cpus)))


# The variables of the process's environment a docker-compose run on an
# enclave compose is given (enclave_compose_env), each when it is set: those
# docker-compose and the docker CLI it is built on read to find the daemon and
# their own files.
#   PATH               the agent's subprocess finds docker-compose on it (a
#                      program is looked up on the PATH of the environment it
#                      runs with), and docker-compose finds on it the docker
#                      CLI plugins and the registry credential helpers
#                      (docker-credential-<name>) it runs;
#   HOME               the docker CLI's configuration (config.json: registry
#                      credentials and their helpers, contexts, CLI plugins)
#                      is $HOME/.docker unless DOCKER_CONFIG names another;
#   DOCKER_CONFIG      the directory of that configuration;
#   DOCKER_HOST        the daemon's address, when it is not the default socket;
#   DOCKER_CONTEXT     the CLI context that names the daemon;
#   DOCKER_TLS_VERIFY  whether the daemon at DOCKER_HOST is reached over TLS;
#   DOCKER_CERT_PATH   the directory of the certificates of that TLS.
ENCLAVE_COMPOSE_ENVIRONMENT = ('PATH', 'HOME', 'DOCKER_CONFIG', 'DOCKER_HOST', 'DOCKER_CONTEXT',
                               'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH')
# The forms of COMPOSE_API_VERSION a docker-compose run on an enclave compose
# is given where the process's environment sets it (compose_api_version):
# `auto`, or a version number of 1 to 3 digits, a dot and 1 to 3 digits. On
# an engine whose least API is above 1.25, Compose v1 1.25.5's `up -d
# --no-build` exits 1 ("client version 1.25 is too old. Minimum supported
# API version is 1.40" on docker 29.9.2) and exits 0 with
# COMPOSE_API_VERSION=auto.
COMPOSE_API_VERSION_FORM = re.compile(r'auto|[0-9]{1,3}\.[0-9]{1,3}')


def compose_api_version():
    """The value of COMPOSE_API_VERSION the process's environment sets where
    it is of COMPOSE_API_VERSION_FORM; None where the variable is not set or
    is of another form."""
    value = os.environ.get('COMPOSE_API_VERSION')
    return value if value is not None and COMPOSE_API_VERSION_FORM.fullmatch(value) else None


def enclave_compose_env():
    """The environment of a docker-compose run on an enclave compose (an
    order's or an integration test's): the variables of
    ENCLAVE_COMPOSE_ENVIRONMENT the process's environment sets, and
    COMPOSE_API_VERSION where it sets it in one of its forms
    (compose_api_version). os.environ is left as it is."""
    env = {name: os.environ[name] for name in ENCLAVE_COMPOSE_ENVIRONMENT if name in os.environ}
    version = compose_api_version()
    if version is not None:
        env['COMPOSE_API_VERSION'] = version
    return env


def resume_admits(terms, now):
    """What the resume does with an AVAILABLE DP request of a 2.0 contract:
    'cancel' one without terms (added through a legacy call), 'refresh' one
    whose refresh is due, 'resume' any other."""
    if not terms.recorded:
        return 'cancel'
    if refresh_due(terms.expires_at, now):
        return 'refresh'
    return 'resume'


def dp_request_disposition(terms, now, request_record_key, advertised_record_key, accepts_reserved=None):
    """What the idle tick does with the standing DP request: 'readd' (cancel
    and send a new one) when it has no terms, carries another capability
    record than the advertised one (record_key of each), or, with
    `accepts_reserved` given, records the other flag; 'refresh' when its
    refresh is due; 'keep' otherwise."""
    if not terms.recorded:
        return 'readd'
    if request_record_key != advertised_record_key:
        return 'readd'
    if accepts_reserved is not None and terms.accepts_reserved != bool(accepts_reserved):
        return 'readd'
    if refresh_due(terms.expires_at, now):
        return 'refresh'
    return 'keep'


def bounded_cancel(available, simulate, send, wait, attempts=CANCEL_ATTEMPTS):
    """Drives the cancel of a DP request. `available()` reads whether it is
    AVAILABLE: one that is not answers 'not-available' at once, since the
    contract refuses its cancel for good. Otherwise at most `attempts`
    attempts, each `simulate()` then, when that passes, `send()`, whose True
    (a status-1 receipt) answers 'cancelled'; an attempt that does not land
    re-reads the status (not AVAILABLE: 'not-available') and `wait()`s a
    block before the next. After the last attempt 'abandoned'."""
    if not available():
        return 'not-available'
    for attempt in range(1, attempts + 1):
        if simulate() and send():
            return 'cancelled'
        if not available():
            return 'not-available'
        if attempt < attempts:
            wait()
    return 'abandoned'


def admits_do_request(do_v2, legacy_price_tokens, price_per_cu_hour_wei, tip, gflops, fee_percents, publisher_fees):
    """Why this node's 2.0 offer does not take DO request `do_v2`
    (models.DORequestV2), a Refusal, or None when it does. A reserved request
    (a reserved price recorded) is left to the broker, which places on the
    offer. A recorded spot request takes the bid, the pricing's price plus
    the node's tip, at most its maxPricePerCuHourWei and the node's `gflops`
    at most its ceiling, maxGflops mod 65,536 (0: any; the GFLOPS it requires
    is in bits 16 to 31, which the PoX's placement does not test:
    Ethernity20.sol _checkPlacement). A legacy request (no terms) takes the bid
    with the fees: bid x (100 + network + validator + trustedzone +
    securelock percents) at most 100 x its uint8 price (`legacy_price_tokens`)
    in token wei. `fee_percents` is (NETWORK_FEE_PERCENT,
    VALIDATOR_FEE_PERCENT), `publisher_fees` the request's (trustedZoneFee,
    secureLockFee)."""
    if do_v2.reserved_price != 0:
        return Refusal('reserved', 'reserved request, placed by the broker')
    bid = int(price_per_cu_hour_wei) + int(tip)
    if do_v2.max_price != 0:
        if bid > do_v2.max_price:
            return Refusal('price', f"bid {bid} wei per CU-hour above the request's maximum {do_v2.max_price}")
        ceiling = do_v2.max_gflops % 65536
        if ceiling != 0 and int(gflops) > ceiling:
            return Refusal('gflops', f"gflops {gflops} above the request's ceiling {ceiling}")
        return None
    network_fee, validator_fee = fee_percents
    trustedzone_fee, securelock_fee = publisher_fees
    max_price_wei = int(legacy_price_tokens) * 10**18
    percents = 100 + int(network_fee) + int(validator_fee) + int(trustedzone_fee) + int(securelock_fee)
    if bid * percents > max_price_wei * 100:
        return Refusal('legacy-price', f"bid {bid} wei per CU-hour with {percents - 100}% fees above the legacy "
                                       f"request's price {max_price_wei} wei")
    return None


def do_request_verdict(legacy_price_tokens, node_price_tokens, quote_price_wei=None, do_v2=None, tip=0, gflops=0,
                       fee_percents=(0, 0), publisher_fees=(0, 0)):
    """Why the pre-filter skips a DO request whose resources fit, a Refusal,
    or None when the request goes on to the placement. Without a quote
    (`quote_price_wei` None: a legacy contract, or a 2.0 one without a
    reader) the legacy compare runs: the request's uint8 price
    (`legacy_price_tokens`) at least this node's (`node_price_tokens`); a V2
    request priced below one token reads 0 there and is skipped, as every
    agent before 3.8.0 skips it. With the pass's quote, admits_do_request
    judges the request's recorded terms (`do_v2`) against the quote's price
    plus this node's `tip` and its `gflops`."""
    if quote_price_wei is None:
        if int(legacy_price_tokens) < int(node_price_tokens):
            return Refusal('legacy', f"price {legacy_price_tokens} below this node's {node_price_tokens}")
        return None
    return admits_do_request(do_v2, legacy_price_tokens, quote_price_wei, tip, gflops, fee_percents, publisher_fees)


def refusal_cached(refusal):
    """Whether the pre-filter caches `refusal` against the DO request
    (CACHED_REFUSALS), so the request is not judged again."""
    return refusal.kind in CACHED_REFUSALS


def do_request_compare(has_reader, terms):
    """How an idle pass judges the DO requests: 'terms' on a handle with a
    reader whose standing request's terms were read (admits_do_request
    against the pass's quote), 'skip' on one whose terms were not read (the
    pass judges no request), 'legacy' without a reader (the uint8 price
    compare)."""
    if not has_reader:
        return 'legacy'
    return 'terms' if terms is not None else 'skip'


# The contract's placement refusals that fault this node's own DP request, not
# the DO request: the first two are mended by the idle tick's terms read (a
# refresh or a new request), the last two name a request the offer cannot
# serve.
PLACEMENT_REFUSALS_TERMS = ('dp request has no terms', 'dp request expired')
PLACEMENT_REFUSALS_OFFER = ('offer does not accept reserved orders', 'node above maxGflops')


def placement_refusal_disposition(reason):
    """'terms' or 'offer' for a placement refusal naming this node's own DP
    request (never cached against the DO request), 'cache' for any other."""
    text = (reason or '').strip().lower()
    if any(text.startswith(refusal.lower()) for refusal in PLACEMENT_REFUSALS_TERMS):
        return 'terms'
    if any(text.startswith(refusal.lower()) for refusal in PLACEMENT_REFUSALS_OFFER):
        return 'offer'
    return 'cache'


def settlement_line(order_id, raw):
    """The log line of a recorded 2.0 order's settlementOf answer (hoursBilled,
    workWei, feesWei, chainPaidWei, refundWei, outcome); None when the order
    is not recorded (every field zero)."""
    settlement = Settlement(*(int(value) for value in raw))
    if not any(settlement):
        return None
    return (f"Order {order_id} settlement: {settlement.hours_billed} hours billed, work {settlement.work_wei} wei, "
            f"fees {settlement.fees_wei} wei, chain paid {settlement.chain_paid_wei} wei, "
            f"refund {settlement.refund_wei} wei, outcome {settlement.outcome}")


def settlement_reward_wei(raw):
    """The node's payout of a recorded 2.0 order from its settlementOf answer:
    the work plus the chain gas repaid, what validate transfers to the node's
    payout address; None when the order is not recorded (every field zero)."""
    settlement = Settlement(*(int(value) for value in raw))
    if not any(settlement):
        return None
    return settlement.work_wei + settlement.chain_paid_wei


# An order's window ends ORDER_GRACE_SECONDS after the duration its DO request
# paid for, counted from the block that placed the order, whatever restarts
# the agent in between.
ORDER_GRACE_SECONDS = 120


def remaining_order_seconds(placed_at, duration_hours, now=None):
    """Seconds left of an order placed at `placed_at` (a block timestamp) for
    `duration_hours`, the grace included; negative once the window is over."""
    now = time.time() if now is None else now
    return placed_at + duration_hours * 3600 + ORDER_GRACE_SECONDS - now


def order_placement_path(orders_dir, order_id):
    return os.path.join(orders_dir, str(order_id), 'placed_at')


def record_order_placement(orders_dir, order_id, placed_at):
    """Keep the timestamp of the block that placed `order_id`, for a run of
    the order resumed after a restart to size its waits from."""
    os.makedirs(os.path.join(orders_dir, str(order_id)), exist_ok=True)
    with open(order_placement_path(orders_dir, order_id), 'w') as f:
        f.write(str(int(placed_at)))


def order_placed_at(orders_dir, order_id):
    """The recorded placement timestamp of `order_id`, or None when none is
    recorded."""
    try:
        with open(order_placement_path(orders_dir, order_id)) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def order_window(placed_at, duration_hours, now):
    """(order_end, order_deadline) of an order placed at `placed_at` (the
    PoX's orderPlacedAt on 2.0, else the agent's placement record; 0 or None
    for unknown) for `duration_hours`: order_end the placement plus the
    duration and the deadline ORDER_GRACE_SECONDS later; without a placement,
    order_end is None and the deadline the duration and grace from `now`.
    The gas waits are bounded by order_end, the enclave waits and the result
    send by the deadline."""
    if placed_at:
        order_end = int(placed_at) + duration_hours * 3600
        return order_end, order_end + ORDER_GRACE_SECONDS
    return None, now + duration_hours * 3600 + ORDER_GRACE_SECONDS


def order_relay_ledger_path(orders_dir, order_id):
    """Where an order's gas ledger (gas_ledger.OrderGasLedger) persists."""
    return os.path.join(orders_dir, str(order_id), 'relay.json')


# The DP-request rows the agent relays for an order's enclaves: the task
# wallet attestation (session.wallet.proof) as 'etny-sw' on every order, the
# session's output proofs as 'etny-so' on sessions only; and the DO-request
# rows of a session's inputs, 'etny-si', which it delivers and replays.
SESSION_WALLET_KEY = 'etny-sw'
SESSION_OUTPUT_KEY = 'etny-so'
SESSION_INPUT_KEY = 'etny-si'


def ledger_rebuild(contents):
    """The ESR ledger JSON the securelock writes to esr.authorizations.json
    from the staged authorization records `contents` (each one record's
    JSON text, in staging order): the compact JSON array of them."""
    return '[' + ','.join(contents) + ']'


# The result string's versions and the fields the agent reads: the task
# code (1), the ESR root (4) and ledger CID (6), and on v5 the relayed commit
# count (12) and their gas (14), which _addResultToOrderV2 takes.
RESULT_V5_FIELDS = 15
# A v6 result carries fields 15 landedAt, 16 ranUntil and 17 slClass after
# the fifteen of v5, each a plain unsigned decimal (D175, D182).
RESULT_V6_FIELDS = 18
RESULT_FIELD_DECIMAL = re.compile(r'0|[1-9][0-9]*', re.ASCII)
ESR_COMMITS_PREFIX = 'etny-esr-commits='
ESR_GAS_PREFIX = 'etny-esr-gas='
ESR_COMMITS_MAX = 65535
ESR_GAS_MAX_DIGITS = 78
ResultFields = namedtuple('ResultFields', 'version task_code esr_root ledger_cid esr_commits esr_gas_wei')


def _strict_decimal(text, prefix, max_digits, max_value=None):
    if not text.startswith(prefix):
        raise ValueError(f"field does not start with {prefix}")
    digits = text[len(prefix):]
    if not digits.isdigit() or not digits.isascii() or len(digits) > max_digits:
        raise ValueError(f"{prefix} does not carry a decimal of at most {max_digits} digits")
    value = int(digits)
    if max_value is not None and value > max_value:
        raise ValueError(f"{prefix} is above {max_value}")
    return value


def result_end_fields(result_string):
    """(landedAt, ranUntil, slClass) of a result string carrying the three
    fields after the fifteen of v5 (pox-smart-contract-litvm spec/matching.md
    section 17; spec/matching/result-fields.json): fields 15, 16 and 17, each
    "0" or a digit 1 to 9 followed by digits, at most 2^64 - 1 and the class
    0 (custom) or 1 (default); None for a string of fewer than eighteen
    fields or one of the three not in that form. Field 0 is not read, and
    nothing after the eighteenth colon."""
    parts = str(result_string or '').split(':')
    if len(parts) < RESULT_V6_FIELDS:
        return None
    values = []
    for text, bound in zip(parts[15:18], (2**64 - 1, 2**64 - 1, 1)):
        if not RESULT_FIELD_DECIMAL.fullmatch(text) or int(text) > bound:
            return None
        values.append(int(text))
    return tuple(values)


def result_fields(result_string):
    """The fields of the trustedzone's result string (spec/result-v5.json):
    a v5 string of fifteen fields, and a v6 string of eighteen or more
    (result_end_fields), yields its esrCommits (etny-esr-commits=, a decimal
    at most 65535) and esrGas (etny-esr-gas=, a decimal of at most 78 digits)
    parsed strictly; a v3 or v4 string yields 0 and 0 for them. Raises
    ValueError for any other string."""
    parts = str(result_string or '').strip().split(':')
    version = parts[0]
    if version == 'v6':
        if len(parts) < RESULT_V6_FIELDS:
            raise ValueError(f"a v6 result has at least {RESULT_V6_FIELDS} fields, not {len(parts)}")
        return ResultFields('v6', parts[1], parts[4], parts[6],
                            _strict_decimal(parts[12], ESR_COMMITS_PREFIX, len(str(ESR_COMMITS_MAX)), ESR_COMMITS_MAX),
                            _strict_decimal(parts[14], ESR_GAS_PREFIX, ESR_GAS_MAX_DIGITS))
    if version == 'v5':
        if len(parts) != RESULT_V5_FIELDS:
            raise ValueError(f"a v5 result has {RESULT_V5_FIELDS} fields, not {len(parts)}")
        return ResultFields('v5', parts[1], parts[4], parts[6],
                            _strict_decimal(parts[12], ESR_COMMITS_PREFIX, len(str(ESR_COMMITS_MAX)), ESR_COMMITS_MAX),
                            _strict_decimal(parts[14], ESR_GAS_PREFIX, ESR_GAS_MAX_DIGITS))
    if version in ('v3', 'v4') and len(parts) >= 2:
        return ResultFields(version, parts[1], parts[4] if len(parts) > 4 else '',
                            parts[6] if len(parts) > 6 else '', 0, 0)
    raise ValueError(f"not a v3, v4 or v5 result string: {str(result_string)[:32]!r}")


# The most bytes the agent reads of each object below that an order's or an
# integration test's enclaves write into its bucket
# (SwiftStreamService.read_object). Each bound is at least the widest object
# the trustedzones of etny-pynithy and etny-nodenithy and the securelocks of
# the two SDKs make. The widths
# counted: an order id or any other uint256 78 digits, a block number or
# another u64 20, an address 42 characters, a CIDv1 of a sha2-256 digest in
# base32 59, an Ethereum signature 0x and 130 hex digits, a DER signature of
# ECDSA secp384r1 at most 104 bytes, 208 hex digits.
#
# esr.commit.*.json and session.commit.*.json, one authorization record: the
# compact JSON of its nine fields (ecld_state.py _sign_commit and
# _records_json; ecld_state.js _sendCommit, JSON.stringify), at most 698 bytes
# with each of its three numbers at 78 digits (gas_ledger.authorization_number
# takes no more).
AUTHORIZATION_OBJECT_MAX_BYTES = 1024
# esr.authorizations.json: the compact JSON array of the order's records, at
# most MAX_COMMITS_PER_TASK (256, ecld_state.py and ecld_state.js;
# ESR_LEDGER_CAP) of them (ecld_state.py _write_ledger,
# ecld_state.js writeAuthorizations), at most 178,945 bytes.
ESR_LEDGER_OBJECT_MAX_BYTES = 1 + ESR_LEDGER_CAP * (AUTHORIZATION_OBJECT_MAX_BYTES + 1)
# state.<key>.cid: the CID the securelock computes of state.<key>.enc
# (unixfs_cid / unixfsCid, a CIDv1 in base32 of 59 characters; ecld_state.py
# _publish, ecld_state.js _publish); the bound is the longest CID text the
# agent takes.
STATE_CID_OBJECT_MAX_BYTES = CID_TEXT_MAX_LENGTH
# session.wallet.proof, `v1:<order>:<wallet>:<DER hex>`
# (trustedzone.py.tmpl stage_wallet_attestation, etny_session.py
# _stage_wallet_attestation, etny_session.js stageWalletAttestation): at most
# 333 bytes.
SESSION_WALLET_PROOF_MAX_BYTES = 512
# session.output.<seq>.proof,
# `v1:<seq>:<order>:<ack>:<status>:<code>:<cid>:<sha256 hex>:<signature>`
# (etny_session.py _stage_output_row, etny_session.js stageOutputRow): at
# most 356 bytes, the seq and the
# ack below 256 (MAX_SESSION_MESSAGES of the trustedzones), the status at
# most `error`, the code two digits (the securelocks' task codes and the
# trustedzones' notices 50 to 54).
SESSION_OUTPUT_PROOF_MAX_BYTES = 512
# session.output.<seq>.commits, the compact JSON array of the step's commit
# names (the same functions; the trustedzones of PoX 1.0 write none): at
# most MAX_COMMITS_PER_TASK names in an
# order, each `session.commit.<n>.<key16>.<relay nonce>.json` of at most 119
# characters with n below 256 and the relay nonce 78 digits, 31,233 bytes in
# all.
SESSION_OUTPUT_COMMITS_MAX_BYTES = 32 * 1024
# context_test.etny, `Trusted zone status:success. Block number:<block>`
# (integration_record.py context_test_etny, trustedzone.py.tmpl,
# trustedzone.js.tmpl): at most 62 bytes.
CONTEXT_TEST_OBJECT_MAX_BYTES = 128
# capability.etny, the record line, its DER hex and the platform line, each
# ended by LF (capability_record.py line and capability_etny with
# integration_record.py platform_line, capability_record.js line,
# platformLine and capabilityEtny; the trustedzones of PoX 1.0 write none):
# at most 1,023 bytes with the chain id 78 digits, the
# gflops, cuv, workers, t0, t1, cores and MHz 20 each, the heap 14 characters
# (the trustedzones write 256M) and the cpu model 63 (the kernel's x86 model
# name of at most 63 characters).
CAPABILITY_OBJECT_MAX_BYTES = 4096
# capability.time.etny, two validator time answers as the validators wrote
# them, each ended by LF (capability_record.py capability_time_etny,
# capability_record.js capabilityTimeEtny): a validator's answer is at most
# 382 bytes (a JSON object of six keys, t and block 64-bit unsigned
# integers), 766 bytes the two.
CAPABILITY_TIME_OBJECT_MAX_BYTES = 1024


# An order's transaction.txt, read by the strict rule of result_transaction:
# the transaction of a stored result `v3:0x<hex>:<cid>` is at most 4096
# bytes, a chosen value.
RESULT_TRANSACTION_MAX_BYTES = 4096
# The most bytes of transaction.txt the agent reads: the transaction's bytes
# as hex, with 0x.
TRANSACTION_TEXT_MAX_BYTES = 2 + 2 * RESULT_TRANSACTION_MAX_BYTES
# The digits of the two texts the released trustedzones write into
# transaction.txt, with no line end and nothing around them: lower-case hex
# with 0x (etny-pynithy master trustedzone.py.tmpl, `b'0x' + hexlify(raw)`;
# etny-nodenithy main and tag pox-1.0-mainnet trustedzone.js.tmpl, ethers'
# signTransaction) and lower-case hex alone (etny-pynithy tag
# pox-1.0-mainnet, `hexlify(raw)`).
TRANSACTION_DIGITS = re.compile(rb'[0-9a-f]*')
# The selector of _addResultToOrder(uint256,string), the call the
# trustedzones sign an order's result with.
ADD_RESULT_SELECTOR = bytes.fromhex('14e9f384')
# The order of secp256k1 and its half, the highest s the agent takes.
SECP256K1_ORDER = 0xfffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141
SECP256K1_HALF_ORDER = SECP256K1_ORDER // 2
# What refuses a transaction.txt, by the first rule it fails, in the order
# result_transaction applies them; each text follows "its transaction.txt"
# and holds no ':'.
RESULT_TRANSACTION_REFUSALS = {
    'text': "is not the lower-case hex of a transaction, with or without 0x and with nothing around it",
    'length': f"holds a transaction of more than {RESULT_TRANSACTION_MAX_BYTES} bytes",
    'rlp': "is not one canonical RLP list of nine items",
    'width': "holds a to, v, r or s out of its width",
    's': "holds an s above half the order of secp256k1",
    'calldata': "does not call _addResultToOrder in the strict form of its calldata",
    'v': "holds a v that is neither 27, 28 nor of EIP-155",
    'signature': "holds a signature that recovers no signer",
    'order': "names another order",
    'to': "is not addressed to this network's PoX",
    'chain': "is signed for another chain than this network's",
}
# A transaction.txt result_transaction takes: `text` the transaction as 0x
# and lower-case hex, `chain_id` 0
# for a signature of v 27 or 28, `result` the string of its calldata.
ResultTransaction = namedtuple('ResultTransaction', 'text order_id to chain_id result')


def _rlp_item(raw, at):
    """(payload's start, payload's length, is a list) of the RLP item at
    `at` of `raw`, read strictly: a length in long
    form is of at least 56 and has no leading zero byte, and an item whose
    stated length passes the end of `raw` is refused. Raises ValueError."""
    if at >= len(raw):
        raise ValueError("truncated RLP")
    first = raw[at]
    if first < 0x80:
        start, length, listed = at, 1, False
    elif first <= 0xb7 or 0xc0 <= first <= 0xf7:
        start, length, listed = at + 1, first - (0x80 if first <= 0xb7 else 0xc0), first >= 0xc0
    else:
        size = first - (0xb7 if first <= 0xbf else 0xf7)
        header = raw[at + 1:at + 1 + size]
        if len(header) < size:
            raise ValueError("truncated RLP length")
        length = int.from_bytes(header, 'big')
        if length < 56 or header[0] == 0:
            raise ValueError("an RLP length not in its shortest form")
        start, listed = at + 1 + size, first >= 0xc0
    if length > len(raw) - start:
        raise ValueError("an RLP item's stated length passes the end of its bytes")
    return start, length, listed


def _canonical_items(raw):
    """The nine items of `raw`: one RLP list that is all of the bytes, of nine items none of which is a
    list, no single byte below 0x80 written as a one-byte string. Raises
    ValueError."""
    def canonical(at):
        start, length, listed = _rlp_item(raw, at)
        if not listed and start == at + 1 and length == 1 and raw[start] < 0x80:
            raise ValueError("a single byte below 0x80 written as a one-byte string")
        return start, length, listed

    start, length, listed = canonical(0)
    if not listed or start + length != len(raw):
        raise ValueError("not one RLP list that is all of the bytes")
    items, at = [], start
    while at < len(raw):
        item_start, item_length, item_listed = canonical(at)
        if item_listed or len(items) == 9:
            raise ValueError("a list inside, or more than nine items")
        items.append(raw[item_start:item_start + item_length])
        at = item_start + item_length
    if len(items) != 9:
        raise ValueError("not nine items")
    return items


def _result_call(data):
    """(order id, result string) of the calldata `data` where it is
    _addResultToOrder in its strict form: the selector,
    the order id, the offset 0x40, the length and the string's bytes, valid
    UTF-8, padded with zero bytes to a whole word and nothing after them;
    None otherwise."""
    if len(data) < 100 or data[:4] != ADD_RESULT_SELECTOR or data[36:68] != (0x40).to_bytes(32, 'big'):
        return None
    size = int.from_bytes(data[68:100], 'big')
    if size > len(data) or len(data) != 100 + -(-size // 32) * 32 or any(data[100 + size:]):
        return None
    try:
        return int.from_bytes(data[4:36], 'big'), data[100:100 + size].decode('utf-8')
    except UnicodeDecodeError:
        return None


def result_transaction(text, order_id, pox_address, chain_id):
    """(ResultTransaction, None) where the bytes `text` of an order's
    transaction.txt are taken for order `order_id`: one of the two texts of
    TRANSACTION_DIGITS, of at
    most RESULT_TRANSACTION_MAX_BYTES bytes of transaction; one canonical
    RLP list of nine items that are no lists; `to` empty or of 20 bytes, v
    of at most 8 bytes, r and s of at most 32; s at most half the order of
    secp256k1; the calldata _addResultToOrder in its strict form (_result_call);
    v 27 or 28 (chain id 0) or of EIP-155 (35 and more); r and s at least 1
    and below the order, and a signer recovered from them over the
    transaction's signing hash; the calldata's order id `order_id`; `to` the address
    `pox_address`, compared without case; the chain id 0 or `chain_id`. (None,
    rule) otherwise, `rule` the first key of RESULT_TRANSACTION_REFUSALS the
    bytes fail. Prints nothing."""
    import rlp
    from eth_keys import keys
    from eth_utils import keccak

    digits = text[2:] if text.startswith(b'0x') else text
    if not digits or len(digits) % 2:
        return None, 'text'
    if len(digits) // 2 > RESULT_TRANSACTION_MAX_BYTES:
        return None, 'length'
    if not TRANSACTION_DIGITS.fullmatch(digits):
        return None, 'text'
    raw = bytes.fromhex(digits.decode('ascii'))
    try:
        items = _canonical_items(raw)
    except ValueError:
        return None, 'rlp'
    nonce, gas_price, gas, to, value, data, v, r, s = items
    if len(to) not in (0, 20) or len(v) > 8 or len(r) > 32 or len(s) > 32:
        return None, 'width'
    r, s, v = int.from_bytes(r, 'big'), int.from_bytes(s, 'big'), int.from_bytes(v, 'big')
    if s > SECP256K1_HALF_ORDER:
        return None, 's'
    call = _result_call(data)
    if call is None:
        return None, 'calldata'
    if v >= 35:
        signed_chain, recovery = (v - 35) // 2, (v - 35) % 2
    elif v in (27, 28):
        signed_chain, recovery = 0, v - 27
    else:
        return None, 'v'
    if not (0 < r < SECP256K1_ORDER and 0 < s):
        return None, 'signature'
    unsigned = [nonce, gas_price, gas, to, value, data] + ([signed_chain, 0, 0] if v >= 35 else [])
    try:
        keys.Signature(vrs=(recovery, r, s)).recover_public_key_from_msg_hash(keccak(rlp.encode(unsigned)))
    except Exception:
        return None, 'signature'
    named, result = call
    if named != int(order_id):
        return None, 'order'
    if len(to) != 20 or '0x' + to.hex() != str(pox_address).lower():
        return None, 'to'
    if signed_chain not in (0, int(chain_id)):
        return None, 'chain'
    return ResultTransaction('0x' + digits.decode('ascii'), named, '0x' + to.hex(), signed_chain, result), None


def result_send_decision(now, order_end, deadline, gas_wait, in_window, ceiling_exceeded):
    """What the result send does before a build: 'wait' while the order's
    gas wait holds before its end (`order_end`, None for unknown) and, at
    the live price, while the chain's base fee is above the operator's
    ceiling until RESULT_SEND_GRACE_SECONDS past the deadline, 'abandon'
    past that, 'send' otherwise; inside the own handover window always
    'send'."""
    if in_window:
        return 'send'
    if gas_wait and (order_end is None or now < order_end):
        return 'wait'
    if ceiling_exceeded:
        return 'wait' if now < deadline + RESULT_SEND_GRACE_SECONDS else 'abandon'
    return 'send'


def pending_approval_path(orders_dir, order_id):
    return os.path.join(orders_dir, str(order_id), 'awaiting_approval')


def record_pending_approval(orders_dir, order_id, dp_req, do_req):
    """Keep that `order_id`, this node's order with its DP request `dp_req` on
    DO request `do_req`, was not approved within the approval window, so the
    node takes it up once the approval lands."""
    os.makedirs(os.path.join(orders_dir, str(order_id)), exist_ok=True)
    with open(pending_approval_path(orders_dir, order_id), 'w') as f:
        json.dump({'dp_req': int(dp_req), 'do_req': int(do_req)}, f)


def pending_approvals(orders_dir):
    """{order id: {'dp_req', 'do_req'}} of the orders recorded as awaiting
    approval, the oldest order first; a record that cannot be read is left
    out."""
    pending = {}
    try:
        names = os.listdir(orders_dir)
    except OSError:
        return pending
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(pending_approval_path(orders_dir, name)) as f:
                record = json.load(f)
            pending[int(name)] = {'dp_req': int(record['dp_req']), 'do_req': int(record['do_req'])}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return dict(sorted(pending.items()))


def forget_pending_approval(orders_dir, order_id):
    """Drop `order_id`'s awaiting-approval record; nothing when there is none."""
    try:
        os.remove(pending_approval_path(orders_dir, order_id))
    except OSError:
        pass


# The row a node adds to its DP request (_addMetadataToDPRequest) when it
# starts running an order: key ORDER_STARTED_KEY, value 'v1:<order>:<block>'.
# A client reads it to know within blocks that its order is being worked on.
# A DP request whose metadata4 carries DP_STARTED_ROW_CAPABILITY is from an
# agent that adds the row.
ORDER_STARTED_KEY = 'etny-st'
ORDER_STARTED_ROW_VERSION = 'v1'
DP_STARTED_ROW_CAPABILITY = 'startrow=v1'


def order_started_row(order_id, block_number):
    return f"{ORDER_STARTED_ROW_VERSION}:{int(order_id)}:{int(block_number)}"


def holds_within(check, window_seconds, interval, sleep=time.sleep, now=time.monotonic,
                 min_blocks=0, block=None, max_seconds=None):
    """Whether `check()` returns True within the window, asked every `interval`
    seconds and once more when the window ends. The window ends once
    `window_seconds` have passed and `block()` has advanced by `min_blocks`
    (when given), and at `max_seconds` at the latest. An exception from `check`
    or `block` counts as False / no progress."""
    start = now()
    deadline = start + window_seconds
    cap = start + max_seconds if max_seconds is not None else None

    def height():
        try:
            return block()
        except Exception:
            return None

    start_block = height() if block is not None else None
    while True:
        try:
            if check():
                return True
        except Exception:
            pass
        t = now()
        if cap is not None and t >= cap:
            return False
        if t >= deadline:
            if start_block is None or min_blocks <= 0:
                return False
            h = height()
            if h is not None and h - start_block >= min_blocks:
                return False
            sleep(interval if cap is None else max(0, min(interval, cap - t)))
            continue
        sleep(min(interval, deadline - t))


def retry(func, *func_args, attempts, delay=1, callback=None):
    for _ in range(attempts):
        try:
            if callback != None:
                callback(_)
        except Exception as e:
            print('error = ', e)
        try:
            resp = func(*func_args)
            return True, resp

        # Content the node refuses is raised at once, never tried again.
        except ArchiveRefused:
            raise
        except:
            time.sleep(delay)
    return False, None

# The most bytes of ipinfo.io's answer get_node_geo reads, and the seconds
# its request and its read take at most: 16,384 and 10, chosen values; the
# answer is one flat object of a few hundred bytes, and 10 s is the default
# of the CAS resolver's probe (config.cas_resolver_probe_timeout).
NODE_GEO_MAX_BYTES = 16384
NODE_GEO_SECONDS = 10


def get_node_geo():
    """The location ipinfo.io names for the node's address (its `loc`),
    its answer read within NODE_GEO_SECONDS and NODE_GEO_MAX_BYTES and
    handed to the reader as the bytes that came, by no charset its header
    names (json_bound.load_answer); '' at every failure."""
    try:
        data = json_bound.load_answer('https://ipinfo.io/json', NODE_GEO_MAX_BYTES, NODE_GEO_SECONDS)
        location = data.get('loc')
        if (location):
            return location
        else:
            raise Exception('Location not found in JSON object')
    except Exception as e:
        print('error = ', e)
        return ''

class PinAborted(Exception):
    """A pin/add its watcher ended, with the watcher's reason."""


class DagNotRead(Exception):
    """The walk of a DAG's blocks (Storage._walk_blocks) did not read the
    DAG; str() gives the reason."""


class PinUncounted(Exception):
    """The swarm pin of a bounded get ended at an ask of its watch that gave
    no count of the bytes Kubo holds of the object
    (Storage._download_through_kubo): no refusal, since a count not read
    says nothing of the object, and no failure of the providers. The CID is
    noted on the get's FetchLimit (`uncounted`), under which no further
    swarm pin of it is made: the gateway, where one is configured, is asked
    in its place, and without one the fetch ends (Storage.download,
    download_many). str() is the reason."""


# The most bytes AddBody reads from a file at a time.
ADD_READ_BYTES = 1 << 20


class AddBody:
    """The multipart body of Kubo's `add` for `files`, [(name, path, size)],
    read from disk while it is sent: the bytes requests builds for
    files=[('file', (name, <the open file>)), ...] with the boundary
    `boundary` (urllib3.filepost.encode_multipart_formdata over
    urllib3.fields.RequestField with no content type), one file open at a
    time and in blocks of at most ADD_READ_BYTES, of which it holds two at
    most (the one being given and the next one read). Each file gives exactly
    its `size` bytes: one that ends earlier raises OSError while the body
    is read. len() is its length, which requests sends as Content-Length;
    read(n) gives its next bytes, as http.client reads a body."""

    def __init__(self, files, boundary):
        self._files = [(self._head(boundary, name), path, size) for name, path, size in files]
        self._end = f"--{boundary}--\r\n".encode('latin-1')
        self._length = sum(len(head) + size + 2 for head, _, size in self._files) + len(self._end)
        self._blocks = self._read_blocks()
        self._block = memoryview(b'')

    @staticmethod
    def _head(boundary, name):
        """The boundary line and the headers of the part of the file `name`."""
        field = RequestField(name='file', data=b'', filename=name)
        field.make_multipart(content_type=None)
        return f"--{boundary}\r\n".encode('latin-1') + field.render_headers().encode('utf-8')

    def _read_blocks(self):
        for head, path, size in self._files:
            yield head
            with open(path, 'rb') as fh:
                left = size
                while left:
                    block = fh.read(min(ADD_READ_BYTES, left))
                    if not block:
                        raise OSError(f"{path} ended before its {size} bytes were read")
                    left -= len(block)
                    yield block
            yield b'\r\n'
        yield self._end

    def __len__(self):
        return self._length

    def read(self, size=-1):
        while not self._block:
            block = next(self._blocks, None)
            if block is None:
                return b''
            self._block = memoryview(block)
        if size is None or size < 0:
            size = len(self._block)
        block, self._block = self._block[:size], self._block[size:]
        return block.tobytes()


def _end_response(resp, ended):
    """Sets `ended` (threading.Event) and shuts the socket of the streamed
    response `resp` down for reading and writing (socket.socket.shutdown,
    which takes no lock of the reader), so that a read waiting on it in
    another thread returns at once; no socket is shut where urllib3's
    response holds no connection with one. An OSError of the shutdown (a
    socket closed meanwhile) is passed over."""
    ended.set()
    sock = getattr(getattr(resp.raw, 'connection', None), 'sock', None)
    if sock is not None:
        with contextlib.suppress(OSError):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)


def _closing_reads(resp, deadline=None):
    """The body of the streamed response `resp`, raw, in reads of 1 MiB;
    a read that raises closes `resp`, and with it its connection, before
    the exception goes on.

    Where `deadline` (time.monotonic()) is given, the body is read until it
    alone: a timer ends the response at the deadline (_end_response), so
    that a read waiting on its socket returns then, whatever the read's own
    time-out and however few bytes the socket gives. The deadline is read
    before each read, and a read that raises or ends the body once the
    timer has ended the response, or past the deadline, raises
    DeadlinePassed in place of what it gave. The timer is cancelled when
    the reads end, whatever the outcome."""
    timer = None
    ended = threading.Event()
    step = "the get's body"
    if deadline is not None:
        timer = threading.Timer(max(0.0, deadline - time.monotonic()), _end_response, (resp, ended))
        timer.daemon = True
        timer.start()
    try:
        while True:
            time_left(deadline, step)
            try:
                block = resp.raw.read(1 << 20)
            except BaseException:
                resp.close()
                if ended.is_set():
                    raise DeadlinePassed(f"{step}: the deadline passed") from None
                time_left(deadline, step)
                raise
            if not block:
                if ended.is_set():
                    raise DeadlinePassed(f"{step}: the deadline passed")
                time_left(deadline, step)
                return
            yield block
    finally:
        if timer is not None:
            timer.cancel()


# How long the download of Kubo's release archive for an upgrade
# (Storage._perform_ipfs_upgrade, download_within) waits for each read, and
# for the whole archive: chosen values.
UPGRADE_READ_SECONDS = 60
UPGRADE_DOWNLOAD_SECONDS = 900


def download_within(url, path, read_seconds, total_seconds, now=time.monotonic):
    """Writes the body of `url` to the file `path`, the connection and each
    read waiting at most `read_seconds` (urllib.request.urlopen's time-out).
    The body is read with http.client's read1, which returns what one read
    of the socket gives (at most 1 MiB), and the whole bound,
    `total_seconds` by `now`'s clock, is read before each such read: the
    download ends at most `read_seconds` past the whole bound. Raises
    TimeoutError past the whole, and what urlopen or the read raises (an
    OSError, urllib.error.URLError among them); the file is removed on every
    such way out."""
    deadline = now() + total_seconds
    try:
        with urllib.request.urlopen(url, timeout=read_seconds) as response, open(path, 'wb') as out:
            while True:
                if now() > deadline:
                    raise TimeoutError(f"{url} was not downloaded within {total_seconds} s")
                block = response.read1(1 << 20)
                if not block:
                    return
                out.write(block)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(path)
        raise


def regular_members(tar, source):
    """The members of the open archive `tar` (tarfile.TarFile), read to its
    end, where every one is a regular file or a directory as tarfile's
    TarInfo.isreg and TarInfo.isdir take it; a PAX or GNU header record that
    tarfile consumes is no member. Raises ArchiveRefused for `source`, what
    was fetched, where a member is of any other type (a symbolic or a hard
    link, a character or a block device, a FIFO, any other). The unpack of
    Kubo's release archive (Storage._perform_ipfs_upgrade) writes the
    members this returns and nothing else, so nothing of a refused archive
    is written; a CID's archive is unpacked by unpack_archive."""
    members = tar.getmembers()
    for member in members:
        if not (member.isreg() or member.isdir()):
            raise ArchiveRefused(source, f"the member {member.name[:120]!r} of {source} is no regular file or "
                                         f"directory")
    return members


# The media type a Kubo gateway answers a UnixFS symbolic link with, the
# link's target path as the body.
SYMLINK_MEDIA_TYPE = 'inode/symlink'


def refuse_symlink_answer(cid, resp):
    """Raises ArchiveRefused for `cid` where the gateway's answer `resp` is
    of SYMLINK_MEDIA_TYPE: the media type of its Content-Type, any
    parameters after ';' left out, compared case-insensitively. An answer
    of any other media type, or of none, passes."""
    if resp.headers.get('Content-Type', '').split(';')[0].strip().lower() == SYMLINK_MEDIA_TYPE:
        raise ArchiveRefused(cid, f"the gateway answers {cid} as a symbolic link ({SYMLINK_MEDIA_TYPE})")


class _ResponseStream:
    """A streamed Kubo API response read as a file: read(n) and close()."""

    def __init__(self, resp):
        self._resp = resp

    def read(self, size):
        return self._resp.raw.read(size)

    def close(self):
        self._resp.close()


class Storage:
    def __init__(self, ipfs_swarm, ipfs_timeout, client_connect_url, gateway_url, cache, ipfs_version_cache, logger, target, kubo_url, kubo_version, network_name):
        self.ipfs_swarm = ipfs_swarm
        self.ipfs_timeout = ipfs_timeout
        self.target = target
        # The directories rm removes a CID's entry from, absolute: the target,
        # the network's base path node/<network>, and its parent node/, where
        # agents before the network folders kept their downloads (`../` from
        # the base path, the working directory every handle moves to).
        self.download_directories = (os.path.abspath(target), os.path.dirname(os.path.abspath(target)))
        self.client_connect_url = client_connect_url
        self.logger = logger
        self.cache = cache
        # The gateway's URL, its trailing '/' cut; None, no gateway, where
        # the URL is empty (IPFS_GATEWAY_URL= or --ipfs_gateway_url ''): no
        # fetch then asks one.
        self.gateway = gateway_url.rstrip('/') or None
        self.kubo_url = kubo_url
        self.kubo_version = kubo_version
        self.ipfs_version_cache = ipfs_version_cache
        self.network_name = network_name
        # Validators' IPFS peers taken from chain: {peer id: [multiaddrs]}.
        # Kept apart from IPFS_SWARM so a validator leaving the set is removed
        # from the peering list without touching the configured entries.
        self._chain_peers = {}
        # Blocks this instance pinned recently, re-announced to the DHT by
        # reprovide_recent: {cid: {'pinned', 'announces', 'last'}}, under
        # _recent_lock.
        self._recent_pins = {}
        self._recent_lock = threading.Lock()

        self._setup_session_and_executor()
        logger.info("Initializing ipfs connection")
        self.api_base = self._parse_multiaddr(self.client_connect_url)

        self._check_and_upgrade_ipfs_version()
        self._detect_and_handle_version_change()
        self._connect_and_configure()

    def _setup_session_and_executor(self):
        """Set up the requests session and thread executor."""
        self.session = requests.Session()
        max_workers = 10
        adapter = HTTPAdapter(pool_connections=max_workers, pool_maxsize=max_workers)
        self.session.mount("https://", adapter)
        self.executor = ThreadPoolExecutor(max_workers=max_workers)
        # DHT announces, each a full DHT walk, run one at a time on a worker
        # of their own, apart from the pin executor.
        self.announce_executor = ThreadPoolExecutor(max_workers=1)

    def _check_and_upgrade_ipfs_version(self):
        """Check IPFS version and upgrade if necessary. The wait for
        upgrade_lock, which another handle's check and upgrade hold, is
        bounded as the wait for the restart lock is
        (IPFS_RESTART_LOCK_WAIT_SECONDS): a handle that does not get it
        makes no check and logs it. Each systemctl command of the check and
        the upgrade is ended after IPFS_RESTART_COMMAND_SECONDS
        (run_systemctl)."""
        if not upgrade_lock.acquire(timeout=IPFS_RESTART_LOCK_WAIT_SECONDS):
            self.logger.warning(f"IPFS version check skipped: another handle's check or upgrade held its lock for "
                                f"more than {IPFS_RESTART_LOCK_WAIT_SECONDS} s")
            return
        try:
            self.logger.info("Checking IPFS version")
            version = self._get_ipfs_version_with_retries()
            if version is None:
                self.logger.error("Failed to get IPFS version after 10 attempts.")
                self.connected = False

            if version is None or self._is_version_outdated(version):
                self.logger.info(f"IPFS version {version or 'not read'}, {self.kubo_version} required: switching to "
                                 f"local IPFS setup...")
                self.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
                self.run_systemctl('start', 'ipfs')
                self.api_base = self._parse_multiaddr(self.client_connect_url)

            # Second check after potential service start. A version that is
            # not read is no version: no upgrade is started from it and
            # nothing of the daemon's repository is removed.
            version = self._get_ipfs_version_with_retries()
            if version is None:
                self.logger.error("Failed to get IPFS version after 10 attempts. Proceeding with limited "
                                  "functionality; no upgrade is started and nothing of the daemon's repository is "
                                  "removed.")
                self.connected = False
                return

            if self._is_version_outdated(version):
                self.logger.info(f"IPFS version {version} is less than {self.kubo_version}, upgrading kubo locally...")
                if "127.0.0.1" in self.client_connect_url:
                    self.logger.info("Setting up local IPFS with upgrade procedure")
                    try:
                        self._perform_ipfs_upgrade()
                        version = self._get_ipfs_version_with_retries()  # Re-query after upgrade
                        with global_version_lock:
                            self.ipfs_version_cache.add("GLOBAL_IPFS_VERSION", version)
                            self.ipfs_version_cache.add("UPDATED_NETWORKS", json.dumps([]))
                    except Exception as e:
                        self.logger.error(f"Failed to upgrade IPFS: {e}")
                        self.connected = False
                        return
                else:
                    self.logger.info(f"IPFS version {version} is compatible, proceeding with current configuration.")
        finally:
            upgrade_lock.release()

    def run_systemctl(self, *command):
        """`systemctl <command>` (run_subprocess_bounded), ended after
        IPFS_RESTART_COMMAND_SECONDS, which ends the systemctl process and
        not the unit's job in systemd; a command that exits non-zero, or is
        ended, is logged."""
        code, _ = run_subprocess_bounded(['systemctl', *command], IPFS_RESTART_COMMAND_SECONDS)
        if code is None:
            self.logger.warning(f"systemctl {' '.join(command)} did not end within {IPFS_RESTART_COMMAND_SECONDS} s "
                                f"and was ended; the unit's job goes on in systemd")
        elif code != 0:
            self.logger.warning(f"systemctl {' '.join(command)} exited {code}")

    def _get_ipfs_version_with_retries(self, attempts=10, delay=1):
        """The version the daemon answers (get_version), asked up to
        `attempts` times `delay` seconds apart: the first answer that is a
        text of KUBO_VERSION_TEXT, which _is_version_outdated compares. An
        answer of any other form (a version with a suffix, a number, an empty
        text) is a version not read, as no answer is, and is logged; None
        where no answer is a version."""
        for _ in range(attempts):
            version = self.get_version()
            if isinstance(version, str) and KUBO_VERSION_TEXT.fullmatch(version):
                return version
            if version is not None:
                self.logger.warning(f"The IPFS daemon answered the version {str(version)[:40]!r}, which is no version "
                                    f"of digits and dots; it is taken as not read")
            time.sleep(delay)
        return None

    def _is_version_outdated(self, version):
        """Check if the current IPFS version is outdated compared to required."""
        v_parts = [int(x) for x in version.split('.')]
        required_parts = [int(x) for x in str(self.kubo_version).split('.')]
        max_len = max(len(v_parts), len(required_parts))
        v_parts.extend([0] * (max_len - len(v_parts)))
        required_parts.extend([0] * (max_len - len(required_parts)))
        v_tuple = tuple(v_parts)
        required_tuple = tuple(required_parts)
        return v_tuple < required_tuple

    def _perform_ipfs_upgrade(self):
        """Perform the actual IPFS upgrade steps: Kubo's release archive
        (kubo_url) is downloaded first, each read of its socket waiting at
        most UPGRADE_READ_SECONDS and the whole bound UPGRADE_DOWNLOAD_SECONDS
        read before each read, so that the download ends at most
        UPGRADE_READ_SECONDS past it (download_within), and unpacked into
        a temporary directory (regular_members); only then is the daemon
        stopped, its program directory, its repository (~/.ipfs) and the
        cached Qm* entries removed, and the new program moved in and
        started. A download that fails or is ended, and an archive refused,
        raise with nothing of the daemon stopped or removed. The systemctl
        commands are ended after IPFS_RESTART_COMMAND_SECONDS
        (run_systemctl)."""
        tar_url = self.kubo_url
        tar_file = os.path.join('/tmp', os.path.basename(tar_url))
        download_within(tar_url, tar_file, UPGRADE_READ_SECONDS, UPGRADE_DOWNLOAD_SECONDS)
        # Extract the tar file to a temporary directory
        temp_extract_path = '/tmp/kubo_extract'
        shutil.rmtree(temp_extract_path, ignore_errors=True)  # Clean up any existing temp directory
        os.makedirs(temp_extract_path, exist_ok=True)
        try:
            with tarfile.open(tar_file, 'r:gz') as tar:
                tar.extractall(path=temp_extract_path, members=regular_members(tar, tar_url))
        except ArchiveRefused:
            shutil.rmtree(temp_extract_path, ignore_errors=True)
            os.remove(tar_file)
            raise

        self.run_systemctl('stop', 'ipfs')
        shutil.rmtree('/home/vagrant/etny/node/go-ipfs', ignore_errors=True)
        os.makedirs('/home/vagrant/etny/node/go-ipfs', exist_ok=True)
        shutil.rmtree(os.path.expanduser('~/.ipfs'), ignore_errors=True)

        for item in os.listdir(Path(__file__).parent):
            if item.startswith('Qm'):
                item_path = os.path.join(Path(__file__).parent, item)
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path, ignore_errors=True)
                else:
                    os.remove(item_path)
                self.logger.debug(f"Deleted legacy local cache item: {item_path}")

        # Delete all local IPFS cache files (no age check, no unpinning)
        for item in os.listdir(self.target):
            if item.startswith('Qm'):
                item_path = os.path.join(self.target, item)
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path, ignore_errors=True)
                else:
                    os.remove(item_path)
                self.logger.debug(f"Deleted local cache item: {item_path}")

        self.cache.wipe()  # Wipe for the upgrading instance
        # Move contents of the kubo directory to the target directory
        kubo_dir = os.path.join(temp_extract_path, 'kubo')
        if os.path.exists(kubo_dir):
            for item in os.listdir(kubo_dir):
                source = os.path.join(kubo_dir, item)
                destination = os.path.join('/home/vagrant/etny/node/go-ipfs', item)
                if os.path.isdir(source):
                    shutil.move(source, destination)
                else:
                    shutil.move(source, destination)
        # Clean up temporary files and directories
        shutil.rmtree(temp_extract_path, ignore_errors=True)
        os.remove(tar_file)
        self.run_systemctl('start', 'ipfs')
        time.sleep(10)  # Wait for the service to start
        self.logger.info("IPFS upgraded and started.")

    def _detect_and_handle_version_change(self):
        """Detect IPFS version changes and handle cache wipes."""
        version = self._get_ipfs_version_with_retries()
        if version is not None:
            with global_version_lock:
                self.ipfs_version_cache._reload_cache()  # Reload from disk for latest shared state
                global_version = self.ipfs_version_cache.get("GLOBAL_IPFS_VERSION")
                updated_nets_str = self.ipfs_version_cache.get("UPDATED_NETWORKS")
                updated_nets = json.loads(updated_nets_str) if updated_nets_str else []
                stored_version = self.ipfs_version_cache.get(f"IPFS_VERSION_{self.network_name}")

                self.logger.debug(f"[{self.network_name}] Version check: current={version}, global={global_version}, stored={stored_version}, in_updated_nets={self.network_name in updated_nets}")

                if global_version is None:
                    self.ipfs_version_cache.add("GLOBAL_IPFS_VERSION", version)
                    self.ipfs_version_cache.add("UPDATED_NETWORKS", json.dumps([self.network_name]))
                    self.ipfs_version_cache.add(f"IPFS_VERSION_{self.network_name}", version)
                else:
                    if version != global_version:
                        self.ipfs_version_cache.add("GLOBAL_IPFS_VERSION", version)
                        self.ipfs_version_cache.add("UPDATED_NETWORKS", json.dumps([self.network_name]))
                        self.logger.info(f"Detected IPFS version change from {global_version} to {version}, deleting local files and wiping cache for {self.network_name}")
                        for item in os.listdir(self.target):
                            if item.startswith('Qm'):
                                item_path = os.path.join(self.target, item)
                                if os.path.isdir(item_path):
                                    shutil.rmtree(item_path, ignore_errors=True)
                                else:
                                    os.remove(item_path)
                                self.logger.debug(f"Deleted local cache item: {item_path}")
                        self.cache.wipe()
                        self.ipfs_version_cache.add(f"IPFS_VERSION_{self.network_name}", version)
                    else:
                        if stored_version != version or self.network_name not in updated_nets:
                            self.logger.info(f"Detected IPFS version change from {stored_version} to {version}, deleting local files and wiping cache for {self.network_name}")
                            for item in os.listdir(self.target):
                                if item.startswith('Qm'):
                                    item_path = os.path.join(self.target, item)
                                    if os.path.isdir(item_path):
                                        shutil.rmtree(item_path, ignore_errors=True)
                                    else:
                                        os.remove(item_path)
                                    self.logger.debug(f"Deleted local cache item: {item_path}")
                            self.cache.wipe()
                            updated_nets = list(set(updated_nets + [self.network_name]))
                            self.ipfs_version_cache.add("UPDATED_NETWORKS", json.dumps(updated_nets))
                            self.ipfs_version_cache.add(f"IPFS_VERSION_{self.network_name}", version)

    def _connect_and_configure(self):
        """Connect to IPFS and apply configurations if local."""
        self.connected = self.connect()
        if not self.connected:
            self.logger.error("Failed to connect to IPFS after 10 attempts. Proceeding with limited functionality (gateway downloads only).")
        if self.connected and "127.0.0.1" in self.client_connect_url:
            try:
                self._api_call('config', params={'arg': ['Swarm.ConnMgr.LowWater', '25'], 'json': 'true'})
                self.logger.info("Successfully set Swarm.ConnMgr.LowWater to 25")
            except Exception as config_error:
                self.logger.error(f"Failed to set IPFS config: {config_error}")
            # IPFS_STORAGE_MAX is the floor for Datastore.StorageMax; the value
            # is only ever raised to it, never lowered.
            self._ensure_storage_max()

    def _parse_multiaddr(self, ma):
        # An /ip4/ address or a /dns4/ or /dns/ name (a container on a docker
        # network reaches another by its name, which outlives the address
        # docker assigns at start), then /tcp/<port>/http.
        match = re.fullmatch(r'/(?:ip4/([\d.]+)|dns4?/([A-Za-z0-9.-]+))/tcp/(\d+)/http', ma)
        if match:
            ip, name, port = match.groups()
            return f'http://{ip or name}:{port}'
        raise ValueError(f"Invalid multiaddr: {ma}")

    def get_version(self):
        try:
            resp = self.session.post(f"{self.api_base}/api/v0/version", timeout=10)
            resp.raise_for_status()
            return resp.json()['Version']
        except Exception as e:
            self.logger.warning(f"Failed to get version: {e}")
            return None

    def peer_id(self):
        """The peer id of the Kubo node this agent uses."""
        return self._api_call('id', timeout=10)['ID']

    def connect(self, attempts=3, restart=True):
        """Whether Kubo's API answers `id` and `swarm/peering/ls` within
        `attempts` tries 1 s apart; the configured swarm peers missing from
        the peering list are added on the way. After a try that fails, a
        local daemon is restarted (restart_ipfs_service) where `restart`;
        restart_ipfs_service's own reconnect passes restart=False and asks
        no restart, and sets self.connected. self.connected is set False
        before each restart, so that where a restart's command fails or is
        ended, or the restart raises (no reconnect made), it stays False.
        Where every try failed, connect answers True only where the last
        restart's reconnect answered, so that a caller that stores the
        answer keeps what that reconnect read."""
        attempt = 0
        reconnected = False
        while attempt < attempts:
            try:
                # Verify IPFS node is responsive
                self._api_call('id')
                # peering/ls reports transport addresses without the /p2p/<id>
                # suffix the add call takes; the comparison puts it back.
                peering_list = self._api_call('swarm/peering/ls')
                present = {f"{addr}/p2p/{peer.get('ID')}"
                           for peer in peering_list.get('Peers', []) for addr in peer.get('Addrs', [])}
                try:
                    swarm_list = self._swarm_addrs()
                except ValueError as e:
                    self.logger.error(str(e))
                    return False

                for url in swarm_list:
                    if not url.startswith('/') or not re.search(r'/p2p/[^/]+$', url):
                        self.logger.error(f"Invalid multiaddr format: {url} "
                                          f"(must start with '/' and end in /p2p/<peer id>)")
                # One add per peer carrying all of its addresses: the peering
                # service replaces a peer's address list on every add.
                for pid, addrs in self._group_by_peer(u for u in swarm_list if u.startswith('/')).items():
                    if all(a in present for a in addrs):
                        self.logger.debug(f"Peer already configured: {addrs}")
                        continue
                    try:
                        self._api_call('swarm/peering/add', params={'arg': addrs})
                        self.logger.debug(f"Peering with {pid} at {addrs}")
                    except Exception as peer_error:
                        self.logger.error(f"Failed to add peer {addrs}: {peer_error}")
                return True
            except Exception as e:
                self.logger.warning(f"IPFS communication error (attempt {attempt + 1}/{attempts}): {e}")
                if "127.0.0.1" not in self.client_connect_url:
                    self.logger.warning("Please verify your IPFS host is operational")
                elif restart:
                    self.logger.warning("Restarting IPFS service")
                    # Marked not connected first, so that only a reconnect
                    # this restart makes answers True.
                    self.connected = reconnected = False
                    try:
                        self.restart_ipfs_service()
                        reconnected = self.connected
                    except Exception as restart_error:
                        self.logger.error(f"Failed to restart IPFS service: {restart_error}")
                attempt += 1
                # Add small delay between retries
                if attempt < attempts:
                    import time
                    time.sleep(1)
        if reconnected:
            return True
        self.logger.error("Failed to connect to IPFS swarm after all attempts")
        return False

    def _swarm_addrs(self):
        """The configured swarm multiaddrs as a list. IPFS_SWARM is one string
        of newline-separated entries, each split on whitespace when it contains
        a space and on commas otherwise, or already a list."""
        if isinstance(self.ipfs_swarm, list):
            return list(self.ipfs_swarm)
        if not isinstance(self.ipfs_swarm, str):
            raise ValueError("Invalid ipfs_swarm format: must be a string or list of multiaddrs")
        addrs = []
        for line in self.ipfs_swarm.split('\n'):
            parts = line.split() if ' ' in line else line.split(',')
            addrs.extend(p.strip() for p in parts if p.strip())
        return addrs

    def _swarm_peers(self):
        """{peer id: [multiaddrs]} for the swarm entries that end in /p2p/<id>,
        in configured order, followed by the validators' peers from chain."""
        peers = {}
        for addr in self._swarm_addrs():
            m = re.search(r'/p2p/([^/]+)$', addr)
            if m:
                peers.setdefault(m.group(1), []).append(addr)
        for pid, addrs in self._chain_peers.items():
            known = peers.setdefault(pid, [])
            known.extend(a for a in addrs if a not in known)
        return peers

    @staticmethod
    def _group_by_peer(multiaddrs):
        """{peer id: [multiaddrs]} for the entries that end in /p2p/<id>."""
        peers = {}
        for addr in multiaddrs:
            m = re.search(r'/p2p/([^/]+)$', addr)
            if m:
                peers.setdefault(m.group(1), []).append(addr)
        return peers

    def sync_chain_peers(self, multiaddrs):
        """Make Kubo's peering list carry the configured IPFS_SWARM peers and
        exactly the validators' IPFS peers in `multiaddrs`: a peer whose
        addresses are not all listed is (re)added with one swarm/peering/add
        carrying all of them, since the peering service replaces a peer's
        address list on every add; validators' peers this method added before
        and that are no longer listed are removed with swarm/peering/rm.
        Configured entries are never removed. The peering service keeps a
        peer connected and its connection out of the connection manager's
        trimming, which an ordinary connection to the bootnode is subject to
        on a daemon whose own config lists no peers, such as one shared by
        several nodes. Never raises."""
        wanted = self._group_by_peer(multiaddrs)
        configured = self._group_by_peer(self._swarm_addrs())
        desired = {}
        for peers in (configured, wanted):
            for pid, addrs in peers.items():
                known = desired.setdefault(pid, [])
                known.extend(addr for addr in addrs if addr not in known)
        try:
            listed = self._api_call('swarm/peering/ls', timeout=10)
            # peering/ls reports transport addresses without the /p2p/<id>
            # suffix the add call takes; the comparison puts it back.
            present = {f"{addr}/p2p/{p.get('ID')}"
                       for p in listed.get('Peers', []) for addr in p.get('Addrs', [])}
        except Exception as e:
            self.logger.warning(f"ipfs-peers: swarm/peering/ls failed: {e}")
            return
        for pid, addrs in desired.items():
            if all(addr in present for addr in addrs):
                continue
            try:
                self._api_call('swarm/peering/add', params={'arg': addrs}, timeout=10)
                self.logger.info(f"ipfs-peers: peering with {'validator' if pid in wanted else 'configured'} "
                                 f"IPFS peer {pid} at {addrs}")
            except Exception as e:
                self.logger.warning(f"ipfs-peers: swarm/peering/add {addrs} failed: {e}")
        for pid in list(self._chain_peers):
            if pid in wanted or pid in configured:
                continue
            try:
                self._api_call('swarm/peering/rm', params={'arg': pid}, timeout=10)
                self.logger.info(f"ipfs-peers: validator IPFS {pid} left the set; peering removed")
            except Exception as e:
                self.logger.warning(f"ipfs-peers: swarm/peering/rm {pid} failed: {e}")
        self._chain_peers = wanted

    def connect_peer(self, multiaddr, timeout=15):
        """One swarm/connect to `multiaddr` (a full /…/p2p/<id> address), so
        the next fetch has that node as a provider. Raises when the dial
        fails."""
        self._api_call('swarm/connect', params={'arg': multiaddr, 'timeout': f'{timeout}s'}, timeout=timeout + 5)

    def peering_add(self, multiaddr):
        """Keep Kubo reconnecting to `multiaddr`'s peer until peering_rm; its
        peer id is returned. Peers added here are not touched by
        sync_chain_peers, which manages only the validators' peers."""
        m = re.search(r'/p2p/([^/]+)$', multiaddr)
        if not m:
            raise ValueError(f"{multiaddr!r} does not end in /p2p/<peer id>")
        self._api_call('swarm/peering/add', params={'arg': [multiaddr]}, timeout=10)
        return m.group(1)

    def peering_rm(self, peer_id):
        """Stop keeping the connection to `peer_id`. Never raises."""
        try:
            self._api_call('swarm/peering/rm', params={'arg': peer_id}, timeout=10)
        except Exception as e:
            self.logger.debug(f"swarm/peering/rm {peer_id}: {e}")

    def reachable_provider(self, cid, lookup_seconds=30, dial_seconds=15):
        """Whether a node other than this one announces `cid` in the routing
        system (routing/findprovs, up to three providers in `lookup_seconds`)
        and takes a connection now (swarm/connect by peer id, which resolves
        its addresses, `dial_seconds` each). A provider record outlives the
        node that wrote it, so a record alone is not a source. Raises
        ValueError, before Kubo is asked, when `cid` is no CID in canonical
        text (require_cid)."""
        require_cid(cid, KUBO_NOT_ASKED)
        own = self._api_call('id', timeout=10).get('ID')
        resp = self._api_call('routing/findprovs',
                              params={'arg': cid, 'num-providers': 3, 'timeout': f'{lookup_seconds}s'},
                              stream=True, timeout=lookup_seconds + self.KUBO_ANSWER_MARGIN_SECONDS)
        try:
            providers = providers_in(resp.iter_lines()) - {own}
        finally:
            resp.close()
        for peer_id in sorted(providers):
            try:
                self.connect_peer(f'/p2p/{peer_id}', timeout=dial_seconds)
                return True
            except Exception as e:
                self.logger.debug(f"findprovs {cid}: provider {peer_id} not reachable ({e})")
        return False

    # A pinned block is announced when pinned and again at the next
    # REPROVIDE_EVERY-second sync passes until REPROVIDE_TIMES announces are
    # done or it is older than REPROVIDE_WINDOW; Kubo's own reprovider carries
    # it from there.
    REPROVIDE_WINDOW = 1800
    REPROVIDE_EVERY = 240
    REPROVIDE_TIMES = 3

    def provide(self, cid):
        """Announce `cid` on the announce worker: a swarm/connect to each
        configured swarm peer (IPFS_SWARM, the bootnode), then routing/provide
        to the DHT so a peer that is not connected to this node can still find
        it; `cid` is remembered for reprovide_recent. Returns at once. Raises
        ValueError, before anything is scheduled or remembered, when `cid`
        is no CID in canonical text (require_cid), and RuntimeError, `cid`
        remembered, where the announce worker takes no work (its executor
        shut down, which happens at the interpreter's exit)."""
        require_cid(cid, KUBO_NOT_ASKED)
        with self._recent_lock:
            self._recent_pins[cid] = {'pinned': time.time(), 'announces': 1, 'last': time.time()}
        self.announce_executor.submit(self._announce, cid)

    def _connect_swarm_peers(self):
        """One swarm/connect per configured swarm peer, so the block announced
        next is served to the bootnode over a live connection: Kubo's peering
        reconnects a dropped peer with a back-off, and the bootnode cannot
        dial a node behind NAT. A dial that fails is logged at DEBUG and the
        announce goes ahead."""
        try:
            addrs = self._swarm_addrs()
        except ValueError as e:
            self.logger.debug(f"ipfs-provide: swarm peers not read ({e})")
            return
        for addr in addrs:
            try:
                self.connect_peer(addr, timeout=10)
            except Exception as e:
                self.logger.debug(f"ipfs-provide: swarm/connect {addr}: {e}")

    # How many times an announce is attempted when the Kubo API fails it, and
    # how far apart: a daemon that restarts answers again within seconds.
    ANNOUNCE_ATTEMPTS = 3
    ANNOUNCE_RETRY_SECONDS = 10

    def _announce(self, cid):
        """The swarm peers connected, then one routing/provide, read to the
        end of its event stream so the call returns when the DHT walk is over,
        attempted ANNOUNCE_ATTEMPTS times ANNOUNCE_RETRY_SECONDS apart while
        the API fails it. A refusal (HTTP error) or a transport failure on the
        last attempt is logged at WARNING: a node whose announces all fail must
        be visible in the log."""
        for attempt in range(1, self.ANNOUNCE_ATTEMPTS + 1):
            self._connect_swarm_peers()
            try:
                resp = self._api_call('routing/provide', params={'arg': cid}, stream=True, timeout=120)
                try:
                    for _ in resp.iter_lines():
                        pass
                finally:
                    resp.close()
                self.logger.debug(f"ipfs-provide: announced {cid}")
                return
            except Exception as e:
                if attempt < self.ANNOUNCE_ATTEMPTS:
                    self.logger.info(f"ipfs-provide: {cid}: {e}; announcing again in {self.ANNOUNCE_RETRY_SECONDS} s")
                    time.sleep(self.ANNOUNCE_RETRY_SECONDS)
                else:
                    self.logger.warning(f"ipfs-provide: {cid}: {e}")

    def reprovide_recent(self):
        """Schedule the next announce of every recently pinned CID that is due
        (REPROVIDE_EVERY since its last one, fewer than REPROVIDE_TIMES
        announces, younger than REPROVIDE_WINDOW) and forget the rest."""
        now = time.time()
        due = []
        with self._recent_lock:
            for cid, entry in list(self._recent_pins.items()):
                if now - entry['pinned'] > self.REPROVIDE_WINDOW or entry['announces'] >= self.REPROVIDE_TIMES:
                    del self._recent_pins[cid]
                elif now - entry['last'] >= self.REPROVIDE_EVERY:
                    entry['announces'] += 1
                    entry['last'] = now
                    due.append(cid)
        for cid in due:
            self.announce_executor.submit(self._announce, cid)

    # The seconds a request to Kubo's API waits past Kubo's own time-out of
    # its call (the call's `timeout` option): 30, a chosen value. Where Kubo
    # gives no answer at its time-out, requests ends the call once its socket
    # has given no byte for the time-out the request was given, this much
    # after Kubo's.
    KUBO_ANSWER_MARGIN_SECONDS = 30

    def _api_call(self, command, params=None, files=None, data=None, stream=False, timeout=None, headers=None,
                  session=None):
        """Kubo's API call `command` over `session`, the Storage's session
        where None, with IPFS_TIMEOUT (self.ipfs_timeout) where `timeout`
        is None: the response where `stream`, else its JSON or its text. A
        response of an error status raises Exception quoting its status and
        its text; what the call or the read of that text raises is raised as
        it is."""
        if params is None:
            params = {}
        url = f"{self.api_base}/api/v0/{command}"
        kwargs = {'params': params, 'timeout': self.ipfs_timeout if timeout is None else timeout}
        if files:
            kwargs['files'] = files
        if data:
            kwargs['data'] = data
        if headers:
            kwargs['headers'] = headers
        if stream:
            kwargs['stream'] = True
        resp = (self.session if session is None else session).post(url, **kwargs)
        if not resp.ok:
            raise Exception(f"IPFS API error: {url} {resp.status_code} - {resp.text}")
        if stream:
            return resp
        try:
            return resp.json()
        except:
            return resp.text

    def _http_request_with_retry(self,
                                 method: str,
                                 url: str,
                                 max_retries: int = 5,
                                 backoff_factor: float = 1.0,
                                 retry_on_status: tuple = (429, 500, 502, 503, 504),
                                 deadline=None,
                                 **kwargs) -> requests.Response:
        """The response of `method` on `url` over the Storage's session with
        `kwargs`, asked up to `max_retries` times, `backoff_factor` seconds
        and then twice the wait before apart, while a try ends in a status
        of `retry_on_status`, a connection error, a time-out or a remote
        disconnect. Another error status raises HTTPError at once. After the
        last try, the exception that try met is raised, or HTTPError for its
        status. Where `deadline` (time.monotonic()) is given, no try is begun
        and no wait made past it (DeadlinePassed), and each try's `timeout`
        is at most what is left of it."""
        import http.client
        from requests.exceptions import ConnectionError, Timeout
        delay = backoff_factor
        last_exc = None
        for attempt in range(1, max_retries + 1):
            left = time_left(deadline, url)
            if deadline is not None:
                kwargs['timeout'] = min(kwargs.get('timeout') or left, left)
            try:
                resp = getattr(self.session, method)(url, **kwargs)
                if resp.status_code not in retry_on_status:
                    resp.raise_for_status()
                    return resp
            except (ConnectionError, Timeout, http.client.RemoteDisconnected) as e:
                last_exc = e
            else:
                last_exc = None
            if attempt == max_retries:
                if last_exc:
                    raise last_exc
                else:
                    resp.raise_for_status()
            reason = f"exception {last_exc!r}" if last_exc else f"status {resp.status_code}"
            self.logger.warning(
                "[%s/%s] %s %s failed with %s; retrying in %.1fs …",
                attempt, max_retries, method.upper(), url,
                reason, delay
            )
            time.sleep(min(delay, time_left(deadline, url)))
            delay *= 2
        raise RuntimeError("Exceeded max retries in _http_request_with_retry")


    # Bounds of one swarm pin a download makes (pin_add_watched): the Kubo-side
    # limit of the whole pin, and the longest pause between fetched blocks.
    DOWNLOAD_PIN_SECONDS = 3600
    DOWNLOAD_PIN_STALL_SECONDS = 120
    # How often the watch of a fetch's swarm pin is asked (pin_add_watched's
    # interval, _download_through_kubo).
    PIN_WATCH_SECONDS = 10
    # The bound of one ask of that watch, the walk of the object's blocks
    # (local_size), in seconds: each call of it is given what is left of it
    # as Kubo's time-out and the request KUBO_ANSWER_MARGIN_SECONDS more
    # (_walk_blocks), so that an ask ends within it where Kubo ends its
    # calls at their time-out, and at most KUBO_ANSWER_MARGIN_SECONDS later
    # (50 s) where Kubo gives no answer then. 20, three times the 5.404 s
    # the walk took, WALK_READS calls at once, for a 3 GiB tree held whole
    # with its blocks out of the page cache (Kubo 0.43.1 on a non-rotational
    # disk; 5.085 s on Kubo 0.37.0 on the same disk), rounded up to a
    # multiple of 10 s. An ask that passes it ends the pin (PinUncounted).
    PIN_WATCH_ASK_SECONDS = 20

    def download(self, data, kind, made=None, timed_out=None, deadline=None, limit=None):
        """Fetch the CID `data`, which the caller expects to name a `kind`
        (FILE_KIND or DIRECTORY_KIND), into target/<cid> unless the cache
        holds it and an entry of that kind stands there (_holds: os.lstat
        reads a regular file for a file, a directory for a tree), for a file
        one whose bytes give the CID (_reusable); an entry
        at target/<cid> that is neither is removed first
        (remove_other_entry) and the CID fetched. The connected Kubo
        is asked first: a CID it pins is read from it, one it does not pin is
        pinned from the swarm (pin_add_watched, bounded by
        DOWNLOAD_PIN_SECONDS and DOWNLOAD_PIN_STALL_SECONDS, after the
        provider connection check) and then read; Kubo answers a file and a
        directory as a tar (unpack_archive). A read that ends in a connection
        error or a time-out is judged by a probe of the daemon
        (_download_through_kubo): a daemon that answers the probe gave a
        broken answer, one that does not is restarted
        (_handle_download_error); an answer that is no whole archive of the
        kind asked (BrokenAnswer) is a failed attempt. The gateway is the
        fallback when the fetch through Kubo fails or no Kubo is connected,
        and what it fetches is added to a connected Kubo and `data` pinned;
        it is asked for the tar archive of a file as of a directory
        (fetch_ipfs_content). Content of the other kind is refused
        (ArchiveRefused). A refusal is logged once, its CID and its reason,
        and raised on; so is an answer the node did not store
        (AnswerNotStored), with no gateway asked after either.

        `made` is the set of the fetch that holds `data` (fetch_of), which
        the caller holds across the attempts of one fetch: a pin
        _download_through_kubo makes after Kubo answered that it did not pin
        the CID is added to it, and a caller that pinned the CID for this
        fetch (utils.pinned_within) passes it there; the fetch's end
        releases the pin where the fetch ended without the content. Where
        `made` is None, this call is the fetch (fetch_of). `timed_out`, a
        set the caller holds across the attempts of an order, names the
        CIDs whose `get` timed out after it was sent while the daemon
        answered its probe (_download_through_kubo): in the call where that
        happens the gateway is asked once, with one try (_ask_gateway_once),
        and where it does not serve the CID the fetch ends (GetTimedOut); a
        later call for such a CID asks Kubo nothing of it and the gateway
        nothing, and raises GetTimedOut, after the connect a call makes
        where no Kubo is connected (connect: id and swarm/peering/ls, a
        restart of a local daemon after a failed try). None stands for a set
        of this call alone.

        `deadline` (time.monotonic(), None for none) ends the call: the
        swarm pin, the get and the gateway's tries each take what is left of
        it as their bound, a step is not begun once it has passed, and
        DeadlinePassed is raised then (no gateway is asked after it).
        `limit` (FetchLimit, None for none) bounds the bytes the get writes
        (unpack_archive); a get that reaches it raises BoundReached, a
        refusal. A CID whose swarm pin under `limit` gave no count of its
        local bytes (PinUncounted, limit.uncounted) is not asked of Kubo
        again: the gateway is asked, its answer counted as it is written,
        and without a gateway PinUncounted is raised and the fetch ends.
        Raises ValueError before it forms a path, a URL or an API argument
        when `data` is no CID in canonical text (require_cid)."""
        require_cid(data)
        if made is None:
            with self.fetch_of(data) as made:
                return self.download(data, kind, made, timed_out, deadline, limit)
        timed_out = set() if timed_out is None else timed_out
        out_path = os.path.join(self.target, data)
        remove_other_entry(out_path, self.logger)

        # The cache flag records a fetch; the bytes may be gone since (a
        # cleared cache directory, a removed image tree), or be another
        # agent's, so the fetch is skipped only while the path holds an
        # entry of the kind asked that is the CID's (_reusable). The path's
        # mtime is set on each reuse, so an image tree's age counts from its
        # last use (image_trees).
        if self.cache.contains(data) and _reusable(out_path, data, kind):
            self.logger.info(f"{data} found in local cache, skipping download")
            os.utime(out_path, None)
            return
        if self.cache.contains(data):
            self.logger.info(f"{data} cache flag set but no {kind} of it whose bytes give it on disk; refetching")

        os.makedirs(os.path.dirname(out_path), exist_ok=True)

        try:
            if not self.connected:
                time_left(deadline, f"the fetch of {data}")
                self.connected = self.connect()
            if limit is not None and limit.stated and data not in limit.stated_read:
                self._hold_stated_size(data, limit, deadline)
            if data in timed_out:
                # Its get timed out in an earlier call of this order while
                # the daemon answered, and that call asked the gateway once.
                raise GetTimedOut(f"{data}: Kubo's get of it timed out in this order while the daemon answered; "
                                  f"neither Kubo nor the gateway is asked for it again in this order")
            elif limit is not None and data in limit.uncounted:
                # An earlier swarm pin of it under this limit gave no count of
                # its local bytes (PinUncounted): Kubo is not asked for it
                # again; the gateway is, where one is configured.
                if self.gateway is None:
                    raise PinUncounted(f"{data}: an earlier swarm pin of it gave no count of the bytes Kubo holds of "
                                       f"it, and no gateway is configured; the fetch ends")
            elif self.connected:
                try:
                    self._download_through_kubo(data, out_path, kind, made, timed_out, deadline, limit)
                    self.cache.add(data)
                    return
                except (ArchiveRefused, AnswerNotStored):
                    # The gateway is not asked after a refusal: its archive
                    # of the CID is unpacked by the same rule. An answer the
                    # node did not store is no failure of Kubo.
                    raise
                except Exception as e:
                    if data in timed_out:
                        self._ask_gateway_once(data, out_path, kind, e, deadline, limit)
                        return
                    if self.gateway is None:
                        raise
                    self.logger.warning(f"{data}: the fetch through the local IPFS failed ({e}); trying the gateway")
            elif self.gateway is None:
                raise Exception(f"{data}: no IPFS connection and no gateway configured")

            self.logger.info(f"{data}: downloading from the IPFS gateway {self.gateway}")
            self.fetch_ipfs_content(data, out_path, kind, deadline=deadline, limit=limit)
        except ArchiveRefused as refused:
            self._log_refusal(refused)
            raise
        self._post_download_processing(data, out_path)

    def _ask_gateway_once(self, data, out_path, kind, error, deadline=None, limit=None):
        """The gateway's one ask of `data`, with one try, after this call's
        Kubo get of it timed out while the daemon answered (`error`, which
        _download_through_kubo raised): what it serves is unpacked to
        `out_path` and added and pinned (_post_download_processing). Without
        a gateway, and where its try does not serve the CID, GetTimedOut is
        raised and the fetch ends; a refusal (ArchiveRefused, which
        download's own clause logs, once) and an answer the node did not
        store (AnswerNotStored) are raised as they are. `deadline` and
        `limit` bound the try as download() states."""
        if self.gateway is None:
            raise GetTimedOut(f"{data}: Kubo's get of it timed out while the daemon answered and no gateway is "
                              f"configured; the fetch ends") from error
        self.logger.info(f"{data}: Kubo's get of it timed out while the daemon answered; the gateway is asked "
                         f"once, with one try")
        try:
            self.fetch_ipfs_content(data, out_path, kind, tries=1, deadline=deadline, limit=limit)
        except (ArchiveRefused, AnswerNotStored):
            raise
        except Exception as gateway_error:
            raise GetTimedOut(f"{data}: Kubo's get of it timed out while the daemon answered, and the gateway's "
                              f"one try did not serve it ({gateway_error}); the fetch ends") from gateway_error
        self._post_download_processing(data, out_path)

    def _log_refusal(self, refused):
        """The one log line of a refusal (ArchiveRefused `refused`): its CID
        and its reason."""
        self.logger.warning(f"{refused.cid}: the node refuses this content: {refused}")

    # How often, and how far apart, the gateway is asked for an order's
    # artefact before the swarm path is taken (download_artefact).
    ARTEFACT_GATEWAY_ATTEMPTS = 3
    ARTEFACT_GATEWAY_DELAY_SECONDS = 5

    def download_artefact(self, data, kind, made=None, timed_out=None, deadline=None, limit=None):
        """Fetch the CID `data` of an order's artefact (its challenge, code or
        input), which the caller expects to name a `kind`, into target/<cid>
        unless the cache holds it and an entry of that kind stands there,
        for a file one whose bytes give the CID (_reusable), an entry that
        is neither a regular file nor a directory removed first,
        as download() states: the gateway first, ARTEFACT_GATEWAY_ATTEMPTS
        times, since the client
        delivered the artefact to the public intake, which pinned it on the
        bootnode the gateway serves, and what the gateway serves is added to
        the connected Kubo and `data` pinned; then download(), whose swarm
        pin waits DOWNLOAD_PIN_STALL_SECONDS for a block before its own
        gateway fallback, with `made` and `timed_out` as download() states
        (where `made` is None, this call is the fetch, fetch_of). A refusal
        (logged once) and an answer the node did not store end the fetch
        with no further attempt. Without a gateway it is download() alone,
        and so is a fetch of a CID `timed_out` names, which download() ends
        at once (GetTimedOut). `deadline` and `limit` bound each of its
        steps, the gateway's tries and the waits between them among them, as
        download() states. Raises ValueError before it forms a path, a URL or
        an API argument when `data` is no CID in canonical text
        (require_cid)."""
        require_cid(data)
        if made is None:
            with self.fetch_of(data) as made:
                return self.download_artefact(data, kind, made, timed_out, deadline, limit)
        out_path = os.path.join(self.target, data)
        remove_other_entry(out_path, self.logger)
        if self.cache.contains(data) and _reusable(out_path, data, kind):
            self.logger.info(f"{data} found in local cache, skipping download")
            os.utime(out_path, None)
            return
        if self.gateway is not None and not (timed_out and data in timed_out):
            for attempt in range(1, self.ARTEFACT_GATEWAY_ATTEMPTS + 1):
                try:
                    os.makedirs(os.path.dirname(out_path), exist_ok=True)
                    self.logger.info(f"{data}: downloading the artefact from the IPFS gateway {self.gateway}")
                    self.fetch_ipfs_content(data, out_path, kind, deadline=deadline, limit=limit)
                    self._post_download_processing(data, out_path)
                    return
                except ArchiveRefused as refused:
                    self._log_refusal(refused)
                    raise
                except AnswerNotStored:
                    raise
                except Exception as e:
                    self.logger.info(f"{data}: the gateway did not serve the artefact "
                                     f"(attempt {attempt}/{self.ARTEFACT_GATEWAY_ATTEMPTS}: {e})")
                    if attempt < self.ARTEFACT_GATEWAY_ATTEMPTS:
                        time.sleep(min(self.ARTEFACT_GATEWAY_DELAY_SECONDS,
                                       time_left(deadline, f"the fetch of {data}")))
        self.download(data, kind, made, timed_out, deadline, limit)

    def _download_through_kubo(self, data, out_path, kind, made=None, timed_out=None, deadline=None, limit=None):
        """Read `data` from the connected Kubo: pinned already, or pinned now
        from the swarm, whose failure redials the configured providers
        (_ensure_provider_path with suspect=True) before it is raised; the
        `get` is asked only once the pin stands. Where Kubo answered pin/ls
        that it does not pin `data` (pin_state False) and the pin then
        landed, `data` is added to `made`, the set of the pins this fetch
        made (download); a pin that stood before, and one whose state pin/ls
        did not answer, is not.

        A `get` that ends in a connection error or a time-out
        (requests.ConnectionError or requests.Timeout: no connection within
        IPFS_TIMEOUT, no response within it, a read of the body that waited
        longer once the response began, or the text of an error status not
        read), its connection closed first (_download_from_local_ipfs), is
        judged by a probe of the daemon (daemon_answers). Where the daemon answers, the get's failure is a
        broken answer (BrokenAnswer): nothing is restarted, drained or
        collected, and a get that timed out after it was sent (a
        requests.Timeout that is no requests.ConnectTimeout: the content's
        own time, since its pin stood before the get) adds `data` to
        `timed_out` (download); a time-out of the connection, in which no
        get reached Kubo, is taken as a connection error is. Where it does
        not answer, _handle_download_error restarts a local daemon and
        raises. An answer that is no whole archive of the kind asked
        (BrokenAnswer), an archive unpack_archive refuses and an answer the
        node did not store (AnswerNotStored) are raised as they are, the
        daemon left running.

        Where `deadline` (time.monotonic()) is given, the swarm pin is asked
        for what is left of it (Kubo's own time-out of the call, at most
        DOWNLOAD_PIN_SECONDS) and its watch ends it once the deadline has
        passed; a pin that ends then, and a get the deadline ends
        (_download_from_local_ipfs), raise DeadlinePassed. `limit` bounds the
        get's bytes (unpack_archive), and the swarm pin's too: once the pin
        has reported its first block (pin_add_watched's `reported`), its
        watch asks, every PIN_WATCH_SECONDS, for the bytes of the object's
        own DAG Kubo holds and ends the pin once they pass
        FetchLimit.pin_allowance, and BoundReached is raised then. The count
        is local_size, the agent's walk of the DAG's blocks (_walk_blocks):
        each of its calls is the read of one block Kubo holds and asks no
        peer, a block linked many times is asked once, and the raw blocks an
        earlier ask of the same pin counted are counted with no call. An ask
        that gives no count ends the pin at that ask: the walk does not read
        the DAG (a block of a codec other than raw and dag-pb; a dag-pb
        block dag_pb_links refuses or of more than WALK_BLOCK_MAX_BYTES;
        more than WALK_MAX_BLOCKS blocks; an error Kubo answers), or is not
        done within PIN_WATCH_ASK_SECONDS: an ask ends by then where Kubo
        ends its calls at their time-out, and at most
        KUBO_ANSWER_MARGIN_SECONDS later where Kubo gives no answer then.
        PinUncounted is raised then, no refusal and with no redial of the
        providers, and the CID is noted on `limit` (FetchLimit.uncounted),
        under which no further swarm pin of it is made (download). A pin
        ended so is not pinned, and what it fetched goes at the collection
        after the order.
        Raises ValueError before it asks Kubo when `data` is no CID in
        canonical text (require_cid)."""
        require_cid(data)
        made = set() if made is None else made
        timed_out = set() if timed_out is None else timed_out
        step = f"the fetch of {data}"
        state = self.pin_state(data)
        if state:
            self.logger.info(f"{data} is pinned locally, downloading from local IPFS")
        else:
            self.logger.info(f"{data} is not pinned locally, pinning it from the IPFS swarm")
            self._ensure_provider_path()
            seconds = math.ceil(min(self.DOWNLOAD_PIN_SECONDS, time_left(deadline, step)))
            # Where `limit` bounds the get, the bytes of the object's own DAG
            # Kubo holds (local_size) are held to FetchLimit.pin_allowance at
            # each ask of the watch, every PIN_WATCH_SECONDS once the pin has
            # reported its first block; an ask that gives no count ends the
            # pin. `counted` holds the raw blocks the asks of this pin
            # counted, {CID: bytes}, which a later ask counts with no call:
            # a collection Kubo is asked while a pin runs waits for its end
            # (measured on Kubo 0.43.1), so a block the pin
            # fetched stands while it runs.
            grown, uncounted = [], []
            reported = threading.Event()
            counted = {}

            def watch():
                if deadline is not None and time.monotonic() >= deadline:
                    return "the order's deadline passed"
                if limit is None or not reported.is_set():
                    return None
                try:
                    held = self.local_size(data, time.monotonic() + self.PIN_WATCH_ASK_SECONDS,
                                           limit.pin_allowance(), counted)
                except Exception as e:
                    uncounted.append(e)
                    return f"Kubo gave no count of the bytes it holds of it ({e})"
                if held > limit.pin_allowance():
                    grown.append(held)
                    return f"Kubo holds {held} bytes of it, more than its pin's allowance of " \
                           f"{limit.pin_allowance()}"
                return None

            try:
                self.pin_add_watched(data, seconds, watch, interval=self.PIN_WATCH_SECONDS,
                                     stall=self.DOWNLOAD_PIN_STALL_SECONDS, reported=reported)
            except Exception:
                if grown:
                    raise BoundReached(data, limit.refusal) from None
                if uncounted:
                    limit.uncounted.add(data)
                    time_left(deadline, step)
                    raise PinUncounted(f"{data}: its swarm pin is ended: Kubo gave no count of the bytes it holds "
                                       f"of it ({uncounted[0]}); no further swarm pin of it is made in this "
                                       f"fetch") from None
                self._ensure_provider_path(suspect=True)
                time_left(deadline, step)
                raise
            if state is False:
                made.add(data)
        try:
            self._download_from_local_ipfs(data, out_path, kind, deadline, limit)
        except (requests.ConnectionError, requests.Timeout) as e:
            if not self.daemon_answers():
                self._handle_download_error(e, data, out_path)
            if isinstance(e, requests.Timeout) and not isinstance(e, requests.ConnectTimeout):
                timed_out.add(data)
            raise BrokenAnswer(f"Kubo's get of {data} failed ({e}); the daemon answers its probe") from e

    # The probe's time-out (daemon_answers), in seconds, the one pin_add's
    # `version` call after ten failed pins has: requests' bound of the
    # connection and of each read, not of the call in all.
    IPFS_PROBE_SECONDS = 10

    def daemon_answers(self):
        """Whether Kubo's API answers `version`, asked over the Storage's
        session with a time-out of
        IPFS_PROBE_SECONDS: a response of any status is an answer; an
        exception of the call (a connection error, a time-out) is none and
        is logged."""
        try:
            self.session.post(f"{self.api_base}/api/v0/version", timeout=self.IPFS_PROBE_SECONDS).close()
        except Exception as e:
            self.logger.warning(f"Kubo's API did not answer its probe (version): {e}")
            return False
        return True

    @contextlib.contextmanager
    def fetch_of(self, cid):
        """One fetch of `cid`, the block it wraps, whatever its attempts:
        yields `made` (FetchMade), the set a pin the fetch makes adds `cid`
        to (download, pinned_within), and holds `cid` among the fetches of
        the process (_fetches_holding) from the block's start to its end. At
        its end, whatever the outcome, a pin this fetch made is noted on the
        CID's entry, and the last holder of the CID to end (a fetch, a
        replication road, a pin of the node's own) releases a pin a fetch
        made (_release_pin): a fetch that ended with the content recorded
        its CID in the pin cache, and that pin stays; one that ended
        without it loses the pin unless a pin cache of the process names
        the CID. A fetch that ends while another holds the CID leaves the
        release to it. The release, from its decision to the end of its
        pin_rm, is one step against a new holder: a fetch of the CID that
        begins while its release is in flight (_releases_in_flight) waits
        for the release's end before it holds the CID, and then finds the
        pin removed. Every fetch of a CID passes here, and its end ends the
        holds of the CID's tree (release_tree_hold), whatever the kind asked
        and whatever the end, but where the fetch's end by its deadline made
        the tree's hold (`made.held`, download_many)."""
        made = FetchMade()
        with _fetches_holding_changed:
            while cid in _releases_in_flight:
                _fetches_holding_changed.wait()
            entry = _fetches_holding.setdefault(cid, [0, False])
            entry[0] += 1
        try:
            yield made
        finally:
            with _fetches_holding_changed:
                entry[1] = entry[1] or cid in made
                entry[0] -= 1
                release = not entry[0] and entry[1]
                if not entry[0]:
                    del _fetches_holding[cid]
                if release:
                    _releases_in_flight.add(cid)
            if release:
                try:
                    self._release_pin(cid)
                finally:
                    with _fetches_holding_changed:
                        _releases_in_flight.discard(cid)
                        _fetches_holding_changed.notify_all()
            if not made.held:
                self.release_tree_hold(cid)

    # The bound of the files/stat read of a root's stated size
    # (_hold_stated_size), in seconds: the bound of ipfs_cumulative_size.
    STATED_SIZE_SECONDS = 60

    def stated_size(self, cid, timeout=STATED_SIZE_SECONDS):
        """The size the root of `cid` states: Kubo's files/stat of
        /ipfs/<cid>, its CumulativeSize where its Type is directory and its
        Size otherwise; only the root block is fetched.
        Raises what the call raises, and ValueError, before Kubo is asked,
        when `cid` is no CID in canonical text (require_cid)."""
        require_cid(cid, KUBO_NOT_ASKED)
        stat = self._api_call('files/stat', params={'arg': f'/ipfs/{cid}', 'timeout': f'{math.ceil(timeout)}s'},
                              timeout=timeout + self.KUBO_ANSWER_MARGIN_SECONDS)
        return int(stat['CumulativeSize' if stat.get('Type') == 'directory' else 'Size'])

    def _hold_stated_size(self, cid, limit, deadline):
        """Holds the size the root of `cid` states (stated_size, read through
        the connected Kubo within STATED_SIZE_SECONDS and what is left of
        `deadline`) to the bound of `limit`: BoundReached, a refusal, where
        it states more, an Exception where no Kubo is connected (the size is
        read from Kubo alone, so no gateway is asked), and the CID noted on
        the limit once it is held."""
        if not self.connected:
            raise Exception(f"{cid}: no IPFS connection to read the size its root states")
        stated = self.stated_size(cid, min(self.STATED_SIZE_SECONDS, time_left(deadline, f"the fetch of {cid}")))
        if stated > limit.bound:
            raise BoundReached(cid, f"{limit.refusal.partition(' hold')[0]} states {stated} bytes at its root, more "
                                    f"than {limit.bound}")
        limit.stated_read.add(cid)

    # The bound of one Kubo call of the holds of trees and of one call of the
    # walk of a DAG's blocks (_walk_blocks), in seconds: Kubo's own time-out
    # of the call, at most; the request is given KUBO_ANSWER_MARGIN_SECONDS
    # more, so that a call ends within 90 s where Kubo gives no answer at its
    # time-out.
    TREE_HOLD_CALL_SECONDS = 60
    # The most calls of one walk of a DAG's blocks (_walk_blocks) at once: 8,
    # a chosen value.
    WALK_READS = 8
    # The most CIDs one walk asks: 262,144, a chosen value: 21 times the
    # 12,376 objects of a Kubo 0.43.1 repository that held a 3 GiB tree in
    # blocks of 262,144 bytes after its pin, and 51 times the 5,135 blocks
    # of a published trustedzone tree of 1,278,187,540 bytes (read on Kubo
    # 0.36.0).
    WALK_MAX_BLOCKS = 262144
    # The most bytes of a dag-pb block the walk reads: 2 MiB, a chosen value.
    WALK_BLOCK_MAX_BYTES = 2 * 1024 * 1024

    def _hold_call(self, command, params, ends=None):
        """Kubo's `command` with `params`, ended by Kubo (its `timeout`
        option) after TREE_HOLD_CALL_SECONDS, or after what is left of
        `ends` (time.monotonic()) where that is less; the request is given
        KUBO_ANSWER_MARGIN_SECONDS more, so that the call ends at Kubo's
        time-out where Kubo ends it then, and at most
        KUBO_ANSWER_MARGIN_SECONDS later where Kubo gives no answer then.
        Raises, with no call made, where nothing is left of `ends`."""
        seconds = self.TREE_HOLD_CALL_SECONDS
        if ends is not None:
            seconds = min(seconds, ends - time.monotonic())
            if seconds <= 0:
                raise Exception(f"{command}: the pass over the holds of trees has no time left for it")
        return self._api_call(command, params={**params, 'timeout': f'{seconds:.3f}s'},
                              timeout=seconds + self.KUBO_ANSWER_MARGIN_SECONDS)

    def local_size(self, cid, ends, most, known=None):
        """The bytes of the DAG of `cid` the connected Kubo holds, counted by
        the agent's walk of its blocks (_walk_blocks) within `ends`
        (time.monotonic()): the bytes of the DAG's distinct blocks Kubo
        holds that are reached from its root through blocks Kubo holds, a
        block linked more than once counted once, or a count above `most`.
        Each call of the count reads one block Kubo holds and asks no peer.
        The count ends by `ends` where Kubo ends its calls at their time-out,
        and at most KUBO_ANSWER_MARGIN_SECONDS later where Kubo gives no
        answer then. `known` is the walk's. Raises DagNotRead where the walk does not read
        the DAG, and ValueError, before Kubo is asked, when `cid` is no CID
        in canonical text (require_cid)."""
        require_cid(cid, KUBO_NOT_ASKED)
        return self._walk_blocks(cid, ends, most, known)

    def _walk_blocks(self, root, ends, most, known=None):
        """The walk of the DAG of `root`: the bytes of its distinct blocks
        the connected Kubo holds that are reached from the root through
        blocks Kubo holds, or a count above `most`, at which the walk ends.
        From the root each CID is asked once: the walk keeps the set of the
        CIDs it asked, and a link to one of them costs no call. A CID of
        codec raw is asked of block/stat, whose Size the block counts; a CID
        of codec dag-pb (a CIDv0, a CIDv1 of codec 0x70) of block/get, its
        answer read to at most WALK_BLOCK_MAX_BYTES and one byte, the block
        counting its bytes, its links read by dag_pb_links. Every call
        carries offline=true, so that Kubo asks no peer and each call is the
        read of one block Kubo holds, and Kubo's `timeout` of what is left
        of `ends`, at most TREE_HOLD_CALL_SECONDS, the request given
        KUBO_ANSWER_MARGIN_SECONDS more; no call is begun once `ends` has
        passed, so that the walk ends by `ends` where Kubo ends its calls at
        their time-out and at most KUBO_ANSWER_MARGIN_SECONDS later where it
        gives no answer then. A block Kubo does not
        hold is an error answer whose text holds `not found` or `could not
        find` (measured on Kubo 0.43.1: status 500, `block was
        not found locally (offline): ipld: could not find <cid>`, in under a
        millisecond, for block/stat): it counts nothing and its links are not
        followed (block/get answered the same text in under a millisecond on
        Kubo 0.43.1). At most WALK_READS calls
        stand at once, each thread of the
        walk with a requests session of its own, closed at the walk's end; a
        walk that ends early waits for its calls in flight, each of which
        ends by its own time-out, so that no thread outlives it. `known`, a
        dict {CID: bytes} of raw blocks where given, counts a raw block it
        names with no call, and takes each raw block the walk counts, up to
        WALK_MAX_BLOCKS entries. The walk holds the set of the CIDs it asked
        (at most WALK_MAX_BLOCKS) and the links of the blocks in flight, and
        calls no function of itself.

        Raises DagNotRead, with the reason, where the DAG is not read: a
        CID's codec is neither raw nor dag-pb (the root's among them, with
        no call made); a dag-pb block's answer passes WALK_BLOCK_MAX_BYTES;
        dag_pb_links refuses a block; Kubo answers another error, or a
        block/stat answer that is no object with a Size that is a whole
        number 0 or more; a call does not answer; the walk would ask more
        than WALK_MAX_BLOCKS CIDs; or `ends` passes before the walk is
        done."""
        codec = _cid_codec(root)
        if codec not in (CODEC_RAW, CODEC_DAG_PB):
            raise DagNotRead(f"{root}: a block of codec {codec:#x}, which the walk does not read")
        asked, pending, count = {root}, deque([(root, codec)]), 0
        local, sessions = threading.local(), []

        def read(cid, kind):
            session = getattr(local, 'session', None)
            if session is None:
                session = local.session = requests.Session()
                sessions.append(session)
            return cid, kind, self._walk_read(cid, kind, ends, session)

        pool = ThreadPoolExecutor(max_workers=self.WALK_READS, thread_name_prefix=f"walk-{root[:12]}")
        flying = set()
        try:
            while pending or flying:
                while pending and len(flying) < self.WALK_READS:
                    cid, kind = pending.popleft()
                    if known is not None and cid in known:
                        count += known[cid]
                        if count > most:
                            return count
                        continue
                    if time.monotonic() >= ends:
                        raise DagNotRead(f"{root}: the walk of its blocks was not done within its bound in time")
                    flying.add(pool.submit(read, cid, kind))
                if not flying:
                    continue
                done, flying = concurrent.futures.wait(flying, return_when=concurrent.futures.FIRST_COMPLETED)
                for future in done:
                    cid, kind, (size, links) = future.result()
                    if size is None:
                        continue
                    count += size
                    if kind == CODEC_RAW and known is not None and len(known) < self.WALK_MAX_BLOCKS:
                        known[cid] = size
                    if count > most:
                        return count
                    for link in links:
                        if link in asked:
                            continue
                        linked = _cid_codec(link)
                        if linked not in (CODEC_RAW, CODEC_DAG_PB):
                            raise DagNotRead(f"{root}: {cid} links {link}, a block of codec {linked:#x}, which the "
                                             f"walk does not read")
                        if len(asked) >= self.WALK_MAX_BLOCKS:
                            raise DagNotRead(f"{root}: the DAG names more than {self.WALK_MAX_BLOCKS} blocks")
                        asked.add(link)
                        pending.append((link, linked))
            return count
        finally:
            for future in flying:
                future.cancel()
            pool.shutdown(wait=True)
            for session in sessions:
                session.close()

    def _walk_read(self, cid, kind, ends, session):
        """One call of the walk (_walk_blocks) over `session`: (the bytes the
        block `cid` of codec `kind` counts, the CIDs it links), or (None, [])
        where Kubo answers that it does not hold it. Raises DagNotRead as the
        walk's docstring states."""
        seconds = min(self.TREE_HOLD_CALL_SECONDS, ends - time.monotonic())
        if seconds <= 0:
            raise DagNotRead(f"{cid}: the walk of the blocks was not done within its bound in time")
        command = 'block/stat' if kind == CODEC_RAW else 'block/get'
        params = {'arg': cid, 'offline': 'true', 'timeout': f'{seconds:.3f}s'}
        try:
            if kind == CODEC_RAW:
                answer = self._api_call(command, params=params, timeout=seconds + self.KUBO_ANSWER_MARGIN_SECONDS,
                                        session=session)
                size = answer.get('Size') if isinstance(answer, dict) else None
                if type(size) is not int or size < 0:
                    raise DagNotRead(f"{cid}: Kubo's {command} answer names no size ({str(answer)[:80]!r})")
                return size, []
            resp = self._api_call(command, params=params, stream=True,
                                  timeout=seconds + self.KUBO_ANSWER_MARGIN_SECONDS, session=session)
            try:
                block = bytearray()
                while len(block) <= self.WALK_BLOCK_MAX_BYTES:
                    piece = resp.raw.read(min(1 << 16, self.WALK_BLOCK_MAX_BYTES + 1 - len(block)))
                    if not piece:
                        break
                    block += piece
            finally:
                resp.close()
        except DagNotRead:
            raise
        except Exception as e:
            text = str(e)
            if text.startswith('IPFS API error:') and ('not found' in text or 'could not find' in text):
                return None, []
            raise DagNotRead(f"{cid}: Kubo's {command} did not read it ({text[:200]})") from None
        if len(block) > self.WALK_BLOCK_MAX_BYTES:
            raise DagNotRead(f"{cid}: a dag-pb block of more than {self.WALK_BLOCK_MAX_BYTES} bytes")
        try:
            return len(block), dag_pb_links(bytes(block))
        except ValueError as e:
            raise DagNotRead(f"{cid}: no dag-pb block the walk reads ({e})") from None

    def tree_holds(self, ends=None):
        """The holds of trees (hold_tree), [(the time.time() of the hold in
        whole seconds, the tree's CID, the entry's name)] oldest first: the
        entries of TREE_HOLD_FOLDER (files/mkdir of it with parents, then
        files/ls), each call within what is left of `ends` (_hold_call). An
        entry whose name is not <1 to 20 digits>-<a CID in
        canonical text> is listed with the time 0 and the CID None. The
        listing is the process's knowledge of the holds (_tree_holds_known).
        Raises what a call raises."""
        self._hold_call('files/mkdir', {'arg': TREE_HOLD_FOLDER, 'parents': 'true'}, ends)
        listed = self._hold_call('files/ls', {'arg': TREE_HOLD_FOLDER}, ends)
        holds = []
        for entry in (listed.get('Entries') or []) if isinstance(listed, dict) else []:
            name = str(entry.get('Name', ''))
            at, _, cid = name.partition('-')
            if re.fullmatch(r'[0-9]{1,20}', at) and canonical_cid(cid):
                holds.append((int(at), cid, name))
            else:
                holds.append((0, None, name))
        holds.sort(key=lambda hold: (hold[0], hold[2]))
        _tree_holds_known['holds'] = list(holds)
        return holds

    def _known_tree_holds(self, ends=None):
        """The holds as the process knows them (_tree_holds_known), listed
        in Kubo (tree_holds, within what is left of `ends`) before its first
        listing."""
        if _tree_holds_known['holds'] is None:
            return self.tree_holds(ends)
        return list(_tree_holds_known['holds'])

    def _tree_holds_taken(self, otherwise):
        """Whether _tree_holds_lock was taken, waited for at most
        TREE_HOLDS_PASS_SECONDS; where it was not, one line says so and
        `otherwise`, what the caller does then."""
        if _tree_holds_lock.acquire(timeout=TREE_HOLDS_PASS_SECONDS):
            return True
        self.logger.warning(f"The holds of trees were not free within {TREE_HOLDS_PASS_SECONDS} s: {otherwise}")
        return False

    def _end_tree_hold(self, name, why):
        """Ends the hold `name`, an entry of TREE_HOLD_FOLDER (files/rm,
        recursive and forced), logs it with `why` and forgets it
        (_tree_holds_known)."""
        self._hold_call('files/rm', {'arg': f'{TREE_HOLD_FOLDER}/{name}', 'recursive': 'true', 'force': 'true'})
        if _tree_holds_known['holds'] is not None:
            _tree_holds_known['holds'] = [hold for hold in _tree_holds_known['holds'] if hold[2] != name]
        self.logger.info(f"The hold {TREE_HOLD_FOLDER}/{name} ended: {why}")

    def _pass_tree_holds(self, new=None):
        """The one pass over the holds of trees, which bounds them, made
        under _tree_holds_lock, which the caller holds: before every garbage
        collection the agent asks (collect_garbage) and where a hold is made
        (hold_tree). Its listing and its measurements end by
        TREE_HOLDS_PASS_SECONDS in all where Kubo ends its calls at their
        time-out, and at most KUBO_ANSWER_MARGIN_SECONDS later (90 s) where
        Kubo gives no answer then, each call given what is left of it as
        Kubo's own time-out (at most TREE_HOLD_CALL_SECONDS; _hold_call,
        _walk_blocks). (1) The holds are listed in Kubo (tree_holds). (2) An
        entry whose name is no hold's, a hold past TREE_HOLD_SECONDS and a
        hold whose name states a time ahead of time.time() end. (3) The tree
        of each standing hold is measured by the walk of its blocks
        (local_size, which ends once the count passes TREE_HOLDS_MAX_BYTES),
        the newest first, with no count of an earlier pass, and a hold whose
        bytes are not read (the walk does not read the tree, or the bound
        ends before its turn or before its walk is done) ends. (4) A hold
        whose own tree passes
        TREE_HOLDS_MAX_BYTES ends. (5) The oldest end while more than
        TREE_HOLDS_MAX stand or the measured bytes pass TREE_HOLDS_MAX_BYTES
        together: once TREE_HOLDS_MAX trees are read, an older hold ends by
        this count whatever its bytes, with no measure of it. Where `new`, the
        CID of a tree to be held, is given, its own tree is measured first,
        and where its bytes are read and do not pass TREE_HOLDS_MAX_BYTES it
        counts as the newest hold (one less room for the others); its
        earlier holds end. The removals decided are then made, each one
        files/rm within TREE_HOLD_CALL_SECONDS, and at most
        KUBO_ANSWER_MARGIN_SECONDS later (90 s) where Kubo gives no answer
        then (_end_tree_hold), of
        TREE_HOLD_FOLDER/<name> for a name files/ls gave that is not empty:
        an entry whose name is empty is logged and passed over. The first
        removal that raises ends the pass; the holds it did not end are
        logged by name and stand to the next pass. Returns the local bytes of
        `new`'s tree where a hold of it is to be made (its bytes read,
        within TREE_HOLDS_MAX_BYTES, and every removal of the pass
        answered), None otherwise. Raises what the listing raises."""
        ends = time.monotonic() + TREE_HOLDS_PASS_SECONDS
        holds = self.tree_holds(ends)
        now = time.time()
        ending, standing = [], []
        for at, held, name in holds:
            if not name:
                self.logger.warning(f"An entry of {TREE_HOLD_FOLDER} has an empty name; it is passed over")
            elif held is None:
                ending.append((name, "its name is no hold's"))
            elif at > now:
                ending.append((name, "its name states a time ahead of the clock"))
            elif now - at >= TREE_HOLD_SECONDS:
                ending.append((name, f"it is older than {TREE_HOLD_SECONDS} s"))
            else:
                standing.append((at, held, name))
        size = None
        if new is not None:
            try:
                size = self.local_size(new, ends, TREE_HOLDS_MAX_BYTES)
            except Exception as e:
                self.logger.info(f"{new}: the tree's local bytes were not read ({e}); it is not held")
            if size is not None and size > TREE_HOLDS_MAX_BYTES:
                self.logger.info(f"{new}: the tree's {size} local bytes pass the holds' bound of "
                                 f"{TREE_HOLDS_MAX_BYTES} bytes; it is not held")
                size = None
        room = TREE_HOLDS_MAX - (0 if size is None else 1)
        # The standing holds whose trees were read, newest first, with their
        # bytes; the trees read, by CID.
        read, sizes = [], {}
        for at, held, name in reversed(standing):
            if held == new:
                ending.append((name, "a newer hold of its tree replaces it" if size is not None else
                               "its tree is not held anew"))
                continue
            if len(read) >= room:
                ending.append((name, f"the oldest of the holds, past their bound of {TREE_HOLDS_MAX} holds"))
                continue
            if held not in sizes:
                try:
                    sizes[held] = self.local_size(held, ends, TREE_HOLDS_MAX_BYTES)
                except Exception as e:
                    ending.append((name, f"its tree's local bytes were not read within the pass ({e})"))
                    continue
            if sizes[held] > TREE_HOLDS_MAX_BYTES:
                ending.append((name, f"its tree's {sizes[held]} local bytes pass the holds' bound of "
                                     f"{TREE_HOLDS_MAX_BYTES} bytes"))
                continue
            read.append((name, sizes[held]))
        total = (size or 0) + sum(count for _, count in read)
        while read and total > TREE_HOLDS_MAX_BYTES:
            name, count = read.pop()
            total -= count
            ending.append((name, f"the oldest of the holds, past their bound of {TREE_HOLDS_MAX_BYTES} bytes "
                                 f"together"))
        for index, (name, why) in enumerate(ending):
            try:
                self._end_tree_hold(name, why)
            except Exception as e:
                self.logger.warning(f"The hold {TREE_HOLD_FOLDER}/{name} was not ended ({e}); the holds "
                                    f"{', '.join(left for left, _ in ending[index:])} stand to the next pass")
                if size is not None:
                    self.logger.info(f"{new}: the tree is not held: the holds not ended count as standing")
                return None
        return size

    def hold_tree(self, cid):
        """Holds what the connected Kubo holds of the tree `cid`, whose fetch
        a deadline ended, for a later fetch of it, which then fetches only
        the blocks the hold kept: an MFS reference of its root in
        TREE_HOLD_FOLDER, named <time.time() in whole seconds>-<cid> (files/cp
        of /ipfs/<cid>, with parents, within TREE_HOLD_CALL_SECONDS), in
        place of the earlier holds of the tree. The pass over the holds
        (_pass_tree_holds) is made first, the new tree measured in it by the
        walk of its blocks (local_size) before the reference is made: no
        hold is made where the walk does not read the tree's own local
        bytes or they pass TREE_HOLDS_MAX_BYTES, or where a removal
        of the pass raised, and otherwise the pass has ended the oldest
        while the standing holds and the new one would pass TREE_HOLDS_MAX
        or TREE_HOLDS_MAX_BYTES; the standing holds are bounded whether a
        hold is made or not. No collection is held off. Under
        _tree_holds_lock, waited for at most TREE_HOLDS_PASS_SECONDS (no
        hold made where it does not come); the pass's listing and
        measurements end within TREE_HOLDS_PASS_SECONDS, and at most
        KUBO_ANSWER_MARGIN_SECONDS later (90 s) where Kubo gives no answer
        at its time-out, and each of its removals and the files/cp within
        TREE_HOLD_CALL_SECONDS and that margin (90 s). No call where no Kubo
        is connected. Returns whether the hold was made. Never raises: a
        step that fails is logged and ends the call."""
        if not self.connected:
            return False
        if not self._tree_holds_taken(f"{cid} is not held"):
            return False
        try:
            size = self._pass_tree_holds(cid)
            if size is None:
                return False
            at = int(time.time())
            name = f"{at}-{cid}"
            self._hold_call('files/cp', {'arg': [f'/ipfs/{cid}', f'{TREE_HOLD_FOLDER}/{name}'], 'parents': 'true'})
            _tree_holds_known['holds'] = sorted(_tree_holds_known['holds'] + [(at, cid, name)],
                                                key=lambda hold: (hold[0], hold[2]))
            self.logger.info(f"{cid}: the {size} bytes Kubo holds of the tree are held as "
                             f"{TREE_HOLD_FOLDER}/{name} for a later fetch of it")
            return True
        except Exception as e:
            self.logger.warning(f"{cid}: the hold of the tree was not made: {e}")
            return False
        finally:
            _tree_holds_lock.release()

    def release_tree_hold(self, cid):
        """Ends the holds of the tree `cid` at the end of a fetch of it
        (fetch_of), whatever the kind asked and whatever that end, but where
        that fetch made the tree's hold (hold_tree): the holds as the process
        knows them (_known_tree_holds), so that after the process's first
        listing a CID no hold names costs no call and takes no lock. Under
        _tree_holds_lock, waited for at most TREE_HOLDS_PASS_SECONDS (the
        holds stand to the next pass where it does not come), the listing
        within TREE_HOLDS_PASS_SECONDS from then and each removal within
        TREE_HOLD_CALL_SECONDS, each at most KUBO_ANSWER_MARGIN_SECONDS
        later (90 s) where Kubo gives no answer at its time-out; a hold
        whose removal raises stands to the next pass. No call where no Kubo
        is connected. Never raises: a failure is logged."""
        known = _tree_holds_known['holds']
        if known is not None and all(held != cid for _, held, _ in known):
            return
        if not self.connected or not self._tree_holds_taken(f"the holds of {cid} stand to the next pass"):
            return
        try:
            for at, held, name in self._known_tree_holds(time.monotonic() + TREE_HOLDS_PASS_SECONDS):
                if held == cid:
                    self._end_tree_hold(name, "a fetch of its tree ended")
        except Exception as e:
            self.logger.warning(f"{cid}: the holds of the tree were not read or ended; they stand to the next "
                                f"pass: {e}")
        finally:
            _tree_holds_lock.release()

    def _release_pin(self, cid):
        """Removes the pin of `cid`, which a fetch of the process made
        (fetch_of), with pin_rm. It stays where a pin cache of the process
        names the CID (the Storage's own, or a network's,
        ListCacheWithTimestamp.shared), whose retention unpins it. A
        removal that is not done is logged. A tree's hold (hold_tree) is an
        MFS reference, which keeps the tree's blocks whatever its pins."""
        if self.cache.contains(cid) or any(cache.contains(cid) for cache in _pin_caches_of_the_process()):
            self.logger.debug(f"{cid}: the pin a fetch made stays: a pin cache names it")
            return
        try:
            if self.pin_rm(cid):
                self.logger.info(f"{cid}: the pin this fetch made is removed; the fetch ended without the content")
            else:
                self.logger.warning(f"{cid}: the pin this fetch made stays: no IPFS connection to remove it")
        except Exception as e:
            self.logger.warning(f"{cid}: the pin this fetch made stays: {e}")

    def _post_download_processing(self, data, out_path):
        """Records the CID `data` the gateway served in the cache, first,
        and, with a Kubo connected, adds what was fetched to it unpinned
        (add_path) and then pins `data` (pin_add), the one CID of the fetch
        the agent pins and records. Where the add raises, the pin is not
        asked and the failure is logged; `data` stays recorded. A pin
        pin_add made no call for (no Kubo connected by then) is logged. The
        CID Kubo answers for the add is compared with `data`; where they
        differ and the pin of `data` was answered, that is logged once at
        debug level, and nothing is pinned for the add's CID. The add and the
        pin stand in one hold of the garbage collection (hold_collection),
        so no collection of the process takes the added blocks before the
        pin of `data` was asked."""
        self.cache.add(data)
        if self.connected:
            try:
                with hold_collection():
                    added = self.add_path(out_path)
                    pinned = self.pin_add(data)
                if not pinned:
                    self.logger.warning(f"{data} is not pinned after the gateway download: no IPFS connection")
                elif added != data:
                    self.logger.debug(f"{data}: Kubo's add of what the gateway served answered {added}, which is "
                                      f"not pinned; {data} is pinned")
            except Exception as e:
                self.logger.warning(f"Failed to add/pin after gateway download for {data}: {e}")

    def _download_from_local_ipfs(self, data, out_path, kind, deadline=None, limit=None):
        """Reads `data` from the connected Kubo with its plain `get` (a tar,
        no compression), the one call of `get` the agent makes, and unpacks
        the answer to `out_path` (unpack_archive, the caller expecting a
        `kind`). The get is asked over a requests.Session of this call
        alone, closed as this function ends, whatever the outcome. The get's
        connection is closed before the caller asks anything else: a call
        that raises (a time-out before a response among them) has it closed
        by urllib3 before requests raises; a read of the body that raises
        closes the response at once (_closing_reads), and a response's close
        closes its connection; the session's close closes what lies idle in
        its pool. Kubo's answer that is no whole archive of the kind
        asked, an error status among them whatever its text, raises
        BrokenAnswer (_kubo_get, _unpack_kubo_answer); a connection error or
        a timeout of the call (requests.ConnectionError, requests.Timeout)
        is raised as it is. Where `deadline` (time.monotonic()) is given, the
        call waits at most what is left of it for the connection and for the
        response, its body is read until the deadline alone (_closing_reads)
        and DeadlinePassed is raised once it has passed; `limit` bounds the
        bytes written (unpack_archive). Raises ValueError before it forms a
        path or asks Kubo when `data` is no CID in canonical text
        (require_cid)."""
        require_cid(data)
        session = requests.Session()
        try:
            # Kubo's plain `get`: a tar with no compression, measured on Kubo
            # 0.43.1 for directories (a CIDv0 tree of 1.1 GB, CIDv1 directory
            # blocks) and for files (one regular member named by the CID as
            # asked, for a raw leaf, a dag-pb CIDv1 and a CIDv0 file).
            resp = self._kubo_get(data, session, deadline)
            resp.raw.decode_content = False  # Ensure raw bytes
            self._unpack_kubo_answer(resp, _closing_reads(resp, deadline), data, out_path, kind, limit)
        finally:
            session.close()

    def _kubo_get(self, data, session, deadline=None):
        """Kubo's plain `get` of `data` over `session`, its answer streamed,
        the connection and the response waited for IPFS_TIMEOUT and at most
        what is left before `deadline` (time.monotonic(), None for none;
        DeadlinePassed where nothing is left). A response of an error status
        raises BrokenAnswer quoting Kubo's error: Kubo answered, and what it
        answers is no archive. A connection error or a timeout of the call,
        or of the read of an error status's text (requests.ConnectionError,
        requests.Timeout), is raised as it is."""
        timeout = None if deadline is None else min(self.ipfs_timeout, time_left(deadline, f"the get of {data}"))
        try:
            return self._api_call('get', params={'arg': data}, stream=True, session=session, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout):
            time_left(deadline, f"the get of {data}")
            raise
        except Exception as e:
            raise BrokenAnswer(f"Kubo answered the get of {data} with an error ({e})") from e

    def _unpack_kubo_answer(self, resp, chunks, data, out_path, kind, limit=None):
        """unpack_archive of `chunks`, the body of Kubo's answer `resp` for
        `data`, to `out_path`, its bytes bounded by `limit` where given;
        `resp` is closed on the way out. A refusal (ArchiveRefused, a
        BoundReached among them), a store that failed (AnswerNotStored) and
        BrokenAnswer are raised as they are, and so is DeadlinePassed. A
        read of the body that waited
        longer than its time-out once the response began (urllib3's
        ReadTimeoutError, a socket time-out) is raised as
        requests.exceptions.ReadTimeout, a time-out of the get after it was
        sent (_download_through_kubo). Any other exception of reading the
        body or unpacking it (a read that breaks after the response began, a
        MemoryError) is raised as BrokenAnswer: Kubo answered, and its
        answer is no whole archive."""
        try:
            unpack_archive(chunks, data, out_path, kind, self.logger, limit)
        except (ArchiveRefused, AnswerNotStored, BrokenAnswer):
            raise
        except (urllib3.exceptions.ReadTimeoutError, socket.timeout) as e:
            raise requests.exceptions.ReadTimeout(f"Kubo's answer for {data} waited longer than its time-out "
                                                  f"once it began ({e!r})") from e
        except Exception as e:
            raise BrokenAnswer(f"Kubo's answer for {data} was not read whole ({e!r})") from e
        finally:
            resp.close()

    def _handle_download_error(self, e, data, out_path):
        """Restarts a local IPFS daemon (restart_ipfs_service, at most one
        restart in IPFS_RESTART_COOLDOWN seconds for the process, the drain
        of pending pins and a garbage collection with it) after Kubo's `get`
        of `data` ended in a connection error or a time-out `e` and the
        daemon did not answer its probe (daemon_answers), then raises `e`; a
        remote daemon is not restarted."""
        self.logger.warning(f"Error while downloading file {data}: {e}")
        if "127.0.0.1" in self.client_connect_url:
            self.logger.warning("Restarting IPFS service")
            self.restart_ipfs_service()
        else:
            self.logger.warning("Please make sure your IPFS host is working properly")
        raise e

    def fetch_ipfs_content(self, cid, output, kind, tries=5, deadline=None, limit=None):
        """Fetch the CID `cid` from the IPFS gateway to the path `output`:
        for a file as for a directory, the gateway is asked for the plain tar
        archive (GET /ipfs/<cid>?format=tar), in at most `tries` tries
        (_http_request_with_retry), and no other page, its body
        streamed into a staging directory beside `output` and unpacked
        (unpack_archive), which judges the kind by the archive's first
        member: content of the other kind than `kind`, the caller's, raises
        ArchiveRefused before anything is renamed, and an answer that is no
        whole archive of the kind asked (a rendered page among them) raises
        BrokenAnswer. An answer of the media type of a symbolic link
        (refuse_symlink_answer) raises ArchiveRefused before any of its body
        is read. The gateway is asked for no content coding
        (Accept-Encoding: identity) and the body's raw bytes are written; an
        answer that states a content coding all the same raises
        BrokenAnswer before any of its body is read. A read of the body that
        raises closes the response at once (_closing_reads); the response is
        closed on the way out. `deadline` (time.monotonic(), None for none)
        bounds the tries, the waits between them and each try's wait for
        the connection and the response by what is left of it, and the body
        is read until it alone (_closing_reads), DeadlinePassed raised once
        it has passed; `limit` (FetchLimit) bounds the bytes written
        (unpack_archive). Raises ValueError before it forms a path or a URL
        when `cid` is no CID in canonical text (require_cid)."""
        require_cid(cid)
        resp = self._http_request_with_retry("get", f"{self.gateway}/ipfs/{cid}?format=tar", max_retries=tries,
                                             deadline=deadline, stream=True, timeout=60,
                                             headers={'Accept-Encoding': 'identity'})
        try:
            resp.raise_for_status()
            refuse_symlink_answer(cid, resp)
            coding = resp.headers.get('Content-Encoding')
            if coding and coding.strip().lower() != 'identity':
                raise BrokenAnswer(f"the gateway's answer for {cid} states the content coding {coding[:40]!r}, "
                                   f"where none was asked")
            resp.raw.decode_content = False
            os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
            unpack_archive(_closing_reads(resp, deadline), cid, output, kind, self.logger, limit)
        finally:
            resp.close()
        self.logger.debug(f"Downloaded {output} from the gateway")

    # What add_bytes_raw passes to Kubo's add: the parameters unixfs_cid()
    # computes the CID for.
    RAW_ADD_PARAMS = {'cid-version': '1', 'raw-leaves': 'true', 'chunker': f'size-{BLOCK_SIZE}'}

    @staticmethod
    def cidv1_raw(content_bytes):
        """CIDv1/raw/sha2-256 for `content_bytes`, computed locally.

        Layout: 'b' + base32( 0x01 0x55 0x12 0x20 || sha256(content) )
                        CIDv1  raw  sha256  32 bytes

        The CID add_bytes_raw stores content of up to BLOCK_SIZE bytes under.
        """
        return _cid_b32(_pb_raw_cid(content_bytes))

    @staticmethod
    def cid_of(content_bytes):
        """The CID add_bytes_raw stores `content_bytes` under, computed locally
        (unixfs_cid)."""
        return unixfs_cid(content_bytes)

    def pin_bytes_deferred(self, content_bytes, name='blob', attempts=10, delay=30):
        """Pin `content_bytes` in the background: its CID is computed locally
        (cid_of) and returned at once, the bytes are spooled under it
        (_spool_pending_pin), and the add and pin run on the executor,
        `attempts` times `delay` seconds apart. The pin cache names the CID
        once Kubo answered the add with it, the bytes stored and pinned; an
        attempt holds the CID among the fetches of the process (fetch_of)
        from before the add until that record, so the release of a pin a
        fetch of it made, which spares a CID a pin cache names, waits for the
        record. The spool is removed only once a write of the pin cache's
        file that holds the record has ended (add_written). An add that
        answers another CID leaves the spool and has that CID's pin removed
        (_unpin_stray_add). A spool whose pin does not land stays for
        drain_pending_pins. Never raises."""
        cid = self.cid_of(content_bytes)
        # Spooled before the pin is queued: the bytes outlive the process, and
        # drain_pending_pins pins them after a restart.
        self._spool_pending_pin(cid, content_bytes, name)
        return self._pin_in_background(cid, lambda: self.add_bytes_raw(content_bytes, name=name), name, attempts,
                                       delay)

    def pin_file_deferred(self, path, name='blob', attempts=10, delay=30):
        """pin_bytes_deferred of the bytes of the file `path`, never held
        whole: the CID computed one block at a time (unixfs_file_cid), the
        file copied into the spool, and the add's body read from the spool
        (add_file_raw), or from `path` where the copy failed."""
        cid = unixfs_file_cid(path)
        spool = self._spool_pending_file(cid, path, name)
        return self._pin_in_background(
            cid, lambda: self.add_file_raw(spool if spool is not None and os.path.exists(spool) else path, name=name),
            name, attempts, delay)

    def _pin_in_background(self, cid, add, name, attempts, delay, spool=None):
        """Queues on the executor the add and pin of `cid` (`add`, a call
        that answers the CID Kubo stored) and its record, as
        pin_bytes_deferred describes, and returns `cid`. Where `spool`, the
        one file `add` reads, is given, it is read before each attempt and
        after an attempt whose add raised; where it is gone the work ends
        there (_spool_gone): no further attempt, no connect, and the
        Storage's connection left as it is. Never raises."""
        def _work():
            for attempt in range(attempts):
                if spool is not None and self._spool_gone(cid, spool, name):
                    return
                try:
                    # add_bytes_raw raises off self.connected without calling
                    # the API; the connection is re-established first.
                    if not self.connected:
                        if self.connect():
                            self.connected = True
                        else:
                            raise Exception("Failed to connect to IPFS for background pin")
                    with self.fetch_of(cid):
                        stored = add()
                        written = stored == cid and self.cache.add_written(cid)
                    if written:
                        self._unspool_pending_pin(cid)
                        self.logger.info(f"Pinned {name} -> {cid} (background)")
                        self.provide(cid)
                        return
                    if stored == cid:
                        # Pinned and recorded, the record in no written file:
                        # the spool stays for drain_pending_pins.
                        self.logger.warning(f"Background pin of {name} ({cid}): its record was not written; "
                                            f"the spool stays")
                        return
                    # The spool is kept: the bytes are not pinned under the
                    # CID the caller published.
                    self.logger.warning(
                        f"Background pin of {name}: IPFS stored {stored}, expected {cid}")
                    self._unpin_stray_add(stored)
                    return
                except Exception as e:
                    if spool is not None and self._spool_gone(cid, spool, name):
                        return
                    self.logger.warning(
                        f"Background pin attempt {attempt + 1}/{attempts} for {name} failed: {e}")
                    # The next attempt reconnects first.
                    self.connected = False
                    time.sleep(delay)
            # The spool stays on disk: drain_pending_pins picks it up on the
            # next cycle or after a restart.
            self.logger.error(
                f"Background pin of {name} ({cid}) failed after {attempts} attempts; "
                f"queued for retry")

        try:
            self.executor.submit(_work)
        except Exception as e:
            # The caller keeps its CID; the spool holds the bytes for
            # drain_pending_pins.
            self.logger.warning(f"Could not queue background pin for {name}: {e}")
        return cid

    def _spool_gone(self, cid, spool, name):
        """Whether `spool`, the spool of the queued pin of `cid`, is gone.
        Where it is, one line says why: at info level where a pin cache of
        the process names `cid` (the Storage's own or a network's, as
        _release_pin reads them), whose record a drain_pending_pins of the
        folder made after its add; at error level, naming `cid`, where none
        names it: its bytes stand in no spool."""
        if os.path.exists(spool):
            return False
        if self.cache.contains(cid) or any(cache.contains(cid) for cache in _pin_caches_of_the_process()):
            self.logger.info(f"{name} ({cid}): its spool's pin was recorded by another add; its queued pin ends")
        else:
            self.logger.error(f"{name} ({cid}): its bytes stand in no spool and no pin cache names it; its queued "
                              f"pin ends")
        return True

    def _pending_pin_dir(self):
        d = os.path.join(self.target, 'pending_pins')
        os.makedirs(d, exist_ok=True)
        return d

    def _spool_pending_pin(self, cid, content_bytes, name):
        """Write `content_bytes` under `cid` in the pending-pins directory, its
        `name` beside it, through a temporary file and a rename, so no partly
        written blob is filed under the CID. Nothing is written when `cid` is
        spooled already. Never raises."""
        try:
            path = os.path.join(self._pending_pin_dir(), cid)
            if os.path.exists(path):
                return
            tmp = f"{path}.tmp"
            with open(tmp, 'wb') as f:
                f.write(content_bytes)
            os.replace(tmp, path)
            meta = os.path.join(self._pending_pin_dir(), f"{cid}.name")
            with open(meta, 'w') as f:
                f.write(name)
        except Exception as e:
            # Not raised: the queued attempts still run; only a restart before
            # one lands loses the pin.
            self.logger.warning(f"Could not spool pending pin for {name} ({cid}): {e}")

    def _spool_pending_file(self, cid, path, name):
        """_spool_pending_pin of the bytes of the file `path`, copied in
        blocks (shutil.copyfile) through a temporary file and a rename; the
        spool's path, or None where it could not be written. Never raises."""
        try:
            spool = os.path.join(self._pending_pin_dir(), cid)
            if not os.path.exists(spool):
                shutil.copyfile(path, f"{spool}.tmp")
                os.replace(f"{spool}.tmp", spool)
                with open(f"{spool}.name", 'w') as f:
                    f.write(name)
            return spool
        except Exception as e:
            self.logger.warning(f"Could not spool pending pin for {name} ({cid}): {e}")
            return None

    @contextlib.contextmanager
    def spooled_read(self):
        """A new empty file in the spool's directory (_pending_pin_dir),
        named SPOOL_READ_PREFIX, a random part and SPOOL_READ_SUFFIX, for the
        caller to write an object into and pin_spooled_read to file under
        its CID. The file is one of the process's reads under way
        (_spool_reads) while the block runs, and is removed at the block's
        end where it was not filed."""
        with _spool_reads_lock:
            descriptor, path = tempfile.mkstemp(prefix=SPOOL_READ_PREFIX, suffix=SPOOL_READ_SUFFIX,
                                                dir=self._pending_pin_dir())
            os.close(descriptor)
            path = os.path.abspath(path)
            _spool_reads.add(path)
        try:
            yield path
        finally:
            with _spool_reads_lock:
                _spool_reads.discard(path)
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
                except OSError as e:
                    self.logger.warning(f"Could not remove the spool's read {os.path.basename(path)}: {e}")

    def pin_spooled_read(self, path, name, attempts=10, delay=30):
        """Files the file `path` of spooled_read under its CID
        (unixfs_file_cid, one block at a time) in the spool, by a rename,
        with `name` beside it, and queues its add and pin as
        pin_bytes_deferred does (_pin_in_background, the add's body read
        from the spool, which the work reads before each attempt: a spool a
        drain took ends it); returns the CID. A read the rename filed is
        queued and its CID answered where the write of its name raises: a
        drain logs such a spool by its CID. Where the spool holds the CID
        already, `path` is removed (left to spooled_read's end where the
        removal raises) and nothing is queued: that spool waits for its own
        queued pin of this process, or, where none is queued or its
        attempts have ended, for the next drain_pending_pins. None, the file
        left to spooled_read's end, only where the read was not filed: its
        CID was not computed, or the rename raised. Never raises."""
        try:
            cid = unixfs_file_cid(path)
            spool = os.path.join(self._pending_pin_dir(), cid)
            with _spool_reads_lock:
                if os.path.exists(spool):
                    with contextlib.suppress(OSError):
                        os.remove(path)
                    return cid
                os.replace(path, spool)
        except Exception as e:
            self.logger.warning(f"Could not file the read of {name} in the spool of pending pins: {e}")
            return None
        try:
            with open(f"{spool}.name", 'w') as f:
                f.write(name)
        except Exception as e:
            self.logger.warning(f"{name} ({cid}) is filed in the spool of pending pins and its pin queued; its name "
                                f"was not written beside it: {e}")
        return self._pin_in_background(cid, lambda: self.add_file_raw(spool, name=name), name, attempts, delay,
                                       spool=spool)

    def _remove_stopped_reads(self, directory):
        """Removes each file of `directory` named SPOOL_READ_PREFIX ...
        SPOOL_READ_SUFFIX that no read of this process is writing
        (_spool_reads): the reads a stopped process left. Never raises."""
        with _spool_reads_lock:
            try:
                names = os.listdir(directory)
            except OSError as e:
                self.logger.warning(f"Could not list the spool of pending pins: {e}")
                return
            for name in names:
                path = os.path.abspath(os.path.join(directory, name))
                if not name.startswith(SPOOL_READ_PREFIX) or not name.endswith(SPOOL_READ_SUFFIX) or \
                        path in _spool_reads:
                    continue
                try:
                    os.remove(path)
                    self.logger.info(f"Removed {name} of the spool of pending pins: no read of this process "
                                     f"writes it")
                except OSError as e:
                    self.logger.warning(f"Could not remove {name} of the spool of pending pins: {e}")

    def _unspool_pending_pin(self, cid):
        for suffix in ('', '.name', '.tmp'):
            try:
                os.remove(os.path.join(self._pending_pin_dir(), f"{cid}{suffix}"))
            except FileNotFoundError:
                pass
            except Exception as e:
                self.logger.warning(f"Could not clear spooled pin {cid}{suffix}: {e}")

    def drain_pending_pins(self, limit=25):
        """Add and pin up to `limit` of the spooled pins (_spool_pending_pin)
        and return how many landed, each spool read from disk one block at a
        time (unixfs_file_cid, add_file_raw); a spool whose CID the pin cache
        names in memory is not added again: it goes once a write of the
        cache's file holds the record, and is passed over otherwise. A spool
        whose bytes do not hash to the
        CID it is filed under is discarded. Returns 0 when no Kubo answers; the
        first failed add ends the pass and marks the client disconnected.
        Each add holds its CID among the fetches of the process (fetch_of)
        until the pin cache names it, and its spool is removed only once a
        write of the pin cache's file that holds the record has ended, as
        pin_bytes_deferred's is; an add that answers another CID has that
        CID's pin removed (_unpin_stray_add). Before the spools are listed,
        the files of spooled_read that no read of this process is writing
        are removed (_remove_stopped_reads); no such file is taken for a
        spool."""
        try:
            d = self._pending_pin_dir()
            self._remove_stopped_reads(d)
            names = [n for n in os.listdir(d)
                     if not n.endswith('.name') and not n.endswith('.tmp') and not n.endswith(SPOOL_READ_SUFFIX)]
        except Exception as e:
            self.logger.warning(f"Could not list pending pins: {e}")
            return 0
        # A spool whose CID the pin cache names in memory was added and
        # recorded, and waits for a write of the cache's file that holds the
        # record: that write is asked again (add_written) and the spool goes
        # once it ends; where it does not (a held file writes none), the
        # spool is passed over, so that the spools after it are drained.
        recorded = [n for n in names if self.cache.contains(n)]
        names = [n for n in names if n not in recorded]
        for cid in recorded:
            if self.cache.add_written(cid):
                self._unspool_pending_pin(cid)
        if not names:
            return 0
        if not self.connected:
            if self.connect():
                self.connected = True
            else:
                self.logger.info(
                    f"{len(names)} pin(s) still queued; IPFS unreachable, will retry")
                return 0
        done = 0
        for cid in names[:limit]:
            path = os.path.join(d, cid)
            try:
                content_cid = unixfs_file_cid(path)
            except Exception as e:
                self.logger.warning(f"Could not read spooled pin {cid}: {e}")
                continue
            if content_cid != cid:
                self.logger.error(
                    f"Spooled content for {cid} does not hash to its CID; discarding")
                self._unspool_pending_pin(cid)
                continue
            try:
                label = cid
                meta = os.path.join(d, f"{cid}.name")
                if os.path.exists(meta):
                    with open(meta) as f:
                        label = f.read().strip() or cid
                with self.fetch_of(cid):
                    stored = self.add_file_raw(path, name=label)
                    written = stored == cid and self.cache.add_written(cid)
                if written:
                    self._unspool_pending_pin(cid)
                    self.logger.info(f"Pinned queued {label} -> {cid}")
                    self.provide(cid)
                    done += 1
                elif stored == cid:
                    self.logger.warning(f"Queued pin {label} ({cid}): its record was not written; the spool stays")
                else:
                    self.logger.warning(
                        f"Queued pin {label}: IPFS stored {stored}, expected {cid}")
                    self._unpin_stray_add(stored)
            except Exception as e:
                self.logger.warning(f"Queued pin {cid} failed: {e}")
                self.connected = False
                break
        return done

    def _unpin_stray_add(self, stored):
        """Removes the pin of `stored`, a CID an add with pin=true
        (add_bytes_raw) answered in place of the one computed for its bytes,
        unless a pin cache of the process names it or a holder of the
        process holds it (Storage.fetch_of), so every pin the add made is
        named or removed. Nothing is done for an answer that is no CID in
        canonical text; a removal that fails is logged."""
        if not canonical_cid(stored):
            return
        with _fetches_holding_changed:
            held = stored in _fetches_holding or stored in _releases_in_flight
        if held or self.cache.contains(stored) or any(cache.contains(stored) for cache in _pin_caches_of_the_process()):
            return
        try:
            if self.pin_rm(stored):
                self.logger.info(f"{stored}: the pin of an add that answered it in place of the computed CID is "
                                 f"removed")
        except Exception as e:
            self.logger.warning(f"{stored}: the pin of an add that answered it in place of the computed CID "
                                f"stays: {e}")

    def add_bytes_raw(self, content_bytes, name='blob'):
        """Add `content_bytes` to the connected Kubo with RAW_ADD_PARAMS,
        pinned, and return the CID it reports: the one unixfs_cid computes
        from the bytes alone, as the enclaves and the runners do. Raises when
        no Kubo is connected; None when the add response carries no Hash."""
        if not self.connected:
            raise Exception("Not connected")
        files = {'file': (name, content_bytes)}
        resp = self._api_call('add', params={**self.RAW_ADD_PARAMS, 'pin': 'true'}, files=files)
        return self._added_hash(resp, name)

    def add_file_raw(self, path, name='blob'):
        """add_bytes_raw of the bytes of the file `path`, the body read from
        disk while it is sent (AddBody: blocks of at most ADD_READ_BYTES)."""
        if not self.connected:
            raise Exception("Not connected")
        boundary = choose_boundary()
        resp = self._api_call('add', params={**self.RAW_ADD_PARAMS, 'pin': 'true'},
                              data=AddBody([(name, path, os.path.getsize(path))], boundary),
                              headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
        return self._added_hash(resp, name)

    def _added_hash(self, resp, name):
        """The Hash of the last line of an `add` response, or None."""
        try:
            if isinstance(resp, str):
                resp = json.loads(resp.strip().split('\n')[-1])
            return resp.get('Hash')
        except Exception as e:
            self.logger.warning(f"Could not parse add response for {name}: {e}")
            return None

    def add_path(self, path):
        """Adds the file or the directory `path` to the connected Kubo (`add`
        with pin=false and no other parameter: measured on Kubo 0.43.1, on
        a repository made with the test profile, for a directory of two
        files, Kubo stores the blocks and pins nothing, where a plain add of
        a file answers a CIDv0 and pins it recursively) and returns the Hash
        of the answer's last
        line. The body is the multipart form of the files, a file named by
        its base name and a directory's files by <directory name>/<path
        below it> in os.walk's order, which AddBody reads from disk while it
        is sent: one file open at a time and blocks of at most
        ADD_READ_BYTES, so what is held in memory does not grow with what is
        added. A directory that holds no file is asked with no body. Raises
        when no Kubo is connected."""
        if not self.connected:
            raise Exception("Not connected")
        params = {'pin': 'false'}
        if os.path.isfile(path):
            files = [(os.path.basename(path), path, os.path.getsize(path))]
        elif os.path.isdir(path):
            files = []
            base_dir = os.path.basename(path)
            for root, _, fnames in os.walk(path):
                for fname in fnames:
                    fullp = os.path.join(root, fname)
                    relp = os.path.relpath(fullp, path)
                    files.append((f"{base_dir}/{relp}", fullp, os.path.getsize(fullp)))
        else:
            raise ValueError(f"Path {path} is neither file nor directory")
        if files:
            boundary = choose_boundary()
            resp = self._api_call('add', params=params, data=AddBody(files, boundary),
                                  headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
        else:
            resp = self._api_call('add', params=params)

        # Parse if newline-separated JSON string
        if isinstance(resp, str):
            lines = resp.strip().split('\n')
            parsed = []
            for line in lines:
                if line.strip():
                    try:
                        parsed.append(json.loads(line))
                    except json.JSONDecodeError:
                        self.logger.warning(f"Failed to parse JSON line: {line}")
            resp = parsed if len(parsed) > 1 else parsed[0] if parsed else {}

        if isinstance(resp, list):
            return resp[-1]['Hash']
        else:
            return resp['Hash']

    # Self-heal of the local daemon, run before a swarm fetch and after a failed
    # pin. The configured swarm peers are kept on a TCP or QUIC connection: a
    # connection relayed through a circuit is limited and bitswap opens no
    # stream over it, and a connection over a browser transport (webrtc-direct,
    # webtransport) is replaced by a TCP or QUIC one. `swarm connect` reports
    # success as soon as any connection to the peer exists and Kubo's peering
    # service keeps whichever connection it has, so the heal reads swarm/peers,
    # closes indirect connections beside a direct one, redials a peer whose
    # connections are all indirect and, after a failed pin, one whose direct
    # connection neither receives nor answers a ping. A peer with no connection
    # at all is left to the peering service, which redials it on its own, until
    # a pin fails. Redials are rate-limited per peer; detection never is.

    @staticmethod
    def _is_direct_addr(addr):
        """True for a TCP or QUIC connection: not relayed through a circuit and
        not over a browser transport (webrtc-direct, webtransport). swarm/peers
        reports resolved ip4/ip6 addresses; a relayed one ends in
        /p2p/<relay>/p2p-circuit."""
        return not any(t in addr for t in ('/p2p-circuit', '/webrtc-direct', '/webtransport'))

    def _peer_conns(self, peer_ids):
        """{peer id: [Addr, ...]} of the open connections to the given peers,
        one entry per connection as swarm/peers lists them; Addr is the remote
        multiaddr without the /p2p/<id> suffix."""
        conns = {}
        for p in self._api_call('swarm/peers', timeout=10).get('Peers') or []:
            if p.get('Peer') in peer_ids:
                conns.setdefault(p['Peer'], []).append(p.get('Addr', ''))
        return conns

    def _close_conns(self, pid, addrs):
        """Close the listed connections to the peer one at a time. swarm/disconnect
        with a full multiaddr closes the connection whose remote multiaddr
        equals it, limited or not; a per-address failure is reported inside
        Strings with HTTP 200."""
        for addr in addrs:
            try:
                reply = self._api_call('swarm/disconnect', params={'arg': f'{addr}/p2p/{pid}'}, timeout=10)
                strings = reply.get('Strings', []) if isinstance(reply, dict) else [str(reply)]
                if any('success' in s for s in strings):
                    self.logger.info(f"ipfs-heal[transport] {pid}: closed {addr}")
                else:
                    self.logger.debug(f"ipfs-heal[transport] {pid}: swarm/disconnect {addr}: {strings}")
            except Exception as e:
                self.logger.debug(f"ipfs-heal[transport] {pid}: swarm/disconnect {addr}: {e}")

    def _peer_is_dead(self, pid):
        """True when nothing has been received from the peer lately and a ping
        gets no pong. stats/bw RateIn is the decaying average of the bytes
        received from the peer over every protocol, so a non-zero value means
        bytes arrived within roughly the last half minute and the peer is kept
        without a ping. A pong is a ping line with Success true and Time > 0;
        the leading 'PING <id>.' line also carries Success true, with Time 0.
        An unparseable ping reply counts as alive."""
        try:
            if float(self._api_call('stats/bw', params={'peer': pid}, timeout=10).get('RateIn', 0)) > 0:
                return False
        except Exception as e:
            self.logger.debug(f"ipfs-heal[transport] {pid}: stats/bw: {e}")
        try:
            reply = self._api_call('ping', params={'arg': pid, 'count': '1'}, timeout=15)
        except Exception as e:
            self.logger.debug(f"ipfs-heal[transport] {pid}: ping: {e}")
            return True
        try:
            lines = [reply] if isinstance(reply, dict) else [json.loads(l) for l in str(reply).splitlines() if l.strip()]
        except ValueError:
            self.logger.warning(f"ipfs-heal[transport] {pid}: unparseable ping reply: {reply!r}")
            return False
        return not any(l.get('Success') and int(l.get('Time') or 0) > 0 for l in lines)

    @staticmethod
    def _redial_candidates(pid, addrs):
        """The configured multiaddrs of the peer plus the udp/<port>/quic-v1 twin
        of each tcp address. All are passed to one swarm/connect, which dials
        them together with the peerstore's addresses: quic-v1 at once, tcp
        250 ms later, relay 500 ms later (go-libp2p's default dial ranker)."""
        candidates = list(addrs)
        for addr in addrs:
            m = re.match(r'^(.*)/tcp/(\d+)/p2p/[^/]+$', addr)
            if m:
                twin = f'{m.group(1)}/udp/{m.group(2)}/quic-v1/p2p/{pid}'
                if twin not in candidates:
                    candidates.append(twin)
        return candidates

    @staticmethod
    def _redial_recent(pid):
        """True while the last redial of the peer is within its cooldown."""
        return time.time() - _ipfs_last_redial.get(pid, 0.0) < _ipfs_redial_cooldown.get(pid, IPFS_HEAL_COOLDOWN)

    @staticmethod
    def _claim_redial(pid):
        """Stamp a redial of the peer now; False when one is within its cooldown."""
        with _ipfs_heal_lock:
            if Storage._redial_recent(pid):
                return False
            _ipfs_last_redial[pid] = time.time()
            return True

    @staticmethod
    def _settle_redial(pid, ok):
        """Reset the peer's cooldown to IPFS_HEAL_COOLDOWN on success; double it
        up to IPFS_HEAL_MAX_COOLDOWN on failure. Returns the new cooldown."""
        with _ipfs_heal_lock:
            current = _ipfs_redial_cooldown.get(pid, IPFS_HEAL_COOLDOWN)
            _ipfs_redial_cooldown[pid] = IPFS_HEAL_COOLDOWN if ok else min(2 * current, IPFS_HEAL_MAX_COOLDOWN)
            return _ipfs_redial_cooldown[pid]

    def _redial_provider(self, pid, candidates):
        """Close every connection to the peer and dial the candidates. host.Connect
        returns without dialing while any non-limited connection exists, and the
        swarm reuses an existing limited connection, so the peer must be fully
        disconnected first. 'connect ... success' only means some connection
        exists; swarm/peers is re-read and a direct address is required. Indirect
        connections that completed alongside the direct one are closed.
        Returns True when the peer ends with a direct connection."""
        current = self._peer_conns([pid]).get(pid, [])
        self._close_conns(pid, current)
        if current:
            try:
                self._api_call('swarm/disconnect', params={'arg': f'/p2p/{pid}'}, timeout=10)
            except Exception as e:
                self.logger.debug(f"ipfs-heal[transport] {pid}: swarm/disconnect /p2p/{pid}: {e}")
        try:
            self._api_call('swarm/connect', params={'arg': candidates, 'timeout': '10s'}, timeout=15)
        except Exception as e:
            self.logger.warning(f"ipfs-heal[transport] {pid}: swarm/connect {candidates} failed: {e}")
            return False
        now = self._peer_conns([pid]).get(pid, [])
        direct = [a for a in now if self._is_direct_addr(a)]
        if not direct:
            self.logger.warning(f"ipfs-heal[transport] {pid}: no direct connection after redial ({now or 'not connected'})")
            return False
        self._close_conns(pid, [a for a in now if a not in direct])
        self.logger.info(f"ipfs-heal[transport] {pid}: connected via {direct}")
        return True

    def _check_provider(self, pid, addrs, have, suspect):
        """One peer: keep a direct connection and close the indirect ones beside
        it; redial when every connection is indirect, when the direct one is
        dead (suspect=True), or when there is none and a pin just failed
        (suspect=True). One redial per peer per cooldown."""
        direct = [a for a in have if self._is_direct_addr(a)]
        if direct:
            self._close_conns(pid, [a for a in have if a not in direct])
            if not suspect or self._redial_recent(pid) or not self._peer_is_dead(pid):
                return
            reason = f"direct connection {direct} is dead"
        elif have:
            reason = f"no direct connection ({have})"
        elif suspect:
            reason = "not connected"
        else:
            return
        if not self._claim_redial(pid):
            self.logger.debug(f"ipfs-heal[transport] {pid}: {reason}; redialed within cooldown, skipping")
            return
        candidates = self._redial_candidates(pid, addrs)
        self.logger.warning(f"ipfs-heal[transport] {pid}: {reason}; redialing {candidates}")
        ok = False
        try:
            ok = self._redial_provider(pid, candidates)
        except Exception as e:
            self.logger.warning(f"ipfs-heal[transport] {pid}: redial failed: {e}")
        cooldown = self._settle_redial(pid, ok)
        if cooldown != IPFS_HEAL_COOLDOWN:
            self.logger.info(f"ipfs-heal[transport] {pid}: next redial no sooner than {cooldown}s")

    def _ensure_provider_path(self, suspect=False):
        """Keep every configured swarm peer on a direct connection: indirect
        connections beside a direct one are closed and a peer whose connections
        are all indirect is redialed. With suspect=True (a pin just failed) a
        direct connection is kept only while _peer_is_dead says it answers, and
        a peer with no connection is redialed too; otherwise that peer is left
        to the peering service. Skipped for a remote daemon and within
        IPFS_RESTART_COOLDOWN of a daemon restart, while the peering service is
        redialing on its own. Never raises."""
        if "127.0.0.1" not in self.client_connect_url:
            return
        if time.monotonic() - _ipfs_last_restart[0] < IPFS_RESTART_COOLDOWN:
            return
        try:
            peers = self._swarm_peers()
            conns = self._peer_conns(peers)
        except Exception as e:
            self.logger.warning(f"ipfs-heal[transport] swarm/peers failed: {e}")
            return
        # The suspect redial of an unconnected peer applies to the configured
        # providers only: a validator's IPFS peer from chain is dialed by the
        # peering service, and one that is unreachable must not cost a redial
        # attempt on every failed pin.
        configured = set(self._group_by_peer(self._swarm_addrs()))
        for pid, addrs in peers.items():
            try:
                self._check_provider(pid, addrs, conns.get(pid, []), suspect and pid in configured)
            except Exception as e:
                self.logger.warning(f"ipfs-heal[transport] {pid}: check failed: {e}")

    @staticmethod
    def _parse_byte_size(text):
        """Bytes for a Kubo size string such as '10GB', '512MiB' or '12345':
        decimal multipliers for K/M/G/T/P, binary for the Ki/Mi/Gi/Ti/Pi forms,
        as Kubo parses Datastore.StorageMax."""
        m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*([KMGTP]?)(i?)B?\s*', str(text), re.IGNORECASE)
        if not m:
            raise ValueError(f"Invalid size: {text!r}")
        number, prefix, binary = m.groups()
        exponent = 'KMGTP'.index(prefix.upper()) + 1 if prefix else 0
        return int(float(number) * (1024 if binary else 1000) ** exponent)

    def _ensure_storage_max(self):
        """Raise Datastore.StorageMax to the IPFS_STORAGE_MAX floor (default
        10GB) when it is below it; a higher value is kept. Kubo reads the cap
        only when started with --enable-gc, as the input of its periodic
        garbage collector; repo/stat reports it either way. The read, compare
        and write run under _ipfs_storage_lock so two Storage instances cannot
        lower each other's value. Never raises."""
        if "127.0.0.1" not in self.client_connect_url:
            return
        with _ipfs_storage_lock:
            try:
                stat = self._api_call('repo/stat', params={'size-only': 'true'}, timeout=10)
                cap = int(stat['StorageMax'])
                floor_text = os.environ.get('IPFS_STORAGE_MAX', '10GB')
                floor = self._parse_byte_size(floor_text)
                if cap >= floor:
                    self.logger.debug(f"ipfs-heal[storage] Datastore.StorageMax {cap} kept (floor {floor})")
                    return
                self._api_call('config', params={'arg': ['Datastore.StorageMax', floor_text]}, timeout=10)
                self.logger.info(f"ipfs-heal[storage] Datastore.StorageMax raised {cap} -> {floor_text}")
            except Exception as e:
                self.logger.warning(f"ipfs-heal[storage] Datastore.StorageMax check failed: {e}")

    def restart_ipfs_service(self):
        """Restarts the local IPFS daemon with `systemctl restart ipfs`,
        unless one was restarted less than IPFS_RESTART_COOLDOWN seconds
        ago by time.monotonic(), and reconnects (connect with
        restart=False, which asks no restart); once connected after a
        restart this call made, the spooled pins are added
        (drain_pending_pins) before a garbage collection
        (collect_garbage, held off as the cleanup's is and bounded in
        all), which collects unpinned blocks; what the drain or the
        collection raises is logged, not raised; a reconnect within the
        cooldown drains and collects nothing. One daemon is shared by every
        network thread, and its restart ends every other thread's call in
        flight (a reset or a closed connection) and refuses a new one until
        the daemon is up: _ipfs_restart_lock serializes the
        decision, the stamp of the restart's time and the command, and no
        call to Kubo's API is made while it is held. A thread waits for the
        lock at most IPFS_RESTART_LOCK_WAIT_SECONDS; one that does not get it
        goes on as after a restart that did not bring the daemon back: it is
        marked not connected, and nothing more is asked. The command is
        ended after IPFS_RESTART_COMMAND_SECONDS, which ends the systemctl
        process and not the unit's job in systemd; a command that fails or
        is ended is logged, the time stamped as a restart's when it ends,
        and nothing more is asked. After a command that was ended, the next
        decision reads the unit's ActiveState (unit_state) first and issues
        no command while it is one of IPFS_UNIT_IN_PROGRESS or is not read:
        that decision is stamped as a restart's, and the reconnect follows
        as within the cooldown."""
        if not _ipfs_restart_lock.acquire(timeout=IPFS_RESTART_LOCK_WAIT_SECONDS):
            self.logger.warning(f"IPFS restart: the restart of another thread held the lock for more than "
                                f"{IPFS_RESTART_LOCK_WAIT_SECONDS} s; IPFS is taken as not answering")
            self.connected = False
            return
        try:
            since = time.monotonic() - _ipfs_last_restart[0]
            restarted = since >= IPFS_RESTART_COOLDOWN
            if restarted and _ipfs_restart_ended[0]:
                state = self.unit_state()
                if state is None or state in IPFS_UNIT_IN_PROGRESS:
                    restarted = False
                    _ipfs_last_restart[0] = time.monotonic()
                    self.logger.warning(f"IPFS restart: the last restart command was ended at its bound and the "
                                        f"unit's ActiveState is {state or 'not read'}; no command is issued")
                else:
                    _ipfs_restart_ended[0] = False
            if restarted:
                _ipfs_last_restart[0] = time.monotonic()
                try:
                    subprocess.run(['systemctl', 'restart', 'ipfs'], check=True, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, timeout=IPFS_RESTART_COMMAND_SECONDS)
                except subprocess.CalledProcessError as e:
                    self.logger.warning(f"Failed to restart local IPFS service. Error: {e.stderr.decode().strip()}")
                    return
                except subprocess.TimeoutExpired:
                    _ipfs_restart_ended[0] = True
                    self.logger.warning(f"Failed to restart local IPFS service: systemctl ran for more than "
                                        f"{IPFS_RESTART_COMMAND_SECONDS} s and was ended; the unit's job goes on in "
                                        f"systemd")
                    return
                finally:
                    _ipfs_last_restart[0] = time.monotonic()
        finally:
            _ipfs_restart_lock.release()
        if restarted:
            self.logger.info("IPFS service restarted successfully.")
        else:
            self.logger.info(f"IPFS restarted {since:.1f}s ago; reconnecting instead of restarting again.")
        self.connected = self.connect(restart=False)
        if restarted and self.connected:
            try:
                self.drain_pending_pins()
                self.collect_garbage()
            except Exception as e:
                self.logger.warning(f"After the IPFS restart, the drain of the pending pins or the garbage "
                                    f"collection failed: {e}")

    def unit_state(self):
        """systemd's ActiveState of the ipfs unit, as `systemctl show -p
        ActiveState --value ipfs` prints it within IPFS_UNIT_STATE_SECONDS
        (run_subprocess_bounded); None where the command exits non-zero,
        prints no state or does not end in time."""
        code, output = run_subprocess_bounded(['systemctl', 'show', '-p', 'ActiveState', '--value', 'ipfs'],
                                              IPFS_UNIT_STATE_SECONDS)
        state = output.strip()
        return state if code == 0 and state else None

    def download_many(self, lst, kind, attempts=1, delay=0, artefacts=False, deadline=None, limit=None):
        """Fetch every CID of `lst` in order, each of which the caller expects
        to name a `kind` (FILE_KIND, DIRECTORY_KIND), with download(), or
        with download_artefact() when `artefacts`. True when every one is fetched;
        False when one of them stays unfetched after `attempts` tries `delay`
        seconds apart, and, before anything is fetched, when one of them is
        no CID in canonical text (canonical_cid). An answer the node's disk
        did not take (AnswerNotStored), and a fetch download() ends
        (GetTimedOut; PinUncounted, a swarm pin that gave no count with no
        gateway configured), end the attempts of its CID at once and the
        call with False, the CID noted in `limit`'s `ended` where a limit is
        given. The attempts of one CID are one fetch (fetch_of) and share the
        set of the pins it made (download's
        `made`): the fetch's end, after its last attempt, releases them
        where it ended without the content. The attempts of every CID of the
        call share the set of the CIDs whose get timed out while the daemon
        answered (download's `timed_out`): Kubo is asked such a CID once in
        the call, and the gateway once, with one try. A CID whose content the node
        refuses (ArchiveRefused, which the fetch has logged once, the pins
        it made released at the fetch's end) ends the call at once: no
        further attempt is made for it, nothing after it is fetched, and the
        refusal is raised to the caller, which tells it from a fetch that
        failed by its type.

        `deadline` (time.monotonic(), None for none) ends the call: no
        attempt is begun and no wait made past it, each attempt takes what is
        left of it as its bound (download), and DeadlinePassed is raised
        then. `limit` (FetchLimit, None for none) is the bound in bytes the
        gets of every CID of the call share; a get that reaches it raises
        BoundReached, a refusal, and the fetch's end releases a pin it made
        (fetch_of). What Kubo holds of a directory whose fetch its deadline
        ended is held (hold_tree: an MFS reference of its root, made after
        the pass that bounds the holds in count and in bytes, ending at the
        first pass after TREE_HOLD_SECONDS) before the fetch's end releases
        a pin it made, and that fetch's end leaves the hold standing
        (`made.held`); a later fetch of the tree fetches only the blocks the
        hold kept. The end of any other fetch of the CID, of either kind and
        whatever that end, ends the tree's holds (fetch_of,
        release_tree_hold). No hold holds a garbage collection off."""
        if not all(canonical_cid(data) for data in lst):
            self.logger.warning("A string to fetch is no CID in canonical text; nothing is fetched")
            return False
        fetch = self.download_artefact if artefacts else self.download
        # The CIDs whose get timed out while the daemon answered its probe:
        # Kubo is not asked for them again in this call (download).
        timed_out = set()
        for data in lst:
            self.logger.debug(f'Downloading {data}')
            with self.fetch_of(data) as made:
                for attempt in range(1, attempts + 1):
                    try:
                        if attempt > 1:
                            time.sleep(min(delay, time_left(deadline, f"the fetch of {data}")))
                        time_left(deadline, f"the fetch of {data}")
                        fetch(data, kind, made, timed_out, deadline, limit)
                        break
                    except DeadlinePassed:
                        if kind == DIRECTORY_KIND:
                            made.held = self.hold_tree(data)
                        raise
                    except ArchiveRefused:
                        raise
                    except (AnswerNotStored, GetTimedOut, PinUncounted) as e:
                        # The node's own disk did not take the answer, or
                        # Kubo's get timed out while the daemon answered and
                        # the gateway's one try did not serve the CID, or its
                        # swarm pin gave no count and no gateway is
                        # configured: the fetch is not made again within
                        # this call.
                        self.logger.info(f"{data}: fetch attempt {attempt}/{attempts} failed ({e}); not fetched "
                                         f"again")
                        if limit is not None:
                            limit.ended.add(data)
                        return False
                    except Exception as e:
                        self.logger.info(f"{data}: fetch attempt {attempt}/{attempts} failed ({e})")
                else:
                    return False
        return True

    def pin_add(self, hash, timeout=None):
        """pin/add `hash` in the connected Kubo: True when Kubo answered the
        call without an error, False when no Kubo is connected, no call being
        made. An error Kubo answers is raised, whatever its text. Raises
        ValueError, before Kubo is asked, when `hash` is no CID in canonical
        text (require_cid)."""
        require_cid(hash, KUBO_NOT_ASKED)
        if not self.connected:
            return False
        try:
            self._api_call('pin/add', params={'arg': hash}, timeout=timeout)
            self._pin_fail_streak = 0
            return True
        except Exception as e:
            self.logger.info(f'error while adding pin')
            self.logger.error(e)
            # One failed pin restarts nothing: a pin of a CID not yet
            # propagated times out in the normal course. Ten consecutive
            # failures, across CIDs, mark a daemon that accepts connections
            # but answers nothing; a local daemon is then probed with
            # `version` and restarted when the probe fails too, at most once
            # per 10 minutes.
            self._pin_fail_streak = getattr(self, '_pin_fail_streak', 0) + 1
            if (self._pin_fail_streak >= 10
                    and "127.0.0.1" in self.client_connect_url):
                import time as _time
                last = getattr(self, '_pin_wedge_restart_at', 0)
                if _time.time() - last >= 600:  # at most once per 10 min
                    healthy = False
                    try:
                        self._api_call('version', timeout=10)
                        healthy = True
                    except Exception:
                        pass
                    if not healthy:
                        self.logger.warning(
                            f"IPFS daemon unresponsive ({self._pin_fail_streak} "
                            f"consecutive pin failures and health probe timed "
                            f"out) -- restarting IPFS service")
                        self._pin_wedge_restart_at = _time.time()
                        self._pin_fail_streak = 0
                        try:
                            self.restart_ipfs_service()
                        except Exception as restart_error:
                            self.logger.error(f"Failed to restart IPFS service: {restart_error}")
                    else:
                        # The daemon answers; the streak starts over.
                        self._pin_fail_streak = 0
            self._ensure_provider_path(suspect=True)
            raise

    def pin_rm(self, hash):
        """pin/rm `hash` in the connected Kubo: True when Kubo removed the pin
        or answered with an error whose text holds `not pinned` or `pinned
        indirectly`, False when no Kubo is connected, no call being made. Any
        other error is raised. Raises ValueError, before Kubo is asked, when
        `hash` is no CID in canonical text (require_cid)."""
        require_cid(hash, KUBO_NOT_ASKED)
        if not self.connected:
            return False
        try:
            self._api_call('pin/rm', params={'arg': hash})
        except Exception as e:
            error_message = str(e).lower()
            if 'not pinned' in error_message or 'pinned indirectly' in error_message:
                return True
            self.logger.info(f'error while removing pin')
            self.logger.error(e)
            raise
        return True

    def open_ipfs_path(self, path, seconds):
        """The bytes at `path` (/ipfs/<cid>/...) as a stream to read(n) and
        close(), which Kubo ends after `seconds`. Raises FileNotFoundError when
        the tree has no such path. `path` is a path by design: its one caller,
        scone_image.verify, forms it from a registered image's hash, which the
        registered-image replication takes only as a CID in canonical text,
        and from the registry layout's own names and sha256 digests."""
        try:
            resp = self._api_call('cat', params={'arg': path, 'timeout': f'{seconds}s'}, stream=True,
                                  timeout=seconds + self.KUBO_ANSWER_MARGIN_SECONDS)
        except Exception as e:
            if 'no link named' in str(e):
                raise FileNotFoundError(path) from e
            raise
        return _ResponseStream(resp)

    def ipfs_cumulative_size(self, cid, timeout=60):
        """The size in bytes the root block of `cid` declares for the whole
        tree (files/stat CumulativeSize); only that block is fetched. The
        publisher writes that number, so it bounds nothing by itself. Raises
        ValueError, before Kubo is asked, when `cid` is no CID in canonical
        text (require_cid)."""
        require_cid(cid, KUBO_NOT_ASKED)
        stat = self._api_call('files/stat', params={'arg': f'/ipfs/{cid}', 'timeout': f'{timeout}s'},
                              timeout=timeout + self.KUBO_ANSWER_MARGIN_SECONDS)
        return int(stat['CumulativeSize'])

    def recursive_pins(self):
        """The CIDs Kubo holds pinned recursively."""
        return set((self._api_call('pin/ls', params={'type': 'recursive'}, timeout=120).get('Keys') or {}).keys())

    def peering_ids(self):
        """The peer ids in Kubo's peering list."""
        peers = self._api_call('swarm/peering/ls', timeout=10).get('Peers') or []
        return {p.get('ID') for p in peers}

    def repo_size(self, attempts=1, delay=5):
        """The bytes Kubo's repository holds (repo/stat RepoSize), read up to
        `attempts` times `delay` seconds apart; the last failure is raised.
        Kubo answers repo/stat with 500 ("getting disk usage at /: lstat
        ...: no such file or directory") when leveldb removes a file while
        the read walks the datastore."""
        for attempt in range(1, attempts + 1):
            try:
                return int(self._api_call('repo/stat', params={'size-only': 'true'}, timeout=60)['RepoSize'])
            except Exception:
                if attempt == attempts:
                    raise
                time.sleep(delay)

    def unpin(self, cid):
        """pin/rm `cid`, whatever the connection state recorded; done when Kubo
        no longer holds it pinned recursively, which is checked. Raises
        otherwise, and ValueError, before Kubo is asked, when `cid` is no CID
        in canonical text (require_cid)."""
        require_cid(cid, KUBO_NOT_ASKED)
        try:
            self._api_call('pin/rm', params={'arg': cid}, timeout=120)
        except Exception as e:
            if 'not pinned' not in str(e).lower():
                raise
        if cid in self.recursive_pins():
            raise Exception(f"pin/rm {cid} left it pinned")

    def pin_add_watched(self, cid, timeout, watch, interval=10, stall=None, reported=None):
        """pin/add `cid` while `watch()` is asked every `interval` seconds
        whether to go on. When it returns a reason, or raises three times in a
        row, or the pin's progress count (the blocks fetched, which Kubo
        reports every half second) has not grown for `stall` seconds, the
        request is closed, which ends the pin in Kubo, and PinAborted(reason)
        is raised; the blocks fetched so far stay unpinned for the collector.
        `reported`, a threading.Event where given, is set once Kubo reported
        the pin's first progress count: measured on Kubo 0.43.1, the pin of
        a root no daemon holds streams lines with no
        progress count. Raises ValueError, before Kubo is asked, when `cid`
        is no CID in canonical text (require_cid)."""
        require_cid(cid, KUBO_NOT_ASKED)
        resp = self._api_call('pin/add', params={'arg': cid, 'progress': 'true', 'timeout': f'{timeout}s'},
                              stream=True, timeout=interval + 120)
        reason = []
        done = threading.Event()
        # The last progress count seen and when it last grew.
        fetched = [None, time.time()]

        def watcher():
            failures = 0
            while not done.wait(interval):
                try:
                    why = watch()
                    failures = 0
                except Exception as e:
                    failures += 1
                    self.logger.warning(f"pin/add {cid}: its watch failed ({e})")
                    why = f"its watch failed {failures} times in a row ({e})" if failures >= 3 else None
                if not why and stall and time.time() - fetched[1] > stall:
                    why = f"no block fetched for {stall} s"
                if why:
                    reason.append(why)
                    resp.close()
                    return

        threading.Thread(target=watcher, name=f"pin-watch-{cid[:12]}", daemon=True).start()
        pinned = False
        try:
            for line in resp.iter_lines():
                if not line:
                    continue
                message = json.loads(line)
                if message.get('Type') == 'error':
                    raise Exception(f"pin/add {cid}: {message.get('Message')}")
                if message.get('Pins'):
                    pinned = True
                progress = message.get('Progress')
                if progress is not None and progress != fetched[0]:
                    fetched[0], fetched[1] = progress, time.time()
                    if reported is not None:
                        reported.set()
        except Exception:
            if reason:
                raise PinAborted(reason[0])
            raise
        finally:
            done.set()
            resp.close()
        if reason:
            raise PinAborted(reason[0])
        # Kubo reports a failure after the body has started in a trailer; the body then ends.
        if not pinned:
            raise Exception(f"pin/add {cid} ended without pinning it")

    # How long one pin/ls of a single CID may take.
    PIN_STATUS_SECONDS = 60

    def pin_state(self, cid):
        """Whether the connected Kubo pins `cid` recursively, as pin_add and
        pin_add_watched pin, by Kubo's answer to pin/ls for `cid`: True
        where it answers with no error (its Keys are not read), False where
        it answers that `cid` is not pinned (an error
        whose text holds `not pinned`), None where it gives neither answer:
        no Kubo is connected (no call is made) or the call fails otherwise
        (logged). The question is put with type=recursive: without a type
        Kubo also rules out an indirect pin, which walks the DAG of every
        recursive pin it holds (minutes on a node holding image trees), and
        a CID pinned indirectly is read like one not pinned, pinned
        recursively first. A failed pin/ls for one CID says nothing about
        the connection, so the client is not marked disconnected. Raises
        ValueError, before Kubo is asked, when `cid` is no CID in canonical
        text (require_cid)."""
        require_cid(cid, KUBO_NOT_ASKED)
        if not self.connected:
            return None
        try:
            self._api_call('pin/ls', params={'arg': cid, 'type': 'recursive'}, timeout=self.PIN_STATUS_SECONDS)
            return True
        except Exception as e:
            if 'not pinned' in str(e).lower():
                return False
            self.logger.warning(f'Pin status check failed for {cid!r}: {e}')
            return None

    def is_pinned(self, cid: str) -> bool:
        """Whether the connected Kubo answers pin/ls that it pins `cid`
        recursively (pin_state True); False otherwise, a failed pin/ls and
        no Kubo connected among them. Raises ValueError, before Kubo is
        asked, when `cid` is no CID in canonical text (require_cid)."""
        return self.pin_state(cid) is True

    def mig(self, hash, base_path):
        prefix = "Qm"
        legacy_path = hash
        target_path = base_path / hash
        if not os.path.exists(legacy_path) and not os.path.exists(base_path):
            self.cache.rem(hash)
            raise ValueError(f"The paths '{hash}' or '{legacy_path}' do not exist.")
        try:
            if os.path.exists(legacy_path):
                shutil.move(legacy_path, target_path)
        except Exception as e:
            self.cache.rem(hash)
            raise Exception("Unable to migrate '{hash}', deleting from cache.")

    def rm(self, hash):
        """Removes the files of the CID `hash` and its cache entry. Raises
        ValueError (require_cid), before the file system is read, when `hash`
        is no CID in canonical text.

        What it may remove is exactly this: the entry named `hash` directly
        under each of download_directories, the target and the directory
        earlier versions kept downloads in, both absolute paths fixed when
        the Storage is made, so nothing here depends on the process's working
        directory. Of such an entry, read with os.lstat, a regular file or a
        symbolic link is removed with os.remove, whatever letters its name
        begins with (a link as a link, never followed); a directory that is
        an image tree (image_trees lists it) is left to the image tree pass;
        any other directory is forgotten from the file of extracted trees of
        its directory (forget_extracted_image_tree) and removed whole
        (remove_tree); an entry of another kind is left. Then the cache entry
        is removed. A removal that fails is logged with its path and raised,
        and the cache entry stays."""
        require_cid(hash, "nothing is removed")
        for directory in self.download_directories:
            path = os.path.join(directory, hash)
            try:
                try:
                    mode = os.lstat(path).st_mode
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(mode) or stat.S_ISLNK(mode):
                    os.remove(path)
                elif not stat.S_ISDIR(mode):
                    self.logger.info(f"{path} is no file, link or directory; it is left")
                elif hash in image_trees(directory):
                    self.logger.info(f"{path} is an image tree; it is left to the image tree pass")
                else:
                    forget_extracted_image_tree(directory, hash)
                    remove_tree(path)
            except Exception as e:
                self.logger.error(f"Error while removing '{path}': {e}")
                raise
        self.cache.rem(hash)

    # The most seconds a garbage collection (collect_garbage) is read, in all,
    # before its request is closed. A chosen value.
    COLLECTION_SECONDS = 600

    def collect_garbage(self):
        """Kubo's garbage collection (repo/gc, its answer streamed and read to
        its end), unless no Kubo is connected or a hold of the process
        (hold_collection) holds collections off: False then, no call made,
        the hold logged. The pass over the holds of trees
        (_pass_tree_holds), which lists them in Kubo and bounds them, is
        made first, under _tree_holds_lock waited for at most
        TREE_HOLDS_PASS_SECONDS; where the lock does not come, or the
        listing raises, that is logged and the collection is asked all the
        same. The pass's listing and measurements end within
        TREE_HOLDS_PASS_SECONDS where Kubo ends its calls at their time-out,
        and at most KUBO_ANSWER_MARGIN_SECONDS later (90 s) where Kubo gives
        no answer then, and each of its removals within
        TREE_HOLD_CALL_SECONDS and that margin (90 s); the collection is
        asked after them. A tree's hold holds no collection off, its MFS reference
        keeping the tree's blocks alone. A timer closes the
        request COLLECTION_SECONDS after it began; the close waits for a read
        under way, which ends at the read's own time-out (IPFS_TIMEOUT), so
        the call ends at most COLLECTION_SECONDS and one read's time-out
        after it began, and False is returned then. True once the answer was
        read to its end. What the call raises is logged and raised."""
        if not self.connected:
            return False
        if collection_held():
            self.logger.info("IPFS garbage collection skipped: an add whose pin is not yet asked, or a "
                             "registered-image attempt, holds it off")
            return False
        if self._tree_holds_taken("the collection is asked without the pass over them"):
            try:
                self._pass_tree_holds()
            except Exception as e:
                self.logger.warning(f"The holds of trees were not listed before the collection; it is asked all "
                                    f"the same: {e}")
            finally:
                _tree_holds_lock.release()
        try:
            resp = self._api_call('repo/gc', stream=True)
        except Exception as e:
            self.logger.info(f'error while performing garbage collect')
            self.logger.error(e)
            raise
        closed = []

        def close():
            closed.append(True)
            resp.close()

        ended = threading.Timer(self.COLLECTION_SECONDS, close)
        ended.daemon = True
        ended.start()
        try:
            for _ in resp.iter_lines():
                pass
        except Exception as e:
            if not closed:
                self.logger.info(f'error while performing garbage collect')
                self.logger.error(e)
                raise
        finally:
            ended.cancel()
            resp.close()
        if closed:
            self.logger.warning(f"IPFS garbage collection: its answer was not read whole within "
                                f"{self.COLLECTION_SECONDS} s; its request is closed")
            return False
        return True

_shared_caches = {}
_shared_caches_lock = threading.Lock()


class Cache:
    def __init__(self, items_limit, filepath, store_type=OrderedDict):
        self.items_limit = items_limit
        self.filepath = filepath
        self.store_type = store_type
        self._lock = threading.RLock()
        try:
            if not os.path.exists(filepath):
                os.makedirs(os.path.dirname(filepath), exist_ok=True)
                raise
            with open(filepath, 'r') as f:
                self.mem = store_type(json.load(f))
        except Exception as e:
            self.mem = store_type({})
            self._update_file()

    @classmethod
    def shared(cls, items_limit, filepath):
        """The one Cache of `filepath` in this process, for every handle that
        keeps state in that file. A Cache writes its whole content on each
        change."""
        key = os.path.abspath(filepath)
        with _shared_caches_lock:
            cache = _shared_caches.get(key)
            if cache is None:
                cache = _shared_caches[key] = cls(items_limit, filepath)
            return cache

    def _update_file(self):
        """Write the content as one json.dumps snapshot -- the C encoder, which
        no other thread interleaves with -- to a temporary file that then
        replaces the file, so the file is always a whole snapshot."""
        with self._lock:
            try:
                text = json.dumps(self.mem)
            except TypeError:
                text = json.dumps(list(self.mem))
            temporary = f"{self.filepath}.tmp"
            with open(temporary, 'w') as f:
                f.write(text)
            os.replace(temporary, self.filepath)

    def _reload_cache(self):
        if os.path.exists(self.filepath):
            with open(self.filepath, 'r') as f:
                self.mem = self.store_type(json.load(f))
        else:
            self.mem = self.store_type({})

    def add(self, key, value):
        with self._lock:
            self.mem[key] = value
            if len(self.mem) == self.items_limit + 1:
                self.mem.popitem(last=False)
            self._update_file()
    def rem(self, key):
        with self._lock:
            if key in self.mem:
                removed_value = self.mem.pop(key)
                self._update_file()
                return removed_value
        return None
    def get(self, key):
        return self.mem.get(key)
    def get_key(self, value):
        for key, val in self.mem.items():
            if val == value:
                return key
        return None
    def wipe(self):
        self.mem = None
        self._update_file()
    @property
    def get_values(self):
        return self.mem.values()
class ListCache(Cache):
    def __init__(self, items_limit, filepath, store_type=set):
        super().__init__(items_limit, filepath, store_type)
    def add(self, value):
        if value not in self.mem:
            self.mem.add(value)
            self._update_file()
    def get(self, value):
        return value if self.contains(value) else None
    def rem(self, value):
        if value in self.mem:
            self.mem.remove(value)
            self._update_file()
    def contains(self, value):
        return value in self.mem
    @property
    def get_values(self):
        """
        Return a list of cached values.
        Converts string representations of integers to actual integers.
        Non-convertible strings remain as strings.
        """
        converted_values = []
        for item in self.mem:
            if isinstance(item, int):
                converted_values.append(item)
            elif isinstance(item, str):
                try:
                    converted_item = int(item)
                    converted_values.append(converted_item)
                except ValueError:
                    converted_values.append(item)
            else:
                converted_values.append(item)
        return converted_values
    def __iter__(self):
        """Make the object iterable."""
        return iter(self.mem)
    def __len__(self):
        """Return the number of items in the cache."""
        return len(self.mem)
    def __contains__(self, item):
        """Check if an item exists in the cache."""
        return item in self.mem


class ResourceRefusals(Cache):
    """The DO requests the pre-filter refused for their resources, each with
    the four it needs ({id: [cpu, memory, storage, bandwidth]}), kept across
    restarts. A refusal holds while this node's offer is below a need
    (resource_refusal_holds); one the offer serves is dropped and the request
    judged again."""
    def __init__(self, items_limit, filepath):
        super().__init__(items_limit, filepath, store_type=dict)

    def add(self, request_id, needs):
        with self._lock:
            self.mem[str(request_id)] = [int(value) for value in needs]
            self._update_file()

    def held(self, offer):
        """The ids still refused by `offer`; those it serves are dropped."""
        with self._lock:
            served = [key for key, needs in self.mem.items() if not resource_refusal_holds(needs, offer)]
            for key in served:
                del self.mem[key]
            if served:
                self._update_file()
            return [int(key) for key in self.mem]


# The one ListCacheWithTimestamp of each file in this process
# (ListCacheWithTimestamp.shared), under _shared_caches_lock.
_shared_pin_caches = {}
# The least time between two syncs of a pin cache's file, in seconds
# (ListCacheWithTimestamp._write): a write within it of the file's last sync
# is moved over the file without a sync of its own. A chosen value: it bounds
# the syncs to 1,440 a day a file and the writes a loss of power can take to
# those of the last 60 s.
PIN_CACHE_SYNC_SECONDS = 60


def _pin_caches_of_the_process():
    """The pin cache of every network of this process: each
    ListCacheWithTimestamp made by ListCacheWithTimestamp.shared."""
    with _shared_caches_lock:
        return list(_shared_pin_caches.values())


def _entry_time(value):
    """The time the entry `value` of a pin cache file records: its
    'timestamp' where `value` is an object and the timestamp a finite number
    (an int or a float, not a bool, that a float holds); None otherwise."""
    stamp = value.get('timestamp') if isinstance(value, dict) else None
    if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
        return None
    try:
        return stamp if math.isfinite(stamp) else None
    except OverflowError:
        return None


class ListCacheWithTimestamp:
    """A network's pin cache, node/<network>/ipfs_cache.txt: the CIDs in
    canonical text (canonical_cid) the agent pinned or fetched, each with
    the time it was last recorded, in `mem`, the least recently recorded
    first. The file is a JSON object {cid: {"timestamp": <seconds>}}; a JSON
    list of CIDs, an earlier agent's form, is read with the load's time.

    Every handle of a network in one process holds the one object of the
    file (shared), so what one handle adds or removes the other sees and no
    handle writes back what another removed. Every method holds the
    object's lock (`_lock`) while it reads or changes the entries in memory,
    and none holds it while the file is written or synced: a thread records
    a pin whatever write another thread runs.

    The file is written whole, beside itself and moved over itself
    (write_beside). A change made outside a batch asks for a write at once;
    a change a thread makes inside batch() (the cleanup pass and a
    replication round each run in one) asks for none, and the end of the
    thread's outermost batch asks for one. A write holds every change made
    by the time it reads the entries, so a batch's changes reach the file at
    the first write asked after them: at its end, or earlier where another
    thread's change asks for one. One thread writes at a time (_write): a
    write asked while another runs is made by the thread that runs it, which
    writes again before it stops, so no thread waits for another's write; a
    change made inside a batch while another thread writes asks for no
    further write. A write is synced (fsync before the move) only where the
    file's last sync is PIN_CACHE_SYNC_SECONDS or more before it: at most
    one sync each PIN_CACHE_SYNC_SECONDS, whatever the number of writes. A
    write moved without a sync of its own rests on the file system's rule
    for a rename over a file: ext4 mounted data=ordered with auto_da_alloc,
    both its defaults, puts a renamed file's data on disk before the rename commits,
    so after a loss of power the file holds the earlier whole write or the
    new one; under noauto_da_alloc, data=writeback or another file system
    the file can be empty or cut (a load then sets it aside). A write that fails is
    logged, one line each, leaves the earlier file whole, and the entries are
    written at the next write asked. add_written records a CID and returns
    once a write that holds it has ended, whatever batch is open. A stop of
    the process leaves the file as its last write: the changes of a batch
    that had not ended (a cleanup pass's removals, a replication round's
    records), and of a write that failed, are not in it; a loss of power can
    also take the writes moved since the last sync.

    A load drops every key that is no CID in canonical text, in both
    forms, and writes the file back without them; an entry whose timestamp
    is missing, no finite number, 0 or less, or later than the load's time
    takes the load's time. A file that does not parse as JSON (its text no
    JSON, no UTF-8, or nested deeper than json_bound.JSON_MAX_DEPTH, which
    json_bound refuses before any parse), or holds neither an object nor a
    list, is renamed to
    <file>.<time.time_ns()>.unreadable beside it and the cache starts empty,
    with one log line; where that rename fails, and where the open or the
    read raises an OSError (an error of the disk), nothing is written over
    the file and the cache is kept in memory alone, with one log line.

    At most `items_limit` entries are kept (cache_config: 10,000,000): add
    drops the least recently recorded entry beyond it."""

    def __init__(self, items_limit, filepath, logger):
        self.items_limit = items_limit
        self.filepath = os.fspath(filepath)
        self.logger = logger
        self._lock = threading.RLock()
        # True where the file does not parse and was not renamed (_set_aside):
        # nothing is written over it.
        self._held = False
        # The depth of the calling thread's open batches (batch).
        self._batches = threading.local()
        # Whether the entries changed since they were last written, whether a
        # write was asked while a thread writes (_write), whether a thread is
        # writing them, and when the file was last synced (time.monotonic()).
        self._dirty = False
        self._asked = False
        self._writing = False
        self._synced_at = float('-inf')
        # The count of changes made, and the count a write held when it last
        # ended whole (add_written waits on _written_changed for it).
        self._changes = 0
        self._written = 0
        self._written_changed = threading.Condition(self._lock)
        with self._lock:
            self.mem = self._load_cache()
        self._write()

    @classmethod
    def shared(cls, items_limit, filepath, logger):
        """The one ListCacheWithTimestamp of `filepath` in this process, for
        every handle of its network; `items_limit` and `logger` are those of
        the call that made it. The object is made, its file loaded and
        written back where the load changed it, under _shared_caches_lock,
        which _pin_caches_of_the_process waits for meanwhile."""
        key = os.path.abspath(filepath)
        with _shared_caches_lock:
            cache = _shared_pin_caches.get(key)
            if cache is None:
                cache = _shared_pin_caches[key] = cls(items_limit, filepath, logger)
            return cache

    def _load_cache(self):
        """The entries of the file: none, the file written empty, where it
        does not exist; none where it does not parse, the file kept beside
        (_set_aside) and written empty, or, where it was not renamed, not
        written at all (_held); none where its open or read raises an
        OSError, the file not written at all (_held); the CIDs in canonical
        text it names otherwise, an entry whose timestamp is no finite
        number (_entry_time), missing, 0 or less, or later than the load's
        time taking the load's time, the file written back when anything
        was dropped or changed."""
        try:
            with open(self.filepath, 'r', encoding='utf-8') as f:
                data = json_bound.load(f)
        except FileNotFoundError:
            data = []
        except ValueError:
            # Not JSON, not UTF-8, or nested deeper than json_bound reads.
            data = None
        except OSError as e:
            # An error of the disk: the file is neither read, set aside nor
            # written over.
            self.logger.error(f"The pin cache {self.filepath} was not read ({e}); it starts empty, is not written "
                              f"over and is kept in memory alone")
            self._held = True
            return OrderedDict()
        if not isinstance(data, (list, dict)):
            if self._set_aside():
                self._dirty = True
            else:
                self._held = True
            return OrderedDict()
        now = time.time()
        entries = OrderedDict()
        if isinstance(data, list):
            for item in data:
                if canonical_cid(item):
                    entries[item] = {'timestamp': now}
            self._dirty = True
            return entries
        for key, value in data.items():
            if not canonical_cid(key):
                self._dirty = True
                continue
            stamp = _entry_time(value)
            if stamp is None or not 0 < stamp <= now:
                value = {'timestamp': now}
                self._dirty = True
            entries[key] = value
        return entries

    def _set_aside(self):
        """Renames the file, which does not parse, beside itself; True where
        it was renamed. One log line either way: where the rename fails, the
        file is not written over (_held) and the cache is kept in memory
        alone for the life of the object."""
        aside = f"{self.filepath}.{time.time_ns()}.unreadable"
        try:
            os.rename(self.filepath, aside)
        except OSError as e:
            self.logger.error(f"The pin cache {self.filepath} does not parse and was not renamed ({e}); "
                              f"it starts empty, is not written over and is kept in memory alone")
            return False
        self.logger.warning(f"The pin cache {self.filepath} does not parse; it is kept as {aside} and "
                            f"starts empty")
        return True

    @contextlib.contextmanager
    def batch(self):
        """A block inside which the changes of the calling thread are not
        written at once: they are written when its outermost batch ends, with
        every other change made by then (_write). Batches of one thread nest;
        another thread's batches are its own."""
        depth = getattr(self._batches, 'depth', 0)
        self._batches.depth = depth + 1
        try:
            yield self
        finally:
            self._batches.depth = depth
            if not depth:
                self._write()

    def _write_unless_in_batch(self):
        """Writes the entries (_write) unless the calling thread is inside a
        batch, whose end writes them."""
        if not getattr(self._batches, 'depth', 0):
            self._write()

    def _write(self):
        """Asks for a write of the entries as the file (write_beside), made
        where they changed since they were last written and the file is not
        held (_held). Where another thread is writing, the ask is left to it
        (_asked), and it writes again before it stops; the writing thread
        writes again only where a write was asked while it wrote, so a
        change made inside a batch meanwhile neither asks for a write nor
        prolongs the writing. A write is synced only where the file's last
        sync is PIN_CACHE_SYNC_SECONDS or more before it. The entries are
        read under _lock, which is not held while the file is written or
        synced. A write that fails is logged and leaves the earlier file
        whole; the entries are written again at the next write asked. An
        exception of another kind marks the entries changed again before it
        is raised."""
        with self._lock:
            if self._held:
                return
            if self._writing:
                self._asked = True
                return
            if not self._dirty:
                return
            self._writing = True
        try:
            while True:
                with self._lock:
                    self._asked = False
                    if not self._dirty:
                        self._writing = False
                        self._written_changed.notify_all()
                        return
                    self._dirty = False
                    changes = self._changes
                    text = json.dumps(self.mem, indent=4)
                started = time.monotonic()
                sync = started - self._synced_at >= PIN_CACHE_SYNC_SECONDS
                try:
                    write_beside(self.filepath, text, sync=sync)
                except Exception as e:
                    self.logger.error(f"The pin cache {self.filepath} was not written ({e}); the earlier file stays")
                    with self._lock:
                        self._dirty = True
                        self._writing = False
                        self._written_changed.notify_all()
                    return
                if sync:
                    self._synced_at = started
                with self._lock:
                    self._written = changes
                    self._written_changed.notify_all()
                    if not self._asked:
                        self._writing = False
                        return
        except BaseException:
            with self._lock:
                self._dirty = True
                self._writing = False
                self._written_changed.notify_all()
            raise

    def add_written(self, value):
        """Records `value` (add) and returns True once a write of the file
        that holds the record has ended, made by this thread or by the
        thread that was writing; the calling thread's batch does not hold
        the write back. False, the record kept in memory, where `value` is
        no CID in canonical text, the file is held (_held) or that write
        failed."""
        if not canonical_cid(value):
            return False
        with self._lock:
            self._record(value)
            changes = self._changes
        self._write()
        with self._lock:
            while self._written < changes:
                if self._held or not self._writing:
                    return False
                self._written_changed.wait()
            return True

    def _record(self, value):
        """The change of add, made under _lock: `value` with the current time
        as the most recently recorded entry, the least recently recorded one
        dropped beyond items_limit."""
        self.mem[value] = {'timestamp': time.time()}
        self.mem.move_to_end(value)
        if len(self.mem) > self.items_limit:
            self.mem.popitem(last=False)
        self._dirty = True
        self._changes += 1

    def add(self, value):
        """Records `value` with the current time as the most recently recorded
        entry, where it is a CID in canonical text (canonical_cid); another
        value is not recorded. Beyond items_limit the least recently recorded
        entry is dropped."""
        if not canonical_cid(value):
            return
        with self._lock:
            self._record(value)
        self._write_unless_in_batch()

    def get(self, value):
        """`value` when the cache names it, else None."""
        with self._lock:
            return value if value in self.mem else None

    def rem(self, value):
        """Removes the entry of `value`, if any."""
        with self._lock:
            if value not in self.mem:
                return
            del self.mem[value]
            self._dirty = True
            self._changes += 1
        self._write_unless_in_batch()

    def contains(self, value):
        with self._lock:
            return value in self.mem

    @property
    def get_values(self):
        """The CIDs the cache names, as a list."""
        with self._lock:
            return list(self.mem)

    def get_timestamp(self, value):
        """The time the entry of `value` was last recorded, None without
        one."""
        with self._lock:
            entry = self.mem.get(value)
            return entry['timestamp'] if entry else None

    def __iter__(self):
        return iter(self.get_values)

    def __len__(self):
        with self._lock:
            return len(self.mem)

    def __contains__(self, item):
        return self.contains(item)

    def wipe(self):
        """Removes every entry."""
        with self._lock:
            self.mem = OrderedDict()
            self._dirty = True
            self._changes += 1
        self._write_unless_in_batch()

class MergedOrdersCache(Cache):
    def __init__(self, items_limit, filepath, store_type=list):
        super().__init__(items_limit, filepath, store_type)
    def add(self, do_req_id, dp_req_id, order_id):
        self.mem.append(dict(do=do_req_id, dp=dp_req_id, order=order_id))
        self._update_file()
    def rem(self, order_id):
        initial_len = len(self.mem)
        self.mem = [entry for entry in self.mem if entry.get("order") != order_id]
        if len(self.mem) < initial_len:
            self._update_file()
            return True # Successfully removed
        return False # Not found
class HardwareInfoProvider:
    @staticmethod
    def get_number_of_cpus():
        return psutil.cpu_count()
    @staticmethod
    def get_free_memory():
        return math.floor(psutil.virtual_memory()[1] / (2 ** 30)) # in GB
    @staticmethod
    def get_free_storage():
        return psutil.disk_usage("/")[2] // (2 ** 30) # in GB
    @staticmethod
    def get_total_memory_bytes():
        return psutil.virtual_memory().total
    @staticmethod
    def get_available_memory_bytes():
        """MemAvailable: what the kernel estimates can be allocated without
        swapping."""
        return psutil.virtual_memory().available
    @staticmethod
    def get_storage_bytes(path):
        """(total, free) bytes of the filesystem holding `path`."""
        usage = psutil.disk_usage(str(path))
        return usage.total, usage.free
