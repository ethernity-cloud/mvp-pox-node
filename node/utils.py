"""
Helpers of the Ethernity CLOUD node agent (EtnyPoXNode).

- Storage: the agent's IPFS client, over a Kubo daemon's HTTP API. Checks and
  upgrades a local daemon's version, keeps the swarm peering list and the
  connections to the configured peers, fetches content from the daemon or
  from an HTTP gateway (files as they are, directories as tar archives),
  adds, pins, announces and garbage-collects, and spools result pins that
  have not landed yet. Version upgrades and the shared version cache are
  serialized across the network threads with module-level locks.
- Cache, ListCache, ListCacheWithTimestamp, MergedOrdersCache,
  ResourceRefusals: file-backed caches with an item limit, rewritten whole on
  each change.
- HardwareInfoProvider: CPU count, free memory and free storage.
- Functions on CIDs, enclave container states, order records, compose files
  and image trees, used by the agent.
- parse_transaction_bytes_ut: decodes a signed Ethereum transaction and the
  contract call it carries.
"""

from asyncio.log import logger
import base64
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
import requests
from pathlib import Path
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
from requests.adapters import HTTPAdapter
from collections import OrderedDict
from collections import deque, namedtuple
import psutil
import tarfile
import gzip

import threading

from constants import CANCEL_ATTEMPTS, DP_REFRESH_MARGIN_SECONDS, MAX_TIP, RESULT_SEND_GRACE_SECONDS, TIP_HOURS

upgrade_lock = threading.Lock()
global_version_lock = threading.Lock()
# Serializes `systemctl restart ipfs` across network threads. The list holds
# the last restart time so it can be mutated under the lock without a global
# declaration at each use.
_ipfs_restart_lock = threading.Lock()
_ipfs_last_restart = [0.0]
IPFS_RESTART_COOLDOWN = 60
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


def _pb_raw_cid(content):
    """CIDv1, codec raw (0x55), sha2-256 (0x12, 32 bytes)."""
    return bytes([0x01, 0x55, 0x12, 0x20]) + hashlib.sha256(content).digest()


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
    if len(content) <= block_size:
        return _cid_b32(_pb_raw_cid(content))
    nodes = [(_pb_raw_cid(content[i:i + block_size]), len(content[i:i + block_size]), len(content[i:i + block_size]))
             for i in range(0, len(content), block_size)]
    while len(nodes) > 1:
        nodes = [_pb_file_node(nodes[i:i + LINKS_PER_NODE]) for i in range(0, len(nodes), LINKS_PER_NODE)]
    return _cid_b32(nodes[0][0])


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
    inspect call; {} when docker does not answer within `timeout` seconds."""
    try:
        out = subprocess.run(['docker', 'inspect', '--format', CONTAINER_STATE_FORMAT, *names],
                             capture_output=True, text=True, timeout=timeout)
    except (subprocess.SubprocessError, OSError):
        return {}
    return container_states_in(out.stdout or '')


def docker_container_log_tail(name, lines=500, timeout=5):
    """The last `lines` lines of container `name`'s output, stdout and stderr
    merged, or '' when docker does not answer within `timeout` seconds or
    knows no such container."""
    try:
        out = subprocess.run(['docker', 'logs', '--tail', str(lines), name],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    except (subprocess.SubprocessError, OSError):
        return ''
    return out.stdout.decode(errors='replace') if out.returncode == 0 else ''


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


# The Docker registry layout of an enclave image tree, which the node mounts at
# /var/lib/registry and scone_image reads.
IMAGE_TREE_REGISTRY = os.path.join('docker', 'registry', 'v2', 'repositories')


def image_trees(base_path):
    """The enclave image trees under `base_path`, {cid: mtime}: each directory
    named by a CID that holds IMAGE_TREE_REGISTRY. Storage.download sets the
    directory's mtime when it extracts the tree and when it reuses it."""
    trees = {}
    for name in os.listdir(base_path):
        path = os.path.join(base_path, name)
        if looks_like_cid(name) and os.path.isdir(os.path.join(path, IMAGE_TREE_REGISTRY)):
            trees[name] = os.path.getmtime(path)
    return trees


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


# A directory remove_tree is removing, renamed from its own name first.
REMOVING_SUFFIX = '.removing'


def remove_tree(path):
    """Remove the directory `path`, renamed to path + REMOVING_SUFFIX first, so
    a removal that fails part-way leaves nothing under the original name
    (image_trees lists no such directory; removal_leftovers does). Raises what
    the rename or the removal raises."""
    removing = path + REMOVING_SUFFIX
    os.rename(path, removing)
    shutil.rmtree(removing)


def removal_leftovers(base_path):
    """The directories under `base_path` a remove_tree left part-removed."""
    return [os.path.join(base_path, name) for name in os.listdir(base_path)
            if name.endswith(REMOVING_SUFFIX) and os.path.isdir(os.path.join(base_path, name))]


def canonical_cid(value):
    """True when `value` is a CID in the one text form Kubo prints for it: a
    CIDv0 whose base58btc text decodes to a 34-byte sha2-256 multihash, or a
    CIDv1 ('b' base32) that is well formed and re-encodes to the same text, so
    its padding bits are zero. pin/ls and files/stat name CIDs in that form.
    A 46-character base58 text starting "Qm" decodes to less than 2**269 and
    has no leading zero digit, so it is the only text of its 34 bytes."""
    if not isinstance(value, str):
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


def get_or_generate_uuid(filename):
    if os.path.exists(filename):
        with open(filename) as f:
            return f.read()
    _uuid = uuid.uuid4().hex
    os.makedirs(os.path.dirname(filename))
    with open(filename, "w+") as f:
        f.write(_uuid)
    return _uuid

def run_subprocess(args, logger, env=None):
    """Runs the command `args` to completion, logging its output at DEBUG;
    its exit code is not looked at. `env` is the command's environment, the
    process's own when None."""
    run_subprocess_status(args, logger, env)


def run_subprocess_status(args, logger, env=None):
    """Runs the command `args` to completion and returns (exit code, output),
    the output being its stdout and stderr merged and decoded, logged at
    DEBUG. `env` is the command's environment, the process's own when
    None."""
    out = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    output = out.stdout.decode(errors='replace') if out.stdout else ''
    if output:
        logger.debug(output)
    return out.returncode, output


# The file under the cache base path that records the image trees whose enclave
# images docker holds (record_enclave_image_tree / enclave_image_trees): a JSON
# list, the tree run most recently first.
ENCLAVE_IMAGES_MARKER = '.enclave-images'


def enclave_image_trees(base_path):
    """The hashes of the image trees whose enclave images docker holds, the
    tree run most recently first, as recorded under `base_path` by
    record_enclave_image_tree; a marker holding one bare hash instead of a
    JSON list names that one tree."""
    try:
        with open(os.path.join(base_path, ENCLAVE_IMAGES_MARKER)) as marker:
            text = marker.read().strip()
    except OSError:
        return []
    if not text:
        return []
    if not text.startswith('['):
        return [text]
    try:
        trees = json.loads(text)
    except ValueError:
        return []
    return [tree for tree in trees if isinstance(tree, str) and tree]


def record_enclave_image_tree(base_path, image_hash, keep):
    """Records `image_hash` under `base_path` as the tree whose enclave images
    docker holds and ran last, ahead of the trees recorded before, keeping the
    `keep` most recent; returns the trees dropped from the record, whose
    images docker no longer needs."""
    trees = [tree for tree in enclave_image_trees(base_path) if tree != image_hash]
    trees.insert(0, image_hash)
    kept, dropped = trees[:keep], trees[keep:]
    with open(os.path.join(base_path, ENCLAVE_IMAGES_MARKER), 'w') as marker:
        json.dump(kept, marker)
    return dropped


def compose_images(compose_file):
    """The images the compose file `compose_file` names, its services'
    `image:` values in order, each with its tag: `latest` when the compose
    gives none, as docker reads it."""
    images = []
    with open(compose_file) as fh:
        for line in fh:
            found = re.match(r'''^\s+image:\s*["']?([^"'\s#]+)''', line)
            if found is None:
                continue
            reference = found.group(1)
            name = reference.rsplit('/', 1)[-1]
            images.append(reference if ':' in name else f'{reference}:latest')
    return images


