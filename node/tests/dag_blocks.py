"""IPFS blocks built in memory with their CIDs, and a stand-in of Kubo's
block/stat and block/get over the blocks a repository holds, for the tests
of the agent's count of a DAG's local bytes (utils.Storage.local_size, the
walk of its blocks, Storage._walk_blocks).

A raw block is named by its CIDv1 of codec raw (0x55), a dag-pb node by its
CIDv1 of codec dag-pb (0x70) or by its CIDv0, a dag-cbor block by its CIDv1
of codec dag-cbor (0x71); each CID holds the sha2-256 of the block's bytes.
A dag-pb node is encoded here with the module's own protobuf writer, links
before the data as Kubo writes them unless the test asks otherwise.

The stand-in (BlockKubo) answers as Storage._api_call returns Kubo 0.43.1's
answers: block/get of a block it holds, status 200 and the block's bytes;
block/stat and block/get with offline=true of a block it does not hold,
status 500 and `block was not found locally (offline): ipld: could not find
<cid>` at once, which _api_call raises as `IPFS API error: <url> 500 -
<text>`. block/stat of a block it holds answers {"Key": <cid>, "Size": <its
bytes>}, the form of Kubo's API reference. A call that waits past the
`timeout` option it is given answers status 500 `context deadline exceeded`
then, as Kubo 0.43.1 answered files/stat of a root it did not hold at its
time-out. A call made to give no answer waits the time-out its request was
given and raises requests' ReadTimeout. A files/stat that carries with-local raises
AssertionError: no call of the agent asks it."""
import base64
import hashlib
import json
import threading
import time

import requests

API ="http://127.0.0.1:5001/api/v0"
RAW, DAG_PB, DAG_CBOR = 0x55, 0x70, 0x71
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def varint(n):
    """The protobuf (and multiformats) varint of `n`."""
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def field(number, wire, payload):
    """A protobuf field: `payload` as a varint's bytes (wire 0) or as the
    bytes of a length-delimited field (wire 2)."""
    tag = varint((number << 3) | wire)
    return tag + (varint(len(payload)) + payload if wire == 2 else payload)


def cid_text(binary):
    """The canonical text of a binary CID: base58btc for a CIDv0, 'b' and
    lower-case base32 for a CIDv1."""
    if len(binary) == 34 and binary[:2] == b"\x12\x20":
        number, text = int.from_bytes(binary, "big"), ""
        while number:
            number, digit = divmod(number, 58)
            text = BASE58[digit] + text
        return text
    return "b" + base64.b32encode(binary).decode("ascii").lower().rstrip("=")


def error(command, message):
    """What Storage._api_call raises for Kubo's answer of status 500 whose
    Message is `message`."""
    return Exception(f"IPFS API error: {API}/{command} 500 - "
                     + json.dumps({"Message": message, "Code": 0, "Type": "error"}))


class Blocks:
    """Blocks by CID text (`blocks`), the binary CID of each (`binary`) and
    the CIDs a dag-pb node links, in their order (`children`)."""

    def __init__(self):
        self.blocks, self.binary, self.children = {}, {}, {}

    def put(self, block, codec, v0=False):
        digest = hashlib.sha256(block).digest()
        binary = (b"\x12\x20" + digest) if v0 else bytes([0x01]) + varint(codec) + b"\x12\x20" + digest
        cid = cid_text(binary)
        self.blocks[cid], self.binary[cid] = block, binary
        self.children.setdefault(cid, [])
        return cid

    def raw(self, content):
        """A raw block of `content`."""
        return self.put(content, RAW)

    def cbor(self, content):
        """A block of codec dag-cbor, its bytes `content`."""
        return self.put(content, DAG_CBOR)

    def node(self, links, data=b"\x08\x01", v0=False, data_first=False, size=None):
        """A dag-pb node of `links` [(name, cid)] (each with the Tsize 7) and
        the Data `data`, links before the data unless `data_first`. Where
        `size` is given, the data is a UnixFS message of Type directory and
        a Data field of zero bytes long enough that the block holds exactly
        `size` bytes."""
        encoded = b"".join(field(2, 2, field(1, 2, self.binary[cid]) + field(2, 2, name.encode())
                                 + field(3, 0, varint(7))) for name, cid in links)
        if size is not None:
            pad = max(0, size - len(encoded) - 8)
            while True:
                data = field(1, 0, varint(1)) + field(2, 2, bytes(pad))
                total = len(encoded) + len(field(1, 2, data))
                if total == size:
                    break
                if total > size:
                    raise ValueError(f"no node of {len(links)} links holds only {size} bytes")
                pad += 1
        block = (field(1, 2, data) + encoded) if data_first else (encoded + field(1, 2, data))
        cid = self.put(block, DAG_PB, v0)
        self.children[cid] = [child for _, child in links]
        return cid

    def size(self, cid):
        return len(self.blocks[cid])

    def reached(self, root, held):
        """The CIDs of the distinct blocks of `held` reached from `root`
        through blocks of `held`: what the walk counts."""
        seen, todo, out = {root}, [root], []
        while todo:
            cid = todo.pop()
            if cid not in held:
                continue
            out.append(cid)
            for child in self.children[cid]:
                if child not in seen:
                    seen.add(child)
                    todo.append(child)
        return out

    def counted(self, root, held):
        """The bytes the walk counts of `root` over the blocks `held`."""
        return sum(self.size(cid) for cid in self.reached(root, held))


