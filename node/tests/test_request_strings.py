"""The strings of a DO request and of a template version, read of the one
block the state names (pox_client.PoxClient.request_strings,
template_strings), on the chain stand-in: getDORequestStamp read at the
block the caller names, then one eth_getLogs over the block its
createdBlock names with the PoX, DORequestData's topic and the request's id;
the strings kept once read; an order's result the one OrderResult log of the
block orderResultAt names (order_result); a head behind, no event, a second one, "block
cannot be found" and a stamp naming block 0 NotYet, a refused range and an
RPC that answers nothing NoAnswer; of a template's several TemplateLogged
the one whose strings hash to the digest its version holds; a log of bytes
that are no UTF-8, decoded by web3, NotText, of a request, a template and a
result. The own blocks
of a contract number and the logs logged again are contract-blocks.json's
cases of a network that counts its own blocks; each network's
BLOCK_NUMBERS is that file's for its chain; and the check of the newest
header (pox_client.block_numbers_refusal) holds a chain to its
BLOCK_NUMBERS."""
import pytest
from eth_abi import encode
from eth_utils import keccak
from web3 import Web3

import config
import pox_client
from chain_stand_in import Chain, Contract, abi_of
from litvm_spec import spec_json

POX = "0x" + "a1" * 20
BROKER = "0x" + "a3" * 20
OTHER = "0x" + "a8" * 20
NAMED = {"matching": "0x" + "a2" * 20, "pricing": "0x" + "a4" * 20, "reader": "0x" + "a5" * 20, "broker": BROKER,
         "token": "0x" + "a6" * 20, "approvals": "0x" + "a7" * 20}
ABIS = {"pox": abi_of("pox"), "matching": abi_of("matching"), "broker": abi_of("broker")}
CLIENT = pox_client.PoxClient(Web3(Chain()), POX, NAMED, ABIS)
REQUEST = 41
CREATED = 960
STRINGS = ("v3:bafkreitree:etny-nodenithy-testnet-pox20:bafkreicompose:bafkreichallenge:cert",
           "v4:bafkreicode:00", "v4s::00", "")


def client_on(chain):
    """The module's client, its strings forgotten, reading `chain`."""
    CLIENT.w3.provider = chain
    CLIENT.strings.clear()
    return CLIENT


def stamp(created_block, created_at=1_800_000_000):
    return {"cpuCores": 4, "ramMemoryGB": 8, "storageGB": 40, "bandwidthMbps": 10, "durationSec": 3600,
            "instances": 1, "createdAt": created_at, "createdBlock": created_block, "seedStamp": b"\x01" * 22,
            "status": 0}


def request_chain(created_block=CREATED, logs=1, **kwargs):
    """A chain whose PoX holds DO request REQUEST created in
    `created_block`, logged there `logs` times."""
    chain = Chain(**kwargs)
    chain.deploy(POX, "pox")
    chain.deploy(BROKER, "broker")
    chain.answer(POX, "getDORequestStamp", lambda args, block: stamp(created_block) if args[0] == REQUEST else None)
    for _ in range(logs):
        chain.emit(POX, "DORequestData", created_block, doRequestId=REQUEST, metadata1=STRINGS[0],
                   metadata2=STRINGS[1], metadata3=STRINGS[2], metadata4=STRINGS[3])
    return chain


def log_queries(chain):
    return [params[0] for method, params in chain.requests if method == "eth_getLogs"]


def test_the_strings_are_read_of_the_one_block_the_stamp_names_and_kept():
    chain = request_chain()
    # Another request's strings and the strings of another address in the
    # same block are no strings of the request.
    chain.emit(POX, "DORequestData", CREATED, doRequestId=REQUEST + 1, metadata1="a", metadata2="b", metadata3="c",
               metadata4="d")
    chain.deploy(OTHER, "pox")
    chain.emit(OTHER, "DORequestData", CREATED, doRequestId=REQUEST, metadata1="a", metadata2="b", metadata3="c",
               metadata4="d")
    client = client_on(chain)
    strings = client.request_strings(REQUEST, 1000)
    assert strings == pox_client.RequestStrings(REQUEST, *STRINGS)
    entry = next(e for e in ABIS["pox"] if e.get("type") == "event" and e["name"] == "DORequestData")
    topic = keccak(text="DORequestData(uint256,string,string,string,string)")
    assert [i["name"] for i in entry["inputs"]] == list(pox_client.RequestStrings._fields)
    (query,) = log_queries(chain)
    assert (int(query["fromBlock"], 16), int(query["toBlock"], 16)) == (CREATED, CREATED)
    addresses = query["address"] if isinstance(query["address"], list) else [query["address"]]
    assert [a.lower() for a in addresses] == [POX]
    assert query["topics"] == ["0x" + topic.hex(), "0x" + REQUEST.to_bytes(32, "big").hex()]
    chain.requests.clear()
    assert client.request_strings(REQUEST, 1000) == strings
    assert chain.requests == []


