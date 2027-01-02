"""The capability record of a trustedzone's integration test
(pox-smart-contract-litvm spec/capability-record.json): the two
integration-bucket objects parsed, the record admitted in its v2 form (the
closing nonce, the closing checks and the rate bound), persisted per network
in capability.json and expired."""
import json
import os
import re
import threading

from cryptography import x509
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed
from eth_keys import keys
from eth_keys.exceptions import BadSignature
from eth_utils import keccak

import json_bound
from constants import (BENCHMARK_FULL_ROUNDS, BENCHMARK_MAX_SECONDS, BENCHMARK_OPS_PER_ROUND, CU_MAX_GFLOPS,
                       CU_REMEASURE_MARGIN_SECONDS, CU_TTL_SECONDS, CU_VERSION_MIN, RATE_ALLOWANCE_SECONDS,
                       RATE_TOLERANCE_PERCENT)
from utils import write_beside

RECORD_TAG = 'etny-cu'
# The form of the trustedzone record line (pox-smart-contract-litvm
# spec/capability-record.json): the closing statement over n1 (close_nonce),
# fourteen | fields, the salt in field 8 (lineLayout).
RECORD_VERSION_V2 = 'v2'
LINE_FIELDS = {RECORD_VERSION_V2: 14}
# The names of the record line's fields, in order.
LINE_FIELD_NAMES = {
    RECORD_VERSION_V2: ('tag', 'version', 'network', 'node', 'gflops', 'cuv', 'validator', 'nonce', 'salt', 't0',
                        't1', 'sig0', 'sig1', 'last'),
}
# The tag of the closing nonce's preimage: n1 = keccak256("ecld-close-1" ||
# n0 || salt || keccak256(utf8(outcome))) (capability-record.json closeNonce).
CLOSE_NONCE_TAG = b'ecld-close-1'
# A plain decimal: "0" or a digit 1-9 followed by digits, ASCII only.
PLAIN_DECIMAL_RE = re.compile(r'0|[1-9][0-9]*', re.ASCII)
CAPABILITY_OBJECT = 'capability.etny'
CAPABILITY_TIME_OBJECT = 'capability.time.etny'
# The keys of a GET /validator/time answer, one JSON object per line of
# capability.time.etny.
TIME_ANSWER_KEYS = ('validator', 'node', 'nonce', 't', 'block', 'sig')
# The tag of the time statement's preimage: tag || chainId uint256 BE ||
# registry (20) || node (20) || nonce (32) || t uint64 BE || block uint64 BE,
# keccak256-digested and signed without an EIP-191 prefix.
TIME_TAG = b'ecas-time-1'
# The platform requirement whose images' records are admitted.
ADMITTED_REQUIREMENT = 'dcap'

ADDRESS_RE = re.compile(r'^0x[0-9a-fA-F]{40}$')
NONCE_RE = re.compile(r'^0x[0-9a-fA-F]{64}$')
SIG_RE = re.compile(r'^0x[0-9a-fA-F]{130}$')
DER_HEX_RE = re.compile(r'^[0-9a-f]+$')

# The enclave sizes a bench record states, in GiB: the probe of each size is
# its own measurement.
ENCLAVE_SIZES_GIB = (1, 2, 4, 8, 16, 32, 64)


