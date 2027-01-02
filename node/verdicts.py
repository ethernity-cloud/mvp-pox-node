"""What the operator reads once an order of the node is judged: the file of
the network's folder that holds the orders waiting for their outcome
(cache_config.VERDICTS_FILE) and the minute's read of each one's outcome
(Verdicts). pox-smart-contract-litvm spec/verdict-word.json `word`, `ends`
and `memberRecords.part`, spec/ledger.json `payments`; the PoX's
settlementOutcome, verdictOf, orderPaidUntil, payoutAddressOf and
balanceOfLedger, and the reader's settlementOf.

The file holds the orders of the node whose run has ended (its enclave's
result posted, the node's own closing posted, or the order closed on the
chain otherwise: order_run.END_KINDS) and whose outcome is not read yet:
{pox, orders: {<order id>: {end, since, told}}}, the kind of the run's end,
the time the order entered the file and the time of the last line that told
it has no outcome (None for none). An order enters it at its run's end, the
file written before the line the run ends with (Verdicts.enter), and a
process started again reads it. Every READ_SECONDS, where the file holds an
order, the newest header is read and, at its block, each order's
settlementOutcome. Once that is not 0 the order leaves the file and one line
tells it (verdict_line), its other reads made at the same block: how the
order ended (paid, paid a part, refunded, expired, rejected or reclaimed),
the time of the verdict that judged it and what the verdict's word names
(verdictOf: a fault by its name, BAN, STRIKE, LIVE, the task code), the
hours billed, to the bound the verdict billed the order to where it marks
one (orderPaidUntil), the work and the serving gas credited to the payout
address the node had at the settlement, which the line does not name, and the
refund to the order's data owner (the reader's settlementOf), and the payout
address at the block of the reads, the node itself where it names none, with
its ledger balance (payoutAddressOf, balanceOfLedger). The file is
written before the lines are logged. An order whose outcome stays 0 stays in
the file, and one line tells it once a day (DAY_SECONDS) from its entry. A
read that gives no answer is made again at the next minute, said at DEBUG
alone."""
import json
import logging
import re
import time

from cache_config import VERDICTS_FILE
from constants import OUTCOMES
from json_bound import loads
from order_run import END_KINDS
from pox_client import ReadEnd
from standing import utc
from utils import write_beside

# The most bytes of the file read (a chosen bound): a file above it holds
# no order.
FILE_MAX_BYTES = 1048576
# The seconds between two reads of the orders' outcomes.
READ_SECONDS = 60
# The seconds between two lines of an order whose outcome stays 0, from its
# entry: one a day.
DAY_SECONDS = 86400
# The values of the PoX's settlementOutcome that pay an order, whole or a part
# of it (constants.OUTCOMES holds the word of each value).
VALIDATED = 1
INVALIDATED = 2
# The fields of a verdict's word its line names (verdict-word.json `word`):
# the bits of the flags LIVE, BAN, STRIKE and CODED; the fault's place, its
# bits and its kinds by name; the task code's place and bits, a code above
# 255 stated as 255.
FLAG_BITS = {'LIVE': 1, 'BAN': 2, 'STRIKE': 3, 'CODED': 4}
FAULT_AT = 8
FAULT_BITS = 4
FAULTS = {1: 'NODE_FAULT', 2: 'NOT_RUN', 3: 'NEVER_STARTED', 4: 'LIVENESS'}
CODE_AT = 16
CODE_BITS = 8
CODE_STATED_MAX = (1 << CODE_BITS) - 1
# An order's id as the file names it: a decimal of at most 20 digits.
ORDER_ID = re.compile(r'0|[1-9][0-9]{0,19}')


def _flag(word, name):
    return (word >> FLAG_BITS[name]) & 1 == 1


def _fault(word):
    return (word >> FAULT_AT) & ((1 << FAULT_BITS) - 1)


def verdict_names(word):
    """What the word `word` of a verdict (verdictOf's low 24 bits) names, in
    this order: its fault by its name (FAULTS; the kind's number where the
    table names none), BAN, STRIKE and LIVE where they stand, and the task
    code where CODED stands, CODE_STATED_MAX said as that code or above."""
    word = int(word)
    names = []
    if _fault(word):
        names.append(f"fault {FAULTS.get(_fault(word), _fault(word))}")
    names += [name for name in ('BAN', 'STRIKE', 'LIVE') if _flag(word, name)]
    if _flag(word, 'CODED'):
        code = (word >> CODE_AT) & CODE_STATED_MAX
        names.append(f"task code {code}" + (" or above" if code == CODE_STATED_MAX else ""))
    return names


