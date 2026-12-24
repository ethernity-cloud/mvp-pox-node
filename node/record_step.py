"""The node's record on a PoX 2.0 network, asked for and set
(pox-smart-contract-litvm spec/record-request.json node.steps): RecordStep,
whose tick is one call of the handle's idle loop and waits for nothing, and
record.json (RecordFile), one of the files that belong to the network's PoX.

A tick reads the node's own standing at the chain's head (recordOf, bondOf,
endTerms, the records of its standing offers), at or past the block of the
node's last send to the PoX mined. It asks for a record only where the
bond of one offer is held, the word covers the standing offers together,
and no record of the node is in force with more than
CU_REMEASURE_MARGIN_SECONDS left. The request's bytes, word and expiry are
written to record.json before it is first asked for, and asked for
unchanged until they are admitted or can no longer be. Every seated member
is asked at once, in a thread each (record_request.exchange), at the
addresses its published endpoints are asked at (record_request.Members.urls,
which resolves their names in that thread), again
ASK_AGAIN_SECONDS after the last round while fewer than T signatures over
one digest are held; each signature is written to record.json under its
set epoch. With T, setRecord is tried by eth_call and then asked of the
wallet's queue of sends (sends.Sender.want); the record is the node's
where recordOf shows its version admitted with its digest.

A refusal sends nothing by itself: `bond` and `version` are asked again
while the node's own reading holds; `epoch` is answered by the epoch read
again and the node's signature over the new digest. While no member has
signed the version, `record` with reasons 1 to 6, 8 or 9 drops the request
and its trustedzone record is measured again, `record` with 10 to 13 lowers
the figure the reason names one step, and `expiry` takes the latest expiry
the member names where it is later than the time of the head the round's
look read and earlier than the request's expiry; each once the round's
answers are taken, nothing of the request changed while they are, and
none where a signature of the version is held. Every signature record.json
holds is recovered over the request as it stands before a certificate is
built, and one that does not recover is dropped and its seat asked again.
`signed` for another record, and every refusal of a
signed version, keep that member from this version; `form`, `signature`
and `pox` are said once and that member is not asked again for this
request. A version that can no longer be used (its expiry passed, fewer
seats left that would sign it than T) is passed over by the node's own
cancelRecord(node, 0) once none of its records is in force, where a member
signed it; one nobody signed is made anew at the same version. A record the
members cancelled (recordOf: not admitted, a reason) has the proof the
reason names measured again."""
import json
import os
import threading
import time
from collections import namedtuple

from eth_utils import keccak, to_checksum_address
from web3.exceptions import ContractLogicError

import node_record
import record_request
import sends
from constants import CU_REMEASURE_MARGIN_SECONDS
from pox_client import ReadEnd
from utils import revert_reason, shown, write_beside

# How often a tick looks at the chain, and how long after a round of
# requests the members are asked again, in seconds (record-request.json
# node.steps: "again after 60 s").
LOOK_SECONDS = 60
ASK_AGAIN_SECONDS = 60
# The most seats of the approvals contract a node asks in place of a
# record's committee (approvals.json rule.committee: committeeSize, 9 at
# deployment), and the fewest that admit a record (rule.threshold).
SEATS_MAX = 9
SEATS_MIN = 3
# The highest version setRecord admits.
VERSION_MAX = 65535
# The reasons of a `record` refusal a new measurement answers, and the
# field of the word each of the others lowers (metadata-keys.md reasons).
MEASURED_AGAIN = frozenset({1, 2, 3, 4, 5, 6, 8, 9})
LOWERED = {13: 'gflops', 10: 'enclaveGiB', 11: 'storageGB', 12: 'epcUnits'}
# The reasons of a members' cancel the bench record answers; the others
# the trustedzone record.
BENCH_REASONS = frozenset({10, 11, 12})
# The refusals said once, after which that member is not asked again for
# the request.
SAID_ONCE = ('form', 'signature', 'pox')