def parse_record_object(text, name, forms):
    """A record object parsed: {line, fields, version, sig_der_hex,
    platform_line}. The object `name` is three LF-terminated lines: the
    record line, its DER signature as lower-case hex, the platform line.
    `forms` is {(tag, version): field count} of the line forms admitted.
    Raises ValueError on any other shape."""
    if not isinstance(text, str):
        raise ValueError(f'{name} is not text')
    lines = text.split('\n')
    if len(lines) < 3:
        raise ValueError(f'{name} does not have three lines')
    line, sig_der_hex, platform_line = lines[0], lines[1].strip(), lines[2]
    fields = line.split('|')
    count = forms.get(tuple(fields[:2]))
    if count is None:
        tags = ', '.join(f'{tag}|{version}' for tag, version in forms)
        raise ValueError(f'the record line is not tagged {tags}')
    if len(fields) != count:
        raise ValueError(f'the record line has {len(fields)} fields, not {count}')
    if not sig_der_hex or not DER_HEX_RE.match(sig_der_hex) or len(sig_der_hex) % 2:
        raise ValueError('the record signature is not lower-case hex')
    return {'line': line, 'fields': fields, 'version': fields[1], 'sig_der_hex': sig_der_hex,
            'platform_line': platform_line}


def parse_capability_etny(text):
    """capability.etny parsed (parse_record_object): the record line tagged
    etny-cu|v2 with LINE_FIELDS['v2'] fields, plus {named}: {field name:
    text} by LINE_FIELD_NAMES. Raises ValueError on any other shape."""
    parsed = parse_record_object(text, CAPABILITY_OBJECT,
                                 {(RECORD_TAG, version): count for version, count in LINE_FIELDS.items()})
    parsed['named'] = dict(zip(LINE_FIELD_NAMES[parsed['version']], parsed['fields']))
    return parsed


def close_nonce(n0, salt, outcome):
    """n1 = keccak256("ecld-close-1" || n0 || salt || keccak256(utf8(outcome)))
    as 0x-prefixed lower-case hex (capability-record.json closeNonce): the
    nonce of the closing time statement of a record or a bench line,
    `n0` and `salt` 0x-prefixed 32-byte hex, `outcome` the record's
    <gflops>|<cuv>|<last field>."""
    preimage = (CLOSE_NONCE_TAG + bytes.fromhex(str(n0)[2:]) + bytes.fromhex(str(salt)[2:])
                + keccak(str(outcome).encode('utf-8')))
    return '0x' + keccak(preimage).hex()


def record_work(workers):
    """The fixed work of the trustedzone record's benchmark: BENCHMARK_FULL_ROUNDS
    x `workers` x BENCHMARK_OPS_PER_ROUND (capability-record.json rateBound
    recordWork)."""
    return BENCHMARK_FULL_ROUNDS * int(workers) * BENCHMARK_OPS_PER_ROUND


def above_rate_bound(gflops, window, work):
    """Whether `gflops` measured over an attested window of `window` seconds
    is above the rate bound of work `work` (capability-record.json
    rateBound): gflops x 100 x (window - A) x 10^9 > work x (100 + T), A
    RATE_ALLOWANCE_SECONDS and T RATE_TOLERANCE_PERCENT; a window at or below
    A bounds nothing."""
    span = int(window) - RATE_ALLOWANCE_SECONDS
    if span <= 0:
        return False
    return int(gflops) * 100 * span * 10**9 > int(work) * (100 + RATE_TOLERANCE_PERCENT)


def time_statement_bodies(text, name):
    """The two lines of a time object (capability.time.etny,
    probe.time.<g>.etny) as written: [opening, closing], each line with a
    trailing CR removed. Raises ValueError unless it holds exactly two
    non-empty lines."""
    if not isinstance(text, str):
        raise ValueError(f'{name} is not text')
    lines = [line.rstrip('\r') for line in text.split('\n') if line.strip()]
    if len(lines) != 2:
        raise ValueError(f'{name} has {len(lines)} statements, not 2')
    return lines


