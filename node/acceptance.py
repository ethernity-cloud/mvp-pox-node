"""The node's acceptance of the hand-over of a reserved order
(pox-smart-contract-litvm ReservationNodes.sol acceptHandover): its record,
AcceptanceFile, node/<network>/acceptance.json, a file of the PoX, and its
ends, Acceptance.ended.

The record names the broker the acceptance was made on, the reservation,
the announced order, the window's blocks (fromBlock, toBlock) and its
template version, the block of its announcement, the successor's due block
(fromBlock less the blocks of the broker's handoverPrepSeconds, 0 where
fromBlock is not above them), the node's offer, the block of the acceptance
mined (None while it is not), the keys of its sends by their kind, written
before each is asked, and the count of its places that reverted. A process
started again reads it and takes the rest from the chain.

Its ends, read at one head of the broker the record names (no view of the
broker answers a window's acceptor or a node's standing acceptance): the
node's order of the reservation placed (reservationOf's successor placed,
or a current order other than the announced one, that is the node's); a
HandoverAcceptanceVoided log of the node's acceptance; a NodeSwapped log of
the node on the announced order with HANDOVER_NOT_SERVED (the broker's
failure of the acceptor, a breach of its commitment, said at ERROR); while
reservationOf names the announced order its current order, an acceptor
other than the node once the acceptance is mined; once it names it no
longer, every case but one: with no order current, the announced order's
result in a block from fromBlock to toBlock (orderResultAt) and
handoverOf(announced order) found, where the next placement is the
acceptor's still. The logs are read over the blocks after the last read,
from the block of the acceptance mined, up to RPC_REPLICA_LAG_BLOCKS below
the head, in ranges of logs_chunk_blocks, and up to the head where the
reservation shows an end, which a log explains or which is said as the
window closed with no hand-over to the node. At the end the record is
taken out and every send of it the queue holds waiting is taken out
(sends.Sender.drop)."""
import json
import logging

from web3 import Web3

from constants import RPC_REPLICA_LAG_BLOCKS
from utils import block_ranges, write_beside

# HANDOVER_NOT_SERVED of IReservationBroker.FailureReason (its tenth name).
HANDOVER_NOT_SERVED = 9
# The fields of a record, each an integer but the broker (an address), the
# offer and the block of the acceptance (an integer or None), the keys of
# its sends ({kind: key}).
INTEGER_FIELDS = ('reservation', 'order', 'fromBlock', 'toBlock', 'version', 'announced', 'dueBlock', 'reverts')


def due_block(from_block, params):
    """The successor's due block of a window that opens at `from_block`
    under the broker's params() `params`: fromBlock less handoverPrepSeconds
    x 1000 / blockMillis floored (ReservationSlots.prepBlocks), 0 where
    fromBlock is not above them."""
    prep = int(params.handoverPrepSeconds) * 1000 // max(1, int(params.blockMillis))
    return int(from_block) - prep if int(from_block) > prep else 0


def of_form(record):
    """Whether `record` is a record of AcceptanceFile's form."""
    if not isinstance(record, dict) or not isinstance(record.get('broker'), str):
        return False
    if not Web3.is_address(record['broker']):
        return False
    if not all(type(record.get(name)) is int for name in INTEGER_FIELDS):
        return False
    if not all(record.get(name) is None or type(record.get(name)) is int for name in ('offer', 'accepted')):
        return False
    sends = record.get('sends')
    return isinstance(sends, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in sends.items())