def tree_image_tag(image, tree):
    """The tag docker keeps the image `image` (<repository>:<tag>) of the image
    tree `tree` under: <repository>:<tree>."""
    return f"{image.rsplit(':', 1)[0]}:{tree}"


# The repository name every image tree gives its LAS (the build scripts tag
# the squashed las image `etny-las`).
LAS_IMAGE_NAME = 'etny-las'


def las_image(images):
    """The LAS image among `images` (<repository>:<tag>, as compose_images
    lists them): the one whose repository's last path segment is
    LAS_IMAGE_NAME; None when the compose runs no LAS."""
    for image in images:
        repository = image.rsplit(':', 1)[0]
        if repository.rsplit('/', 1)[-1] == LAS_IMAGE_NAME:
            return image
    return None


def passed_las_tag(image, trustedzone):
    """The tag docker keeps the LAS image `image` (<repository>:<tag>) of the
    tree of trustedzone `trustedzone` under once that tree passed this node's
    integration test: <repository>:tested-<trustedzone>."""
    return f"{image.rsplit(':', 1)[0]}:tested-{trustedzone}"


def candidate_las_names(trustedzone, requirements, passed):
    """The trustedzone names whose tested LAS an order of `trustedzone` runs,
    the order's own first, then the others among `passed` ({name: tested
    tree}) with its platform requirement (`requirements`, {name:
    requirement}), sorted."""
    requirement = requirements.get(trustedzone)
    others = sorted(name for name in passed if name != trustedzone and requirements.get(name) == requirement)
    return [trustedzone] + others


def _indent(line):
    """The number of leading spaces of `line`."""
    return len(line) - len(line.lstrip())


def compose_service_block(compose_file, service):
    """The lines of the service `service` of the compose file `compose_file`,
    from its `<service>:` key, at the services' indentation (two spaces in
    the nodenithy and SDK composes, four in the pynithy ones), to the line
    before the next non-blank line indented no deeper than that key, as one
    string; None when the compose has no such service."""
    lines = []
    indent = None
    with open(compose_file) as fh:
        for line in fh:
            if indent is None:
                found = re.match(rf'^( +){re.escape(service)}:\s*(#.*)?$', line)
                if found is not None:
                    indent = len(found.group(1))
                    lines.append(line)
                continue
            if line.strip() and _indent(line) <= indent:
                break
            lines.append(line)
    return ''.join(lines) if indent is not None else None


# The keys of a compose service that start the LAS: its entrypoint and
# command.
LAS_START_KEYS = ('entrypoint', 'command')


def _key_groups(lines, indent, keys):
    """[(first, last)] line index ranges of the keys `keys` at indentation
    `indent` in `lines`, each with the lines of its value: those indented
    deeper and the sequence items (`- `) at the key's own indentation."""
    groups = []
    i = 0
    while i < len(lines):
        found = re.match(rf'^ {{{indent}}}({"|".join(keys)}):', lines[i])
        if found is None:
            i += 1
            continue
        first = i
        i += 1
        while i < len(lines) and lines[i].strip():
            depth = len(lines[i]) - len(lines[i].lstrip())
            if depth > indent or (depth == indent and lines[i].lstrip().startswith('- ')):
                i += 1
            else:
                break
        groups.append((first, i))
    return groups


def _key_indent(block_lines):
    """The indentation of the keys of a service block (its first non-blank,
    non-comment line after the service line); two deeper than the service
    key for a block without one."""
    for line in block_lines[1:]:
        if line.strip() and not line.lstrip().startswith('#'):
            return _indent(line)
    return _indent(block_lines[0]) + 2 if block_lines else 4


def _reindented(lines, indent):
    """`lines` (a key group, las_start_lines) shifted so their key sits at
    `indent`, each ending in a newline."""
    shift = indent - _indent(lines[0])
    shifted = []
    for line in lines:
        line = line if line.endswith('\n') else line + '\n'
        shifted.append(' ' * shift + line if shift >= 0 else line[min(-shift, _indent(line)):])
    return shifted


# The LAS start of the enclave compose templates (etny-nodenithy and
# etny-pynithy v3/run/docker-compose.yml).
LAS_TEMPLATE_START = ['    entrypoint: "/las_entrypoint.sh"\n', '    command: "/usr/local/bin/las -a 0.0.0.0"\n']


# The LAS binary a compose command runs and the option binding it to IPv4.
LAS_BINARY = '/usr/local/bin/las'
LAS_IPV4_BIND = '-a 0.0.0.0'


def with_ipv4_bind(start_lines):
    """`start_lines` (las_start_lines) with LAS_IPV4_BIND after every
    LAS_BINARY not followed by a `-a` option."""
    return [re.sub(rf'{re.escape(LAS_BINARY)}(?!\s+-a\b)', f'{LAS_BINARY} {LAS_IPV4_BIND}', line)
            for line in start_lines]


def las_start_to_apply(own_block, tested_start):
    """The LAS start lines an order's or a test's compose takes, bound to IPv4
    (with_ipv4_bind): those of the tested tree (`tested_start`,
    las_start_lines) when there are any, else the compose's own las service's
    (`own_block`, compose_service_block), else LAS_TEMPLATE_START; [] when
    the compose's own lines are already those."""
    own = las_start_lines(own_block or '')
    start = with_ipv4_bind(list(tested_start) if tested_start else (own or list(LAS_TEMPLATE_START)))
    return [] if start == own else start


def las_start_lines(block):
    """The lines of the LAS_START_KEYS of the service block `block`
    (compose_service_block), each with the lines of its value; [] when the
    block sets none (the LAS then starts as its image does)."""
    lines = block.splitlines(keepends=True)
    indent = _key_indent(lines)
    kept = []
    for first, last in _key_groups(lines, indent, LAS_START_KEYS):
        kept.extend(lines[first:last])
    return kept


def compose_with_las_start(text, start_lines):
    """The compose `text` with its `las` service's LAS_START_KEYS replaced by
    `start_lines` (las_start_lines of a tested tree's las service), placed
    after the service's `image` key at the service's key indentation; `text`
    as it is when it has no `las` service or `start_lines` is empty."""
    if not start_lines:
        return text
    lines = text.splitlines(keepends=True)
    first = indent = None
    for i, line in enumerate(lines):
        found = re.match(r'^( +)las:\s*(#.*)?$', line)
        if found is not None:
            first, indent = i, len(found.group(1))
            break
    if first is None:
        return text
    last = first + 1
    while last < len(lines) and not (lines[last].strip() and _indent(lines[last]) <= indent):
        last += 1
    block = lines[first:last]
    key_indent = _key_indent(block)
    for start, end in reversed(_key_groups(block, key_indent, LAS_START_KEYS)):
        del block[start:end]
    images = _key_groups(block, key_indent, ('image',))
    at = images[0][1] if images else 1
    block[at:at] = _reindented(start_lines, key_indent)
    return ''.join(lines[:first] + block + lines[last:])


def compose_services(compose_file):
    """The service names the compose file `compose_file` defines, in order:
    the keys indented two spaces under its top-level `services:`."""
    services = []
    in_services = False
    with open(compose_file) as fh:
        for line in fh:
            if re.match(r'^services:\s*(#.*)?$', line):
                in_services = True
                continue
            if in_services and re.match(r'^\S', line):
                break
            found = re.match(r'^  ([A-Za-z0-9_.-]+):\s*(#.*)?$', line) if in_services else None
            if found is not None:
                services.append(found.group(1))
    return services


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