def closing_check(statements, bodies, chain_id, registry, node, validator, n0, salt, outcome, t0, t1, sig0, sig1):
    """The closing checks of a timed record in the close nonce's form, as a
    reader that holds both answers' bodies makes them
    (capability-record.json closingChecks): None when they pass, else
    '<check>: <why>' naming the first that fails, in this order:
    equalBodies, the closing answer's body (`bodies[1]`) equal to the
    opening one's; the two answers (`statements`) naming the record's node,
    validator, times and signatures; closeNonce, the opening statement over
    `n0` and the closing one over n1 = close_nonce(n0, salt, outcome), each
    recovering to `validator` over `chain_id` and `registry`; times, t1 at
    least t0; blocks, the closing answer's block at least the opening
    one's."""
    if bodies[0] == bodies[1]:
        return 'equalBodies: the closing answer is the opening one'
    n1 = close_nonce(n0, salt, outcome)
    for index, (statement, nonce, t, sig) in enumerate(zip(statements, (n0, n1), (t0, t1), (sig0, sig1))):
        if (statement['validator'].lower() != validator or statement['node'].lower() != node
                or statement['t'] != t or statement['sig'].lower() != sig.lower()):
            return f'statements: time statement {index} does not match the record line'
        if statement['nonce'].lower() != nonce.lower():
            return (f'closeNonce: time statement {index} is over {statement["nonce"].lower()}, not over '
                    f'{"n0" if index == 0 else "n1"} {nonce.lower()}')
        recovered = recover_time_statement_signer(chain_id, registry, statement)
        if recovered != validator:
            return f'closeNonce: time statement {index} recovers to {recovered}, not to {validator}'
    if t1 < t0:
        return f'times: t1 {t1} is below t0 {t0}'
    if statements[1]['block'] < statements[0]['block']:
        return f'blocks: block1 {statements[1]["block"]} is below block0 {statements[0]["block"]}'
    return None


def _time_answer(raw, index):
    """The time statement `raw`, the line at `index` of a time object, as
    the dict of its six keys. Its numbers are read by json_bound's
    whole_number and no_number: an integer literal of more than
    json_bound.WHOLE_DIGITS_MAX digits and a number with a fraction or an
    exponent are read as null, not converted, and refused as t or block.
    Raises ValueError naming the first rule the statement fails."""
    try:
        answer = json_bound.loads(raw, parse_int=json_bound.whole_number, parse_float=json_bound.no_number)
    except ValueError:
        raise ValueError(f'time statement {index} is not JSON')
    if not isinstance(answer, dict) or set(answer) != set(TIME_ANSWER_KEYS):
        raise ValueError(f'time statement {index} does not have the keys {", ".join(TIME_ANSWER_KEYS)}')
    for key in ('validator', 'node'):
        if not isinstance(answer[key], str) or not ADDRESS_RE.match(answer[key]):
            raise ValueError(f'time statement {index}: {key} is not an address')
    if not isinstance(answer['nonce'], str) or not NONCE_RE.match(answer['nonce']):
        raise ValueError(f'time statement {index}: nonce is not 32 bytes of 0x hex')
    for key in ('t', 'block'):
        if isinstance(answer[key], bool) or not isinstance(answer[key], int) or answer[key] < 0:
            raise ValueError(f'time statement {index}: {key} is not a non-negative integer')
    if not isinstance(answer['sig'], str) or not SIG_RE.match(answer['sig']):
        raise ValueError(f'time statement {index}: sig is not a 65-byte serialization')
    return answer


def parse_capability_time_etny(text, name=CAPABILITY_TIME_OBJECT):
    """A time object (capability.time.etny, probe.time.<g>.etny) parsed:
    [t0, t1], the two GET /validator/time answers (the six keys of
    TIME_ANSWER_KEYS each), one JSON object per LF-terminated line, t0
    first. Raises ValueError on any other shape."""
    lines = time_statement_bodies(text, name)
    return [_time_answer(lines[0], 0), _time_answer(lines[1], 1)]


def time_statement_digest(chain_id, registry, node, nonce, t, block):
    """keccak256 of the 131-byte time statement preimage."""
    preimage = (TIME_TAG + int(chain_id).to_bytes(32, 'big')
                + bytes.fromhex(registry[2:]) + bytes.fromhex(node[2:]) + bytes.fromhex(nonce[2:])
                + int(t).to_bytes(8, 'big') + int(block).to_bytes(8, 'big'))
    return keccak(preimage)