def test_a_stamp_read_at_a_block_before_the_request_is_not_yet():
    # The caller's block 950 is below the block the stamp names.
    chain = request_chain()
    with pytest.raises(pox_client.NotYet):
        client_on(chain).request_strings(REQUEST, 950)
    assert log_queries(chain) == []


@pytest.mark.parametrize("past_head", ["none", "error"], ids=["no log", "block cannot be found"])
def test_logs_of_a_replica_behind_the_block_are_not_yet_and_the_strings_are_read_once_it_is_there(past_head):
    # The stamp is answered at the head; the logs by a replica 50 blocks
    # behind it, below the request's block, which answers no log or "block
    # cannot be found".
    chain = request_chain(head=1000)
    chain.logs_past_head = past_head
    chain.log_lag = 50
    client = client_on(chain)
    with pytest.raises(pox_client.NotYet):
        client.request_strings(REQUEST, 1000)
    chain.log_lag = 0
    assert client.request_strings(REQUEST, 1000).metadata2 == STRINGS[1]


@pytest.mark.parametrize("logs", [0, 2], ids=["no event", "two events"])
def test_no_event_or_two_is_not_yet(logs):
    with pytest.raises(pox_client.NotYet):
        client_on(request_chain(logs=logs)).request_strings(REQUEST, 1000)


def test_a_stamp_that_names_block_0_is_not_yet():
    with pytest.raises(pox_client.NotYet):
        client_on(request_chain(created_block=0)).request_strings(REQUEST, 1000)


def test_a_refused_range_and_an_rpc_that_answers_nothing_are_no_answer():
    chain = request_chain()
    chain.log_range = 0
    with pytest.raises(pox_client.NoAnswer):
        client_on(chain).request_strings(REQUEST, 1000)
    chain.log_range = None
    chain.silent = True
    with pytest.raises(pox_client.NoAnswer):
        client_on(chain).request_strings(REQUEST, 1000)


# Bytes that are no UTF-8: a byte no encoding holds, a sequence cut short, an
# encoded surrogate and a form longer than the character's shortest.
NO_TEXTS = {"a byte of no encoding": b"v3:\xff", "a sequence cut short": b"v3:\xc3",
            "a surrogate": b"v3:\xed\xa0\x80", "an overlong form": b"v3:\xc0\x80"}


@pytest.mark.parametrize("no_text", NO_TEXTS.values(), ids=NO_TEXTS)
@pytest.mark.parametrize("name", ["metadata1", "metadata2", "metadata3", "metadata4"])
def test_a_request_one_of_whose_strings_is_no_text_ends_as_one_at_every_read_and_is_not_kept(name, no_text):
    chain = request_chain(logs=0)
    strings = dict(zip(("metadata1", "metadata2", "metadata3", "metadata4"), STRINGS), **{name: no_text})
    chain.emit(POX, "DORequestData", CREATED, doRequestId=REQUEST, **strings)
    client = client_on(chain)
    for _ in range(2):
        with pytest.raises(pox_client.ReadEnd) as ended:
            client.request_strings(REQUEST, 1000)
        assert type(ended.value) is pox_client.NotText
        assert ended.value.refusal == f"its {name} is no UTF-8 text"
        assert str(ended.value) == f"DORequestData of block {CREATED}: its {name} is no UTF-8 text"
    assert client.strings == {} and len(log_queries(chain)) == 2


def test_a_requests_strings_of_every_length_of_a_character_are_taken_as_they_are():
    chain = request_chain(logs=0)
    texts = ("v3:é", "v3:€", "v3:\U0001f600", "\0")
    chain.emit(POX, "DORequestData", CREATED, doRequestId=REQUEST,
               **{f"metadata{at + 1}": text.encode() for at, text in enumerate(texts)})
    assert client_on(chain).request_strings(REQUEST, 1000)[1:] == texts


# ------------------------------------------------------------ the templates

def template_terms(digest, logged_block):
    """templateVersionOf's struct, its strings' digest and its logged block,
    every other field 0."""
    entry = next(e for e in ABIS["broker"] if e.get("type") == "function" and e["name"] == "templateVersionOf")
    struct = {}
    for c in entry["outputs"][0]["components"]:
        if c["name"] == "stringsDigest":
            struct[c["name"]] = digest
        elif c["name"] == "loggedBlock":
            struct[c["name"]] = logged_block
        elif c["type"].startswith("tuple"):
            struct[c["name"]] = {s["name"]: 0 for s in c["components"]}
        elif c["type"] == "address":
            struct[c["name"]] = "0x" + "00" * 20
        elif c["type"].startswith("bytes"):
            struct[c["name"]] = b"\x00" * int(c["type"][5:])
        else:
            struct[c["name"]] = 0
    return struct


