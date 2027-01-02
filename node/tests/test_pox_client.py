"""pox_client.PoxClient on the chain stand-in (chain_stand_in.Chain), which
encodes by the release's ABIs: every view answers by the ABI's own output
names, each value at its name whatever its place, read at the block asked
for; a refusal is Refused with its reason (a reason string, a custom error,
none); a block above the RPC's head is NotYet, and at_or_past waits for the
head; an RPC that answers nothing is NoAnswer; the newest gas table is its
named constants, its layout and its tables those of spec/gas-table.json;
the parameter set in force at a time is read by its 40 fields' names from
the newest set down, and a set of a field the agent does not know is
refused."""
import copy
import json
from pathlib import Path

import pytest
from web3 import Web3

import config
import matching
import pox_client
from chain_stand_in import Chain, CustomError, Revert, abi_of
from litvm_spec import spec_json

POX = "0x" + "a1" * 20
MATCHING = "0x" + "a2" * 20
BROKER = "0x" + "a3" * 20
NODE_ADDRESS = "0x" + "0b" * 20
NAMED = {"matching": MATCHING, "pricing": "0x" + "a4" * 20, "reader": "0x" + "a5" * 20, "broker": BROKER,
         "token": "0x" + "a6" * 20, "approvals": "0x" + "a7" * 20}
ABIS = {"pox": abi_of("pox"), "matching": abi_of("matching"), "broker": abi_of("broker"), "reader": abi_of("reader"),
        "pricing": abi_of("pricing"), "token": json.loads(Path(config.erc20_abi_filepath).read_text())}
# One client of the module: web3 binds the PoX's ABI in seconds. Each test
# puts the chain it reads under the client's web3 (client_on).
CLIENT = pox_client.PoxClient(Web3(Chain()), POX, NAMED, ABIS)


def client_on(chain):
    """The module's client, reading `chain`."""
    CLIENT.w3.provider = chain
    return CLIENT


def stand_in(**kwargs):
    chain = Chain(**kwargs)
    chain.deploy(POX, "pox")
    chain.deploy(MATCHING, "matching")
    return chain


def value_of(kind, place):
    """A value of ABI type `kind` that tells place `place` apart."""
    if kind.endswith("[]"):
        return [value_of(kind[:-2], place), value_of(kind[:-2], place + 1)]
    if kind == "address":
        return Web3.to_checksum_address(f"0x{place + 1:040x}")
    if kind == "bool":
        return place % 2 == 1
    if kind == "string":
        return f"text {place}"
    if kind.startswith("bytes"):
        return bytes([place + 1]) * int(kind[5:])
    return place + 1


def entry(name, abi="pox"):
    return next(e for e in ABIS[abi] if e.get("type") == "function" and e["name"] == name)


def arguments_of(name):
    return [NODE_ADDRESS if i["type"] == "address" else 7 for i in entry(name)["inputs"]]


POX_VIEWS = [name for name, contract in pox_client.VIEWS.items() if contract == "pox"]


@pytest.mark.parametrize("name", POX_VIEWS)
def test_each_view_answers_by_the_abis_own_names(name):
    chain = stand_in()
    outputs = entry(name)["outputs"]
    values = {o["name"]: value_of(o["type"], place) for place, o in enumerate(outputs)}
    chain.answer(POX, name, values if len(outputs) > 1 else values[outputs[0]["name"]])
    answer = client_on(chain).view(name, *arguments_of(name), block=990)
    if len(outputs) == 1:
        assert answer == values[outputs[0]["name"]]
        return
    assert answer._fields == tuple(o["name"] for o in outputs)
    for o in outputs:
        expected = values[o["name"]]
        got = getattr(answer, o["name"])
        assert (got.lower() == expected.lower()) if o["type"] == "address" else got == expected, o["name"]


def test_the_views_of_the_client_are_its_contracts_functions_and_views_alone():
    for name, contract in pox_client.VIEWS.items():
        found = [e for e in ABIS[contract] if e.get("type") == "function" and e["name"] == name]
        # keysOf of the reader is pure: it reads no state.
        assert len(found) == 1 and found[0]["stateMutability"] in ("view", "pure"), name


def test_several_views_are_read_at_one_block():
    chain = stand_in()
    chain.answer(POX, "orderPlacedAt", lambda args, block: block * 10)
    chain.answer(POX, "orderResultAt", lambda args, block: {"at": block * 10 + 1, "blockNumber": block})
    client = client_on(chain)
    head = client.header()
    assert head == pox_client.Header(1000, chain.time_of(1000))
    assert client.view("orderPlacedAt", 3, block=head.number) == 10000
    assert client.view("orderResultAt", 3, block=980) == (9801, 980)
    asked = [params[1] for method, params in chain.requests if method == "eth_call"]
    assert asked == [hex(1000), hex(980)]