def recover_time_statement_signer(chain_id, registry, answer):
    """The lower-case address `answer['sig']` recovers to over the statement
    rebuilt with `chain_id` and `registry`, or None when it recovers to none
    (a v other than 27 or 28, r or s out of range)."""
    sig = bytes.fromhex(answer['sig'][2:])
    v = sig[64]
    if v not in (27, 28):
        return None
    digest = time_statement_digest(chain_id, registry, answer['node'], answer['nonce'], answer['t'], answer['block'])
    try:
        signature = keys.Signature(vrs=(v - 27, int.from_bytes(sig[:32], 'big'), int.from_bytes(sig[32:64], 'big')))
        return signature.recover_public_key_from_msg_hash(digest).to_address().lower()
    except (BadSignature, ValueError):
        return None


def record_expired(t1, now):
    """Whether a record whose benchmark ended at `t1` has reached CU_TTL_SECONDS."""
    return int(now) >= int(t1) + CU_TTL_SECONDS


def remeasure_due(passed_at, now):
    """Whether a test passed at `passed_at` is CU_REMEASURE_MARGIN_SECONDS
    from its record's CU_TTL_SECONDS, when it runs again."""
    return int(passed_at) + CU_TTL_SECONDS - CU_REMEASURE_MARGIN_SECONDS <= int(now)


def _int_field(named, name):
    value = named[name]
    if not value.isdigit() or not value.isascii():
        raise ValueError(f'{name} is not a decimal integer')
    return int(value)


def heap_and_workers(field):
    """(heap, workers) of a trustedzone record line's last field, which is
    exactly the two entries heap=<SCONE_HEAP>;workers=<n>, the heap not
    empty and the worker count a plain decimal (capability-record.json
    lineLayout; bench-record.json readings.trustedzoneField). Raises
    ValueError on any other field, a bench line's five readings
    included."""
    entries = field.split(';')
    if (len(entries) != 2 or not entries[0].startswith('heap=') or not entries[1].startswith('workers=')
            or entries[0] == 'heap='):
        raise ValueError('the last field is not heap=<heap>;workers=<n>')
    workers = entries[1][len('workers='):]
    if not PLAIN_DECIMAL_RE.fullmatch(workers):
        raise ValueError('workers is not a plain decimal')
    return entries[0][len('heap='):], int(workers)


def network_field(chain_id, pox):
    """The record line's network field as the trustedzone writes it,
    `<chainId>:<pox>`, with the address lower-cased for the compare."""
    return f'{int(chain_id)}:{str(pox).lower()}'