# What the node holds for a request (node_record.request_of): the
# trustedzones it runs, its Kubo peer id, its geography, its readings, the
# (image, record) of its trustedzone record and its bench record.
Held = namedtuple('Held', 'names peer_id geography readings advertised bench')
# The kinds of the members of a member's refusal (record-request.json
# refusal and tests: `refused`, `error`, `record` and `word` texts;
# `reason`, `latest`, `version` and `expiry` whole numbers), which _member
# reads.
TEXT, WHOLE = 'text', 'whole'


def _member(answer, key, kind):
    """The member `key` of a member's answer `answer` where it is of `kind`:
    TEXT a str, WHOLE an int that is no bool; None for an answer that is no
    JSON object, a member it does not hold and one of another type."""
    value = answer.get(key) if isinstance(answer, dict) else None
    if kind == TEXT:
        return value if isinstance(value, str) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class _Taken:
    """What the answers of a round leave while RecordStep._take takes them:
    its lines, whether a signature was written, the fields refusals lower,
    the reason a refusal asks a new measurement for, and the latest expiry
    _lower takes."""

    def __init__(self):
        self.lines, self.changed, self.lowered, self.again, self.latest = [], False, set(), None, None


class RecordFile:
    """record.json of the PoX `pox`: {pox, version, record, word, expiry,
    signatures: {set epoch: {seat: signature}}}, the record, the word and
    the signatures as 0x hex. load and write take and give the request with
    the record and the signatures as bytes, the word, the expiry, the
    version and the epochs as numbers."""

    def __init__(self, path, pox):
        self.path = str(path)
        self.pox = str(pox).lower()

    def load(self):
        """The request the file holds, None for none: an absent file, one
        that does not read or holds another form, or one of another PoX."""
        try:
            with open(self.path, encoding='utf-8') as f:
                held = json.load(f)
            if str(held['pox']).lower() != self.pox:
                return None
            return {'pox': self.pox, 'version': int(held['version']), 'record': bytes.fromhex(held['record'][2:]),
                    'word': int(held['word'], 16), 'expiry': int(held['expiry']),
                    'signatures': {int(epoch): {str(seat).lower(): bytes.fromhex(sig[2:])
                                                for seat, sig in signed.items()}
                                   for epoch, signed in held['signatures'].items()}}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def write(self, request):
        write_beside(self.path, json.dumps({
            'pox': self.pox, 'version': request['version'], 'record': '0x' + request['record'].hex(),
            'word': '0x%032x' % request['word'], 'expiry': request['expiry'],
            'signatures': {str(epoch): {seat: '0x' + sig.hex() for seat, sig in signed.items()}
                           for epoch, signed in request['signatures'].items()}}))

    def drop(self):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass


class _Round:
    """The requests of one round: each member's REST endpoints held to the
    URLs `urls` gives (record_request.Members.urls: the addresses an
    endpoint is asked at), each URL tried in turn by `ask`, in a thread of
    its own, its outcome (status, answer) or (None, why); `head_time` the
    time of the head the look that made it read."""

    def __init__(self, asks, text, ask, urls, version, epoch, digest, body, head_time):
        self.version, self.epoch, self.digest, self.body = version, epoch, digest, body
        self.head_time = head_time
        self.outcomes = {}
        self.threads = [threading.Thread(target=self._ask, args=(seat, endpoints, text, ask, urls), daemon=True,
                                         name=f"record-{seat[:10]}") for seat, endpoints in asks]
        for thread in self.threads:
            thread.start()

    def _ask(self, seat, endpoints, text, ask, urls):
        outcome = (None, "it publishes no REST address")
        for endpoint in endpoints:
            try:
                held = urls(endpoint)
            except record_request.NoAnswer as e:
                outcome = (None, str(e))
                continue
            for url in held:
                try:
                    self.outcomes[seat] = ask(url, text)
                    return
                except record_request.NoAnswer as e:
                    outcome = (None, str(e))
                except Exception as e:
                    outcome = (None, f"{type(e).__name__}: {e}")
        self.outcomes[seat] = outcome

    def done(self):
        return not any(thread.is_alive() for thread in self.threads)