@pytest.mark.parametrize("answer, reason", [
    (Revert("record not admitted"), "record not admitted"),
    (Revert(), None),
    (CustomError("ParameterSetRefused", 3, 9), "ParameterSetRefused(3, 9)"),
], ids=["a reason string", "no reason", "a custom error"])
def test_a_refusal_is_refused_with_its_reason(answer, reason):
    # PoxMatching's ABI declares ParameterSetRefused(uint256 index, uint8
    # reason); the PoX's declares no custom error.
    chain = stand_in()
    name = "recordOf" if not isinstance(answer, CustomError) else "parameterSet"
    contract = POX if name == "recordOf" else MATCHING
    chain.answer(contract, name, answer)
    with pytest.raises(pox_client.Refused) as refused:
        client_on(chain).view(name, *([NODE_ADDRESS] if name == "recordOf" else [0]), block=1000)
    assert refused.value.reason == reason


def test_a_block_above_the_rpcs_head_is_not_yet_and_at_or_past_waits_for_the_head():
    chain = stand_in()
    chain.answer(POX, "orderApprovedAt", 77)
    chain.lag = 3
    client = client_on(chain)
    with pytest.raises(pox_client.NotYet):
        client.view("orderApprovedAt", 1, block=999)
    with pytest.raises(pox_client.NotYet):
        client.header(999)
    with pytest.raises(pox_client.NotYet):
        client.at_or_past(998)
    assert client.at_or_past(997).number == 997
    assert client.view("orderApprovedAt", 1, block=997) == 77
    chain.lag = 0
    assert client.at_or_past(998).number == 1000
    assert client.view("orderApprovedAt", 1, block=999) == 77


def test_an_rpc_that_answers_nothing_is_no_answer():
    chain = stand_in()
    chain.answer(POX, "orderApprovedAt", 77)
    chain.silent = True
    client = client_on(chain)
    for read in (lambda: client.view("orderApprovedAt", 1, block=1000), client.header,
                 lambda: client.at_or_past(1)):
        with pytest.raises(pox_client.NoAnswer):
            read()


def test_an_answer_that_does_not_decode_is_no_answer():
    # An address that holds no contract answers no bytes.
    chain = stand_in()
    del chain.contracts[POX.lower()]
    with pytest.raises(pox_client.NoAnswer):
        client_on(chain).view("orderApprovedAt", 1, block=1000)


# ------------------------------------------------------------ the gas table

def test_the_gas_tables_layout_is_the_specifications():
    layout = spec_json("gas-table.json")["layout"]
    for word, constants in pox_client.GAS_TABLE_LAYOUT:
        assert [(c["name"], c["at"], c["bits"]) for c in layout[word]] == list(constants)
        assert all(c["word"] == word for c in layout[word])


def test_each_table_of_the_specification_is_read_as_its_constants():
    for table in spec_json("gas-table.json")["tables"]:
        decoded = pox_client.gas_table_of(1, int(table["first"], 16), int(table["second"], 16),
                                          int(table["third"], 16))
        assert {name: str(getattr(decoded, name)) for name in table["constants"]} == table["constants"]
        assert (decoded.threshold, decoded.road) == (table["threshold"], table["road"])


def test_the_newest_gas_table_is_read_at_the_block():
    chain = stand_in()
    table = spec_json("gas-table.json")["tables"][1]
    chain.answer(POX, "gasTableCount", 2)
    words = {"first": int(table["first"], 16), "second": int(table["second"], 16), "third": int(table["third"], 16)}
    chain.answer(POX, "gasTableOf", lambda args, block: words if args[0] == 2 else {"first": 0, "second": 0,
                                                                                    "third": 0})
    found = client_on(chain).gas_table(990)
    assert found.version == 2 and found.gStart == int(table["constants"]["gStart"])
    assert found.gBack == int(table["constants"]["gBack"])
    for name in ("gNoticeSpot", "gContest", "gEnd", "gPlaceSpot", "gReject"):
        assert getattr(found, name) == int(table["constants"][name]), name
    chain.answer(POX, "gasTableCount", 0)
    none = client_on(chain).gas_table(990)
    assert none.version == 0 and set(none[1:]) == {0}


# --------------------------------------------------------- the parameter set

def parameter_set(**overrides):
    values = {name: place + 1 for place, name in enumerate(matching.PARAMETER_FIELDS)}
    values["claims"] = False
    values.update(overrides)
    return values


def sets_chain(sets, abi=None):
    chain = stand_in()
    if abi is not None:
        chain.contracts[MATCHING.lower()] = type(chain.contracts[MATCHING.lower()])(MATCHING, abi)
    chain.answer(MATCHING, "parameterSetCount", len(sets))
    chain.answer(MATCHING, "parameterSet", lambda args, block: sets[args[0]])
    return chain


def test_the_set_in_force_is_read_by_its_names_from_the_newest_down():
    sets = [parameter_set(effectAt=1000), parameter_set(effectAt=2000, maxSteps=3)]
    chain = sets_chain(sets)
    client = client_on(chain)
    found = client.parameters_in_force(1999, 990)
    assert found == matching.Parameters(**sets[0])
    assert client.parameters_in_force(2000, 990) == matching.Parameters(**sets[1])
    assert client.parameters_in_force(999, 990) is None
    # From the newest set down: at 2000 only the newest is read.
    chain.requests.clear()
    client.parameters_in_force(2000, 990)
    assert len([m for m, _ in chain.requests if m == "eth_call"]) == 2


