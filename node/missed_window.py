"""A missed hand-over window's notice and fail, sent by the node that runs
the window's successor (order_run.Run's `missed`): the reservation broker's
notice(id, predecessor, HANDOVER_MISSED) and fail(id, predecessor,
HANDOVER_MISSED) (pox-smart-contract-litvm interfaces/IReservationBroker.sol
notice, fail; ReservationKeepers.sol).

Every read and both sends are of the order's data owner (the run's
order_windows.Windows owner), under the broker's ABI at that address, never
of the broker the PoX names. The look is made with the order's reads (every
order_run.READ_SECONDS), at that read's head, on a run whose succeeded
window stands, from the first read whose head is above the window's
toBlock: orderReservation(predecessor) once a run (found false: said once,
nothing more looked at), hasBaseFee() of the pricing the owner's pricing()
names once a run, reservationOf(id) and params() at each look. The look
ends where reservationOf(id) names no current order or another than the
predecessor, at a refusal "not failable", "unknown order" or "not the
reservation's order", and at the run's end; a notice or a fail the queue
holds waiting is taken out then (sends.Sender.drop), and one that is out is
taken off its nonce (sends.Sender.cancel): at once, but at the run's end,
where one at the capped fields may still be mined and credited, at the
queue's first pass whose base fee and the network's priority fee stand above
its max fee.

The node sends from the first head whose figure, (head less toBlock) x
blockMillis / 1000 floored, is above twice brokerGraceSeconds: on a chain
without a base fee the fail, at the network's price; on a chain with one
the notice, then the fail from the first head whose figure is above twice
brokerGraceSeconds plus the PoX's noticeSeconds, and only once a notice
stands (the node's own mined, or the notice read by eth_call from the node
refused "order noticed"). On a chain with a base fee both are held to the
predecessor's gas price cap (orderTerms' gasPriceCapWei): under a cap
above 0 on an EIP-1559 network the capped fields of that cap
(gas_ledger.capped_fee_fields), asked only while the newest block's base
fee plus the pricing's priority fee is at most the cap
(gas_ledger.gas_wait_active); on another network only while GAS_PRICE is
at most the cap; under a cap of 0 the network's price. No notice and no fail
is signed above the cap: while that wait holds, a send of them that is out
is taken off its nonce (sends.Sender.cancel) and one waiting is taken out,
and each is asked again under the cap once the wait is over.

Each is asked of the wallet's queue under its key (notice:<predecessor>,
fail:<predecessor>), which the run's file names before the ask, its gas
limit its estimate and a quarter, with no figure of the gas table and no
percent, and counted in no ends of the order's own sends; one that ended
reverted or cancelled is asked again at most twice (sends.SENDS_OF_ONE_MAX
sends in all), counted in the process alone. A refusal at its estimate is said once
with the broker's text: "not due" and "notice required" are asked again at
the next look; "order noticed" is a notice that stands; "no notice on this
chain" leaves the fail alone. The queue's tests: the fail's, that
reservationOf(id) names the predecessor its current order no more; the
notice's, that the same notice read by eth_call from the node is refused
"order noticed". A send mined is said with the credit its receipt's
KeeperRefunded names, the token weis the broker transferred to the node's
wallet: at most what its source holds, the window's deposit where the
window is announced and not dropped, else the reservation's allocation. A
termination of the predecessor at or before toBlock with the successor
placed drops the window: the fail then applies the switch, records no
failure and is credited from the allocation. A process started again finds
both sends by their keys and the rest on the chain."""
from web3.logs import DISCARD

import sends
from gas_ledger import gas_wait_active
from pox_client import ReadEnd, Refused
from utils import shown

# HANDOVER_MISSED of IReservationBroker.FailureReason (its ninth name).
HANDOVER_MISSED = 8
NOTICE = 'notice'
FAIL = 'fail'
# The refusals at the estimate that end the look; the one that tells a
# notice standing; the one of a broker of a chain without a base fee.
ENDING = ('not failable', 'unknown order', "not the reservation's order")
NOTICED = 'order noticed'
NO_NOTICE = 'no notice on this chain'


