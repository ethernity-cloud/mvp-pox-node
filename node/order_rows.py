"""The rows of an order while its enclaves run, between the chain and the
order's bucket (pox-smart-contract-litvm spec/agent-objects.json `input`):
Service, which the order's run (order_run.Run) ticks every TICK_SECONDS.

At each tick the service reads sessionOf(orderId) once, at the newest
header, and the order's input rows from the chain (InputRows): the PoX's
InputRow logs of the order in the block sessionOf's lastInputBlock names,
then in the block the lowest row read names as its previousBlock, back to
the last position held, one eth_getLogs of one block each, no query over a
range of blocks (spec/contract-blocks.json `logs`). The rows from the last
position held to sessionOf's count of inputs are taken only where they are
all read and their fold from the head held is that read's inputHead
(spec/session-rows.json heads); fewer than asked, or another fold, are read
again at the next tick. A block whose logs answered rows of the order is
not asked again; at most INPUT_BLOCKS_A_TICK blocks are asked at a tick,
and the walk goes on at the next one.

A row names a file by its offsets alone (input_name): at least
INPUT_ROW_MIN_BYTES bytes, byte POINTER_AT a pointer kind of FILE_KINDS, and
not the pointer of no bytes; the object is session.input.<kind>.<digest>.
No first byte, order, seq or tag of a row is read.

The files the rows name are staged by the queue of files (Files): each is
asked for from the tick that read its row until the node holds it, an
output row of the session acks the row, or the session is closed (sessionOf
status CLOSED_STATUS). Files start in the order of their rows' positions:
one of kind 2 while fewer than KIND2_RUNNING run, one of kind 3 once no
other of kind 3 runs, and none past one of kind 3 that is not in hand. A
fetch is one thread's: the object already in the bucket is not staged
again; else the size its root states is read from the node's own IPFS
node first and held to the order's messageMaxBytes, a raw block to
RAW_BLOCK_BYTES, and the session's messages together to SESSION_BYTES;
then the node's own IPFS node's bytes for the CID, written to a file of
the order's folder within that size, staged only where they give the row's
pointer by the pointer rule (utils.unixfs_file_cid). A file refused so is
left, said once with its row's position; any other end of a fetch is asked
again at the next tick. Two rows of one pointer name one object, removed
from the bucket once output rows ack them both. Rows at or past
SESSION_ROW_BOUND, the input rows the members read, stage no file.

The acks are read from the output rows' frames, session.output.<p>.proof,
read in position order from position 0, at most ROWS_A_TICK a tick, each
whole within FRAME_BOUND bytes and held to its grammar, its order and its
position (frame_of): bytes 1 to 8 of a row of OUTPUT_ROW_BYTES bytes whose
first byte is OUTPUT_VERSION, as 64 bits (ack_of): an own input by its
position, a predecessor's replayed position p by REPLAY_ACK_BASE + p, none
by NO_ACK. The run's file keeps the positions acked and staged and the
bytes staged (Files.kept), so that a run taken up stages no file twice."""
import base64
import hashlib
import os
import re
import threading
from collections import namedtuple

from eth_utils import keccak

from pox_client import ReadEnd
from utils import BLOCK_SIZE, unixfs_file_cid

