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
RAW_BLOCK_BYTES, and the files of the input rows from position 0 to the
file's own, the lowest no output row acked, to SESSION_BYTES together, each
position counted (Files._past);
then the node's own IPFS node's bytes for the CID, written to a file of
the order's folder within that size (a file that holds more is refused),
staged only where they give the row's pointer by the pointer rule
(utils.unixfs_file_cid). A file refused so is left, said once with its
row's position; one left for the sum alone is asked for again where a row at
a lower position names it and that position's sum takes it; any other end of
a fetch is asked again at the next tick.
Two rows of one pointer name one object, removed from the bucket once output
rows ack them both. Rows at or past SESSION_ROW_BOUND, the input rows the
members read, stage no file.

The acks are read from the output rows' frames, session.output.<p>.proof,
read in position order from position 0, at most ROWS_A_TICK a tick, each
whole within FRAME_BOUND bytes and held to its grammar, its order and its
position (frame_of): bytes 1 to 8 of a row of OUTPUT_ROW_BYTES bytes whose
first byte is OUTPUT_VERSION, as 64 bits (ack_of): an own input by its
position, a predecessor's replayed position p by REPLAY_ACK_BASE + p, none
by NO_ACK. The run's file keeps the positions acked and staged and the
size of each position staged (Files.kept), so that a run taken up stages no
file twice and sums the files as the process before it did.

On a reserved order that succeeded a window (order_windows.Windows) the
predecessor's inputs it reads no answer to are its replays (Replays,
agent-objects.json input.replay): the predecessor's session and its input
and output rows all read at each tick's header, the set by the
predecessor's positions below SESSION_ROW_BOUND (replay_set), each named
session.replay.<seq> by its row's own seq (replay_name), its file in the
one queue before every file of the order's own until an output row of the
order answers an own input, asked for until an output row of the order acks
REPLAY_ACK_BASE + p, a read of the predecessor shows its input answered, it
is left or the run ends (Files)."""
import base64
import decimal
import hashlib
import json
import os
import re
import threading
import time
from collections import namedtuple

from eth_utils import keccak, to_checksum_address

import sends
from constants import ORDER_DATA_MAX_BYTES, RPC_REPLICA_LAG_BLOCKS
from pox_client import ReadEnd
from utils import (BLOCK_SIZE, CID_TEXT_MAX_LENGTH, BoundReached, DeadlinePassed, canonical_cid, cid_raw, cidv0_text,
                   shown, unixfs_file_cid, write_beside)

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
# sessionOf's statuses of a running session, its inputs open or closed by a
# close row, and of a closed one (session-rows.json heads.closeRule).
RUNNING_STATUSES = (1, 2)
CLOSED_STATUS = 3
# The queue of files (agent-objects.json input.writer): the most files of
# kind 2 that run at once; the most bytes of a raw block (output-seal.json
# pointer); the most bytes of a session's input files together, from position
# 0 to a file's own (verdict-word.json memberRecords.sessionFiles.places;
# Files._past), beyond which the node stages at the most what runs at once,
# KIND2_RUNNING raw blocks and one tree, whose roots no sum counts before
# they are read; the input rows a member reads (result-fields.json
# v6.membersChecks.rowBound), at and past which no row of the order stages a
# file and none of a predecessor is a replay (session-rows.json
# times.figures); the seconds after its row was read from which a file not in
# hand is said in the log, with its row's position.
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
# The kind of an output row's pointer, its digest the DIGEST_BYTES bytes
# after it (session-rows.json layouts.outputV2).
OUTPUT_POINTER_AT = 14
NO_ACK = (1 << 64) - 1
REPLAY_ACK_BASE = 1 << 63
OWN, REPLAY = 'own', 'replay'
# A predecessor's input row of the replay set (agent-objects.json
# input.replay.set, session-rows.json suite2Inputs.reserved.predecessorRule):
# REPLAY_ROW_BYTES bytes, REPLAY_ROW_VERSION first, the predecessor's order
# at the ORDER_BYTES bytes from ORDER_AT (big-endian), a pointer kind of
# REPLAY_KINDS at POINTER_AT; its own seq at the SEQ_BYTES bytes from SEQ_AT.
# The object of a row of the set is REPLAY_OBJECT by its seq, for a seq
# below REPLAY_NAMES whose pointer names an object (input_pointer;
# input.replay.name, input.replay.bounds).
REPLAY_ROW_BYTES = 114
REPLAY_ROW_VERSION = 0x03
SEQ_AT = 1
SEQ_BYTES = 8
ORDER_AT = 9
ORDER_BYTES = 8
REPLAY_KINDS = (1, 2, 3)
REPLAY_NAMES = 256
REPLAY_OBJECT = 'session.replay.{seq}'
# An output row's stored object (agent-objects.json output.bin), the key of
# its send in the wallet's queue (sends), and the folder of the order's
# folder its objects are read into.
OUTPUT_BIN = 'session.output.{position}.bin'
ROW_KEY = 'row:{order}:{position}'
ROWS_FOLDER = 'rows'
# The most seconds a row's send, and the result's, waits for the pins of
# its objects (session-rows.json times.pinWaitSeconds).
PIN_WAIT_SECONDS = 30
# The attempts of one ask of the pin of a row's object, or of result.txt,
# and the seconds between them (utils.Storage.pin_file_deferred), chosen
# values: a pin not recorded is asked again once they are over (FilePin).
PIN_ATTEMPTS = 10
PIN_RETRY_SECONDS = 30
# What the log and the spool of pending pins call the object `name` of an
# output row of the order `order` (FilePin, utils.Storage.spooled_files).
PIN_NAME = '{name} of order {order}'
# The files of ROWS_FOLDER (Service._objects_of): <p>.bin the stored object
# of the row at position p, <p>.<cid>.enc a state object of it; and the
# names of those objects in the bucket (OUTPUT_BIN, STATE_OBJECT).
ROW_FILE = re.compile(r'(0|[1-9][0-9]{0,9})\.(?:bin|([A-Za-z0-9]+)\.enc)')
ROW_OBJECT = re.compile(r'session\.output\.[0-9]+\.bin|state\.[A-Za-z0-9]+\.enc')
# The output rows a run's file names once its run ended (bins_of): positions
# below BINS_ROWS, a chosen value whose text of at most 32,768 characters
# stays within the bytes a run's file is read within
# (order_run.RUN_FILE_MAX_BYTES), as the bits of a number in lower-case hex.
BINS_ROWS = 131072
BINS_TEXT = re.compile(r'[0-9a-f]{1,%d}' % (BINS_ROWS // 4))
# The members' window of an order's files (verdict-word.json
# memberRecords.servedFiles.window): each file is done SEND_SECONDS for each
# FILE_CHUNK_BYTES or part of them its root states, times the registry's
# validatorCount() and one, after the later of the count so far and the time
# of its block (file_done).
FILE_CHUNK_BYTES = BLOCK_SIZE
SEND_SECONDS = 0.5
# The seconds of one call of RowsCount.take after its first read of an
# object's size in which it asks another (a chosen value); each read has the
# bounds of its own calls, 60 s of Kubo's answer the longest.
COUNT_LOOK_SECONDS = 30
# The member of a run file's `rows` that counts the output rows in the
# running count (RowsCount).
COUNTED_MEMBER = 'counted'
# What a read of a row's object found: read and giving its CID, read and
# giving another CID, above its bound, not in the bucket.
GIVES, OTHER, ABOVE, ABSENT = 'gives', 'other', 'above', 'absent'
# A row's records (session-commits.json objects, record): the object
# session.output.<p>.commits, read whole within COMMITS_BOUND bytes
# (agent-objects.json output.agentBounds), the compact JSON array of 1 to
# RECORDS_MAX records, each of the eight members RECORD_FIELDS in their
# order and their forms (record.form, record.numberRule); the state object
# of each record, state.<cid>.enc.
OUTPUT_COMMITS = 'session.output.{position}.commits'
COMMITS_BOUND = 32768
RECORDS_MAX = 16
RECORD_FIELDS = ('enclave', 'keyHash', 'cid', 'expectedVersion', 'previous', 'signature', 'callerUsed', 'owned')
VERSION_MAX = (1 << 53) - 1
SECP256K1_HALF = 0x7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a0
ADDRESS_TEXT = re.compile(r'0x[0-9a-f]{40}')
KEY_TEXT = re.compile(r'0x[0-9a-f]{64}')
SIGNATURE_TEXT = re.compile(r'0x[0-9a-f]{130}')
STATE_OBJECT = 'state.{cid}.enc'
# The pointer kind of a CIDv1's codec (session-rows.json pointerKinds); a
# CIDv0 is kind 1.
CODEC_KINDS = {codec: kind for kind, codec in POINTER_CODECS.items()}
# The states a program asks for (agent-objects.json states): the names
# state.want.<cid>, whose body is the CID, read within WANT_BOUND bytes
# (the longest CID in canonical text, utils.CID_TEXT_MAX_LENGTH); at most
# STATE_NAMES_MAX names an order, each state within fileMaxBytes and
# SESSION_BYTES of an order's states together. The names taken and the
# bytes staged stand in the file WANTS_FILE of the order's folder, read
# within WANTS_FILE_MAX_BYTES (a chosen bound), each name by the first
# WANT_KEY_HEX hex digits of its SHA-256; a want is staged, left (said
# once, never asked again), unserved (nobody served its CID: asked again
# at later looks) or asked (taken, its fetch not ended).
WANT_PREFIX = 'state.want.'
WANT_BOUND = CID_TEXT_MAX_LENGTH
STATE_NAMES_MAX = 1024
WANTS_FILE = 'states.json'
WANTS_FILE_MAX_BYTES = 65536
WANT_KEY_HEX = 32
WANT_STAGED, WANT_LEFT, WANT_UNSERVED, WANT_ASKED = 'staged', 'left', 'unserved', 'asked'
STATES_FOLDER = 'states'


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


def output_pointer(row):
    """(kind, digest) of the stored object the output row `row` (bytes)
    names: its bytes OUTPUT_POINTER_AT to 46, for a row of OUTPUT_ROW_BYTES
    bytes whose first byte is OUTPUT_VERSION, its kind one of FILE_KINDS and
    its digest not zeros (verdict-word.json memberRecords.servedFiles.rule);
    None for any other row."""
    row = bytes(row)
    if len(row) != OUTPUT_ROW_BYTES or row[0] != OUTPUT_VERSION or row[OUTPUT_POINTER_AT] not in FILE_KINDS:
        return None
    digest = row[OUTPUT_POINTER_AT + 1:OUTPUT_POINTER_AT + 1 + DIGEST_BYTES]
    return None if digest == ZERO_HEAD else (row[OUTPUT_POINTER_AT], digest)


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


def replay_set(input_rows, output_rows, predecessor):
    """[(position, row)] of the replay set of the predecessor `predecessor`
    (agent-objects.json input.replay.set), in the order of its positions:
    each of its input rows `input_rows` (bytes, in their positions from 0)
    at a position below SESSION_ROW_BOUND (session-rows.json
    suite2Inputs.reserved.windows.decided), of REPLAY_ROW_BYTES bytes,
    REPLAY_ROW_VERSION first, naming the predecessor's order and holding a
    kind of REPLAY_KINDS, whose position no output row of `output_rows`
    (bytes, every one the predecessor holds) of OUTPUT_ROW_BYTES bytes with
    OUTPUT_VERSION first holds as its ack, the ack read as 64 bits: an ack of
    REPLAY_ACK_BASE + p answered the predecessor's own replay of position p
    and answers none of its inputs. No tag is read."""
    acks = set()
    for row in output_rows:
        row = bytes(row)
        if len(row) == OUTPUT_ROW_BYTES and row[0] == OUTPUT_VERSION:
            acks.add(int.from_bytes(row[1:9], 'big'))
    found = []
    for position, row in enumerate(input_rows[:SESSION_ROW_BOUND]):
        row = bytes(row)
        if (len(row) == REPLAY_ROW_BYTES and row[0] == REPLAY_ROW_VERSION
                and int.from_bytes(row[ORDER_AT:ORDER_AT + ORDER_BYTES], 'big') == int(predecessor)
                and row[POINTER_AT] in REPLAY_KINDS and position not in acks):
            found.append((position, row))
    return found


def replay_name(row):
    """The object of the row `row` of a replay set, REPLAY_OBJECT by the
    row's own seq (bytes SEQ_AT to 8, big-endian, as a plain decimal; not
    its position); None for a seq of REPLAY_NAMES or above and for a row
    whose pointer names no object (input_pointer: kind 1, the pointer of no
    bytes)."""
    seq = int.from_bytes(bytes(row)[SEQ_AT:SEQ_AT + SEQ_BYTES], 'big')
    if seq >= REPLAY_NAMES or input_pointer(row) is None:
        return None
    return REPLAY_OBJECT.format(seq=seq)


def cid_pointer(cid):
    """(kind, digest) of `cid`, a CID in canonical text of a pointer kind
    (session-rows.json pointerKinds): 1 a CIDv0, 2 a CIDv1 of codec raw, 3
    a CIDv1 of codec dag-pb, each of a sha2-256 digest of 32 bytes; None for
    any other value."""
    if not isinstance(cid, str) or not canonical_cid(cid):
        return None
    raw = cid_raw(cid)
    if cid.startswith('Qm'):
        return 1, raw[2:]
    if len(raw) == 36 and raw[0] == 0x01 and raw[1] in CODEC_KINDS and raw[2:4] == b'\x12\x20':
        return CODEC_KINDS[raw[1]], raw[4:]
    return None


def cid_of_pointer(kind, digest):
    """The CID in canonical text of the pointer `kind` and `digest` (32
    bytes) of any kind of session-rows.json pointerKinds: the CIDv0 of kind
    1, pointer_cid's of 2 and 3; None for any other kind."""
    if kind == 1:
        return cidv0_text(digest)
    return pointer_cid(kind, digest) if kind in POINTER_CODECS else None