class AcceptanceFile:
    """acceptance.json of the PoX `pox`: {pox, record}, the record of the
    node's acceptance (None for none). An absent file, one that does not
    read, one of another PoX and a record not of its form are a file of
    none."""

    def __init__(self, path, pox):
        self.path = str(path)
        self.pox = str(pox).lower()
        self.record = self._load()

    def _load(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                held = json.load(f)
            if str(held['pox']).lower() != self.pox:
                return None
            record = held.get('record')
            return dict(record) if of_form(record) else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def put(self, record):
        """Writes `record` as the node's acceptance (None: none)."""
        self.record = None if record is None else dict(record)
        write_beside(self.path, json.dumps({'pox': self.pox, 'record': self.record}))

    def update(self, **values):
        """Writes `values` by their names into the record."""
        self.put(dict(self.record, **values))

    def name(self, kind, key):
        """Writes `key` as the key of the record's send of `kind`, before
        that send is asked."""
        self.update(sends=dict(self.record['sends'], **{kind: key}))


class Acceptance:
    """The acceptance of the node `node` on one network: the reads of
    `client` (pox_client.PoxClient), the sends of `sender` (sends.Sender),
    its record `file` (AcceptanceFile), the network's logs_chunk_blocks
    `logs_chunk`. `reading` is reservationOf of the last head ended read it
    at (None for none)."""

    def __init__(self, node, client, sender, file, logger, logs_chunk):
        self.node = str(node).lower()
        self.client = client
        self.sender = sender
        self.file = file
        self.logger = logger
        self.logs_chunk = int(logs_chunk)
        self.reading = None
        # The last block whose logs of the record's end were read, and the
        # record they were read for, in the process.
        self.logs_read = None

    @property
    def record(self):
        return self.file.record

    def ended(self, head):
        """The record's end at `head` (pox_client.Header), its end said and
        the record taken out (end): 'served', 'failed', 'voided' or 'closed'
        by the reads of the module's text at that head; None where it
        stands. A read that gives no answer raises its
        pox_client.ReadEnd."""
        record = self.record
        broker, rid, order = record['broker'], record['reservation'], record['order']
        view = self.client.view
        r = view('reservationOf', rid, block=head.number, at=broker)
        self.reading = r
        what = f"the hand-over of order {order} (reservation {rid})"
        placed = (int(r.successorOrder) if r.successorPlaced
                  else int(r.currentOrder) if r.hasOrder and int(r.currentOrder) != order else None)
        if placed is not None and str(view('_getOrder', placed, block=head.number).dproc).lower() == self.node:
            self.end(f"The node's acceptance of {what} is served: order {placed} of the reservation is placed on "
                     f"the node's offer")
            return 'served'
        voided, swapped = self._logs(record, head.number - RPC_REPLICA_LAG_BLOCKS)
        current = r.hasOrder and int(r.currentOrder) == order
        stands = False
        if current:
            stands = record['accepted'] is None or str(r.handoverAcceptedBy).lower() == self.node
        elif not r.hasOrder:
            result = view('orderResultAt', order, block=head.number)
            inside = int(result.blockNumber) and record['fromBlock'] <= int(result.blockNumber) <= record['toBlock']
            stands = bool(inside) and bool(view('handoverOf', order, block=head.number, at=broker).found)
        if stands and not voided and not swapped:
            return None
        if not voided and not swapped:
            voided, swapped = self._logs(record, head.number)
        if swapped:
            self.end(f"The broker failed the node's acceptance of {what} as HANDOVER_NOT_SERVED: a failure of the "
                     f"node and a breach of its commitment; the node holds nothing for it", logging.ERROR)
            return 'failed'
        if voided:
            self.end(f"The node's acceptance of {what} is voided (HandoverAcceptanceVoided): the node holds "
                     f"nothing for it")
            return 'voided'
        self.end(f"The window of order {order} (reservation {rid}) closed with no hand-over to the node: the node "
                 f"holds nothing for it")
        return 'closed'

    def end(self, text, level=logging.INFO):
        """The record's end: each of its sends the queue holds waiting
        taken out, the record taken out, `text` said at `level`."""
        for key in self.record['sends'].values():
            self.sender.drop(key)
        self.file.put(None)
        self.reading = None
        self.logs_read = None
        self.logger.log(level, text)

    def _logs(self, record, last):
        """(voided, swapped): whether a HandoverAcceptanceVoided log of the
        node's acceptance and a NodeSwapped log of the node on the announced
        order with HANDOVER_NOT_SERVED stand over the blocks after the last
        read up to `last`, from the block of the acceptance mined (none
        before it)."""
        if record['accepted'] is None:
            return False, False
        key = (record['broker'], record['reservation'], record['order'], record['accepted'])
        if self.logs_read is None or self.logs_read[0] != key:
            self.logs_read = (key, int(record['accepted']) - 1)
        voided = swapped = False
        for first, stop in block_ranges(self.logs_read[1] + 1, last, self.logs_chunk):
            voided = voided or bool(self.client.acceptances_voided(key[1], key[2], self.node, first, stop, key[0]))
            swapped = swapped or any(int(log['reason']) == HANDOVER_NOT_SERVED for log in self.client.nodes_swapped(
                key[1], key[2], self.node, first, stop, key[0]))
            self.logs_read = (key, stop)
        return voided, swapped
