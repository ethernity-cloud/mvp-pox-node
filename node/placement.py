"""The node's placement on a PoX 2.0 network: the pass over the DO requests
(Placement.pass_), from the newest down to the age limit (the network's
DO_REQUEST_MAX_AGE_SECONDS before the newest block's time; within_age), each
read at the pass's block and its four strings read once
(pox-smart-contract-litvm Ethernity20.sol _checkPlacement, _matchPrice;
Ethernity20Extension.sol rejectOrder; spec/runner-terms.json
rules.approval).

At a pass a request is of one of four kinds:
- OUT, out for good: cancelled, pinned to another node, refused for its
  strings, or one whose order with this node is CANCELED (rejected by its
  data owner or by the node, or expired). It stands in placement.json, a
  file of the PoX, until the age limit passes it, and is read no more.
- UNCOVERED, out while the offer stands: the node's offer does not cover
  it. It is judged again once the node holds another offer.
- NOT_NOW: everything else that keeps it, judged again at the next pass. A
  BOOKED request is judged again once an OrderRejected log names it: one
  eth_getLogs over the blocks the pass before did not read, up to
  RPC_REPLICA_LAG_BLOCKS below the pass's block.
- TAKEN: the PoX answers a placement of it on the node's offer by eth_call
  from the node at the pass's block.

An AVAILABLE request a text of whose strings is no UTF-8 is out for good; of
one whose strings are read these are checked in this order
(Placement._check): pinned to nobody or to this node (getDORequestImages); its trustedzone (metadata1
field 2) one the node runs; its strings CIDs in canonical text
(utils.request_cids) and its metadata3 naming suite 2 (utils.suite_of); the
offer covering it (matching.covers without the template: the resources,
the GFLOPS it asks and its ceiling, the enclave memory and the EPC); its
data owner's declined orders of the last 24 h fewer than two (below);
nothing that keeps the node off its image tree, whether the tree is held or
not (Images.kept_off): an order of it run without its securelock within
REFUSED_BUILD_SECONDS, no run of it on the node having started one since,
or, known since the tree was held, a certified build in it whose
trustedzone the CAS of every member asked refused in an order's run within
REFUSED_BUILD_SECONDS, no integration test of that build passed since, or
whose compose is outside the form; the
image registry's record of its image tree (imageDetails) holding a
certificate and naming metadata1 field 3 as its compose; not reserved (a
request that buys rows, a session or relaysPerHour above 0 in doTerms, is
placed as any other). It goes no further while a reason to take no order
stands, nor, while an acceptance of a hand-over of the node stands in the
process, where the order's result deadline (its hours and the pricing's
epochSeconds from the pass's time) is after the successor's due moment
(held_back); then the placement's eth_call at the pass's block answers for
the price and the escrow. Only of a request the PoX takes so is its stored
challenge (metadata1 field 4) asked for: it is held before the node places,
fetched as an order's run fetches it and held to the form the members take
as a stored challenge by every test that needs no key (Challenges,
utils.order_challenge); one that fails makes the request out for good, and
one not fetched is asked for again. Only once it is held is anything of the
request's image named or asked for: its compose and its image tree are held
(Images) before the node places on it, fetched by a thread of their own
outside the task slot, one image at a time, while the passes go on, no tree
while the free disk is under the agent's floor nor a further one while
IMAGE_TREES_UNPLACED_MAX stand for requests the node has not placed on and
requests the last pass that could place found taken name each, its certified
build known, that build's compose held and the last pull of its images not
ended at its bound (Images._room); a compose outside the form, and a compose
or tree whose content the node refuses or that passes its bound in bytes,
make the request out for good. Once its tree is held, the certified build of its
trustedzone (metadata1 field 2) whose image the tree holds is found in the
image registry's list and that build's compose fetched
(Images._certified, certified_builds.py): a tree that holds none of the
list's makes the request out for good, and while a build of the list or that
compose is not read the request is not now. A request whose image is held is
taken up before a newer one whose image is not.

The node places one order at a time (Placement.tick): no placement while a
reason to take no order stands; the task slot tried, not waited for, and
held until the order's end; under it, before the send is asked, docker made
to hold an image for every reference of the enclaves of the request's
compose (_ask_placement, Images.pull), so that the order's start pulls nothing:
where it refuses one the image's requests are out for good, where the pull
fails otherwise they are not now, and no placement is sent of them;
_placeOrder sent through the wallet's queue
(sends.Sender), its order's id from the receipt, else read past its block;
an OPEN order looked at each tick and rejected (rejectOrder) from its
placement plus the start time-out frozen on it by the newest block's time,
its status deciding what follows: PROCESSING runs, CANCELED makes its
request out for good and frees the slot. A request pinned to this node is
approved by its placement. The placement in flight and the order held
stand in placement.json, and at the process's start an OPEN order of the
node takes the slot by the same clock, and a PROCESSING one takes it and
runs. An order the chain holds CLOSED or CANCELED then whose run file holds
no end has its run gone on to its end before the slot is free. Where others place orders on the node's offer (standing.others_place:
an offer that accepts reserved orders, a set with claims), each tick that
holds neither a placement nor an order looks for an order of the node
another party placed (ordersOfNode, _getOrder of its last order) and holds
it as one found at the process's start: a reserved order, PROCESSING at its
placement, runs at the next look, and the node sends no approval and no
reject of it.

While nothing of a placement's send is signed (it waits in the queue, or the
queue holds none of its key, as after a restart of the process) its request
is judged again at each tick (_look_placing): a reason to take no order, the
request's age by the head's time, and held_back for its hours; where one of
them stops it the waiting send is taken out of the queue, the placement
forgotten and the slot given back, and the next pass judges the request. A
send signed is left to its end, and where the queue holds none of the key
the node's last order is read first: one on the placement's request and
offer is held.

placement.json keeps by data owner the times, by the head's, at which orders
of the node on its requests ended declined, each read CANCELED with the
settlementOutcome OUTCOME_REJECTED: the time at which the node asked its
reject, and where it asked none the time at which it read it so. An order
that ended CANCELED with another outcome is not counted. A request whose data owner has DECLINED_MAX of them within
LAPSED_SECONDS is not now, before anything of it is fetched (_check).

A refusal of the placement's eth_call is decided by the request's own
status, read at the same block, and then by its text (refusal_kind): a
request that is CANCELED is out for good and a BOOKED one waits for an
OrderRejected log, whatever the text; of an AVAILABLE request "node address
invalid" (pinned to another node) is out for good and the four resources
and "node above maxGflops" are out while the offer stands; every other text
("status must be available" of the node's own offer among them) and a
refusal without one is not now."""
import json
import math
import threading
import time
from collections import namedtuple

from web3.logs import DISCARD

import matching
import node_record
import sends
from certified_builds import BUILD_AGAIN_SECONDS, NoBuild, NotRead
from constants import ORDER_FETCH_SECONDS, OUTCOMES, RPC_REPLICA_LAG_BLOCKS
from pox_client import NotText, ReadEnd, Refused
from utils import (ArchiveRefused, BoundReached, DeadlinePassed, OtherBytes, block_ranges, request_cids,
                   requested_trustedzone, suite_of, write_beside)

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
# answer, its strings (pox_client.RequestStrings), its doTerms, its doStamp
# and the address of its data owner (_getDORequest), in lower case.
Facts = namedtuple('Facts', 'images strings terms stamp owner')
# settlementOutcome of an order rejected while it was OPEN, by its data owner
# or by the node (Ethernity20Extension.sol rejectOrder). An order is OPEN from
# the node's own placement alone: any other placement approves it.
OUTCOME_REJECTED = 4
# The declined orders of one data owner within LAPSED_SECONDS from which the
# node places on no further request of it (Placement._check), and how long a
# declined order counts, in seconds: chosen values.
DECLINED_MAX = 2
LAPSED_SECONDS = 86400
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