def verdict_line(order_id, outcome, verdict, settlement, bound, node, payee, balance):
    """(level, text) of the line of order `order_id` whose settlementOutcome
    is `outcome` (not 0), from what the PoX answers at one block: `verdict`
    verdictOf (word, judgedAt; 0 and 0 where no verdict judged it),
    `settlement` the reader's settlementOf (hoursBilled, workWei, feesWei,
    chainPaidWei, refundWei, outcome), `bound` orderPaidUntil (marked,
    paidUntil), `payee` payoutAddressOf of the node `node` and `balance`
    the payee's balanceOfLedger. An order of outcome 1, and one of outcome
    2 its verdict billed to a bound (a part, verdict-word.json
    memberRecords.part), is paid: the hours billed, to the bound where one
    is marked, and its work and serving gas (chainPaidWei), which the PoX
    credited to the node's payout address of the settlement's block, `payee`
    or the one before a change; any other is credited nothing. The amounts
    are the token's weis.
    The level is INFO for an order paid whose verdict names no fault, BAN or
    STRIKE, else WARNING."""
    word, judged_at = int(verdict.word), int(verdict.judgedAt)
    marked = bool(bound.marked)
    part = outcome == INVALIDATED and marked
    paid = outcome == VALIDATED or part
    kind = 'paid a part' if part else OUTCOMES.get(outcome, f'ended with outcome {outcome}')
    text = f"Order {order_id} is {kind}"
    if judged_at:
        names = verdict_names(word)
        text += f" (the verdict of {utc(judged_at)}" + (f": {', '.join(names)}" if names else "") + ")"
    if paid:
        hours = int(settlement.hoursBilled)
        text += (f": {hours} hour{'' if hours == 1 else 's'} billed"
                 + (f" to {utc(bound.paidUntil)}" if marked else "")
                 + f", its work {int(settlement.workWei)} wei and its serving gas {int(settlement.chainPaidWei)} "
                   f"wei credited to the payout address the node had at its settlement")
    else:
        text += ": nothing is credited to the node"
    account = "the node itself" if str(payee).lower() == str(node).lower() else payee
    text += (f"; {int(settlement.refundWei)} wei refunded to its data owner; the ledger balance of its payout address "
             f"now, {account}, is {int(balance)} wei")
    charged = bool(judged_at) and (_fault(word) != 0 or _flag(word, 'BAN') or _flag(word, 'STRIKE'))
    return (logging.INFO if paid and not charged else logging.WARNING), text


def no_outcome_line(order_id, entry, now):
    """The line of order `order_id`, whose entry of the file is `entry`, that
    tells at the time `now` that its outcome is still 0."""
    days = (int(now) - int(entry['since'])) // DAY_SECONDS
    return (f"Order {order_id}: the chain holds no outcome of it {days} day{'' if days == 1 else 's'} after its run "
            f"ended ({utc(entry['since'])}); it stays in {VERDICTS_FILE}, its outcome read every {READ_SECONDS} s")


def _count(value):
    return type(value) is int and value >= 0


def _entry_form(entry):
    return (isinstance(entry, dict) and set(entry) == {'end', 'since', 'told'} and entry['end'] in END_KINDS
            and _count(entry['since']) and (entry['told'] is None or _count(entry['told'])))


def verdicts_of(data, pox):
    """The orders the bytes `data` of the file hold for the PoX `pox` (lower
    case), {order id: {end, since, told}}; None where they do not read as
    such a file: JSON (json_bound.loads) of an object of the members pox and
    orders alone, its PoX `pox` in any case, its orders an object whose names
    are order ids (ORDER_ID) and whose values hold end (one of
    order_run.END_KINDS), since (a count of seconds) and told (a count of
    seconds, or None) alone."""
    try:
        held = loads(data)
    except ValueError:
        return None
    if (not isinstance(held, dict) or set(held) != {'pox', 'orders'} or not isinstance(held['pox'], str)
            or held['pox'].lower() != pox or not isinstance(held['orders'], dict)):
        return None
    orders = {}
    for name, entry in held['orders'].items():
        if ORDER_ID.fullmatch(name) is None or not _entry_form(entry):
            return None
        orders[int(name)] = entry
    return orders


def verdicts_text(pox, orders):
    """The text of the file of the PoX `pox` holding `orders` ({order id:
    entry}): JSON, its members in the order of their names."""
    return json.dumps({'pox': pox, 'orders': {str(order_id): entry for order_id, entry in orders.items()}},
                      sort_keys=True)


