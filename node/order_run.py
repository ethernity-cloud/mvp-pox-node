"""The run of one order once its enclaves are up: Run, its state as data,
its step one tick every TICK_SECONDS. pox-smart-contract-litvm
spec/agent-objects.json `start` and `bounds`, spec/handover.json `start`.

A tick looks at what each step needs, each read with its own try: a read
that gives no answer is no answer, and the step is looked at again at the
next tick. The store's objects every tick; the start object
(session.wallet.proof) whole within START_BOUND bytes and by its grammar
(start_object), and the start sent through the wallet's queue
(sends.Sender) once it is read, held by the order's gas wait alone
(gas_ledger.gas_wait_active); the order's status, orderTerminatedAt and
sessionOf every READ_SECONDS; the heartbeat every BEAT_SECONDS. Once the
start object is read, these ends alone leave the run: transaction.call in
the bucket, the end of the wait for it, and the order CLOSED or CANCELED on
the chain. Before it, the trustedzone's container is looked at every
CONTAINER_SECONDS: a trustedzone the CAS refused is started again for the
registry's next member while the start window lasts, and where no
trustedzone runs once the window has passed the run ends unstarted. The
securelock's container ends nothing."""
import re
import time
from collections import namedtuple

import sends
from gas_ledger import capped_fee_fields, gas_wait_active
from pox_client import ReadEnd

TICK_SECONDS = 5
CONTAINER_SECONDS = 10
READ_SECONDS = 60
BEAT_SECONDS = 60
# The objects the run reads and the most bytes it reads of each
# (agent-objects.json bounds: session.wallet.proof 1,024, transaction.call
# 256): an object above its bound is one not there.
START_OBJECT = 'session.wallet.proof'
START_BOUND = 1024
CALL_OBJECT = 'transaction.call'
CALL_BOUND = 256
# The start object's grammar (agent-objects.json start.grammar): "v1:", the
# order as a plain decimal of at most 20 digits, the task wallet as 0x and 40
# lower-case hex digits, and 1 to 256 bytes of attestation in lower-case hex.
START_GRAMMAR = re.compile(rb'v1:(0|[1-9][0-9]{0,19}):(0x[0-9a-f]{40}):((?:[0-9a-f]{2}){1,256})')
# The statuses of an order (_getOrder's status).
PROCESSING = 1
CLOSED = 2
CANCELED = 3
STATUS_NAMES = {0: 'OPEN', PROCESSING: 'PROCESSING', CLOSED: 'CLOSED', CANCELED: 'CANCELED'}

# How a run ended: `kind` one of CALL (transaction.call in the bucket),
# CLOSED_BY_CHAIN (the order CLOSED or CANCELED on the chain), WAIT_ENDED
# (the wait for transaction.call ended), UNSTARTED (no trustedzone runs once
# the start window has passed, and no start object was read); `text` its
# line.
End = namedtuple('End', 'kind text')
CALL = 'call'
CLOSED_BY_CHAIN = 'closed'
WAIT_ENDED = 'wait'
UNSTARTED = 'unstarted'
# What a look at the trustedzone's container answers: whether it runs, and
# whether the CAS refused it (utils.trustedzone_refused).
Trustedzone = namedtuple('Trustedzone', 'running refused')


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


class OrderChain:
    """The reads and the bound calls of one order's run: `client`
    (pox_client.PoxClient) for the PoX's views and the newest header, `pox`
    the PoX (a web3 contract) for the calls, `pricing` the pricing contract
    (read by its fields' names), `network` the config.NetworkConfig, whose
    fee fields and ceiling an EIP-1559 send takes. Each read raises ReadEnd
    where it gives no answer."""

    def __init__(self, client, pox, pricing, network, order_id, request_id):
        self.client = client
        self.pox = pox
        self.pricing = pricing
        self.network = network
        self.order_id = int(order_id)
        self.request_id = int(request_id)

    def head(self):
        return self.client.header()

    def view(self, name, block, *args):
        return self.client.view(name, *(args or (self.order_id,)), block=block)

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
        getDORequestImages session, the PoX's newest gas table."""
        cap = int(self.view('orderTerms', block).gasPriceCapWei)
        session = bool(self.view('getDORequestImages', block, self.request_id).session)
        return cap, session, self.client.gas_table(block)

    def fees(self, cap, priority):
        """The fee fields of an order's send: the capped fields of an
        EIP-1559 network under a cap above 0 (gas_ledger.capped_fee_fields,
        the operator's MAX_FEE_PER_GAS the ceiling), else None, the
        network's price."""
        network = self.network
        if not cap or not getattr(network, 'eip1559', False):
            return None
        ceiling = int(self.client.w3.to_wei(network.max_fee_per_gas, network.gas_price_measure))
        return capped_fee_fields(cap, priority, ceiling)[1]

    def start_call(self, wallet, attestation):
        return self.pox.functions.start(self.order_id, self.client.w3.to_checksum_address(wallet),
                                        bytes.fromhex(attestation[2:]))


