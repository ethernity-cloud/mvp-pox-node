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
No first byte, order, seq or tag of a row is read."""
import base64
import hashlib

from eth_utils import keccak

from pox_client import ReadEnd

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


def pointer_cid(kind, digest):
    """The CID of the pointer `kind` (2 or 3) and `digest` (32 bytes) in its
    canonical spelling: b and the lower-case base32 of the CIDv1 of the
    kind's codec (POINTER_CODECS) and sha2-256, with no padding
    (output-seal.json pointer, session-rows.json pointerKinds)."""
    raw = bytes([0x01, POINTER_CODECS[kind], 0x12, 0x20]) + bytes(digest)
    return 'b' + base64.b32encode(raw).decode('ascii').lower().rstrip('=')


def input_name(row):
    """The object name of the file the input row `row` (bytes) names,
    session.input.<kind>.<digest> (agent-objects.json input.name): its byte
    POINTER_AT as one digit and its bytes DIGEST_AT to 81 as lower-case hex,
    for a row of at least INPUT_ROW_MIN_BYTES bytes whose byte POINTER_AT is
    a kind of FILE_KINDS and that is not the pointer of no bytes; None for
    any other row (input.writer)."""
    row = bytes(row)
    if len(row) < INPUT_ROW_MIN_BYTES or row[POINTER_AT] not in FILE_KINDS:
        return None
    digest = row[DIGEST_AT:DIGEST_AT + DIGEST_BYTES]
    if row[POINTER_AT] == 2 and digest == NO_BYTES_DIGEST:
        return None
    return INPUT_OBJECT.format(kind=row[POINTER_AT], digest=digest.hex())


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


class Service:
    """The service of the rows of the order of `run` (order_run.Run) while
    its enclaves run, one tick of it at each tick of the run (tick); `node`
    is the agent's side of it (order_run.Run's `rows`)."""

    def __init__(self, run, node):
        self.run = run
        self.node = node
        self.inputs = InputRows(run.chain)
        self.session = None

    def tick(self, now):
        """sessionOf at the newest header and the order's new input rows
        (InputRows.read); a read that gives no answer is said once and
        made again at the next tick."""
        run = self.run
        try:
            head = run.chain.head()
            self.session = run.chain.view('sessionOf', head.number)
            taken = self.inputs.read(self.session, head)
        except ReadEnd as e:
            run._say('rows', f"Order {run.order_id}: its session's rows were not read ({e}); next tick")
            return
        run.said.pop('rows', None)
        for position, row in taken:
            name = input_name(row)
            run.logger.info(f"Order {run.order_id}: its input row {position} is read"
                            f"{f', naming the file {name}' if name else ', naming no file'}")