def image_record(registry, tree, block, table='imageDetails'):
    """The image registry `registry`'s record of the image tree `tree` at
    `block` in `table` (imageDetails, trustedZoneImageDetails), {name: value}
    by the ABI's output names; raises where the registry gives no answer."""
    call = getattr(registry.functions, table)(tree)
    answer = call.call(block_identifier=block)
    return dict(zip([o['name'] for o in call.abi['outputs']], answer))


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
    """placement.json of the PoX `pox`: {pox, out, placing, order,
    declined}: the
    requests out for good, {id: [createdAt, why]}; the placement whose send
    was asked for and whose order is not known yet, {request, offer, key,
    created, seconds (the request's durationSec)}, None for none; the order
    of the node the placement holds, {id, request, created}, None for none,
    with `rejectAt`, the head's time at which the node asked its reject, once
    it did; and by data owner, in lower case, the times at which orders of
    the node on its requests ended declined, {owner: [time]}. Each is written
    before the step it names. A file without `declined` holds none, and one
    whose placement holds no `seconds` reads. An absent file, one that does
    not read or one of another PoX is a file of none."""

    def __init__(self, path, pox):
        self.path = str(path)
        self.pox = str(pox).lower()
        self.out, self.placing, self.order, self.declined = self._load()

    def _load(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                held = json.load(f)
            if str(held['pox']).lower() != self.pox:
                raise ValueError('another PoX')
            out = {int(i): (int(at), str(why)) for i, (at, why) in held['out'].items()}
            placing, order = held.get('placing'), held.get('order')
            declined = {str(owner): [int(at) for at in times] for owner, times in held.get('declined', {}).items()}
            return (out, None if placing is None else dict(placing), None if order is None else dict(order), declined)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}, None, None, {}

    def put(self, request_id, created_at, why):
        self.out[int(request_id)] = (int(created_at), str(why))
        self._write()

    def hold(self, placing=None, order=None):
        """Writes the placement in flight and the order held."""
        self.placing, self.order = placing, order
        self._write()

    def end_declined(self, owner, at):
        """The order held ended declined by the data owner `owner` or for
        want of its approval, counted for it at the time `at`: written with
        the order taken out, in one write."""
        self.declined.setdefault(str(owner).lower(), []).append(int(at))
        self.hold()

    def forget_before(self, limit, declined):
        """Forgets the requests created before `limit` and the declined
        orders of times up to `declined`."""
        out = {i: held for i, held in self.out.items() if held[0] >= int(limit)}
        kept = {owner: [at for at in times if at > int(declined)] for owner, times in self.declined.items()}
        kept = {owner: times for owner, times in kept.items() if times}
        if out != self.out or kept != self.declined:
            self.out, self.declined = out, kept
            self._write()

    def _write(self):
        write_beside(self.path, json.dumps({'pox': self.pox,
                                            'out': {str(i): [at, why] for i, (at, why) in self.out.items()},
                                            'placing': self.placing, 'order': self.order,
                                            'declined': self.declined}))


# The states of an image (Images.state), and of a challenge
# (Challenges.state) alike: its compose and its tree held, the
# compose in the form, and the certified build its tree holds known, with its
# compose; asked for, or being fetched; refused (a compose outside
# the form, content the node refuses, a bound in bytes passed, a tree that
# holds no certified build, an image docker
# refuses); and, kept with the time from which it is asked for again, an
# image whose fetch ended without it or was not made, whose certified build or
# its compose is not read, or whose images docker does not hold after a pull
# (Images.pull).
HELD = 'held'
WANTED = 'wanted'
REFUSED = 'refused'
AGAIN = 'again'
# What a held image is: the values of the request's compose and of the compose
# of the certified build its tree holds (compose_form.ComposeValues), and that
# build (certified_builds.Build).
HeldImage = namedtuple('HeldImage', 'request certified build')
# What the pull of an image's docker images (Images.attach) ends with beside
# HELD, REFUSED and AGAIN: ended at its bound; and put off, docker not asked
# while the free disk is short, or given up for an order of the node that
# appeared.
BOUND = 'bound'
PUT_OFF = 'put off'
# How long after a fetch of an image that ended without it (no answer, its
# deadline), or that was not made (Images._room), the image is asked for
# again, in seconds; a chosen value.
IMAGE_AGAIN_SECONDS = 300
# The longest wait after pulls of an image that each ended at its bound
# (Images.pull), which begins at IMAGE_AGAIN_SECONDS and doubles, in seconds:
# a chosen value.
PULL_AGAIN_MAX_SECONDS = 4 * 3600
# How long the refusal of a certified build by the members keeps the node off
# the image trees that hold it (Images.refused_by_members), and a securelock
# that did not start off its image tree (Images.ran_without_securelock), in
# seconds: a chosen value.
REFUSED_BUILD_SECONDS = 86400
# The most image trees that stand fetched for requests the node holds no
# placement and no order of (Images._room), a chosen value: five extracted
# trees of ORDER_TREE_MAX_BYTES are 10 GiB of directories.
IMAGE_TREES_UNPLACED_MAX = 5


