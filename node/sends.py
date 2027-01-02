"""The sends of one wallet on one chain: Sends, one queue a chain and wallet
in the process (queue_of), which every handle of the chain's networks
shares and which outlives them. Every transaction the agent sends goes
through it.

A caller asks for a send by a key of its own (want: `beat:<slot>`,
`row:<order>:<position>`), with the bound contract call, its kind and a
test that reads at a block whether the chain holds what the send carries.
It is answered at once with the send's Status and looks again at its next
tick; a key that is waiting or out is never sent twice. A caller prices a
send it asked anew (reprice: an order's send inside its own hand-over
window) and takes a waiting one out (drop: an output row no longer sent).
A send out at its network's price on an EIP-1559 network is signed again at
its nonce at a pass whose base fee and the network's priority fee stand
above the max fee of its newest bytes (Sends._follow_base_fee); every fee
field of bytes signed again so is at least a tenth above the newest bytes'.
A send with fee fields of its caller's (an order's capped send) is signed
at them alone, whatever blocks are full and whatever the base fee: the
queue moves it to another price by its caller's reprice alone. A caller
takes a send that is out off its nonce (cancel: a missed window's notice or
fail that can no longer go, an order's capped send while its gas wait holds
or once the order has ended): the queue signs a transfer of 0 from the wallet
to itself at that nonce, a tenth above the send's newest bytes at least,
and follows it alone until the nonce is taken; whichever is mined decides,
the send's own bytes its outcome, the transfer's its end CANCELLED.
The queue alone
reads the wallet's count, picks the nonce, signs, hands the bytes to the
RPC, hands them again and settles them (step, which the queue's thread
runs every PASS_SECONDS while a send is held). The sends out and mined
stand in the file node/sends_<chain id>.json, written before a send's
bytes are first handed and taken up at the process's start, before any
handle (take_up): each with its calldata, from which a send at its
network's price is signed again as any other though its caller does not ask
its key, and with the fee fields its caller gave it, which alone price such
a send until its caller asks its key."""
import json
import os
import threading
import time
from collections import OrderedDict, namedtuple

from web3 import Web3, exceptions

import matching_rules
from constants import RPC_REPLICA_LAG_BLOCKS
from utils import nonce_held, revert_reason, transaction_known, transaction_refused, write_beside

# The states of a send. WAITING: asked for, not yet signed. OUT: signed
# and handed, its outcome not known. MINED: its receipt read with status 1,
# or the wallet's count read past its nonce while its test held; it stays
# until the head is RPC_REPLICA_LAG_BLOCKS past its block. The ends:
# REVERTED, its receipt read with status 0; REFUSED, the contract refused it
# at its estimate and nothing was sent; LOST, another transaction of the
# wallet took its nonce and what it carries is not on chain; CANCELLED, the
# transfer the queue signed at its nonce to take it off it (Sends.cancel) was
# mined there in its place.
WAITING = 'waiting'
OUT = 'out'
MINED = 'mined'
REVERTED = 'reverted'
REFUSED = 'refused'
LOST = 'lost'
CANCELLED = 'cancelled'
HELD = (WAITING, OUT, MINED)
ENDS = (REVERTED, REFUSED, LOST, CANCELLED)
# How often the bytes of a send whose nonce the wallet's count has not
# passed are handed to the RPC again, and how often at most a held send is
# logged between its first line and its end, in seconds.
HAND_AGAIN_SECONDS = 30
LOG_SECONDS = 60
# The pause between two passes of the queue's thread, in seconds.
PASS_SECONDS = 2
# How long an ended send is kept for its caller's look, in seconds.
ENDED_KEEP_SECONDS = 3600
# The headers a queue keeps, the newest kept.
HEADERS_KEPT = 64
# The kinds of the sends of an order, which have a deadline and whose gas
# limit the gas table gives (Table).
DEADLINE_KINDS = ('start', 'row', 'result')
# The blocks before a send's head whose fullness sets the price a send
# with a deadline starts at (matching_rules.full_streak), and the
# full blocks after which a send still out is signed again at the same
# nonce, its price doubled: of the sends with no fee fields of their
# caller's.
STREAK_BLOCKS = 8
FULL_BLOCKS_TO_RAISE = 2
# Bytes signed again at a nonce by Sends._reprice and Sends._cancel: each
# fee field at least the newest bytes' field and its REPLACEMENT_DIVISOR-th
# part, rounded up (a tenth, a figure of the agent's own; geth's and Bor's
# pools take no bytes at a nonce they hold below that step).
REPLACEMENT_DIVISOR = 10
# The most sends out at once, and the share of the newest block's gas limit
# their gas limits take together at most: half (one alone may take more).
MAX_OUT = 8
OUT_GAS_DIVISOR = 2
# The most sends of one start, one row or one result of an order, each after
# the first asked because the one before it ended refused or reverted
# (order_run.Run._want), and of one notice or fail of a missed window, each
# after one reverted or cancelled (missed_window.MissedWindow._ask); and the
# ends refused or reverted of an order's sends in all from which no further
# row of the order is sent (order_run.Run.rows_stop).
SENDS_OF_ONE_MAX = 3
ORDER_ENDS_MAX = 8

# What a caller is answered: the send's state, its nonce and the hash of
# its newest bytes once signed (never a transfer's that cancels it), the
# block it was mined, reverted or cancelled in, its receipt
# (None where it was found mined by the wallet's count and its test), and
# the contract's reason of a refusal.
Status = namedtuple('Status', 'state nonce tx_hash block receipt reason')
# The gas limit of a start, a row or a result: the larger of the gas
# table's `figure` (table_figure) and the send's estimate, the figure alone
# where the estimate is refused behind the send it follows in its order
# (Sends._follows).
Table = namedtuple('Table', 'figure')


def table_figure(table, kind, session=False, records=()):
    """The figure of the gas table `table` (pox_client.GasTable) for a send
    of `kind`: a start gStart, a session's or a reserved order's
    gStartSession; a result gResult, a session's or a reserved order's
    gResultSession; a row gRow, with gCommitInRow for each of its
    `records` (the records of its .commits object, each with its
    expectedVersion) and gKeyFirst for each record whose expectedVersion is
    0 (agent-objects.json output.gasLimit)."""
    if kind == 'start':
        return int(table.gStartSession if session else table.gStart)
    if kind == 'result':
        return int(table.gResultSession if session else table.gResult)
    if kind == 'row':
        new_keys = sum(1 for record in records if int(record['expectedVersion']) == 0)
        return int(table.gRow) + len(records) * int(table.gCommitInRow) + new_keys * int(table.gKeyFirst)
    raise ValueError(f"the gas table gives no figure of a {kind}")


