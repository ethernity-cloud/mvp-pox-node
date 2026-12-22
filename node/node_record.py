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
fourth line of capability.etny and probe.<g>.etny (tag_of)."""
import re

import bench_record

# The most bytes of a record (setRecord "record too long"; record-request.json
# request.keys `record`).
MAX_RECORD_BYTES = 4096
# A tag of suite 2 as an enclave writes it: 64 lower-case hex digits.
TAG_RE = re.compile(r'[0-9a-f]{64}')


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
