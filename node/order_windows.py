"""The windows of a reserved order, read for its run (order_run.Run, whose
`windows` it is): pox-smart-contract-litvm spec/session-rows.json
suite2Inputs.reserved.windows, spec/agent-objects.json calls.

From the run's first tick orderReport(orderId) is read at the newest header
until it answers recorded true: `reserved` tells a reserved order (calls:
"reserved: whether the order is a reserved one"). On an order that is not
reserved nothing more is read, of no broker. Of a reserved order both
windows are read of its data owner (_getOrder(orderId).downer, read once),
the reservation broker that posted its request, also where the PoX names
another broker since (windows.owner), under the broker's ABI
(pox_client.PoxClient.view `at`), never of the broker the PoX names:
- succeededHandoverOf(orderId), at the newest header at each tick until it
  answers found (found false is a replica behind the order's placement and
  no answer: windows.notFound), its answer kept for the run: toBlock 0 names
  no window; any other answer names the window the order succeeded and its
  predecessor, the order whose inputs it reads no answer to are its replays
  (order_rows.replay_set; windows.succeeded; successorPlaced and successor
  are not read);
- handoverOf(orderId), with the order's reads every order_run.READ_SECONDS
  (read_own): the order's own window where it answers found, predecessor the
  order itself and toBlock not 0, and no other answer (windows.own); once a
  head the run read reached its fromBlock it is kept for the run, and a later
  answer that names none or another does not replace it.
fromBlock and toBlock are contract numbers. The agent serves a network whose
BLOCK_NUMBERS is own alone, where they are the chain's own numbers, so a
head's number is held to them as it stands (contract-blocks.json
comparisons): a window is open from fromBlock and passed above toBlock."""
from collections import namedtuple

from pox_client import ReadEnd

# A window of a reserved order: the order that hands over in it, its
# fromBlock and its toBlock.
Window = namedtuple('Window', 'predecessor fromBlock toBlock')


def own_window(answer, order_id):
    """The Window of handoverOf's `answer` that is the order `order_id`'s own
    (windows.own): found, predecessor the order itself and toBlock not 0;
    None for any other answer, another order's window and found false
    among them."""
    if answer.found and int(answer.predecessor) == int(order_id) and int(answer.toBlock):
        return Window(int(answer.predecessor), int(answer.fromBlock), int(answer.toBlock))
    return None


def succeeded_window(answer):
    """(answered, Window or None) of succeededHandoverOf's `answer`: (False,
    None) for found false, which is no answer (windows.notFound); (True,
    None) for toBlock 0, no window; else (True, the window, its predecessor
    the order whose inputs are replayed)."""
    if not answer.found:
        return False, None
    if not int(answer.toBlock):
        return True, None
    return True, Window(int(answer.predecessor), int(answer.fromBlock), int(answer.toBlock))


class Windows:
    """The windows of the order of `run` (order_run.Run): `reserved` (None
    while orderReport answers recorded false or is not read), the data
    owner `owner`, the window it succeeded `succeeded` (None for none) once
    `succeeded_read`, and its own window `own` (None for none), `kept` once a
    head the run read reached its fromBlock."""

    def __init__(self, run):
        self.run = run
        self.reserved = None
        self.owner = None
        self.succeeded_read = False
        self.succeeded = None
        self.own = None
        self.kept = False

    @property
    def predecessor(self):
        """The order whose inputs the order replays, None for none."""
        return None if self.succeeded is None else self.succeeded.predecessor

    def tick(self):
        """At each tick while it is not known, at the newest header:
        orderReport until it answers recorded true; on a reserved order its
        data owner, then succeededHandoverOf until it answers found, and at
        the tick the owner is read its own window first (read_own). A read
        that gives no answer is said once and made again at the next
        tick."""
        if self.reserved is False or self.succeeded_read:
            return
        run = self.run
        order = run.order_id
        owner = self.owner
        try:
            head = run.chain.head()
            if self.reserved is None:
                report = run.chain.view('orderReport', head.number)
                if not report.recorded:
                    run._say('windows', f"Order {order}: orderReport answers recorded false; it is read again at "
                                        f"the next tick")
                    return
                self.reserved = bool(report.reserved)
                if not self.reserved:
                    run.said.pop('windows', None)
                    run.logger.info(f"Order {order}: it is no reserved order; no window of it is read")
                    return
            if self.owner is None:
                self.owner = str(run.chain.view('_getOrder', head.number).downer)
                run.logger.info(f"Order {order}: it is a reserved order; its windows are read of its data owner "
                                f"{self.owner}")
            answered, window = succeeded_window(run.chain.broker_view('succeededHandoverOf', head.number,
                                                                      self.owner))
        except ReadEnd as e:
            run._say('windows', f"Order {order}: its windows were not read ({e}); next tick")
            return
        run.saw(head)
        if owner is None:
            self.read_own(head)
        if not answered:
            run._say('windows', f"Order {order}: succeededHandoverOf answers found false at block {head.number}, a "
                                f"replica behind its placement; it is read again at the next tick")
            return
        run.said.pop('windows', None)
        self.succeeded_read = True
        self.succeeded = window
        if window is None:
            run.logger.info(f"Order {order}: it succeeds no window; it replays nothing")
            return
        run.logger.info(f"Order {order}: it succeeds order {window.predecessor} in the window of blocks "
                        f"{window.fromBlock} to {window.toBlock}; the inputs of order {window.predecessor} it reads "
                        f"no answer to are staged as its replays")

    def read_own(self, head):
        """handoverOf of the data owner at the header `head`, with the
        order's reads: the order's own window as it answers it until one is
        kept; nothing on an order that is not reserved or whose owner is not
        read."""
        if not self.reserved or self.owner is None or self.kept:
            return
        run = self.run
        try:
            window = own_window(run.chain.broker_view('handoverOf', head.number, self.owner), run.order_id)
        except ReadEnd as e:
            run._say('own window', f"Order {run.order_id}: handoverOf was not read ({e}); it is read with the "
                                   f"order's next reads")
            return
        run.said.pop('own window', None)
        if window != self.own:
            self.own = window
            run.logger.info(f"Order {run.order_id}: " + (f"its own hand-over window is blocks {window.fromBlock} to "
                                                         f"{window.toBlock}" if window is not None
                                                         else "it holds no hand-over window of its own"))
        self.saw(head.number)

    def saw(self, number):
        """The head `number` a read of the run was made at: the own window
        kept once it reached its fromBlock."""
        if self.own is not None and not self.kept and int(number) >= self.own.fromBlock:
            self.kept = True
            self.run.logger.info(f"Order {self.run.order_id}: its own hand-over window, blocks {self.own.fromBlock} "
                                 f"to {self.own.toBlock}, is kept for the run: block {number} reached its fromBlock")

    def inside(self, number):
        """Whether the head `number` is inside the own window: at or above its
        fromBlock and at or below its toBlock."""
        return self.own is not None and self.own.fromBlock <= int(number) <= self.own.toBlock

    def passed(self, number):
        """Whether the head `number` is above the toBlock of the own window
        kept for the run."""
        return self.kept and int(number) > self.own.toBlock