def test_of_a_templates_logs_the_one_whose_strings_hash_to_its_digest_is_taken():
    chain = request_chain()
    held = ("v3:bafkreitree:tz:compose:challenge:cert", "v4:bafkreicode:00", "v4s::00")
    digest = keccak(encode(["string", "string", "string"], list(held)))
    chain.answer(BROKER, "templateVersionOf", lambda args, block: template_terms(digest, 970))
    for strings in (("another", "set", "of strings"), held):
        chain.emit(BROKER, "TemplateLogged", 970, id=5, version=2, digest=digest, metadata1=strings[0],
                   metadata2=strings[1], metadata3=strings[2])
    client = client_on(chain)
    found = client.template_strings(5, 2, 1000)
    assert (found.id, found.version) == (5, 2) and (found.metadata1, found.metadata2, found.metadata3) == held
    chain.answer(BROKER, "templateVersionOf", lambda args, block: template_terms(b"\x07" * 32, 970))
    with pytest.raises(pox_client.NotYet):
        client.template_strings(5, 2, 1000)


@pytest.mark.parametrize("name", ["metadata1", "metadata2", "metadata3"])
def test_a_template_one_of_whose_strings_is_no_text_ends_as_one_and_is_no_other_log_of_its_block(name):
    held = {"metadata1": b"v3:bafkreitree:tz:compose:challenge:cert", "metadata2": b"v4:bafkreicode:00",
            "metadata3": b"v4s::00"}
    no_text = dict(held, **{name: held[name] + b"\xff"})

    def digest(strings):
        return keccak(encode(["bytes", "bytes", "bytes"], list(strings.values())))
    chain = request_chain()
    for strings in (no_text, held):
        chain.emit(BROKER, "TemplateLogged", 970, id=5, version=2, digest=digest(strings), **strings)
    client = client_on(chain)
    chain.answer(BROKER, "templateVersionOf", lambda args, block: template_terms(digest(held), 970))
    found = client.template_strings(5, 2, 1000)
    assert [found.metadata1, found.metadata2, found.metadata3] == [text.decode() for text in held.values()]
    chain.answer(BROKER, "templateVersionOf", lambda args, block: template_terms(digest(no_text), 970))
    with pytest.raises(pox_client.NotText) as ended:
        client.template_strings(5, 2, 1000)
    assert ended.value.refusal == f"its {name} is no UTF-8 text"
    chain.answer(BROKER, "templateVersionOf", lambda args, block: template_terms(b"\x07" * 32, 970))
    with pytest.raises(pox_client.NotYet):
        client.template_strings(5, 2, 1000)


# ----------------------------------------------------- the chain's own blocks

def test_the_own_blocks_of_a_number_are_the_specifications_cases():
    cases = spec_json("contract-blocks.json")["cases"]
    for case in cases["own"]["ranges"]:
        if case["expected"] == "notYet":
            with pytest.raises(pox_client.NotYet):
                pox_client.own_range(case["n"], case["at"])
        else:
            assert list(pox_client.own_range(case["n"], case["at"])) == case["expected"]
    zero = next(case for case in cases["ownRange"] if case["n"] == 0)
    assert zero["expected"] == "none" and pox_client.own_range(0, zero["at"]) is None
    assert cases["own"]["calls"] == 0


def test_a_request_logged_twice_in_its_block_is_no_answer_of_its_strings():
    (twice,) = [case for case in spec_json("contract-blocks.json")["cases"]["loggedAgain"]
                if case["event"] == "DORequestData"]
    assert twice["expected"] == "none" and len(twice["logs"]) == 2
    # On a chain of its own blocks the range of the stamp's number is that
    # block: both logs stand in it.
    block = twice["logs"][0]["block"]
    chain = request_chain(created_block=block, logs=0, head=2000)
    for _ in twice["logs"]:
        chain.emit(POX, "DORequestData", block, doRequestId=REQUEST, metadata1="a", metadata2="b",
                   metadata3="c", metadata4="d")
    with pytest.raises(pox_client.NotYet):
        client_on(chain).request_strings(REQUEST, 2000)