class _Members(list):
    """The members of a JSON object as (name, value) pairs, in their
    order."""


def _no_constant(name):
    raise ValueError(f"{name} is no JSON number")


def _number(literal):
    """The JSON number `literal` (its text) as a decimal.Decimal of its value
    as written, nothing converted; None for a literal whose exponent passes
    what a Decimal holds (decimal.InvalidOperation), which no member's form
    admits."""
    try:
        return decimal.Decimal(literal)
    except decimal.InvalidOperation:
        return None


def _version(value):
    """Whether `value`, a number as records_of reads one (a decimal.Decimal),
    is a whole number of 0 to VERSION_MAX: held finite, then compared with 0
    and VERSION_MAX as a Decimal, then held integral (to_integral_value),
    each test made on the Decimal, so that no test expands its literal."""
    return (isinstance(value, decimal.Decimal) and value.is_finite() and 0 <= value <= VERSION_MAX
            and value == value.to_integral_value())


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def record_why(item):
    """The first test of the record form (session-commits.json record.form)
    the record `item` (a _Members) fails, as session-commits.json's form
    cases name it: 'not the eight members in their order', 'enclave',
    'keyHash', 'cid' (a canonical CID of a pointer kind, cid_pointer),
    'expectedVersion' (a JSON number whose value is a whole number of 0 to
    VERSION_MAX, whatever its literal, tested by _version), 'previous' (the
    empty text where expectedVersion is 0, else a canonical CID of a pointer
    kind), 'signature form' (0x, 130 lower-case hex digits, v 1b or 1c),
    'signature s' (s at most half the order of secp256k1), 'callerUsed',
    'owned'; None for a record of the form. Its signature is not
    recovered."""
    if not isinstance(item, _Members) or [name for name, _ in item] != list(RECORD_FIELDS):
        return 'not the eight members in their order'
    record = dict(item)
    if not _matches(ADDRESS_TEXT, record['enclave']):
        return 'enclave'
    if not _matches(KEY_TEXT, record['keyHash']):
        return 'keyHash'
    if cid_pointer(record['cid']) is None:
        return 'cid'
    version = record['expectedVersion']
    if not _version(version):
        return 'expectedVersion'
    previous = record['previous']
    if (previous != '') if version == 0 else (cid_pointer(previous) is None):
        return 'previous'
    signature = record['signature']
    if not _matches(SIGNATURE_TEXT, signature) or signature[-2:] not in ('1b', '1c'):
        return 'signature form'
    if int(signature[66:130], 16) > SECP256K1_HALF:
        return 'signature s'
    if record['callerUsed'] != '' and not _matches(ADDRESS_TEXT, record['callerUsed']):
        return 'callerUsed'
    if not isinstance(record['owned'], bool):
        return 'owned'
    return None


def records_of(data):
    """(records, None) of the .commits object `data` (bytes): the records
    of its JSON array, each a dict of RECORD_FIELDS, its expectedVersion a
    whole number, converted once record_why has held it to its form;
    (None, why) for an object outside its form: not UTF-8 JSON, no array,
    no record or more than RECORDS_MAX, a record outside the record form
    (record_why). Every number of the object is read by _number, a literal
    with a fraction or an exponent and one of digits alike."""
    try:
        value = json.loads(bytes(data).decode('utf-8'), object_pairs_hook=_Members, parse_float=_number,
                           parse_int=_number, parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError):
        return None, "it is no JSON"
    if type(value) is not list:
        return None, "it is no JSON array"
    if not 1 <= len(value) <= RECORDS_MAX:
        return None, f"it holds {len(value)} records, not 1 to {RECORDS_MAX}"
    records = []
    for index, item in enumerate(value):
        why = record_why(item)
        if why is not None:
            return None, f"its record {index} is outside the record form ({why})"
        record = dict(item)
        record['expectedVersion'] = int(record['expectedVersion'])
        records.append(record)
    return records, None


def commit_of(record):
    """The StateCommit the PoX takes of `record` (agent-objects.json
    output.sends): enclave, key (the keyHash), the kind and digest of its
    cid, expectedVersion, signature; previous, callerUsed and owned are not
    sent."""
    kind, digest = cid_pointer(record['cid'])
    return (to_checksum_address(record['enclave']), bytes.fromhex(record['keyHash'][2:]), kind, digest,
            int(record['expectedVersion']), bytes.fromhex(record['signature'][2:]))