class _Send:
    """One send of the queue: what its caller gave and what the queue holds
    of it. `versions` are its signed bytes at its nonce, (raw, hash), the
    newest last; `after` the key of the send it follows in its order, None
    for none."""

    def __init__(self, key, kind, call, test, network, fees, gas_rule, urgent, percent, seq, now, after=None):
        self.key = key
        self.after = after
        self.kind = kind
        self.call = call
        self.test = test
        self.network = network
        self.fees = fees
        self.gas_rule = gas_rule
        self.urgent = bool(urgent)
        self.percent = int(percent or 0)
        self.seq = seq
        self.state = WAITING
        self.nonce = None
        self.versions = []
        self.gas = None
        self.fields = None
        self.signed_head = None
        self.passed_head = None
        self.to = getattr(call, 'address', None)
        self.block = None
        self.receipt = None
        self.reason = None
        self.note = None
        self.wanted_at = now
        self.handed_at = now
        self.logged_at = now
        self.ended_at = None
        # Whether its caller priced it anew while it is out (Sends.reprice).
        self.repriced = False
        # Its calldata, 0x and hex, once its bytes are signed (Sends._sign),
        # which the queue's file keeps: what a send taken up from the file,
        # which holds no call, is signed again from. None before, and of a
        # file that holds none.
        self.data = None
        # The _Cancel that takes it off its nonce (Sends.cancel), None for
        # none.
        self.cancel = None

    def newest(self):
        """(raw, hash) of the bytes the RPC is handed for its nonce: the
        newest of its transfers where one is signed (Sends._cancel), else of
        its own."""
        return (self.cancel.versions if self.cancelling() else self.versions)[-1]

    def cancelling(self):
        """Whether a transfer that takes it off its nonce is signed."""
        return self.cancel is not None and bool(self.cancel.versions)

    def status(self):
        return Status(self.state, self.nonce, self.versions[-1][1] if self.versions else None, self.block,
                      self.receipt, self.reason)

    def signable(self):
        """Whether its bytes can be signed again: it holds its call, or, taken
        up from the queue's file, its calldata."""
        return self.call is not None or self.data is not None

    def label(self):
        return f"send {self.key} ({self.kind})"

    def deadline(self):
        """Whether the send has a deadline: a start, a row, a result, or a
        send its caller marked urgent (a heartbeat in the last quarter of
        its slot)."""
        return self.urgent or self.kind in DEADLINE_KINDS

    def rank(self):
        """Its place among the waiting sends: an urgent one (a heartbeat in
        the last quarter of its slot) first, then the starts, rows and
        results, then a heartbeat, then the rest; each in the order it was
        asked for."""
        if self.urgent:
            return 0, self.seq
        if self.kind in DEADLINE_KINDS:
            return 1, self.seq
        return (2 if self.kind == 'beat' else 3), self.seq

    def limit(self, estimate):
        """Its gas limit at `estimate`: by its Table, by its rule (a callable
        of the estimate: the heartbeat's beat_gas_limit), else its estimate
        and a quarter."""
        if isinstance(self.gas_rule, Table):
            return max(int(self.gas_rule.figure), int(estimate))
        if callable(self.gas_rule):
            return int(self.gas_rule(int(estimate)))
        return int(estimate) + int(estimate) // 4


class _Cancel:
    """The taking of a send that is out off its nonce (Sends.cancel):
    `behind` whether it waits for a pass whose base fee and the network's
    priority fee stand above the max fee of the send's bytes; once a
    transfer is signed (Sends._cancel) its gas limit `gas`, its fee fields
    `fields` and its signed bytes `versions`, (raw, hash), the newest
    last."""

    def __init__(self, behind, gas=None, fields=None, versions=()):
        self.behind = bool(behind)
        self.gas = gas
        self.fields = fields
        self.versions = list(versions)


