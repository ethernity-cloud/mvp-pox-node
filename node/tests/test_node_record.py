"""node_record: the node's record as the members sign it
(pox-smart-contract-litvm spec/record-request.json, spec/approvals.json
`recordBytes`, spec/metadata-keys.md, spec/records.json `resourceRecord`).
The attested record of record-request.json is made byte for byte from the
objects its trustedzone and its probe wrote, admitted by the agent's own
readers (capability.capability_record_from, bench_record.bench_record_from);
the record of -unsafe trustedzones alone from its names, peer id and
geography; a tag is copied from a record object's fourth line where it is
64 lower-case hex digits alone. The record word states the trustedzone
record's GFLOPS and what the bench record proves within the operator's
settings, or of -unsafe trustedzones alone 100 GFLOPS and the node's
readings; its expiry is the proofs' earlier t1 plus CU_TTL_SECONDS, or the
newest block's time plus CU_TTL_SECONDS less an hour."""
import json

import pytest
from eth_utils import keccak

import bench_record
import capability
import constants
import node_record
from litvm_spec import module_specs

REQUEST, APPROVALS, CAPABILITY, BENCH, RECORDS = module_specs("record-request.json", "approvals.json",
                                                              "capability-record.json", "bench-record.json",
                                                              "records.json")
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


# ----------------------------------------------------------------- the word

RESOURCE = RECORDS["resourceRecord"]
WORD = VECTORS["word"]
MAY_STATE = REQUEST["mayState"]
# Readings of a machine that offers more than the attested record proves.
READINGS = node_record.Readings(cpu=8, memory_gib=32, storage_gib=40, bandwidth=1000, enclave_setting=0,
                                epc_setting=0, epc_claim=None)


def test_the_word_is_the_resource_records_seven_fields():
    assert RESOURCE["bits"] == 128
    assert tuple((f["name"], f["at"], f["bits"]) for f in RESOURCE["fields"]) == node_record.WORD_FIELDS
    assert "cpu, memGB, storageGB and bandwidthMbps are each 1 to 255" in RESOURCE["conversions"]["addDPRequestV2"]
    assert node_record.OFFER_FIELDS == ("cpu", "memGB", "storageGB", "bandwidthMbps")


@pytest.mark.parametrize("word", [WORD, WORD["unsafe"]], ids=["attested", "unsafe"])
def test_the_vectors_words(word):
    value = node_record.word_of(word["fields"])
    assert "0x%032x" % value == word["value"]
    assert node_record.fields_of(value) == word["fields"]


def test_a_field_outside_its_bits_makes_no_word():
    with pytest.raises(ValueError, match="cpu"):
        node_record.word_of({"cpu": 1 << 16})
    with pytest.raises(ValueError, match="gflops"):
        node_record.word_of({"gflops": -1})


@pytest.mark.parametrize("case", RESOURCE["coversVectors"], ids=lambda case: case["why"])
def test_covers_holds_the_resource_records_rule(case):
    assert node_record.covers(int(case["offer"], 16), int(case["demand"], 16)) is case["covers"]


def test_the_word_covers_the_standing_offers_together():
    word = node_record.word_of({"cpu": 8, "memGB": 32, "storageGB": 37, "bandwidthMbps": 255, "enclaveGiB": 2,
                                "epcUnits": 16, "gflops": 250})
    half = node_record.word_of({"cpu": 4, "memGB": 16, "storageGB": 18, "bandwidthMbps": 100, "enclaveGiB": 1,
                                "epcUnits": 8, "gflops": 125})
    assert node_record.covers_together(word, [])
    assert node_record.covers_together(word, [half, half])
    assert not node_record.covers_together(word, [half, half, node_record.word_of({"storageGB": 2})])
    # Each offer alone within the word, the two together above it.
    over = node_record.word_of({"gflops": 1})
    assert node_record.covers(word, half + over) and not node_record.covers_together(word, [half + over, half])


