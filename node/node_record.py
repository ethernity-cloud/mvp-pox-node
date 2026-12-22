"""The node's record on a PoX 2.0 network, as the members of the validator
set sign it and setRecord takes it (pox-smart-contract-litvm
spec/approvals.json `recordBytes`, spec/metadata-keys.md,
spec/record-request.json).

The record's bytes (record_bytes) are UTF-8 text of two lines joined by LF:
the metadata4 form (`trustedzones=`, `ipfs=`, the cu keys of the
trustedzone record, the pb keys of the bench record), then the metadata3
form (the geography, the cu keys, the pb keys); at most MAX_RECORD_BYTES. A
record of an enclave whose session holds a tag secret carries `cutag`
directly after `cusig` and `pbtag` directly after `pbsig`, copied from the
fourth line of capability.etny and probe.<g>.etny (tag_of).

The record word (word_of, spec/records.json `resourceRecord`) states what
the record proves: with a trustedzone record (attested_word) its GFLOPS,
the enclave memory, storage and EPC units its bench record proves as far as
the operator's settings allow, and the cores, memory and bandwidth the node
reads; of -unsafe trustedzones alone (unsafe_word) UNSAFE_GFLOPS and the
node's readings. Its expiry is the earlier of the proofs' t1 plus
CU_TTL_SECONDS (attested_expiry), or the newest block's time plus
CU_TTL_SECONDS less UNSAFE_EXPIRY_MARGIN_SECONDS (unsafe_expiry).
request_of makes the record, its word and its expiry from what the node
holds, or says why it makes none."""
import re
from collections import namedtuple

import bench_record
import capability
import offer_shape
from constants import CU_TTL_SECONDS
from utils import UNSAFE_TRUSTEDZONE_SUFFIX

# The most bytes of a record (setRecord "record too long"; record-request.json
# request.keys `record`).
MAX_RECORD_BYTES = 4096
# A tag of suite 2 as an enclave writes it: 64 lower-case hex digits.
TAG_RE = re.compile(r'[0-9a-f]{64}')
# The record word's fields in the low 128 bits, (name, first bit, bits)
# (records.json resourceRecord).
WORD_FIELDS = (('cpu', 0, 16), ('memGB', 16, 16), ('storageGB', 32, 16), ('bandwidthMbps', 48, 16),
               ('enclaveGiB', 64, 16), ('epcUnits', 80, 16), ('gflops', 96, 32))
# The fields an offer states from 1 to offer_shape.OFFER_RESOURCE_MAX
# (records.json resourceRecord conversions addDPRequestV2): a word with one
# of them at 0 carries no offer.
OFFER_FIELDS = ('cpu', 'memGB', 'storageGB', 'bandwidthMbps')
# The EPC unit of a word, MiB (records.json resourceRecord epcUnits).
EPC_UNIT_MIB = 64
# The GFLOPS a record of -unsafe trustedzones alone states, the most the
# members take (record-request.json mayState.unsafeOnly).
UNSAFE_GFLOPS = 100
# The node states the expiry of such a record at the newest block's time plus
# CU_TTL_SECONDS less this (record-request.json mayState.unsafeOnly expiry).
UNSAFE_EXPIRY_MARGIN_SECONDS = 3600
# The least free memory, GiB, at which a node of -unsafe trustedzones alone
# makes a record: the smallest listed enclave size.
UNSAFE_MEMORY_MIN_GIB = min(capability.ENCLAVE_SIZES_GIB)

# What the node reads of its machine and its settings for a word: its
# cores, the memory and storage its offer states (offer_shape), its
# bandwidth, the operator's enclave memory (GiB) and EPC (MiB) settings (0:
# none), and its EPC claim in MiB (epc_claim.read_claim; None: not read).
Readings = namedtuple('Readings', 'cpu memory_gib storage_gib bandwidth enclave_setting epc_setting epc_claim')
# A record as the node asks for it: its bytes, its word and its expiry.
Request = namedtuple('Request', 'record word expiry')