class Sends:
    """The queue of the wallet `address` on chain `chain_id`. The handles
    of the chain's networks attach their web3, their account and their
    network (attach); the newest attached is the one the queue reads, signs
    and sends with. `clock` is time.monotonic in the agent. Where the queue
    has its file (take_up), the sends out and mined stand in it, written
    before a send's bytes are handed (_keep_file)."""

    def __init__(self, chain_id, address, logger, clock=time.monotonic):
        self.chain_id = int(chain_id)
        self.address = address
        self.logger = logger
        self.clock = clock
        self.lock = threading.Lock()
        self.stepping = threading.Lock()
        self.sends = OrderedDict()
        self.floor = 0
        self.seq = 0
        self.w3 = None
        self.account = None
        self.network = None
        self.on_mined = None
        self.headers = OrderedDict()
        self.mined_blocks = {}
        self.thread = None
        self.path = None
        self.dirty = False
        self.file_logged_at = None

    # ------------------------------------------------------------ callers

    def attach(self, w3, account, network, on_mined=None):
        """The web3, the account and the network (config.NetworkConfig) of a
        handle of the chain; `on_mined(kind, receipt)` is called for each
        send mined with a receipt."""
        with self.lock:
            self.w3, self.account, self.network, self.on_mined = w3, account, network, on_mined

    def want(self, key, call, kind, test, network=None, fees=None, gas=None, urgent=False, percent=0, after=None):
        """The Status of the send `key`: of the one the queue holds under it
        while it is waiting, out or mined, which is never sent twice (where
        `urgent`, a waiting one becomes urgent); else a new send of the
        bound call `call`, WAITING. `test(block)` answers whether the chain
        holds at `block` what the send carries (True, False, None for not
        known). `network` is the caller's config.NetworkConfig, whose price
        the send takes, and `fees` the fee fields of an order's send
        (gas_ledger.capped_fee_fields), which take the place of that price.
        `gas` sets its gas limit (_Send.limit): a Table, a callable of the
        estimate, or None. `urgent` marks a heartbeat in the last quarter of
        its slot; `percent` is fullBlockPercent of the parameter set in
        force (0: no block counts as full). `after` is the key of the send
        of the same order this one follows in the order's sequence (a row
        the row before it or the start, the result the last row), None for
        none: a send with a Table whose estimate is refused goes at the
        table's figure behind that send alone (_follows). A send taken up
        from the queue's file takes the call, the test, the fee fields and
        the rest of its first want that hands a call; one being taken off
        its nonce (cancel) takes nothing."""
        now = self.clock()
        with self.lock:
            self._forget_ended(now)
            send = self.sends.get(key)
            if send is not None and send.state in HELD:
                if urgent:
                    send.urgent = True
                if send.call is None and call is not None and send.cancel is None:
                    send.call, send.test, send.network, send.fees = call, test, network, fees
                    send.gas_rule, send.percent, send.after = gas, int(percent or 0), after
                    self.dirty = True
                return send.status()
            self.seq += 1
            send = _Send(key, kind, call, test, network, fees, gas, urgent, percent, self.seq, now, after)
            self.sends.pop(key, None)
            self.sends[key] = send
            return send.status()

    def status(self, key):
        """The Status of the send `key`, None where the queue holds none."""
        with self.lock:
            send = self.sends.get(key)
            return None if send is None else send.status()

    def holds(self, prefix):
        """Whether the queue holds a send whose key begins with `prefix`:
        waiting, out, or mined up to RPC_REPLICA_LAG_BLOCKS below the head."""
        with self.lock:
            return any(key.startswith(prefix) and send.state in HELD for key, send in self.sends.items())

    def reprice(self, key, fees):
        """The send `key`, waiting or out, priced by `fees` from now on (an
        order's fee fields, None for its network's price): a waiting one is
        signed at that price; one out is signed again at its nonce at the
        next pass where that price is above its own, with no wait for full
        blocks (_reprice). With None it holds no fee fields of its caller's
        from then on, and _follow_base_fee takes it at each pass while it is
        out. Whether the queue holds it waiting or out and priced it: one
        being taken off its nonce (cancel) is left as it is."""
        with self.lock:
            send = self.sends.get(key)
            if send is None or send.state not in (WAITING, OUT) or send.cancel is not None:
                return False
            send.fees = fees
            send.repriced = send.state == OUT
            self.dirty = True
            return True

    def drop(self, key):
        """Takes the send `key` out of the queue where it is waiting, nothing
        of it signed, once the pass that runs is over; whether it was. Its
        caller may ask for it again."""
        with self.stepping:
            with self.lock:
                send = self.sends.get(key)
                if send is None or send.state != WAITING:
                    return False
                del self.sends[key]
                return True

    def cancel(self, key, behind=False):
        """The send `key`, where it is out, taken off its nonce: from its
        next pass on the queue signs a transfer of 0 from the wallet to
        itself at that nonce (_cancel) and follows it alone, whatever fee
        fields the send holds, until the nonce is taken. The send ends
        CANCELLED where the transfer is mined, and its key may be asked
        again; where its own bytes are, it is settled as any send. With
        `behind` the transfer waits for a pass whose base fee and the
        network's priority fee stand above the max fee of the send's bytes,
        which may be mined until then, and a send with no fee fields of its
        caller's is left to the queue's price (_follow_base_fee). One being
        taken off its nonce already is left, but that `behind` false ends
        such a wait. Whether the send is being taken off its nonce."""
        with self.lock:
            send = self.sends.get(key)
            if send is None or send.state != OUT:
                return False
            if send.cancel is None:
                if behind and send.fees is None:
                    return False
                send.cancel = _Cancel(behind)
                self.dirty = True
            elif send.cancel.behind and not behind:
                send.cancel.behind = False
                self.dirty = True
            return True

    def last_mined(self, to):
        """The last block in which a send of the wallet to the contract at
        `to` was mined, None for none in the process: a read of what the
        node's own sends changed is made at or past it
        (pox_client.PoxClient.at_or_past), where an RPC behind it answers
        NotYet, never the figure before the send."""
        with self.lock:
            return self.mined_blocks.get(str(to).lower())

    def start(self):
        """Starts the queue's thread, which runs step every PASS_SECONDS."""
        if self.thread is not None:
            return
        self.thread = threading.Thread(target=self._run, name=f"sends-{self.chain_id}", daemon=True)
        self.thread.start()

    # --------------------------------------------------------------- a pass

    def step(self):
        """One pass: nothing while no send is held or no handle is attached.
        Else the head and the wallet's count at it are read; each send out
        or mined is settled (_settle); each send still out is taken off its
        nonce where its caller cancelled it (_cancel), else signed again
        where its caller priced it anew (_reprice), else where it is due a
        raise (_raise), else where the base fee rose above it
        (_follow_base_fee); and the waiting sends are handed
        (_hand_waiting). A read that fails decides nothing; it is named in
        the sends' next minute lines."""
        with self.stepping:
            with self.lock:
                held = [send for send in self.sends.values() if send.state in HELD]
            if not held or self.w3 is None:
                return
            try:
                head = int(self._ask(lambda: self.w3.eth.block_number))
            except Exception as e:
                self._note(held, f"the head was not read ({e})")
                self._log_held(held)
                return
            try:
                count = int(self._ask(lambda: self.w3.eth.get_transaction_count(self.address, head)))
            except Exception as e:
                count = None
                self._note(held, f"the wallet's count was not read ({e})")
            for send in held:
                if send.state in (OUT, MINED):
                    self._settle(send, head, count)
            for send in held:
                if send.state == OUT and send.cancel is not None:
                    self._cancel(send, head)
                elif send.state == OUT and send.repriced:
                    self._reprice(send, head)
                elif send.state == OUT and not self._raise(send, head):
                    self._follow_base_fee(send, head)
            if count is not None:
                self._hand_waiting(head, count)
            self._keep_file()
            self._log_held(held)

    def _settle(self, send, head, count):
        """Settles a send out or mined at `head`, where the wallet's count is
        `count` (None: not read). A mined send leaves once the head is
        RPC_REPLICA_LAG_BLOCKS past its block; until then its receipt is
        read again, and one whose receipt is gone is OUT again and handed at
        once. A send out: the receipt of any of its bytes decides first,
        status 1 MINED, else REVERTED. Without one, a count not above its
        nonce keeps it out, its newest bytes handed again every
        HAND_AGAIN_SECONDS; a count above its nonce gives what its test
        answers at `head`: True MINED, False LOST, None kept. A send taken
        up from the file and asked for by no caller has no test: it is LOST
        once the head is RPC_REPLICA_LAG_BLOCKS past the first block at
        which its nonce was read passed with no receipt of its bytes. A send
        a transfer is signed for (_cancel) is settled by receipts alone, its
        own bytes' first, then the transfer's, CANCELLED, and with neither
        LOST the same blocks later: its test tells a transaction of its own
        from the transfer's no more. A read that raises decides nothing."""
        try:
            if send.state == MINED:
                if head >= send.block + RPC_REPLICA_LAG_BLOCKS:
                    with self.lock:
                        if self.sends.get(send.key) is send:
                            del self.sends[send.key]
                            self.dirty = True
                    return
                if send.receipt is None:
                    return
                if self._receipt(send.receipt['transactionHash']) is None:
                    self.logger.warning(f"{send.label()}: the receipt of transaction "
                                        f"{_hex(send.receipt['transactionHash'])} (nonce {send.nonce}) is gone before "
                                        f"block {send.block + RPC_REPLICA_LAG_BLOCKS}; handed again")
                    send.state, send.block, send.receipt = OUT, None, None
                    self.dirty = True
                    self._hand(send)
                return
            for _, tx_hash in reversed(send.versions):
                receipt = self._receipt(tx_hash)
                if receipt is not None:
                    if int(receipt['status']) == 1:
                        self._mined(send, int(receipt['blockNumber']), receipt)
                    else:
                        send.receipt, send.block = receipt, int(receipt['blockNumber'])
                        self._end(send, REVERTED, f"reverted in block {send.block}, transaction {tx_hash}")
                    return
            for _, tx_hash in reversed(send.cancel.versions if send.cancel is not None else []):
                receipt = self._receipt(tx_hash)
                if receipt is not None:
                    send.block = int(receipt['blockNumber'])
                    self._end(send, CANCELLED, f"cancelled in block {send.block}: transaction {tx_hash}, a transfer "
                                               f"of 0 from the wallet to itself, took its nonce {send.nonce}")
                    return
            if count is None:
                return
            if count <= send.nonce:
                if self.clock() - send.handed_at >= HAND_AGAIN_SECONDS:
                    self._hand(send)
                return
            if send.test is None or send.cancelling():
                if send.passed_head is None:
                    send.passed_head = head
                elif head >= send.passed_head + RPC_REPLICA_LAG_BLOCKS:
                    self._end(send, LOST, f"the wallet's count passed its nonce {send.nonce} by block "
                                          f"{send.passed_head} and no receipt of its bytes is read")
                return
            holds = send.test(head)
            if holds is True:
                self._mined(send, head, None)
            elif holds is False:
                self._end(send, LOST, f"the wallet's count passed its nonce {send.nonce} at block {head} and what "
                                      f"it carries is not on chain")
        except Exception as e:
            send.note = f"a read failed ({e})"

    def _hand_waiting(self, head, count):
        """Hands the waiting sends in their order (_Send.rank) while fewer
        than MAX_OUT are out and their gas limits with those out stay within
        the newest block's gas limit over OUT_GAS_DIVISOR (a send alone
        takes any); the first that does not fit ends the pass's hands. Each
        is priced (_price; one whose price stands above the ceiling waits; a
        send with a deadline and no fee fields of its caller's starts at
        matching_rules.full_block_price over the full blocks up to `head`)
        and estimated. A refusal of a send with
        a Table is its end, REFUSED, but where the send it follows in its
        order stands in the queue before it (_follows): then it goes at the
        table's figure. A refusal of any other send is its end where no send
        is out, and it waits where one is. An estimate that gives no answer
        ends the pass's hands. Its gas limit is
        _Send.limit's, its nonce the higher of the wallet's count and the
        last one signed plus one."""
        with self.lock:
            waiting = sorted((s for s in self.sends.values() if s.state == WAITING), key=_Send.rank)
        for send in waiting:
            with self.lock:
                out = [s for s in self.sends.values() if s.state == OUT]
            if len(out) >= MAX_OUT:
                send.note = f"{len(out)} sends are out"
                return
            try:
                fields = self._price(send, head)
                if fields is not None and send.fees is None and send.deadline():
                    streak = self._streak(head, send.percent)
                    fields = _fields_at(fields, lambda price: matching_rules.full_block_price(
                        price, streak, self._ceiling(send)))
            except Exception as e:
                send.note = f"the header of block {head} was not read ({e})"
                return
            if fields is None:
                continue
            try:
                send.gas = send.limit(self._ask(lambda: send.call.estimate_gas({'from': self.address})))
            except exceptions.ContractLogicError as e:
                table = isinstance(send.gas_rule, Table)
                if table and self._follows(send):
                    send.gas = int(send.gas_rule.figure)
                elif table or not self._out():
                    send.reason = revert_reason(e)
                    self._end(send, REFUSED, f"refused at its estimate ({send.reason}); nothing is sent")
                    continue
                else:
                    send.note = f"its estimate is refused behind a send still out ({revert_reason(e)})"
                    continue
            except Exception as e:
                send.note = f"its estimate was not read ({e})"
                return
            if out:
                try:
                    bound = self.header(head)[1] // OUT_GAS_DIVISOR
                except Exception as e:
                    send.note = f"the header of block {head} was not read ({e})"
                    return
                if sum(s.gas for s in out) + send.gas > bound:
                    send.note = (f"its gas limit {send.gas} with the {len(out)} sends out passes {bound}, half the "
                                 f"gas limit of block {head}")
                    return
            nonce = max(int(count), self.floor)
            try:
                raw, tx_hash = self._sign(send, nonce, fields)
            except Exception as e:
                send.note = f"it was not signed ({e})"
                return
            send.nonce, send.fields, send.signed_head = nonce, fields, head
            send.versions.append((raw, tx_hash))
            send.state = OUT
            self.floor = nonce + 1
            self.dirty = True
            send.logged_at = self.clock()
            self.logger.info(f"{send.label()}: transaction {tx_hash}, nonce {nonce}, gas {send.gas}, "
                             f"{_price_text(fields)}")
            self._hand(send)

    def _raise(self, send, head):
        """Signs `send` anew at its nonce, its price doubled up to its
        network's ceiling, once FULL_BLOCKS_TO_RAISE blocks after the one it
        was last signed at were full (at its percent), counted among the
        newest HEADERS_KEPT blocks, and hands the new
        bytes; its older bytes stay its own, and whichever is mined ends it.
        Nothing where the price is at the ceiling or the ceiling is 0, or
        where a header was not read. It counts from the block of the send's
        first signing or of its last signing by itself or by its caller's
        reprice; a signing of _follow_base_fee does not move that block. A
        send taken up from the file is raised from the calldata the file
        keeps. One with fee fields of its caller's is not raised: it moves by
        its caller's reprice alone. Whether it signed."""
        if not send.percent or not send.signable() or send.signed_head is None or head <= send.signed_head:
            return False
        if send.fees is not None:
            return False
        full = 0
        try:
            for n in range(max(send.signed_head + 1, head - HEADERS_KEPT + 1), head + 1):
                full += bool(matching_rules.block_full(*self.header(n)[:2], send.percent))
                if full >= FULL_BLOCKS_TO_RAISE:
                    break
        except Exception as e:
            send.note = f"a header was not read ({e})"
            return False
        if full < FULL_BLOCKS_TO_RAISE:
            return False
        ceiling = self._ceiling(send)
        fields = _fields_at(send.fields, lambda price: min(ceiling, 2 * price))
        if _fee(fields) <= _fee(send.fields):
            return False
        try:
            raw, tx_hash = self._sign(send, send.nonce, fields)
        except Exception as e:
            send.note = f"it was not signed again ({e})"
            return False
        signed = send.signed_head
        send.fields, send.signed_head = fields, head
        send.versions.append((raw, tx_hash))
        self.dirty = True
        self.logger.info(f"{send.label()}: {full} full blocks since it was signed at block {signed}; signed again "
                         f"at nonce {send.nonce} as transaction {tx_hash}, {_price_text(fields)}")
        self._hand(send)
        return True

    def _follow_base_fee(self, send, head):
        """Signs `send` again at its nonce (_reprice) where it is out at its
        network's price (no fee fields of its caller's), a send taken up from
        the file among them (_Send.signable), its network is EIP-1559, and
        the base fee of `head` and the network's priority fee stand above the
        maxFeePerGas of its newest bytes. A header not read is tried at the
        next pass."""
        network = send.network or self.network
        if (send.fees is not None or not send.signable() or not network.eip1559
                or 'maxFeePerGas' not in (send.fields or {})):
            return
        try:
            base_fee = self.header(head)[2]
        except Exception as e:
            send.note = f"the header of block {head} was not read ({e})"
            return
        priority = _wei(network.max_priority_fee_per_gas, network.gas_price_measure)
        newest = int(send.fields['maxFeePerGas'])
        if base_fee is not None and base_fee + priority > newest:
            self._reprice(send, head, by_caller=False)

    def _reprice(self, send, head, by_caller=True):
        """Signs `send` again at its nonce at its price at `head` (_price),
        where that is above its own, each fee field at least its newest
        bytes' field and a tenth (_stepped), and hands the new bytes; its
        older bytes stay its own, and whichever is mined ends it: a send its
        caller priced anew (reprice, `by_caller`; the block _raise counts
        from becomes `head`), or one _follow_base_fee found behind the base
        fee (that block left as it is). Nothing where that price, or the
        maxFeePerGas so stepped, stands above its network's ceiling, noted:
        _follow_base_fee looks again at the next pass. A header not read is
        tried at the next pass, and a send whose bytes cannot be signed
        again (_Send.signable) is noted and priced so once its key is asked
        with its call."""
        if not send.signable():
            send.note = "its entry of the queue's file holds no calldata; it is not signed again before its key is asked"
            return
        try:
            fields = self._price(send, head)
        except Exception as e:
            send.note = f"the header of block {head} was not read ({e})"
            return
        send.repriced = False
        if fields is None or _fee(fields) <= _fee(send.fields):
            return
        fields = _stepped(fields, send.fields)
        ceiling = self._ceiling(send)
        if ceiling and _fee(fields) > ceiling:
            send.note = (f"its price at block {head} a tenth above its bytes out, {_fee(fields)} wei, stands above "
                         f"the ceiling; it is not signed again")
            return
        try:
            raw, tx_hash = self._sign(send, send.nonce, fields)
        except Exception as e:
            send.note = f"it was not signed again ({e})"
            return
        newest = _fee(send.fields)
        send.fields = fields
        if by_caller:
            send.signed_head = head
        send.versions.append((raw, tx_hash))
        self.dirty = True
        why = (f"priced anew at block {head}" if by_caller
               else f"the base fee of block {head} and the priority fee stand above its max fee of {newest} wei")
        self.logger.info(f"{send.label()}: {why}; signed again at nonce {send.nonce} as transaction {tx_hash}, "
                         f"{_price_text(fields)}")
        self._hand(send)

    def _cancel(self, send, head):
        """Signs, at the nonce of `send`, a transfer of 0 from the wallet to
        itself, its gas limit its estimate, priced at its network's price at
        `head` (network_price), each fee field at least the field of the
        bytes out at that nonce and a tenth (_stepped), and hands it: the
        first at once, or, where the send waits for it (_Cancel.behind), at
        a pass whose base fee and the network's priority fee stand above the
        maxFeePerGas of the send's newest bytes; each further one at such a
        pass over the transfer's newest. The transfers signed before and the
        send's own bytes stay in the queue, and whichever is mined ends it
        (_settle). Nothing where the price so stepped stands above the
        network's ceiling, or where the header of `head` or the estimate is
        not read, noted: the next pass tries again."""
        cancel, network = send.cancel, send.network or self.network
        out = cancel.fields if send.cancelling() else send.fields
        try:
            base_fee = self.header(head)[2] if network.eip1559 else None
            fields = network_price(network, base_fee)
        except Exception as e:
            send.note = f"the header of block {head} was not read ({e})"
            return
        if send.cancelling() or cancel.behind:
            if not network.eip1559 or 'maxFeePerGas' not in out:
                return
            if base_fee + _wei(network.max_priority_fee_per_gas, network.gas_price_measure) <= int(out['maxFeePerGas']):
                return
        fields = None if fields is None else _stepped(fields, out)
        ceiling = self._ceiling(send)
        if fields is None or (ceiling and _fee(fields) > ceiling):
            send.note = (f"the price at block {head} of the transfer that takes it off its nonce, a tenth above its "
                         f"bytes out at least, stands above the ceiling; none is signed")
            return
        transfer = {'from': self.address, 'to': self.address, 'value': 0, 'data': '0x'}
        try:
            if cancel.gas is None:
                cancel.gas = int(self._ask(lambda: self.w3.eth.estimate_gas(transfer)))
            raw, tx_hash = self._signed(dict(transfer, nonce=int(send.nonce), chainId=self.chain_id, gas=cancel.gas,
                                             **fields))
        except Exception as e:
            send.note = f"the transfer that takes it off its nonce was not signed ({e})"
            return
        cancel.fields = fields
        cancel.versions.append((raw, tx_hash))
        self.dirty = True
        self.logger.info(f"{send.label()}: transaction {tx_hash}, a transfer of 0 from the wallet to itself, takes it "
                         f"off its nonce {send.nonce}, gas {cancel.gas}, {_price_text(fields)}")
        self._hand(send)

    def _streak(self, head, percent):
        """matching_rules.full_streak of the STREAK_BLOCKS blocks up to
        `head` at `percent`; 0 where `percent` is 0."""
        if not percent:
            return 0
        blocks = [dict(zip(('gasUsed', 'gasLimit'), self.header(n)[:2]))
                  for n in range(max(0, head - STREAK_BLOCKS + 1), head + 1)]
        return matching_rules.full_streak(blocks, percent)

    def _ceiling(self, send):
        """The ceiling of `send`'s network in wei (max_fee_per_gas), 0 for
        none: the most a raised send pays."""
        network = send.network or self.network
        return _wei(network.max_fee_per_gas, network.gas_price_measure) if network.max_fee_per_gas else 0

    # --------------------------------------------------------------- inside

    def _run(self):
        while True:
            try:
                self.step()
            except Exception as e:
                self.logger.warning(f"The sends of chain {self.chain_id}: a pass failed ({e}); the next pass "
                                    f"in {PASS_SECONDS} s")
            time.sleep(PASS_SECONDS)

    def _ask(self, read):
        delay = getattr(self.network, 'rpc_delay', 0) or 0
        if delay > 0:
            time.sleep(delay / 1000)
        return read()

    def _out(self):
        with self.lock:
            return any(send.state == OUT for send in self.sends.values())

    def _follows(self, send):
        """Whether the send `send` follows in its order's sequence (`after`)
        stands in the queue before it, to the same contract: out, mined, or
        waiting ahead of it (_Send.rank). No other send of the wallet, of
        another order, another network, a heartbeat or a record's, counts."""
        if send.after is None:
            return False
        with self.lock:
            before = self.sends.get(send.after)
        return (before is not None and str(before.to).lower() == str(send.to).lower()
                and (before.state in (OUT, MINED) or (before.state == WAITING and before.rank() < send.rank())))

    def _receipt(self, tx_hash):
        """The receipt of `tx_hash`, None where the RPC holds none."""
        try:
            return self._ask(lambda: self.w3.eth.get_transaction_receipt(tx_hash))
        except (exceptions.TransactionNotFound, exceptions.TransactionIndexingInProgress):
            return None

    def header(self, number):
        """(gasUsed, gasLimit, baseFeePerGas or None) of block `number`,
        kept once read."""
        number = int(number)
        if number not in self.headers:
            block = self._ask(lambda: self.w3.eth.get_block(number))
            self.headers[number] = (int(block['gasUsed']), int(block['gasLimit']),
                                    None if block.get('baseFeePerGas') is None else int(block['baseFeePerGas']))
            while len(self.headers) > HEADERS_KEPT:
                self.headers.popitem(last=False)
        return self.headers[number]

    def _price(self, send, head):
        """The fee fields of `send`: its own (an order's), else its
        network's (network_price at the base fee of `head`); None, noted,
        where that price stands above the network's ceiling."""
        if send.fees is not None:
            return _typed(dict(send.fees))
        network = send.network or self.network
        base_fee = self.header(head)[2] if network.eip1559 else None
        fields = network_price(network, base_fee)
        if fields is None:
            send.note = f"the base fee of block {head} sets a price above the ceiling; the send waits"
        return fields

    def _sign(self, send, nonce, fields):
        """(raw, hash) of the bytes of `send` at `nonce` priced by `fields`,
        signed by the wallet: its call's, whose calldata it keeps, or, where
        it holds none (a send taken up from the file), those of the calldata
        the file keeps to the contract it was sent to, with no value, as no
        send of the queue carries one."""
        transaction = dict(fields, **{'from': self.address, 'nonce': int(nonce), 'chainId': self.chain_id,
                                      'gas': int(send.gas)})
        if send.call is not None:
            built = send.call.build_transaction(transaction)
            send.data = _hex(built['data'])
        else:
            built = dict(transaction, to=send.to, value=0, data=send.data)
        return self._signed(built)

    def _signed(self, transaction):
        """(raw, hash) of `transaction` signed by the wallet."""
        raw = bytes(self.w3.eth.account.sign_transaction(transaction, private_key=self.account.key).raw_transaction)
        return raw, self.w3.to_hex(self.w3.keccak(raw))

    def _hand(self, send):
        """Hands the newest bytes of `send` (_Send.newest) to the RPC once the queue's file
        holds them (_keep_file; bytes the file does not hold are not
        handed). A pool that holds them already is no error; any other
        answer is noted and decides nothing (a pool that holds other bytes
        at the nonce, utils.nonce_held, a refusal, utils.transaction_refused,
        an answer that tells nothing): the bytes are handed again."""
        send.handed_at = self.clock()
        if not self._keep_file():
            send.note = "the queue's file was not written; its bytes are not handed"
            return
        raw, tx_hash = send.newest()
        try:
            self._ask(lambda: self.w3.eth.send_raw_transaction(raw))
        except Exception as e:
            if transaction_known(e):
                return
            if nonce_held(e):
                send.note = f"the pool holds other bytes at nonce {send.nonce}, not transaction {tx_hash} ({e})"
            elif transaction_refused(e):
                send.note = f"the RPC did not take transaction {tx_hash} ({e})"
            else:
                send.note = f"the hand of transaction {tx_hash} gave no answer ({e})"

    def _mined(self, send, block, receipt):
        send.state, send.block, send.receipt, send.note = MINED, int(block), receipt, None
        self.dirty = True
        if send.to is not None:
            with self.lock:
                to = str(send.to).lower()
                self.mined_blocks[to] = max(int(block), self.mined_blocks.get(to, 0))
        tx_hash = _hex(receipt['transactionHash']) if receipt is not None else send.versions[-1][1]
        where = (f"in block {block}" if receipt is not None
                 else f"by block {block} (no receipt read: the wallet's count passed its nonce and what it carries "
                      f"is on chain)")
        self.logger.info(f"{send.label()}: transaction {tx_hash} (nonce {send.nonce}) mined {where}")
        if receipt is not None and self.on_mined is not None:
            try:
                self.on_mined(send.kind, receipt)
            except Exception as e:
                self.logger.debug(f"{send.label()}: its receipt was not recorded ({e})")

    def _end(self, send, state, text):
        send.state, send.ended_at = state, self.clock()
        self.dirty = True
        line = f"{send.label()}: {text}"
        if state == REVERTED:
            self.logger.error(line)
        else:
            self.logger.warning(line)

    # ---------------------------------------------------------- the file

    def take_up(self, path):
        """Takes the queue's file `path` (file_of) and the sends out and
        mined it holds, of this wallet, before any handle attaches: each
        with its nonce, its bytes, its calldata, its gas limit, its price,
        the fee fields its caller gave it (None for none) and its block,
        and no call or test until a caller asks for its key (want). Until
        then one with no fee fields of its caller's is signed again at its
        nonce from its calldata as any send (_raise, _follow_base_fee,
        _reprice), and one with them keeps its bytes. An entry without
        calldata keeps its bytes until its key is asked. One being taken off
        its nonce (cancel) goes on so, its transfers' bytes apart from its
        own. A file
        that does not read, or that holds another wallet's sends, is logged
        and none of it is taken up. The bytes of a send out are handed again
        at the first pass."""
        self.path = path
        try:
            with open(path, encoding='utf-8') as f:
                held = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            self.logger.warning(f"The sends of chain {self.chain_id}: {path} does not read ({e}); none is taken up")
            return
        if str(held.get('wallet', '')).lower() != str(self.address).lower():
            self.logger.warning(f"The sends of chain {self.chain_id}: {path} holds the sends of wallet "
                                f"{held.get('wallet')}; none is taken up")
            return
        now = self.clock()
        with self.lock:
            self.floor = max(self.floor, int(held.get('floor', 0)))
            for item in held.get('sends', []):
                self.seq += 1
                send = _Send(item['key'], item['kind'], None, None, None, item.get('fees'), None, False,
                             item['percent'], self.seq, now)
                send.state, send.nonce, send.gas, send.to = item['state'], int(item['nonce']), item['gas'], item['to']
                send.data = item.get('data')
                send.fields, send.signed_head = item['fields'], item['signedHead']
                send.versions = _bytes_of(item['versions'])
                cancel = item.get('cancel')
                if cancel is not None:
                    send.cancel = _Cancel(cancel['behind'], cancel['gas'], cancel['fields'],
                                          _bytes_of(cancel['versions']))
                # Its bytes are handed again at the first pass.
                send.handed_at = now - HAND_AGAIN_SECONDS
                if send.state == MINED:
                    send.block = int(item['block'])
                    if item.get('minedHash'):
                        send.receipt = {'transactionHash': item['minedHash'], 'blockNumber': send.block,
                                        'status': 1}
                    if send.to:
                        to = str(send.to).lower()
                        self.mined_blocks[to] = max(send.block, self.mined_blocks.get(to, 0))
                self.sends[send.key] = send
                self.floor = max(self.floor, send.nonce + 1)
        self.logger.info(f"The sends of chain {self.chain_id}: {len(held.get('sends', []))} taken up from {path}")

    def _keep_file(self):
        """Writes the queue's file where it has one and its sends out and
        mined changed (utils.write_beside); whether the file holds them. A
        write that fails is logged once a minute at most."""
        if self.path is None or not self.dirty:
            return True
        with self.lock:
            held = [s for s in self.sends.values() if s.state in (OUT, MINED)]
            text = json.dumps({
                'chainId': self.chain_id, 'wallet': self.address, 'floor': self.floor,
                'sends': [{'key': s.key, 'kind': s.kind, 'to': s.to, 'data': s.data, 'state': s.state,
                           'nonce': s.nonce, 'gas': s.gas, 'fees': s.fees, 'fields': s.fields,
                           'signedHead': s.signed_head, 'percent': s.percent, 'block': s.block,
                           'minedHash': _hex(s.receipt['transactionHash']) if s.receipt is not None else None,
                           'versions': _text_of(s.versions),
                           'cancel': None if s.cancel is None else {
                               'behind': s.cancel.behind, 'gas': s.cancel.gas, 'fields': s.cancel.fields,
                               'versions': _text_of(s.cancel.versions)}}
                          for s in held]})
        try:
            write_beside(self.path, text)
        except OSError as e:
            now = self.clock()
            if self.file_logged_at is None or now - self.file_logged_at >= LOG_SECONDS:
                self.file_logged_at = now
                self.logger.warning(f"The sends of chain {self.chain_id}: {self.path} was not written ({e})")
            return False
        self.dirty = False
        return True

    def _forget_ended(self, now):
        for key in [k for k, s in self.sends.items()
                    if s.state in ENDS and now - s.ended_at >= ENDED_KEEP_SECONDS]:
            del self.sends[key]

    @staticmethod
    def _note(sends, text):
        for send in sends:
            send.note = text

    def _log_held(self, sends):
        """One line a minute at most for each send still held: its state,
        how long since it was asked for and what was noted at the pass."""
        now = self.clock()
        for send in sends:
            if send.state not in (WAITING, OUT) or now - send.logged_at < LOG_SECONDS:
                continue
            send.logged_at = now
            where = (f"out, transaction {send.versions[-1][1]} (nonce {send.nonce})" if send.state == OUT
                     else "waiting")
            if send.cancelling():
                where += f", taken off its nonce by transaction {send.newest()[1]}"
            note = f"; {send.note}" if send.note else ""
            self.logger.info(f"{send.label()}: {where}, {int(now - send.wanted_at)} s since it was asked for{note}")


