"""The node's placement on a PoX 2.0 network: the pass over the DO requests
(Placement.pass_), from the newest down to the age limit (the network's
DO_REQUEST_MAX_AGE_SECONDS before the newest block's time; within_age), each
read at the pass's block and its four strings read once
(pox-smart-contract-litvm Ethernity20.sol _checkPlacement, _matchPrice;
Ethernity20Extension.sol rejectOrder; spec/runner-terms.json
rules.approval).

At a pass a request is of one of four kinds:
- OUT, out for good: cancelled, pinned to another node, refused for its
  strings, or one whose order with this node ended unapproved (rejected by
  its data owner or by the node). It stands in placement.json, a file of
  the PoX, until the age limit passes it, and is read no more.
- UNCOVERED, out while the offer stands: the node's offer does not cover
  it. It is judged again once the node holds another offer.
- NOT_NOW: everything else that keeps it, judged again at the next pass. A
  BOOKED request is judged again once an OrderRejected log names it: one
  eth_getLogs over the blocks the pass before did not read, up to
  RPC_REPLICA_LAG_BLOCKS below the pass's block.
- TAKEN: the PoX answers a placement of it on the node's offer by eth_call
  from the node at the pass's block.

An AVAILABLE request is checked in this order (Placement._check): pinned to
nobody or to this node (getDORequestImages); its trustedzone (metadata1
field 2) one the node runs; its strings CIDs in canonical text
(utils.request_cids) and its metadata3 naming suite 2 (utils.suite_of); the
offer covering it (matching.covers without the template: the resources,
the GFLOPS it asks and its ceiling, the enclave memory and the EPC); the
image registry's record of its image tree (imageDetails) holding a
certificate and naming metadata1 field 3 as its compose; no row bought (a
session, or relaysPerHour above 0 in doTerms) and not reserved; then the
placement's eth_call, which answers for the price and the escrow.

A refusal of the placement's eth_call is decided by the request's own
status, read at the same block, and then by its text (refusal_kind): a
request that is CANCELED is out for good and a BOOKED one waits for an
OrderRejected log, whatever the text; of an AVAILABLE request "node address
invalid" (pinned to another node) is out for good and the four resources
and "node above maxGflops" are out while the offer stands; every other text
("status must be available" of the node's own offer among them) and a
refusal without one is not now."""
import json
from collections import namedtuple

import matching
import node_record
from constants import RPC_REPLICA_LAG_BLOCKS
from pox_client import ReadEnd, Refused
from utils import block_ranges, request_cids, suite_of, write_beside

# The states of a DO request (getDORequestStamp's status) and of an order
# (_getOrder's status).
AVAILABLE = 0
BOOKED = 1
CANCELED = 2
ORDER_OPEN = 0
ORDER_PROCESSING = 1
ORDER_CLOSED = 2
ORDER_CANCELED = 3
ZERO_ADDRESS = '0x' + '00' * 20

# The kinds of a request at a pass.
OUT = 'out for good'
UNCOVERED = 'out while the offer stands'
NOT_NOW = 'not now'
TAKEN = 'taken up'
# The refusals of a placement (_checkPlacement's and _matchPrice's texts) that
# decide another kind than NOT_NOW for an AVAILABLE request.
REFUSAL_KINDS = {
    "node address invalid": OUT,
    "cpu core number exceeded": UNCOVERED,
    "memory size exceeded": UNCOVERED,
    "storage size exceeded": UNCOVERED,
    "bandwidth size exceeded": UNCOVERED,
    "node above maxGflops": UNCOVERED,
}

# What a pass found: its block's header (pox_client.Header), the offer it
# judged the requests on and the requests it took up, the newest first.
Pass = namedtuple('Pass', 'head offer taken')
# What a request holds that does not change, read once: its getDORequestImages
# answer, its strings (pox_client.RequestStrings), its doTerms and its
# doStamp.
Facts = namedtuple('Facts', 'images strings terms stamp')
# The suite a request's metadata3 names (utils.suite_of) for the members to
# take it as well formed (spec/verdict-word.json memberRecords.wellFormed).
SUITE = 2


def offer_period(offer_id, offered):
    """The matching.Period whose fields matching.covers reads of the offer
    `offer_id` whose offerOf answer is `offered`: its resources word's
    fields."""
    fields = node_record.fields_of(offered.resources)
    return matching.Period(0, 0, 0, 0, 0, int(offer_id), fields['cpu'], fields['memGB'], fields['storageGB'],
                           fields['bandwidthMbps'], fields['gflops'], fields['enclaveGiB'], int(offered.templates),
                           int(offered.tipPerCuHourWei), 0, fields['epcUnits'])