def file_done(done, at, size, validators):
    """The time the members' running count holds a file done: SEND_SECONDS
    for each FILE_CHUNK_BYTES or part of them of its `size`, times
    `validators` and one, after the later of the count so far `done` (None
    for the first file) and the time `at` of its block."""
    begin = int(at) if done is None else max(done, int(at))
    return begin + SEND_SECONDS * -(-int(size) // FILE_CHUNK_BYTES) * (int(validators) + 1)


def fold(head, row):
    """The head `head` (32 bytes) folded over the row `row`: keccak256 of
    the head and keccak256 of the row (session-rows.json heads.foldRule)."""
    return keccak(bytes(head) + keccak(bytes(row)))


# The two directions of a session's rows as sessionOf counts them
# (spec/session-rows.json heads): the names of their count, of the block of
# their last row and of their head, and whether their fold begins at the
# previousHead of their row at position 0 (the outputs, from the start
# head) or at 32 zero bytes (the inputs).
Side = namedtuple('Side', 'count last head from_first')
INPUT_SIDE = Side('inputs', 'lastInputBlock', 'inputHead', False)
OUTPUT_SIDE = Side('outputs', 'lastOutputBlock', 'outputHead', True)


class RowLogs:
    """The rows of one direction `side` (Side) of a session read from the
    chain: `logs(block, at)` the logs of that direction of the session's
    order in own block `block`, own block `at` the newest
    (pox_client.PoxClient.input_rows, output_rows); `rows` the rows held,
    in their positions from `first` on (0 but where the outputs below it
    are not read, whose fold begins at the previousHead of the row at it),
    `head` their fold and `block_of` the block of each."""

    def __init__(self, logs, side=INPUT_SIDE, first=0):
        self.logs = logs
        self.side = side
        self.first = int(first)
        self.rows = []
        self.block_of = {}
        self.head = ZERO_HEAD
        # The rows of the order each block answered, {block: [(position,
        # previousBlock, previousHead, row)]}, for the blocks whose logs
        # answered any.
        self.blocks = {}

    @property
    def held(self):
        """The position past the last row held."""
        return self.first + len(self.rows)

    def read(self, session, head):
        """The rows of sessionOf `session` (read at the header `head`) past
        the last position held: the new rows, [(position, row)] in their
        order, once each of them is read and their fold is the session's
        head of the direction; [] otherwise, the walk going on at the next
        read. Raises ReadEnd where a read of logs gives no answer."""
        count, last = int(getattr(session, self.side.count)), int(getattr(session, self.side.last))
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
                rows = [(int(log['position']), int(log['previousBlock']), bytes(log['previousHead']),
                         bytes(log['row'])) for log in self.logs(block, head.number)]
                if rows:
                    self.blocks[block] = rows
            mine = [entry for entry in rows if self.held <= entry[0] < count]
            if not mine:
                return []
            for position, _, previous_head, row in mine:
                found[position] = (row, previous_head, block)
            low, previous = min(mine)[:2]
            if low == self.held:
                break
            if previous >= block:
                return []
            block = previous
        if sorted(found) != list(range(self.held, count)):
            return []
        head_now = found[self.first][1] if not self.rows and self.side.from_first else self.head
        for position in range(self.held, count):
            head_now = fold(head_now, found[position][0])
        if head_now != bytes(getattr(session, self.side.head)):
            self.blocks.clear()
            return []
        taken = [(position, found[position][0]) for position in range(self.held, count)]
        self.rows.extend(row for _, row in taken)
        self.block_of.update((position, found[position][2]) for position, _ in taken)
        self.head = head_now
        return taken


class InputRows(RowLogs):
    """The input rows of one order read from the chain (RowLogs of its
    InputRow logs): `rows` the rows held, in their positions from 0, and
    `head` their fold from 32 zero bytes. `chain` is the run's
    order_run.OrderChain."""

    def __init__(self, chain):
        super().__init__(chain.input_rows, INPUT_SIDE)


class _File:
    """One file of the queue: its object's name, its pointer (kind, CID),
    the positions of the rows that name it (a replay's file: the
    predecessor's positions, `replay`), its state, the event that ends its
    fetch, the outcome its fetch left and, where it was left, whether for the
    sum of the session's files alone (Files._past)."""

    def __init__(self, name, kind, digest, replay=False):
        self.name = name
        self.kind = kind
        self.cid = pointer_cid(kind, digest)
        self.replay = replay
        self.positions = []
        self.state = WANTED
        self.stop = threading.Event()
        self.outcome = None
        self.past = False


class Files:
    """The queue of the files the order's input rows name (agent-objects.json
    input.writer). `run` is the order's order_run.Run, `node` the agent's
    side: stat(cid), the size the root of `cid` states, read through the
    node's own IPFS node; fetch(cid, path, max_bytes, stop), that node's
    bytes of `cid` written to `path` within `max_bytes`, None where `stop()`
    ended it, utils.BoundReached raised where they are more; has(name), the
    size of the bucket's object `name`, None where it is not there;
    put(name, path) and remove(name), the bucket's upload and removal, (ok,
    why); `folder`, the order's folder; `message_max`, messageMaxBytes of
    the parameter set in force at the order's approval; spawn(target, name),
    a thread of its own for `target`. Each raises where it gives no answer. `kept` is what the run's file keeps of it
    (kept), None for a run that begins.

    `sizes` holds the bytes the root of each position's file states. What a
    file is held to SESSION_BYTES by is the sum of them from position 0 to
    its lowest position no output row acked, its own among them (_past): a
    file two rows name counts at each, a position counts while its file is
    staged, was staged or is being fetched, and one whose row names no file,
    whose root is not read or whose file the queue left counts 0. The
    members' sum (verdict-word.json memberRecords.sessionFiles.places)
    counts, beside those, a file they refuse whose root is a file node, and
    0 for one whose root is none, of which Kubo states a size too: the queue
    leaves no file for its sum that theirs takes, where both read the same
    roots. What a later position stages or fetches is in no sum of an earlier
    one.

    A replay's file (replay; agent-objects.json input.replay) stands in the
    one queue before every file of the order's own, in the order of the
    predecessor's positions, under the queue's one rule, until an output row
    of the order answers an own input (end_precedence): from then on it
    stands behind them and holds no own file and no state's fetch back. It
    is asked for until an output row of the order answers its replay
    (REPLAY_ACK_BASE + p, the notice 54 among them), a read of the
    predecessor shows its input answered (end_replay), it is left, or the
    run ends; it is fetched and bounded as an own input's file, its bytes not
    counted with the order's inputs, and an object staged for it stays in the
    bucket to the run's end. The run's file keeps nothing of it."""

    def __init__(self, run, node, kept=None):
        self.run = run
        self.node = node
        kept = kept or {'acked': '0', 'staged': '0', 'sizes': []}
        self.acked = int(kept['acked'], 16)
        self.staged = int(kept['staged'], 16)
        self.sizes = {position: size for position, size in enumerate(kept.get('sizes', [])) if size}
        # A file without `sizes` gives the bytes of the positions it names
        # staged as one number, `bytes`: they count in the sum of a position
        # at or past the last of those (`unsized`, their bits), and a file
        # written after it keeps the number beside the sizes read since.
        self.bytes = int(kept.get('bytes', 0))
        self.unsized = sum(1 << p for p in range(self.staged.bit_length())
                           if self.staged >> p & 1 and p not in self.sizes) if self.bytes else 0
        self.files = {}
        self.names = {}
        self.read_at = {}
        self.said = set()
        self.closed = False
        self.lock = threading.Lock()
        # The replays: the order succeeded, the object each of its positions
        # names, the positions whose replay is answered, and whether their
        # files stand before the order's own.
        self.predecessor = None
        self.replay_names = {}
        self.replay_done = set()
        self.precedence = True

    def kept(self):
        """What the run's file keeps of the queue: the positions acked and
        staged, each a bit of a number in lower-case hex, the size of each
        position staged, by position, 0 for any other, and, where a file
        without the sizes was taken up, the number it gave (`bytes`)."""
        kept = {'acked': format(self.acked, 'x'), 'staged': format(self.staged, 'x'),
                'sizes': [self.sizes.get(p, 0) if self.staged >> p & 1 else 0
                          for p in range(self.staged.bit_length())]}
        return dict(kept, bytes=self.bytes) if self.bytes else kept

    def add(self, position, row, now):
        """The input row `row` at `position`, read at `now` (the run's
        clock): the file it names joins the queue, as held where the run's
        file names its position staged and as answered where it names it
        acked. A file every earlier row of which is answered is asked for
        again for this one, its object whether removed from the bucket or
        still to be: the fetch looks for it there first."""
        pointer = input_pointer(row)
        if pointer is None:
            return
        run = self.run
        if position >= SESSION_ROW_BOUND:
            run._say('row bound', f"Order {run.order_id}: its input rows from position {SESSION_ROW_BOUND} on, "
                                  f"which the members do not read, stage no file")
            return
        name = input_name(row)
        with self.lock:
            file = self.files.get(name)
            if file is None:
                file = self.files[name] = _File(name, *pointer)
                if self.staged >> position & 1:
                    file.state = HELD
            file.positions.append(position)
            size = next((self.sizes[p] for p in file.positions if p in self.sizes), None)
            if size is not None:
                self._size(file, size)
            if file.state == HELD:
                self.staged |= 1 << position
        self.names[position] = name
        self.read_at[position] = now
        if not self._live(file) and file.state in (WANTED, HELD):
            file.state = GONE
        elif self._live(file) and file.state in (GONE, REMOVING) and not self.closed:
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

    def replay(self, predecessor, position, name, kind, digest, now):
        """The input at `position` of the predecessor `predecessor`, read
        without an answer at `now` (the run's clock), whose file is the
        object `name` of the pointer (`kind`, `digest`): it joins the queue
        as a replay's file, unless its replay is answered already. A second
        position of one name is one file, and a file of its own where the
        replay of every earlier one was answered before it was staged."""
        if position in self.replay_done or position in self.replay_names:
            return
        self.predecessor = int(predecessor)
        with self.lock:
            file = self.files.get(name)
            if file is None or file.state == GONE:
                file = self.files[name] = _File(name, kind, digest, replay=True)
                if self.closed:
                    file.state = GONE
            file.positions.append(position)
        self.replay_names[position] = name
        self.read_at[(REPLAY, position)] = now

    def end_replay(self, position):
        """The replay of the predecessor's input at `position` answered (an
        output row of the order acks it, or a read of the predecessor shows
        the input answered): its file asked for no more where no other
        position names it, its fetch ended; an object staged stays."""
        if position in self.replay_done:
            return
        self.replay_done.add(position)
        file = self.files.get(self.replay_names.get(position))
        if file is None or self._live(file):
            return
        if file.state == RUNNING:
            file.stop.set()
        elif file.state == WANTED:
            file.state = GONE

    def end_precedence(self):
        """An output row of the order answered an own input: the replays'
        files stand behind the order's own from now on, said once where
        one is asked for."""
        if not self.precedence:
            return
        self.precedence = False
        if any(f.replay and f.state in (WANTED, RUNNING) and self._live(f) for f in self.files.values()):
            run = self.run
            run.logger.info(f"Order {run.order_id}: an output row answers its own input: the files of the replays "
                            f"still asked for stand behind its own and hold nothing back")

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
        """Whether a file of the queue is asked for and not in hand, a
        replay's while the replays stand before the order's own."""
        return not self.closed and any(f.state in (WANTED, RUNNING) and self._live(f)
                                       and (self.precedence or not f.replay) for f in self.files.values())

    def tick(self, now):
        """The outcomes of the fetches that ended, the removals due, each
        file left for the sum alone whose sum passes no more asked for again,
        the fetches the queue's rule starts, and the line of each file not in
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
        for file in self.files.values():
            if file.state == LEFT and file.past and self._live(file):
                with self.lock:
                    past = self._past(file)
                if past is None:
                    file.state, file.past = WANTED, False
                    self.run.logger.info(f"Order {self.run.order_id}: the file of {self._rows(file, file.positions)} "
                                         f"({file.cid}) is asked for again: the files of the input rows from "
                                         f"position 0 to its first not answered hold {SESSION_BYTES} bytes together "
                                         f"at the most")
        live = sorted((f for f in self.files.values() if f.state != GONE and self._live(f)), key=self._place)
        running = [f for f in self.files.values() if f.state == RUNNING]
        # The files the own ones are counted with: every running file while
        # the replays stand first, the own ones alone once they stand
        # behind; the replays behind them count every running file.
        counted = [f for f in running if self.precedence or not f.replay]
        kind2 = sum(1 for f in counted if f.kind == 2)
        kind3 = any(f.kind == 3 for f in counted)
        behind = False
        for file in live:
            if not behind and file.replay and not self.precedence:
                behind = True
                kind2 += sum(1 for f in running if f.replay and f.kind == 2)
                kind3 = kind3 or any(f.replay and f.kind == 3 for f in running)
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
                key = (REPLAY, position) if file.replay else position
                if (key not in self.said and not self._answered(file, position)
                        and now - self.read_at[key] >= NOT_IN_HAND_SECONDS):
                    self.said.add(key)
                    self.run.logger.warning(f"Order {self.run.order_id}: the file of {self._rows(file, [position])} "
                                            f"({file.cid}) is not in hand {int(now - self.read_at[key])} s after "
                                            f"its row was read")

    # ------------------------------------------------------------- inside

    def _answered(self, file, position):
        return position in self.replay_done if file.replay else bool(self.acked >> position & 1)

    def _live(self, file):
        return any(not self._answered(file, p) for p in file.positions)

    def _place(self, file):
        """The place of a live file in the queue: the replays' files before
        the order's own while the replays stand first, else behind them;
        each in the order of its first position not answered."""
        first = min(p for p in file.positions if not self._answered(file, p))
        if file.replay:
            return (0 if self.precedence else 2), first
        return 1, first

    def _rows(self, file, positions):
        """The rows a line names of `file`: its input rows, or the inputs of
        the predecessor a replay's file stands for."""
        listed = ', '.join(str(p) for p in positions)
        return f"the input {listed} of order {self.predecessor}" if file.replay else f"its input row {listed}"

    def _size(self, file, size):
        """`size` the bytes the root of `file` states, of each of its
        positions but those a file without the sizes counts together
        (`unsized`), a size above SESSION_BYTES held as the first above it;
        under the lock."""
        for position in file.positions:
            if not self.unsized >> position & 1:
                self.sizes[position] = min(int(size), SESSION_BYTES + 1)

    def _past(self, file):
        """The lowest position of `file` no output row acked, where the sizes
        of the positions from 0 to it pass SESSION_BYTES together, each
        position counted whose file is staged, was staged or is being
        fetched, and the file's own; None where they do not, or where every
        row naming it is answered; under the lock."""
        live = [p for p in file.positions if not self._answered(file, p)]
        if not live:
            return None
        last, counted = min(live), set(file.positions)
        for other in self.files.values():
            if other.state == RUNNING and not other.replay:
                counted.update(other.positions)
        together = sum(size for p, size in self.sizes.items() if p <= last and (self.staged >> p & 1 or p in counted))
        if self.unsized.bit_length() <= last + 1:
            together += self.bytes
        return last if together > SESSION_BYTES else None

    def _start(self, file):
        file.state = RUNNING
        file.stop = threading.Event()
        self.node.spawn(lambda: self._fetch(file), f"input-{file.cid[-12:]}")

    def _fetch(self, file):
        """One fetch of `file`, on its own thread; its outcome left for the
        tick: ('held', size) where the bucket holds the object; ('left',
        why); ('past', why), left for the sum of the session's files;
        ('stopped',); ('again', why)."""
        path = os.path.join(self.node.folder, INPUTS_FOLDER, f"{file.name}.part")
        outcome = None
        try:
            size = self.node.has(file.name)
            if size is not None:
                outcome = ('held', int(size))
                if not file.replay:
                    with self.lock:
                        self._size(file, size)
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
        if not file.replay:
            with self.lock:
                self._size(file, stated)
                past = self._past(file)
            if past is not None:
                return 'past', (f"with its {stated} bytes the files of the input rows from position 0 to {past} hold "
                                f"more than {SESSION_BYTES} bytes together")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            count = self.node.fetch(file.cid, path, stated, file.stop.is_set)
        except BoundReached:
            return 'left', f"it holds more than the {stated} bytes its root states"
        if count is None or file.stop.is_set():
            return ('stopped',)
        if unixfs_file_cid(path) != file.cid:
            return 'left', f"its {count} bytes give another CID than the row's pointer"
        done, why = self.node.put(file.name, path)
        return ('held', count) if done else ('again', f"the bucket did not take it ({why})")

    def _ended(self, file, outcome):
        run = self.run
        rows = self._rows(file, file.positions)
        if outcome[0] == 'held':
            with self.lock:
                file.state = HELD
                if not file.replay:
                    for position in file.positions:
                        self.staged |= 1 << position
            run.said.pop(f"file {file.name}", None)
            run.logger.info(f"Order {run.order_id}: the file of {rows} ({file.cid}) is staged as {file.name} "
                            f"({outcome[1]} bytes)")
            if not file.replay and not self._live(file):
                file.state = REMOVING
        elif outcome[0] in ('left', 'past'):
            file.state, file.past = LEFT, outcome[0] == 'past'
            run.logger.warning(f"Order {run.order_id}: the file of {rows} ({file.cid}) is not staged: {outcome[1]}")
        elif self.closed or not self._live(file):
            file.state = GONE
        elif outcome[0] == 'stopped':
            # A row read since the fetch was stopped names the file.
            file.state = WANTED
        else:
            file.state = WANTED
            run._say(f"file {file.name}", f"Order {run.order_id}: the file of {rows} ({file.cid}) was not fetched "
                                          f"({outcome[1]}); it is asked again")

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


def want_key(name):
    """The key of the want `name` in WANTS_FILE: the first WANT_KEY_HEX hex
    digits of the SHA-256 of its UTF-8 bytes."""
    return hashlib.sha256(name.encode('utf-8', 'surrogatepass')).hexdigest()[:WANT_KEY_HEX]


def wants_of(data):
    """({key: state}, bytes) of the wants file `data` (bytes); None where it
    does not read as one: JSON of an object of 'wants', at most
    STATE_NAMES_MAX keys of WANT_KEY_HEX lower-case hex digits each with a
    state, and 'bytes', a count."""
    try:
        value = json.loads(bytes(data))
    except ValueError:
        return None
    if not isinstance(value, dict) or set(value) != {'wants', 'bytes'} or not isinstance(value['wants'], dict):
        return None
    wants, staged = value['wants'], value['bytes']
    if (len(wants) > STATE_NAMES_MAX or type(staged) is not int or staged < 0
            or not all(re.fullmatch(r'[0-9a-f]{%d}' % WANT_KEY_HEX, k) and v in (WANT_STAGED, WANT_LEFT,
                                                                                  WANT_UNSERVED, WANT_ASKED)
                       for k, v in wants.items())):
        return None
    return wants, staged


class Wants:
    """The states the order's program asks for (agent-objects.json states).
    At each look into the bucket the names state.want.<cid> are listed in
    ascending order; a name not taken yet is taken once its body is read,
    and counts toward STATE_NAMES_MAX then, whatever follows; past that
    count a want is left. A want is served where its body is a canonical CID
    of a pointer kind and its name's <cid> is that CID's text: where
    state.<cid>.enc stands in the bucket, whoever wrote it, it is not
    fetched; else it is fetched on a thread of its own, one want after the
    other in the names' order, only while no file of the order's messages is
    asked for and not in hand (`blocked` at the tick): its root's stated
    size read through the node's own IPFS node (nobody serving it: left
    unserved, asked again at the later looks), held to fileMaxBytes and to
    SESSION_BYTES of the order's states together, its bytes held to that
    size and to the CID by the pointer rule and written as state.<cid>.enc. A fetch that runs is
    ended when a message's file is asked for, and begun again after it.
    Nothing of the order waits for a state, and no want or state object is
    removed. `node` is the agent's side (Service), with names(prefix,
    limit), the bucket's names that begin with `prefix`."""

    def __init__(self, run, node):
        self.run = run
        self.node = node
        self.path = os.path.join(node.folder, WANTS_FILE)
        self.wants, self.bytes = self._read()
        self.kept = self._text()
        self.queue = []
        self.outcomes = []
        self.running = None
        self.running_name = None
        self.past = False
        self.answers = {}
        self.lock = threading.Lock()

    def _read(self):
        try:
            with open(self.path, 'rb') as f:
                data = f.read(WANTS_FILE_MAX_BYTES + 1)
        except FileNotFoundError:
            return {}, 0
        except OSError as e:
            data, why = None, str(e)
        else:
            why = f"it holds more than {WANTS_FILE_MAX_BYTES} bytes" if len(data) > WANTS_FILE_MAX_BYTES else None
        read = None if data is None or why is not None else wants_of(data)
        if read is None:
            self.run.logger.warning(f"Order {self.run.order_id}: its {WANTS_FILE} does not read ({why or 'its form'}); "
                                    f"it counts no want")
            return {}, 0
        return dict(read[0]), int(read[1])

    def _text(self):
        return json.dumps({'wants': self.wants, 'bytes': self.bytes}, sort_keys=True)

    def tick(self, blocked):
        """The outcomes of the fetches that ended; the wants of the bucket
        taken in ascending order; the thread of the fetches started where
        wants wait and nothing blocks them, its fetch ended where `blocked`;
        the file written where it changed."""
        run = self.run
        with self.lock:
            outcomes, self.outcomes = self.outcomes, []
        for name, cid, outcome in outcomes:
            self._ended(name, cid, outcome)
        if blocked:
            if self.running is not None:
                self.running.set()
        else:
            try:
                names = self.node.names(WANT_PREFIX, STATE_NAMES_MAX + len(self.wants) + 1)
            except Exception as e:
                run._say('wants', f"Order {run.order_id}: the states it asks for were not listed ({e}); next tick")
                names = []
            else:
                run.said.pop('wants', None)
            for name in sorted(names):
                self._look(name)
            with self.lock:
                start = self.running is None and bool(self.queue)
                if start:
                    self.running = threading.Event()
            if start:
                stop = self.running
                self.node.spawn(lambda: self._fetches(stop), f"states-{run.order_id}")
        text = self._text()
        if text != self.kept:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                write_beside(self.path, text)
            except OSError as e:
                run._say('wants file', f"Order {run.order_id}: its {WANTS_FILE} was not written ({e}); next tick")
                return
            self.kept = text
            run.said.pop('wants file', None)

    def stop(self):
        """The run ended: the fetch that runs is ended."""
        with self.lock:
            self.queue = []
            if self.running is not None:
                self.running.set()

    def _look(self, name):
        """The want `name` at a look: taken where it is new (its body read,
        its tests made), queued where it is asked or unserved."""
        run = self.run
        key = want_key(name)
        state = self.wants.get(key)
        if state in (WANT_STAGED, WANT_LEFT):
            return
        with self.lock:
            queued = any(n == name for n, _ in self.queue)
        if state is None:
            if len(self.wants) >= STATE_NAMES_MAX:
                if not self.past:
                    self.past = True
                    run.logger.warning(f"Order {run.order_id}: the states it asks for past its "
                                       f"{STATE_NAMES_MAX:,}th name are left: past {STATE_NAMES_MAX:,} names")
                self.answers[name] = f"left: past {STATE_NAMES_MAX:,} names"
                return
            try:
                found, body = run.store(name, WANT_BOUND)
            except Exception as e:
                run._say('wants', f"Order {run.order_id}: the state it asks for by {shown(name)} was not read ({e})")
                return
            if not found:
                return
            cid = bytes(body).decode('ascii', 'replace')
            self.wants[key] = WANT_ASKED
            if cid_pointer(cid) is None:
                return self._left(name, cid, "no canonical CID")
            if name != WANT_PREFIX + cid:
                return self._left(name, cid, "its name is not its CID")
            try:
                size = self.node.has(STATE_OBJECT.format(cid=cid))
            except Exception:
                size = None
            if size is not None:
                self.wants[key] = WANT_STAGED
                self.answers[name] = "staged"
                run.logger.info(f"Order {run.order_id}: the state {cid} it asks for stands in the bucket")
                return
        elif queued or (self.running is not None and self.running_name == name):
            return
        with self.lock:
            if not queued:
                self.queue.append((name, name[len(WANT_PREFIX):]))

    def _fetches(self, stop):
        """The fetches of the wants queued, one after the other, until none
        is left or `stop` is set; each outcome left for the tick."""
        while not stop.is_set():
            with self.lock:
                if not self.queue:
                    break
                name, cid = self.queue.pop(0)
                self.running_name = name
            outcome = self._fetch(cid, stop)
            with self.lock:
                if outcome == 'stopped':
                    self.queue.insert(0, (name, cid))
                else:
                    self.outcomes.append((name, cid, outcome))
        with self.lock:
            self.running = None
            self.running_name = None

    def _fetch(self, cid, stop):
        """One fetch of the state `cid`: 'stopped', ('unserved', why), ('left',
        why) or ('staged', bytes)."""
        path = os.path.join(self.node.folder, STATES_FOLDER, f"{cid}.part")
        try:
            if self.node.has(STATE_OBJECT.format(cid=cid)) is not None:
                return 'staged', 0
            try:
                stated = int(self.node.stat(cid))
            except Exception as e:
                return 'unserved', f"nobody serves it ({e})"
            if stated > int(self.node.file_max):
                return 'left', "above fileMaxBytes"
            with self.lock:
                if self.bytes + stated > SESSION_BYTES:
                    return 'left', f"past {SESSION_BYTES:,} bytes"
            os.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                count = self.node.fetch(cid, path, stated, stop.is_set)
            except BoundReached:
                return 'left', f"it holds more than the {stated:,} bytes its root states"
            if count is None or stop.is_set():
                return 'stopped'
            if unixfs_file_cid(path) != cid:
                return 'left', "the bytes do not give the CID"
            done, why = self.node.put(STATE_OBJECT.format(cid=cid), path)
            if not done:
                return 'unserved', f"the bucket did not take it ({why})"
            with self.lock:
                self.bytes += stated
            return 'staged', stated
        except Exception as e:
            return 'unserved', str(e)
        finally:
            _remove_file(path)

    def _ended(self, name, cid, outcome):
        run = self.run
        key = want_key(name)
        if outcome[0] == 'staged':
            self.wants[key] = WANT_STAGED
            self.answers[name] = "staged"
            run.logger.info(f"Order {run.order_id}: the state {cid} it asks for is staged ({outcome[1]} bytes)")
        elif outcome[0] == 'unserved':
            self.wants[key] = WANT_UNSERVED
            self.answers[name] = "left: nobody serves it"
            run._say(f"want {key}", f"Order {run.order_id}: the state {cid} it asks for is left: {outcome[1]}; it "
                                    f"is asked for again at the next looks")
        else:
            self._left(name, cid, outcome[1])

    def _left(self, name, cid, why):
        """The want `name` left, said once: its body `cid`, as it was read,
        shown as utils.shown shows a text from outside."""
        self.wants[want_key(name)] = WANT_LEFT
        self.answers[name] = f"left: {why}"
        self.run.logger.warning(f"Order {self.run.order_id}: the state {shown(cid)} it asks for is left: {why}")


class FilePin:
    """The pin of one file of an order, an output row's object or
    result.txt, and its announcement: the file at `path`, its CID `cid`,
    `name` what the log calls it. They are asked of the agent's side `node`
    (Service's; order_run.Run's `pins`): pin(path, name) asks them in the
    background, PIN_ATTEMPTS times PIN_RETRY_SECONDS apart
    (utils.Storage.pin_file_deferred); pinning(cid) answers whether the
    attempts of an ask of the CID wait or run; pinned(cid) whether the pin
    cache records the CID. `asked_at` is the caller's clock at the last ask,
    None before the first. `spooled` is whether `path` is the spool's file
    of the CID, which the spool's own drain removes."""

    def __init__(self, path, cid, name, spooled=False):
        self.path = path
        self.cid = cid
        self.name = name
        self.spooled = spooled
        self.asked_at = None

    def ask(self, node, now):
        """Whether the pin is recorded. One that is not is asked at `now`
        (the caller's clock) from the file while it stands: the first time,
        and again once the attempts of the last ask are over, no sooner than
        PIN_ATTEMPTS times PIN_RETRY_SECONDS after it."""
        if node.pinned(self.cid):
            return True
        if node.pinning(self.cid) or not os.path.isfile(self.path):
            return False
        if self.asked_at is not None and now - self.asked_at < PIN_ATTEMPTS * PIN_RETRY_SECONDS:
            return False
        self.asked_at = now
        node.pin(self.path, self.name)
        return node.pinned(self.cid)

    def remove_file(self):
        """The file removed, its pin recorded; the spool's file left to the
        spool."""
        if not self.spooled:
            _remove_file(self.path)


def _with_spooled(pins, order_id, spooled):
    """`pins` (FilePin) and after them one for each file of the spool of
    pending pins `spooled` (utils.spooled_pins) named for an object of an
    output row of the order `order_id` whose CID none of them has."""
    named = PIN_NAME.format(name='', order=order_id)
    return pins + [FilePin(path, cid, name, spooled=True) for cid, path, name in spooled
                   if name.endswith(named) and ROW_OBJECT.fullmatch(name[:-len(named)])
                   and all(pin.cid != cid for pin in pins)]


def bins_of(pins):
    """The output rows whose stored object's file in the order's folder
    (<p>.bin) is one of `pins` (FilePin), their positions the bits of a
    number in lower-case hex: those below BINS_ROWS, the most a run's file
    holds."""
    found = 0
    for pin in pins:
        name = ROW_FILE.fullmatch(os.path.basename(pin.path))
        if name is not None and name.group(2) is None and int(name.group(1)) < BINS_ROWS:
            found |= 1 << int(name.group(1))
    return f"{found:x}"


def kept_pins(folder, order_id, bins, spooled):
    """The pins (FilePin) of the objects of the output rows of the order
    `order_id` that ended, whose files its folder `folder` or the spool of
    pending pins `spooled` (utils.spooled_pins) holds still: in ROWS_FOLDER
    the stored object of each row `bins` names (bins_of), its CID the one
    its bytes give, and each state object whose bytes give the CID of its
    file's name; then those the spool alone holds."""
    rows, pins = os.path.join(folder, ROWS_FOLDER), []
    try:
        names = sorted(os.listdir(rows))
    except OSError:
        names = []
    for found in filter(None, map(ROW_FILE.fullmatch, names)):
        position, cid, path = int(found.group(1)), found.group(2), os.path.join(rows, found.group(0))
        if cid is None and not int(bins, 16) >> position & 1:
            continue
        try:
            gives = unixfs_file_cid(path)
        except OSError:
            continue
        if cid is None or gives == cid:
            name = OUTPUT_BIN.format(position=position) if cid is None else STATE_OBJECT.format(cid=cid)
            pins.append(FilePin(path, gives, PIN_NAME.format(name=name, order=order_id)))
    return _with_spooled(pins, order_id, spooled)


class _Object:
    """An object of an output row the agent pins: its name in the bucket,
    its CID, the file it is read into (its row's own), the bytes it was read
    at (None before), and what its last read found."""

    def __init__(self, name, cid, path):
        self.name = name
        self.cid = cid
        self.path = path
        self.size = None
        self.found = None


class _Row:
    """An output row read from its frame and not seen landed: its position,
    its Frame, its records once read ([] for none), its objects once read
    (None before), the run's clock at its pins' ask, and whether its send's
    last end was a refusal at the estimate."""

    def __init__(self, position, frame):
        self.position = position
        self.frame = frame
        self.records = None
        self.objects = None
        self.asked_at = None
        self.refused = False


class Replays:
    """The replays of the order of `service` (Service), which succeeded the
    window of its predecessor `predecessor` (order_windows.Windows;
    agent-objects.json input.replay). At each tick of the service, at the
    tick's header, from the first tick of the order's service on: the
    predecessor's session (sessionOf), its InputRow and its OutputRow logs
    (RowLogs, each walked back from its last block by each row's
    previousBlock, one block a query, at most INPUT_BLOCKS_A_TICK new blocks
    a tick a direction, a block that answered kept). A zero task wallet is
    no session: nothing is staged, and it is read again at the next tick.
    The rows are taken only where every position of both directions is read
    and each direction folds to its head of that read; else nothing more is
    staged and the read is made again at the next tick. The set
    (replay_set), which holds no input row at or past SESSION_ROW_BOUND, is
    staged by the predecessor's positions, each row named by its own seq
    (replay_name), its file joining the queue of files (Files.replay); a row
    of the set that names no object is said once and staged not; a position
    staged that a later read shows answered by the predecessor ends its
    replay (Files.end_replay). Where the trustedZoneKey of the two orders'
    requests (getDORequestImages) differ, nothing is staged for the run, said
    once (input.replay.otherTemplate). No tag, window, closure of the
    predecessor's session or bound of toBlock is tested, and no switch
    decided. A run taken up, whose first frame read stands past position 0,
    stages nothing until the acks of the order's own output rows below it
    are read from its OutputRow logs (RowLogs): a replay they answer is
    asked for no more, and an own input they answer ends the replays'
    precedence (Files.end_precedence). That first frame is the one the
    service holds at the replays' first tick, which comes only once the
    service read it (Service.tick), whatever tick made the replays."""

    def __init__(self, service, predecessor):
        self.service = service
        self.predecessor = int(predecessor)
        client = service.run.chain.client
        self.inputs = RowLogs(lambda block, at: client.input_rows(self.predecessor, block, at), INPUT_SIDE)
        self.outputs = RowLogs(lambda block, at: client.output_rows(self.predecessor, block, at), OUTPUT_SIDE)
        # The order's own output rows below the first frame read, read from
        # their logs once: the reader is made at the first tick, by which
        # the service has read its first frame (None once read, or where
        # the first frame is 0); `started` once it is made.
        self.landed = None
        self.started = False
        # Whether the two orders' requests name one template (None: not
        # read yet); the set of the last read taken, [(position, row)]; the
        # positions of the set staged, {position: name}; the positions said.
        self.template = None
        self.set = []
        self.named = {}
        self.said = set()

    def tick(self, head, now):
        """The predecessor read at the header `head` (the run's clock
        `now`) and its set staged. A read that gives no answer is said once
        and made again at the next tick."""
        run = self.service.run
        order, predecessor = run.order_id, self.predecessor
        if not self.started:
            self.started = True
            if self.service.first_frame:
                client = run.chain.client
                self.landed = RowLogs(lambda block, at: client.output_rows(order, block, at), OUTPUT_SIDE)
        try:
            if self.template is None:
                self.template = self._one_template(head)
                if not self.template:
                    run.logger.warning(f"Order {order}: its request and that of order {predecessor} name other "
                                       f"templates (trustedZoneKey); none of the inputs of order {predecessor} is "
                                       f"staged as its replay")
            if not self.template:
                return
            if self.landed is not None and not self._landed(head):
                run._say('replays', f"Order {order}: the acks of its output rows below position "
                                    f"{self.service.first_frame} are not read from their logs yet; nothing is "
                                    f"staged as its replay meanwhile")
                return
            session = run.chain.client.view('sessionOf', predecessor, block=head.number)
            if str(session.taskWallet).lower() == '0x' + '00' * 20:
                run._say('replays', f"Order {order}: order {predecessor}, which it succeeds, holds no session at "
                                    f"block {head.number}; nothing is staged as its replay")
                return
            self.inputs.read(session, head)
            self.outputs.read(session, head)
        except ReadEnd as e:
            run._say('replays', f"Order {order}: the rows of order {predecessor} were not read ({e}); next tick")
            return
        if self.inputs.held != int(session.inputs) or self.outputs.held != int(session.outputs):
            run._say('replays', f"Order {order}: of order {predecessor} {self.inputs.held} of {session.inputs} input "
                                f"rows and {self.outputs.held} of {session.outputs} output rows are read at block "
                                f"{head.number}; they are read again at the next tick")
            return
        run.said.pop('replays', None)
        files = self.service.files
        self.set = replay_set(self.inputs.rows, self.outputs.rows, predecessor)
        unanswered = {position for position, _ in self.set}
        for position in sorted(set(self.named) - unanswered):
            if position not in files.replay_done:
                run.logger.info(f"Order {order}: order {predecessor} answers its input {position}: its file is "
                                f"asked for no more")
            files.end_replay(position)
        for position, row in self.set:
            if position in self.named or position in self.said:
                continue
            name = replay_name(row)
            self.said.add(position)
            if name is None:
                run.logger.info(f"Order {order}: the input {position} of order {predecessor} is read without an "
                                f"answer and names no object it stages (a seq of {REPLAY_NAMES} or above, a CIDv0, "
                                f"or the pointer of no bytes)")
                continue
            self.named[position] = name
            run.logger.info(f"Order {order}: the input {position} of order {predecessor} is read without an answer: "
                            f"its file is staged as {name}")
            files.replay(predecessor, position, name, *input_pointer(row), now)

    def _landed(self, head):
        """Whether the acks of the order's own output rows below the first
        frame read are read: its OutputRow logs, all of the count sessionOf
        gave at the tick (Service.session) and folded to its output head,
        each ack answering what it answers (Service._answer). A read that
        gives no answer raises ReadEnd."""
        service = self.service
        self.landed.read(service.session, head)
        if self.landed.held < service.first_frame:
            return False
        for row in self.landed.rows:
            service._answer(ack_of(row))
        self.landed = None
        return True

    def _one_template(self, head):
        """Whether the request of the order and that of its predecessor name
        one template: getDORequestImages' trustedZoneKey of each, the
        requests _getOrder names, at `head`."""
        client, order = self.service.run.chain.client, self.service.run.order_id
        keys = []
        for order_id in (order, self.predecessor):
            request = int(client.view('_getOrder', order_id, block=head.number).doRequest)
            keys.append(bytes(client.view('getDORequestImages', request, block=head.number).trustedZoneKey))
        return keys[0] == keys[1]


class RowsCount:
    """The members' running count of the files of the output rows of the order
    `order_id` (file_done; verdict-word.json memberRecords.servedFiles.window):
    each row's stored object, then its state objects, entered in the order of
    the rows' positions, each at the time of the block its row landed in.
    `kept` is what the run's file keeps of the order's rows: `counted`, the
    rows from position 0 on that are in the count, the count itself (`done`,
    None while no file is in it) and the validators' count it is made with;
    one that holds no `counted` is counted anew from position 0. A row the
    run saw land gives its block's time and its objects' sizes (landed);
    what it does not know of a row below sessionOf's count is read from the
    chain and from what the node holds of its objects (take)."""

    def __init__(self, order_id, kept):
        self.order_id = int(order_id)
        self.kept = kept
        if COUNTED_MEMBER not in kept:
            kept.update({COUNTED_MEMBER: 0, 'done': None})
        # What is known of the rows not in the count, {position: (the time of
        # its block or None, its objects' sizes or None)}, and the reader of
        # the OutputRow logs of the rows whose block is not known.
        self.rows = {}
        self.logs = None
        # The sizes read of the objects of rows whose sizes are not all read,
        # {(position, name): size}, and the time (time.monotonic()) from
        # which the call that runs asks none, None before its first.
        self.sized = {}
        self.sizes_until = None

    def landed(self, position, at, sizes):
        """The row at `position`, in a block of the time `at` (None: not
        known), its objects' sizes `sizes` (None: not known)."""
        if position >= self.kept[COUNTED_MEMBER]:
            self.rows[position] = (at, sizes)

    def take(self, session, head, client, node, store):
        """Whether every output row of sessionOf `session`, read at the
        header `head`, is in the count once what is missing of them was read,
        at most INPUT_BLOCKS_A_TICK rows a call: each row's block from the
        order's OutputRow logs (RowLogs, `client` the run's
        pox_client.PoxClient) and the time of that block's header, its
        objects by the row's own pointer and the StateCommitted logs of its
        transaction (row_states), their sizes by _size, none asked once
        COUNT_LOOK_SECONDS have passed since the call's first. The registry's
        validatorCount() (`node.validators`) is read for the first file and
        kept. Raises ReadEnd where the chain gives no answer; the next call
        goes on from what was read."""
        self.sizes_until = None
        outputs = int(session.outputs)
        missing = [position for position in range(self.kept[COUNTED_MEMBER], outputs)
                   if None in self.rows.get(position, (None,))]
        if missing:
            if self.logs is None:
                self.logs = RowLogs(lambda block, at: client.output_rows(self.order_id, block, at), OUTPUT_SIDE,
                                    first=missing[0])
            self.logs.read(session, head)
        for position in [p for p in missing if p < self.logs.held][:INPUT_BLOCKS_A_TICK]:
            if self._sizes_over():
                break
            block = self.logs.block_of[position]
            at, sizes = self.rows.get(position, (None, None))
            if at is None:
                at = int(client.header(block).timestamp)
            if sizes is None:
                sizes = self._sizes(position, block, head, client, node, store)
            self.rows[position] = (at, sizes)
        return self._enter(outputs, node)

    def _enter(self, outputs, node):
        """The rows known whole enter the count in their positions' order;
        whether every row below `outputs` is in it."""
        kept = self.kept
        while kept[COUNTED_MEMBER] < outputs:
            at, sizes = self.rows.get(kept[COUNTED_MEMBER], (None, None))
            if at is None or sizes is None:
                return False
            if sizes and kept['validators'] is None:
                count = node.validators()
                if count is None:
                    return False
                kept['validators'] = int(count)
            for size in sizes:
                kept['done'] = file_done(kept['done'], at, size, kept['validators'])
            self.rows.pop(kept[COUNTED_MEMBER])
            kept[COUNTED_MEMBER] += 1
        return True

    def _sizes_over(self):
        """Whether the call that runs asks no size any more
        (COUNT_LOOK_SECONDS)."""
        return self.sizes_until is not None and time.monotonic() >= self.sizes_until

    def _sizes(self, position, block, head, client, node, store):
        """The sizes of the objects of the row at `position`, landed in
        `block`, in their order; None where one is not read yet (_size) or
        the call asks none any more (_sizes_over), those read kept for the
        next call."""
        objects = []
        pointer = output_pointer(self.logs.rows[position - self.logs.first])
        if pointer is not None:
            objects.append((OUTPUT_BIN.format(position=position), pointer_cid(*pointer), f"{position}.bin"))
        for kind, digest in client.row_states(self.order_id, position, block, head.number):
            cid = cid_of_pointer(kind, digest)
            objects.append((STATE_OBJECT.format(cid=cid), cid, f"{position}.{cid}.enc"))
        for name, cid, file in objects:
            if (position, name) in self.sized:
                continue
            if self._sizes_over():
                return None
            if self.sizes_until is None:
                self.sizes_until = time.monotonic() + COUNT_LOOK_SECONDS
            size = self._size(position, name, cid, os.path.join(node.folder, ROWS_FOLDER, file), node, store)
            if size is None:
                return None
            self.sized[position, name] = size
        sizes = [self.sized[position, name] for name, _, _ in objects]
        self.sized = {of: size for of, size in self.sized.items() if of[0] != position}
        return sizes

    def _size(self, position, name, cid, path, node, store):
        """The size of the object `name` of the row at `position`, its CID
        `cid`: its file `path` in the order's folder where its bytes give the
        CID, else the bucket's object while the bucket holds the row's frame
        of this order, else what its root states (`node.stat`, Kubo's).
        Where none gives it, None while the store gives no answer (one that
        gives none by the thread's deadline among them: utils.DeadlinePassed),
        else ORDER_DATA_MAX_BYTES, with which the count ends no sooner than
        the members'."""
        try:
            if unixfs_file_cid(path) == cid:
                return os.path.getsize(path)
        except OSError:
            pass
        answered = True
        try:
            found, data = store(OUTPUT_FRAME.format(position=position), FRAME_BOUND)
            if found and frame_of(bytes(data), self.order_id, position)[0] is not None:
                size = node.has(name)
                if size is not None:
                    return int(size)
        except (Exception, DeadlinePassed):
            answered = False
        try:
            return int(node.stat(cid))
        except Exception:
            return ORDER_DATA_MAX_BYTES if answered else None


class Service:
    """The service of the rows of the order of `run` (order_run.Run) while
    its enclaves run, one tick of it at each tick of the run (tick); `node`
    is the agent's side of it (order_run.Run's `rows`): Files' members, and
    `file_max`, fileMaxBytes of the parameter set in force at the order's
    approval; pin(path, name), pinning(cid) and pinned(cid), the pins of
    FilePin; spooled(), the files of the spool of pending pins
    (utils.Storage.spooled_files); validators(), the registry's
    validatorCount(), None where it gives no answer.

    The output rows: their frames are read from sessionOf's count of
    outputs on, at most ROWS_A_TICK a tick and while fewer than ROWS_A_TICK
    rows wait to land. A row's stored object (kind 2 or 3) is read into a
    file of the order's folder, its size first, within fileMaxBytes,
    whatever the sum of the answers read: not there yet, it holds the row
    back; above that bound it is not pinned and the row goes; its bytes
    held to the frame's pointer by the pointer rule (utils.unixfs_file_cid),
    pinned and announced, else not pinned and read again at each tick, the
    row going all the same. The pins of a row's objects are asked first and
    waited for at most PIN_WAIT_SECONDS; one not recorded is asked again
    while the run lasts, once its last ask's attempts are over, whether its
    row landed or not (unpinned, FilePin); those of the rows that landed
    before the process took the run up are among them, from the files the
    node still holds (_take_earlier). A row's records are read from its
    .commits object first (records_of; none where the bucket holds none,
    the row and those behind it held back where it is not read or is
    outside its form), and the state object of each record is a file of the
    row after its stored object, read and pinned as it is within
    fileMaxBytes. The rows are asked of the wallet's queue
    (order_run.Run._want) strictly in position order, one row a send,
    addOutput(orderId, row, signature) as the frame holds them, or, for a
    row with records, addOutputWithCommits(orderId, row, signature,
    commits), its records in their order (commit_of), its gas limit the
    table's figure by its records (sends.table_figure); each under the key
    ROW_KEY, its test sessionOf(orderId).outputs above its position, its gas
    wait ending at the order's end, behind the row before it (the start for
    position 0: sends.Sends.want `after`); a send that ended is asked again
    while sessionOf, read RPC_REPLICA_LAG_BLOCKS below the head, holds the
    session running, at most sends.SENDS_OF_ONE_MAX sends of a row where
    each before ended refused or reverted, and no row once it holds it
    closed or once the order's sends ended so sends.ORDER_ENDS_MAX times
    (order_run.Run.rows_stop), nor before a start of the order is recorded
    (order_run.Run._start_recorded). Each row on the chain enters
    the members' running count of the order's files in its position's order,
    its block's time and its objects' sizes, a row whose send was mined while
    no process ran among them (RowsCount). The run's file keeps the next
    position to ask, the running count, the rows it holds and the
    validators' count it was made with; a
    run taken up reads the frames of the bucket from sessionOf's count on
    and asks their sends again by their keys."""

    def __init__(self, run, node):
        self.run = run
        self.node = node
        self.inputs = InputRows(run.chain)
        self.files = Files(run, node, run.state['inputs'])
        self.wants = Wants(run, node)
        self.replays = None
        # The first frame position read, sessionOf's count of outputs at the
        # first read: a run taken up reads the acks of the rows below it from
        # their logs (Replays).
        self.first_frame = None
        self.session = None
        self.head = None
        self.frame_next = None
        self.pending = {}
        # The positions of the rows whose objects this process read.
        self.read = set()
        # The pins of the rows' objects asked and not recorded (FilePin),
        # those of rows that landed among them, and whether those of the rows
        # that landed before the first frame read are taken in
        # (_take_earlier).
        self.unpinned = []
        self.earlier_taken = False
        self.closed = False
        if run.state['rows'] is None:
            run.state['rows'] = {'next': 0, 'done': None, 'validators': None}
        self.kept = run.state['rows']
        # The running count of the rows' files, and whether it held every row
        # of the order on the chain at the run's end (stop).
        self.count = RowsCount(run.order_id, self.kept)
        self.counted = False

    def tick(self, now):
        """sessionOf at the newest header (order_run.Run.saw) and the
        order's new input rows (InputRows.read), whose files join the queue;
        on an order that succeeded a window, the predecessor's rows read at
        that header (Replays); the queue closed once
        sessionOf answers the session closed; the output rows' frames from
        the next position on, whose acks answer the order's inputs; the
        queue's tick; the states asked for (Wants.tick, blocked while a
        message's file is asked for and not in hand); the output rows
        landed, read, prepared and asked
        (_rows); what the run's file keeps of the queue. A read that gives
        no answer is said once and made again at the next tick."""
        run = self.run
        taken = []
        head = None
        try:
            head = run.chain.head()
            run.saw(head)
            self.session = run.chain.view('sessionOf', head.number)
            self.head = head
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
        if self.frame_next is None and self.session is not None:
            self.frame_next = self.first_frame = int(self.session.outputs)
        if not self.earlier_taken and self.first_frame is not None:
            self.earlier_taken = self._take_earlier(self.first_frame)
        windows = run.windows
        if self.replays is None and windows is not None and windows.predecessor is not None:
            self.replays = Replays(self, windows.predecessor)
        if self.replays is not None and head is not None and self.session is not None:
            self.replays.tick(head, now)
        if self.session is not None and int(self.session.status) == CLOSED_STATUS:
            self.files.close()
        if self.session is not None:
            self._read_frames()
        self.files.tick(now)
        self.wants.tick(self.files.asked())
        self._rows(now)
        run.state['inputs'] = self.files.kept()

    def stop(self):
        """The run ended: every fetch of the queue and of the states asked
        for ended; for the window of the order's files, the objects whose
        pins are not recorded of the rows whose objects this process did not
        read taken in (_take_earlier), every row's on a run that ended before
        its rows' session was read, and the count of the rows' files gone on
        with to the last row of the session the run read the order's end
        with (`counted` whether it holds them all)."""
        self.files.close()
        self.wants.stop()
        if not self.earlier_taken:
            self.earlier_taken = self._take_earlier()
        else:
            self._take_earlier(unread=True)
        if self.run.session is not None:
            self.session, self.head = self.run.session, self.run.newest
            for position, row in self.pending.items():
                self.count.landed(position, None, self._sizes_of(row))
            self.counted = self._count_files()

    def last_pass(self, now):
        """The rows that are read asked of the queue in position order with
        no wait for their pins (_ask_rows), where the result is sent whatever
        rows wait (order_run.Run._post; agent-objects.json
        result.agent.lastPass)."""
        self._ask_rows(now, pins=False)

    def holds_result(self, outputs):
        """Whether the result's send waits for the order's rows below
        position `outputs` while the run's wait for transaction.call lasts
        (order_run.Run._post; agent-objects.json result.agent.lastPass): one
        whose frame is not read (_unread), or one read and not seen landed
        whose objects are not read or whose pins' wait is not over, or that
        is not asked yet, or whose send is out, mined and not seen landed,
        taken off its nonce (CANCELLED) and asked again once the gas wait is
        over, or waiting where its last end was no refusal at its estimate.
        A row the PoX's estimate refused holds it no more, nor any once the
        session is closed; once the order's rows stop
        (order_run.Run.rows_stop) a row holds it only while its send is
        waiting, out, or mined and not seen landed."""
        if self.closed:
            return False
        run = self.run
        stopped = run.rows_stop() is not None
        if not stopped and self._unread(outputs):
            return True
        for position, row in self.pending.items():
            if position >= int(outputs):
                continue
            key = self._key(position)
            status = run.sender.status(key)
            if stopped:
                if status is not None and status.state in sends.HELD and key in run.asked:
                    return True
                continue
            if row.objects is None or status is None or key not in run.asked:
                return True
            if (status.state in (sends.OUT, sends.MINED, sends.CANCELLED)
                    or (status.state == sends.WAITING and not row.refused)):
                return True
        return False

    def out(self, outputs):
        """Whether a send of the order's rows is out, or one of a row below
        position `outputs` waiting in the queue or taken off its nonce and
        not asked again yet (order_run.Run._leave_nonces)."""
        run = self.run
        for position in self.pending:
            state = run._state_of(self._key(position))
            if state == sends.OUT or (state in (sends.WAITING, sends.CANCELLED) and position < int(outputs)):
                return True
        return False

    def keys(self):
        """The keys of the sends of the rows that wait to land."""
        return [self._key(position) for position in sorted(self.pending)]

    # ------------------------------------------------------------- inside

    def _key(self, position):
        return ROW_KEY.format(order=self.run.order_id, position=position)

    def _unread(self, outputs):
        """Whether a row below position `outputs` is not on the chain by the
        session last read and its frame is not read (_read_frames): before
        the first read of the session neither is known of any row."""
        landed = 0 if self.session is None else int(self.session.outputs)
        return max(landed, self.frame_next or 0) < int(outputs)

    def _read_frames(self):
        """The frames from the next position on, at most ROWS_A_TICK and
        while fewer than ROWS_A_TICK rows wait to land: each read whole
        within FRAME_BOUND bytes, its ack answering the order's input or a
        replay (_answer), its row waiting to land; the first not there,
        above its bound or outside
        its frame (said once) ends the tick's read, and is read again at the
        next."""
        run = self.run
        while len(self.pending) < ROWS_A_TICK:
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
            self._answer(ack_of(frame.row))
            self.pending[self.frame_next] = _Row(self.frame_next, frame)
            self.frame_next += 1

    def _answer(self, ack):
        """What an output row of the order answers (ack_of's `ack`): an own
        input's file asked for no more where its rows are answered, and the
        replays' files behind the order's own from then on; a replay's file
        asked for no more."""
        if ack is None:
            return
        if ack[0] == OWN:
            self.files.ack(ack[1])
            self.files.end_precedence()
        else:
            self.files.end_replay(ack[1])

    def _rows(self, now):
        """The rows sessionOf holds leave the rows that wait, each into the
        running count of the files; each pin of an object not recorded is
        asked again where its last ask's attempts are over (FilePin.ask),
        and the files whose pins are recorded are removed; the rows that
        wait are prepared in position order up to the first held back, their
        objects read again where their bytes gave another CID; then asked
        (_ask_rows)."""
        if self.session is None:
            return
        if int(self.session.status) == CLOSED_STATUS and not self.closed:
            self.closed = True
            self.run.logger.info(f"Order {self.run.order_id}: its session is closed; no output row of it is sent "
                                 f"any more")
        landed = int(self.session.outputs)
        for position in sorted(p for p in self.pending if p < landed):
            self._landed(self.pending.pop(position))
        self.run.rows_landed(landed)
        self._count_files()
        for pin in list(self.unpinned):
            if pin.ask(self.node, now):
                self.unpinned.remove(pin)
                pin.remove_file()
        for position in sorted(self.pending):
            row = self.pending[position]
            if row.objects is None and not self._prepare(row, now):
                break
            for obj in row.objects:
                if obj.found == OTHER:
                    self._read_again(obj, now)
        self._ask_rows(now)

    def _take_earlier(self, landed=None, unread=False):
        """The objects of the order's rows below position `landed` (None:
        of every row, at the run's end; where `unread`, of those alone from
        the first frame
        read on whose objects this process did not read) whose bytes the node holds,
        into `unpinned`, each file once: each file
        of ROWS_FOLDER (ROW_FILE) whose bytes give the CID of its object, a
        stored object's by the pointer of its row's frame, read from the
        bucket, a state object's by the file's name; then each file of the
        spool of pending pins named for an object of a row of the order
        whose CID none of those gives. They are the rows of a run a process
        started again took up, landed before it, which it reads no more. One
        whose pin is recorded leaves the list at the next look (_rows).
        Whether it was done: False where the store gives no answer for a
        frame, after which no other is read: the stored objects of the
        frames not read are left out, every other object is taken, and one
        line says so."""
        run, taken, left, silent = self.run, [], [], None
        folder = os.path.join(self.node.folder, ROWS_FOLDER)
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            names = []
        for found in filter(None, map(ROW_FILE.fullmatch, names)):
            position, cid = int(found.group(1)), found.group(2)
            if landed is not None and position >= int(landed):
                continue
            if unread and (position < self.first_frame or position in self.read):
                continue
            name = OUTPUT_BIN.format(position=position) if cid is None else STATE_OBJECT.format(cid=cid)
            if cid is None:
                if silent is None:
                    try:
                        there, data = run.store(OUTPUT_FRAME.format(position=position), FRAME_BOUND)
                    except Exception as e:
                        silent = e
                if silent is not None:
                    left.append(position)
                    continue
                frame = frame_of(bytes(data), run.order_id, position)[0] if there else None
                if frame is None or not frame.kind:
                    continue
                cid = pointer_cid(frame.kind, frame.digest)
            path = os.path.join(folder, found.group(0))
            try:
                gives = unixfs_file_cid(path) == cid
            except OSError:
                continue
            if gives:
                taken.append(FilePin(path, cid, PIN_NAME.format(name=name, order=run.order_id)))
        cids, paths = {pin.cid for pin in self.unpinned}, {pin.path for pin in self.unpinned}
        taken = _with_spooled(taken, run.order_id, self.node.spooled())
        self.unpinned.extend(pin for pin in taken if (pin.cid not in cids if pin.spooled else pin.path not in paths))
        if silent is not None:
            run._say('earlier', f"Order {run.order_id}: the frames of {len(left)} of its output rows (the first row "
                                f"{min(left)}) were not read ({silent}): the pins of their stored objects "
                                f"{'are not asked' if landed is None else 'wait for them'}; the pins of {len(taken)} "
                                f"other objects of its rows, whose files the node holds, are asked")
        return silent is None

    def _objects_of(self, row):
        """The objects of `row` the agent pins, in their order: its stored
        object where its frame names one, then the state object of each of
        its records, each CID once (agent-objects.json output.stateObjects)."""
        folder = os.path.join(self.node.folder, ROWS_FOLDER)
        objects = []
        if row.frame.kind:
            objects.append(_Object(OUTPUT_BIN.format(position=row.position),
                                   pointer_cid(row.frame.kind, row.frame.digest),
                                   os.path.join(folder, f"{row.position}.bin")))
        for cid in dict.fromkeys(record['cid'] for record in row.records):
            objects.append(_Object(STATE_OBJECT.format(cid=cid), cid,
                                   os.path.join(folder, f"{row.position}.{cid}.enc")))
        return objects

    def _read_records(self, row):
        """The records of `row` from its .commits object, [] where the
        bucket holds none: True once read; False where the store gives no
        answer, or the object is above COMMITS_BOUND or outside its form
        (said once, the row and those behind it held back, read again at the
        next tick)."""
        run = self.run
        name = OUTPUT_COMMITS.format(position=row.position)
        try:
            size = self.node.has(name)
            if size is None:
                row.records = []
                return True
            if int(size) > COMMITS_BOUND:
                why = f"it holds {size} bytes, more than {COMMITS_BOUND}"
            else:
                found, data = run.store(name, COMMITS_BOUND)
                if not found:
                    raise Exception(f"{name} {data}")
                row.records, why = records_of(data)
        except Exception as e:
            run._say(f"row {row.position}", f"Order {run.order_id}: its output row {row.position} waits: its {name} "
                                            f"was not read ({e})")
            return False
        if why is not None:
            run._say(f"row {row.position}", f"Order {run.order_id}: its {name} is outside its form ({why}); its row "
                                            f"and those behind it wait, and it is read again at each tick")
            row.records = None
            return False
        return True

    def _prepare(self, row, now):
        """Reads the records of `row` (_read_records) and then its objects,
        each within fileMaxBytes, whatever the sum of the answers read: True
        once each is read or found above that bound, their pins asked; False
        where the records are not read, or one object is not in the bucket
        or the store gives no answer (said once), the row held back and its
        records and objects read again at the next tick."""
        run = self.run
        if not self._read_records(row):
            return False
        objects = self._objects_of(row)
        for obj in objects:
            try:
                obj.found = self._read(obj, int(self.node.file_max))
            except Exception as e:
                obj.found = None
                why = f"its {obj.name} was not read ({e})"
            else:
                why = f"its {obj.name} is not in the bucket" if obj.found == ABSENT else None
            if why is not None:
                for done in objects:
                    _remove_file(done.path)
                run._say(f"row {row.position}", f"Order {run.order_id}: its output row {row.position} waits: {why}")
                return False
        run.said.pop(f"row {row.position}", None)
        for obj in objects:
            self._found(obj, now)
        row.objects = objects
        row.asked_at = now
        self.read.add(row.position)
        return True

    def _read(self, obj, bound):
        """What a read of `obj` within `bound` bytes finds (GIVES, OTHER,
        ABOVE, ABSENT), its size read first; raises where the store gives
        no answer or the read does not end whole."""
        size = self.node.has(obj.name)
        if size is None:
            return ABSENT
        obj.size = int(size)
        if obj.size > bound:
            return ABOVE
        os.makedirs(os.path.dirname(obj.path), exist_ok=True)
        found, count = self.run.store(obj.name, bound, obj.path)
        if not found:
            raise Exception(f"{obj.name} {count}")
        obj.size = int(count)
        return GIVES if unixfs_file_cid(obj.path) == obj.cid else OTHER

    def _found(self, obj, now):
        """The pin of `obj` asked where its bytes give its CID and the pin
        cache does not record it (FilePin), its file kept while it is not
        recorded (unpinned); one line where they do not or it is above its
        bound."""
        run = self.run
        if obj.found == GIVES:
            pin = FilePin(obj.path, obj.cid, PIN_NAME.format(name=obj.name, order=run.order_id))
            if pin.ask(self.node, now):
                pin.remove_file()
            else:
                self.unpinned.append(pin)
        elif obj.found == OTHER:
            _remove_file(obj.path)
            run._say(f"object {obj.name}", f"Order {run.order_id}: the bytes of its {obj.name} do not give {obj.cid}; "
                                           f"it is not pinned and is read again at each tick, and its row is sent")
        elif obj.found == ABOVE:
            run.logger.warning(f"Order {run.order_id}: its {obj.name} holds {obj.size} bytes, above the bound it is "
                               f"read within; it is not pinned, and its row is sent")

    def _read_again(self, obj, now):
        """`obj`, whose bytes gave another CID, read again: pinned once they
        give its CID."""
        try:
            obj.found = self._read(obj, int(self.node.file_max))
        except Exception as e:
            self.run._say(f"object {obj.name}", f"Order {self.run.order_id}: its {obj.name} was not read again ({e})")
            obj.found = OTHER
            return
        if obj.found == GIVES:
            self.run.said.pop(f"object {obj.name}", None)
        if obj.found != OTHER:
            self._found(obj, now)
        else:
            _remove_file(obj.path)

    def _pins_waited(self, row, now):
        pins = [obj.cid for obj in row.objects if obj.found == GIVES]
        return now - row.asked_at >= PIN_WAIT_SECONDS or all(self.node.pinned(cid) for cid in pins)

    def _ask_rows(self, now, pins=True):
        """The rows that wait, in position order, asked of the queue up to
        the first whose objects are not read or, where `pins`, whose pins'
        wait is not over: a send held that the run asked is left as it stands; one that
        ended is asked again where sessionOf, read RPC_REPLICA_LAG_BLOCKS
        below the head, holds the session running (no row is asked once it
        holds it closed), at most sends.SENDS_OF_ONE_MAX sends of a row
        where each before ended refused or reverted; every other is asked
        (_ask). None is asked while no start of the order is recorded
        (order_run.Run._start_recorded), whose send goes first; none once the
        order's rows stop
        (order_run.Run.rows_stop), said once; on an order whose own window
        is kept, none from the position order_run.Run.rows_held names on
        that is not signed yet, a waiting send of it taken out of the queue
        (sends.Sender.drop), said once."""
        run = self.run
        if not run._start_recorded():
            return
        stop = run.rows_stop()
        if stop is not None:
            run._say('rows stop', f"Order {run.order_id}: {stop}; no output row of it is sent any more, and its "
                                  f"result is sent without them")
            return
        held = run.rows_held()
        runs = None
        for position in sorted(self.pending):
            row = self.pending[position]
            if self.closed or row.objects is None or (pins and not self._pins_waited(row, now)):
                return
            key = self._key(position)
            status = run.sender.status(key)
            state = None if status is None else status.state
            if held is not None and position >= held[0] and state not in (sends.OUT, sends.MINED):
                for later in sorted(p for p in self.pending if p >= position):
                    if run.sender.drop(self._key(later)):
                        run.asked.discard(self._key(later))
                run._say('window rows', f"Order {run.order_id}: {held[1]}")
                return
            if state in (sends.OUT, sends.MINED):
                row.refused = False
            if state in sends.HELD and key in run.asked:
                continue
            if state in sends.ENDS and key in run.asked:
                row.refused = state == sends.REFUSED
                if runs is None:
                    runs = self._session_runs()
                if not runs:
                    return
                run._say(f"row send {position}", f"Order {run.order_id}: the send of its output row {position} "
                                                 f"ended {state}{f' ({status.reason})' if status.reason else ''}; "
                                                 f"it is sent again while the session runs")
            if not self._ask(row):
                return

    def _session_runs(self):
        """Whether sessionOf, read RPC_REPLICA_LAG_BLOCKS below the newest
        header, holds the session running (status 1 or 2); where it holds it
        closed no row is asked any more (said once). False where the read
        gives no answer."""
        run = self.run
        try:
            head = run.chain.head()
            status = int(run.chain.view('sessionOf', max(0, int(head.number) - RPC_REPLICA_LAG_BLOCKS)).status)
        except ReadEnd as e:
            run._say('row gate', f"Order {run.order_id}: its session was not read ({e}); its rows wait")
            return False
        if status == CLOSED_STATUS and not self.closed:
            self.closed = True
            run.logger.info(f"Order {run.order_id}: its session is closed; no output row of it is sent any more")
        return status in RUNNING_STATUSES

    def _ask(self, row):
        """Asks the queue for the send of `row` (order_run.Run._want), its
        position named in the run's file first, behind the row before it or,
        for position 0, the start; whether it was asked."""
        run = self.run
        position = row.position
        self.kept['next'] = max(int(self.kept['next']), position + 1)

        def landed(block):
            try:
                return int(run.chain.view('sessionOf', block).outputs) > position
            except ReadEnd:
                return None
        if row.records:
            call = run.chain.output_commits_call(row.frame.row, row.frame.signature,
                                                 [commit_of(record) for record in row.records])
        else:
            call = run.chain.output_call(row.frame.row, row.frame.signature)
        after = self._key(position - 1) if position else run.start_key
        return run._want(self._key(position), call, 'row', landed, gas_end=run.order_end,
                         records=row.records, after=after) is not None

    def _landed(self, row):
        """`row` seen landed: its receipt's block kept among the run's
        receipts, and what the run knows of it given to the count of the
        order's files (RowsCount.landed), which reads the rest: the time of
        that block, none where the queue holds no receipt of it or the
        header is not read, and its objects' sizes."""
        run = self.run
        status = run.sender.status(self._key(row.position))
        block = status.block if status is not None and status.state == sends.MINED else None
        at = None
        if block is not None:
            run.state['receipt'] = max(int(run.state['receipt'] or 0), int(block))
            try:
                at = int(run.chain.client.header(block).timestamp)
            except ReadEnd:
                pass
        self.count.landed(row.position, at, self._sizes_of(row))
        run.logger.info(f"Order {run.order_id}: its output row {row.position} is on the chain"
                        f"{f' (block {block})' if block is not None else ''}")

    @staticmethod
    def _sizes_of(row):
        """The sizes of the objects of `row` in their order as its reads
        found them, None where they are not all read."""
        sizes = None if row.objects is None else [obj.size for obj in row.objects]
        return None if sizes is None or None in sizes else sizes

    def _count_files(self):
        """The rows on the chain into the running count of the order's files
        (RowsCount.take), those the run did not see land read from it; a read
        that gives no answer is said once and made again at the next tick.
        Whether each row of the session last read is in the count."""
        run = self.run
        try:
            counted = self.count.take(self.session, self.head, run.chain.client, self.node, run.store)
        except ReadEnd as e:
            run._say('rows count', f"Order {run.order_id}: its output rows on the chain were not read for the count of "
                                   f"its files ({e}); they are read again")
            return False
        run.said.pop('rows count', None)
        return counted


def _remove_file(path):
    try:
        os.remove(path)
    except OSError:
        pass