# The codecs of a pointer's kinds (session-rows.json pointerKinds: 2 a CIDv1
# of codec raw, 3 a CIDv1 of codec dag-pb, each of a sha2-256 digest).
POINTER_CODECS = {2: 0x55, 3: 0x70}
# What makes an input row name a file (agent-objects.json input.writer): at
# least INPUT_ROW_MIN_BYTES bytes, its byte POINTER_AT one of FILE_KINDS,
# and not kind 2 with NO_BYTES_DIGEST, the SHA-256 of no bytes; its digest
# the DIGEST_BYTES bytes from DIGEST_AT (session-rows.json layouts.input).
INPUT_ROW_MIN_BYTES = 82
POINTER_AT = 49
DIGEST_AT = 50
DIGEST_BYTES = 32
FILE_KINDS = (2, 3)
NO_BYTES_DIGEST = hashlib.sha256(b'').digest()
INPUT_OBJECT = 'session.input.{kind}.{digest}'
# The most blocks whose InputRow logs a tick asks for (a chosen value): the
# walk goes on from the blocks read at the next tick.
INPUT_BLOCKS_A_TICK = 64
ZERO_HEAD = bytes(32)
# sessionOf's status of a closed session (session-rows.json heads.closeRule).
CLOSED_STATUS = 3
# The queue of files (agent-objects.json input.writer): the most files of
# kind 2 that run at once; the most bytes of a raw block (output-seal.json
# pointer); the most bytes of a session's messages together; the input rows
# a member reads (result-fields.json v6.membersChecks.rowBound), past which
# no file is staged; the seconds after its row was read from which a file
# not in hand is said in the log, with its row's position.
KIND2_RUNNING = 16
RAW_BLOCK_BYTES = BLOCK_SIZE
SESSION_BYTES = 1073741824
SESSION_ROW_BOUND = 1024
NOT_IN_HAND_SECONDS = 60
# The folder of the order's folder a fetch writes its file in.
INPUTS_FOLDER = 'inputs'
# The states of a file of the queue: asked for and not started, running,
# held in the bucket, left (refused, said once), to be removed from the
# bucket, and gone (every row naming it acked, or the session closed).
WANTED, RUNNING, HELD, LEFT, REMOVING, GONE = 'wanted', 'running', 'held', 'left', 'removing', 'gone'
# An output row's frame (agent-objects.json output.grammar, output.pairing):
# "v2:", the order, the position, the row (1 to 512 bytes), the signature
# (65 bytes), all in lower-case hex, the kind 0, 2 or 3 and the digest, the
# kind 0 exactly where the digest is 64 zeros; read whole within
# FRAME_BOUND bytes (agent-objects.json output.agentBounds), at most
# ROWS_A_TICK a tick (bounds.table, rows read in one call).
OUTPUT_FRAME = 'session.output.{position}.proof'
FRAME_GRAMMAR = re.compile(rb'v2:(0|[1-9][0-9]{0,19}):(0|[1-9][0-9]{0,9}):((?:[0-9a-f]{2}){1,512}):([0-9a-f]{130})'
                           rb':([023]):([0-9a-f]{64})')
POSITION_MAX = 4294967295
FRAME_BOUND = 2048
ROWS_A_TICK = 256
Frame = namedtuple('Frame', 'row signature kind digest')
# An output row's ack (session-rows.json layouts.outputV2, output-seal.json
# rows): bytes 1 to 8 of a row of OUTPUT_ROW_BYTES bytes whose first byte is
# OUTPUT_VERSION, big-endian; NO_ACK names no input, REPLAY_ACK_BASE + p the
# predecessor's replayed position p.
OUTPUT_ROW_BYTES = 119
OUTPUT_VERSION = 0x02
NO_ACK = (1 << 64) - 1
REPLAY_ACK_BASE = 1 << 63
OWN, REPLAY = 'own', 'replay'


def pointer_cid(kind, digest):
    """The CID of the pointer `kind` (2 or 3) and `digest` (32 bytes) in its
    canonical spelling: b and the lower-case base32 of the CIDv1 of the
    kind's codec (POINTER_CODECS) and sha2-256, with no padding
    (output-seal.json pointer, session-rows.json pointerKinds)."""
    raw = bytes([0x01, POINTER_CODECS[kind], 0x12, 0x20]) + bytes(digest)
    return 'b' + base64.b32encode(raw).decode('ascii').lower().rstrip('=')


def input_pointer(row):
    """(kind, digest) of the file the input row `row` (bytes) names: its
    byte POINTER_AT and its bytes DIGEST_AT to 81, for a row of at least
    INPUT_ROW_MIN_BYTES bytes whose byte POINTER_AT is a kind of FILE_KINDS
    and that is not the pointer of no bytes; None for any other row
    (agent-objects.json input.writer)."""
    row = bytes(row)
    if len(row) < INPUT_ROW_MIN_BYTES or row[POINTER_AT] not in FILE_KINDS:
        return None
    digest = row[DIGEST_AT:DIGEST_AT + DIGEST_BYTES]
    if row[POINTER_AT] == 2 and digest == NO_BYTES_DIGEST:
        return None
    return row[POINTER_AT], digest