def request_demand(request_id, stamp, facts):
    """The matching.Request whose fields matching.covers reads of a request:
    its stamp's resources, the GFLOPS it asks and its ceiling (doTerms'
    maxGflops, matching.need_gflops) and its minimum EPC (doStamp)."""
    need, ceil = matching.need_gflops(facts.terms.maxGflops)
    return matching.Request(int(request_id), b'', int(stamp.cpuCores), int(stamp.ramMemoryGB), int(stamp.storageGB),
                            int(stamp.bandwidthMbps), need, ceil, int(stamp.durationSec) // 3600, 0, 0, b'', False,
                            None, int(facts.stamp.epcUnits))


def within_age(created_at, now, max_age):
    """Whether a request created at `created_at` is within `max_age` seconds
    of the time `now` (the newest block's)."""
    return int(created_at) >= int(now) - int(max_age)


def refusal_kind(reason, status):
    """The kind of a request whose placement the PoX refused with `reason`
    (a text, a custom error as Name(arguments), or None), the request's own
    status being `status` at the block of the refusal: OUT for a CANCELED
    request, BOOKED for a BOOKED one, else REFUSAL_KINDS' kind of the text,
    NOT_NOW for any other."""
    if int(status) == CANCELED:
        return OUT
    if int(status) == BOOKED:
        return BOOKED
    return REFUSAL_KINDS.get(reason, NOT_NOW)