class Verdicts:
    """The file at `path` of the PoX `pox` and the minute's read of its
    orders' outcomes: `client` (pox_client.PoxClient, the reader among its
    contracts) for the reads, `node` the node's address, `logger` for the
    lines; `clock` (time.monotonic in the agent) spaces the reads, `now`
    (time.time) gives the times the file holds. A file that stands and does
    not read (verdicts_of), or holds more than FILE_MAX_BYTES, is said in one
    line, holds no order and is written anew at the next change."""

    def __init__(self, path, pox, client, node, logger, clock=time.monotonic, now=time.time):
        self.path = str(path)
        self.pox = str(pox).lower()
        self.client = client
        self.node = str(node).lower()
        self.logger = logger
        self.clock = clock
        self.now = now
        self.read_at = None
        self.said = None
        self.kept = verdicts_text(self.pox, {})
        self.orders = self._load()

    def enter(self, order_id, kind):
        """Order `order_id`, whose run ended `kind` (order_run.END_KINDS), in
        the file from now, where it does not hold it yet, and the file
        written (_keep)."""
        self.orders.setdefault(int(order_id), {'end': kind, 'since': int(self.now()), 'told': None})
        self._keep()

    def tick(self):
        """The minute's read, every READ_SECONDS where the file holds an
        order: the newest header and, at its block, each order's
        settlementOutcome, in the order of the ids. An order whose outcome
        is not 0 leaves the file, its line made (verdict_line) of its
        verdictOf, the reader's settlementOf and its orderPaidUntil at that
        block, and of the node's payout address and its ledger balance, read
        once at that block for every such order; an order whose outcome is
        0 is told once a day from its entry (no_outcome_line). The file is
        written (_keep), then the lines are logged. A read that gives no
        answer leaves its order in the file for the next minute, said at
        DEBUG."""
        now = self.clock()
        if not self.orders or (self.read_at is not None and now - self.read_at < READ_SECONDS):
            self._keep()
            return
        self.read_at = now
        try:
            head = self.client.header()
        except ReadEnd as e:
            self.logger.debug(f"The outcomes of the orders of {VERDICTS_FILE} were not read ({e}); next minute")
            return
        account = None
        lines = []
        for order_id in sorted(self.orders):
            try:
                outcome = int(self.client.view('settlementOutcome', order_id, block=head.number))
                if not outcome:
                    line = self._no_outcome(order_id)
                else:
                    if account is None:
                        payee = str(self.client.view('payoutAddressOf', self.node, block=head.number))
                        account = payee, int(self.client.view('balanceOfLedger', payee, block=head.number))
                    line = verdict_line(order_id, outcome, self.client.view('verdictOf', order_id, block=head.number),
                                        self.client.view('settlementOf', order_id, block=head.number),
                                        self.client.view('orderPaidUntil', order_id, block=head.number), self.node,
                                        *account)
                    del self.orders[order_id]
            except ReadEnd as e:
                self.logger.debug(f"Order {order_id}: its outcome was not read ({e}); next minute")
                continue
            if line is not None:
                lines.append(line)
        self._keep()
        for level, text in lines:
            self.logger.log(level, text)

    def _no_outcome(self, order_id):
        """The line of order `order_id` whose outcome is 0, once a day from
        its entry, its time kept as `told`; None between two."""
        entry = self.orders[order_id]
        now = int(self.now())
        if now - (entry['since'] if entry['told'] is None else entry['told']) < DAY_SECONDS:
            return None
        entry['told'] = now
        return logging.INFO, no_outcome_line(order_id, entry, now)

    def _load(self):
        """The orders of the file, read within FILE_MAX_BYTES; none where it
        does not stand, and none, said in one line, where it is not read,
        holds more or does not read (verdicts_of)."""
        try:
            with open(self.path, 'rb') as f:
                data = f.read(FILE_MAX_BYTES + 1)
        except FileNotFoundError:
            return {}
        except OSError as e:
            self.kept = None
            self.logger.warning(f"{VERDICTS_FILE} was not read ({e}); it holds no order")
            return {}
        orders = None if len(data) > FILE_MAX_BYTES else verdicts_of(data, self.pox)
        if orders is None:
            self.kept = None
            self.logger.warning(f"{VERDICTS_FILE} does not read as a file of the PoX {self.pox} within "
                                f"{FILE_MAX_BYTES} bytes; it holds no order")
            return {}
        self.kept = verdicts_text(self.pox, orders)
        return orders

    def _keep(self):
        """Writes the file whole (utils.write_beside) where its text
        (verdicts_text) changed since the last write; a write that fails is
        said once while it fails the same way, and made again at the next
        tick."""
        text = verdicts_text(self.pox, self.orders)
        if text == self.kept:
            return
        try:
            write_beside(self.path, text)
        except OSError as e:
            if self.said != str(e):
                self.said = str(e)
                self.logger.warning(f"{VERDICTS_FILE} was not written ({e}); it is written again at the next tick")
            return
        self.kept = text
        self.said = None