class Run:
    """The run of order `order_id` whose bucket is `bucket` once its
    enclaves are up. `deadline` (the clock's value) ends its start window;
    `wait_end` (the clock's value) ends the wait for transaction.call.
    `chain` its OrderChain, `store(name, max_bytes)` a read of the bucket's
    object, (True, bytes) or (False, why), raising where the store gives no
    answer; `containers` with trustedzone() (a Trustedzone, raising where
    docker gives no answer), restart() (the trustedzone started again for
    the registry's next member, whether it was) and names_cas (whether the
    order's compose names a CAS); `sender` the wallet's queue
    (sends.Sender); `params(t)` the parameter set in force at time `t`;
    `heartbeat()` the heartbeat's tick; `clock` time.monotonic in the agent.
    `state` is the run's data: the order, its bucket, the start object read,
    the restarts for the next member and the end."""

    def __init__(self, order_id, bucket, deadline, wait_end, chain, store, containers, sender, params, logger,
                 heartbeat=None, clock=time.monotonic, state=None):
        self.chain = chain
        self.store = store
        self.containers = containers
        self.sender = sender
        self.params = params
        self.logger = logger
        self.heartbeat = heartbeat
        self.clock = clock
        self.deadline = deadline
        self.wait_end = wait_end
        self.state = state if state is not None else {
            'order': int(order_id), 'bucket': bucket, 'start': None, 'restarts': 0, 'end': None}
        self.order_id = self.state['order']
        self.facts = None
        self.session = None
        self.status = None
        self.terminated_at = None
        self.read_at = None
        self.looked_at = None
        self.beat_at = clock()
        self.said = {}

    @property
    def end(self):
        found = self.state['end']
        return None if found is None else End(*found)

    @property
    def start_key(self):
        return f"start:{self.order_id}"

    def tick(self):
        """One step of the run; its end, None while it goes on."""
        now = self.clock()
        if self.end is None:
            self._read_chain(now)
        if self.end is None:
            self._look_store()
        if self.end is None and self.state['start'] is not None:
            self._want_start()
        if self.end is None and self.state['start'] is None:
            self._look_trustedzone(now)
        if self.end is None and self.heartbeat is not None and now - self.beat_at >= BEAT_SECONDS:
            self.beat_at = now
            self.heartbeat()
        if self.end is None and now >= self.wait_end:
            self._ended(WAIT_ENDED, f"Order {self.order_id}: Task execution timed out")
        return self.end

    # ----------------------------------------------------------- the chain

    def _read_chain(self, now):
        """The order's status, orderTerminatedAt and sessionOf at the newest
        header, every READ_SECONDS; CLOSED or CANCELED ends the run."""
        if self.read_at is not None and now - self.read_at < READ_SECONDS:
            return
        try:
            head = self.chain.head()
            status = int(self.chain.view('_getOrder', head.number).status)
            self.terminated_at = int(self.chain.view('orderTerminatedAt', head.number))
            self.session = self.chain.view('sessionOf', head.number)
        except ReadEnd as e:
            self._say('chain', f"Order {self.order_id}: the order was not read ({e}); next tick")
            return
        self.read_at = now
        self.said.pop('chain', None)
        self.status = status
        if status in (CLOSED, CANCELED):
            try:
                outcome = int(self.chain.view('settlementOutcome', head.number))
            except ReadEnd:
                outcome = None
            self._ended(CLOSED_BY_CHAIN, f"Order {self.order_id}: the order is {STATUS_NAMES[status]} on the chain "
                                         f"(outcome {'not read' if outcome is None else outcome}); its run ends and "
                                         f"nothing is sent")

    # ----------------------------------------------------------- the store

    def _look_store(self):
        """transaction.call, which ends the run, and, while none was read, the
        start object, kept once read by its grammar."""
        try:
            found, data = self.store(CALL_OBJECT, CALL_BOUND)
            if found:
                self._ended(CALL, f"Order {self.order_id}: the enclave wrote its {CALL_OBJECT}")
                return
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

    # ----------------------------------------------------------- the sends

    def _order_facts(self):
        """The order's facts (OrderChain.facts) and the pricing's params, read
        once; None where a read gives no answer."""
        if self.facts is None:
            try:
                head = self.chain.head()
                self.facts = self.chain.facts(head.number) + (self.chain.pricing_params(),)
            except ReadEnd as e:
                self._say('facts', f"Order {self.order_id}: its terms were not read ({e}); next tick")
                return None
        return self.facts

    def _held(self, cap, pricing):
        """Whether the order's gas wait holds its sends now
        (gas_ledger.gas_wait_active, no order end before the start); True
        where the base fee is not read."""
        try:
            base_fee = self.chain.base_fee()
        except ReadEnd as e:
            self._say('gas wait', f"Order {self.order_id}: the gas wait was not read ({e}); next tick")
            return True
        held = gas_wait_active(base_fee, pricing, cap, time.time(), None)
        if held:
            self._say('gas wait', f"Order {self.order_id}: its sends wait: the base fee and the priority fee pass "
                                  f"its gas price cap of {cap} wei")
        return held

    def _want(self, key, call, kind, test):
        """Asks the queue for the send `key` of `kind`, its gas limit the
        newest gas table's figure for a plain task or a session request
        (sends.Table) and its fees the order's, where no gas wait holds it;
        its Status, None where it waits."""
        facts = self._order_facts()
        if facts is None:
            return None
        cap, session, table, pricing = facts
        status = self.sender.status(key)
        if status is not None and status.state in sends.HELD:
            return status
        if self._held(cap, pricing):
            return None
        params = self.params(time.time())
        return self.sender.want(key, call, kind, test, fees=self.chain.fees(cap, int(pricing.priorityFeeWei)),
                                gas=sends.Table(sends.table_figure(table, kind, session=session)),
                                percent=int(params.fullBlockPercent) if params is not None else 0)

    def _want_start(self):
        """The start sent while the chain records none: a send that ended
        (refused at its estimate among them) is asked again at the next tick
        while no start is recorded; a start of another task wallet stops it."""
        start = self.state['start']
        wallet = start['wallet']
        session = self.session
        if session is not None and int(session.startedAt):
            if str(session.taskWallet).lower() != wallet:
                self._say('start', f"Order {self.order_id}: a start of another task wallet "
                                   f"({session.taskWallet}) is recorded; its own is not sent")
            return
        status = self.sender.status(self.start_key)
        if status is not None and status.state == sends.MINED:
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

    # ----------------------------------------------------------- the containers

    def _look_trustedzone(self, now):
        """Every CONTAINER_SECONDS while no start object is read: a
        trustedzone the CAS refused is started again for the registry's next
        member while the start window lasts, where its compose names a CAS;
        once the window has passed, a trustedzone that does not run ends the
        run unstarted. Nothing is looked at of the securelock."""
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
        if now < self.deadline:
            if trustedzone.refused and self.containers.names_cas:
                self.state['restarts'] += 1
                started = self.containers.restart()
                self.logger.info(f"Order {self.order_id}: the trustedzone was refused by the CAS; it is "
                                 f"{'started again' if started else 'not started again'} for the registry's next "
                                 f"member ({self.state['restarts']})")
            return
        if not trustedzone.running:
            self._ended(UNSTARTED, f"Order {self.order_id}: Task execution failed, no trustedzone runs at the end of "
                                   f"its start window and no start object was read")

    # ----------------------------------------------------------- inside

    def _ended(self, kind, text):
        self.state['end'] = (kind, text)

    def _say(self, topic, text):
        """`text` logged once while it is what `topic` says."""
        if self.said.get(topic) != text:
            self.said[topic] = text
            self.logger.warning(text)