class RecordStep:
    """The record step of the node `node` on the PoX bound as `pox` (a web3
    contract under the PoX's ABI) of chain `chain_id`, whose approvals
    contract is at `approvals`: its reads through `client`
    (pox_client.PoxClient), the members through `members`
    (record_request.Members), its sends through `sender` (sends.Sender), its
    signatures with `key` (the wallet's private key, bytes), its request in
    `record_file` (RecordFile). `held()` gives what the node holds (Held);
    `measure_again(kind, image)` measures the trustedzone record of `image`
    ('trustedzone') or the bench record ('bench') again. `clock` is
    time.monotonic and `ask` record_request.exchange in the agent."""

    def __init__(self, node, pox, chain_id, approvals, client, members, sender, key, record_file, held,
                 measure_again, logger, clock=time.monotonic, ask=record_request.exchange):
        self.node = str(node).lower()
        self.pox = pox
        self.chain_id = int(chain_id)
        self.approvals = approvals
        self.client = client
        self.members = members
        self.sender = sender
        self.key = bytes(key)
        self.file = record_file
        self.held = held
        self.measure_again = measure_again
        self.logger = logger
        self.clock = clock
        self.ask = ask
        self.round = None
        self.look_at = None
        self.asked_at = None
        self.said = None
        # The seats that sign no record of a version (a version: seats).
        self.refused = {}
        # The versions a member signed for another record.
        self.signed_elsewhere = set()
        # The seats not asked again for a request (its digest: seats).
        self.passed = {}
        # The versions of a members' cancel whose proof was measured again.
        self.measured = set()

    # --------------------------------------------------------------- a tick

    def tick(self, renew=False):
        """One call of the idle loop: the answers of a round that ended are
        taken, else nothing before the next look; then a look at the chain
        (_look), which with `renew` asks for the next version also while
        the record in force has more than CU_REMEASURE_MARGIN_SECONDS left
        (the standing's renewal of a changed setting). A look that fails is
        said and the next look made after LOOK_SECONDS."""
        now = self.clock()
        if self.round is not None:
            if not self.round.done():
                return
            ended, self.round = self.round, None
            self._take(ended)
        elif self.look_at is not None and now < self.look_at:
            return
        self.look_at = now + LOOK_SECONDS
        try:
            self._look(now, renew)
        except Exception as e:
            self._say(f"The record step waits: a read failed ({e})")

    def stated_word(self, t):
        """The word the node states at time `t` of what it holds
        (node_record.request_of), None where it states none."""
        request, _ = node_record.request_of(*self.held(), t)
        return None if request is None else request.word

    def _say(self, line, warning=False):
        """Logs `line` where it differs from the last line said."""
        if line != self.said:
            self.said = line
            (self.logger.warning if warning else self.logger.info)(line)

    def _head(self):
        last = self.sender.last_mined(self.pox.address)
        return self.client.at_or_past(last) if last is not None else self.client.header()

    def _view(self, name, *args, block):
        return self.client.view(name, *args, block=block)

    # --------------------------------------------------------------- a look

    def _look(self, now, renew=False):
        head = self._head()
        block = head.number
        record = self._view('recordOf', self.node, block=block)
        stored = self.file.load()
        in_force = record.admitted and record.expiresAt > head.timestamp
        if in_force and record.expiresAt - head.timestamp > CU_REMEASURE_MARGIN_SECONDS and not renew:
            self._say(f"Record version {record.version} is in force until {record.expiresAt}")
            return
        if not record.admitted and record.reason != 0 and (stored is None or stored['version'] <= record.version):
            self._cancelled(record, stored)
        bond, terms = self._view('bondOf', self.node, block=block), self._view('endTerms', block=block)
        if int(bond.amount) < int(terms.bondPerOffer):
            self._say(f"No record is asked for: the bond holds {bond.amount}, below the bond of one offer "
                      f"{terms.bondPerOffer}")
            return
        if record.version >= VERSION_MAX:
            self._say(f"No record is asked for: the version stands at {record.version}, which setRecord passes")
            return
        if stored is not None and stored['version'] > record.version + 1:
            self._say(f"The record step waits: record.json holds version {stored['version']}, the chain read at "
                      f"block {block} version {record.version}")
            return
        pending = stored if stored is not None and stored['version'] == record.version + 1 else None
        found = self.members.read(block)
        seats = found.seats
        if len(seats) > SEATS_MAX:
            self._say(f"No record is asked for: the approvals contract seats {len(seats)} members, above "
                      f"{SEATS_MAX}, whose record a committee signs")
            return
        if len(seats) < SEATS_MIN:
            self._say(f"No record is asked for: the approvals contract seats {len(seats)} members, below "
                      f"{SEATS_MIN}")
            return
        offers = [self._view('offerOf', offer, block=block).resources for offer in record.offerIds]
        if pending is None:
            pending = self._new(record, head, in_force, offers, renew)
            if pending is None:
                return
        elif not node_record.covers_together(pending['word'], offers):
            self._say(f"Record version {pending['version']} is not asked for: its word does not cover the standing "
                      f"offers")
            return
        self._pursue(pending, record, head, in_force, found, now)

    def _new(self, record, head, in_force, offers, renew=False):
        """The request of the next version made of what the node holds and
        written to record.json, None where none is made (said); a renewal
        `renew` asks for takes the expiry of the proofs it holds, the record
        in force's among them."""
        request, why = node_record.request_of(*self.held(), head.timestamp)
        if request is None:
            self._say(f"No record is asked for: {why}")
            return None
        if not node_record.covers_together(request.word, offers):
            self._say("No record is asked for: the word the node can state does not cover its standing offers")
            return None
        if in_force and request.expiry <= record.expiresAt and not renew:
            self._say(f"The renewal of record version {record.version} waits for proofs that expire after "
                      f"{record.expiresAt}")
            return None
        if request.expiry <= head.timestamp:
            self._say(f"No record is asked for: its expiry {request.expiry} is not after block {head.number}")
            return None
        pending = {'pox': self.file.pox, 'version': record.version + 1, 'record': request.record,
                   'word': request.word, 'expiry': request.expiry, 'signatures': {}}
        self.file.write(pending)
        self.logger.info(f"Record version {pending['version']}: {len(request.record)} bytes, word "
                         f"{node_record.fields_of(request.word)}, expiry {request.expiry}, written to record.json")
        return pending

    def _pursue(self, pending, record, head, in_force, found, now):
        """The pending request's road at this look, once the signatures
        record.json holds are held to it (_hold_signatures): made anew,
        passed over, set, or asked for."""
        self._hold_signatures(pending)
        version, seats = pending['version'], found.seats
        needed = node_record.threshold(len(seats))
        signed = any(pending['signatures'].values()) or version in self.signed_elsewhere
        away = self.refused.get(version, set()) & set(seats)
        expired = pending['expiry'] <= head.timestamp
        if expired or len(seats) - len(away) < needed:
            why = (f"its expiry {pending['expiry']} has passed" if expired
                   else f"{len(away)} of the {len(seats)} seats sign no record of it")
            if not signed:
                self.file.drop()
                self.look_at = now
                self._say(f"Record version {version} is made anew: {why} and no member signed it")
                return
            if in_force:
                if expired:
                    self._say(f"Record version {version} can no longer be used ({why}); it is passed over once "
                              f"record version {record.version} has expired")
                    return
            else:
                self._cancel(version, head, why)
                return
        digest = node_record.typed_digest(self.chain_id, self.approvals, self.pox.address, self.node, version,
                                          found.epoch, pending['record'], pending['word'], pending['expiry'])
        signatures = {seat: sig for seat, sig in pending['signatures'].get(found.epoch, {}).items() if seat in seats}
        certificate = node_record.certificate(signatures, seats)
        if certificate is not None:
            self._set(pending, certificate, head)
            return
        if self.asked_at is not None and now - self.asked_at < ASK_AGAIN_SECONDS:
            self.look_at = self.asked_at + ASK_AGAIN_SECONDS
            return
        passed = self.passed.get(digest, set())
        asks = [(seat, found.endpoints.get(seat, [])) for seat in seats
                if seat not in signatures and seat not in away and seat not in passed]
        if not asks:
            self._say(f"Record version {version}: {len(signatures)} of {needed} signatures, no member left to ask")
            return
        body = node_record.request_body(self.pox.address, self.node, version, found.epoch, pending['record'],
                                        pending['word'], pending['expiry'],
                                        node_record.sign_digest(self.key, digest))
        self.round = _Round(asks, node_record.body_text(body), self.ask, self.members.urls, version, found.epoch,
                            digest, body, head.timestamp)
        self.asked_at = now
        self._say(f"Record version {version} at set epoch {found.epoch}: {len(signatures)} of {needed} signatures; "
                  f"asks {len(asks)} members")

    def _hold_signatures(self, pending):
        """Each signature record.json holds recovered (node_record.recover)
        over the typed digest of the request at the signature's set epoch,
        as the request stands: one that does not recover to the seat it is
        stored under is dropped from the file, all of them said in one line,
        and its seat is not among those that signed."""
        dropped = []
        for epoch, signed in pending['signatures'].items():
            digest = node_record.typed_digest(self.chain_id, self.approvals, self.pox.address, self.node,
                                              pending['version'], epoch, pending['record'], pending['word'],
                                              pending['expiry'])
            for seat in [seat for seat, signature in signed.items() if node_record.recover(digest, signature) != seat]:
                del signed[seat]
                dropped.append(f"{seat} at set epoch {epoch}")
        if not dropped:
            return
        pending['signatures'] = {epoch: signed for epoch, signed in pending['signatures'].items() if signed}
        self.file.write(pending)
        self.logger.warning(f"Record version {pending['version']}: "
                            + (f"the signature of {dropped[0]} does not recover over the request record.json holds; "
                               f"it is dropped and that seat is asked again" if len(dropped) == 1 else
                               f"the signatures of {', '.join(dropped)} do not recover over the request record.json "
                               f"holds; they are dropped and those seats are asked again"))

    # ------------------------------------------------------------- answers

    def _take(self, ended):
        """The outcomes of the round `ended`: each signature that counts
        written to record.json under its epoch, each refusal taken by its
        road (_answer), the seats in the order of their addresses. Nothing of
        the request is changed while the round's answers are taken: the
        lowest `latest` of an `expiry` refusal that is later than the round's
        head_time and earlier than the request's expiry is kept, and _lower
        takes it with the fields refusals lower, once the round's answers are
        taken, where neither this round nor an earlier one holds a signature
        of the version. An answer whose taking raises is said for its seat,
        and the round's other answers are taken."""
        pending = self.file.load()
        if pending is None or pending['version'] != ended.version:
            return
        version = ended.version
        signed_before = any(pending['signatures'].values())
        taken = _Taken()
        for seat in sorted(ended.outcomes):
            status, answer = ended.outcomes[seat]
            try:
                self._answer(seat, status, answer, pending, ended, signed_before, taken)
            except Exception as e:
                taken.lines.append(f"{seat}'s answer was not taken")
                self.logger.warning(f"Record version {version}: the answer of {seat} was not taken "
                                    f"({type(e).__name__}: {shown(str(e))}); the round's other answers are")
        self.logger.info(f"Record version {version} at set epoch {ended.epoch}: " + "; ".join(taken.lines))
        if taken.changed or signed_before:
            return
        if taken.again is not None:
            self._measure_request_again(pending, taken.again)
            return
        if taken.lowered or taken.latest is not None:
            self._lower(pending, taken.lowered, taken.latest)

    def _answer(self, seat, status, answer, pending, ended, signed_before, taken):
        """The outcome (`status`, `answer`) of `seat` in the round `ended`
        taken into `taken` (_Taken): a signature that counts written to
        record.json under the round's epoch; a refusal by its name, each of
        its members read in the type the specification gives it (_member),
        a member of another type read as one it does not hold. The texts of
        an answer, and the text of an exchange that gave none, are said as
        utils.shown shows them."""
        version = ended.version
        if status is None:
            taken.lines.append(f"{seat} gave no answer ({shown(answer)})")
            return
        if status == 200:
            signature = node_record.answer_signature(answer, ended.body, seat, ended.digest)
            if signature is None:
                taken.lines.append(f"{seat} answered 200 with no signature that counts")
                return
            pending['signatures'].setdefault(ended.epoch, {})[seat] = signature
            self.file.write(pending)
            taken.changed = True
            taken.lines.append(f"{seat} signed")
            return
        refused = _member(answer, 'refused', TEXT)
        taken.lines.append(f"{seat} refused {'with no refusal name' if refused is None else shown(refused)} "
                           f"({status})")
        if refused in SAID_ONCE:
            self.passed.setdefault(ended.digest, set()).add(seat)
            error = _member(answer, 'error', TEXT)
            self.logger.warning(f"Record version {version}: {seat} refused the request as `{refused}` "
                                f"({'no error text' if error is None else shown(error)}); it is not asked again "
                                f"for this request")
        elif refused == 'signed':
            if not self._is_ours(answer, pending):
                self.refused.setdefault(version, set()).add(seat)
                self.signed_elsewhere.add(version)
        elif refused in ('record', 'expiry'):
            if signed_before or taken.changed:
                self.refused.setdefault(version, set()).add(seat)
            elif refused == 'expiry':
                named = _member(answer, 'latest', WHOLE)
                if (named is not None and ended.head_time < named < pending['expiry']
                        and (taken.latest is None or named < taken.latest)):
                    taken.latest = named
            else:
                reason = _member(answer, 'reason', WHOLE)
                if reason in LOWERED:
                    taken.lowered.add(LOWERED[reason])
                elif reason in MEASURED_AGAIN:
                    taken.again = reason

    @staticmethod
    def _is_ours(answer, pending):
        """Whether a `signed` refusal names the request itself as the one
        signed, each member in its type (_member)."""
        return (_member(answer, 'version', WHOLE) == pending['version']
                and _member(answer, 'record', TEXT) == '0x' + keccak(pending['record']).hex()
                and _member(answer, 'word', TEXT) == '0x%032x' % pending['word']
                and _member(answer, 'expiry', WHOLE) == pending['expiry'])

    def _lower(self, pending, fields, latest=None):
        """The request with each field of `fields` one step lower (gflops,
        storage and EPC by one, enclave memory to the next listed size) and
        its expiry `latest` where given, written to record.json; a field that
        would reach 0 drops the request, and the proof that states it is
        measured again."""
        values = node_record.fields_of(pending['word'])
        for name in fields:
            lower = node_record.listed_size(values[name] - 1) if name == 'enclaveGiB' else values[name] - 1
            if lower < 1:
                self.file.drop()
                self.measure_again('trustedzone' if name == 'gflops' else 'bench',
                                   self._first_name(pending['record']))
                self.logger.info(f"Record version {pending['version']}: its {name} cannot be lowered below 1; the "
                                 f"request is dropped and its proof measured again")
                return
            values[name] = lower
        pending['word'] = node_record.word_of(values)
        if latest is not None:
            pending['expiry'] = latest
        self.file.write(pending)
        named = sorted(fields | ({'expiry'} if latest is not None else set()))
        self.logger.info(f"Record version {pending['version']}: {', '.join(named)} lowered; word "
                         f"{values}, expiry {pending['expiry']}")

    @staticmethod
    def _first_name(record):
        names = node_record.first_line_keys(record).get('trustedzones', '')
        return names.split(',')[0] if names else None

    def _measure_request_again(self, pending, reason):
        """A `record` refusal with `reason` of a request nobody signed: the
        request is dropped, and the trustedzone record it carries measured
        again where it is the one the node holds."""
        self.file.drop()
        keys = node_record.first_line_keys(pending['record'])
        held = self.held()
        if (held.advertised is not None and 'cusig' in keys
                and keys['cusig'] == node_record.der_hex(held.advertised[1]['sig_der_hex'])):
            self.measure_again('trustedzone', held.advertised[0])
        self.logger.info(f"Record version {pending['version']} is refused for reason {reason}: the request is "
                         f"dropped and its trustedzone record measured again")

    def _cancelled(self, record, stored):
        """A record the members cancelled (`record`: recordOf, not admitted,
        its reason): the proof the reason names measured again, once a
        version, where the cancelled record (`stored`) carries the one the
        node holds or record.json holds none."""
        if record.version in self.measured:
            return
        self.measured.add(record.version)
        keys = node_record.first_line_keys(stored['record']) if stored is not None else None
        held = self.held()
        if record.reason in BENCH_REASONS:
            ours = held.bench is not None and (keys is None or keys.get('pbsig') == node_record.der_hex(
                held.bench['sig_der_hex']))
            if ours:
                self.measure_again('bench', None)
        else:
            ours = held.advertised is not None and (keys is None or keys.get('cusig') == node_record.der_hex(
                held.advertised[1]['sig_der_hex']))
            if ours:
                self.measure_again('trustedzone', held.advertised[0])
        self.logger.warning(f"The members cancelled record version {record.version - 1} (reason {record.reason})"
                            + ("; its proof is measured again" if ours else ""))

    # --------------------------------------------------------------- sends

    def _set(self, pending, certificate, head):
        """setRecord of `pending` with `certificate`: tried by eth_call at
        the head, then asked of the queue, whose send is done where recordOf
        shows the version admitted with its digest."""
        version, digest = pending['version'], keccak(pending['record'])
        key = f"setRecord:{version}"
        call = self.pox.functions.setRecord(pending['record'], pending['word'], pending['expiry'], certificate)
        if not self._held(key):
            try:
                call.call({'from': to_checksum_address(self.node)}, block_identifier=head.number)
            except ContractLogicError as e:
                self._say(f"Record version {version}: setRecord is refused at block {head.number} "
                          f"({revert_reason(e)}); nothing is sent", warning=True)
                return
        node = self.node

        def admitted(block):
            try:
                found = self.client.view('recordOf', node, block=block)
            except ReadEnd:
                return None
            return bool(found.admitted) and int(found.version) == version and bytes(found.digest) == digest
        status = self.sender.want(key, call, 'record', admitted)
        self._say(f"Record version {version}: setRecord {status.state}")

    def _cancel(self, version, head, why):
        """The node's own cancelRecord(node, 0), which passes version
        `version` over: tried by eth_call at the head, then asked of the
        queue, done where recordOf shows the version stored."""
        key = f"cancelRecord:{version}"
        call = self.pox.functions.cancelRecord(to_checksum_address(self.node), 0)
        if not self._held(key):
            try:
                call.call({'from': to_checksum_address(self.node)}, block_identifier=head.number)
            except ContractLogicError as e:
                self._say(f"Record version {version} can no longer be used ({why}); cancelRecord is refused at "
                          f"block {head.number} ({revert_reason(e)})", warning=True)
                return
        node = self.node

        def passed(block):
            try:
                return int(self.client.view('recordOf', node, block=block).version) >= version
            except ReadEnd:
                return None
        status = self.sender.want(key, call, 'record', passed)
        self._say(f"Record version {version} can no longer be used ({why}): cancelRecord {status.state}")

    def _held(self, key):
        status = self.sender.status(key)
        return status is not None and status.state in sends.HELD