def figure(number, to_block, block_millis):
    """The seconds the broker counts from `to_block` to block `number`:
    (number less to_block) x block_millis / 1000, floored."""
    return (int(number) - int(to_block)) * int(block_millis) // 1000


def turn_block(to_block, seconds, block_millis):
    """The first block whose figure from `to_block` is above `seconds`."""
    return int(to_block) + ((int(seconds) + 1) * 1000 + int(block_millis) - 1) // int(block_millis)


class MissedWindow:
    """The notice and the fail of the window the order of `run`
    (order_run.Run) succeeded, once it is missed: `reservation` its id once
    orderReservation found it, `base_fee` the broker's flag once read,
    `ended` once the look ended."""

    def __init__(self, run):
        self.run = run
        self.reservation = None
        self.base_fee = None
        self.cap = None
        self.notice_seconds = None
        self.ended = False
        # Whether a notice of the predecessor stands, as the node read it.
        self.noticed = False
        # The keys this process asked of the queue, the ends of each reverted
        # or cancelled counted, those whose end is counted, the mined ones
        # said, and the reverted ones whose reason is not said yet.
        self.wanted = set()
        self.ends = {}
        self.counted = set()
        self.mined = set()
        self.unexplained = set()
        self.said = set()

    # ------------------------------------------------------------- the tick

    def tick(self):
        """At each tick of the run: the node's notice and fail, where the run
        named them, looked at in the queue: one mined said once with its
        credit, one reverted or cancelled counted once."""
        window = None if self.run.windows is None else self.run.windows.succeeded
        if window is None:
            return
        for kind, key in self._keys(window).items():
            if key not in self.run.state['sends']:
                continue
            status = self.run.sender.status(key)
            if status is None:
                continue
            if status.state == sends.MINED and key not in self.mined:
                self.mined.add(key)
                if kind == NOTICE:
                    self.noticed = True
                self.run.logger.info(f"Order {self.run.order_id}: its {kind} of order {window.predecessor} is mined "
                                     f"{self._where(status)}; {self._credit(status)}")
            elif status.state in (sends.REVERTED, sends.CANCELLED) and key not in self.counted:
                self.counted.add(key)
                self.ends[key] = self.ends.get(key, 0) + 1
                if status.state == sends.REVERTED:
                    self.unexplained.add(kind)

    def stop(self):
        """The run's end: a notice or a fail its file names that the queue
        holds waiting is taken out; one that is out at the capped fields is
        taken off its nonce once the base fee passes them
        (sends.Sender.cancel, `behind`)."""
        for key in self.run.state['sends']:
            if key.startswith((f"{NOTICE}:", f"{FAIL}:")) and not self.run.sender.drop(key):
                self.run.sender.cancel(key, behind=True)

    # ------------------------------------------------------------- the look

    def look(self, head):
        """The look of the order's reads at `head` (pox_client.Header), from
        the first head above the succeeded window's toBlock until the look
        ends, the queue's sends looked at first (tick)."""
        run = self.run
        windows = run.windows
        window = None if windows is None else windows.succeeded
        if self.ended or window is None or int(head.number) <= int(window.toBlock):
            return
        self.tick()
        predecessor, owner, chain = window.predecessor, windows.owner, run.chain
        try:
            if self.reservation is None:
                found = chain.owner_view('orderReservation', head.number, owner, predecessor)
                if not found.found:
                    self.ended = True
                    run.logger.info(f"Order {run.order_id}: the window of order {predecessor} passed its toBlock "
                                    f"{window.toBlock}, and its data owner {owner} names no reservation of it "
                                    f"(orderReservation found false): no notice or fail of it is sent")
                    return
                self.reservation = int(found.id)
            if self.base_fee is None:
                pricing = chain.owner_view('pricing', head.number, owner)
                self.base_fee = bool(chain.owner_view('hasBaseFee', head.number, pricing))
            if self.base_fee and self.cap is None:
                self.cap = int(chain.view('orderTerms', head.number, predecessor).gasPriceCapWei)
                self.notice_seconds = int(chain.client.view('endTerms', block=head.number).noticeSeconds)
            reservation = chain.owner_view('reservationOf', head.number, owner, self.reservation)
            params = chain.owner_view('params', head.number, owner)
        except ReadEnd as e:
            run._say('missed window', f"Order {run.order_id}: the reads of the missed window of order {predecessor} "
                                      f"gave no answer ({e}); they are made again with the order's next reads")
            return
        run.said.pop('missed window', None)
        if not (reservation.hasOrder and int(reservation.currentOrder) == int(predecessor)):
            self._closed(window, reservation)
            return
        grace, millis = int(params.brokerGraceSeconds), max(1, int(params.blockMillis))
        self._passed(window, grace, millis)
        if figure(head.number, window.toBlock, millis) <= 2 * grace:
            return
        stands = f"reservation {self.reservation} names order {predecessor} its current order still"
        if not self.base_fee:
            self._explain(FAIL, stands)
            self._ask(FAIL, head, None)
            return
        held, fees = self._cap_wait()
        if held is None:
            return
        if held:
            self._hold(window)
            return
        self.said.discard('cap')
        if not self._notice(head, fees):
            return
        self._explain(FAIL, stands)
        if figure(head.number, window.toBlock, millis) > 2 * grace + self.notice_seconds:
            self._ask(FAIL, head, fees)

    def _passed(self, window, grace, millis):
        """The line, once, that the window passed its toBlock with the
        reservation naming its order current, with the blocks from which the
        node sends."""
        if 'passed' in self.said:
            return
        self.said.add('passed')
        if self.base_fee:
            when = (f"its notice from block {turn_block(window.toBlock, 2 * grace, millis)} and its fail from block "
                    f"{turn_block(window.toBlock, 2 * grace + self.notice_seconds, millis)} once a notice stands")
        else:
            when = f"its fail from block {turn_block(window.toBlock, 2 * grace, millis)}"
        self.run.logger.info(f"Order {self.run.order_id}: the window of order {window.predecessor} passed its toBlock "
                             f"{window.toBlock} with reservation {self.reservation} still naming it current; the node "
                             f"sends {when}")

    def _cap_wait(self):
        """(whether the predecessor's gas price cap holds the sends, their
        fee fields): under a cap above 0 on an EIP-1559 network while the
        newest block's base fee plus the pricing's priority fee is above the
        cap, the capped fields beside; on another network while GAS_PRICE is
        above it; (False, None), the network's price, under a cap of 0.
        (None, None) where the base fee or the pricing is not read."""
        run, cap = self.run, self.cap
        if not cap:
            return False, None
        if run.pricing is None:
            return None, None
        if not getattr(run.chain.network, 'eip1559', False):
            return run.chain.gas_price_wei() > cap, None
        try:
            base_fee = run.chain.base_fee()
        except ReadEnd as e:
            run._say('missed window', f"Order {run.order_id}: the base fee was not read ({e}); the missed window's "
                                      f"sends are looked at with the order's next reads")
            return None, None
        held = gas_wait_active(base_fee, run.pricing, cap, 0, None)
        return held, run.chain.fees(cap, int(run.pricing.priorityFeeWei))

    def _hold(self, window):
        """While the cap holds the sends: one waiting taken out, one out
        taken off its nonce (_take_off); said once."""
        self._take_off(window)
        if 'cap' not in self.said:
            self.said.add('cap')
            self.run.logger.info(f"Order {self.run.order_id}: the gas price stands above the gas price cap of "
                                 f"{self.cap} wei of order {window.predecessor}: no notice or fail of it is asked "
                                 f"while it does, and one out is taken off its nonce")

    def _notice(self, head, fees):
        """Whether a notice of the predecessor stands: the node's own mined,
        or the notice read by eth_call from the node at `head` refused
        "order noticed" (a notice of the node waiting is then taken out).
        Where the call is admitted the node's notice is asked (_ask); where
        it is refused otherwise the refusal is taken as the estimate's."""
        run = self.run
        window = run.windows.succeeded
        if self.noticed:
            self._drop(window, (NOTICE,))
            return True
        try:
            run.chain.client.simulate(NOTICE, self.reservation, window.predecessor, HANDOVER_MISSED,
                                      sender=run.sender.address, block=head.number, at=run.windows.owner)
        except Refused as e:
            if e.reason == NOTICED:
                self.noticed = True
                self._drop(window, (NOTICE,))
                self._explain(NOTICE, "a notice of it stands")
                self._once('noticed', f"Order {run.order_id}: a notice of order {window.predecessor} stands; its fail "
                                      f"follows the count of the notice's wait")
                return True
            self._refused(NOTICE, e.reason, window)
            return False
        except ReadEnd as e:
            run._say('missed window', f"Order {run.order_id}: the notice of order {window.predecessor} was not read "
                                      f"({e}); it is read again with the order's next reads")
            return False
        self._explain(NOTICE, "no notice of it stands")
        self._ask(NOTICE, head, fees)
        return False

    # ------------------------------------------------------------ the sends

    def _keys(self, window):
        return {NOTICE: f"{NOTICE}:{window.predecessor}", FAIL: f"{FAIL}:{window.predecessor}"}

    def _ask(self, kind, head, fees):
        """The send of `kind` asked of the queue with the fee fields `fees`
        (None: the network's price), its key named in the run's file first,
        where it is not held (one a process started again took up is asked
        once all the same, which gives it its call and its test and sends
        nothing again); a refusal at its estimate taken first (_refused); one
        that ended reverted or cancelled SENDS_OF_ONE_MAX times is asked no
        more."""
        run, window = self.run, self.run.windows.succeeded
        key = self._keys(window)[kind]
        status = run.sender.status(key)
        held = status is not None and status.state in sends.HELD
        if held and key in self.wanted:
            return
        if status is not None and status.state == sends.REFUSED and key in self.wanted:
            if self._refused(kind, status.reason, window):
                return
        if not held and self.ends.get(key, 0) >= sends.SENDS_OF_ONE_MAX:
            self._once(f"ended {kind}", f"Order {run.order_id}: its {kind} of order {window.predecessor} ended reverted "
                                        f"or cancelled {sends.SENDS_OF_ONE_MAX} times; it is not sent again")
            return
        if not run._keep(key):
            return
        self.wanted.add(key)
        self.counted.discard(key)
        call = run.chain.keeper_call(kind, run.windows.owner, self.reservation, window.predecessor, HANDOVER_MISSED)
        run.sender.want(key, call, kind, self._test(kind, window), fees=fees)
        if not held:
            price = "the network's price" if fees is None else f"most {fees['maxFeePerGas']} wei a gas"
            run.logger.info(f"Order {run.order_id}: its {kind} of order {window.predecessor} (reservation "
                            f"{self.reservation}) is asked of the queue as {key} at block {head.number}, at {price}")

    def _refused(self, kind, reason, window):
        """A refusal of the send of `kind` with `reason`, said once with the
        broker's text; whether nothing is asked at this look: the look ends
        (ENDING), a notice stands (NOTICED), the fail goes alone
        (NO_NOTICE); "not due", "notice required" and every other text are
        asked again."""
        run = self.run
        text = (f"Order {run.order_id}: the broker refused its {kind} of order {window.predecessor} "
                f"({shown(str(reason))})")
        if reason in ENDING:
            self._end(window, f"{text}; no notice or fail of it is sent again")
            return True
        if kind == NOTICE and reason == NOTICED:
            self.noticed = True
            self._once('noticed', f"{text}: a notice of it stands; its fail follows the count of the notice's wait")
            return True
        if kind == NOTICE and reason == NO_NOTICE:
            self.base_fee = False
            self._once('no notice', f"{text}; its fail is sent with no notice")
            return True
        self._once(f"refused {kind} {reason}", f"{text}; it is asked again at the next look")
        return False

    def _test(self, kind, window):
        """The queue's test of the send of `kind`: the fail's, reservationOf
        names the predecessor its current order no more; the notice's, the
        notice read by eth_call from the node is refused "order noticed"."""
        run = self.run
        owner = run.windows.owner

        def failed(block):
            try:
                r = run.chain.owner_view('reservationOf', block, owner, self.reservation)
            except ReadEnd:
                return None
            return not (r.hasOrder and int(r.currentOrder) == int(window.predecessor))

        def noticed(block):
            try:
                run.chain.client.simulate(NOTICE, self.reservation, window.predecessor, HANDOVER_MISSED,
                                          sender=run.sender.address, block=block, at=owner)
            except Refused as e:
                return True if e.reason == NOTICED else None
            except ReadEnd:
                return None
            return False
        return failed if kind == FAIL else noticed

    def _drop(self, window, kinds):
        for kind in kinds:
            self.run.sender.drop(self._keys(window)[kind])

    def _take_off(self, window):
        """A notice or a fail the queue holds waiting taken out, and one that
        is out taken off its nonce (sends.Sender.cancel)."""
        for key in self._keys(window).values():
            if not self.run.sender.drop(key):
                self.run.sender.cancel(key)

    def _explain(self, kind, found):
        """What the node reads after a reverted send of `kind`, said once:
        `found`. The broker's reason is not read."""
        if kind not in self.unexplained:
            return
        self.unexplained.discard(kind)
        window = self.run.windows.succeeded
        self.run.logger.info(f"Order {self.run.order_id}: its {kind} of order {window.predecessor} reverted, and the "
                             f"broker's reason is not read: {found}")

    def _closed(self, window, reservation):
        """The look's end where the reservation names no current order or
        another than the predecessor: said once with what it names, but
        where the node's own fail was read mined, which is said by itself
        (tick)."""
        current = f"order {reservation.currentOrder}" if reservation.hasOrder else "no order"
        self._explain(FAIL, f"reservation {self.reservation} names {current} its current order")
        if self._keys(window)[FAIL] in self.mined:
            self._end(window, None)
            return
        self._end(window, f"Order {self.run.order_id}: the window of order {window.predecessor} is closed: the broker "
                          f"names {current} the current order of reservation {self.reservation}; the node sends nothing "
                          f"more of it")

    def _end(self, window, text):
        """The look ends where neither a notice nor a fail applies any more:
        one waiting taken out, one out taken off its nonce (_take_off),
        `text` said (none for None)."""
        self.ended = True
        self._take_off(window)
        if text is not None:
            self.run.logger.info(text)

    def _where(self, status):
        return f"in block {status.block}" if status.receipt is not None else f"by block {status.block}"

    def _credit(self, status):
        """What the receipt of a send mined says of its credit: the token
        weis its KeeperRefunded of the node names; no credit where it names
        none (the source held none); not read where no receipt was read or
        the receipt is the queue file's, which holds no logs."""
        receipt = status.receipt
        if receipt is None:
            return "its credit is not read: no receipt was read"
        if 'logs' not in receipt:
            return "its credit is not read: its receipt is the queue file's, which holds no logs"
        owner = str(self.run.windows.owner).lower()
        broker = self.run.chain.client.contract_at('broker', owner)
        node = str(self.run.sender.address).lower()
        amounts = [int(log['args']['amountWei'])
                   for log in broker.events.KeeperRefunded().process_receipt(receipt, errors=DISCARD)
                   if str(log['address']).lower() == owner and str(log['args']['keeper']).lower() == node]
        if not amounts:
            return "its receipt names no credit: the source held none"
        return f"the broker credited {sum(amounts)} wei of the token to the node's wallet"

    def _once(self, topic, text):
        if topic not in self.said:
            self.said.add(topic)
            self.run.logger.info(text)
