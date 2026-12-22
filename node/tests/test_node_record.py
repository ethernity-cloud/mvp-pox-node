"""node_record: the node's record as the members sign it
(pox-smart-contract-litvm spec/record-request.json, spec/approvals.json
`recordBytes`, spec/metadata-keys.md). The attested record of
record-request.json is made byte for byte from the objects its trustedzone
and its probe wrote, admitted by the agent's own readers
(capability.capability_record_from, bench_record.bench_record_from); the
record of -unsafe trustedzones alone from its names, peer id and
geography; a tag is copied from a record object's fourth line where it is
64 lower-case hex digits alone."""
import json

import pytest
from eth_utils import keccak

import bench_record
import capability
import node_record
from litvm_spec import module_specs

REQUEST, APPROVALS, CAPABILITY, BENCH = module_specs("record-request.json", "approvals.json",
                                                     "capability-record.json", "bench-record.json")
VECTORS = REQUEST["vectors"]
NETWORK = VECTORS["network"]
NODE = VECTORS["node"]["address"]
ATTESTED = VECTORS["records"]["attested"]
UNSAFE = VECTORS["records"]["unsafe"]
PLATFORM = "platform|cpu=Intel(R) Xeon(R) E-2288G CPU @ 3.70GHz|cores=8|mhz=3700"


def keys_of(line):
    """{key: value} of the entries after the first field of a metadata3
    line, or of every entry of a metadata4 line."""
    return dict(entry.split("=", 1) for entry in line.split(";") if "=" in entry)


def time_text(validator, nonces, times, blocks, sigs):
    """A time object (capability.time.etny, probe.time.<g>.etny): the two
    six-key answers, one compact JSON object per LF-terminated line."""
    return "".join(json.dumps({"validator": validator, "node": NODE, "nonce": nonce, "t": int(t), "block": int(b),
                               "sig": sig}, separators=(",", ":")) + "\n"
                   for nonce, t, b, sig in zip(nonces, times, blocks, sigs))


def objects(tag_line=None, probe_tag_line=None):
    """(capability.etny, capability.time.etny, probe.2.etny, probe.time.2.etny)
    the trustedzone and the probe of the attested record wrote: each record
    object four lines with its tag as the fourth, or `tag_line` and
    `probe_tag_line` in its place (None: the vector's tag)."""
    m3 = keys_of(ATTESTED["metadata3"].split(";", 1)[1])
    trustedzone, bench = ATTESTED["trustedzone"], ATTESTED["bench"]
    cu_tag = trustedzone["cutag"] if tag_line is None else tag_line
    pb_tag = bench["pbtag"] if probe_tag_line is None else probe_tag_line
    capability_etny = f"{trustedzone['line']}\n{trustedzone['cusig']}\n{PLATFORM}\n{cu_tag}\n"
    capability_time = time_text(m3["cuval"], (m3["cun"], trustedzone["n1"]), (m3["cut0"], m3["cut1"]),
                                (m3["cub0"], m3["cub1"]), (m3["cusig0"], m3["cusig1"]))
    probe_etny = f"{bench['line']}\n{bench['pbsig']}\n{PLATFORM}\n{pb_tag}\n"
    probe_time = time_text(m3["pbval"], (m3["pbn"], bench["n1"]), (m3["pbt0"], m3["pbt1"]),
                           (m3["pbb0"], m3["pbb1"]), (m3["pbsig0"], m3["pbsig1"]))
    return capability_etny, capability_time, probe_etny, probe_time


def admitted(tag_line=None, probe_tag_line=None):
    """(trustedzone record, bench record) of objects(), each admitted by the
    agent's reader as the integration test and the probe admit them."""
    capability_etny, capability_time, probe_etny, probe_time = objects(tag_line, probe_tag_line)
    validator = VECTORS["validator"]
    now = int(keys_of(ATTESTED["metadata3"])["pbt1"]) + 60
    trustedzone, refused = capability.capability_record_from(
        capability_etny, capability_time, NODE, "dcap", True, now, NETWORK["chainId"], NETWORK["pox"],
        NETWORK["registry"], lambda address: address.lower() == validator)
    assert refused is None
    assert BENCH["probeKey"]["sizeGib"] == 2
    bench, refused = bench_record.bench_record_from(
        probe_etny, probe_time, 2, NODE, now, NETWORK["chainId"], NETWORK["pox"], NETWORK["registry"],
        lambda address: address.lower() == validator, [BENCH["probeKey"]["publicKeyPem"]],
        [CAPABILITY["trustedzoneKey"]["publicKeyPem"]], trustedzone["gflops"])
    assert refused is None
    return trustedzone, bench


def attested_bytes(trustedzone, bench):
    names = ATTESTED["metadata4"].split(";", 1)[0][len("trustedzones="):].split(",")
    peer_id = keys_of(ATTESTED["metadata4"])["ipfs"]
    geography = ATTESTED["metadata3"].split(";", 1)[0]
    return node_record.record_bytes(node_record.ordered_names(set(names), names[0]), peer_id, geography,
                                    trustedzone, bench)