def capability_record_from(capability_etny, capability_time_etny, node_address, requirement, has_validator_set,
                           now, chain_id, pox, registry, is_seated):
    """(record, None) when the integration test's objects make an admitted
    record, (None, reason) otherwise. Admitted: capability.etny parses
    (parse_capability_etny), the line's node is `node_address` lower-cased,
    its network is `chain_id` and `pox` (network_field, the address compared
    case-insensitively), its validator and both signature fields are
    non-empty, capability.time.etny exists with two statements naming the
    line's node, validator, times and signatures, each recovering over
    `chain_id` and `registry` to the validator, `is_seated(validator)` holds,
    t1 is within CU_TTL_SECONDS of `now`, gflops is at most CU_MAX_GFLOPS,
    cuv is at least CU_VERSION_MIN, `requirement` is dcap and
    `has_validator_set` holds; and the closing checks pass (closing_check,
    the outcome <gflops>|<cuv>|<last field>), t1 - t0 is at most
    BENCHMARK_MAX_SECONDS and gflops is within the rate bound of the window
    (above_rate_bound over record_work(workers)); a refusal by a closing
    check or the rate bound reads '<check>: <why>' (closingChecks names).

    The record: the line's fields (version, network, node, gflops, cuv,
    validator, nonce, salt, t0, t1, sig0, sig1, heap, workers), line,
    sig_der_hex, platform_line, block0 and block1 from the statements, and
    the two raw texts. gflops (field 4) is the node's attested GFLOPS; one CU
    is 100 GFLOPS."""
    if requirement != ADMITTED_REQUIREMENT:
        return None, f'the image requires {requirement}, not {ADMITTED_REQUIREMENT}'
    if not has_validator_set:
        return None, 'the network has no validator set'
    if capability_etny is None:
        return None, f'no {CAPABILITY_OBJECT}'
    try:
        parsed = parse_capability_etny(capability_etny)
        named = parsed['named']
        version = parsed['version']
        network, node, validator, nonce = named['network'], named['node'], named['validator'], named['nonce']
        sig0, sig1, salt = named['sig0'], named['sig1'], named['salt']
        gflops = _int_field(named, 'gflops')
        cuv = _int_field(named, 'cuv')
        t0 = _int_field(named, 't0')
        t1 = _int_field(named, 't1')
        heap, workers = heap_and_workers(named['last'])
        if not NONCE_RE.match(salt):
            raise ValueError('the salt is not 32 bytes of 0x hex')
    except ValueError as e:
        return None, f'{CAPABILITY_OBJECT}: {e}'
    if node != str(node_address).lower():
        return None, f'the record names node {node}, not {str(node_address).lower()}'
    if network.lower() != network_field(chain_id, pox):
        return None, f'the record names network {network}, not {network_field(chain_id, pox)}'
    if not validator:
        return None, 'the record carries no validator (host time)'
    if not sig0 or not sig1:
        return None, 'the record carries an empty time statement signature'
    if capability_time_etny is None:
        return None, f'no {CAPABILITY_TIME_OBJECT}'
    try:
        bodies = time_statement_bodies(capability_time_etny, CAPABILITY_TIME_OBJECT)
        statements = parse_capability_time_etny(capability_time_etny)
    except ValueError as e:
        return None, f'{CAPABILITY_TIME_OBJECT}: {e}'
    outcome = f"{named['gflops']}|{named['cuv']}|{named['last']}"
    refused = closing_check(statements, bodies, chain_id, registry, node, validator, nonce, salt, outcome,
                            t0, t1, sig0, sig1)
    if refused is not None:
        return None, refused
    if t1 - t0 > BENCHMARK_MAX_SECONDS:
        return None, f'run too long: t0 {t0}, t1 {t1} (at most BENCHMARK_MAX_SECONDS {BENCHMARK_MAX_SECONDS})'
    if above_rate_bound(gflops, t1 - t0, record_work(workers)):
        return None, (f'rateBound: gflops {gflops} over a window of {t1 - t0} s is above the rate bound of '
                      f'{workers} workers')
    if not is_seated(validator):
        return None, f'validator {validator} is not seated'
    if abs(int(now) - t1) > CU_TTL_SECONDS:
        return None, f't1 {t1} is outside CU_TTL_SECONDS of now'
    if gflops > CU_MAX_GFLOPS:
        return None, f'gflops {gflops} is above CU_MAX_GFLOPS {CU_MAX_GFLOPS}'
    if cuv < CU_VERSION_MIN:
        return None, f'cuv {cuv} is below CU_VERSION_MIN {CU_VERSION_MIN}'
    record = {
        'line': parsed['line'],
        'version': version,
        'network': network,
        'node': node,
        'gflops': gflops,
        'cuv': cuv,
        'validator': validator,
        'nonce': nonce,
        'salt': salt,
        't0': t0,
        't1': t1,
        'sig0': sig0,
        'sig1': sig1,
        'heap': heap,
        'workers': workers,
        'sig_der_hex': parsed['sig_der_hex'],
        'platform_line': parsed['platform_line'],
        'block0': statements[0]['block'],
        'block1': statements[1]['block'],
        'capability_etny': capability_etny,
        'capability_time_etny': capability_time_etny,
    }
    return record, None