def input_name(row):
    """The object name of the file the input row `row` names,
    session.input.<kind>.<digest> (agent-objects.json input.name): the kind
    as one digit and the digest as lower-case hex (input_pointer); None for
    a row that names no file."""
    pointer = input_pointer(row)
    if pointer is None:
        return None
    return INPUT_OBJECT.format(kind=pointer[0], digest=pointer[1].hex())


def frame_of(data, order_id, position):
    """(Frame, None) of the frame `data` (bytes) of the output row at
    `position` of order `order_id`, its row and signature as bytes, its
    kind and digest; (None, why) otherwise, tested in this order: 'grammar'
    for bytes outside the grammar (FRAME_GRAMMAR, POSITION_MAX, a kind and a
    digest that do not go together), 'order' for a frame of another order,
    'position' for one of another position (agent-objects.json
    output.checks, vectors.outputs.refused). Nothing of the row or the
    signature is read."""
    found = FRAME_GRAMMAR.fullmatch(data)
    if found is None:
        return None, 'grammar'
    kind, digest = int(found.group(5)), bytes.fromhex(found.group(6).decode())
    if int(found.group(2)) > POSITION_MAX or (kind == 0) != (digest == ZERO_HEAD):
        return None, 'grammar'
    if int(found.group(1)) != int(order_id):
        return None, 'order'
    if int(found.group(2)) != int(position):
        return None, 'position'
    return Frame(bytes.fromhex(found.group(3).decode()), bytes.fromhex(found.group(4).decode()), kind, digest), None


def ack_of(row):
    """What the output row `row` (bytes) answers: (OWN, p) for the order's
    own input at position p, (REPLAY, p) for the predecessor's replayed
    position p (REPLAY_ACK_BASE + p), None for a row that answers none
    (NO_ACK) or that is no row of OUTPUT_ROW_BYTES bytes whose first byte
    is OUTPUT_VERSION; the ack read as 64 bits (agent-objects.json
    input.writer, vectors.replayAcks)."""
    row = bytes(row)
    if len(row) != OUTPUT_ROW_BYTES or row[0] != OUTPUT_VERSION:
        return None
    ack = int.from_bytes(row[1:9], 'big')
    if ack == NO_ACK:
        return None
    if ack >= REPLAY_ACK_BASE:
        return REPLAY, ack - REPLAY_ACK_BASE
    return OWN, ack


def fold(head, row):
    """The head `head` (32 bytes) folded over the row `row`: keccak256 of
    the head and keccak256 of the row (session-rows.json heads.foldRule)."""
    return keccak(bytes(head) + keccak(bytes(row)))


class InputRows:
    """The input rows of one order read from the chain: `rows` the rows
    held, in their positions from 0, and `head` their fold from 32 zero
    bytes. `chain` is the run's order_run.OrderChain."""

    def __init__(self, chain):
        self.chain = chain
        self.rows = []
        self.head = ZERO_HEAD
        # The rows of the order each block answered, {block: [(position,
        # previousBlock, row)]}, for the blocks whose logs answered any.
        self.blocks = {}

    @property
    def held(self):
        return len(self.rows)

    def read(self, session, head):
        """The rows of sessionOf `session` (read at the header `head`) past
        the last position held: the new rows, [(position, row)] in their
        order, once each of them is read and their fold is the session's
        inputHead; [] otherwise, the walk going on at the next read. Raises
        ReadEnd where a read of logs gives no answer."""
        count, last = int(session.inputs), int(session.lastInputBlock)
        if count <= self.held:
            return []
        found = {}
        block, asked = last, 0
        while True:
            rows = self.blocks.get(block)
            if rows is None:
                if asked >= INPUT_BLOCKS_A_TICK:
                    return []
                asked += 1
                rows = [(int(log['position']), int(log['previousBlock']), bytes(log['row']))
                        for log in self.chain.input_rows(block, head.number)]
                if rows:
                    self.blocks[block] = rows
            mine = [entry for entry in rows if self.held <= entry[0] < count]
            if not mine:
                return []
            for position, previous, row in mine:
                found[position] = row
            low, previous, _ = min(mine)
            if low == self.held:
                break
            if previous >= block:
                return []
            block = previous
        if sorted(found) != list(range(self.held, count)):
            return []
        head_now = self.head
        for position in range(self.held, count):
            head_now = fold(head_now, found[position])
        if head_now != bytes(session.inputHead):
            self.blocks.clear()
            return []
        taken = [(position, found[position]) for position in range(self.held, count)]
        self.rows.extend(row for _, row in taken)
        self.head = head_now
        return taken