def test_the_attested_word_states_the_trustedzone_records_gflops_and_what_the_bench_record_proves():
    trustedzone, bench = admitted()
    fields = node_record.attested_word(trustedzone, bench, READINGS)
    # The proofs' fields are the vector word's; the bandwidth is as the
    # offer states it, at most 255.
    assert fields == dict(WORD["fields"], bandwidthMbps=255)
    assert (trustedzone["gflops"], bench["encmem"], bench["custorage"], bench["epc"] // 64) == (250, 2, 37, 16)


def test_the_operators_settings_and_the_offers_storage_lower_the_proven_fields():
    trustedzone, bench = admitted()
    fields = node_record.attested_word(trustedzone, bench, READINGS._replace(storage_gib=20, enclave_setting=1,
                                                                             epc_setting=512))
    assert (fields["storageGB"], fields["enclaveGiB"], fields["epcUnits"]) == (20, 1, 8)
    # A setting between two listed sizes takes the smaller.
    assert node_record.attested_word(trustedzone, dict(bench, encmem=8),
                                     READINGS._replace(enclave_setting=6))["enclaveGiB"] == 4
    # A setting never raises a proven figure.
    fields = node_record.attested_word(trustedzone, bench, READINGS._replace(enclave_setting=64, epc_setting=4096))
    assert (fields["enclaveGiB"], fields["epcUnits"]) == (2, 16)


def test_without_a_bench_record_the_word_states_no_enclave_memory_storage_or_epc():
    trustedzone, _ = admitted()
    fields = node_record.attested_word(trustedzone, None, READINGS)
    assert (fields["enclaveGiB"], fields["storageGB"], fields["epcUnits"]) == (0, 0, 0)
    assert fields["gflops"] == 250 and fields["cpu"] == 8 and fields["memGB"] == 32


def test_the_attested_expiry_is_the_earlier_t1_plus_cu_ttl():
    assert MAY_STATE["cuTtlSeconds"] == constants.CU_TTL_SECONDS
    trustedzone, bench = admitted()
    assert node_record.attested_expiry(trustedzone, bench) == VECTORS["latest"] == VECTORS["main"]["body"]["expiry"]
    assert node_record.attested_expiry(trustedzone, dict(bench, t1=trustedzone["t1"] - 5)) == (
        trustedzone["t1"] - 5 + constants.CU_TTL_SECONDS)
    assert node_record.attested_expiry(trustedzone, None) == trustedzone["t1"] + constants.CU_TTL_SECONDS


def test_the_unsafe_word_states_100_gflops_and_the_nodes_readings():
    assert "GFLOPS at most 100" in MAY_STATE["unsafeOnly"]["rule"]
    readings = node_record.Readings(cpu=4, memory_gib=8, storage_gib=50, bandwidth=100, enclave_setting=0,
                                    epc_setting=0, epc_claim=93)
    assert node_record.unsafe_word(readings) == dict(WORD["unsafe"]["fields"], enclaveGiB=8)
    # The largest listed size the memory admits, from 1 GiB on, within the
    # operator's setting; the EPC units of the claim, 0 where none was read.
    assert node_record.unsafe_word(readings._replace(memory_gib=3))["enclaveGiB"] == 2
    assert node_record.unsafe_word(readings._replace(enclave_setting=1)) == WORD["unsafe"]["fields"]
    assert node_record.unsafe_word(readings._replace(epc_claim=None))["epcUnits"] == 0
    assert node_record.unsafe_word(readings._replace(memory_gib=1))["enclaveGiB"] == 1
    assert node_record.unsafe_word(readings._replace(memory_gib=0)) is None


def test_the_unsafe_expiry_is_the_newest_blocks_time_plus_cu_ttl_less_an_hour():
    assert "the node states the newest block's time plus CU_TTL less one hour" in MAY_STATE["unsafeOnly"]["expiry"]
    newest = VECTORS["unsafeExpiry"] - constants.CU_TTL_SECONDS + 3600
    assert node_record.unsafe_expiry(newest) == VECTORS["unsafeExpiry"]
    # Within what the member's clock admits (record-request.json unsafeCases).
    case = next(c for c in VECTORS["unsafeCases"] if c["name"] == "an expiry past the member's clock plus CU_TTL")
    assert VECTORS["unsafeExpiry"] < case["expected"]["beside"]["latest"]


def test_the_re_measure_margin_is_the_72_hours_of_the_renewal():
    assert "Renewal is due from 72 h before the expiry" in REQUEST["node"]["steps"][2]
    assert constants.CU_REMEASURE_MARGIN_SECONDS == 72 * 3600


# ---------------------------------------------------------------- request_of

PEER = keys_of(ATTESTED["metadata4"])["ipfs"]
GEOGRAPHY = ATTESTED["metadata3"].split(";", 1)[0]
ATTESTED_NAMES = {"ecld-nodenithy-amoy", "ecld-pynithy-amoy"}
UNSAFE_NAMES = {"ecld-nodenithy-amoy-unsafe", "ecld-pynithy-amoy-unsafe"}


def test_the_request_of_an_attested_node_is_the_vectors_record():
    trustedzone, bench = admitted()
    request, why = node_record.request_of(ATTESTED_NAMES, PEER, GEOGRAPHY, READINGS,
                                          ("ecld-nodenithy-amoy", trustedzone), bench, 0)
    assert why is None
    assert request.record == bytes.fromhex(ATTESTED["bytes"][2:])
    assert node_record.fields_of(request.word) == dict(WORD["fields"], bandwidthMbps=255)
    assert request.expiry == VECTORS["latest"]


def test_the_request_of_a_node_of_unsafe_trustedzones_alone_is_the_vectors_record():
    readings = node_record.Readings(cpu=4, memory_gib=1, storage_gib=50, bandwidth=100, enclave_setting=0,
                                    epc_setting=0, epc_claim=64)
    newest = VECTORS["unsafeExpiry"] - constants.CU_TTL_SECONDS + 3600
    request, why = node_record.request_of(UNSAFE_NAMES, PEER, UNSAFE["metadata3"], readings, None, None, newest)
    assert why is None
    assert request.record == bytes.fromhex(UNSAFE["bytes"][2:])
    assert node_record.fields_of(request.word) == dict(WORD["unsafe"]["fields"], memGB=1)
    assert request.expiry == VECTORS["unsafeExpiry"]
    # Below 1 GiB of memory it makes none.
    request, why = node_record.request_of(UNSAFE_NAMES, PEER, "", readings._replace(memory_gib=0), None, None, newest)
    assert request is None and "below 1 GiB" in why


def test_no_peer_id_builds_no_record():
    trustedzone, bench = admitted()
    for peer in (None, ""):
        request, why = node_record.request_of(ATTESTED_NAMES, peer, GEOGRAPHY, READINGS,
                                              ("ecld-nodenithy-amoy", trustedzone), bench, 0)
        assert request is None and "peer id" in why


def test_no_trustedzone_record_and_no_proven_storage_make_no_request_and_say_which_proof_is_missing():
    trustedzone, bench = admitted()
    request, why = node_record.request_of(ATTESTED_NAMES, PEER, GEOGRAPHY, READINGS, None, bench, 0)
    assert request is None and "no trustedzone record" in why
    request, why = node_record.request_of(ATTESTED_NAMES, PEER, GEOGRAPHY, READINGS,
                                          ("ecld-nodenithy-amoy", trustedzone), None, 0)
    assert request is None and "no bench record proves the storage" in why
    # A bench record that proves nothing beside the trustedzone record (its
    # share check fails at a GFLOPS a hundred times higher) is not carried.
    assert not bench_record.share_holds(bench, trustedzone["gflops"] * 100)
    request, why = node_record.request_of(ATTESTED_NAMES, PEER, GEOGRAPHY, READINGS,
                                          ("ecld-nodenithy-amoy", dict(trustedzone, gflops=25000)), bench, 0)
    assert request is None and "no bench record proves the storage" in why


@pytest.mark.parametrize("field", ["cpu", "memory_gib", "storage_gib", "bandwidth"])
def test_a_word_that_could_carry_no_offer_makes_no_request(field):
    trustedzone, bench = admitted()
    request, why = node_record.request_of(ATTESTED_NAMES, PEER, GEOGRAPHY, READINGS._replace(**{field: 0}),
                                          ("ecld-nodenithy-amoy", trustedzone), bench, 0)
    assert request is None and "which no offer can state" in why
