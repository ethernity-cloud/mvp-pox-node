"""The run of one order once its enclaves are up: Run, its state as data,
its step one tick every TICK_SECONDS; and the node's own closing of an
order before its start (close_order, Run.close). pox-smart-contract-litvm
spec/agent-objects.json `start`, `bounds`, `result` and
`result.notPosted`, spec/handover.json `start`.

A tick looks at what each step needs, each read with its own try: a read
that gives no answer is no answer, and the step is looked at again at the
next tick. The store's objects every tick; the start object
(session.wallet.proof) whole within START_BOUND bytes and by its grammar
(start_object), and the start sent through the wallet's queue
(sends.Sender) once it is read, held by the order's gas wait alone
(gas_ledger.gas_wait_active); the order's status, orderTerminatedAt and
sessionOf every READ_SECONDS; the heartbeat every BEAT_SECONDS; the
validators' IPFS nodes every PEERS_SECONDS; the service of the order's
rows (order_rows.Service) every tick but where the node closes the order;
the windows of a reserved order (order_windows.Windows) at each tick until
they are known, its own window with the order's reads; the notice and the
fail of a window it succeeds once that window is missed
(missed_window.MissedWindow), looked at with the order's reads.
The wait for transaction.call
is one: it ends WAIT_BEFORE_DEADLINE_SECONDS before the order's result
deadline (result_deadline), counted by the newest header's time at each read
of the chain, so that a termination read meanwhile moves it.
transaction.call is read within CALL_BOUND bytes by its grammar and its
order (call_object); after it transaction.txt within TRANSACTION_BOUND
bytes by the strict reading (utils.result_transaction) and, where the call
names a pointer, result.txt into a file within the order's fileMaxBytes,
whose bytes give that pointer (pointer_cid), each read again at every tick
until the wait ends where it is not there or its bytes do not give the
pointer, result.txt on disk before the run's file names the result; the
stored result is v3: and the transaction, with a colon and the
pointer's CID where there is one (stored_result), at most STORED_MAX_BYTES.
A call outside its grammar or of another order, and a transaction.txt the
strict reading refuses, close the order at once; at the end of the wait with
no stored result taken the node closes the order.

The stored result is posted (_post): the pin of result.txt and its
announcement asked first (order_rows.FilePin) and waited for at most
order_rows.PIN_WAIT_SECONDS; where a process started again finds the result
named by the run's file and result.txt not whole in the order's folder, the
file is read again from the bucket before its pin is asked
(_read_result_again); a start not recorded sent before it, and before any
row; the order's rows below the call's count of outputs sent first, where the service
of its rows holds the result (order_rows.Service.holds_result), until the
wait for transaction.call is over (Run.wait_over): from then on a last pass
asks the rows that are read with no wait for their pins
(order_rows.Service.last_pass) and no row holds the result; then
_addResultToOrderV2(orderId,
stored, the call's cover) asked of the queue under result:<order>, held by
the gas wait alone (none from the order's end on, from a session's hard
deadline on for a session, from the order's termination on where that is
earlier), asked again at every tick, late too, until the PoX holds another
status. A start, a row, a result or a closing that ended
refused or reverted is asked again at most twice, sends.SENDS_OF_ONE_MAX
sends of it in all, the ends counted by key in the run's file (ends); once
the order's sends ended so sends.ORDER_ENDS_MAX times, or one row's
SENDS_OF_ONE_MAX times, no further row of it is sent and its result goes
without them (rows_stop). A send refused at its estimate goes at the gas
table's figure behind the send of the order it follows alone (a row the
row before it or the start, the result the last row of its cover:
sends.Sends.want `after`). Inside a reserved order's own hand-over window
(order_windows.Windows, from its fromBlock to its toBlock) no gas wait
holds a send of the order and each takes the network's price whatever the
order's cap, the sends waiting or out at the first head inside it priced
anew (_price_in_window); above toBlock the cap and the wait stand again.
While the gas wait holds, a send of the order out at its capped fields is
taken off its nonce, which the wallet's later sends wait behind, and is asked
again once the wait is over (_leave_nonces). From the wait's end on the rows
and the result take the network's price, those waiting or out priced anew
then (_price_past_the_wait); the start and the node's own closing, whose wait
has no end, keep the cap. Once the chain holds the order CLOSED or CANCELED,
of which the PoX takes none of its sends, those left are taken out of the
queue or off their nonces (take_off_nonces).
Once the kept window's toBlock is passed no output row not signed yet is
signed until transaction.call is read, and then none at or above its count
of outputs (rows_held). A refusal at its estimate
(or a revert) ends nothing until sessionOf, read at a block at least
RPC_REPLICA_LAG_BLOCKS past the last receipt of the order's own sends,
contradicts the call: a start of another task wallet, or another cover with
no send of the order still out nor one of a row its cover counts waiting in
the queue; the node then closes the order. The run ends
once the chain holds the order CLOSED or CANCELED: POSTED where its result
was mined.
Until transaction.call is read, the trustedzone's container is
looked at every CONTAINER_SECONDS: a trustedzone the CAS refused is started
again for the registry's next member while the start window lasts and no
start object is read; a trustedzone that does not run once the window has
passed or the start object is read ends nothing, one line saying so. The
securelock's container ends nothing.

Every closing before the start is the node's own: its text, which the
stored grammar reads as no transaction (close_text), through
_addResultToOrderV2 with the cover sessionOf answers, zeros with no start
(cover_of), asked of the queue under close:<order> while the order is
PROCESSING; a run that closes ends once the chain holds the order CLOSED or
CANCELED.

The run's state is its file, orders/<id>/run.json under the network's
folder (RUN_FILE, run_text): written whole by the agent before the bucket is
prepared, and by the run (Run._keep) before each send it asks of the queue,
whose key it names among its sends, before each start of the trustedzone
for the registry's next member, and at the end of each tick where the state
changed, its end among it. A process started again reads it (read_run,
live_runs) and the run goes on from it. The write of its end carries the
members' window of the order's files where one opens (WINDOW_MEMBER,
Run._files_window), which a process started again before the window's end
takes up (open_windows)."""
import json
import logging
import math
import os
import re
import threading
import time
from collections import namedtuple

from eth_utils import keccak

import missed_window
import order_rows
import order_windows
import sends
from constants import RPC_REPLICA_LAG_BLOCKS
from gas_ledger import capped_fee_fields, gas_wait_active
from order_rows import pointer_cid
from pox_client import ReadEnd
from utils import (RESULT_TRANSACTION_REFUSALS, TRANSACTION_TEXT_MAX_BYTES, result_transaction, sync_file,
                   unixfs_file_cid)

TICK_SECONDS = 5
CONTAINER_SECONDS = 10
READ_SECONDS = 60
BEAT_SECONDS = 60
PEERS_SECONDS = 60
# The objects the run reads and the most bytes it reads of each
# (agent-objects.json bounds: session.wallet.proof 1,024, transaction.call
# 256, transaction.txt 8,194; result.txt the order's fileMaxBytes): an object
# above its bound is one not there.
START_OBJECT = 'session.wallet.proof'
START_BOUND = 1024
CALL_OBJECT = 'transaction.call'
CALL_BOUND = 256
TRANSACTION_OBJECT = 'transaction.txt'
TRANSACTION_BOUND = TRANSACTION_TEXT_MAX_BYTES
RESULT_OBJECT = 'result.txt'
# The start object's grammar (agent-objects.json start.grammar): "v1:", the
# order as a plain decimal of at most 20 digits, the task wallet as 0x and 40
# lower-case hex digits, and 1 to 256 bytes of attestation in lower-case hex.
START_GRAMMAR = re.compile(rb'v1:(0|[1-9][0-9]{0,19}):(0x[0-9a-f]{40}):((?:[0-9a-f]{2}){1,256})')
# transaction.call's grammar (agent-objects.json result.call.grammar): "v3:",
# the order, the outputs and the inputs as plain decimals, the output and the
# input heads as 0x and 64 lower-case hex digits, the kind 0, 2 or 3 and the
# digest as 64 lower-case hex digits; outputs and inputs at most COUNT_MAX,
# and the kind 0 with a digest of zeros alone (no result.txt stored).
CALL_GRAMMAR = re.compile(rb'v3:(0|[1-9][0-9]{0,19}):(0|[1-9][0-9]{0,9}):(0|[1-9][0-9]{0,9}):0x([0-9a-f]{64})'
                          rb':0x([0-9a-f]{64}):([023]):([0-9a-f]{64})')
COUNT_MAX = 4294967295
# Field 1 of a result string, the task code, where it is a run of 1 to 20
# digits (result-fields.json storedGrammar.statuses.decoded), for the log.
TASK_CODE = re.compile(r'[^:]*:([0-9]{1,20}):')
# The most bytes of a stored result the PoX takes (result-fields.json
# storedGrammar.pox.maxStoredBytes), which bound the node's own text.
STORED_MAX_BYTES = 2768
# The seconds before the order's result deadline at which the wait for
# transaction.call ends (agent-objects.json result.agent.wait: no sooner).
WAIT_BEFORE_DEADLINE_SECONDS = 300
# The seconds before a session's end from which no gas wait holds its
# result (session-rows.json times.hardDeadline).
HARD_DEADLINE_SECONDS = 120
# The members' window of an order's files (verdict-word.json
# memberRecords.servedFiles.window) ends limitSeconds after the running
# count holds its last file done (order_rows.file_done). Where no parameter
# set is in force at the order's approval, limitSeconds is the figure of
# the network's chain (result-fields.json v6.limits.networks, each row's
# network by its chainId in gas-table.json networks): LIMIT_SECONDS_UNSET
# by chain id, and LIMIT_SECONDS_UNLISTED for a chain of no row
# (v6.limits.unlisted).
LIMIT_SECONDS_UNSET = {8995: 600, 80002: 360, 137: 360, 4441: 360, 11155111: 360}
LIMIT_SECONDS_UNLISTED = 360
ZERO_WALLET = '0x' + '00' * 20
ZERO_HEAD = bytes(32)
# The statuses of an order (_getOrder's status).
PROCESSING = 1
CLOSED = 2
CANCELED = 3
STATUS_NAMES = {0: 'OPEN', PROCESSING: 'PROCESSING', CLOSED: 'CLOSED', CANCELED: 'CANCELED'}