# ---------------------------------------------------------------- the bytes

def test_the_attested_record_is_the_vectors_byte_for_byte():
    trustedzone, bench = admitted()
    data = attested_bytes(trustedzone, bench)
    assert data == bytes.fromhex(ATTESTED["bytes"][2:])
    assert len(data) == ATTESTED["length"]
    assert "0x" + keccak(data).hex() == ATTESTED["keccak256"] == VECTORS["main"]["recordKeccak256"]
    assert ATTESTED["bytes"] == VECTORS["main"]["body"]["record"]
    first, second = data.decode("utf-8").split("\n")
    assert first == ATTESTED["metadata4"] and second == ATTESTED["metadata3"]
    # The tags stand directly after the signatures they go with, and no
    # startrow is written.
    assert ";cusig=" + ATTESTED["trustedzone"]["cusig"] + ";cutag=" + ATTESTED["trustedzone"]["cutag"] + ";" in first
    assert ";pbsig=" + ATTESTED["bench"]["pbsig"] + ";pbtag=" + ATTESTED["bench"]["pbtag"] + ";" in first
    assert "startrow" not in first


def test_the_record_of_unsafe_trustedzones_alone_is_the_vectors_byte_for_byte():
    names = UNSAFE["metadata4"].split(";", 1)[0][len("trustedzones="):].split(",")
    data = node_record.record_bytes(node_record.ordered_names(set(reversed(names))), keys_of(UNSAFE["metadata4"])["ipfs"],
                                    UNSAFE["metadata3"])
    assert data == bytes.fromhex(UNSAFE["bytes"][2:])
    assert len(data) == UNSAFE["length"] and "0x" + keccak(data).hex() == UNSAFE["keccak256"]


def test_the_records_own_trustedzone_comes_first():
    assert node_record.ordered_names({"b", "a", "c"}, "c") == ["c", "a", "b"]
    assert node_record.ordered_names({"b", "a", "c"}) == ["a", "b", "c"]


@pytest.mark.parametrize("line", ["a" * 63, "A" * 64, "0x" + "a" * 62, "a" * 65, "", "a" * 64 + "\r"],
                         ids=["63 digits", "upper case", "0x", "65 digits", "empty", "a CR"])
def test_a_fourth_line_that_is_not_64_lower_case_hex_digits_writes_no_tag(line):
    trustedzone, bench = admitted(tag_line=line, probe_tag_line=line)
    first = attested_bytes(trustedzone, bench).decode("utf-8").split("\n")[0]
    assert "cutag" not in first and "pbtag" not in first
    assert ";cusig=" + ATTESTED["trustedzone"]["cusig"] + ";cuheap=" in first
    assert ";pbsig=" + ATTESTED["bench"]["pbsig"] + ";pbheap=" in first


def test_an_object_of_three_lines_carries_no_tag():
    text = f"{ATTESTED['trustedzone']['line']}\n{ATTESTED['trustedzone']['cusig']}\n{PLATFORM}\n"
    assert node_record.tag_of(text) is None
    assert node_record.tag_of(text.rstrip("\n")) is None
    assert node_record.tag_of(None) is None
    assert node_record.tag_of(text + "a" * 64) == "a" * 64


def test_a_tag_of_one_object_writes_its_key_alone():
    trustedzone, bench = admitted(probe_tag_line="a" * 63)
    first = attested_bytes(trustedzone, bench).decode("utf-8").split("\n")[0]
    assert "cutag=" + ATTESTED["trustedzone"]["cutag"] in first and "pbtag" not in first
    assert len(attested_bytes(trustedzone, bench)) == ATTESTED["length"] - 71


def test_the_tags_lengths_are_the_specifications():
    # 71 bytes a tag with its ';' (metadata-keys.md "The tags of suite 2").
    tags = BENCH["suite2Tags"]["recordBytes"]
    assert tags["withCutag"] - tags["withoutTags"] == 71 and tags["withBothTags"] - tags["withCutag"] == 71
    trustedzone, bench = admitted(tag_line="", probe_tag_line="")
    assert len(attested_bytes(trustedzone, bench)) == ATTESTED["length"] - 2 * 71


def test_a_bench_record_is_carried_beside_a_trustedzone_record_alone():
    _, bench = admitted()
    data = node_record.record_bytes(["x-unsafe"], "peer", "1,2", None, bench)
    assert data == b"trustedzones=x-unsafe;ipfs=peer\n1,2"


def test_a_record_above_4096_bytes_is_refused():
    assert node_record.MAX_RECORD_BYTES == 4096
    assert "at most 4,096 bytes" in APPROVALS["recordBytes"]["form"]
    assert "1 to 4,096 of them" in next(k["form"] for k in REQUEST["request"]["keys"] if k["key"] == "record")
    fits = len("trustedzones=;ipfs=\n")
    assert len(node_record.record_bytes(["n" * (4096 - fits)], "", "")) == 4096
    with pytest.raises(ValueError, match="4097 bytes"):
        node_record.record_bytes(["n" * (4097 - fits)], "", "")