def test_each_networks_block_numbers_are_the_specifications_for_its_chain():
    blocks = spec_json("contract-blocks.json")
    chains = spec_json("gas-table.json")["networks"]
    assert {pox_client.OWN, pox_client.PARENT} == set(blocks["networks"].values()) == set(config.BLOCK_NUMBERS_KINDS)
    for name, row in config.network_table.items():
        names = [spec for spec, network in chains.items() if network.get("chainId") == row.fields["chain_id"]]
        assert names, name
        for spec in names:
            assert blocks["networks"][spec] == row.fields["block_numbers"], (name, spec)


# --------------------------------------------------------------- the check

BLOCK_L1_NUM_ABI = [{"type": "function", "name": "blockL1Num", "stateMutability": "view",
                     "inputs": [{"name": "", "type": "uint64"}], "outputs": [{"name": "", "type": "uint64"}]}]


def checked(kind, l1_header=None, l1_call=None):
    """block_numbers_refusal(`kind`) of a chain whose newest header (1000)
    carries l1BlockNumber `l1_header`, and whose blockL1Num answers
    `l1_call` (None: no contract at its address)."""
    chain = Chain(head=1000)
    if l1_header is not None:
        chain.header_fields["all"] = {"l1BlockNumber": hex(l1_header)}
    if l1_call is not None:
        contract = Contract(pox_client.BLOCK_NUMBERS_ADDRESS, BLOCK_L1_NUM_ABI)
        chain.contracts[contract.address.lower()] = contract
        chain.answer(contract.address, "blockL1Num", l1_call)
    return pox_client.block_numbers_refusal(Web3(chain), kind)


def result_chain(block=970, logs=1, posted=True):
    """A chain whose PoX holds a result of order 7 recorded in `block`,
    logged there `logs` times, and a result of order 8 in the same block."""
    chain = Chain()
    chain.deploy(POX, "pox")
    chain.answer(POX, "orderResultAt", lambda args, at: {
        "at": 1_800_000_000 if posted and args[0] == 7 else 0, "blockNumber": block if posted else 0})
    chain.emit(POX, "OrderResult", block, orderId=8, result="v3:another order's")
    for _ in range(logs):
        chain.emit(POX, "OrderResult", block, orderId=7, result="v3:0xbeef:a cid")
    return chain


def test_an_orders_result_is_the_one_log_of_the_block_order_result_at_names():
    chain = result_chain()
    client = client_on(chain)
    assert client.order_result(7, 1000) == "v3:0xbeef:a cid"
    (query,) = log_queries(chain)
    assert (int(query["fromBlock"], 16), int(query["toBlock"], 16)) == (970, 970)
    assert query["topics"] == ["0x" + keccak(text="OrderResult(uint256,string)").hex(),
                               "0x" + (7).to_bytes(32, "big").hex()]


def test_a_result_that_is_no_text_ends_as_one():
    chain = result_chain(logs=0)
    chain.emit(POX, "OrderResult", 970, orderId=7, result=b"v3:0xbeef:\xff")
    with pytest.raises(pox_client.NotText) as ended:
        client_on(chain).order_result(7, 1000)
    assert ended.value.refusal == "its result is no UTF-8 text"


def test_an_order_with_no_result_answers_none_and_reads_no_log():
    chain = result_chain(posted=False)
    assert client_on(chain).order_result(7, 1000) is None and log_queries(chain) == []


@pytest.mark.parametrize("chain, at", [(result_chain(logs=0), 1000), (result_chain(logs=2), 1000),
                                       (result_chain(), 960)],
                         ids=["no log in the block", "two logs", "a block above the caller's"])
def test_a_result_the_block_does_not_hold_once_is_not_yet(chain, at):
    with pytest.raises(pox_client.NotYet):
        client_on(chain).order_result(7, at)


def test_a_chain_that_counts_its_own_blocks_passes_the_check_of_own_and_fails_that_of_parent():
    assert checked(pox_client.OWN) is None
    refusal = checked(pox_client.PARENT)
    assert "counts its own blocks" in refusal and "parent" in refusal
    assert "the block itself" in checked(pox_client.PARENT, l1_call=1000)


def test_a_chain_that_counts_its_parents_blocks_passes_the_check_of_parent_and_fails_that_of_own():
    assert checked(pox_client.PARENT, l1_header=503) is None
    assert checked(pox_client.PARENT, l1_call=503) is None
    refusal = checked(pox_client.OWN, l1_header=503)
    assert "l1BlockNumber" in refusal and "own" in refusal


def test_the_check_that_reads_no_header_is_no_answer():
    chain = Chain()
    chain.silent = True
    with pytest.raises(pox_client.NoAnswer):
        pox_client.block_numbers_refusal(Web3(chain), pox_client.OWN)