def tag_of(text):
    """The tag of suite 2 in the record object `text` (capability.etny,
    probe.<g>.etny): its fourth line, split at LF, where that line is
    exactly 64 lower-case hex digits; None for any other line and for an
    object of three lines."""
    if not isinstance(text, str):
        return None
    lines = text.split('\n')
    if len(lines) < 4 or not TAG_RE.fullmatch(lines[3]):
        return None
    return lines[3]


def ordered_names(names, first=None):
    """The trustedzone names of a record's `trustedzones=`: `first`, the
    trustedzone whose record the record carries, and after it the other
    `names` sorted; all of them sorted without one."""
    rest = sorted(name for name in names if name != first)
    return [first] + rest if first is not None else rest


def _without_prefix(text):
    text = str(text)
    return (text[2:] if text.lower().startswith('0x') else text).lower()


def metadata4(names, peer_id, trustedzone=None, bench=None):
    """The record's first line: trustedzones=<names>;ipfs=<peer id>, then,
    with the trustedzone record `trustedzone` (capability.capability_record_from),
    cugflops, cuv, cuat (t1), cusig (the DER hex without 0x), cutag where
    its capability.etny carries a tag (tag_of), cuheap and cuworkers; then,
    beside it, the bench record `bench`'s pb keys (bench_record.METADATA4_KEYS)
    with pbtag directly after pbsig where its probe.<g>.etny carries one. A
    bench record is carried beside a trustedzone record alone."""
    entries = [f"trustedzones={','.join(names)}", f"ipfs={peer_id}"]
    if trustedzone is None:
        return ';'.join(entries)
    entries += [f"cugflops={trustedzone['gflops']}", f"cuv={trustedzone['cuv']}", f"cuat={trustedzone['t1']}",
                f"cusig={_without_prefix(trustedzone['sig_der_hex'])}"]
    tag = tag_of(trustedzone.get('capability_etny'))
    if tag is not None:
        entries.append(f"cutag={tag}")
    entries += [f"cuheap={trustedzone['heap']}", f"cuworkers={trustedzone['workers']}"]
    if bench is not None:
        keys = bench_record.record_keys(bench)
        for name in bench_record.METADATA4_KEYS:
            entries.append(f"{name}={keys[name]}")
            if name == 'pbsig':
                tag = tag_of(bench.get('probe_etny'))
                if tag is not None:
                    entries.append(f"pbtag={tag}")
    return ';'.join(entries)


def metadata3(geography, trustedzone=None, bench=None):
    """The record's second line: the geography (possibly empty), then, with
    the trustedzone record `trustedzone`, cuval, cun, cus, cut0, cut1, cub0,
    cub1, cusig0 and cusig1, and beside it the bench record `bench`'s pb keys
    (bench_record.METADATA3_KEYS)."""
    entries = [geography or '']
    if trustedzone is None:
        return ';'.join(entries)
    entries += [f"cuval={trustedzone['validator']}", f"cun={trustedzone['nonce']}", f"cus={trustedzone['salt']}",
                f"cut0={trustedzone['t0']}", f"cut1={trustedzone['t1']}", f"cub0={trustedzone['block0']}",
                f"cub1={trustedzone['block1']}", f"cusig0={trustedzone['sig0']}", f"cusig1={trustedzone['sig1']}"]
    if bench is not None:
        keys = bench_record.record_keys(bench)
        entries += [f"{name}={keys[name]}" for name in bench_record.METADATA3_KEYS]
    return ';'.join(entries)


def record_bytes(names, peer_id, geography, trustedzone=None, bench=None):
    """The record's bytes: metadata4, LF, metadata3, as UTF-8. Raises
    ValueError for bytes above MAX_RECORD_BYTES, which setRecord refuses."""
    data = (metadata4(names, peer_id, trustedzone, bench) + '\n'
            + metadata3(geography, trustedzone, bench)).encode('utf-8')
    if len(data) > MAX_RECORD_BYTES:
        raise ValueError(f"the record is {len(data)} bytes, above {MAX_RECORD_BYTES}")
    return data