class Sender:
    """The sends of one handle: its chain's queue (queue_of) and its network
    (config.NetworkConfig), whose price each send it asks for takes."""

    def __init__(self, queue, network):
        self.queue = queue
        self.network = network

    @property
    def address(self):
        """The wallet whose sends the queue holds."""
        return self.queue.address

    def want(self, key, call, kind, test, fees=None, gas=None, urgent=False, percent=0, after=None):
        """Sends.want with the handle's network."""
        return self.queue.want(key, call, kind, test, network=self.network, fees=fees, gas=gas, urgent=urgent,
                               percent=percent, after=after)

    def status(self, key):
        return self.queue.status(key)

    def holds(self, prefix):
        """Sends.holds."""
        return self.queue.holds(prefix)

    def reprice(self, key, fees):
        """Sends.reprice."""
        return self.queue.reprice(key, fees)

    def drop(self, key):
        """Sends.drop."""
        return self.queue.drop(key)

    def cancel(self, key, behind=False):
        """Sends.cancel."""
        return self.queue.cancel(key, behind)

    def last_mined(self, to):
        return self.queue.last_mined(to)


def network_price(network, base_fee):
    """The fee fields of a send at the price of `network`
    (config.NetworkConfig): on an EIP-1559 network maxFeePerGas the base
    fee `base_fee` and a tenth plus the network's priority fee, which is
    maxPriorityFeePerGas, None where that stands above the network's
    max_fee_per_gas, a max_fee_per_gas of 0 bounding nothing; else gasPrice
    the network's gas_price."""
    measure = network.gas_price_measure
    if network.eip1559:
        priority = _wei(network.max_priority_fee_per_gas, measure)
        max_fee = int(base_fee * 1.1) + priority
        if network.max_fee_per_gas and max_fee > _wei(network.max_fee_per_gas, measure):
            return None
        return {'type': '0x2', 'maxFeePerGas': max_fee, 'maxPriorityFeePerGas': priority}
    return {'gasPrice': _wei(network.gas_price, measure)}