class BlockAnswer:
    """block/get's streamed answer as requests gives it: raw.read(n) gives
    at most `n` of the block's bytes; `given` counts the bytes given."""

    def __init__(self, data):
        self.raw, self.data, self.given, self.closed = self, data, 0, False

    def read(self, n):
        piece = self.data[self.given:self.given + n]
        self.given += len(piece)
        return piece

    def close(self):
        self.closed = True


class BlockKubo:
    """Kubo's block/stat and block/get over `blocks` (Blocks), as
    Storage._api_call returns them: `held` the CIDs the repository holds;
    each call recorded in `calls` as (command, cid, params), and in `found`
    as (command, cid) where it answered a block held; `answers` the
    block/get answers given; `waits` the time-out each request was given.
    Each wait below is made by `sleep`: time.sleep, really, where the test
    gives no clock of its own. A call waits `seconds` before it answers;
    where that passes the `timeout` option it carries, it waits that long
    and answers
    `context deadline exceeded`, unless `honours` is False, when it waits
    `seconds` whatever the option. A call of a CID of `silent` gives no
    answer: it waits the time-out its request was given and raises
    requests.exceptions.ReadTimeout, the end requests makes of a call whose
    socket gives no byte for that time. `errors` {cid:
    message} answers that error for a CID; `sizes` {cid: value} answers that
    Size from block/stat. `standing` and `most_standing` count the calls
    held at once. A files/stat that carries with-local raises
    AssertionError."""

    def __init__(self, blocks, held=None):
        self.blocks = blocks
        self.held = set(blocks.blocks) if held is None else set(held)
        self.calls, self.found, self.answers, self.waits = [], [], [], []
        self.seconds, self.honours, self.silent = 0.0, True, set()
        self.errors, self.sizes = {}, {}
        self.standing = self.most_standing = 0
        self.lock = threading.Lock()
        self.sleep = time.sleep

    def block_calls(self, command=None):
        return [cid for name, cid, _ in self.calls if name == (command or name) and name.startswith("block/")]

    def __call__(self, command, params=None, stream=False, timeout=None, session=None, **kwargs):
        params = params or {}
        if command == "files/stat":
            assert params.get("with-local") != "true", "files/stat with with-local is asked"
        if not command.startswith("block/"):
            return self.other(command, params, stream, timeout)
        cid = params["arg"]
        with self.lock:
            self.calls.append((command, cid, dict(params)))
            self.standing += 1
            self.most_standing = max(self.most_standing, self.standing)
        try:
            self.waits.append(timeout)
            if cid in self.silent:
                self.sleep(timeout)
                raise requests.exceptions.ReadTimeout(f"HTTPConnectionPool(host='127.0.0.1', port=5001): Read timed "
                                                      f"out. (read timeout={timeout})")
            if self.seconds:
                limit = float(params["timeout"].rstrip("s"))
                if self.honours and self.seconds > limit:
                    self.sleep(limit)
                    raise error(command, "context deadline exceeded")
                self.sleep(self.seconds)
            if cid in self.errors:
                raise error(command, self.errors[cid])
            if cid not in self.held:
                if params.get("offline") == "true":
                    raise error(command, f"block was not found locally (offline): ipld: could not find {cid}")
                raise error(command, "context deadline exceeded")
            with self.lock:
                self.found.append((command, cid))
            if command == "block/stat":
                return {"Key": cid, "Size": self.sizes.get(cid, self.blocks.size(cid))}
            assert stream, "block/get is read as a stream"
            answer = BlockAnswer(self.blocks.blocks[cid])
            self.answers.append(answer)
            return answer
        finally:
            with self.lock:
                self.standing -= 1

    def other(self, command, params, stream, timeout):
        raise AssertionError(f"no stand-in for {command}")


def content(label, n):
    """`n` bytes made of `label`: distinct labels give distinct blocks."""
    seed = label.encode() + b"|"
    return (seed * (n // len(seed) + 1))[:n]


def many_links_tree(blocks, levels=2):
    """A tree of `levels` directories, each of which links its one child
    under three names, over one file. Its root's CID."""
    below = blocks.raw(b"one")
    for _ in range(levels):
        below = blocks.node([(f"{i:05d}", below) for i in range(3)])
    return below


def file_dag(blocks, label, leaves, leaf_bytes, per_node=174):
    """A UnixFS file of `leaves` raw leaves of `leaf_bytes` bytes each
    (their content made of `label`), under a balanced tree of dag-pb file
    nodes of at most `per_node` links each, as Kubo's add with raw leaves
    builds it. Its root's CID."""
    level = [blocks.raw(content(f"{label} {i}", leaf_bytes)) for i in range(leaves)]
    while len(level) > 1:
        level = [blocks.node([("", cid) for cid in level[i:i + per_node]], data=field(1, 0, varint(2)))
                 for i in range(0, len(level), per_node)]
    return level[0]