class PlacementFile:
    """placement.json of the PoX `pox`: {pox, out}: the requests out for
    good, {id: [createdAt, why]}. An absent file, one that does not read or
    one of another PoX is a file of none."""

    def __init__(self, path, pox):
        self.path = str(path)
        self.pox = str(pox).lower()
        self.out = self._load()

    def _load(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                held = json.load(f)
            if str(held['pox']).lower() != self.pox:
                raise ValueError('another PoX')
            return {int(i): (int(at), str(why)) for i, (at, why) in held['out'].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def put(self, request_id, created_at, why):
        self.out[int(request_id)] = (int(created_at), str(why))
        self._write()

    def forget_before(self, limit):
        """Forgets the requests created before `limit`."""
        old = [i for i, (at, _) in self.out.items() if at < int(limit)]
        if old:
            for i in old:
                del self.out[i]
            self._write()

    def _write(self):
        write_beside(self.path, json.dumps({'pox': self.pox,
                                            'out': {str(i): [at, why] for i, (at, why) in self.out.items()}}))


class Placement:
    """The placement of the node `node` on one network: the reads of
    `client` (pox_client.PoxClient), the sends of `sender` (sends.Sender),
    whose last send mined to the PoX at `pox_address` a pass reads at or
    past, placement.json `file` (PlacementFile), `max_age` the network's
    do_request_max_age_seconds, `logs_chunk` its logs_chunk_blocks,
    `offer()` the offer the node keeps (matching_node.Offer, None for none),
    `params(t)` the parameter set in force at time `t`
    (matching_node.MatchingNode.params), `trustedzone(metadata1)` why the
    node does not run the trustedzone a request names, (kind, why), None
    where it runs it, and `registry` the image registry (a web3 contract
    under image_registry.abi)."""

    def __init__(self, node, client, sender, pox_address, file, logger, max_age, logs_chunk, offer, params,
                 trustedzone, registry):
        self.node = str(node).lower()
        self.client = client
        self.sender = sender
        self.pox_address = pox_address
        self.file = file
        self.logger = logger
        self.max_age = int(max_age)
        self.logs_chunk = int(logs_chunk)
        self.offer = offer
        self.params = params
        self.trustedzone = trustedzone
        self.registry = registry
        self.facts = {}
        self.booked = {}
        self.uncovered = {}
        self.uncovered_offer = None
        self.scanned = None
        self.said = {}

    # ------------------------------------------------------------ a tick

    def tick(self, holding=()):
        """One call of the idle loop, `holding` the reasons the node takes no
        order: a pass, which judges no request up to its placement while a
        reason stands. Returns the Pass (None for none)."""
        return self.pass_(placing=not holding)

    # ------------------------------------------------------------ a pass

    def pass_(self, placing=True):
        """One pass at the newest block at or past the node's last send to
        the PoX mined: the OrderRejected logs since the pass before, then
        the requests from the newest down to the age limit, each judged
        (_judge) unless it is out or BOOKED; a request is judged up to the
        placement's eth_call only where `placing` and the parameter set in
        force at the block's time serves its requests without claims (a set
        with claims said). Returns the Pass, None where a read of the pass
        gave no answer or the node keeps no offer (said)."""
        offer = self.offer()
        if offer is None:
            self._say('pass', None, "No placement: the node keeps no offer")
            return None
        try:
            seen = self.sender.last_mined(self.pox_address)
            head = self.client.at_or_past(seen) if seen else self.client.header()
            block = head.number
            self._rejections(block)
            count = int(self.client.view('_getDORequestsCount', block=block))
            period = offer_period(offer.dp_request_id, self.client.view('offerOf', offer.dp_request_id, block=block))
        except ReadEnd as e:
            self._say('pass', None, f"No placement this pass: a read gave no answer ({e})")
            return None
        self.said.pop('pass', None)
        params = self.params(head.timestamp)
        if params is not None and params.claims:
            self._say('claims', None, "The parameter set in force serves its requests by claims: the node places no "
                                      "order on this network")
            placing = False
        else:
            self.said.pop('claims', None)
        if self.uncovered_offer != offer.dp_request_id:
            self.uncovered, self.uncovered_offer = {}, offer.dp_request_id
        limit = int(head.timestamp) - self.max_age
        self.file.forget_before(limit)
        taken, seen_ids = [], set()
        for request_id in range(count - 1, -1, -1):
            created = self._created(request_id)
            stamp = None
            if created is None:
                try:
                    stamp = self.client.view('getDORequestStamp', request_id, block=block)
                except ReadEnd as e:
                    self._say(request_id, NOT_NOW, f"its stamp was not read ({e})")
                    seen_ids.add(request_id)
                    continue
                created = int(stamp.createdAt)
            if not within_age(created, head.timestamp, self.max_age):
                break
            seen_ids.add(request_id)
            if stamp is None:
                continue
            kind, why = self._judge(request_id, stamp, period, block, placing)
            self._settle(request_id, created, kind, why)
            if kind == TAKEN:
                taken.append(request_id)
        self._forget_unseen(seen_ids)
        return Pass(head, offer, taken)

    def _created(self, request_id):
        """The createdAt of a request this pass reads no stamp of: one out
        for good, out while the offer stands or BOOKED; None for any
        other."""
        if request_id in self.file.out:
            return self.file.out[request_id][0]
        if request_id in self.uncovered:
            return self.uncovered[request_id]
        return self.booked.get(request_id)

    def _settle(self, request_id, created, kind, why):
        """Keeps the request's kind: OUT in placement.json, UNCOVERED for the
        offer, BOOKED until an OrderRejected log names it; said where it
        changed."""
        if kind == OUT:
            self.file.put(request_id, created, why)
            self.facts.pop(request_id, None)
        elif kind == UNCOVERED:
            self.uncovered[request_id] = created
        elif kind == BOOKED:
            self.booked[request_id] = created
        self._say(request_id, NOT_NOW if kind == BOOKED else kind, why)

    def _forget_unseen(self, seen_ids):
        """Forgets what the pass did not reach: the requests past the age
        limit."""
        for kept in (self.facts, self.booked, self.uncovered):
            for request_id in [i for i in kept if i not in seen_ids]:
                del kept[request_id]
        for request_id in [i for i in self.said if isinstance(i, int) and i not in seen_ids]:
            del self.said[request_id]

    def _rejections(self, block):
        """The OrderRejected logs over the blocks after the last read, up to
        RPC_REPLICA_LAG_BLOCKS below `block`, one eth_getLogs a
        logs_chunk_blocks range: a BOOKED request one names is judged again
        at this pass, or is out for good where the order was this node's.
        The first pass reads none and starts from `block`, whose statuses it
        reads."""
        if self.scanned is None:
            self.scanned = int(block)
            return
        last = int(block) - RPC_REPLICA_LAG_BLOCKS
        for first, stop in block_ranges(self.scanned + 1, last, self.logs_chunk):
            for log in self.client.rejections(first, stop):
                self._rejected(int(log['orderId']), int(log['doRequestId']), block)
            self.scanned = stop

    def _rejected(self, order_id, request_id, block):
        if request_id not in self.booked:
            return
        order = self.client.view('_getOrder', order_id, block=block)
        created = self.booked.pop(request_id)
        if str(order.dproc).lower() == self.node:
            self._settle(request_id, created, OUT, f"its order {order_id} with this node ended unapproved")

    # ------------------------------------------------------------ a request

    def _facts(self, request_id, block):
        facts = self.facts.get(request_id)
        if facts is None:
            images = self.client.view('getDORequestImages', request_id, block=block)
            strings = self.client.request_strings(request_id, block)
            terms = self.client.view('doTerms', request_id, block=block)
            stamp = self.client.view('doStamp', request_id, block=block)
            facts = self.facts[request_id] = Facts(images, strings, terms, stamp)
        return facts

    def _judge(self, request_id, stamp, period, block, placing):
        """(kind, why) of an AVAILABLE, CANCELED or BOOKED request whose stamp
        at `block` is `stamp`, judged on the node's offer `period`
        (offer_period): its status, its check (_check), and, where
        `placing`, the placement's eth_call at `block`. A read that gives no
        answer is not now."""
        status = int(stamp.status)
        if status == CANCELED:
            return OUT, "it is cancelled"
        if status == BOOKED:
            return BOOKED, "it is BOOKED; judged again once an OrderRejected log names it"
        offer_id = period.dp_request_id
        try:
            found = self._check(request_id, stamp, period, block)
        except ReadEnd as e:
            return NOT_NOW, f"a read gave no answer ({e})"
        if found is not None:
            return found
        if not placing:
            return NOT_NOW, "the node takes no order now"
        try:
            self.client.simulate('_placeOrder', request_id, offer_id, sender=self.node, block=block)
        except Refused as refused:
            kind = refusal_kind(refused.reason, status)
            return kind, f"the PoX refuses its placement on offer {offer_id} ({refused.reason})"
        except ReadEnd as e:
            return NOT_NOW, f"a read gave no answer ({e})"
        return TAKEN, f"the PoX takes its placement on offer {offer_id}"

    def _check(self, request_id, stamp, period, block):
        """(kind, why) of the first step an AVAILABLE request does not pass,
        in this order; None where it passes them all: pinned to nobody or to
        this node; its trustedzone run here; its strings (request_cids) and
        its metadata3's suite SUITE; the offer covering it (matching.covers
        without the template); its image tree registered with a certificate
        and metadata1 field 3 as its compose; no row bought and not
        reserved."""
        facts = self._facts(request_id, block)
        pinned = str(facts.images.pinnedNode).lower()
        if pinned != ZERO_ADDRESS and pinned != self.node:
            return OUT, f"it is pinned to node {facts.images.pinnedNode}"
        refused = self.trustedzone(facts.strings.metadata1)
        if refused is not None:
            return refused
        cids, refusal = request_cids(facts.strings)
        if refusal:
            return OUT, refusal
        suite, _ = suite_of(facts.strings.metadata3)
        if suite != SUITE:
            return OUT, f"its input metadata (metadata3) names suite {suite}, not suite {SUITE}"
        if not matching.covers(request_demand(request_id, stamp, facts), period, with_template=False):
            return UNCOVERED, f"offer {period.dp_request_id} does not cover it"
        record = self._image_record(cids.tree, block)
        if record is None:
            return NOT_NOW, "the image registry gave no answer for its image tree"
        if not record['certPublicKey']:
            return NOT_NOW, "its image tree (metadata1 field 1) is not registered with a certificate"
        if record['dockerComposeHash'] != cids.compose:
            return OUT, "the image registry names another compose of its image tree than metadata1 field 3"
        if facts.images.session or int(facts.terms.relaysPerHour) > 0:
            return NOT_NOW, "it buys rows (a session, or a task that saves): this agent places no order on it"
        if facts.terms.reserved:
            return NOT_NOW, "it is reserved: the reservation broker places its orders"
        return None

    def _image_record(self, tree, block):
        """The image registry's record of the image tree `tree` at `block`
        (imageDetails), {name: value} by the ABI's output names; None where
        the registry gave no answer."""
        call = self.registry.functions.imageDetails(tree)
        try:
            answer = call.call(block_identifier=int(block))
        except Exception as e:
            self.logger.debug(f"The image registry gave no record of {tree} ({e})")
            return None
        return dict(zip([o['name'] for o in call.abi['outputs']], answer))

    def _say(self, topic, kind, why):
        """Logs the request's kind and why where they are not the last said
        of `topic` (a request's id, or 'pass')."""
        text = why if kind is None else f"DO request {topic}: {kind}: {why}"
        if self.said.get(topic) != text:
            self.said[topic] = text
            self.logger.info(text)