class Images:
    """The images of one network the node holds before it places: each a
    request's compose (metadata1 field 3) and image tree (metadata1 field
    1), fetched one image at a time on a thread of its own, one asked ahead
    (a hand-over's the node may accept: state) before the others, the oldest
    asked first, each fetch of an image within ORDER_FETCH_SECONDS, through
    what the newest handle attached (attach); and, once its tree is held, the
    certified build of the request's trustedzone (metadata1 field 2) the tree
    holds, with that build's compose (_certified). No tree is fetched while
    the free disk is short, nor one of a request while
    IMAGE_TREES_UNPLACED_MAX trees stand for requests the node has not placed
    on that requests of the last pass name (_room). While no image is asked
    for, the thread reads the certified builds of the names asked for
    (look_at_builds). `clock` is time.monotonic in the agent."""

    def __init__(self, logger, clock=time.monotonic):
        self.logger = logger
        self.clock = clock
        self.lock = threading.Lock()
        self.wanted = []
        self.known = {}
        self.thread = None
        # The trees the requests the PoX took at the last pass that could
        # place name (passed) with those
        # asked for since, None before the first pass ended; the tree being
        # removed (_room), None for none; and why each image waits, as last
        # said (_waits).
        self.named = None
        self.leaving = None
        self.said = {}
        # The clock at the last ask of each tree ahead of the requests'
        # (state).
        self.ahead = {}
        # The images whose last pull did not end with docker holding them,
        # {image: [the clock at the first pull docker refused, None for none;
        # the wait after the last one that ended at its bound, 0 where the
        # last ended otherwise]} (_not_pulled).
        self.unpulled = {}
        # The image trees whose securelock's container did not start for an
        # order of the node, {tree: (the order, the clock at which that
        # counts no more)} (ran_without_securelock).
        self.without_securelock = {}
        # The certified builds whose trustedzone the CAS of every member
        # asked refused in an order's run, by their image tree, {tree: (the
        # order, the clock at which the refusal counts no more)}
        # (refused_by_members).
        self.refused_builds = {}
        # The trustedzone names whose certified builds are to be read
        # (look_at_builds), and the composes of certified builds that are
        # outside the form, by their CID (_certified).
        self.looks = []
        self.unfit = set()
        # Of each image tree kept off for the certified build it holds, that
        # build, by the tree and the trustedzone's name (kept_off).
        self.kept_trees = {}
        # What each image that waits with its tree held lacks, for which its
        # tree leaves for another request's: its certified build not known,
        # that build's compose not held (_certified), or its last pull ended
        # at its bound (_not_pulled); and the clock before which no image of a
        # tree that left so is asked for again, by the tree (_room).
        self.lacking = {}
        self.rests = {}
        # How many builds of the registry's list each image tree refused for
        # holding none of them was compared with, by the tree and the
        # trustedzone's name (_certified), and the newest block a pass judged
        # requests at (judging).
        self.compared = {}
        self.judged = 0
        self.fetch_compose = self.read_compose = self.fetch_tree = self.tree_held = None
        self.disk_short = self.unplaced_trees = self.remove_tree = self.pull_images = self.builds = None

    def attach(self, fetch_compose, read_compose, fetch_tree, tree_held, disk_short, unplaced_trees, remove_tree,
               pull_images, builds):
        """What a handle fetches and reads with: `fetch_compose(cid,
        deadline)` and `fetch_tree(cid, deadline)` answer whether they
        fetched it (utils.ArchiveRefused, utils.BoundReached and
        utils.DeadlinePassed raised through); `read_compose(cid)` the
        compose stored as `cid`, (compose_form.ComposeValues, None), (None,
        why) for one outside the form, None where no stored file gives the
        CID; `tree_held(cid)` whether the tree is held; `disk_short()` why
        the free disk takes no further image, None where it does;
        `unplaced_trees()` the trees that stand for requests the node holds no
        placement and no order of, the oldest first, raising where a read of
        the others gives no answer; `remove_tree(cid)` removes one;
        `pull_images(tree, values)` has docker hold an image for every
        reference of the enclaves of the compose values `values`, the las
        aside, which runs on a tested one: (HELD, whether anything was
        pulled), (REFUSED, why) where docker refuses one, (BOUND, why),
        (PUT_OFF, why) or, for any other end, (AGAIN, why); `builds` the
        certified builds of the network's trustedzones
        (certified_builds.CertifiedBuilds)."""
        with self.lock:
            self.fetch_compose, self.read_compose = fetch_compose, read_compose
            self.fetch_tree, self.tree_held = fetch_tree, tree_held
            self.disk_short, self.unplaced_trees, self.remove_tree = disk_short, unplaced_trees, remove_tree
            self.pull_images, self.builds = pull_images, builds

    def look_at_builds(self, names):
        """Asks for the certified builds of the trustedzones `names`: the
        registry's list of each read on and each build not read yet read
        (CertifiedBuilds.look), one at a time while no image is asked for, so
        that a request whose tree holds one waits for no read of it."""
        with self.lock:
            self.looks += [name for name in names if name not in self.looks]
            self._begin()

    def _begin(self):
        """Starts the thread where it does not run and something is asked
        for."""
        if (self.wanted or self.looks) and (self.thread is None or not self.thread.is_alive()):
            self.thread = threading.Thread(target=self._work, name='images', daemon=True)
            self.thread.start()

    def judging(self, block):
        """A pass judges its requests at `block`: what the image registry
        lists is read at no block before it from then on."""
        self.judged = max(self.judged, int(block))

    def passed(self, named):
        """A pass over the requests ended: the trees `named` its requests
        name are the ones no fetch's room is made from (_room)."""
        with self.lock:
            self.named = set(named)

    def _stands(self, tree):
        return tree != self.leaving and self.tree_held(tree)

    def _is_ahead(self, tree):
        """Whether the image of `tree` was asked ahead of the requests' within
        IMAGE_AGAIN_SECONDS (state)."""
        at = self.ahead.get(tree)
        return at is not None and self.clock() < at + IMAGE_AGAIN_SECONDS

    def _held_now(self, tree, compose, trustedzone):
        """The HeldImage of an image of which nothing is to be fetched or
        found: its compose stored and in the form, its tree held, the
        certified build the tree holds known (CertifiedBuilds.held) and that
        build's compose stored and in the form; None otherwise."""
        read = self.read_compose(compose)
        if read is None or read[1] is not None or not self._stands(tree):
            return None
        build = self.builds.held(tree, trustedzone)
        certified = None if build is None else self.read_compose(build.compose)
        if certified is None or certified[1] is not None:
            return None
        return HeldImage(read[0], certified[0], build)

    def state(self, tree, compose, trustedzone, ahead=False):
        """(state, what) of the image (tree, compose) of a request whose
        trustedzone is `trustedzone`: (HELD, its HeldImage), (REFUSED, why),
        else (WANTED, None), the image asked for where it is not: first,
        again once the wait after a fetch that ended without it or was not
        made, or after a pull that did not end with docker holding its images,
        is over (_again, _waits), again where a tree held is no longer (one
        that left for what its images lacked, once its rest is over: _room),
        or where the registry's list holds a newer build of its digest, and
        again where an image was refused because no build of the list was its
        own and the list has grown since. An image not known of which nothing
        is to be fetched or found (_held_now) is held at once. With `ahead`, the image of a hand-over
        the node may accept or holds the acceptance of: it stands before
        every request's among the images asked for, is asked at once at its
        first such ask, and its tree is fetched whatever trees stand for
        requests (_room); one whose tree and compose are held is held
        while the requests of it wait for a further pull (_not_pulled), and
        once that wait is over while it stands among the images asked for."""
        image = (tree, compose, trustedzone)
        with self.lock:
            first = ahead and not self._is_ahead(tree)
            if ahead:
                self.ahead[tree] = self.clock()
            if self.named is not None:
                self.named.add(tree)
            known = self.known.get(image)
            if known is not None and known[0] == HELD and not (
                    self._stands(tree) and self.builds.held(tree, trustedzone) == known[1].build):
                del self.known[image]
                known = None
            if known is not None and known[0] == REFUSED and self.builds.count(trustedzone) > self.compared.get(
                    (tree, trustedzone), math.inf):
                for refused in [refused for refused, (state, _) in self.known.items()
                                if state == REFUSED and (refused[0], refused[2]) == (tree, trustedzone)]:
                    del self.known[refused]
                del self.compared[tree, trustedzone]
                known = None
            if known is None:
                held = self._held_now(*image)
                if held is not None:
                    known = self.known[image] = (HELD, held)
            if known is not None and known[0] in (HELD, REFUSED):
                return known
            if ahead and known is not None and image in self.unpulled:
                held = self._held_now(*image)
                if held is not None:
                    return HELD, held
            if known is None and not ahead and not self._stands(tree) and self.clock() < self.rests.get(
                    tree, -math.inf):
                known = self.known[image] = (AGAIN, self.rests[tree])
            if known is None or (known[0] == AGAIN and (first or self.clock() >= known[1])):
                self.known[image] = (WANTED, None)
                self.wanted.append(image)
            if ahead and image in self.wanted:
                self.wanted.remove(image)
                self.wanted.insert(0, image)
            self._begin()
            return WANTED, None

    def ran_without_securelock(self, tree, order_id):
        """The run of the order `order_id` of the image tree `tree` began
        without its securelock, whose container did not start: the node is
        kept off the tree (kept_off) for REFUSED_BUILD_SECONDS from now, or
        until a run of it starts its securelock (securelock_started). The
        image's state stays as it is."""
        with self.lock:
            self.without_securelock[tree] = (int(order_id), self.clock() + REFUSED_BUILD_SECONDS)

    def securelock_started(self, tree):
        """A run of the image tree `tree` on this node started its
        securelock: one that did not start before (ran_without_securelock)
        counts no more."""
        with self.lock:
            self.without_securelock.pop(tree, None)

    def unstarted(self, tree):
        """Why the node is kept off the image tree `tree` for a securelock
        that did not start (ran_without_securelock), None where nothing
        keeps it."""
        order_id, until = self.without_securelock.get(tree, (None, -math.inf))
        return None if self.clock() >= until else (f"the securelock's container of its image tree did not start on this "
                                                   f"node for order {order_id}")

    def refused_by_members(self, build, order_id):
        """The CAS of every member asked refused the trustedzone of the
        certified build `build` (certified_builds.Build) in the run of the
        order `order_id`: the placement's judgement takes no request whose
        image tree holds that build (kept_off) for REFUSED_BUILD_SECONDS from
        now, or until it is admitted. The image's state stays as it is."""
        with self.lock:
            self.refused_builds[build.tree] = (int(order_id), self.clock() + REFUSED_BUILD_SECONDS)

    def admitted(self, tree):
        """The trustedzone of the image tree `tree` passed its integration
        test on this node: a refusal of the certified build of that tree
        (refused_by_members) counts no more."""
        with self.lock:
            self.refused_builds.pop(tree, None)

    def unadmitted(self, build):
        """Why the node places on no request whose image tree holds the
        certified build `build` now (refused_by_members), None where nothing
        keeps it."""
        order_id, until = self.refused_builds.get(build.tree, (None, -math.inf))
        return None if self.clock() >= until else (
            f"the CAS of every member asked refused the trustedzone of the certified build {build.tree} its image tree "
            f"holds, for order {order_id}")

    def _outside_the_form(self, build):
        """Why the node places on no request whose image tree holds the
        certified build `build` while its compose is known to be outside the
        form (_certified), None where it is not."""
        return None if build.compose not in self.unfit else (
            f"the compose of the certified build {build.tree} its image tree holds is outside the form")

    def kept_off(self, tree, trustedzone):
        """Why the node places on no request of the image tree `tree` whose
        trustedzone is `trustedzone` now, None where nothing keeps it: its
        securelock did not start (unstarted), or the certified build it holds,
        found for it (CertifiedBuilds.kept) or kept by this answer before,
        whether the tree stands or not, is refused by the members (unadmitted)
        or its compose outside the form. Once the registry's list holds a
        newer build of the digest, that one is the tree's
        (CertifiedBuilds.newest_as)."""
        why = self.unstarted(tree)
        if why is not None:
            return why
        with self.lock:
            build = self.kept_trees.pop((tree, trustedzone), None) or self.builds.kept(tree, trustedzone)
            if build is None:
                return None
            build = self.builds.newest_as(build, trustedzone)
            why = self.unadmitted(build) or self._outside_the_form(build)
            if why is not None:
                self.kept_trees[tree, trustedzone] = build
            return why

    def pull(self, tree, compose, trustedzone):
        """The pull of the images of (tree, compose) before a placement on a
        request of it whose trustedzone is `trustedzone`
        (Placement._ask_placement), on the caller's thread and
        under the task slot it holds: (HELD, whether anything was pulled)
        where docker holds an image for every reference of its enclaves
        (pull_images), else (REFUSED, why), the image refused from here on,
        or (AGAIN, why), the image asked for again later (_not_pulled);
        (AGAIN, why) too for an image that is not held."""
        state, held = self.state(tree, compose, trustedzone)
        if state == REFUSED:
            return state, held
        if state != HELD:
            return AGAIN, "its image is not held"
        image = (tree, compose, trustedzone)
        try:
            state, what = self.pull_images(tree, held.request)
        except Exception as e:
            state, what = AGAIN, f"its pull raised {e!r}"
        with self.lock:
            if state != HELD:
                self.known[image] = self._not_pulled(image, state, what)
                return self.known[image][0], what
            if self.unpulled.pop(image, None) is not None:
                self.said.pop(tree, None)
        return state, what

    def _not_pulled(self, image, state, why):
        """The state of `image` after a pull that ended `state`, not HELD,
        for `why`: refused at a pull docker refuses IMAGE_AGAIN_SECONDS or
        more after the first it refused since docker held the image's; else
        asked for again IMAGE_AGAIN_SECONDS later, and after each further
        pull in turn that ended at its bound (BOUND) twice as long after it
        as after the one before, to PULL_AGAIN_MAX_SECONDS, its tree
        meanwhile among those that leave for another request's (`lacking`,
        _room). One put off (PUT_OFF) changes neither."""
        kept = self.unpulled.setdefault(image, [None, 0])
        if state == REFUSED:
            if kept[0] is not None and self.clock() >= kept[0] + IMAGE_AGAIN_SECONDS:
                return self._refused(image[0], why)
            kept[0] = self.clock() if kept[0] is None else kept[0]
        if state == BOUND:
            kept[1] = min(2 * kept[1], PULL_AGAIN_MAX_SECONDS) or IMAGE_AGAIN_SECONDS
            self.lacking[image] = "the last pull of its images ended at its bound"
        elif state != PUT_OFF:
            kept[1] = 0
        what = "the node places on no request of it now" if state == PUT_OFF else "its images are not pulled"
        return self._waits(image[0], why, what, kept[1] if state == BOUND else None)

    def _work(self):
        """Fetches the images asked for, the oldest first, and, while none
        is, reads the certified builds asked for, one at a time
        (look_at_builds), until nothing is asked for. Whatever a fetch
        raises, its image is asked for again later; whatever a look raises,
        its name is looked at again once it is asked for."""
        while True:
            with self.lock:
                image = self.wanted.pop(0) if self.wanted else None
                name = self.looks[0] if image is None and self.looks else None
                if image is None and name is None:
                    self.thread = None
                    return
            if image is not None:
                try:
                    found = self._fetch(*image)
                except BaseException as e:
                    found = self._again(image[0], f"its fetch raised {e!r}")
                with self.lock:
                    self.known[image] = found
                continue
            try:
                waiting = self.builds.look(name)
            except BaseException as e:
                self.logger.info(f"The certified builds of {name} are not read ({e!r}); they are read again at their "
                                 f"next look")
                waiting = False
            if not waiting:
                with self.lock:
                    self.looks.remove(name)

    def _fetch(self, tree, compose, trustedzone):
        """The image's state after one fetch of it: the compose fetched where
        no stored file gives its CID, read through the form, then the tree
        fetched where it is not held and there is room for it (_room), then
        the certified build it holds found (_certified). What
        was said of an image whose last pull did not end with docker holding
        its images stands, and no line calls it held."""
        deadline = self.clock() + ORDER_FETCH_SECONDS
        field = 'compose'
        try:
            read = self.read_compose(compose)
            if read is None:
                if not self.fetch_compose(compose, deadline):
                    return self._again(tree, "its compose was not fetched")
                read = self.read_compose(compose)
                if read is None:
                    return self._again(tree, "the stored compose does not give its CID")
            values, why = read
            if why is not None:
                return self._refused(tree, why)
            field = 'tree'
            if not self.tree_held(tree):
                waits = self._room(tree)
                if waits is not None:
                    return waits
                if not self.fetch_tree(tree, deadline):
                    return self._again(tree, "its image tree was not fetched")
        except BoundReached as reached:
            return self._refused(tree, str(reached))
        except ArchiveRefused:
            names = {'compose': "compose (metadata1 field 3)", 'tree': "image tree (metadata1 field 1)"}
            return self._refused(tree, f"its {names[field]} names content the node refuses")
        except DeadlinePassed as passed:
            return self._again(tree, str(passed))
        except Exception as e:
            return self._again(tree, f"its fetch raised {e!r}")
        state, found = self._certified((tree, compose, trustedzone), deadline)
        if state != HELD:
            return state, found
        if (tree, compose, trustedzone) not in self.unpulled:
            self.said.pop(tree, None)
            placed = ": the requests of it are placed" if self.kept_off(tree, trustedzone) is None else ""
            self.logger.info(f"The image {tree} is held{placed}")
        return HELD, HeldImage(values, *found)

    def _certified(self, image, deadline):
        """(HELD, (the values of its compose, the build)) of the certified
        build of the trustedzone of `image` its tree, which is held, holds
        (CertifiedBuilds.find), its compose fetched as a request's within
        `deadline` where no stored file gives its CID and read through the
        form. Else the image's state: refused where the tree holds no
        certified build; asked for again later (_waits), and said once, while
        a build of the registry's list is not read and while the build's
        compose is not fetched, `deadline` passed among the reasons of each
        and the tree then among those that leave for another request's
        (`lacking`, _room); and, said once, while that compose is outside the
        form, for which the node places on no request of the tree
        (kept_off)."""
        tree, _, trustedzone = image
        with self.lock:
            self.lacking.pop(image, None)
            self.compared.pop((tree, trustedzone), None)
        try:
            build = self.builds.find(tree, trustedzone, deadline)
        except NoBuild as none:
            if none.compared is not None:
                with self.lock:
                    self.compared[tree, trustedzone] = none.compared
            return self._refused(tree, str(none))
        except (DeadlinePassed, Exception) as e:
            with self.lock:
                self.lacking[image] = "its certified build is not known"
            return self._waits(tree, str(e) if isinstance(e, (NotRead, DeadlinePassed)) else repr(e),
                               "its trustedzone's certified build is not known")
        read = None
        if build.compose not in self.unfit:
            try:
                read = self.read_compose(build.compose)
                if read is None and self.fetch_compose(build.compose, deadline):
                    read = self.read_compose(build.compose)
                why = "it was not fetched"
            except (DeadlinePassed, Exception) as e:
                why = str(e) or repr(e)
            if read is None:
                with self.lock:
                    self.lacking[image] = "the compose of its certified build is not held"
                return self._waits(tree, why, f"the compose of its certified build {build.tree} is not held")
            if read[1] is not None:
                self.unfit.add(build.compose)
        kept = self._outside_the_form(build)
        if kept is not None:
            self._say(tree, f"The image {tree}: the node places on no request of it ({kept})")
            return AGAIN, self.clock() + IMAGE_AGAIN_SECONDS
        return HELD, (read[0], build)

    def _room(self, tree):
        """None where the tree `tree` is fetched now; else the image's state,
        asked for again later (_waits): while the free disk is short
        (disk_short), and while IMAGE_TREES_UNPLACED_MAX trees stand for
        requests the node has not placed on (unplaced_trees) that requests
        of the last pass name and whose images lack nothing (_lack). A tree
        none of them names leaves for it, the oldest first, and after those
        one whose images wait for what they lack, the oldest first: forgotten
        here, or its images asked for again no sooner than
        BUILD_AGAIN_SECONDS from then, nor than they waited for, which one
        line says, then removed (remove_tree), those that stand read again
        after each. Before the first pass ended no tree leaves, and the image
        is asked for again at its next ask. A tree asked ahead of the requests' (state) is fetched
        whatever trees stand, the disk's floor alone asked, and leaves for
        none."""
        short = self.disk_short()
        if short is not None:
            return self._waits(tree, short)
        with self.lock:
            if self._is_ahead(tree):
                return None
        left = set()
        while True:
            standing = [held for held in self.unplaced_trees() if held not in left]
            if len(standing) < IMAGE_TREES_UNPLACED_MAX:
                return None
            with self.lock:
                if self.named is None:
                    return AGAIN, self.clock()
                leaves = [held for held in standing if not self._is_ahead(held)]
                self.leaving = next((held for held in leaves if held not in self.named), None)
                rests = None
                if self.leaving is None:
                    self.leaving = next((held for held in leaves if self._lack(held) is not None), None)
                    if self.leaving is not None:
                        waits = [what - self.clock() for image, (state, what) in self.known.items()
                                 if image[0] == self.leaving and state == AGAIN]
                        rests = self._waits(self.leaving, self._lack(self.leaving),
                                            "it left for the image of another request",
                                            math.ceil(max([BUILD_AGAIN_SECONDS] + waits)))
                        self.rests = {held: at for held, at in self.rests.items() if self.clock() < at}
                        self.rests[self.leaving] = rests[1]
                        self.wanted = [image for image in self.wanted if image[0] != self.leaving]
                self.lacking = {image: lacks for image, lacks in self.lacking.items() if image[0] != self.leaving}
                for image in [image for image in self.known if image[0] == self.leaving]:
                    if rests is None:
                        del self.known[image]
                    else:
                        self.known[image] = rests
            if self.leaving is None:
                return self._waits(tree, f"{len(standing)} image trees stand for requests the node has not placed on "
                                         f"and each is named by one it judges")
            left.add(self.leaving)
            try:
                self.remove_tree(self.leaving)
            finally:
                with self.lock:
                    self.leaving = None

    def _waits(self, tree, why, what="it is not fetched now", seconds=None):
        """The state of an image not asked of the network now, or whose
        images docker does not hold, asked for again every
        IMAGE_AGAIN_SECONDS, or in `seconds` where given: `what`, `why` and
        that time said once while they stand."""
        when = f"every {IMAGE_AGAIN_SECONDS} s" if seconds is None else f"in {seconds} s"
        self._say(tree, f"The image {tree}: {what} ({why}); it is looked at again {when}")
        return AGAIN, self.clock() + (IMAGE_AGAIN_SECONDS if seconds is None else seconds)

    def _say(self, tree, text):
        """Logs `text`, what keeps the image of `tree` now, where it is not
        what was said of it last."""
        if self.said.get(tree) != text:
            self.said[tree] = text
            self.logger.info(text)

    def _lack(self, tree):
        """What the images of the tree `tree`, which is held, wait for while
        the node places on no request of it (`lacking`): what one of them
        lacks, where every other of them is refused or lacks something
        too; None otherwise."""
        images = [(state, self.lacking.get(image)) for image, (state, _) in self.known.items() if image[0] == tree]
        if any(lacks is None and state != REFUSED for state, lacks in images):
            return None
        return next((lacks for _, lacks in images if lacks is not None), None)

    def _refused(self, tree, why):
        self.logger.info(f"The image {tree} is refused: {why}")
        return REFUSED, why

    def _again(self, tree, why):
        self.logger.info(f"The image {tree} is not held ({why}); it is fetched again in {IMAGE_AGAIN_SECONDS} s")
        return AGAIN, self.clock() + IMAGE_AGAIN_SECONDS