def test_a_set_with_a_field_the_agent_does_not_know_is_refused():
    abi = copy.deepcopy(ABIS["matching"])
    struct = next(e for e in abi if e.get("type") == "function" and e["name"] == "parameterSet")["outputs"][0]
    struct["components"].append({"name": "newField", "type": "uint32", "internalType": "uint32"})
    sets = [dict(parameter_set(effectAt=1000), newField=5)]
    client = pox_client.PoxClient(Web3(sets_chain(sets, abi)), POX, NAMED, dict(ABIS, matching=abi))
    with pytest.raises(matching.UnknownParameters) as refused:
        client.parameters_in_force(2000, 990)
    assert "newField" in str(refused.value)


def test_the_client_reads_the_abis_of_the_release():
    assert ABIS["pox"] == json.loads(Path(config.abi_filepath).read_text())
    assert ABIS["matching"] == json.loads(Path(config.matching_abi_filepath).read_text())


# ------------------------------------------------------------ the broker

def broker_chain(*addresses):
    chain = stand_in()
    for address in addresses:
        chain.deploy(address, "broker")
    return chain


def test_the_brokers_params_are_read_by_the_names_of_their_28_fields():
    components = entry("params", "broker")["outputs"][0]["components"]
    assert len(components) == 28
    values = {c["name"]: value_of(c["type"], place) for place, c in enumerate(components)}
    chain = broker_chain(BROKER)
    chain.answer(BROKER, "params", values)
    found = client_on(chain).view("params", block=1000)
    assert found._fields == tuple(c["name"] for c in components)
    assert (found.blockMillis, found.brokerGraceSeconds, found.commitMinSeconds) == (
        values["blockMillis"], values["brokerGraceSeconds"], values["commitMinSeconds"])
    assert [c["name"] for c in components].index("blockMillis") == 13
    assert [c["name"] for c in components].index("brokerGraceSeconds") == 24


def test_a_view_of_the_broker_is_read_at_the_address_its_caller_names_under_the_brokers_abi():
    owner = "0x" + "d0" * 20
    chain = broker_chain(BROKER, owner)
    window = {"found": True, "predecessor": 4100, "successorPlaced": True, "successor": 4101,
              "fromBlock": 52646661, "toBlock": 52646961}
    chain.answer(owner, "succeededHandoverOf", lambda args, block: dict(window) if args[0] == 4101 else
                 dict(window, found=False))
    chain.answer(BROKER, "succeededHandoverOf", dict(window, found=False))
    client = client_on(chain)
    found = client.view("succeededHandoverOf", 4101, block=1000, at=owner)
    assert (found.found, found.predecessor, found.fromBlock, found.toBlock) == (True, 4100, 52646661, 52646961)
    assert client.view("succeededHandoverOf", 4101, block=1000).found is False
    called = [params[0]["to"].lower() for method, params in chain.requests if method == "eth_call"]
    assert called == [owner, BROKER.lower()]
    # A PoX that names no broker: its data owner's views are read all the same.
    none = pox_client.PoxClient(Web3(chain), POX, dict(NAMED, broker="0x" + "00" * 20), ABIS)
    assert none.view("succeededHandoverOf", 4101, block=1000, at=owner).found is True
    with pytest.raises(pox_client.NoAnswer):
        none.view("succeededHandoverOf", 4101, block=1000)
    with pytest.raises(pox_client.NoAnswer):
        none.view("succeededHandoverOf", 4101, block=1000, at="0x" + "00" * 20)


def test_the_output_rows_of_an_order_in_one_block_are_read_and_a_log_of_another_address_is_left_out():
    chain = stand_in()
    other = "0x" + "e1" * 20
    chain.deploy(other, "pox")
    row, signature = b"\x02" + bytes(118), b"\x1b" * 65
    chain.emit(POX, "OutputRow", 995, orderId=4100, position=0, previousBlock=990, previousHead=b"\x11" * 32,
               row=row, signature=signature)
    chain.emit(other, "OutputRow", 995, orderId=4100, position=1, previousBlock=995, previousHead=b"\x22" * 32,
               row=row, signature=signature)
    chain.emit(POX, "OutputRow", 995, orderId=4101, position=0, previousBlock=990, previousHead=bytes(32), row=row,
               signature=signature)
    chain.emit(POX, "OutputRow", 996, orderId=4100, position=1, previousBlock=995, previousHead=bytes(32), row=row,
               signature=signature)
    client = client_on(chain)
    found = client.output_rows(4100, 995, 1000)
    assert [(log["orderId"], log["position"], log["previousBlock"], bytes(log["previousHead"]), bytes(log["row"]),
             bytes(log["signature"])) for log in found] == [(4100, 0, 990, b"\x11" * 32, row, signature)]
    queries = [params[0] for method, params in chain.requests if method == "eth_getLogs"]
    assert [(int(q["fromBlock"], 16), int(q["toBlock"], 16)) for q in queries] == [(995, 995)]
    assert client.output_rows(4100, 0, 1000) == []
    with pytest.raises(pox_client.NotYet):
        client.output_rows(4100, 1001, 1000)