# How a run ended, once the chain holds the order CLOSED or CANCELED: `kind`
# one of POSTED (the enclave's result mined), CLOSED_OWN (the node's own
# closing mined), CLOSED_BY_CHAIN (neither); `text` its line.
End = namedtuple('End', 'kind text')
POSTED = 'posted'
CLOSED_OWN = 'own'
CLOSED_BY_CHAIN = 'closed'
END_KINDS = (POSTED, CLOSED_OWN, CLOSED_BY_CHAIN)
# transaction.call as read: the cover (outputs, inputs, outputHead,
# inputHead, the heads as bytes) and the pointer of result.txt (kind, digest
# as bytes; 0 and zeros for none).
Call = namedtuple('Call', 'outputs inputs outputHead inputHead kind digest')
# What a look at the trustedzone's container answers: whether it runs,
# whether the CAS refused it (utils.trustedzone_refused), and whether that
# refusal stands in its log (utils.refused_in_log).
Trustedzone = namedtuple('Trustedzone', 'running refused in_log', defaults=(False,))


class MemberRefusals:
    """The members of the validator set one run's trustedzone was started
    for, each by its validator's address, None for the CAS address its
    compose holds, the one it runs for `member`, and those of them whose CAS
    refused it in its log (utils.refused_in_log)."""

    def __init__(self, member):
        self.member = member
        self.asked = {member}
        self.refused = set()
        self.round = self.last = False

    def look(self, refused):
        """A look at the trustedzone: whether its member's CAS `refused` it
        in its log."""
        self.last = bool(refused)
        if refused and self.member is not None:
            self.refused.add(self.member)

    def next(self, member, started):
        """The sweep's next member is `member`, and the trustedzone was
        `started` again for it or not."""
        self.round = bool(started) and member in self.asked and self.asked <= self.refused
        self.asked.add(member)
        if started:
            self.member = member

    def every(self):
        """Whether the CAS of every member refused it: its last start came
        back to a member it was started for before, the CAS of each it was to
        be started for having refused it, and the last look finds it refused.
        A member the sweep passed over gave no answer or did not attest
        (cas_resolver.resolve_cas)."""
        return self.round and self.last


# The key of an order's start in the wallet's queue (sends).
START_KEY = 'start:{order}'
# The run's file in the order's folder, the most bytes of it read (a chosen
# bound), and its members, those of the run's state (run_state).
RUN_FILE = 'run.json'
RUN_FILE_MAX_BYTES = 65536
RUN_MEMBERS = ('order', 'pox', 'bucket', 'staged', 'start', 'restarts', 'call', 'result', 'receipt', 'posted',
               'posted_at', 'closing', 'closed', 'sends', 'end', 'inputs', 'rows', 'ends')