# How many challenges of a network's requests are fetched at once, and how long
# one try of a challenge's fetch lasts, in seconds, within the
# ORDER_FETCH_SECONDS a fetch of an image has: chosen values. A challenge is
# one block of at most utils.CHALLENGE_MAX_BYTES bytes.
CHALLENGES_AT_ONCE = 4
CHALLENGE_TRY_SECONDS = 120


class Challenges:
    """The stored challenges of one network's requests (metadata1 field 4),
    each held before the node places on its request: the file whose bytes
    give its CID, of the form the members take as an order's stored
    challenge by every test that needs no key (utils.order_challenge, which
    the order's run holds it to again before its enclaves start). They are
    fetched as the order's run fetches one, each on a thread of its own,
    CHALLENGES_AT_ONCE at a time, a try within CHALLENGE_TRY_SECONDS and
    made again IMAGE_AGAIN_SECONDS after one that did not give the file, a
    challenge not tried yet before those tried, so that one nobody serves
    holds no other back; through what the newest handle attached (attach).
    `clock` is time.monotonic in the agent."""

    def __init__(self, logger, clock=time.monotonic):
        self.logger = logger
        self.clock = clock
        self.lock = threading.Lock()
        # Of each challenge asked for and not held, by its CID: (WANTED,
        # None) while it is waited for or fetched, (REFUSED, why), or (AGAIN,
        # the time from which it is asked for again).
        self.known = {}
        # The challenges that wait for a thread, those of the first try apart
        # from those tried before, and how many threads fetch.
        self.untried = []
        self.tried = []
        self.fetching = 0
        self.fetch = self.read = None

    def attach(self, fetch, read):
        """What a handle fetches and reads with: `fetch(cid, deadline)`
        fetches the file, raising what Storage.fetch_file raises; `read(cid)`
        the challenge stored as `cid`: (its text, None), (None, why) for one
        outside the form, None where no stored file gives the CID."""
        with self.lock:
            self.fetch, self.read = fetch, read

    def state(self, cid):
        """(HELD, None) where the stored file of `cid` is a challenge of the
        form, (REFUSED, why) where it is none, or where its content is
        refused; else (WANTED, None), the challenge asked for where it is
        not: first, and again IMAGE_AGAIN_SECONDS after a try that ended
        without it. Where no thread starts for one that waits, that is raised
        on, and it waits for the next ask of any."""
        with self.lock:
            read = self.read(cid)
            if read is not None:
                return (HELD, None) if read[1] is None else (REFUSED, read[1])
            known = self.known.get(cid)
            if known is not None and known[0] == REFUSED:
                return self.known.pop(cid)
            if known is None or (known[0] == AGAIN and self.clock() >= known[1]):
                (self.untried if known is None else self.tried).append(cid)
                self.known[cid] = (WANTED, None)
            while self.fetching < CHALLENGES_AT_ONCE and (self.untried or self.tried):
                waiting = self.untried or self.tried
                threading.Thread(target=self._work, args=(waiting[0],), name='challenge', daemon=True).start()
                waiting.pop(0)
                self.fetching += 1
            return WANTED, None

    def _work(self, cid):
        """Fetches the challenge `cid`, then those that wait, until none
        does. One not asked for IMAGE_AGAIN_SECONDS after its time came is
        known no more."""
        while True:
            found = self._fetch(cid)
            with self.lock:
                now = self.clock()
                self.known = {c: held for c, held in self.known.items()
                              if held[0] != AGAIN or now < held[1] + IMAGE_AGAIN_SECONDS}
                self.known.pop(cid, None)
                if found is not None:
                    self.known[cid] = found
                if not (self.untried or self.tried):
                    self.fetching -= 1
                    return
                cid = (self.untried or self.tried).pop(0)

    def _fetch(self, cid):
        """One try of `cid`: None where its file was fetched, else its state
        (known)."""
        field = "its challenge (metadata1 field 4)"
        try:
            self.fetch(cid, self.clock() + CHALLENGE_TRY_SECONDS)
            return None
        except BoundReached as reached:
            return REFUSED, str(reached)
        except OtherBytes:
            return REFUSED, f"no bytes of {field} give its CID"
        except ArchiveRefused:
            return REFUSED, f"{field} names content the node refuses"
        except DeadlinePassed as passed:
            why = str(passed)
        except Exception as e:
            why = f"its fetch raised {e!r}"
        self.logger.info(f"The challenge {cid} is not held ({why}); it is fetched again in {IMAGE_AGAIN_SECONDS} s")
        return AGAIN, self.clock() + IMAGE_AGAIN_SECONDS