# ---------------------------------------------------------------- the word

def word_of(fields):
    """The record word of `fields` ({name: value} of WORD_FIELDS, a missing
    one 0). Raises ValueError for a value outside its bits."""
    word = 0
    for name, at, bits in WORD_FIELDS:
        value = int(fields.get(name, 0))
        if not 0 <= value < 1 << bits:
            raise ValueError(f"{name} {value} is outside {bits} bits")
        word |= value << at
    return word


def fields_of(word):
    """{name: value} of the record word `word`'s fields; only its low 128
    bits are the record."""
    return {name: (int(word) >> at) & ((1 << bits) - 1) for name, at, bits in WORD_FIELDS}


def covers(word, demand):
    """Whether the word `word` covers `demand`: each of its fields at least
    the demand's (records.json resourceRecord rule)."""
    have, want = fields_of(word), fields_of(demand)
    return all(have[name] >= want[name] for name, _, _ in WORD_FIELDS)


def covers_together(word, offers):
    """Whether the word `word` covers the offers' records `offers` together,
    field by field their sum, as setRecord holds a node's standing offers
    inside its word ("offers above the record")."""
    have = fields_of(word)
    for name, _, _ in WORD_FIELDS:
        if sum(fields_of(offer)[name] for offer in offers) > have[name]:
            return False
    return True


def listed_size(bound):
    """The largest listed enclave size (capability.ENCLAVE_SIZES_GIB) at or
    below `bound` GiB, 0 for none."""
    sizes = [size for size in capability.ENCLAVE_SIZES_GIB if size <= int(bound)]
    return sizes[-1] if sizes else 0


def _offered(readings):
    """The cores, memory, storage and bandwidth fields as the node's offer
    states them: each at most offer_shape.OFFER_RESOURCE_MAX."""
    return {'cpu': min(offer_shape.OFFER_RESOURCE_MAX, max(0, int(readings.cpu))),
            'memGB': min(offer_shape.OFFER_RESOURCE_MAX, max(0, int(readings.memory_gib))),
            'storageGB': min(offer_shape.OFFER_RESOURCE_MAX, max(0, int(readings.storage_gib))),
            'bandwidthMbps': min(offer_shape.OFFER_RESOURCE_MAX, max(0, int(readings.bandwidth)))}


def _setting_bound(value, setting):
    return min(int(value), int(setting)) if int(setting) > 0 else int(value)