class _File:
    """One file of the queue: its object's name, its pointer (kind, CID),
    the positions of the rows that name it, its state, the event that ends
    its fetch, the outcome its fetch left and the bytes its fetch holds
    against the session's sum."""

    def __init__(self, name, kind, digest):
        self.name = name
        self.kind = kind
        self.cid = pointer_cid(kind, digest)
        self.positions = []
        self.state = WANTED
        self.stop = threading.Event()
        self.outcome = None
        self.reserved = 0


class Files:
    """The queue of the files the order's input rows name (agent-objects.json
    input.writer). `run` is the order's order_run.Run, `node` the agent's
    side: stat(cid), the size the root of `cid` states, read through the
    node's own IPFS node; fetch(cid, path, max_bytes, stop), that node's
    bytes of `cid` written to `path` within `max_bytes`, None where `stop()`
    ended it; has(name), the size of the bucket's object `name`, None where
    it is not there; put(name, path) and remove(name), the bucket's upload
    and removal, (ok, why); `folder`, the order's folder; `message_max`,
    messageMaxBytes of the parameter set in force at the order's approval;
    spawn(target, name), a thread of its own for `target`. Each raises
    where it gives no answer. `kept` is what the run's file keeps of it
    (kept), None for a run that begins."""

    def __init__(self, run, node, kept=None):
        self.run = run
        self.node = node
        kept = kept or {'acked': '0', 'staged': '0', 'bytes': 0}
        self.acked = int(kept['acked'], 16)
        self.staged = int(kept['staged'], 16)
        self.bytes = int(kept['bytes'])
        self.files = {}
        self.names = {}
        self.read_at = {}
        self.said = set()
        self.closed = False
        self.lock = threading.Lock()

    def kept(self):
        """What the run's file keeps of the queue: the positions acked and
        staged, each a bit of a number in lower-case hex, and the bytes
        staged."""
        return {'acked': format(self.acked, 'x'), 'staged': format(self.staged, 'x'), 'bytes': self.bytes}

    def add(self, position, row, now):
        """The input row `row` at `position`, read at `now` (the run's
        clock): the file it names joins the queue, as held where the run's
        file names its position staged and as answered where it names it
        acked."""
        pointer = input_pointer(row)
        if pointer is None:
            return
        run = self.run
        if position >= SESSION_ROW_BOUND:
            run._say('row bound', f"Order {run.order_id}: its input rows from position {SESSION_ROW_BOUND} on, "
                                  f"which the members do not read, stage no file")
            return
        name = input_name(row)
        file = self.files.get(name)
        if file is None:
            file = self.files[name] = _File(name, *pointer)
            if self.staged >> position & 1:
                file.state = HELD
        file.positions.append(position)
        self.names[position] = name
        self.read_at[position] = now
        if file.state == HELD:
            self.staged |= 1 << position
        if not self._live(file) and file.state in (WANTED, HELD):
            file.state = GONE
        elif self._live(file) and file.state == GONE and not self.closed:
            file.state = WANTED

    def ack(self, position):
        """The order's own input at `position` answered by an output row: its
        file is asked for no more where every row naming it is answered,
        its fetch ended, and the object removed from the bucket where it is
        held there."""
        if position >= SESSION_ROW_BOUND or self.acked >> position & 1:
            return
        self.acked |= 1 << position
        file = self.files.get(self.names.get(position))
        if file is None or self._live(file):
            return
        if file.state == RUNNING:
            file.stop.set()
        elif file.state == HELD:
            file.state = REMOVING
        elif file.state == WANTED:
            file.state = GONE

    def close(self):
        """The session closed: every fetch ended and no file asked for any
        more."""
        if self.closed:
            return
        self.closed = True
        for file in self.files.values():
            if file.state == RUNNING:
                file.stop.set()
            elif file.state == WANTED:
                file.state = GONE

    def asked(self):
        """Whether a file of the queue is asked for and not in hand."""
        return not self.closed and any(f.state in (WANTED, RUNNING) and self._live(f) for f in self.files.values())

    def tick(self, now):
        """The outcomes of the fetches that ended, the removals due, the
        fetches the queue's rule starts, and the line of each file not in
        hand NOT_IN_HAND_SECONDS after its row was read."""
        for file in list(self.files.values()):
            with self.lock:
                outcome, file.outcome = file.outcome, None
            if outcome is not None:
                self._ended(file, outcome)
        for file in self.files.values():
            if file.state == REMOVING:
                self._remove(file)
        if self.closed:
            return
        live = sorted((f for f in self.files.values() if f.state != GONE and self._live(f)),
                      key=lambda f: min(p for p in f.positions if not self.acked >> p & 1))
        running = [f for f in self.files.values() if f.state == RUNNING]
        kind2 = sum(1 for f in running if f.kind == 2)
        kind3 = any(f.kind == 3 for f in running)
        for file in live:
            if file.state == RUNNING:
                if file.kind == 3:
                    break
                continue
            if file.state != WANTED:
                continue
            if file.kind == 3:
                if not kind3:
                    self._start(file)
                break
            if kind2 >= KIND2_RUNNING:
                break
            self._start(file)
            kind2 += 1
        for file in live:
            if file.state not in (WANTED, RUNNING):
                continue
            for position in file.positions:
                if (position not in self.said and not self.acked >> position & 1
                        and now - self.read_at[position] >= NOT_IN_HAND_SECONDS):
                    self.said.add(position)
                    self.run.logger.warning(f"Order {self.run.order_id}: the file of its input row {position} "
                                            f"({file.cid}) is not in hand {int(now - self.read_at[position])} s "
                                            f"after its row was read")

    # ------------------------------------------------------------- inside

    def _live(self, file):
        return any(not self.acked >> p & 1 for p in file.positions)

    def _start(self, file):
        file.state = RUNNING
        file.stop = threading.Event()
        self.node.spawn(lambda: self._fetch(file), f"input-{file.cid[-12:]}")

    def _fetch(self, file):
        """One fetch of `file`, on its own thread; its outcome left for the
        tick: ('held', size, counted) where the bucket holds the object,
        counted where its bytes count toward the session's sum; ('left',
        why); ('stopped',); ('again', why)."""
        path = os.path.join(self.node.folder, INPUTS_FOLDER, f"{file.name}.part")
        outcome = None
        try:
            size = self.node.has(file.name)
            if size is not None:
                outcome = ('held', int(size), not any(self.staged >> p & 1 for p in file.positions))
            else:
                outcome = self._fetched(file, path)
        except Exception as e:
            outcome = ('again', str(e))
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
            with self.lock:
                file.outcome = outcome

    def _fetched(self, file, path):
        stated = int(self.node.stat(file.cid))
        if file.kind == 2 and stated > RAW_BLOCK_BYTES:
            return 'left', f"its raw block states {stated} bytes, more than {RAW_BLOCK_BYTES}"
        if stated > int(self.node.message_max):
            return 'left', f"its root states {stated} bytes, more than the {self.node.message_max} of messageMaxBytes"
        with self.lock:
            if self.bytes + sum(f.reserved for f in self.files.values()) + stated > SESSION_BYTES:
                return 'left', f"its {stated} bytes pass the {SESSION_BYTES} of the session's messages together"
            file.reserved = stated
        os.makedirs(os.path.dirname(path), exist_ok=True)
        count = self.node.fetch(file.cid, path, stated, file.stop.is_set)
        if count is None or file.stop.is_set():
            return ('stopped',)
        if unixfs_file_cid(path) != file.cid:
            return 'left', f"its {count} bytes give another CID than the row's pointer"
        done, why = self.node.put(file.name, path)
        return ('held', count, True) if done else ('again', f"the bucket did not take it ({why})")

    def _ended(self, file, outcome):
        run = self.run
        positions = ', '.join(str(p) for p in file.positions)
        with self.lock:
            file.reserved = 0
        if outcome[0] == 'held':
            file.state = HELD
            for position in file.positions:
                self.staged |= 1 << position
            if outcome[2]:
                self.bytes += outcome[1]
            run.said.pop(f"file {file.name}", None)
            run.logger.info(f"Order {run.order_id}: the file of its input row {positions} ({file.cid}) is staged as "
                            f"{file.name} ({outcome[1]} bytes)")
            if not self._live(file):
                file.state = REMOVING
        elif outcome[0] == 'left':
            file.state = LEFT
            run.logger.warning(f"Order {run.order_id}: the file of its input row {positions} ({file.cid}) is not "
                               f"staged: {outcome[1]}")
        elif outcome[0] == 'stopped' or self.closed or not self._live(file):
            file.state = GONE
        else:
            file.state = WANTED
            run._say(f"file {file.name}", f"Order {run.order_id}: the file of its input row {positions} "
                                          f"({file.cid}) was not fetched ({outcome[1]}); it is asked again")

    def _remove(self, file):
        run = self.run
        try:
            done, why = self.node.remove(file.name)
        except Exception as e:
            done, why = False, str(e)
        if not done:
            run._say(f"removal {file.name}", f"Order {run.order_id}: {file.name} was not removed from the bucket "
                                             f"({why}); it is removed at the next tick")
            return
        file.state = GONE
        run.said.pop(f"removal {file.name}", None)
        run.logger.info(f"Order {run.order_id}: {file.name} is removed from the bucket: output rows answer its "
                        f"input rows {', '.join(str(p) for p in file.positions)}")