def pinned_within(storage, cid, deadline, now=time.monotonic):
    """Whether `cid` is pinned in `storage`'s Kubo, pinning it from the network
    when it is not, until `deadline` (a `now()` value) at the latest. Returns
    None when it is pinned, otherwise why it is not."""
    if storage.is_pinned(cid):
        return None
    remaining = int(deadline - now())
    if remaining < 1:
        return "not pinned here, and no time is left to fetch it"
    try:
        storage.pin_add_watched(cid, remaining, lambda: None, interval=5)
    except Exception as e:
        return f"not pinned here, and not fetched within {remaining} s ({e})"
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
    staging writes at once, and the ones to fetch from the network, without
    those whose fetch `deferrals` holds back. Each list is sorted."""
    local, remote = [], []
    for cid in cids:
        if is_pinned(cid):
            local.append(cid)
        elif not deferrals.deferred(cid):
            remote.append(cid)
    return sorted(local), sorted(remote)


# A session's task wallet attestation, staged by the trustedzone as
# session.wallet.proof and broadcast by the node as the 'etny-sw' row:
# 'v1:<orderId>:<taskWallet>:<sigDerHex>', the signature being the enclave's
# certificate key's over 'etny-sw|<orderId>|<taskWallet>'.
SESSION_WALLET_ROW_VERSION = 'v1'


def session_wallet_attestation(value, order_id):
    """(wallet, signature hex) from a session.wallet.proof value staged for
    `order_id`; None for a value of any other shape or order."""
    parts = str(value or '').strip().split(':')
    if len(parts) != 4 or parts[0] != SESSION_WALLET_ROW_VERSION:
        return None
    wallet, sig = parts[2], parts[3]
    try:
        if int(parts[1]) != int(order_id):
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


def order_challenge(stored):
    """(challenge, None): the bytes `stored` of an order's challenge file,
    nothing trimmed, cut or changed, as the text of the value of
    ETNY_CLIENT_CHALLENGE in the order's .env, where they hold clause 1 of
    the validators' form of a stored challenge (client_challenge.rs
    parse_stored): at most CHALLENGE_MAX_BYTES bytes of strict standard
    base64 (standard_base64). Such a text is ASCII and holds no white space,
    line end, NUL, '#' or quote. (None, why) for any other bytes, in the
    order parse_stored judges them: more than CHALLENGE_MAX_BYTES bytes, then
    any text that is no such base64; and for `stored` None, the read of a
    name that holds no regular file. `why` names the field, the challenge
    (metadata1 field 4), and holds no ':'."""
    if stored is None:
        return None, "its challenge (metadata1 field 4) is not a file"
    if len(stored) > CHALLENGE_MAX_BYTES:
        return None, f"its challenge (metadata1 field 4) is longer than {CHALLENGE_MAX_BYTES} bytes"
    if not standard_base64(stored):
        return None, "its challenge (metadata1 field 4) is not standard base64"
    return stored.decode('ascii'), None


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
    enclave composes get it as ETNY_SCONE_QUEUES (enclave_compose_env) and
    substitute it into SCONE_QUEUES; inside the enclave the SCONE runtime
    reports that count as the CPUs, so the trustedzone's benchmark runs the
    same count of workers (benchmark.json workersPerCpu 1, workersMax 64)."""
    return max(SCONE_QUEUES_MIN, min(SCONE_QUEUES_LEGACY_MAX if legacy else SCONE_QUEUES_MAX, 2 * int(cpus)))


def enclave_compose_env(cpus, legacy):
    """The environment of a docker-compose run on an enclave compose (an
    order's or an integration test's): the process's own with
    ETNY_SCONE_QUEUES at scone_queues(cpus, legacy). os.environ is left as it
    is: one process serves networks of both PoX generations, each from its
    own thread."""
    return {**os.environ, 'ETNY_SCONE_QUEUES': str(scone_queues(cpus, legacy))}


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


# The stored result's grammar (pox-smart-contract-litvm spec/matching.md
# section 17 "The stored result", spec/matching/result-fields.json
# storedGrammar; PoxMatchingResults._decode at 52e36e0):
#   stored = "v3:" "0x" 1*( hexdig hexdig ) [ ":" rest ],  hexdig 0-9 a-f
# read as its bytes stand. The hex run, up to the next colon or the end, is
# the canonical RLP of a signed legacy transaction of at most 4,096 bytes
# calling _addResultToOrder(uint256,string).
STORED_TRANSACTION_MAX_BYTES = 4096
ADD_RESULT_SELECTOR = bytes.fromhex('14e9f384')
SECP256K1_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
# What the grammar reads from a stored result for an order: 'decoded' (a
# transaction for the order whose result string's field 1 is a run of digits,
# its task code), 'notV3', 'noTransaction' (begins v3: and is outside the
# grammar), 'otherOrder' (a transaction for another order) or 'noCode'; the
# called order id and the signer of a transaction (None otherwise), and the
# task code when decoded.
StoredResult = namedtuple('StoredResult', 'status order_id signer code')
_HEX_DIGITS = re.compile(r'[0-9a-fA-F]+', re.ASCII)


def _rlp_item(raw, at):
    """(is a list, payload offset, payload length) of the RLP item of `raw`
    at `at`, None when it is not in canonical form: inside `raw`, a length
    below 56 in the short form and from 56 in the long form without a
    leading zero byte, a single byte below 0x80 never carried as a one-byte
    string."""
    if at >= len(raw):
        return None
    c = raw[at]
    if c < 0x80:
        return False, at, 1
    is_list = c >= 0xc0
    short = c - (0xc0 if is_list else 0x80)
    if short <= 55:
        off, length = at + 1, short
        if not is_list and length == 1 and (off >= len(raw) or raw[off] < 0x80):
            return None
    else:
        n = short - 55
        if at + 1 + n > len(raw) or raw[at + 1] == 0:
            return None
        length = int.from_bytes(raw[at + 1:at + 1 + n], 'big')
        if length < 56:
            return None
        off = at + 1 + n
    if off + length > len(raw):
        return None
    return is_list, off, length