def record_current(record):
    """Whether a stored record is one the agent advertises: it carries gflops
    and its cuv is at least CU_VERSION_MIN."""
    return 'gflops' in record and int(record.get('cuv') or 0) >= CU_VERSION_MIN


class RecordStore:
    """node/<network>/capability.json: {image name: {image_hash, passed_at,
    store_user, record, probe_first_pending}} for the passed integration
    tests of the network, `store_user` true: the test's enclaves reached the
    object store with a user of their own, `record` the dict of
    capability_record_from or None; an entry
    whose record load() dropped, or whose last pass admitted none where one
    is expected (put_pass), also carries retest_pending true until the
    next put. Every change is written as a whole snapshot beside the file and
    moved over it (utils.write_beside): each handle of the network holds a
    store of the one file."""

    def __init__(self, filepath):
        self.filepath = str(filepath)
        self._lock = threading.RLock()
        self.entries = {}
        # The images whose entry load() dropped for want of `store_user`.
        self.forgotten = set()
        self.load()

    def load(self):
        """Reads the file; an absent or unreadable file is an empty store. An
        entry without `store_user` is dropped with its record, its image kept
        in `forgotten`; a stored record that is not record_current is
        dropped, its passed test kept with retest_pending set; and the file
        is written where either was."""
        with self._lock:
            try:
                with open(self.filepath) as f:
                    loaded = json.load(f)
            except (OSError, ValueError):
                loaded = {}
            loaded = loaded if isinstance(loaded, dict) else {}
            self.entries = {image: entry for image, entry in loaded.items()
                            if isinstance(entry, dict) and entry.get('store_user') is True}
            self.forgotten = loaded.keys() - self.entries.keys()
            dropped = [image for image, entry in self.entries.items()
                       if entry.get('record') is not None and not record_current(entry['record'])]
            for image in dropped:
                self.entries[image].update(record=None, probe_first_pending=False, retest_pending=True)
            if dropped or self.forgotten:
                self._write()
            return self.entries

    def _write(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.filepath)), exist_ok=True)
        write_beside(self.filepath, json.dumps(self.entries))

    def get(self, image):
        return self.entries.get(image)

    def put(self, image, image_hash, passed_at, record):
        """Records a passed test; a record arms the probe-first flag of its
        first order."""
        with self._lock:
            self.entries[image] = {
                'image_hash': image_hash,
                'passed_at': int(passed_at),
                'store_user': True,
                'record': record,
                'probe_first_pending': record is not None,
            }
            self._write()

    def put_pass(self, image, image_hash, passed_at):
        """Records a passed test that admitted no record where one is
        expected of it: the record that stands and its probe-first flag stay
        under the image the test passed on, and the test is marked to run
        again (retest_pending, held in the file) until the next put."""
        with self._lock:
            entry = self.entries.get(image) or {}
            self.entries[image] = {
                'image_hash': image_hash,
                'passed_at': int(passed_at),
                'store_user': True,
                'record': entry.get('record'),
                'probe_first_pending': bool(entry.get('probe_first_pending')),
                'retest_pending': True,
            }
            self._write()

    def drop(self, image):
        """Forgets the test and its record."""
        with self._lock:
            if image in self.entries:
                del self.entries[image]
                self._write()

    def drop_for_retest(self, image):
        """Keeps the passed test, drops its record and marks the test to run
        again (retest_pending, held in the file) until the next put."""
        with self._lock:
            entry = self.entries.get(image)
            if entry is not None:
                entry.update(record=None, probe_first_pending=False, retest_pending=True)
                self._write()

    def drop_record(self, image):
        """Keeps the passed test, drops its record."""
        with self._lock:
            entry = self.entries.get(image)
            if entry and entry.get('record') is not None:
                entry['record'] = None
                entry['probe_first_pending'] = False
                self._write()

    def probe_first_pending(self, image):
        entry = self.entries.get(image)
        return bool(entry and entry.get('probe_first_pending'))

    def retest_pending(self, image):
        """Whether `image`'s last pass admitted no record (put_pass) or its
        record was dropped (load, drop_for_retest), and no put has followed:
        its integration test runs again, the pass standing."""
        entry = self.entries.get(image)
        return bool(entry and entry.get('retest_pending'))

    def consume_probe_first(self, image):
        """Clears the flag; whether it was set."""
        with self._lock:
            entry = self.entries.get(image)
            if not entry or not entry.get('probe_first_pending'):
                return False
            entry['probe_first_pending'] = False
            self._write()
            return True

    def records(self, now):
        """{image: record} of the entries holding a record not expired at `now`."""
        return {image: entry['record'] for image, entry in self.entries.items()
                if entry.get('record') is not None and not record_expired(entry['record']['t1'], now)}

    def advertised(self, runnable, now):
        """(image, record) of the node's advertised record: among the
        unexpired records of the images in `runnable`, the one with the
        newest t1 (the image name the tie-breaker); None without one."""
        candidates = [(record['t1'], image, record) for image, record in self.records(now).items() if image in runnable]
        if not candidates:
            return None
        _, image, record = max(candidates, key=lambda item: (item[0], item[1]))
        return image, record

    def remeasure_due(self, now):
        """The images whose test is due again (remeasure_due)."""
        return {image for image, entry in self.entries.items() if remeasure_due(entry['passed_at'], now)}

    def expired(self, now):
        """The images whose record has reached CU_TTL_SECONDS."""
        return {image for image, entry in self.entries.items()
                if entry.get('record') is not None and record_expired(entry['record']['t1'], now)}