class Service:
    """The service of the rows of the order of `run` (order_run.Run) while
    its enclaves run, one tick of it at each tick of the run (tick); `node`
    is the agent's side of it (order_run.Run's `rows`, Files)."""

    def __init__(self, run, node):
        self.run = run
        self.node = node
        self.inputs = InputRows(run.chain)
        self.files = Files(run, node, run.state['inputs'])
        self.session = None
        self.frame_next = 0

    def tick(self, now):
        """sessionOf at the newest header and the order's new input rows
        (InputRows.read), whose files join the queue; the queue closed once
        sessionOf answers the session closed; the output rows' frames from
        the next position on, whose acks answer the order's inputs; the
        queue's tick; what the run's file keeps of the queue. A read that
        gives no answer is said once and made again at the next tick."""
        run = self.run
        taken = []
        try:
            head = run.chain.head()
            self.session = run.chain.view('sessionOf', head.number)
            taken = self.inputs.read(self.session, head)
        except ReadEnd as e:
            run._say('rows', f"Order {run.order_id}: its session's rows were not read ({e}); next tick")
        else:
            run.said.pop('rows', None)
        for position, row in taken:
            name = input_name(row)
            run.logger.info(f"Order {run.order_id}: its input row {position} is read"
                            f"{f', naming the file {name}' if name else ', naming no file'}")
            self.files.add(position, row, now)
        if self.session is not None and int(self.session.status) == CLOSED_STATUS:
            self.files.close()
        self._read_frames()
        self.files.tick(now)
        run.state['inputs'] = self.files.kept()

    def _read_frames(self):
        """The frames from the next position on, at most ROWS_A_TICK: each
        read whole within FRAME_BOUND bytes, its ack answering the order's
        input; the first not there, above its bound or outside its frame
        (said once) ends the tick's read, and is read again at the next."""
        run = self.run
        for _ in range(ROWS_A_TICK):
            name = OUTPUT_FRAME.format(position=self.frame_next)
            try:
                found, data = run.store(name, FRAME_BOUND)
            except Exception as e:
                run._say('frames', f"Order {run.order_id}: its output rows' frames were not read ({e}); next tick")
                return
            run.said.pop('frames', None)
            if not found:
                return
            frame, why = frame_of(bytes(data), run.order_id, self.frame_next)
            if why is not None:
                run._say('frame', f"Order {run.order_id}: its {name} is outside the frame's {why}; it is read again "
                                  f"at the next tick")
                return
            run.said.pop('frame', None)
            ack = ack_of(frame.row)
            if ack is not None and ack[0] == OWN:
                self.files.ack(ack[1])
            self.frame_next += 1