def _rlp_uint(value):
    if value == 0:
        return b'\x80'
    body = value.to_bytes((value.bit_length() + 7) // 8, 'big')
    return body if len(body) == 1 and body[0] < 0x80 else bytes([0x80 + len(body)]) + body


def _rlp_list(payload):
    if len(payload) <= 55:
        return bytes([0xc0 + len(payload)]) + payload
    length = len(payload).to_bytes((len(payload).bit_length() + 7) // 8, 'big')
    return bytes([0xf7 + len(length)]) + length + payload


def _stored_transaction(raw):
    """(signer lower-case, calldata offset, calldata length) of `raw` read as
    a signed legacy transaction: one RLP list that is all of `raw`, of nine
    items none a list; `to` empty or 20 bytes; v at most 8 bytes, 27 or 28
    or 35 and above (EIP-155); r and s at most 32 bytes, s at most half the
    curve order; a signature that recovers over keccak256 of the list of
    items 0 to 5 as their bytes stand, followed for EIP-155 by the chain id,
    0 and 0. None when it is not."""
    from eth_keys import keys
    from eth_utils import keccak
    outer = _rlp_item(raw, 0)
    if outer is None or not outer[0] or outer[1] + outer[2] != len(raw):
        return None
    items_at, end = outer[1], outer[1] + outer[2]
    at, items = items_at, []
    while at < end:
        if len(items) == 9:
            return None
        item = _rlp_item(raw, at)
        if item is None or item[0] or item[1] + item[2] > end:
            return None
        items.append((item[1], item[2]))
        at = item[1] + item[2]
    if len(items) != 9 or items[3][1] not in (0, 20) or items[6][1] > 8 or items[7][1] > 32 or items[8][1] > 32:
        return None
    v, r, s = (int.from_bytes(raw[o:o + n], 'big') for o, n in items[6:9])
    if v >= 35:
        recid, suffix = (v - 35) % 2, _rlp_uint((v - 35) // 2) + b'\x80\x80'
    elif v in (27, 28):
        recid, suffix = v - 27, b''
    else:
        return None
    if s > SECP256K1_N // 2 or not 0 < r < SECP256K1_N or s == 0:
        return None
    digest = keccak(_rlp_list(raw[items_at:items[5][0] + items[5][1]] + suffix))
    try:
        signer = keys.Signature(vrs=(recid, r, s)).recover_public_key_from_msg_hash(digest).to_address()
    except Exception:
        return None
    return signer.lower(), items[5][0], items[5][1]


def stored_result_status(stored, order_id):
    """What the stored result's grammar reads from `stored` for order
    `order_id` (StoredResult), byte for byte as PoxMatching's decoder reads
    it: nothing trimmed, skipped or folded."""
    s = str(stored).encode('utf-8')
    if not s.startswith(b'v3:'):
        return StoredResult('notV3', None, None, None)
    none = StoredResult('noTransaction', None, None, None)
    if s[3:5] != b'0x':
        return none
    run = s[5:].split(b':', 1)[0]
    if (len(run) % 2 or len(run) > 2 * STORED_TRANSACTION_MAX_BYTES
            or any(c not in b'0123456789abcdef' for c in run)):
        return none
    raw = bytes.fromhex(run.decode('ascii'))
    found = _stored_transaction(raw)
    if found is None:
        return none
    signer, data_at, data_len = found
    data = raw[data_at:data_at + data_len]
    if data_len < 100 or data[:4] != ADD_RESULT_SELECTOR:
        return none
    called = int.from_bytes(data[4:36], 'big')
    offset = int.from_bytes(data[36:68], 'big')
    length = int.from_bytes(data[68:100], 'big')
    if (called > 2**64 - 1 or offset != 0x40 or length > data_len or data_len != 100 + (length + 31) // 32 * 32
            or any(data[100 + length:])):
        return none
    try:
        text = data[100:100 + length].decode('utf-8')
    except UnicodeDecodeError:
        return none
    if called != int(order_id):
        return StoredResult('otherOrder', called, signer, None)
    fields = text.split(':')
    code = fields[1] if len(fields) >= 2 else ''
    if not code or any(c not in '0123456789' for c in code):
        return StoredResult('noCode', called, signer, None)
    return StoredResult('decoded', called, signer, min(int(code), 2**64 - 1))


def canonical_transaction_text(text):
    """The trustedzone's transaction text in the stored result's form: for
    the three spellings of the same bytes the grammar refuses, hex without
    0x, the prefix 0X and upper-case digits (in any mix), 0x and the
    lower-case hex of those bytes; any other text as it stands."""
    text = str(text)
    body = text[2:] if text[:2] in ('0x', '0X') else text
    if body and len(body) % 2 == 0 and _HEX_DIGITS.fullmatch(body):
        return '0x' + body.lower()
    return text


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


def order_started_row_order(value):
    """The order id a started row names, or None for a value of another
    shape."""
    parts = str(value or '').strip().split(':')
    if len(parts) != 3 or parts[0] != ORDER_STARTED_ROW_VERSION:
        return None
    try:
        int(parts[2])
        return int(parts[1])
    except ValueError:
        return None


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

def get_node_geo():
    try:
        request = urllib.request.urlopen('https://ipinfo.io/json')
        data = json.loads(request.read().decode(request.info().get_param('charset') or 'utf-8'))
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


class ArchiveRefused(Exception):
    """Content the node refuses: an archive a fetch got that holds a member
    which is no regular file and no directory (regular_members), or a
    gateway's answer of a symbolic link (refuse_symlink_answer). `cid` names
    what was fetched, the CID or, for Kubo's release archive, its URL;
    str() is the reason."""

    def __init__(self, cid, reason):
        super().__init__(reason)
        self.cid = cid


def regular_members(tar, cid):
    """The members of the open archive `tar` (tarfile.TarFile), read to its
    end, where every one is a regular file or a directory as tarfile's
    TarInfo.isreg and TarInfo.isdir take it; a PAX or GNU header record that
    tarfile consumes is no member. Raises ArchiveRefused for `cid` where a
    member is of any other type (a symbolic or a hard link, a character or a
    block device, a FIFO, any other). Each unpack writes the members this
    returns and nothing else, so nothing of a refused archive is written."""
    members = tar.getmembers()
    for member in members:
        if not (member.isreg() or member.isdir()):
            raise ArchiveRefused(cid, f"the member {member.name[:120]!r} of {cid} is no regular file or directory")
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


def reusable_entry(path):
    """True where os.lstat reads a regular file or a directory at `path`,
    False where it reads no entry. An entry of any other kind (a symbolic
    link, a FIFO, a device, a socket) is removed as itself with os.unlink,
    which follows no link and removes nothing through it, and False is
    returned."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return False
    if stat.S_ISREG(mode) or stat.S_ISDIR(mode):
        return True
    os.unlink(path)
    return False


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
        self.client_connect_url = client_connect_url
        self.logger = logger
        self.cache = cache
        self.gateway = gateway_url.rstrip('/')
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
        """Check IPFS version and upgrade if necessary."""
        with upgrade_lock:
            self.logger.info("Checking IPFS version")
            version = self._get_ipfs_version_with_retries()
            if version is None:
                self.logger.error("Failed to get IPFS version after 10 attempts.")
                self.connected = False
                version = "0.0.0"

            if self._is_version_outdated(version):
                self.logger.info(f"IPFS version {version} is less than {self.kubo_version}, switching to local IPFS setup...")
                self.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
                run_subprocess(['systemctl', 'start', 'ipfs'], self.logger)
                self.api_base = self._parse_multiaddr(self.client_connect_url)

            # Second check after potential service start
            version = self._get_ipfs_version_with_retries()
            if version is None:
                self.logger.error("Failed to get IPFS version after 10 attempts. Proceeding with limited functionality.")
                self.connected = False
                version = "0.0.0"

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

    def _get_ipfs_version_with_retries(self, attempts=10, delay=1):
        """Retrieve IPFS version with retries."""
        version = None
        for _ in range(attempts):
            version = self.get_version()
            if version is not None:
                break
            time.sleep(delay)
        return version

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
        """Perform the actual IPFS upgrade steps."""
        run_subprocess(['systemctl', 'stop', 'ipfs'], self.logger)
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
        tar_url = self.kubo_url
        tar_file = os.path.join('/tmp', os.path.basename(tar_url))
        urllib.request.urlretrieve(tar_url, tar_file)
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
        run_subprocess(['systemctl', 'start', 'ipfs'], self.logger)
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

    def connect(self, attempts=3):
        attempt = 0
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
                if "127.0.0.1" in self.client_connect_url:
                    self.logger.warning("Restarting IPFS service")
                    try:
                        self.restart_ipfs_service()
                    except Exception as restart_error:
                        self.logger.error(f"Failed to restart IPFS service: {restart_error}")
                else:
                    self.logger.warning("Please verify your IPFS host is operational")
                attempt += 1
                # Add small delay between retries
                if attempt < attempts:
                    import time
                    time.sleep(1)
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
        node that wrote it, so a record alone is not a source."""
        own = self._api_call('id', timeout=10).get('ID')
        resp = self._api_call('routing/findprovs',
                              params={'arg': cid, 'num-providers': 3, 'timeout': f'{lookup_seconds}s'},
                              stream=True, timeout=lookup_seconds + 30)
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
        it; `cid` is remembered for reprovide_recent. Returns at once; never
        raises."""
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

    def _api_call(self, command, params=None, files=None, data=None, stream=False, timeout=None):
        if params is None:
            params = {}
        url = f"{self.api_base}/api/v0/{command}"
        kwargs = {'params': params, 'timeout': self.ipfs_timeout if timeout is None else timeout}
        if files:
            kwargs['files'] = files
        if data:
            kwargs['data'] = data
        if stream:
            kwargs['stream'] = True
        resp = self.session.post(url, **kwargs)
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
                                 **kwargs) -> requests.Response:
        import http.client
        from requests.exceptions import ConnectionError, Timeout
        delay = backoff_factor
        last_exc = None
        for attempt in range(1, max_retries + 1):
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
                    raise
                else:
                    resp.raise_for_status()
            reason = f"exception {last_exc!r}" if last_exc else f"status {resp.status_code}"
            self.logger.warning(
                "[%s/%s] %s %s failed with %s; retrying in %.1fs …",
                attempt, max_retries, method.upper(), url,
                reason, delay
            )
            time.sleep(delay)
            delay *= 2
        raise RuntimeError("Exceeded max retries in _http_request_with_retry")


    # Bounds of one swarm pin a download makes (pin_add_watched): the Kubo-side
    # limit of the whole pin, and the longest pause between fetched blocks.
    DOWNLOAD_PIN_SECONDS = 3600
    DOWNLOAD_PIN_STALL_SECONDS = 120

    def download(self, data):
        """Fetch the CID `data` into target/<cid> unless the cache holds it.
        The connected Kubo is asked first: a CID it pins is read from it, one
        it does not pin is pinned from the swarm (pin_add_watched, bounded by
        DOWNLOAD_PIN_SECONDS and DOWNLOAD_PIN_STALL_SECONDS, after the provider
        connection check) and then read. The gateway is the fallback when that
        fails or no Kubo is connected, and what it fetches is added and pinned
        to a connected Kubo. Files come as they are, directories as tar."""
        out_path = os.path.join(self.target, data)

        # The cache flag records a fetch; the bytes may be gone since (a
        # cleared cache directory, a removed image tree), so the fetch is
        # skipped only while the path exists. The path's mtime is set on each
        # reuse, so an image tree's age counts from its last use (image_trees).
        # It is reused only as a regular file or a directory: reusable_entry
        # removes an entry of another kind as itself, flag or no flag, and the
        # CID is fetched again.
        reusable = reusable_entry(out_path)
        if self.cache.contains(data) and reusable:
            self.logger.info(f"{data} found in local cache, skipping download")
            os.utime(out_path, None)
            return
        if self.cache.contains(data):
            self.logger.info(f"{data} cache flag set but file missing on disk; refetching")

        os.makedirs(os.path.dirname(out_path), exist_ok=True)

        if not self.connected:
            self.connected = self.connect()
        if self.connected:
            try:
                self._download_through_kubo(data, out_path)
                self.cache.add(data)
                return
            # Content the node refuses ends the fetch: the gateway is not asked.
            except ArchiveRefused:
                raise
            except Exception as e:
                if self.gateway is None:
                    raise
                self.logger.warning(f"{data}: the fetch through the local IPFS failed ({e}); trying the gateway")
        elif self.gateway is None:
            raise Exception(f"{data}: no IPFS connection and no gateway configured")

        self.logger.info(f"{data}: downloading from the IPFS gateway {self.gateway}")
        self.fetch_ipfs_content(data, output=out_path)
        self._post_download_processing(data, out_path)

    # How often, and how far apart, the gateway is asked for an order's
    # artefact before the swarm path is taken (download_artefact).
    ARTEFACT_GATEWAY_ATTEMPTS = 3
    ARTEFACT_GATEWAY_DELAY_SECONDS = 5

    def download_artefact(self, data):
        """Fetch the CID `data` of an order's artefact (its challenge, code or
        input) into target/<cid> unless the cache holds it: the gateway first,
        ARTEFACT_GATEWAY_ATTEMPTS times, since the client delivered the
        artefact to the public intake, which pinned it on the bootnode the
        gateway serves, and what the gateway serves is added and pinned to the
        connected Kubo; then download(), whose swarm pin waits
        DOWNLOAD_PIN_STALL_SECONDS for a block before its own gateway
        fallback. Without a gateway it is download() alone. The path is reused
        only as a regular file or a directory (reusable_entry, as in
        download()). Content the node refuses (ArchiveRefused), from the
        gateway or from download(), is raised at once: no further attempt or
        source is asked for it."""
        out_path = os.path.join(self.target, data)
        reusable = reusable_entry(out_path)
        if self.cache.contains(data) and reusable:
            self.logger.info(f"{data} found in local cache, skipping download")
            os.utime(out_path, None)
            return
        if self.gateway is not None:
            for attempt in range(1, self.ARTEFACT_GATEWAY_ATTEMPTS + 1):
                try:
                    os.makedirs(os.path.dirname(out_path), exist_ok=True)
                    self.logger.info(f"{data}: downloading the artefact from the IPFS gateway {self.gateway}")
                    self.fetch_ipfs_content(data, output=out_path)
                    self._post_download_processing(data, out_path)
                    return
                except ArchiveRefused:
                    raise
                except Exception as e:
                    self.logger.info(f"{data}: the gateway did not serve the artefact "
                                     f"(attempt {attempt}/{self.ARTEFACT_GATEWAY_ATTEMPTS}: {e})")
                    if attempt < self.ARTEFACT_GATEWAY_ATTEMPTS:
                        time.sleep(self.ARTEFACT_GATEWAY_DELAY_SECONDS)
        self.download(data)

    def _download_through_kubo(self, data, out_path):
        """Read `data` from the connected Kubo: pinned already, or pinned now
        from the swarm, whose failure redials the configured providers
        (_ensure_provider_path with suspect=True) before it is raised. A read
        that fails goes through _handle_download_error, which restarts a local
        daemon and raises; content the node refuses (ArchiveRefused) is raised
        as it is, with no restart."""
        if self.is_pinned(data):
            self.logger.info(f"{data} is pinned locally, downloading from local IPFS")
        else:
            self.logger.info(f"{data} is not pinned locally, pinning it from the IPFS swarm")
            self._ensure_provider_path()
            try:
                self.pin_add_watched(data, self.DOWNLOAD_PIN_SECONDS, lambda: None,
                                     stall=self.DOWNLOAD_PIN_STALL_SECONDS)
            except Exception:
                self._ensure_provider_path(suspect=True)
                raise
        try:
            self._download_from_local_ipfs(data, out_path)
        except ArchiveRefused:
            raise
        except Exception as e:
            self._handle_download_error(e, data, out_path)

    def _post_download_processing(self, data, out_path):
        """
        Perform post-download actions like adding to IPFS and pinning if connected.
        """
        self.cache.add(data)
        if self.connected:
            try:
                self.add_path(out_path)
                self.pin_add(data)
            except Exception as e:
                self.logger.warning(f"Failed to add/pin after gateway download for {data}: {e}")

    def _download_from_local_ipfs(self, data, out_path):
        """
        Download content from local IPFS, handling file or directory cases.
        """
        # Clean up any existing conflicting path to avoid OS errors
        if os.path.exists(out_path):
            if os.path.isdir(out_path):
                shutil.rmtree(out_path, ignore_errors=True)
                self.logger.debug(f"Removed existing directory {out_path} for clean download")
            else:
                os.remove(out_path)
                self.logger.debug(f"Removed existing file {out_path} for clean download")
        try:
            # Try as plain file without compression
            params = {'arg': data}
            resp = self._api_call('get', params=params, stream=True)
            resp.raw.decode_content = False  # Ensure raw bytes
            with open(out_path, 'wb') as f:
                shutil.copyfileobj(resp.raw, f)

            # Check if the downloaded file is a tar and extract if so (for wrapped single files)
            if tarfile.is_tarfile(out_path):
                temp_dir = out_path + '.temp'
                os.makedirs(temp_dir, exist_ok=True)
                try:
                    with tarfile.open(out_path, 'r:*') as tar:
                        members = [m for m in regular_members(tar, data) if not m.name.startswith('PaxHeaders.0')]
                        tar.extractall(path=temp_dir, members=members)
                except ArchiveRefused:
                    os.remove(out_path)
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    raise
                os.remove(out_path)  # Remove the tar after extraction
                contents = os.listdir(temp_dir)
                if len(contents) == 1:
                    item_path = os.path.join(temp_dir, contents[0])
                    if os.path.isfile(item_path):
                        shutil.move(item_path, out_path)
                        self.logger.debug(f"Extracted single file to {out_path}")
                    else:
                        # Single dir, move its contents
                        sub_dir = item_path
                        os.makedirs(out_path, exist_ok=True)
                        for sub_item in os.listdir(sub_dir):
                            shutil.move(os.path.join(sub_dir, sub_item), out_path)
                        self.logger.debug(f"Extracted directory contents to {out_path}")
                else:
                    # Multiple items, move all to out_path dir
                    os.makedirs(out_path, exist_ok=True)
                    for item in contents:
                        shutil.move(os.path.join(temp_dir, item), out_path)
                    self.logger.debug(f"Extracted multiple items to {out_path}")
                shutil.rmtree(temp_dir, ignore_errors=True)
        except ArchiveRefused:
            raise
        except Exception as e:
            error_msg = str(e).lower()
            if "file is not regular" in error_msg or "this dag node is a directory" in error_msg:
                self._download_directory_as_tar(data, out_path)
            else:
                raise

    def _download_directory_as_tar(self, data, out_path):
        """
        Download directory as tar archive and extract it.
        """
        self.logger.info(f"Detected directory CID {data}; downloading as archive and extracting")
        params = {'arg': data, 'archive': 'true', 'compress': 'true', 'compression-level': '9'}
        resp = self._api_call('get', params=params, stream=True)
        temp_tar = os.path.join(self.target, f"{data}.tar.gz")
        try:
            with open(temp_tar, 'wb') as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            os.makedirs(out_path, exist_ok=True)
            with tarfile.open(temp_tar, 'r:gz') as tar:
                members = [m for m in regular_members(tar, data) if not m.name.startswith('PaxHeaders.0')]
                for member in members:
                    parts = member.name.split('/')
                    if parts and parts[0] == data:
                        member.name = '/'.join(parts[1:])
                    if member.name:
                        tar.extract(member, path=out_path)
                    else:
                        self.logger.debug(f"Skipping empty name member for {data}")
        except ArchiveRefused:
            shutil.rmtree(out_path, ignore_errors=True)
            raise
        finally:
            if os.path.exists(temp_tar):
                os.remove(temp_tar)


    def _handle_download_error(self, e, data, out_path):
        """
        Handle errors during download, including service restarts.
        """
        self.logger.warning(f"Error while downloading file {data}: {e}")
        if "127.0.0.1" in self.client_connect_url:
            self.logger.warning("Restarting IPFS service")
            self.restart_ipfs_service()
        else:
            self.logger.warning("Please make sure your IPFS host is working properly")
        raise e

    def fetch_ipfs_content(self, cid: str, output: str = None) -> None:
        """
        Fetch content from IPFS gateway, determining if it's a file or folder.
        An answer of a symbolic link (refuse_symlink_answer), to the probe or
        to the fetch, raises ArchiveRefused before anything is written.
        """
        if output is None:
            output = cid

        try:
            is_folder = self.is_ipfs_folder(cid)
            url = f"{self.gateway}/ipfs/{cid}?format=tar" if is_folder else f"{self.gateway}/ipfs/{cid}"
            resp = self._http_request_with_retry("get", url, stream=True, timeout=60)
            resp.raise_for_status()
            try:
                refuse_symlink_answer(cid, resp)
            except ArchiveRefused:
                resp.close()
                raise
            resp.raw.decode_content = True

            os.makedirs(os.path.dirname(output) or ".", exist_ok=True)

            if is_folder:
                temp_tar = os.path.join(os.path.dirname(output), f"temp_{cid}.tar")
                try:
                    with open(temp_tar, "wb") as f:
                        shutil.copyfileobj(resp.raw, f)
                    os.makedirs(output, exist_ok=True)
                    with tarfile.open(temp_tar, "r") as tar:
                        for member in regular_members(tar, cid):
                            parts = member.name.split('/')
                            if parts and parts[0] == cid:
                                member.name = '/'.join(parts[1:])
                            if member.name:
                                tar.extract(member, path=output)
                            else:
                                self.logger.debug(f"Skipping empty name member for {cid}")
                    self.logger.debug(f"Downloaded and extracted folder {output}")
                except ArchiveRefused:
                    shutil.rmtree(output, ignore_errors=True)
                    raise
                finally:
                    if os.path.exists(temp_tar):
                        os.remove(temp_tar)
            else:
                with open(output, "wb") as f:
                    shutil.copyfileobj(resp.raw, f)
                self.logger.debug(f"Downloaded file {output}")
        except Exception as e:
            raise

    def is_ipfs_folder(self, path: str) -> bool:
        """
        Check if the IPFS path is a folder by attempting to fetch the directory listing.
        An answer of a symbolic link raises ArchiveRefused (refuse_symlink_answer).
        """
        url = f"{self.gateway}/ipfs/{path}/"
        for attempt in range(10):
            try:
                resp = self.session.get(url, timeout=10)
                refuse_symlink_answer(path, resp)
                if resp.status_code == 200 and '<a href="/ipfs/' in resp.text:
                    self.logger.info(f"IPFS path {path} is a folder")
                    return True
                elif resp.status_code == 200:
                    self.logger.info(f"IPFS path {path} is a file")
                    return False
            except requests.RequestException as e:
                self.logger.debug(f"Attempt {attempt+1} failed to check if folder: {e}")
            time.sleep(1)
        raise Exception(f"Unable to determine if {path} is file or folder after 10 attempts")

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
        `attempts` times `delay` seconds apart. A spool whose pin does not
        land stays for drain_pending_pins. Never raises."""
        cid = self.cid_of(content_bytes)
        # Spooled before the pin is queued: the bytes outlive the process, and
        # drain_pending_pins pins them after a restart.
        self._spool_pending_pin(cid, content_bytes, name)

        def _work():
            for attempt in range(attempts):
                try:
                    # add_bytes_raw raises off self.connected without calling
                    # the API; the connection is re-established first.
                    if not self.connected:
                        if self.connect():
                            self.connected = True
                        else:
                            raise Exception("Failed to connect to IPFS for background pin")
                    stored = self.add_bytes_raw(content_bytes, name=name)
                    if stored == cid:
                        self.cache.add(cid)
                        self._unspool_pending_pin(cid)
                        self.logger.info(f"Pinned {name} -> {cid} (background)")
                        self.provide(cid)
                        return
                    # The spool is kept: the bytes are not pinned under the
                    # CID the caller published.
                    self.logger.warning(
                        f"Background pin of {name}: IPFS stored {stored}, expected {cid}")
                    return
                except Exception as e:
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
        and return how many landed. A spool whose bytes do not hash to the CID
        it is filed under is discarded. Returns 0 when no Kubo answers; the
        first failed add ends the pass and marks the client disconnected."""
        try:
            d = self._pending_pin_dir()
            names = [n for n in os.listdir(d)
                     if not n.endswith('.name') and not n.endswith('.tmp')]
        except Exception as e:
            self.logger.warning(f"Could not list pending pins: {e}")
            return 0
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
                with open(path, 'rb') as f:
                    content = f.read()
            except Exception as e:
                self.logger.warning(f"Could not read spooled pin {cid}: {e}")
                continue
            if self.cid_of(content) != cid:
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
                stored = self.add_bytes_raw(content, name=label)
                if stored == cid:
                    self.cache.add(cid)
                    self._unspool_pending_pin(cid)
                    self.logger.info(f"Pinned queued {label} -> {cid}")
                    self.provide(cid)
                    done += 1
                else:
                    self.logger.warning(
                        f"Queued pin {label}: IPFS stored {stored}, expected {cid}")
            except Exception as e:
                self.logger.warning(f"Queued pin {cid} failed: {e}")
                self.connected = False
                break
        return done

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
        if not self.connected:
            raise Exception("Not connected")
        params = {}
        files = None
        if os.path.isfile(path):
            files = {'file': (os.path.basename(path), open(path, 'rb'))}
        elif os.path.isdir(path):
            files = []
            base_dir = os.path.basename(path)
            for root, _, fnames in os.walk(path):
                for fname in fnames:
                    fullp = os.path.join(root, fname)
                    relp = os.path.relpath(fullp, path)
                    api_path = f"{base_dir}/{relp}"
                    files.append(('file', (api_path, open(fullp, 'rb'))))
        else:
            raise ValueError(f"Path {path} is neither file nor directory")
        resp = self._api_call('add', params=params, files=files)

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

    def _prepare_files_for_add(self, path):

        """
        Prepare files tuple for IPFS add API, handling both files and directories.
        """
        files = None
        if os.path.isfile(path):
            files = {'file': (os.path.basename(path), open(path, 'rb'))}
        elif os.path.isdir(path):
            files = []
            base_dir = os.path.basename(path)
            for root, _, fnames in os.walk(path):
                for fname in fnames:
                    fullp = os.path.join(root, fname)
                    relp = os.path.relpath(fullp, path)
                    api_path = f"{base_dir}/{relp}"
                    files.append(('file', (api_path, open(fullp, 'rb'))))
        else:
            raise ValueError(f"Path {path} is neither file nor directory")
        return files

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
        if time.time() - _ipfs_last_restart[0] < IPFS_RESTART_COOLDOWN:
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
        # One daemon is shared by every network thread, and its restart fails
        # every other thread's call in flight with connection refused. The lock
        # serializes the restarts; a thread arriving within
        # IPFS_RESTART_COOLDOWN of one reconnects instead of restarting again.
        with _ipfs_restart_lock:
            since = time.time() - _ipfs_last_restart[0]
            if since < IPFS_RESTART_COOLDOWN:
                self.logger.info(
                    f"IPFS restarted {since:.1f}s ago; reconnecting instead of restarting again.")
                self.connected = self.connect()
                return
            _ipfs_last_restart[0] = time.time()
        try:
            result = subprocess.run(
                ['systemctl', 'restart', 'ipfs'],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE
            )
            self.logger.info("IPFS service restarted successfully.")
            self.connected = self.connect()
            # Spooled pins are added and pinned before repo_gc, which collects
            # unpinned blocks.
            self.drain_pending_pins()
            self.repo_gc()
        except subprocess.CalledProcessError as e:
            self.logger.warning(f"Failed to restart local IPFS service. Error: {e.stderr.decode().strip()}")

    def download_many(self, lst, attempts=1, delay=0, artefacts=False):
        """Fetch every CID of `lst`, each with download(), or with
        download_artefact() when `artefacts`; False when one of them stays
        unfetched after `attempts` tries `delay` seconds apart."""
        fetch = self.download_artefact if artefacts else self.download
        for data in lst:
            self.logger.debug(f'Downloading {data}')
            if retry(fetch, data, attempts=attempts, delay=delay)[0] is False:
                return False
        return True

    def pin_add(self, hash, timeout=None):
        if not self.connected:
            return
        try:
            self._api_call('pin/add', params={'arg': hash}, timeout=timeout)
            self._pin_fail_streak = 0
        except Exception as e:
            error_message = str(e).lower()
            if 'not pinned' in error_message or 'pinned indirectly' in error_message:
                self._pin_fail_streak = 0
                return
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
        if not self.connected:
            return
        try:
            self._api_call('pin/rm', params={'arg': hash})
        except Exception as e:
            error_message = str(e).lower()
            if 'not pinned' in error_message or 'pinned indirectly' in error_message:
                return
            self.logger.info(f'error while removing pin')
            self.logger.error(e)
            raise

    def open_ipfs_path(self, path, seconds):
        """The bytes at `path` (/ipfs/<cid>/...) as a stream to read(n) and
        close(), which Kubo ends after `seconds`. Raises FileNotFoundError when
        the tree has no such path."""
        try:
            resp = self._api_call('cat', params={'arg': path, 'timeout': f'{seconds}s'}, stream=True,
                                  timeout=seconds + 30)
        except Exception as e:
            if 'no link named' in str(e):
                raise FileNotFoundError(path) from e
            raise
        return _ResponseStream(resp)

    def ipfs_cumulative_size(self, cid, timeout=60):
        """The size in bytes the root block of `cid` declares for the whole
        tree (files/stat CumulativeSize); only that block is fetched. The
        publisher writes that number, so it bounds nothing by itself."""
        stat = self._api_call('files/stat', params={'arg': f'/ipfs/{cid}', 'timeout': f'{timeout}s'},
                              timeout=timeout + 30)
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
        otherwise."""
        try:
            self._api_call('pin/rm', params={'arg': cid}, timeout=120)
        except Exception as e:
            if 'not pinned' not in str(e).lower():
                raise
        if cid in self.recursive_pins():
            raise Exception(f"pin/rm {cid} left it pinned")

    def repo_gc_streamed(self):
        """repo/gc, read to its end: the collector waits for every pin in
        flight and then runs for as long as the repository needs, so no read
        timeout applies."""
        resp = self._api_call('repo/gc', stream=True, timeout=(30, None))
        try:
            for _ in resp.iter_lines():
                pass
        finally:
            resp.close()

    def pin_add_watched(self, cid, timeout, watch, interval=10, stall=None):
        """pin/add `cid` while `watch()` is asked every `interval` seconds
        whether to go on. When it returns a reason, or raises three times in a
        row, or the pin's progress count (the blocks fetched, which Kubo
        reports every half second) has not grown for `stall` seconds, the
        request is closed, which ends the pin in Kubo, and PinAborted(reason)
        is raised; the blocks fetched so far stay unpinned for the collector."""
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

    def is_pinned(self, cid: str) -> bool:
        """Whether the connected Kubo pins `cid` recursively, as pin_add and
        pin_add_watched pin. The question is put with type=recursive: without
        a type Kubo also rules out an indirect pin, which walks the DAG of
        every recursive pin it holds (minutes on a node holding image trees),
        and a CID pinned indirectly is read like one not pinned, pinned
        recursively first. A failed pin/ls for one CID says nothing about the
        connection, so the client is not marked disconnected."""
        if not self.connected:
            return False
        try:
            self._api_call('pin/ls', params={'arg': cid, 'type': 'recursive'}, timeout=self.PIN_STATUS_SECONDS)
            return True
        except Exception as e:
            if 'not pinned' in str(e).lower():
                return False
            self.logger.warning(f'Pin status check failed for {cid!r}: {e}')
            return False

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
        prefix = "Qm"
        legacy_path = "../" + hash
        if not os.path.exists(hash) and not os.path.exists(legacy_path):
            self.cache.rem(hash)
            logger.warning(f"The paths '{hash}' or '{legacy_path}' do not exist.")
        if os.path.exists(hash):
          if not os.path.isdir(hash):
            os.remove(hash) if hash.startswith(prefix) else None
            return
        if os.path.exists(legacy_path):
          if not os.path.isdir(legacy_path):
            os.remove(legacy_path) if hash.startswith(prefix) else None
            return
        target_directory = hash
        if os.path.isdir(target_directory):
          for item_name in os.listdir(target_directory):
            if item_name.startswith(prefix):
                item_path = os.path.join(target_directory, item_name)
                try:
                    if os.path.isfile(item_path) or os.path.islink(item_path):
                        os.remove(item_path)
                    elif os.path.isdir(item_path):
                        shutil.rmtree(item_path)
                except Exception as e:
                    self.logger.error(f"Error while removing '{item_path}': {e}")
                    raise
        target_directory = "../" + hash
        if os.path.isdir(target_directory):
          for item_name in os.listdir(target_directory):
            if item_name.startswith(prefix):
                item_path = os.path.join(target_directory, item_name)
                try:
                    if os.path.isfile(item_path) or os.path.islink(item_path):
                        os.remove(item_path)
                    elif os.path.isdir(item_path):
                        shutil.rmtree(item_path)
                except Exception as e:
                    self.logger.error(f"Error while removing '{item_path}': {e}")
                    raise
        self.cache.rem(hash)

    def repo_gc(self):
        if not self.connected:
            return
        try:
            self._api_call('repo/gc')
        except Exception as e:
            self.logger.info(f'error while performing garbage collect')
            self.logger.error(e)
            raise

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


class ListCacheWithTimestamp:
    """
    A cache that stores unique items with associated timestamps using OrderedDict.
    It can migrate existing cache files from a JSON list format to a JSON dict format with timestamps.
    Attributes:
        items_limit (int): The maximum number of items the cache can hold.
        filepath (str): The path to the JSON file used for persisting the cache.
        mem (OrderedDict): In-memory storage of cache items with timestamps.
    """
    def __init__(self, items_limit, filepath):
        """
        Initialize the ListCacheWithTimestamp instance.
        Args:
            items_limit (int): The maximum number of items the cache can hold.
            filepath (str): The path to the JSON file used for persisting the cache.
        """
        self.items_limit = items_limit
        self.filepath = filepath
        self.mem = self._load_cache()
    def _load_cache(self):
        """
        Load the cache from the JSON file. If the file contains a list, migrate it to include timestamps.
        If the file does not exist or is corrupted, initialize an empty cache.
        Returns:
            OrderedDict: The in-memory cache with items and their timestamps.
        """
        if not os.path.exists(self.filepath):
            initial_mem = OrderedDict()
            self._update_file(initial_mem)
            return initial_mem
        try:
            with open(self.filepath, 'r', encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    # Migrate list to OrderedDict with timestamps
                    current_time = time.time()
                    entries = OrderedDict()
                    for item in data:
                        if looks_like_cid(item):
                            entries[item] = {'timestamp': current_time}
                    self._update_file(entries)
                    return entries
                elif isinstance(data, dict):
                    # Ensure all entries have a 'timestamp'. The cache names
                    # pins, so a key that is not a CID is left out.
                    entries = OrderedDict()
                    updated = False
                    for key, value in data.items():
                        if not looks_like_cid(key):
                            updated = True
                            continue
                        if not isinstance(value, dict) or 'timestamp' not in value:
                            value = {'timestamp': time.time()}
                            updated = True
                        entries[key] = value
                    if updated:
                        self._update_file(entries)
                    return entries
                else:
                    initial_mem = OrderedDict()
                    self._update_file(initial_mem)
                    return initial_mem
        except (json.JSONDecodeError, TypeError) as e:
            initial_mem = OrderedDict()
            self._update_file(initial_mem)
            return initial_mem
    def _update_file(self, mem=None):
        """
        Update the cache file with the current in-memory data.
        Args:
            mem (OrderedDict, optional): The in-memory cache to be saved. Defaults to self.mem.
        """
        mem = mem if mem is not None else self.mem
        try:
            with open(self.filepath, 'w', encoding='utf-8') as f:
                # Serialize the cache as a dictionary with items and their timestamps
                json.dump(mem, f, indent=4)
        except IOError as e:
            return
    def add(self, value):
        """
        Add a unique value to the cache with the current timestamp. If the cache exceeds the items_limit,
        the oldest item is evicted.
        Args:
            value (str): The value to add to the cache.
        """
        # The cache names pins; a value that is not a CID is not recorded.
        if not looks_like_cid(value):
            return
        current_time = time.time()
        if value in self.mem:
            # Update the timestamp for existing value
            self.mem[value]['timestamp'] = current_time
            # Moved to the end, so eviction takes the least recently added entry.
            self.mem.move_to_end(value)
        else:
            self.mem[value] = {'timestamp': current_time}
            if len(self.mem) > self.items_limit:
                popped_item, _ = self.mem.popitem(last=False)
        self._update_file()
    def get(self, value):
        """
        Retrieve a value from the cache.
        Args:
            value (str): The value to retrieve.
        Returns:
            str or None: The value if it exists in the cache; otherwise, None.
        """
        if value in self.mem:
            return value
        return None
    def rem(self, value):
        """
        Remove a value from the cache.
        Args:
            value (str): The value to remove.
        """
        if value in self.mem:
            del self.mem[value]
            self._update_file()
    def contains(self, value):
        """
        Check if a value exists in the cache.
        Args:
            value (str): The value to check.
        Returns:
            bool: True if the value exists in the cache; otherwise, False.
        """
        presence = value in self.mem
        return presence
    @property
    def get_values(self):
        """
        Get all values in the cache.
        Returns:
            list: A list of all values in the cache.
        """
        return list(self.mem.keys())
    def get_timestamp(self, value):
        """
        Get the timestamp of a specific entry.
        Args:
            value (str): The value whose timestamp is to be retrieved.
        Returns:
            float or None: The timestamp if the value exists; otherwise, None.
        """
        entry = self.mem.get(value)
        timestamp = entry['timestamp'] if entry else None
        return timestamp
    def __iter__(self):
        """
        Make the object iterable over its values.
        Returns:
            iterator: An iterator over the cached values.
        """
        return iter(self.mem.keys())
    def __len__(self):
        """
        Return the number of items in the cache.
        Returns:
            int: The number of items in the cache.
        """
        length = len(self.mem)
        return length
    def __contains__(self, item):
        """
        Check if an item exists in the cache.
        Args:
            item (str): The item to check.
        Returns:
            bool: True if the item exists; otherwise, False.
        """
        presence = item in self.mem
        return presence
    def wipe(self):
        self.mem = OrderedDict()
        self._update_file()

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
def parse_transaction_bytes_ut(contract_abi, bytes_input):
    import rlp
    from rlp.sedes import big_endian_int, Binary, binary
    from eth_utils import keccak, to_checksum_address, decode_hex
    from eth_keys import keys
    from web3 import Web3
    # Define the signed transaction class
    class SignedTransaction(rlp.Serializable):
        fields = [
            ("nonce", big_endian_int),
            ("gasPrice", big_endian_int),
            ("gas", big_endian_int),
            ("to", Binary.fixed_length(20, allow_empty=True)),
            ("value", big_endian_int),
            ("data", binary),
            ("v", big_endian_int),
            ("r", big_endian_int),
            ("s", big_endian_int),
        ]
    # Define the unsigned transaction class
    class UnsignedTransaction(rlp.Serializable):
        fields = [
            ("nonce", big_endian_int),
            ("gasPrice", big_endian_int),
            ("gas", big_endian_int),
            ("to", Binary.fixed_length(20, allow_empty=True)),
            ("value", big_endian_int),
            ("data", binary),
        ]
    # Convert hex string to bytes if necessary
    if isinstance(bytes_input, str):
        bytes_input = bytes_input.strip()
        if bytes_input.startswith("0x"):
            bytes_input = decode_hex(bytes_input)
        else:
            bytes_input = bytes.fromhex(bytes_input)
    # Decode the transaction using RLP
    try:
        tx = rlp.decode(bytes_input, SignedTransaction)
    except Exception as e:
        print(f"Error decoding transaction: {e}")
        return None
    # Create an unsigned transaction instance
    unsigned_tx = UnsignedTransaction(
        nonce=tx.nonce,
        gasPrice=tx.gasPrice,
        gas=tx.gas,
        to=tx.to,
        value=tx.value,
        data=tx.data,
    )
    # Create a Web3 instance
    w3 = Web3(Web3.HTTPProvider("https://core.bloxberg.org"))
    # Compute the transaction hash (the message hash used for signing)
    tx_hash = keccak(rlp.encode(unsigned_tx))
    # Recover the sender's public key and address
    v = tx.v
    if v >= 35:
        # EIP-155
        chain_id = (v - 35) // 2
        v_standard = v - (chain_id * 2 + 35) + 27
    else:
        chain_id = None
        v_standard = v
    try:
        sender_address = w3.eth.account.recover_transaction(bytes_input)
    except Exception as e:
        print(f"Error recovering sender address: {e}")
        return None
    # Decode the function input data
    try:
        contract = w3.eth.contract(abi=contract_abi)
        decoded_function = contract.decode_function_input(tx.data)
        function_name = decoded_function[0].fn_name
        params = decoded_function[1]
    except Exception as e:
        print(f"Error decoding function input: {e}")
        return None
    # Prepare the result
    result = {
        "from": sender_address,
        "to": to_checksum_address(tx.to) if tx.to else None,
        "nonce": tx.nonce,
        "gasPrice": tx.gasPrice,
        "gas": tx.gas,
        "value": tx.value,
        "function_name": function_name,
        "params": params,
        "transaction_hash": "0x" + keccak(bytes_input).hex(),
        "result": params["_result"] if "_result" in params else None,
    }
    return result