def attested_word(trustedzone, bench, readings):
    """The word's fields with the trustedzone record `trustedzone`: its
    GFLOPS; the enclave memory, the largest listed size at or below the
    bench record `bench`'s encmem and the operator's enclave memory setting;
    its storage, at most the storage the offer states; its EPC units,
    floor(epc / EPC_UNIT_MIB), at most floor(the operator's EPC setting /
    EPC_UNIT_MIB); each 0 without a bench record. The cores, memory and
    bandwidth as the offer states them (`readings`)."""
    fields = _offered(readings)
    fields.update(gflops=int(trustedzone['gflops']), enclaveGiB=0, epcUnits=0, storageGB=0)
    if bench is not None:
        fields['enclaveGiB'] = listed_size(_setting_bound(bench['encmem'], readings.enclave_setting))
        fields['storageGB'] = min(int(bench['custorage']), _offered(readings)['storageGB'])
        units = int(bench['epc']) // EPC_UNIT_MIB
        if int(readings.epc_setting) > 0:
            units = min(units, int(readings.epc_setting) // EPC_UNIT_MIB)
        fields['epcUnits'] = min(units, (1 << 16) - 1)
    return fields


def attested_expiry(trustedzone, bench):
    """The expiry of a record of `trustedzone` and `bench` (None: none): the
    earlier of their t1 plus CU_TTL_SECONDS."""
    times = [int(trustedzone['t1'])] + ([int(bench['t1'])] if bench is not None else [])
    return min(times) + CU_TTL_SECONDS


def unsafe_word(readings):
    """The word's fields of a record of -unsafe trustedzones alone:
    UNSAFE_GFLOPS; the enclave memory, the largest listed size at or below
    the memory the offer states and the operator's enclave memory setting;
    the EPC units of the node's EPC claim (0 where it was not read); the
    cores, memory, storage and bandwidth as the offer states them. None
    below UNSAFE_MEMORY_MIN_GIB of memory."""
    if int(readings.memory_gib) < UNSAFE_MEMORY_MIN_GIB:
        return None
    fields = _offered(readings)
    claim = int(readings.epc_claim) if readings.epc_claim is not None else 0
    fields.update(gflops=UNSAFE_GFLOPS, enclaveGiB=listed_size(_setting_bound(fields['memGB'], readings.enclave_setting)),
                  epcUnits=min(claim // EPC_UNIT_MIB, (1 << 16) - 1))
    return fields


def unsafe_expiry(newest_time):
    """The expiry a node of -unsafe trustedzones alone states: the newest
    block's time plus CU_TTL_SECONDS less UNSAFE_EXPIRY_MARGIN_SECONDS."""
    return int(newest_time) + CU_TTL_SECONDS - UNSAFE_EXPIRY_MARGIN_SECONDS


def unsafe_only(names):
    """Whether the trustedzones `names` are at least one, each ending in
    UNSAFE_TRUSTEDZONE_SUFFIX: a node that runs those alone carries no
    proof."""
    names = list(names)
    return bool(names) and all(name.endswith(UNSAFE_TRUSTEDZONE_SUFFIX) for name in names)


def request_of(names, peer_id, geography, readings, advertised, bench, newest_time):
    """(Request, None) of what the node holds, else (None, why). `names`
    are the trustedzones the node runs, `peer_id` its Kubo peer id (None or
    empty: Kubo gave none, and no record is built), `advertised` the (image,
    record) of its trustedzone record or None, `bench` its bench record or
    None, `newest_time` the newest block's time. A node of -unsafe
    trustedzones alone (unsafe_only) states unsafe_word and unsafe_expiry,
    nothing below UNSAFE_MEMORY_MIN_GIB of memory; any other states
    attested_word of its trustedzone record and of the bench record where it
    proves something beside it (bench_record.share_holds), and its
    attested_expiry, and makes none without a trustedzone record. A word
    with a field of OFFER_FIELDS at 0 could carry no offer: none is made,
    and the why names the field, the storage of a record without a bench
    record as the proof that is missing."""
    if not peer_id:
        return None, "Kubo gave no peer id, by which the members find the node's files"
    if not names:
        return None, "the node runs no trustedzone of this network"
    if unsafe_only(names):
        fields = unsafe_word(readings)
        if fields is None:
            return None, f"the offer's memory is {readings.memory_gib} GiB, below {UNSAFE_MEMORY_MIN_GIB} GiB"
        trustedzone = carried = None
        ordered = ordered_names(names)
        expiry = unsafe_expiry(newest_time)
    else:
        if advertised is None:
            return None, "no trustedzone record is admitted: the integration test has made none"
        image, trustedzone = advertised
        carried = bench if bench_record.share_holds(bench, trustedzone['gflops']) else None
        fields = attested_word(trustedzone, carried, readings)
        ordered = ordered_names(names, image)
        expiry = attested_expiry(trustedzone, carried)
    for name in OFFER_FIELDS:
        if fields[name] < 1:
            if name == 'storageGB' and trustedzone is not None and carried is None:
                return None, ("no bench record proves the storage an offer needs: the memory probe has admitted "
                              "none that proves something beside the trustedzone record")
            return None, f"the word's {name} is 0, which no offer can state"
    try:
        data = record_bytes(ordered, peer_id, geography, trustedzone, carried)
    except ValueError as e:
        return None, str(e)
    return Request(data, word_of(fields), expiry), None