def p384_public_key(cert_text):
    """The P-384 public key of a certificate as the image registry holds it:
    a PEM certificate or PEM public key, or the DER of either as hex with or
    without 0x. None for anything else, a key on another curve included."""
    text = str(cert_text or '').strip()
    if not text:
        return None
    loaders = []
    if '-----BEGIN' in text:
        data = text.encode('utf-8')
        if 'CERTIFICATE' in text:
            loaders.append(lambda d: x509.load_pem_x509_certificate(d, default_backend()).public_key())
        else:
            loaders.append(lambda d: serialization.load_pem_public_key(d, default_backend()))
    else:
        try:
            data = bytes.fromhex(text[2:] if text.lower().startswith('0x') else text)
        except ValueError:
            return None
        loaders.append(lambda d: x509.load_der_x509_certificate(d, default_backend()).public_key())
        loaders.append(lambda d: serialization.load_der_public_key(d, default_backend()))
    for load in loaders:
        try:
            key = load(data)
        except Exception:
            continue
        if isinstance(key, ec.EllipticCurvePublicKey) and isinstance(key.curve, ec.SECP384R1):
            return key
    return None


def verify_p384(cert_text, message, der_hex):
    """Whether `der_hex` (an ECDSA P-384 signature, DER, hex with or without
    0x) verifies over SHA-256 of `message` (text or bytes) under the key of
    `cert_text` (p384_public_key): the trustedzones' signData / sign_data
    scheme a probe's bench record is signed with (bench_record)."""
    key = p384_public_key(cert_text)
    if key is None:
        return False
    try:
        signature = bytes.fromhex(der_hex[2:] if str(der_hex).lower().startswith('0x') else der_hex)
    except (ValueError, TypeError):
        return False
    data = message.encode('utf-8') if isinstance(message, str) else bytes(message)
    digest = hashes.Hash(hashes.SHA256(), default_backend())
    digest.update(data)
    try:
        key.verify(signature, digest.finalize(), ec.ECDSA(Prehashed(hashes.SHA256())))
    except Exception:
        return False
    return True