def _wei(value, measure):
    return int(Web3.to_wei(value, measure))


def _typed(fields):
    """`fields` with the type of an EIP-1559 transaction as the hex string
    "0x2": build_transaction passes the field to eth_estimateGas as given,
    and Tenderly's Sepolia gateway answers a numeric 2 with -32602
    "invalid params"; eth_account signs either form."""
    if 'maxFeePerGas' in fields:
        fields['type'] = '0x2'
    return fields


def _hex(value):
    """A hash as 0x hex text, from the text or the bytes web3 answers."""
    return value if isinstance(value, str) else '0x' + bytes(value).hex()


def _text_of(versions):
    """Signed bytes [(raw, hash)] as the queue's file holds them."""
    return [['0x' + raw.hex(), tx_hash] for raw, tx_hash in versions]


def _bytes_of(versions):
    """Signed bytes [(raw, hash)] of what the queue's file holds
    (_text_of)."""
    return [(bytes.fromhex(raw[2:]), tx_hash) for raw, tx_hash in versions]


def _fee(fields):
    return int(fields['gasPrice'] if 'gasPrice' in fields else fields['maxFeePerGas'])


def _fields_at(fields, priced):
    """`fields` with their price `priced(price)`: gasPrice, or maxFeePerGas
    with maxPriorityFeePerGas in the same proportion, at most the new
    maxFeePerGas."""
    fields = dict(fields)
    if 'gasPrice' in fields:
        fields['gasPrice'] = int(priced(int(fields['gasPrice'])))
        return fields
    old = int(fields['maxFeePerGas'])
    new = int(priced(old))
    if new != old:
        fields['maxPriorityFeePerGas'] = min(new, int(fields['maxPriorityFeePerGas']) * new // old)
        fields['maxFeePerGas'] = new
    return fields


def _stepped(fields, newest):
    """`fields` with each fee field at least the field of the newest bytes
    `newest` and its REPLACEMENT_DIVISOR-th part, rounded up."""
    fields = dict(fields)
    for name in ('gasPrice', 'maxFeePerGas', 'maxPriorityFeePerGas'):
        if name in fields and name in newest:
            least = int(newest[name]) + -(-int(newest[name]) // REPLACEMENT_DIVISOR)
            fields[name] = max(int(fields[name]), least)
    return fields


def _price_text(fields):
    if 'gasPrice' in fields:
        return f"gas price {fields['gasPrice']} wei"
    return f"max fee {fields['maxFeePerGas']} wei, priority fee {fields['maxPriorityFeePerGas']} wei"


_queues = {}
_queues_lock = threading.Lock()


def queue_of(chain_id, address, logger):
    """The queue of the wallet `address` on chain `chain_id`, one in the
    process, made at its first ask."""
    key = (int(chain_id), str(address).lower())
    with _queues_lock:
        if key not in _queues:
            _queues[key] = Sends(chain_id, address, logger)
        return _queues[key]


def keep_files():
    """Writes the file of each queue of the process whose sends out and
    mined changed since its last write (Sends._keep_file)."""
    with _queues_lock:
        queues = list(_queues.values())
    for queue in queues:
        queue._keep_file()


def file_of(base_path, chain_id):
    """The file of the queue of chain `chain_id` under `base_path` (node/):
    sends_<chain id>.json."""
    return os.path.join(str(base_path), f"sends_{int(chain_id)}.json")


def take_up(base_path, chain_ids, address, logger):
    """The queues of the wallet `address` on the chains `chain_ids` at the
    process's start, before any handle: each takes up its file under
    `base_path` (Sends.take_up). Returns them, for the agent to start."""
    queues = []
    for chain_id in sorted({int(c) for c in chain_ids}):
        queue = queue_of(chain_id, address, logger)
        queue.take_up(file_of(base_path, chain_id))
        queues.append(queue)
    return queues