# The images and the challenges of each network in the process (images_of,
# challenges_of).
_images = {}
_challenges = {}
_images_lock = threading.Lock()


def images_of(network, logger):
    """The Images of the network `network`, one in the process, made at its
    first ask: the handles the network's daily restart builds anew share
    it, and its thread with it."""
    with _images_lock:
        if network not in _images:
            _images[network] = Images(logger)
        return _images[network]


def challenges_of(network, logger):
    """The Challenges of the network `network`, one in the process, as
    images_of's."""
    with _images_lock:
        if network not in _challenges:
            _challenges[network] = Challenges(logger)
        return _challenges[network]


class Placement:
    """The placement of the node `node` on one network: the reads of
    `client` (pox_client.PoxClient), the sends of `sender` (sends.Sender)
    to the PoX `pox` (a web3 contract under the PoX's ABI), whose last send
    mined a pass reads at or past, placement.json `file` (PlacementFile),
    `max_age` the network's
    do_request_max_age_seconds, `logs_chunk` its logs_chunk_blocks,
    `offer()` the offer the node keeps (matching_node.Offer, None for none),
    `params(t)` the parameter set in force at time `t`
    (matching_node.MatchingNode.params), `trustedzone(metadata1)` why the
    node does not run the trustedzone a request names, (kind, why), None
    where it runs it, `registry` the image registry (a web3 contract under
    image_registry.abi), `images` the images the node holds (Images),
    `challenges` the requests' challenges it holds (Challenges), `slot`
    the task slot (take() tries it and answers whether it was taken, free()
    gives it back), `run(order_id, strings)` the run of an approved order
    of the request whose strings are `strings`, `others()` whether
    others place orders on the node's offer (standing.Standing.others),
    `held_back(seconds, now)` why an order of `seconds` placed at time
    `now` is not placed now (an acceptance of a hand-over whose successor
    falls due before its result deadline), None where nothing holds it, and
    `ended(order_id, take)` what the run of an order the chain holds CLOSED
    or CANCELED leaves to do once no process runs it, the slot taken by
    `take()` where it needs it: whether that is done, False where the slot
    is not taken."""

    def __init__(self, node, client, sender, pox, file, logger, max_age, logs_chunk, offer, params,
                 trustedzone, registry, images, challenges, slot, run, others=lambda: False,
                 held_back=lambda seconds, now: None, ended=lambda order_id, take: True):
        self.node = str(node).lower()
        self.client = client
        self.sender = sender
        self.pox = pox
        self.file = file
        self.logger = logger
        self.max_age = int(max_age)
        self.logs_chunk = int(logs_chunk)
        self.offer = offer
        self.params = params
        self.trustedzone = trustedzone
        self.registry = registry
        self.images = images
        self.challenges = challenges
        self.slot = slot
        self.run = run
        self.others = others
        self.held_back = held_back
        self.ended = ended
        self.facts = {}
        self.booked = {}
        self.uncovered = {}
        self.uncovered_offer = None
        self.scanned = None
        self.said = {}
        # The placement whose send is asked for (PlacementFile placing), the
        # order held (PlacementFile order), whether the slot is taken for
        # either, the start time-outs read of the orders held, and whether
        # the process's start was taken up.
        self.placing = None
        self.order = None
        self.slot_taken = False
        self.deadlines = {}
        self.taken_up = False
        # The createdAt and the durationSec of the requests the last pass took
        # up.
        self.created = {}
        self.seconds = {}
        # The image trees of the requests whose placement the PoX took at the
        # pass that runs, {request: tree} (_judge), and those of the last
        # pass that could place.
        self.named = {}
        self.named_before = {}

    # ------------------------------------------------------------ a tick

    def tick(self, holding=()):
        """One call of the idle loop, `holding` the reasons the node takes no
        order: at the process's first tick the placement and the order its
        file names, else an OPEN order of the node the chain shows, taken up
        (_take_up); then the placement in flight looked at, its request
        judged again while nothing of its send is signed (_look_placing),
        else the order held looked at (_look_order), else,
        where others place on the node's offer, an order of the node another
        party placed held (_look_others), else a pass, which judges no
        request up to its placement while a reason stands, and the placement
        of the first request it took up where none does (_place). Returns
        the Pass (None for none)."""
        if not self.taken_up:
            self.taken_up = self._take_up()
            if not self.taken_up:
                return None
        if self.placing is not None:
            self._look_placing(holding)
            self._look_on()
            return None
        if self.order is not None:
            self._look_order()
            return None
        if self.others() and self._look_others():
            return None
        found = self.pass_(placing=not holding)
        if found is not None and found.taken and not holding:
            self._place(found, found.taken[0])
            self._look_on()
        return found

    def _look_on(self):
        """At a tick that forgot its placement, an order of the node another
        party placed, which ended the placement's pull (Images.pull) or is
        the node's last one (_judge_placing), held and looked at at once
        (_look_others, _look_order): a reserved order runs at this tick."""
        if self.placing is None and self.order is None and self.others() and self._look_others():
            self._look_order()

    def trees(self):
        """The image trees of the placement in flight and of the order held,
        those placement.json names among them before the process's start took
        them up: the trees of their requests' strings, none of strings that
        are refused (request_cids) or no text (pox_client.NotText). A read
        that gives no answer raises its ReadEnd."""
        held = [h for h in (self.placing, self.order, self.file.placing, self.file.order) if h is not None]
        if not held:
            return set()
        head, trees = self.client.header().number, set()
        for h in held:
            try:
                cids, _ = request_cids(self.client.request_strings(h['request'], head))
            except NotText:
                continue
            if cids is not None:
                trees.add(cids.tree)
        return trees

    # --------------------------------------------- the placement and its order

    def _head(self):
        """The newest header at or past the node's last send to the PoX
        mined."""
        seen = self.sender.last_mined(self.pox.address)
        return self.client.at_or_past(seen) if seen else self.client.header()

    def _take_slot(self):
        """Whether the slot is taken for the placement or the order: tried
        where it is not, said where another holds it."""
        if not self.slot_taken:
            self.slot_taken = bool(self.slot.take())
            if not self.slot_taken:
                self._say('slot', None, "The task slot is held: the placement waits for it")
            else:
                self.said.pop('slot', None)
        return self.slot_taken

    def _free_slot(self):
        if self.slot_taken:
            self.slot.free()
            self.slot_taken = False

    def _take_up(self):
        """The process's start: the placement in flight and the order held
        that placement.json names, else an OPEN or PROCESSING order of the
        node (ordersOfNode, _getOrder) read at the head; each takes the slot,
        an OPEN order by the same clock, and a PROCESSING one runs at the
        first look (_look_order). Whether the start was read."""
        if self.file.placing is not None:
            self.placing = dict(self.file.placing)
        elif self.file.order is not None:
            self.order = dict(self.file.order)
        else:
            try:
                self.order = self._node_order()
            except ReadEnd as e:
                self._say('start', None, f"The placement waits: the node's orders were not read ({e})")
                return False
            if self.order is not None:
                self.file.hold(order=self.order)
        if self.order is not None:
            self.logger.info(f"Order {self.order['id']} of DO request {self.order['request']} is this node's: it "
                             f"holds the task slot, and its status decides what follows")
        if self.placing is not None or self.order is not None:
            self._take_slot()
        return True

    def _node_order(self):
        """The node's live order the chain shows, read at the head: its last
        order (ordersOfNode, _getOrder) where liveOrders is above 0 and it is
        the node's, OPEN or PROCESSING, {id, request, created} (its
        request's createdAt); None for none. Raises ReadEnd where a read
        gives no answer."""
        head = self._head()
        orders = self.client.view('ordersOfNode', self.node, block=head.number)
        if not (int(orders.liveOrders) and orders.found):
            return None
        order_id = int(orders.lastOrderId)
        order = self.client.view('_getOrder', order_id, block=head.number)
        if str(order.dproc).lower() != self.node or int(order.status) not in (ORDER_OPEN, ORDER_PROCESSING):
            return None
        stamp = self.client.view('getDORequestStamp', int(order.doRequest), block=head.number)
        return {'id': order_id, 'request': int(order.doRequest), 'created': int(stamp.createdAt)}

    def _look_others(self):
        """An order of the node another party placed on its offer, the
        node holding neither a placement nor an order (_node_order): held as
        one found at the process's start, in placement.json and with the
        slot taken, its status deciding what follows at the next look (a
        reserved order, PROCESSING at its placement, runs). Whether one is
        held; a read that gives no answer is said once by the kind of its
        end (its text at DEBUG), and looked at again at the next tick."""
        try:
            found = self._node_order()
        except ReadEnd as e:
            self.logger.debug(f"The node's orders were not read ({e})")
            self._say('others', None, f"The node's orders were not read ({type(e).__name__}); they are read again "
                                      f"at the next tick")
            return False
        self.said.pop('others', None)
        if found is None:
            return False
        self.order = found
        self.file.hold(order=self.order)
        self.logger.info(f"Order {found['id']} of DO request {found['request']} is placed on the node's offer by "
                         f"another party: it holds the task slot, and its status decides what follows")
        self._take_slot()
        return True

    def _place(self, found, request_id):
        """Asks for the placement of `request_id` on the pass's offer, the
        free disk asked first (Images.disk_short; while it is short nothing
        is placed, which one line says), then the slot tried (a slot another
        holds places nothing), the placement written to placement.json before
        the images of the request are pulled and its send is asked for
        (_ask_placement)."""
        short = self.images.disk_short()
        if short is not None:
            self._say('disk', None, f"The placement waits: {short}")
            return
        self.said.pop('disk', None)
        if not self._take_slot():
            return
        offer_id = found.offer.dp_request_id
        self.placing = {'request': int(request_id), 'offer': int(offer_id),
                        'key': f"place:{request_id}:{offer_id}", 'created': self.created[request_id],
                        'seconds': self.seconds[request_id]}
        self.file.hold(placing=self.placing)
        self.logger.info(f"DO request {request_id}: placing an order on offer {offer_id}")
        self._ask_placement(found.head.number)

    def _ask_placement(self, block):
        """The placement's send asked of the queue, which holds none of its
        key, once the request's challenge is held (Challenges.state) and
        docker holds an image for every reference of the request's
        enclaves (Images.pull), pulled here under the task slot where it does
        not; the strings of the request read at `block` where they are not
        kept. Where anything was pulled the send is asked at the next tick,
        which judges the request again first (_look_placing); where the
        challenge is not held, as of a placement.json written before it was
        asked for, or the pull does not end with the images held, the free
        disk short among its ends, the placement is forgotten (_forget_placing),
        and the challenge's and the image's state decide what the next pass
        makes of its requests."""
        try:
            strings = self.client.request_strings(self.placing['request'], block)
        except ReadEnd as e:
            self._say('placing', None, f"The placement of DO request {self.placing['request']} waits: a read gave no "
                                       f"answer ({e})")
            return
        cids, _ = request_cids(strings)
        state, why = self.challenges.state(cids.challenge)
        if state != HELD:
            self._forget_placing(why or "its challenge is not held")
            return
        state, what = self.images.pull(cids.tree, cids.compose, requested_trustedzone(strings.metadata1))
        if state != HELD:
            self._forget_placing(what)
        elif not what:
            self._want_placement()

    def _want_placement(self):
        p = self.placing
        request_id, offer_id = p['request'], p['offer']

        def test(block):
            try:
                return self._order_of(request_id, offer_id, block) is not None
            except ReadEnd:
                return None
        return self.sender.want(p['key'], self.pox.functions._placeOrder(request_id, offer_id), 'placement', test)

    def _order_of(self, request_id, offer_id, block):
        """The node's last order (ordersOfNode) at `block` where it is the
        one on `request_id` and the offer `offer_id` (_getOrder), None
        otherwise."""
        orders = self.client.view('ordersOfNode', self.node, block=block)
        if not orders.found:
            return None
        order = self.client.view('_getOrder', int(orders.lastOrderId), block=block)
        if int(order.doRequest) != int(request_id) or int(order.dpRequest) != int(offer_id):
            return None
        return int(orders.lastOrderId)

    def _stops(self, p, head, holding):
        """Why the request of the placement `p`, of whose send nothing is
        signed, is not placed on any more at `head`, None where it is: a
        reason of `holding` to take no order, the request's age past max_age
        by the head's time, or what holds back an order of its hours
        (held_back; not asked for a placement of placement.json that holds
        no `seconds`)."""
        if holding:
            return '; '.join(holding)
        if not within_age(p['created'], head.timestamp, self.max_age):
            return f"it was created more than {self.max_age} s before the newest block"
        return None if p.get('seconds') is None else self.held_back(int(p['seconds']), int(head.timestamp))

    def _forget_placing(self, why):
        """The placement forgotten before its send is signed, in
        placement.json first, and the slot given back; the next pass judges
        its request."""
        request_id = self.placing['request']
        self.placing = None
        self.file.hold()
        self._free_slot()
        self.logger.info(f"DO request {request_id}: no order is placed on it: {why}")

    def _hold_placed(self, order_id):
        """The order `order_id` of the placement held in its place."""
        p = self.placing
        self.order = {'id': order_id, 'request': p['request'], 'created': p['created']}
        self.placing = None
        self.file.hold(order=self.order)
        self.logger.info(f"Order {order_id} is placed on DO request {p['request']}")

    def _judge_placing(self, waiting, holding):
        """The placement whose send is not signed judged again, `waiting`
        whether the queue holds its send, WAITING, or none of its key: the
        block it was judged at where its send is asked or left to wait, None
        otherwise. Where the queue holds
        none the node's last order is read first: one on the placement's
        request and offer, whose send was mined and has left the queue, is
        held. Where the request is not placed on any more (_stops, or the
        node's last order a live one of another request, which the PoX takes
        no second beside) the
        waiting send is taken out (sends.Sender.drop; one signed meanwhile is
        left to its end) and the placement forgotten. A read that gives no
        answer changes nothing at the tick, said once."""
        p = self.placing
        try:
            head = self._head()
            order_id = None if waiting else self._order_of(p['request'], p['offer'], head.number)
            why = None if order_id is not None else self._stops(p, head, holding)
            live = self._node_order() if order_id is None and why is None else None
            if live is not None and live['request'] != int(p['request']):
                why = f"the node holds order {live['id']} of DO request {live['request']}"
        except ReadEnd as e:
            self._say('placing', None, f"The placement of DO request {p['request']} waits: a read gave no answer "
                                       f"({e})")
            return None
        self.said.pop('placing', None)
        if order_id is not None:
            self._hold_placed(order_id)
            return None
        if why is None:
            return head.number
        if not waiting or self.sender.drop(p['key']):
            self._forget_placing(why)
        return None

    def _look_placing(self, holding=()):
        """The placement's send looked at: while nothing of it is signed the
        request judged again with the tick's reasons `holding`
        (_judge_placing); where the queue holds none of its key, asked with
        the slot taken once docker holds the request's images
        (_ask_placement); asked for by its key while the queue holds it (a
        send taken up from the queue's file gets its call and test): mined,
        its order held (its id from the receipt's _orderPlacedEV, else the
        node's last order read at or past its block); ended unmined, the
        order the node's last order names held all the same, else the
        request's kind decided by its status read at the head and the
        refusal's text (refusal_kind) and the slot given back."""
        p = self.placing
        status = self.sender.status(p['key'])
        if status is None or status.state == sends.WAITING:
            block = self._judge_placing(status is not None, holding)
            if block is None:
                return
            if status is None:
                if self._take_slot():
                    self._ask_placement(block)
                return
        if status.state in sends.HELD:
            status = self._want_placement()
        if status.state in (sends.WAITING, sends.OUT):
            return
        request_id = p['request']
        try:
            order_id = None
            if status.state == sends.MINED:
                order_id = self._receipt_order(status.receipt, request_id)
                head = self.client.at_or_past(status.block)
            else:
                head = self._head()
            if order_id is None:
                order_id = self._order_of(request_id, p['offer'], head.number)
            if order_id is None and status.state == sends.MINED:
                return
            if order_id is not None:
                self._hold_placed(order_id)
                return
            stamp = self.client.view('getDORequestStamp', request_id, block=head.number)
        except ReadEnd as e:
            self._say('placing', None, f"The placement of DO request {request_id} waits: a read gave no answer ({e})")
            return
        kind = refusal_kind(status.reason, stamp.status)
        self.logger.info(f"DO request {request_id}: its placement ended {status.state}"
                         f"{f' ({status.reason})' if status.reason else ''}")
        self._settle(request_id, p['created'], kind,
                     f"its placement ended {status.state}{f' ({status.reason})' if status.reason else ''}")
        self.placing = None
        self.file.hold()
        self._free_slot()

    def _receipt_order(self, receipt, request_id):
        """The order of `request_id` the receipt's _orderPlacedEV names; None
        for a receipt of none."""
        if receipt is None:
            return None
        for log in self.pox.events._orderPlacedEV().process_receipt(receipt, errors=DISCARD):
            if int(log['args']['_doRequestId']) == int(request_id):
                return int(log['args']['_orderNumber'])
        return None

    def _look_order(self):
        """The order held looked at, its status read at the head: PROCESSING
        is run (run) with the slot taken, then the slot given back, with its
        request's strings, or None where a text of them is no UTF-8
        (pox_client.NotText), which the run reads and refuses; OPEN is
        rejected from its placement plus the start time-out frozen on it
        (orderPlacedAt, orderDeclared) by the head's time, the time of the
        ask kept in placement.json first (`rejectAt`), the reject's end
        deciding nothing (the status read at the next tick does); CLOSED and
        CANCELED first finish what its run left (ended), looked at again at
        the next tick where that waits for the slot; CANCELED makes its
        request out for good and gives the slot back, its line naming the
        order's settlementOutcome at the head, and where that is
        OUTCOME_REJECTED the order is counted for its data owner at the time
        of the node's ask, or, where the node asked none, at the head's
        (PlacementFile.end_declined); CLOSED gives the slot back."""
        o = self.order
        order_id = o['id']
        try:
            head = self._head()
            order = self.client.view('_getOrder', order_id, block=head.number)
            status = int(order.status)
            if status == ORDER_OPEN:
                if order_id not in self.deadlines:
                    placed = int(self.client.view('orderPlacedAt', order_id, block=head.number))
                    timeout = int(self.client.view('orderDeclared', order_id, block=head.number).startTimeoutSeconds)
                    self.deadlines[order_id] = placed + timeout
                self._take_slot()
                if int(head.timestamp) >= self.deadlines[order_id]:
                    if 'rejectAt' not in o:
                        o['rejectAt'] = int(head.timestamp)
                        self.file.hold(order=o)
                    self._reject(order_id)
                return
            strings = None
            if status == ORDER_PROCESSING:
                try:
                    strings = self.client.request_strings(o['request'], head.number)
                except NotText as e:
                    self.logger.debug(f"Order {order_id}: {e}")
            if status == ORDER_CANCELED:
                outcome = int(self.client.view('settlementOutcome', order_id, block=head.number))
        except ReadEnd as e:
            self._say('order', None, f"Order {order_id}: a read gave no answer ({e}); next tick")
            return
        self.said.pop('order', None)
        if status == ORDER_PROCESSING:
            if not self._take_slot():
                return
            self.logger.info(f"Order {order_id} of DO request {o['request']} is approved: it runs")
            try:
                self.run(order_id, strings)
            finally:
                self._end_order()
            return
        if not self.ended(order_id, self._take_slot):
            return
        if status == ORDER_CANCELED:
            how = OUTCOMES.get(outcome, f'settlementOutcome {outcome}')
            self._settle(o['request'], o['created'], OUT, f"its order {order_id} with this node is CANCELED ({how})")
            self.logger.info(f"Order {order_id} is CANCELED ({how}): the task slot is free")
            if outcome == OUTCOME_REJECTED:
                self.file.end_declined(order.downer, o.get('rejectAt', int(head.timestamp)))
        self._end_order()

    def _reject(self, order_id):
        """Asks for the reject of the order `order_id`, OPEN past its start
        time-out; its end is read in the order's status."""
        key = f"reject:{order_id}"
        status = self.sender.status(key)
        if status is not None and status.state in sends.HELD:
            return
        self.logger.info(f"Order {order_id} is not approved within its start time-out: the node rejects it")

        def test(block):
            try:
                found = int(self.client.view('_getOrder', order_id, block=block).status)
            except ReadEnd:
                return None
            return None if found == ORDER_OPEN else found == ORDER_CANCELED
        self.sender.want(key, self.pox.functions.rejectOrder(order_id), 'reject', test)

    def _end_order(self):
        self.order = None
        self.file.hold()
        self._free_slot()

    # ------------------------------------------------------------ a pass

    def pass_(self, placing=True):
        """One pass at the newest block at or past the node's last send to
        the PoX mined: the OrderRejected logs since the pass before, then
        the requests from the newest down to the age limit, each judged
        (_judge) unless it is out or BOOKED, up to the placement's eth_call
        and its image only where `placing` and the parameter set in
        force at the block's time serves its requests without claims (a set
        with claims said); the trees of the requests the PoX takes are the
        named ones from then on (Images.passed), those of the pass before
        where the pass could not place. Returns the Pass, None where a read of the pass
        gave no answer or the node keeps no offer (said)."""
        offer = self.offer()
        if offer is None:
            self._say('pass', None, "No placement: the node keeps no offer")
            return None
        try:
            head = self._head()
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
        self.file.forget_before(int(head.timestamp) - self.max_age, int(head.timestamp) - LAPSED_SECONDS)
        self.images.judging(block)
        taken, seen_ids, self.created, self.seconds, self.named = [], set(), {}, {}, {}
        for request_id in range(count - 1, -1, -1):
            created = self._created(request_id)
            stamp = None
            if created is None:
                try:
                    stamp = self.client.view('getDORequestStamp', request_id, block=block)
                except ReadEnd as e:
                    self._say(request_id, *self._unread(request_id, f"its stamp was not read ({e})"))
                    seen_ids.add(request_id)
                    continue
                created = int(stamp.createdAt)
            if not within_age(created, head.timestamp, self.max_age):
                break
            seen_ids.add(request_id)
            if stamp is None:
                continue
            kind, why = self._judge(request_id, stamp, period, block, placing, int(head.timestamp))
            self._settle(request_id, created, kind, why)
            if kind == TAKEN:
                taken.append(request_id)
                self.created[request_id] = created
                self.seconds[request_id] = int(stamp.durationSec)
        self._forget_unseen(seen_ids)
        if placing:
            self.named_before = self.named
            self.images.passed(set(self.named.values()))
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
            self._settle(request_id, created, OUT, f"its order {order_id} with this node was rejected")

    # ------------------------------------------------------------ a request

    def _facts(self, request_id, block):
        facts = self.facts.get(request_id)
        if facts is None:
            strings = self.client.request_strings(request_id, block)
            images = self.client.view('getDORequestImages', request_id, block=block)
            terms = self.client.view('doTerms', request_id, block=block)
            stamp = self.client.view('doStamp', request_id, block=block)
            owner = self.client.view('_getDORequest', request_id, block=block).downer
            facts = self.facts[request_id] = Facts(images, strings, terms, stamp, str(owner).lower())
        return facts

    def _judge(self, request_id, stamp, period, block, placing, now):
        """(kind, why) of an AVAILABLE, CANCELED or BOOKED request whose stamp
        at `block` is `stamp`, judged on the node's offer `period`
        (offer_period), in this order: its status, its check (_check); not
        now where the node takes no order (`placing` false), before anything
        of its image is asked; not now where its order placed at `now` is
        held back (held_back); the placement's eth_call at `block`; and, only
        where the PoX takes it, its challenge (Challenges.state), then, once
        that is held, its image, whose tree is named for the pass
        (Images.passed) and asked for (Images.state): out for good where
        either is refused, not now while it is not held, nor where the build
        found for it since the check keeps the node off it (Images.kept_off).
        Out for good is a request a text of whose strings is no UTF-8
        (pox_client.NotText), too. A read that gives no answer is not now,
        and leaves the tree named as the last pass that answered for the
        request left it (_unread)."""
        status = int(stamp.status)
        if status == CANCELED:
            return OUT, "it is cancelled"
        if status == BOOKED:
            return BOOKED, "it is BOOKED; judged again once an OrderRejected log names it"
        offer_id = period.dp_request_id
        try:
            found = self._check(request_id, stamp, period, block)
        except NotText as e:
            return OUT, e.refusal
        except ReadEnd as e:
            return self._unread(request_id, f"a read gave no answer ({e})")
        if found is not None:
            return found
        if not placing:
            return NOT_NOW, "the node takes no order now"
        try:
            held = self.held_back(int(stamp.durationSec), now)
            if held is not None:
                return NOT_NOW, held
            self.client.simulate('_placeOrder', request_id, offer_id, sender=self.node, block=block)
        except Refused as refused:
            kind = refusal_kind(refused.reason, status)
            return kind, f"the PoX refuses its placement on offer {offer_id} ({refused.reason})"
        except ReadEnd as e:
            return self._unread(request_id, f"a read gave no answer ({e})")
        strings = self.facts[request_id].strings
        cids, _ = request_cids(strings)
        state, why = self.challenges.state(cids.challenge)
        if state == REFUSED:
            return OUT, why
        if state != HELD:
            return NOT_NOW, "its challenge is not held: it is fetched before the node places"
        self.named[request_id] = cids.tree
        trustedzone = requested_trustedzone(strings.metadata1)
        state, what = self.images.state(cids.tree, cids.compose, trustedzone)
        if state == REFUSED:
            return OUT, what
        if state != HELD:
            return NOT_NOW, "its image is not held: it is fetched before the node places"
        kept = self.images.kept_off(cids.tree, trustedzone)
        if kept is not None:
            return NOT_NOW, kept
        return TAKEN, f"the PoX takes its placement on offer {offer_id}"

    def _unread(self, request_id, why):
        """Not now, for a read of the request that gave no answer (`why`):
        its tree stays named where the last pass that answered for the
        request named it, so that a tree held or in a fetch leaves for none
        meanwhile."""
        if request_id in self.named_before:
            self.named[request_id] = self.named_before[request_id]
        return NOT_NOW, why

    def _check(self, request_id, stamp, period, block):
        """(kind, why) of the first step an AVAILABLE request does not pass,
        in this order; None where it passes them all: pinned to nobody or to
        this node; its trustedzone run here; its strings (request_cids) and
        its metadata3's suite SUITE; the offer covering it (matching.covers
        without the template); fewer than DECLINED_MAX declined orders of its
        data owner kept (PlacementFile.declined, those within LAPSED_SECONDS
        of the pass's time); nothing that keeps the node off its image tree
        (Images.kept_off); its image tree registered with a certificate
        and metadata1 field 3 as its compose; not reserved. A request that
        buys rows (a session, or relaysPerHour above 0 in doTerms) is
        placed as any other: the order's run serves its rows
        (order_rows.Service)."""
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
        if len(self.file.declined.get(facts.owner, ())) >= DECLINED_MAX:
            return NOT_NOW, (f"{DECLINED_MAX} orders of the node on requests of its data owner were rejected within "
                             f"{LAPSED_SECONDS // 3600} h")
        kept = self.images.kept_off(cids.tree, requested_trustedzone(facts.strings.metadata1))
        if kept is not None:
            return NOT_NOW, kept
        record = self._image_record(cids.tree, block)
        if record is None:
            return self._unread(request_id, "the image registry gave no answer for its image tree")
        if not record['certPublicKey']:
            return NOT_NOW, "its image tree (metadata1 field 1) is not registered with a certificate"
        if record['dockerComposeHash'] != cids.compose:
            return OUT, "the image registry names another compose of its image tree than metadata1 field 3"
        if facts.terms.reserved:
            return NOT_NOW, "it is reserved: the reservation broker places its orders"
        return None

    def _image_record(self, tree, block):
        """The image registry's record of the image tree `tree` at `block`
        (imageDetails), {name: value} by the ABI's output names; None where
        the registry gave no answer."""
        try:
            return image_record(self.registry, tree, int(block))
        except Exception as e:
            self.logger.debug(f"The image registry gave no record of {tree} ({e})")
            return None

    def _say(self, topic, kind, why):
        """Logs the request's kind and why where they are not the last said
        of `topic` (a request's id, or 'pass')."""
        text = why if kind is None else f"DO request {topic}: {kind}: {why}"
        if self.said.get(topic) != text:
            self.said[topic] = text
            self.logger.info(text)