# The members the service of the order's rows keeps (order_rows.Service);
# a file of the other members alone is the file of a run that served no
# row, and reads with them None and no end counted.
ROWS_MEMBERS = ('inputs', 'rows')
# The member that counts the ends of the order's sends, refused or reverted,
# by key (Run._want); a file of the other members alone reads with none
# counted.
ENDS_MEMBER = 'ends'
# A member a file may hold beside RUN_MEMBERS: the ends of the order's sends
# the run took off their nonce while its gas wait held them (Run._leave_nonces),
# by key, of its start, its result, its closing and the rows the chain does not
# hold yet (Run.rows_landed); a file without it is one with none.
CANCELS_MEMBER = 'cancels'
# A member a file's `rows` may hold beside its three and
# order_rows.COUNTED_MEMBER (whose absence has its count made anew), a count
# no part reads: such a file reads, and the state taken from it leaves the
# member out (run_of).
ROWS_BYTES = 'bytes'
# The member a file holds beside RUN_MEMBERS once its run ended with the
# members' window of the order's files open (Run._files_window): `at` the time
# the PoX records the posted result at, or the run's end where no result.txt
# is posted, `size` the bytes of result.txt, `limit` limitSeconds, `end` the
# window's end by the chain's time, None until the registry's
# validatorCount() is read, and `bins` the output rows whose stored object's
# pin was not recorded at the run's end (order_rows.bins_of). A file without
# it is one with no window open.
WINDOW_MEMBER = 'window'
WALLET_TEXT = re.compile(r'0x[0-9a-f]{40}')
# The members of what a run's file keeps of the queue of the input files
# (order_rows.Files.kept).
INPUTS_MEMBERS = {'acked', 'staged', 'sizes', 'bytes'}
# A set of positions below order_rows.SESSION_ROW_BOUND as the bits of a
# number in lower-case hex.
BITS_TEXT = re.compile(r'[0-9a-f]{1,%d}' % (order_rows.SESSION_ROW_BOUND // 4))
HEX_TEXT = re.compile(r'0x(?:[0-9a-f]{2})+')
DIGEST_TEXT = re.compile(r'0x[0-9a-f]{64}')


def start_object(data, order_id):
    """(wallet, attestation, None) of the start object `data` (bytes) of the
    order `order_id`, the wallet as written and the attestation as 0x and its
    hex; (None, None, why) otherwise, `why` 'grammar' for bytes outside the
    grammar and 'order' for an object of another order (agent-objects.json
    vectors.start)."""
    found = START_GRAMMAR.fullmatch(data)
    if found is None:
        return None, None, 'grammar'
    if int(found.group(1)) != int(order_id):
        return None, None, 'order'
    return found.group(2).decode(), '0x' + found.group(3).decode(), None


def call_object(data, order_id):
    """(Call, None) of transaction.call `data` (bytes) of the order
    `order_id`; (None, why) otherwise, `why` 'grammar' for bytes outside the
    grammar (CALL_GRAMMAR, COUNT_MAX, a kind and a digest that do not go
    together) and 'order' for an object of another order (agent-objects.json
    vectors.result.calls and refused)."""
    found = CALL_GRAMMAR.fullmatch(data)
    if found is None:
        return None, 'grammar'
    outputs, inputs, kind = int(found.group(2)), int(found.group(3)), int(found.group(6))
    digest = bytes.fromhex(found.group(7).decode())
    if outputs > COUNT_MAX or inputs > COUNT_MAX or (kind == 0) != (digest == ZERO_HEAD):
        return None, 'grammar'
    if int(found.group(1)) != int(order_id):
        return None, 'order'
    return Call(outputs, inputs, bytes.fromhex(found.group(4).decode()), bytes.fromhex(found.group(5).decode()),
                kind, digest), None


def stored_result(transaction_text, cid):
    """The stored result of the transaction's text `transaction_text` (0x
    and its hex) and the CID `cid` of result.txt (None for none): v3:, the
    text, and a colon and the CID where there is one (agent-objects.json
    result.stored)."""
    return f"v3:{transaction_text}" + (f":{cid}" if cid else '')


def close_text(text):
    """The node's own result for its closing `text`: v3: and the text, its
    characters outside printable ASCII taken out and the whole cut to
    STORED_MAX_BYTES. The stored grammar reads it as no transaction, which
    is v3:0x and hex: no closing text begins with 0x."""
    return ('v3:' + ''.join(c for c in text if ' ' <= c <= '~'))[:STORED_MAX_BYTES]


def result_deadline(order_end, terminated_at, epoch_seconds):
    """The order's result deadline by the chain's time: the earlier of its
    end `order_end` (orderPlacedAt plus the hours) and its termination
    `terminated_at` (orderTerminatedAt, 0 for none), plus `epoch_seconds`
    (the pricing's params().epochSeconds)."""
    end = int(order_end) if not terminated_at else min(int(order_end), int(terminated_at))
    return end + int(epoch_seconds)


def files_window(files, validators, limit_seconds, done=None):
    """The end, by the chain's time, of the members' window of the last of
    `files`, [(the time of its block, the bytes its root states)] in their
    order (an order's rows' objects, then its result's), after the running
    count `done` of the files before them (None for none), the latest of
    their windows: each file done after the count so far
    (order_rows.file_done, `validators` the registry's validatorCount()),
    its window ending `limit_seconds` after; None for no file."""
    for at, size in files:
        done = order_rows.file_done(done, at, size, validators)
    return None if done is None else done + int(limit_seconds)


def _wait_end(order_end, session, terminated_at):
    """The chain's time at which the gas wait of an order's rows and of its
    result ends (result-fields.json v6.limits.gasWait): the order's end
    `order_end`, for a `session` its hard deadline HARD_DEADLINE_SECONDS
    before it, or its termination `terminated_at` (orderTerminatedAt, 0 for
    none, None while it is not read) where that is earlier, as the members
    end it."""
    end = int(order_end) - (HARD_DEADLINE_SECONDS if session else 0)
    return min(end, int(terminated_at)) if terminated_at else end


def unset_limit(chain_id):
    """limitSeconds of the members' window of an order approved where no
    parameter set is in force, on the chain `chain_id`: its figure of
    LIMIT_SECONDS_UNSET, LIMIT_SECONDS_UNLISTED for a chain of no row."""
    return LIMIT_SECONDS_UNSET.get(int(chain_id), LIMIT_SECONDS_UNLISTED)


def cover_of(session):
    """The cover of a result, (outputs, inputs, outputHead, inputHead), as
    sessionOf `session` answers it; zeros and zero heads with no start."""
    if str(session.taskWallet).lower() == ZERO_WALLET or not int(session.startedAt):
        return 0, 0, ZERO_HEAD, ZERO_HEAD
    return int(session.outputs), int(session.inputs), bytes(session.outputHead), bytes(session.inputHead)


def run_state(order_id, bucket, pox=None, staged=None):
    """The state of a run that begins (Run.state, the members of its file):
    the order, the PoX `pox` (lower case, None for none), its bucket, what
    the agent stages for it (`staged`, {where: [names]}: the bucket's objects
    and the files of the order's folder, None for none), and nothing of its
    start, its restarts for the registry's next member, its transaction.call,
    its stored result, its receipts, its result posted, its closing, its
    sends, its end, nothing of the service of its rows and no end of its
    sends counted."""
    return {'order': int(order_id), 'pox': None if pox is None else str(pox).lower(), 'bucket': bucket,
            'staged': staged, 'start': None, 'restarts': 0, 'call': None, 'result': None, 'receipt': None,
            'posted': None, 'posted_at': None, 'closing': None, 'closed': None, 'sends': [], 'end': None,
            'inputs': None, 'rows': None, ENDS_MEMBER: {}}


def run_text(state):
    """The text of the run file of `state`: JSON, its members in the order of
    their names."""
    return json.dumps(state, sort_keys=True)


def _count(value):
    return type(value) is int and value >= 0


def _count_or_none(value):
    return value is None or _count(value)


def _text(value):
    return isinstance(value, str)


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _staged_form(value):
    return value is None or (isinstance(value, dict) and all(
        isinstance(names, list) and all(_text(name) for name in names) for names in value.values()))


def _start_form(value):
    return value is None or (isinstance(value, dict) and set(value) <= {'wallet', 'attestation', 'block'}
                             and _matches(WALLET_TEXT, value.get('wallet'))
                             and _matches(HEX_TEXT, value.get('attestation')) and _count_or_none(value.get('block')))


def _call_form(value):
    if value is None:
        return True
    if not isinstance(value, dict) or set(value) != {'cover', 'kind', 'digest'}:
        return False
    cover = value['cover']
    return (isinstance(cover, list) and len(cover) == 4 and _count(cover[0]) and _count(cover[1])
            and _matches(DIGEST_TEXT, cover[2]) and _matches(DIGEST_TEXT, cover[3])
            and value['kind'] in (0, 2, 3) and type(value['kind']) is int and _matches(DIGEST_TEXT, value['digest']))


def _result_form(value):
    return value is None or (isinstance(value, dict) and set(value) == {'stored', 'cid', 'code'}
                             and _text(value['stored']) and (value['cid'] is None or _text(value['cid']))
                             and _count_or_none(value['code']))


def _end_form(value):
    return value is None or (isinstance(value, list) and len(value) == 2 and value[0] in END_KINDS
                             and _text(value[1]))


def _inputs_form(value):
    """What order_rows.Files.kept gives: the positions acked and staged, and
    the `sizes` of the positions staged, or, in a file without them, the
    bytes of those positions together (`bytes`), which a file written after
    it keeps beside the sizes."""
    return value is None or (isinstance(value, dict) and {'acked', 'staged'} < set(value) <= INPUTS_MEMBERS
                             and _matches(BITS_TEXT, value['acked']) and _matches(BITS_TEXT, value['staged'])
                             and _count(value.get('bytes', 0)) and _sizes_form(value.get('sizes', [])))


def _sizes_form(value):
    return (isinstance(value, list) and len(value) <= order_rows.SESSION_ROW_BOUND
            and all(_count(size) and size <= order_rows.SESSION_BYTES + 1 for size in value))


def _ends_form(value):
    return isinstance(value, dict) and all(
        isinstance(key, str) and type(count) is int and 1 <= count <= sends.SENDS_OF_ONE_MAX
        for key, count in value.items())


def _rows_form(value):
    return value is None or (isinstance(value, dict)
                             and set(value) - {ROWS_BYTES, order_rows.COUNTED_MEMBER} == {'next', 'done', 'validators'}
                             and _count(value['next']) and _count(value.get(ROWS_BYTES, 0))
                             and _count(value.get(order_rows.COUNTED_MEMBER, 0))
                             and _time_or_none(value['done']) and _count_or_none(value['validators']))


def _time_or_none(value):
    return value is None or (type(value) in (int, float) and math.isfinite(value) and value >= 0)


def _window_form(value):
    return value is None or (isinstance(value, dict) and set(value) == {'at', 'size', 'limit', 'end', 'bins'}
                             and all(_count(value[name]) for name in ('at', 'size', 'limit'))
                             and _time_or_none(value['end']) and _matches(order_rows.BINS_TEXT, value['bins']))


# The form of each member of a run's file.
MEMBER_FORMS = {
    'order': _count, 'pox': _text, 'bucket': _text, 'staged': _staged_form, 'start': _start_form,
    'restarts': _count, 'call': _call_form, 'result': _result_form, 'receipt': _count_or_none,
    'posted': _count_or_none, 'posted_at': _count_or_none, 'closing': lambda v: v is None or _text(v),
    'closed': _count_or_none, 'sends': lambda v: isinstance(v, list) and all(_text(key) for key in v),
    'end': _end_form, 'inputs': _inputs_form, 'rows': _rows_form, ENDS_MEMBER: _ends_form}


def run_of(data, order_id, pox):
    """The state the bytes `data` of a run file hold of order `order_id` on
    the PoX `pox`; None where they do not read as one: JSON of an object of
    the members RUN_MEMBERS, WINDOW_MEMBER and CANCELS_MEMBER each beside
    them or not, or of them but
    ENDS_MEMBER (then none counted), or but ROWS_MEMBERS and ENDS_MEMBER (then
    None and none counted), each of its form (MEMBER_FORMS), its order
    `order_id` and its PoX `pox`, in any case. Its `rows` is taken without
    ROWS_BYTES."""
    try:
        state = json.loads(data)
    except ValueError:
        return None
    if isinstance(state, dict):
        missing = set(RUN_MEMBERS) - set(state)
        if missing in ({ENDS_MEMBER}, set(ROWS_MEMBERS) | {ENDS_MEMBER}):
            state.update({name: None for name in missing - {ENDS_MEMBER}})
            state[ENDS_MEMBER] = {}
    if not isinstance(state, dict) or set(state) - {WINDOW_MEMBER, CANCELS_MEMBER} != set(RUN_MEMBERS):
        return None
    if not all(MEMBER_FORMS[name](state[name]) for name in RUN_MEMBERS) or not _window_form(state.get(WINDOW_MEMBER)):
        return None
    if not _ends_form(state.get(CANCELS_MEMBER, {})):
        return None
    if state['order'] != int(order_id) or state['pox'] != str(pox).lower():
        return None
    if state['rows'] is not None:
        state['rows'].pop(ROWS_BYTES, None)
    return state


def read_run(path, order_id, pox):
    """The state of the run file `path` of order `order_id` on the PoX `pox`
    (run_of), read within RUN_FILE_MAX_BYTES; None where there is none, it
    does not read, or it holds more."""
    try:
        with open(path, 'rb') as f:
            data = f.read(RUN_FILE_MAX_BYTES + 1)
    except OSError:
        return None
    return None if len(data) > RUN_FILE_MAX_BYTES else run_of(data, order_id, pox)


def _runs_of(orders_dir, pox, taken):
    """[(order id, state)] of the runs of the folder of orders `orders_dir`
    on the PoX `pox` whose state `taken(state)` takes: each folder named by
    a decimal order id whose run file reads (read_run), in the order of the
    ids."""
    try:
        names = os.listdir(orders_dir)
    except OSError:
        return []
    found = []
    for order_id in sorted(int(name) for name in names if re.fullmatch(r'0|[1-9][0-9]{0,19}', name)):
        state = read_run(os.path.join(orders_dir, str(order_id), RUN_FILE), order_id, pox)
        if state is not None and taken(state):
            found.append((order_id, state))
    return found


def live_runs(orders_dir, pox):
    """[(order id, state)] of the runs of `orders_dir` on the PoX `pox` that
    have not ended (_runs_of)."""
    return _runs_of(orders_dir, pox, lambda state: state['end'] is None)


def open_windows(orders_dir, pox, now):
    """[(order id, state)] of the runs of `orders_dir` on the PoX `pox` that
    ended with the members' window of the order's files open
    (WINDOW_MEMBER), its end not read or after the time `now` (_runs_of)."""
    def is_open(state):
        window = state.get(WINDOW_MEMBER)
        return state['end'] is not None and window is not None and (window['end'] is None or now < window['end'])
    return _runs_of(orders_dir, pox, is_open)


def posted_file(state):
    """The stored result of the run state `state` where the run ended with it
    posted and it names a result.txt, None otherwise."""
    result = state['result'] if state['end'][0] == POSTED else None
    return result if result is not None and result['cid'] is not None else None


def result_file_pin(path, cid, order_id):
    """The pin of result.txt of the order `order_id`, the file at `path`
    whose bytes give the CID `cid` (order_rows.FilePin)."""
    return order_rows.FilePin(path, cid, f"the result of order {order_id}")


def take_result_file(store, path, cid, bound):
    """result.txt read by `store` (Run's) from the order's bucket into `path`
    within `bound` bytes, on disk (utils.sync_file) once its bytes give the
    CID `cid`: None then, else why it is not taken. Raises where the store
    gives no answer or the file is not written."""
    found, why = store(RESULT_OBJECT, bound, path)
    if not found:
        return f"its {RESULT_OBJECT} was not taken ({why})"
    if unixfs_file_cid(path) != cid:
        os.remove(path)
        return f"the bytes of its {RESULT_OBJECT} do not give the pointer its {CALL_OBJECT} names ({cid})"
    sync_file(path)
    return None


def result_file_again(order_id, store, path, cid, bound):
    """The result.txt of the stored result of the order `order_id` where
    `path` may not hold it: None where the file there gives its CID `cid`;
    else it is read again from the order's bucket (take_result_file), and
    what there is to say of it, (level, line): that it is read again, or
    that the node does not hold it. Raises where the store gives no answer
    or the file is not written."""
    if os.path.isfile(path) and unixfs_file_cid(path) == cid:
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    why = take_result_file(store, path, cid, bound)
    if why is None:
        return logging.INFO, (f"Order {order_id}: its {RESULT_OBJECT} did not stand whole in the order's folder; it is "
                              f"read again from its bucket ({cid})")
    return logging.WARNING, (f"Order {order_id}: the node does not hold its {RESULT_OBJECT} ({cid}): {why}; its result "
                             f"is posted and its file is not served")


def order_keys(order_id, state):
    """The keys of the sends of the order `order_id` in the wallet's queue:
    its start's, its result's, its closing's, and those of its output rows
    below the next position its run's state `state` keeps (`rows`), which
    names no row's key; no row's where `state` is None or keeps none."""
    rows = (state or {}).get('rows') or {}
    return [START_KEY.format(order=order_id), f"result:{order_id}", f"close:{order_id}"] + [
        order_rows.ROW_KEY.format(order=order_id, position=position) for position in range(int(rows.get('next', 0)))]


def take_off_nonces(sender, keys):
    """The sends of `keys`, those of an order that has ended or the start of
    a run no trustedzone stands for, in the queue of `sender` (sends.Sender):
    one waiting is taken out (Sender.drop), and one out with its caller's fee
    fields is taken off its nonce once the base fee stands above them
    (Sender.cancel, `behind`), its own bytes mined meanwhile where a block
    takes them; one out without is left to the queue's price. The keys of
    those taken off their nonce so."""
    marked = []
    for key in keys:
        status = sender.status(key)
        if status is None or status.state not in (sends.WAITING, sends.OUT):
            continue
        if not (status.state == sends.WAITING and sender.drop(key)) and sender.cancel(key, behind=True):
            marked.append(key)
    return marked


# The runs that tick in the process, each from its first tick to its end
# (Run.tick), whose files keep_running writes.
_running = set()
_running_lock = threading.Lock()


def keep_running(seconds):
    """Writes the file of each run that ticks in the process (Run._keep)
    once its tick in progress is over, waiting at most `seconds` for each; a
    run whose tick does not end by then is passed over, its file holding the
    state of its last write."""
    with _running_lock:
        runs = list(_running)
    for run in runs:
        if run.lock.acquire(timeout=seconds):
            try:
                run._keep()
            finally:
                run.lock.release()


class OrderChain:
    """The reads and the bound calls of one order's run: `client`
    (pox_client.PoxClient) for the PoX's views and the newest header, `pox`
    the PoX (a web3 contract) for the calls, `pricing` the pricing contract
    (read by its fields' names), `network` the config.NetworkConfig, whose
    fee fields and ceiling an EIP-1559 send takes. Each read raises ReadEnd
    where it gives no answer."""

    def __init__(self, client, pox, pricing, network, order_id, request_id=None):
        self.client = client
        self.pox = pox
        self.pricing = pricing
        self.network = network
        self.order_id = int(order_id)
        self.request_id = None if request_id is None else int(request_id)

    def head(self):
        return self.client.header()

    def view(self, name, block, *args):
        return self.client.view(name, *(args or (self.order_id,)), block=block)

    def input_rows(self, block, at):
        """The InputRow logs of the order in the own block `block`, the own
        block `at` the newest (pox_client.PoxClient.input_rows)."""
        return self.client.input_rows(self.order_id, block, at)

    def broker_view(self, name, block, at):
        """The broker's view `name` of the order at `block`, of the contract
        at `at` under the broker's ABI (the order's data owner)."""
        return self.client.view(name, self.order_id, block=block, at=at)

    def owner_view(self, name, block, at, *args):
        """The view `name` with `args` at `block` of the contract at `at`
        under its ABI in pox_client.VIEWS (the order's data owner, or the
        pricing it names)."""
        return self.client.view(name, *args, block=block, at=at)

    def keeper_call(self, name, at, *args):
        """The bound call `name` with `args` of the reservation broker at
        `at` (the order's data owner): a keeper's notice or fail."""
        return getattr(self.client.contract_at('broker', at).functions, name)(*args)

    def gas_price_wei(self):
        """The network's GAS_PRICE in wei."""
        return int(self.client.w3.to_wei(self.network.gas_price, self.network.gas_price_measure))

    def base_fee(self):
        """The newest block's base fee, None on a chain without one."""
        try:
            block = self.client.w3.eth.get_block('latest')
        except Exception as e:
            raise ReadEnd(f"the newest block: {e}") from None
        fee = block.get('baseFeePerGas')
        return None if fee is None else int(fee)

    def pricing_params(self):
        try:
            return self.pricing.functions.params().call()
        except Exception as e:
            raise ReadEnd(f"the pricing's params: {e}") from None

    def facts(self, block):
        """(gas price cap, whether a session, the newest gas table) of the
        order at `block`: orderTerms' gasPriceCapWei, the request's
        getDORequestImages session (the request _getOrder names where none
        was given), the PoX's newest gas table."""
        cap = int(self.view('orderTerms', block).gasPriceCapWei)
        if self.request_id is None:
            self.request_id = int(self.view('_getOrder', block).doRequest)
        session = bool(self.view('getDORequestImages', block, self.request_id).session)
        return cap, session, self.client.gas_table(block)

    def fees(self, cap, priority, in_window=False):
        """The fee fields of an order's send: the capped fields of an
        EIP-1559 network under a cap above 0 (gas_ledger.capped_fee_fields,
        the operator's MAX_FEE_PER_GAS the ceiling, 0 for none), else None, the
        network's price (sends.network_price); the network's price inside
        the order's own hand-over window (`in_window`), whatever the cap."""
        network = self.network
        if in_window or not cap or not getattr(network, 'eip1559', False):
            return None
        ceiling = int(self.client.w3.to_wei(network.max_fee_per_gas, network.gas_price_measure))
        return capped_fee_fields(cap, priority, ceiling)[1]

    def start_call(self, wallet, attestation):
        return self.pox.functions.start(self.order_id, self.client.w3.to_checksum_address(wallet),
                                        bytes.fromhex(attestation[2:]))

    def result_call(self, text, cover):
        return self.pox.functions._addResultToOrderV2(self.order_id, text, cover)

    def output_call(self, row, signature):
        """addOutput(orderId, row, signature), the row and its signature as
        bytes."""
        return self.pox.functions.addOutput(self.order_id, bytes(row), bytes(signature))

    def output_commits_call(self, row, signature, commits):
        """addOutputWithCommits(orderId, row, signature, commits), `commits`
        the records' StateCommits in their order (order_rows.commit_of)."""
        return self.pox.functions.addOutputWithCommits(self.order_id, bytes(row), bytes(signature), list(commits))

    def transaction(self, text):
        """(utils.ResultTransaction, rule) of transaction.txt `text` (bytes)
        by the strict reading for the order, the network's PoX and chain
        (utils.result_transaction)."""
        return result_transaction(text, self.order_id, self.network.contract_address, self.network.chain_id)


class Run:
    """The run of order `order_id` whose bucket is `bucket` once its
    enclaves are up. `deadline` (the clock's value) ends its start window;
    `order_end` is the order's end by the chain's time (orderPlacedAt plus
    the hours), from which the wait for transaction.call ends (wait_end, the
    clock's value, set at each read of the chain; None until the first).
    `chain` its OrderChain, `store(name, max_bytes, path=None)` a read of the
    bucket's object, (True, bytes) or, written to the file `path`, (True, its
    count of bytes), or (False, why), raising where the store gives no
    answer; `result_path` the file result.txt is read into, within
    `file_max_bytes` (fileMaxBytes of the parameter set in force at the
    order's approval); `containers` with trustedzone() (a Trustedzone, raising where
    docker gives no answer), restart() (the trustedzone started again for
    the registry's next member, whether it was) and names_cas (whether the
    order's compose names a CAS); `sender` the wallet's queue
    (sends.Sender); `params(t)` the parameter set in force at time `t`;
    `heartbeat(run)` the heartbeat's tick, handed the run; `peers()` the
    look at the validators' IPFS nodes; `pins` the agent's side of the pin of
    result.txt (order_rows.FilePin's `node`; None: no pin is asked); `clock`
    time.monotonic in the agent; `keep(text)` the write of the run's file
    (run_text; None: no file is written); `rows` the agent's side of the service of the order's rows
    (order_rows.Service, ticked at each tick of the run; None: no row is
    served); `windows` whether the run reads the order's windows
    (order_windows.Windows, its `windows`; None where it reads none) and,
    with them, sends the notice and the fail of a missed window it succeeds
    (missed_window.MissedWindow, its `missed`); `window_limit()` limitSeconds
    of the members' window of the order's files, asked at the run's end
    (None: no window is kept). The
    newest header the run or its rows' service read is `newest`
    (saw).
    `state` is the run's data (run_state, the state of the run's file where a
    process started again takes it up): the order, the PoX, its bucket, what
    the agent staged, the start object read (and the block its start was
    mined in), the restarts for the next member, transaction.call read (its
    cover as [outputs, inputs, outputHead, inputHead], the heads as 0x and
    hex, and its pointer's kind and digest), the stored result taken (its
    text, the CID of result.txt or None, and the task code its result string
    names, or None), the highest block of a receipt of the order's own sends,
    the block its result was mined in and the time the PoX records it at
    (orderResultAt), the node's own closing asked (its result), the block it
    was mined in, the keys of the sends asked of the queue, the end, and
    what the service of its rows keeps: of its input rows' files the
    positions acked and staged and the size of each staged
    (order_rows.Files), of
    its output rows the next position to ask, the running count of their
    files and the validators' count it was made with
    (order_rows.Service), and the ends of its sends, refused or reverted,
    by key (ends, _may_ask); with its end, the members' window of the
    order's files where one opens (window, _files_window)."""

    def __init__(self, order_id, bucket, deadline, order_end, chain, store, containers, sender, params, logger,
                 heartbeat=None, peers=None, clock=time.monotonic, state=None, result_path=None,
                 file_max_bytes=None, pins=None, keep=None, rows=None, windows=False, window_limit=None):
        self.chain = chain
        self.store = store
        self.result_path = result_path
        self.file_max_bytes = file_max_bytes
        self.window_limit = window_limit
        self.pins = pins
        self._result_pin = None
        # Whether result.txt was looked for by this process: taken by it, or
        # read again for a stored result the run's file names
        # (_read_result_again).
        self.result_read = False
        self.pin_from = None
        self.pin_waited = False
        self.head_at = None
        self.containers = containers
        self.sender = sender
        self.params = params
        self.logger = logger
        self.heartbeat = heartbeat
        self.peers = peers
        self.peers_at = None
        self.clock = clock
        self.deadline = deadline
        self.order_end = order_end
        self.wait_end = None
        self.state = state if state is not None else run_state(order_id, bucket)
        self.order_id = self.state['order']
        self.keep = keep
        # The text of the run's file last written, the keys of the sends this
        # run asked of the queue, and those whose last end is counted in the
        # state's ends; the lock a tick holds (keep_running).
        self.kept = None
        self.asked = set()
        self.counted = set()
        self.lock = threading.Lock()
        self.facts = None
        self.pricing = None
        self.session = None
        self.status = None
        self.terminated_at = None
        self.read_at = None
        self.looked_at = None
        self.beat_at = clock()
        self.said = {}
        self.missing = None
        self.newest = None
        self.windows = order_windows.Windows(self) if windows else None
        # The notice and the fail of the window the order succeeds, once it
        # is missed (missed_window.MissedWindow), on a run that reads its
        # windows.
        self.missed = missed_window.MissedWindow(self) if windows else None
        # Whether the order's sends were priced at the first head inside its
        # own window (_price_in_window).
        self.window_priced = False
        # Whether the end of the gas wait of its rows and of its result was
        # taken (_price_past_the_wait).
        self.past_the_wait = False
        self.rows = None if rows is None else order_rows.Service(self, rows)

    @property
    def end(self):
        found = self.state['end']
        return None if found is None else End(*found)

    @property
    def call_cover(self):
        """The cover transaction.call states, (outputs, inputs, outputHead,
        inputHead) with the heads as bytes; None before it is read."""
        call = self.state['call']
        if call is None:
            return None
        outputs, inputs, output_head, input_head = call['cover']
        return int(outputs), int(inputs), bytes.fromhex(output_head[2:]), bytes.fromhex(input_head[2:])

    @property
    def result_pin(self):
        """The pin of result.txt (order_rows.FilePin), one for the run; None
        while no stored result is taken, and for one that names no file."""
        result = self.state['result']
        if self._result_pin is None and result is not None and result['cid'] is not None:
            self._result_pin = result_file_pin(self.result_path, result['cid'], self.order_id)
        return self._result_pin

    @property
    def start_key(self):
        return START_KEY.format(order=self.order_id)

    @property
    def close_key(self):
        return f"close:{self.order_id}"

    @property
    def result_key(self):
        return f"result:{self.order_id}"

    def tick(self):
        """One step of the run (_tick) under the run's lock, the run among
        those that tick in the process (keep_running) from its first tick to
        its end; its end, None while it goes on. At its end the service of
        its rows and the look at a missed window stop, and the run's file is
        written once with the end and the members' window of the order's
        files (_files_window)."""
        with _running_lock:
            _running.add(self)
        with self.lock:
            end = self._tick()
            if end is not None:
                if self.rows is not None:
                    self.rows.stop()
                if self.missed is not None:
                    self.missed.stop()
                window = self._files_window()
                if window is not None:
                    self.state[WINDOW_MEMBER] = window
            self._keep()
        if end is not None:
            with _running_lock:
                _running.discard(self)
        return end

    def _files_window(self):
        """The members' window of the order's files at the run's end, as the
        run's file keeps it (WINDOW_MEMBER), its end not read yet: of
        result.txt where the result is posted naming one, a result.txt that
        does not stand in the order's folder counted with no bytes, and of
        the output rows' files the state's running count holds, or, where
        that count does not hold every row on the chain yet
        (order_rows.Service.counted), will hold. None where neither names a
        file, or where the run keeps no window (`window_limit` None)."""
        result = posted_file(self.state)
        counted = self.rows is None or self.rows.counted
        if self.window_limit is None or (result is None and counted
                                         and (self.state['rows'] or {}).get('done') is None):
            return None
        stands = result is not None and os.path.isfile(self.result_path)
        return {'at': int(time.time()) if result is None else int(self.state['posted_at']),
                'size': os.path.getsize(self.result_path) if stands else 0, 'limit': int(self.window_limit()),
                'end': None, 'bins': order_rows.bins_of([] if self.rows is None else self.rows.unpinned)}

    def _tick(self):
        now = self.clock()
        closing = self.state['closing'] is not None
        self._note_receipts()
        if self.end is None:
            self._read_chain(now)
        if self.end is None and self.windows is not None and not closing:
            self.windows.tick()
        if self.end is None and self.missed is not None:
            self.missed.tick()
        if self.end is None and self.rows is not None and not closing:
            self.rows.tick(now)
        if self.end is None and self.windows is not None:
            self._price_in_window()
        if self.end is None:
            self._price_past_the_wait()
            self._leave_nonces()
        if self.end is None and not closing and self.state['call'] is None:
            self._look_store()
        if (self.end is None and self.state['closing'] is None and self.state['call'] is not None
                and self.state['result'] is None):
            self._take_objects()
        if self.end is None and self.state['closing'] is None and self.state['result'] is not None:
            self._post(now)
        elif self.end is None and self.state['closing'] is None and self.state['start'] is not None:
            self._want_start()
        if self.end is None and self.state['closing'] is None and self.state['call'] is None:
            self._look_trustedzone(now)
        if self.end is None and closing:
            self._want_closing()
        self.beat()
        if self.end is None and self.peers is not None and (self.peers_at is None
                                                             or now - self.peers_at >= PEERS_SECONDS):
            self.peers_at = now
            self.peers()
        if (self.end is None and self.state['closing'] is None and self.state['result'] is None
                and self.wait_over(now)):
            missing = self.missing or f"no {CALL_OBJECT} was read"
            self.close(f"Order {self.order_id}: Task execution failed, {missing} by the end of the wait for it, "
                       f"{WAIT_BEFORE_DEADLINE_SECONDS} s before the order's result deadline")
        return self.end

    def beat(self):
        """The heartbeat's tick, BEAT_SECONDS after its last one, until the
        run has its end: every tick of the run makes it, and a step of a
        tick that waits asks it meanwhile (EtnyPoXNode.__run_enclaves)."""
        now = self.clock()
        if self.end is None and self.heartbeat is not None and now - self.beat_at >= BEAT_SECONDS:
            self.beat_at = now
            self.heartbeat(self)

    def wait_over(self, now):
        """Whether the wait for transaction.call is over at the run's clock
        `now` (wait_end; not before the first read that sets it)."""
        return self.wait_end is not None and now >= self.wait_end

    def close(self, text):
        """The node's own closing of the order before its start: `text`
        logged at ERROR, the node's result (close_text) kept in the state,
        and its send asked (_want_closing); the run's next ticks look at it.
        The Status of the send, None where it is not asked yet."""
        if self.state['closing'] is None:
            self.logger.error(text)
            self.state['closing'] = close_text(text)
        return self._want_closing()

    # ----------------------------------------------------------- the chain

    def _read_chain(self, now):
        """The order's status, orderTerminatedAt and sessionOf at the newest
        header, every READ_SECONDS, and the pricing's params once, with them
        the own window of a reserved order (order_windows.Windows.read_own)
        and the look at a missed window it succeeds
        (missed_window.MissedWindow.look); the end of the wait for
        transaction.call set anew from them where the order's end is known.
        CLOSED or CANCELED ends the run: the order's sends are taken out of
        the queue or off their nonces (take_off_nonces: the PoX takes none of
        them of an order that has ended), and the run ends once its result's
        and its closing's are settled and, where neither was read mined, the
        result the chain holds is read (_read_own_result)."""
        if self.read_at is not None and now - self.read_at < READ_SECONDS:
            return
        try:
            head = self.chain.head()
            status = int(self.chain.view('_getOrder', head.number).status)
            self.terminated_at = int(self.chain.view('orderTerminatedAt', head.number))
            self.session = self.chain.view('sessionOf', head.number)
            if self.pricing is None:
                self.pricing = self.chain.pricing_params()
        except ReadEnd as e:
            self._say('chain', f"Order {self.order_id}: the order was not read ({e}); next tick")
            return
        self.read_at = now
        self.head_at = (now, int(head.timestamp))
        self.said.pop('chain', None)
        self.status = status
        self.saw(head)
        if self.windows is not None:
            self.windows.read_own(head)
        if self.missed is not None:
            self.missed.look(head)
        if self.order_end is not None:
            deadline = result_deadline(self.order_end, self.terminated_at, self.pricing.epochSeconds)
            self.wait_end = now + deadline - WAIT_BEFORE_DEADLINE_SECONDS - int(head.timestamp)
        if status not in (CLOSED, CANCELED):
            return
        marked = take_off_nonces(self.sender, order_keys(self.order_id, self.state))
        if marked:
            self._say('ended sends', f"Order {self.order_id}: the order is {STATUS_NAMES[status]} on the chain with "
                                     f"{', '.join(marked)} out at the order's gas price cap: each is taken off its "
                                     f"nonce once the base fee stands above that price")
        if any(self._state_of(key) in (sends.WAITING, sends.OUT) for key in (self.result_key, self.close_key)):
            self.read_at = None
            return
        if self.state['posted'] is None and self.state['closed'] is None:
            try:
                self._read_own_result(head)
            except ReadEnd as e:
                self._say('chain', f"Order {self.order_id}: the result the chain holds was not read ({e}); next tick")
                self.read_at = None
                return
        try:
            outcome = int(self.chain.view('settlementOutcome', head.number))
        except ReadEnd:
            outcome = None
        outcome = 'not read' if outcome is None else outcome
        if self.state['posted'] is not None:
            try:
                self.state['posted_at'] = int(self.chain.view('orderResultAt', head.number).at)
            except ReadEnd:
                self.state['posted_at'] = int(head.timestamp)
            self._ended(POSTED, f"Order {self.order_id}: its result is posted in block {self.state['posted']}; the "
                                f"order is {STATUS_NAMES[status]} on the chain (outcome {outcome})")
            return
        if self.state['closed'] is not None:
            self._ended(CLOSED_OWN, f"Order {self.order_id}: the node's closing is posted in block "
                                    f"{self.state['closed']}; the order is {STATUS_NAMES[status]} on the chain "
                                    f"(outcome {outcome})")
            return
        self._ended(CLOSED_BY_CHAIN, f"Order {self.order_id}: the order is {STATUS_NAMES[status]} on the chain "
                                     f"(outcome {outcome}); its run ends and nothing is sent")

    def _read_own_result(self, head):
        """The result the chain holds of the ended order, read at `head`,
        where no send of the run was read mined: in the block the PoX
        records it in (orderResultAt), the run's stored result (`posted`) or
        the node's own closing (`closed`), whichever text's keccak256 the
        PoX keeps as the result's digest (orderResultDigest). Nothing is
        read where the run holds neither text, and neither is noted where
        the chain holds no result or another's. Raises ReadEnd where a read
        gives no answer."""
        result = self.state['result']
        texts = {'posted': None if result is None else result['stored'], 'closed': self.state['closing']}
        if not any(texts.values()):
            return
        found = self.chain.view('orderResultAt', head.number)
        if not int(found.at):
            return
        digest = bytes(self.chain.view('orderResultDigest', head.number))
        for name, text in texts.items():
            if text is not None and keccak(text=text) == digest:
                self.state[name] = int(found.blockNumber)
                self.logger.info(f"Order {self.order_id}: its {'result' if name == 'posted' else 'closing'} is on the "
                                 f"chain, mined in block {found.blockNumber}")
                return

    # ----------------------------------------------------------- the store

    def _look_store(self):
        """transaction.call, kept once read by its grammar and its order (one
        outside them closes the order), and, while none was read, the start
        object, kept once read by its grammar."""
        try:
            found, data = self.store(CALL_OBJECT, CALL_BOUND)
            if found:
                call, why = call_object(bytes(data), self.order_id)
                if why is not None:
                    self.close(f"Order {self.order_id}: Task execution failed, its {CALL_OBJECT} "
                               f"{'names another order' if why == 'order' else 'is outside its grammar'}")
                    return
                self.state['call'] = {'cover': [call.outputs, call.inputs, '0x' + call.outputHead.hex(),
                                                '0x' + call.inputHead.hex()],
                                      'kind': call.kind, 'digest': '0x' + call.digest.hex()}
                self.logger.info(f"Order {self.order_id}: the enclave wrote its {CALL_OBJECT}")
            if self.state['start'] is not None:
                return
            found, data = self.store(START_OBJECT, START_BOUND)
        except Exception as e:
            self._say('store', f"Order {self.order_id}: the order's bucket was not read ({e}); next tick")
            return
        self.said.pop('store', None)
        if not found:
            return
        wallet, attestation, why = start_object(bytes(data), self.order_id)
        if why is not None:
            self._say('start object', f"Order {self.order_id}: its {START_OBJECT} is outside the start's "
                                      f"{why}; it is not sent")
            return
        self.state['start'] = {'wallet': wallet, 'attestation': attestation}
        self.logger.info(f"Order {self.order_id}: its start object names the task wallet {wallet}")

    def _take_objects(self):
        """Once transaction.call is read and until the stored result is
        taken: transaction.txt within TRANSACTION_BOUND by the strict reading
        (one it refuses closes the order) and, where the call names a
        pointer, result.txt into result_path within file_max_bytes, whose
        bytes give the pointer's CID; an object not there, not read or whose
        bytes give another CID is read again at the next tick until the wait
        ends (`missing` the reason). The stored result (stored_result) above
        STORED_MAX_BYTES closes the order; one within it is kept in the
        state, and posted from the same tick on (_post)."""
        call = self.state['call']
        try:
            found, data = self.store(TRANSACTION_OBJECT, TRANSACTION_BOUND)
        except Exception as e:
            return self._missing(f"its {TRANSACTION_OBJECT} was not read", e)
        if not found:
            return self._missing(f"its {TRANSACTION_OBJECT} was not taken ({data})")
        transaction, rule = self.chain.transaction(bytes(data))
        if transaction is None:
            self.close(f"Order {self.order_id}: Task execution failed, its {TRANSACTION_OBJECT} "
                       f"{RESULT_TRANSACTION_REFUSALS[rule]}")
            return
        cid = None
        if call['kind']:
            cid = pointer_cid(call['kind'], bytes.fromhex(call['digest'][2:]))
            try:
                why = take_result_file(self.store, self.result_path, cid, self.file_max_bytes)
            except Exception as e:
                return self._missing(f"its {RESULT_OBJECT} was not read", e)
            if why is not None:
                return self._missing(why)
            self.result_read = True
        stored = stored_result(transaction.text, cid)
        if len(stored.encode()) > STORED_MAX_BYTES:
            self.close(f"Order {self.order_id}: Task execution failed, its stored result holds "
                       f"{len(stored.encode())} bytes, more than the {STORED_MAX_BYTES} the PoX takes")
            return
        code = TASK_CODE.match(transaction.result)
        self.state['result'] = {'stored': stored, 'cid': cid, 'code': None if code is None else int(code.group(1))}
        self.said.pop('objects', None)
        self.logger.info(f"Order {self.order_id}: the enclave finished the execution; its result is taken (task code "
                         f"{self.state['result']['code']}, {len(stored.encode())} bytes stored"
                         f"{f', result.txt {cid}' if cid else ''})")

    def _read_result_again(self, cid):
        """The result.txt of a stored result the run's file names, whose
        process took it before this one, in result_path or read again from
        the order's bucket (result_file_again), its line said once; where
        neither holds it the result is posted all the same. A store that
        gives no answer is asked again at the next tick while the result is
        not posted, and after that from the members' window of the file
        (EtnyPoXNode.__window_result)."""
        try:
            said = result_file_again(self.order_id, self.store, self.result_path, cid, self.file_max_bytes)
        except Exception as e:
            self._say('result file', f"Order {self.order_id}: its {RESULT_OBJECT} was not read again ({e}); next tick")
            return
        self.result_read = True
        if said is not None:
            self.logger.log(*said)

    def _missing(self, why, detail=None):
        """`why` an object of the result is read again for, said once while
        it stands, with `detail` where given, and named at the end of the
        wait."""
        self.missing = why
        self._say('objects', f"Order {self.order_id}: {why}{f' ({detail})' if detail else ''}; it is read again "
                             f"until the end of the wait")

    # ----------------------------------------------------------- the sends

    def _order_facts(self):
        """The order's facts (OrderChain.facts) and the pricing's params, read
        once; None where a read gives no answer."""
        if self.facts is None:
            try:
                head = self.chain.head()
                if self.pricing is None:
                    self.pricing = self.chain.pricing_params()
                self.facts = self.chain.facts(head.number) + (self.pricing,)
            except ReadEnd as e:
                self._say('facts', f"Order {self.order_id}: its terms were not read ({e}); next tick")
                return None
        return self.facts

    def _in_window(self):
        """Whether the newest head the run read is inside the order's own
        hand-over window (order_windows.Windows.inside: from its fromBlock to
        its toBlock)."""
        return self.windows is not None and self.newest is not None and self.windows.inside(self.newest.number)

    def _held(self, cap, pricing, now, until):
        """Whether the order's gas wait holds its sends at `now`
        (gas_ledger.gas_wait_active), none from `until` on (the chain's time;
        None: no end) and none inside the order's own hand-over window
        (_in_window); True where the base fee is not read."""
        try:
            base_fee = self.chain.base_fee()
        except ReadEnd as e:
            self._say('gas wait', f"Order {self.order_id}: the gas wait was not read ({e}); next tick")
            return True
        held = gas_wait_active(base_fee, pricing, cap, now, until, in_window=self._in_window())
        if held:
            self._say('gas wait', f"Order {self.order_id}: its sends wait: the base fee and the priority fee pass "
                                  f"its gas price cap of {cap} wei")
        return held

    def saw(self, head):
        """The header `head` a read of the run or of its rows' service was
        made at: the newest kept (`newest`), and the own window of a
        reserved order kept once a head reached its fromBlock
        (order_windows.Windows.saw)."""
        if self.newest is None or int(head.number) >= int(self.newest.number):
            self.newest = head
        if self.windows is not None:
            self.windows.saw(head.number)

    def _chain_time(self, now):
        """The chain's time at the run's clock `now`, carried on from the
        newest header read; time.time() before the first read."""
        if self.head_at is None:
            return time.time()
        return self.head_at[1] + (now - self.head_at[0])

    def _gas_wait_until(self, order_end, session):
        """The end of the gas wait of the rows and of the result of the order
        that ends at `order_end` (_wait_end); 0 once it was taken
        (_price_past_the_wait): a later header may set the chain's time
        (_chain_time) back before it."""
        return 0 if self.past_the_wait else _wait_end(order_end, session, self.terminated_at)

    def _want(self, key, call, kind, test, gas_end=None, records=(), after=None):
        """Asks the queue for the send `key` of `kind`, its gas limit the
        newest gas table's figure for a plain task or a session request
        (sends.Table; a row's by its `records`) and its fees the order's
        (OrderChain.fees, the network's price inside the order's own
        window), where no gas wait holds it: a wait that ends (`gas_end` the
        order's end, _gas_wait_until; None: it has none) holds nothing from
        then on, and the send takes the network's price. It is asked once the
        run's file names it (_keep: its key,
        a row its position, which the service of the rows names), behind
        the send `after` of the order it follows (sends.Sends.want); its
        Status, None where it waits or is not asked (_may_ask). A send the
        queue holds that this run did not ask itself (one a process started
        again took up from the queue's file) is asked once all the same,
        which gives it its call and its test and sends nothing again. None
        is asked of an order the chain was read to hold CLOSED or
        CANCELED."""
        if self.status in (CLOSED, CANCELED):
            return None
        facts = self._order_facts()
        if facts is None:
            return None
        cap, session, table, pricing = facts
        status = self.sender.status(key)
        held = status is not None and status.state in sends.HELD
        if held and key in self.asked:
            return status
        if not held and not self._may_ask(key, kind, status):
            return None
        if gas_end is not None:
            gas_end = self._gas_wait_until(gas_end, session)
        now = self._chain_time(self.clock())
        if not held and self._held(cap, pricing, now, gas_end):
            return None
        if not self._keep(None if kind == 'row' else key):
            return None
        self.asked.add(key)
        self.counted.discard(key)
        params = self.params(time.time())
        fees = None if gas_end is not None and now >= gas_end else self.chain.fees(cap, int(pricing.priorityFeeWei),
                                                                                   self._in_window())
        return self.sender.want(key, call, kind, test, fees=fees,
                                gas=sends.Table(sends.table_figure(table, kind, session=session, records=records)),
                                percent=int(params.fullBlockPercent) if params is not None else 0, after=after)

    def _may_ask(self, key, kind, status):
        """Whether the send `key` of `kind`, whose Status in the queue is
        `status`, is asked: an end of it this run asked, refused or
        reverted, is counted once in the state's ends, and one CANCELLED
        (_leave_nonces) once in its cancels; a key whose sends
        ended so sends.SENDS_OF_ONE_MAX times is asked no more (said once),
        nor a row once the order's rows stop (rows_stop)."""
        ends = self.state[ENDS_MEMBER]
        if (status is not None and status.state in (sends.REFUSED, sends.REVERTED) and key in self.asked
                and key not in self.counted):
            self.counted.add(key)
            ends[key] = ends.get(key, 0) + 1
        if status is not None and status.state == sends.CANCELLED and key not in self.counted:
            self.counted.add(key)
            cancels = self.state.setdefault(CANCELS_MEMBER, {})
            cancels[key] = min(cancels.get(key, 0) + 1, sends.SENDS_OF_ONE_MAX)
        if ends.get(key, 0) >= sends.SENDS_OF_ONE_MAX:
            self._say(f"ended {key}", f"Order {self.order_id}: its send {key} ended refused or reverted "
                                      f"{sends.SENDS_OF_ONE_MAX} times; it is not sent again")
            return False
        return kind != 'row' or self.rows_stop() is None

    def rows_landed(self, outputs):
        """The chain holds the order's rows below position `outputs`: what the
        state's cancels count of their sends leaves it, so that it holds the
        rows that wait alone."""
        cancels = self.state.get(CANCELS_MEMBER)
        if cancels is None:
            return
        prefix = order_rows.ROW_KEY.format(order=self.order_id, position='')
        for key in [key for key in cancels if key.startswith(prefix) and key[len(prefix):].isdecimal()
                    and int(key[len(prefix):]) < outputs]:
            del cancels[key]
        if not cancels:
            del self.state[CANCELS_MEMBER]

    def _leave_nonces(self):
        """Each send of the order that is out at its capped fields while the
        gas wait holds its kind (a row and the result until
        _gas_wait_until, the start and the closing with no end) taken off its nonce
        (sends.Sender.cancel, `behind`: its own bytes may be mined until the
        base fee stands above them), so that the wallet's later sends do not
        wait behind it, and one waiting taken out of the queue
        (sends.Sender.drop); the run asks it again once the wait is over. A
        key whose sends ended CANCELLED sends.SENDS_OF_ONE_MAX times in the
        order is left out at its cap. Said once a key while it stands. A
        base fee not read takes none off."""
        keys = [self.start_key, self.result_key, self.close_key] + (self.rows.keys() if self.rows is not None else [])
        out = [key for key in keys if self._state_of(key) in (sends.WAITING, sends.OUT)]
        facts = self._order_facts() if out and self.status not in (CLOSED, CANCELED) else None
        if facts is None or self._in_window():
            return
        cap, session, _, pricing = facts
        if self.chain.fees(cap, int(pricing.priorityFeeWei)) is None:
            return
        try:
            base_fee = self.chain.base_fee()
        except ReadEnd as e:
            self._say('gas wait', f"Order {self.order_id}: the gas wait was not read ({e}); next tick")
            return
        now, cancels = self._chain_time(self.clock()), self.state.get(CANCELS_MEMBER, {})
        for key in out:
            ends = key not in (self.start_key, self.close_key) and self.order_end is not None
            until = self._gas_wait_until(self.order_end, session) if ends else None
            if not gas_wait_active(base_fee, pricing, cap, now, until):
                continue
            if self._state_of(key) == sends.WAITING and self.sender.drop(key):
                continue
            if cancels.get(key, 0) < sends.SENDS_OF_ONE_MAX and self.sender.cancel(key, behind=True):
                self._say(f"nonce {key}", f"Order {self.order_id}: the base fee and the priority fee pass its gas price "
                                          f"cap of {cap} wei with its send {key} out: it is taken off its nonce and "
                                          f"asked again once its sends wait no more")

    def _price_past_the_wait(self):
        """From the end of the gas wait of the order's rows and of its result
        (_wait_end), which the chain's time has reached, those of them the
        queue holds waiting or out are priced at the network's price
        (sends.Sender.reprice), once; one being taken off its nonce is asked
        again at that price once it is (_want); said once."""
        if self.past_the_wait or self.order_end is None or self.status in (CLOSED, CANCELED):
            return
        now = self._chain_time(self.clock())
        if now < _wait_end(self.order_end, True, self.terminated_at):
            return
        facts = self._order_facts()
        if facts is None or now < _wait_end(self.order_end, facts[1], self.terminated_at):
            return
        self.past_the_wait = True
        if self.chain.fees(facts[0], int(facts[3].priorityFeeWei)) is None:
            return
        keys = [self.result_key] + (self.rows.keys() if self.rows is not None else [])
        priced = [key for key in keys if self._state_of(key) in (sends.WAITING, sends.OUT)
                  and self.sender.reprice(key, None)]
        if priced:
            self.logger.info(f"Order {self.order_id}: the gas wait of its rows and of its result has ended: its sends "
                             f"{', '.join(priced)} take the network's price")

    def _price_in_window(self):
        """At the first head inside the order's own hand-over window
        (_in_window), each send of the order the queue holds waiting or out,
        its start, its rows, its result and its closing, priced from then on
        at the network's price (sends.Sender.reprice), one out signed again
        at that price at the queue's next pass where it is above its own,
        with no wait for full blocks; said once."""
        if self.window_priced or not self._in_window():
            return
        self.window_priced = True
        keys = [self.start_key, self.result_key, self.close_key] + (self.rows.keys() if self.rows is not None else [])
        priced = [key for key in keys if self.sender.reprice(key, None)]
        if priced:
            self.logger.info(f"Order {self.order_id}: block {self.newest.number} is inside its own hand-over window: "
                             f"its sends {', '.join(priced)} take the network's price")

    def rows_held(self):
        """(position, why) from which no output row of the order not signed
        yet is sent, on an order whose own hand-over window is kept
        (order_windows.Windows.kept); None on any other order, and before:
        once transaction.call is read, the rows from its count of outputs on
        (the PoX takes a result only where its cover is the session's), the
        rows below it sent before the result; before the call, from the
        first head above the window's toBlock, every row."""
        windows = self.windows
        if windows is None or not windows.kept:
            return None
        if self.state['call'] is not None:
            outputs = self.call_cover[0]
            return outputs, (f"its {CALL_OBJECT} covers {outputs} output rows: no row from position {outputs} on is "
                             f"sent, its frame staying in the bucket")
        if self.newest is not None and windows.passed(self.newest.number):
            return 0, (f"its own hand-over window passed its toBlock {windows.own.toBlock} with no {CALL_OBJECT} "
                       f"read: no output row not signed yet is signed until it is read")
        return None

    def rows_stop(self):
        """Why no further output row of the order is sent, None while they
        are: its sends ended refused or reverted sends.ORDER_ENDS_MAX times
        in all, or one row's sends.SENDS_OF_ONE_MAX times, which no row
        behind it can land past."""
        ends = self.state[ENDS_MEMBER]
        if sum(ends.values()) >= sends.ORDER_ENDS_MAX:
            return f"its sends ended refused or reverted {sends.ORDER_ENDS_MAX} times"
        prefix = order_rows.ROW_KEY.format(order=self.order_id, position='')
        for key, count in ends.items():
            if key.startswith(prefix) and count >= sends.SENDS_OF_ONE_MAX:
                return f"its output row {key[len(prefix):]} ended refused or reverted {count} times"
        return None

    def _want_start(self):
        """The start sent while the chain records none: a send that ended
        (refused at its estimate among them) is asked again at the next tick
        while no start is recorded, at most sends.SENDS_OF_ONE_MAX sends where
        each before ended refused or reverted (_may_ask); a start of another
        task wallet stops it."""
        start = self.state['start']
        wallet = start['wallet']
        session = self.session
        if session is not None and int(session.startedAt):
            if str(session.taskWallet).lower() != wallet:
                self._say('start', f"Order {self.order_id}: a start of another task wallet "
                                   f"({session.taskWallet}) is recorded; its own is not sent")
            return
        status = self.sender.status(self.start_key)
        if start.get('block') is not None or (status is not None and status.state == sends.MINED):
            return
        if status is not None and status.state == sends.REFUSED and self._terminated_unstarted():
            self.close(f"Order {self.order_id}: Task execution failed, its start was refused ({status.reason}): the "
                       f"order was terminated before its start landed")
            return
        if status is not None and status.state in sends.ENDS:
            self._say('start send', f"Order {self.order_id}: its start ended {status.state}"
                                    f"{f' ({status.reason})' if status.reason else ''}; it is sent again")

        def recorded(block):
            try:
                found = self.chain.view('sessionOf', block)
            except ReadEnd:
                return None
            return str(found.taskWallet).lower() == wallet and int(found.startedAt) != 0
        self._want(self.start_key, self.chain.start_call(wallet, start['attestation']), 'start', recorded)

    def _start_recorded(self):
        """Whether a start is recorded: sessionOf as last read holds one, of
        any task wallet, or the run's own start was mined."""
        if self.session is not None and int(self.session.startedAt):
            return True
        return self.state['start'] is not None and self.state['start'].get('block') is not None

    def _post(self, now):
        """The enclave's result posted: result.txt of a result an earlier
        process took read again where it does not stand
        (_read_result_again); its pin asked first and
        waited for at most order_rows.PIN_WAIT_SECONDS (the pin asked again while the
        run lasts where it is not recorded); a start not recorded sent first,
        where the start object is read; the rows below the call's count of
        outputs waited for while the service of the rows says so
        (order_rows.Service.holds_result) until the wait for transaction.call
        is over (wait_over), from which on those that are read are asked with
        no wait for their pins (order_rows.Service.last_pass) and the result
        goes whatever rows wait; then _addResultToOrderV2(orderId,
        stored, the call's cover) asked under result_key behind the last row
        the cover counts (the start for none), the gas wait ending at the
        order's end, asked again at the next tick where it ended, at most
        sends.SENDS_OF_ONE_MAX sends where each before ended refused or
        reverted (_may_ask), until the PoX holds a result (orderResultAt). A
        refusal at its estimate or a revert ends nothing until sessionOf,
        read as _refuted reads it, contradicts the call; the node then
        closes the order."""
        result = self.state['result']
        if self.state['posted'] is not None:
            return
        if result['cid'] is not None and self.pins is not None:
            if not self.result_read:
                self._read_result_again(result['cid'])
            pinned = self.result_pin.ask(self.pins, now)
            if self.pin_from is None:
                self.pin_from = now
            if not self.pin_waited and not pinned and now - self.pin_from < order_rows.PIN_WAIT_SECONDS:
                return
        self.pin_waited = True
        if not self._start_recorded():
            if self.state['start'] is not None:
                self._want_start()
            else:
                self.close(f"Order {self.order_id}: Task execution failed, its {CALL_OBJECT} is read with no "
                           f"{START_OBJECT} of the grammar and no start recorded")
            return
        status = self.sender.status(self.result_key)
        if status is not None and status.state in sends.HELD and self.result_key in self.asked:
            return
        if self.rows is not None and self.rows.holds_result(self.call_cover[0]):
            if not self.wait_over(now):
                self._say('result send', f"Order {self.order_id}: its result waits for its output rows below position "
                                         f"{self.call_cover[0]} to be sent")
                return
            self._say('last pass', f"Order {self.order_id}: the end of the wait for its {CALL_OBJECT} is reached with "
                                   f"output rows below position {self.call_cover[0]} not on the chain: the rows that "
                                   f"are read are sent, then its result, whatever rows wait")
            self.rows.last_pass(now)
        if status is not None and status.state in (sends.REFUSED, sends.REVERTED):
            refuted = self._refuted()
            if refuted is not None:
                self.close(f"Order {self.order_id}: Task execution failed, its result was {status.state}"
                           f"{f' ({status.reason})' if status.reason else ''} and {refuted}")
                return
            self._say('result send', f"Order {self.order_id}: its result was {status.state}"
                                     f"{f' ({status.reason})' if status.reason else ''}; it is sent again, "
                                     f"{sends.SENDS_OF_ONE_MAX} sends in all at most, until sessionOf, read "
                                     f"{RPC_REPLICA_LAG_BLOCKS} blocks past the order's last receipt, contradicts its "
                                     f"call")
        elif status is not None and status.state not in sends.HELD:
            self._say('result send', f"Order {self.order_id}: its result ended {status.state}; it is sent again")

        def posted(block):
            try:
                return int(self.chain.view('orderResultAt', block).at) != 0
            except ReadEnd:
                return None
        outputs = self.call_cover[0]
        after = order_rows.ROW_KEY.format(order=self.order_id, position=outputs - 1) if outputs else self.start_key
        self._want(self.result_key, self.chain.result_call(result['stored'], self.call_cover), 'result', posted,
                   gas_end=self.order_end, after=after)

    def _refuted(self):
        """What contradicts the call, read at the newest header once it is
        at least RPC_REPLICA_LAG_BLOCKS past the last receipt of the order's
        own sends (or the session's start block): a start of another task
        wallet recorded, or a session whose cover is not the call's with no
        send of the order still out (its start waiting or out, a row's out,
        or waiting where the call's cover counts it:
        order_rows.Service.out); None where nothing does or the read is not
        made yet. Asked only once no row of the cover holds the result,
        one whose frame is not read among them, or the run's wait is over
        (_post)."""
        last = max(int(self.state['receipt'] or 0), int(getattr(self.session, 'startBlock', 0) or 0))
        try:
            head = self.chain.head()
            if int(head.number) < last + RPC_REPLICA_LAG_BLOCKS:
                return None
            session = self.chain.view('sessionOf', head.number)
        except ReadEnd as e:
            self._say('refusal', f"Order {self.order_id}: sessionOf was not read ({e}); next tick")
            return None
        start = self.state['start']
        if int(session.startedAt) and start is not None and str(session.taskWallet).lower() != start['wallet']:
            return f"a start of another task wallet ({session.taskWallet}) is recorded"
        out = (self._state_of(self.start_key) in (sends.WAITING, sends.OUT)
               or (self.rows is not None and self.rows.out(self.call_cover[0])))
        cover = cover_of(session)
        if not out and cover != self.call_cover:
            return (f"the session holds {cover[0]} outputs and {cover[1]} inputs to the heads 0x{cover[2].hex()} and "
                    f"0x{cover[3].hex()}, not the cover of its {CALL_OBJECT}")
        return None

    def _terminated_unstarted(self):
        """Whether the order was terminated before any start landed, read at
        the newest header once it is at least RPC_REPLICA_LAG_BLOCKS past the
        last receipt of the order's own sends: sessionOf holds no start and
        orderTerminatedAt is not 0."""
        try:
            head = self.chain.head()
            if int(head.number) < int(self.state['receipt'] or 0) + RPC_REPLICA_LAG_BLOCKS:
                return False
            session = self.chain.view('sessionOf', head.number)
            terminated = int(self.chain.view('orderTerminatedAt', head.number))
        except ReadEnd as e:
            self._say('refusal', f"Order {self.order_id}: sessionOf was not read ({e}); next tick")
            return False
        return not int(session.startedAt) and terminated != 0

    def _note_receipts(self):
        """The highest block of a receipt of the order's own sends (mined or
        reverted) kept in the state; the block of the run's own start mined
        in its start object's state, of its result mined as `posted` and of
        its closing mined as `closed`, the chain read at the next tick once
        either is."""
        for key in (self.start_key, self.result_key, self.close_key):
            status = self.sender.status(key)
            if status is None or status.block is None or status.state not in (sends.MINED, sends.REVERTED):
                continue
            self.state['receipt'] = max(int(self.state['receipt'] or 0), int(status.block))
            if status.state != sends.MINED:
                continue
            if key == self.start_key and self.state['start'] is not None:
                self.state['start']['block'] = int(status.block)
            for name, of in (('posted', self.result_key), ('closed', self.close_key)):
                if key == of and self.state[name] is None:
                    self.state[name] = int(status.block)
                    self.read_at = None
                    self.logger.info(f"Order {self.order_id}: its {'result' if name == 'posted' else 'closing'} is "
                                     f"mined in block {status.block}")

    def _state_of(self, key):
        status = self.sender.status(key)
        return None if status is None else status.state

    # ----------------------------------------------------------- the containers

    def _look_trustedzone(self, now):
        """Every CONTAINER_SECONDS while no transaction.call is read: a
        trustedzone the CAS refused is started again for the registry's next
        member while the start window lasts and no start object is read,
        where its compose names a CAS. A trustedzone that does not run once
        the window has passed or the start object is read ends nothing: one
        line says so, and the wait for transaction.call goes on to its end.
        Nothing is looked at of the securelock."""
        if self.looked_at is not None and now - self.looked_at < CONTAINER_SECONDS:
            return
        self.looked_at = now
        try:
            trustedzone = self.containers.trustedzone()
        except Exception as e:
            self._say('containers', f"Order {self.order_id}: the trustedzone's container was not read ({e}); "
                                    f"next look")
            return
        self.said.pop('containers', None)
        if now < self.deadline and self.state['start'] is None:
            if trustedzone.refused and self.containers.names_cas:
                self.state['restarts'] += 1
                if not self._keep():
                    self.state['restarts'] -= 1
                    return
                started = self.containers.restart()
                self.logger.info(f"Order {self.order_id}: the trustedzone was refused by the CAS; it is "
                                 f"{'started again' if started else 'not started again'} for the registry's next "
                                 f"member ({self.state['restarts']})")
            return
        if trustedzone.running:
            self.said.pop('trustedzone', None)
            return
        self._say('trustedzone', f"Order {self.order_id}: its trustedzone does not run and no {CALL_OBJECT} is "
                                 f"read; the wait for it goes on to its end, {WAIT_BEFORE_DEADLINE_SECONDS} s before "
                                 f"the order's result deadline, and the node closes the order then")

    # ----------------------------------------------------------- the closing

    def _want_closing(self):
        """The node's own closing sent while the order is PROCESSING (no
        status read yet counts as PROCESSING), the cover sessionOf answers at
        the newest header; its Status, None where a read gave no answer, the
        gas wait holds it or the chain holds the order otherwise."""
        if (self.status is not None and self.status != PROCESSING) or self.state['closed'] is not None:
            return None
        status = self.sender.status(self.close_key)
        if status is not None and status.state in sends.HELD and self.close_key in self.asked:
            return status
        try:
            head = self.chain.head()
            session = self.chain.view('sessionOf', head.number)
        except ReadEnd as e:
            self._say('closing', f"Order {self.order_id}: its closing waits: sessionOf was not read ({e})")
            return None

        def closed(block):
            try:
                return int(self.chain.view('orderResultAt', block).at) != 0
            except ReadEnd:
                return None
        return self._want(self.close_key, self.chain.result_call(self.state['closing'], cover_of(session)), 'result',
                          closed)

    # ----------------------------------------------------------- inside

    def _keep(self, key=None):
        """Writes the run's file (keep) where its text (run_text) changed
        since the last write, the send `key` named among its sends first;
        whether the file holds the state. A text above RUN_FILE_MAX_BYTES,
        which no start of the agent reads (read_run), is said before it is
        written. A write that raises is said, and the step it comes before is
        not taken: it is made again at the next tick."""
        if key is not None and key not in self.state['sends']:
            self.state['sends'].append(key)
        if self.keep is None:
            return True
        text = run_text(self.state)
        if text == self.kept:
            return True
        if len(text.encode()) > RUN_FILE_MAX_BYTES:
            self._say('run file size', f"Order {self.order_id}: its run file passes {RUN_FILE_MAX_BYTES} bytes, the most "
                                       f"the agent reads of it at a start: started again, it takes the order up as "
                                       f"one that begins")
        else:
            self.said.pop('run file size', None)
        try:
            self.keep(text)
        except OSError as e:
            self._say('run file', f"Order {self.order_id}: its run file was not written ({e}); its next step waits "
                                  f"for it")
            return False
        self.kept = text
        self.said.pop('run file', None)
        return True

    def _ended(self, kind, text):
        self.state['end'] = [kind, text]

    def _say(self, topic, text):
        """`text` logged once while it is what `topic` says."""
        if self.said.get(topic) != text:
            self.said[topic] = text
            self.logger.warning(text)


def close_order(order_id, text, chain, sender, params, logger, heartbeat=None, peers=None, sleep=time.sleep,
                clock=time.monotonic):
    """The node's own closing of order `order_id` before its enclaves are
    up: a Run whose closing is `text` (Run.close, logged at ERROR), its
    closing asked of the queue `sender` while the order is PROCESSING and
    looked at every TICK_SECONDS, `heartbeat` and `peers`, the look at the
    validators' IPFS nodes, asked meanwhile as in an order's run (Run),
    until the chain holds the order CLOSED or CANCELED; the run's End,
    whose line its caller logs."""
    run = Run(order_id, None, 0, None, chain, None, None, sender, params, logger, heartbeat=heartbeat, peers=peers,
              clock=clock)
    logger.error(text)
    run.state['closing'] = close_text(text)
    end = run.tick()
    while end is None:
        sleep(TICK_SECONDS)
        end = run.tick()
    return end
