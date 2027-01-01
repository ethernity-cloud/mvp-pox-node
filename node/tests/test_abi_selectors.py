"""The ABI files under node/ are byte copies of their files of
pox-smart-contract-litvm abi/ at SPEC_COMMIT (tests/litvm_spec.py), and the
calls and events of the agent are the release's: every function and event
the sources call or scan (each call and event agent-objects.json calls
names of the agent's objects among them), named in CALLS and EVENTS with the file they are
bound under (each view of pox_client.VIEWS and each send of
pox_client.SIMULATED among them), is in that file at
the signature the agent uses and carries its
selector (an event its topic0) in spec/abi-selectors.json at that commit,
and each call of the token, whose file abi-selectors.json does not cover, is
in its file; a scan of the sources finds no call or event that the tables
do not name;
the functions, events and errors of each copied file that abi-selectors.json
covers are exactly its entries of that file; the image registry's events
and records etny-node.py binds in code are the registry file's; the
resolver's two selectors XOR to broker-interface-id.json's id; the
ValidatorRegistry's ABI of cas_resolver holds setEpoch(); and
utils.result_transaction reads a signed _addResultToOrder(uint256,string),
the seven result-v5.json examples' fields by position."""
import json
import re
import subprocess
from pathlib import Path

import pytest
from eth_abi import encode
from eth_account import Account
from eth_utils import keccak
from eth_utils.abi import collapse_if_tuple
from web3 import Web3

import cas_resolver
import config
import pox20
import pox_client
from litvm_spec import SPEC_COMMIT, litvm_checkout, not_held, spec_json
from utils import ADD_RESULT_SELECTOR, result_transaction

NODE = Path(__file__).resolve().parents[1]
# {bundled ABI file: the abi/ file it is a byte copy of}.
COPIED_ABIS = {
    config.abi_filepath: "EthernityImplementationV2_2_0.json",
    config.image_registry_abi_filepath: "ECImageRegistryV4.json",
    config.reader_abi_filepath: "PoxReader.json",
    config.pricing_abi_filepath: "PoxPricing.json",
    config.broker_abi_filepath: "ReservationBroker.json",
    config.resolver_abi_filepath: "IReservationResolver.json",
    config.erc20_abi_filepath: "IEthernityCloudERC20.json",
    config.matching_abi_filepath: "IPoxMatching.json",
    config.match_reader_abi_filepath: "IPoxMatchReader.json",
    config.esr_abi_filepath: "EnclaveStateRegistry.json",
    config.approvals_abi_filepath: "IPoxApprovals.json",
}

# {ABI file: [signature the agent calls]}
CALLS = {
    config.abi_filepath: [
        "VERSION()",
        "matchingAddress()",
        "pricingAddress()",
        "readerAddress()",
        "reservationBrokerAddress()",
        "erc20Address()",
        "approvalsAddress()",
        "_getOrder(uint256)",
        "_getDORequest(uint256)",
        "_getDORequestsCount()",
        "_getOrdersCount()",
        "orderPlacedAt(uint256)",
        "orderApprovedAt(uint256)",
        "farmJoinOf(address)",
        "farmApprovalOf(address,address)",
        "payoutAddressOf(address)",
        "setPayoutAddress(address)",
        # pox_client.VIEWS of the PoX.
        "recordOf(address)",
        "offerOf(uint256)",
        "orderOfDPRequest(uint256)",
        "ordersOfNode(address)",
        "orderLinkOf(uint256)",
        "bondOf(address)",
        "endTerms()",
        "balanceOfLedger(address)",
        "getDORequestStamp(uint256)",
        "getDORequestBid(uint256)",
        "doStamp(uint256)",
        "doTerms(uint256)",
        "doFees(uint256)",
        "getDORequestImages(uint256)",
        "imageOf(uint256)",
        "getOrderStatus(uint256)",
        "sessionOf(uint256)",
        "orderTerms(uint256)",
        "orderDeclared(uint256)",
        "orderReport(uint256)",
        "orderTerminatedAt(uint256)",
        "orderResultAt(uint256)",
        "orderResultDigest(uint256)",
        "settlementOutcome(uint256)",
        "verdictOf(uint256)",
        "orderPaidUntil(uint256)",
        "gasTableCount()",
        "gasTableOf(uint256)",
        # The deposit of the node's own hand-over (standing.Standing).
        "resultGasOf(uint256)",
        "keeperCreditOf(uint256,uint8)",
        # pox_client.SIMULATED and placement.Placement's sends.
        "_placeOrder(uint256,uint256)",
        "rejectOrder(uint256)",
        # record_step.RecordStep's sends.
        "setRecord(bytes,uint128,uint40,bytes)",
        "cancelRecord(address,uint8)",
        # standing.Standing's sends.
        "bond(uint256)",
        "addDPRequestV2((uint16,uint16,uint16,uint16,uint16,uint16,uint32),uint256,uint16,bool)",
        "_cancelDPRequest(uint256)",
        "setOfferTip(uint256,uint256)",
        # The sends of the operator's --unbond and --withdraw, and of the
        # node's own withdrawal.
        "unbond(uint256)",
        "withdrawBond()",
        "withdrawFor(address)",
        # order_run.Run's start, its output rows and the node's own closing.
        "start(uint256,address,bytes)",
        "addOutput(uint256,bytes,bytes)",
        "addOutputWithCommits(uint256,bytes,bytes,(address,bytes32,uint8,bytes32,uint64,bytes)[])",
        "_addResultToOrderV2(uint256,string,(uint32,uint32,bytes32,bytes32))",
    ],
    # order_run.OrderChain's read of the pricing, and pox_client.VIEWS of the
    # pricing a broker names.
    config.pricing_abi_filepath: [
        "params()",
        "hasBaseFee()",
    ],
    config.image_registry_abi_filepath: [
        "getLatestTrustedZoneImageCertPublicKey(string,string)",
        "imageDetails(string)",
        "trustedZoneImageDetails(string)",
    ],
    config.esr_abi_filepath: [
        "getState(address,bytes32)",
    ],
    config.reader_abi_filepath: [
        # pox_client.VIEWS of the reader.
        "settlementOf(uint256)",
        "reservedOffer(uint256,(uint16,uint16,uint16,uint16,uint16,uint16,uint32),uint32,bytes32,bytes32)",
        "keysOf(string)",
        # The quote the tip of the node's offer reads.
        "quote()",
    ],
    config.broker_abi_filepath: [
        "holderOf(uint256)",
        "farmOf(address)",
        "joinFarm(address,uint64,bytes)",
        "supportsInterface(bytes4)",
        # pox_client.VIEWS of the broker.
        "templateVersionOf(uint256,uint16)",
        "handoverOf(uint256)",
        "succeededHandoverOf(uint256)",
        "params()",
        "commitmentOf(address)",
        "orderReservation(uint256)",
        "reservationOf(uint256)",
        "pricing()",
        "templateOf(uint256)",
        "orderEndSlot(uint256)",
        # standing.Standing's announcement of a hand-over, also by eth_call
        # (pox_client.SIMULATED).
        "requestHandover(uint256,uint64,uint64,address)",
        # standing.Standing's commitment to reserved orders.
        "commitReserved(uint64)",
        # missed_window.MissedWindow's sends, the notice also by eth_call
        # (pox_client.SIMULATED), and own_handover.OwnHandover's void, also by
        # eth_call and its estimate.
        "notice(uint256,uint256,uint8)",
        "fail(uint256,uint256,uint8)",
        # The address the rest of the node's own hand-over's deposit returns
        # to (standing.Standing), and the orders own_handover.OwnHandover
        # reads not booked.
        "farmRewardOf(address)",
        "pendingOrdersOf(uint256)",
        # keeper_place.AcceptorPlace's place, also by eth_call
        # (pox_client.SIMULATED), and the offers the broker ranks.
        "place(uint256,uint256[],string,string,string)",
        "rankedOffers(uint256,bool,uint256,uint256)",
        # acceptance.Acceptance's reads and sends.
        "excludedUntil(uint256,address)",
        "remainingHours(uint256)",
        # keeper_place.ReservationLook's count of reservations.
        "reservationCount()",
        "acceptHandover(uint256)",
        "withdrawAcceptance(uint256)",
    ],
    config.matching_abi_filepath: [
        "slotSeconds()",
        "parameterSetCount()",
        "parameterSet(uint256)",
        "templateOf(bytes32)",
        "periodsOf(address[])",
        "nodeStanding(address)",
        "beatCounts(address)",
        "recordOf(address)",
        "minimumOn()",
        "beat()",
        "announce(uint256,uint16)",
        "pause()",
    ],
    # record_request.Members.
    config.approvals_abi_filepath: [
        "seats()",
        "registry()",
    ],
}

# {ABI file abi-selectors.json does not cover: [signature the agent calls]}:
# the token's approve of the PoX and of a broker's hand-over deposit
# (standing.Standing) and pox_client.VIEWS of the token.
UNCOVERED_CALLS = {
    config.erc20_abi_filepath: [
        "approve(address,uint256)",
        "allowance(address,address)",
        "balanceOf(address)",
    ],
}

# {ABI file: [event signature the agent scans]}
EVENTS = {
    config.abi_filepath: ["DORequestData(uint256,string,string,string,string)", "OrderRejected(uint256,uint256)",
                          "_orderPlacedEV(uint256,uint256,uint256)", "InputRow(uint256,uint32,uint64,bytes32,bytes)",
                          "OutputRow(uint256,uint32,uint64,bytes32,bytes,bytes)",
                          # The node's own withdrawal's receipt (standing.Standing).
                          "Withdrawn(address,uint256)"],
    config.broker_abi_filepath: ["TemplateLogged(uint256,uint16,bytes32,string,string,string)",
                                 # The credit of a keeper's send (missed_window.MissedWindow).
                                 "KeeperRefunded(uint256,address,uint256)",
                                 # The order of a keeper's place, and the ends of the
                                 # node's acceptance of a hand-over (acceptance.Acceptance).
                                 "OrderPlaced(uint256,uint256,address,uint256,uint256,uint32,uint16,uint64,uint256)",
                                 # The placement notice a keeper's place records
                                 # (keeper_place.ReservationLook) and the node's
                                 # acceptance reads (acceptance.Acceptance).
                                 "OrderNoticed(uint256,uint256,uint8,address)",
                                 "HandoverAcceptanceVoided(uint256,uint256,address)",
                                 "NodeSwapped(uint256,uint256,address,uint8,uint64)",
                                 # The settlement of the node's own hand-over's
                                 # deposit (own_handover.OwnHandover).
                                 "HandoverGasSettled(uint256,uint256,address,uint256,uint256)",
                                 # The announcements and the template versions
                                 # an acceptance reads.
                                 "HandoverRequested(uint256,uint256,address,uint64,uint64,address,address)",
                                 "TemplateSet(uint256,uint16,bytes32,uint8,uint256)"],
    config.esr_abi_filepath: ["StateCommitted(address,bytes32,uint8,bytes32,uint64,uint256,uint64,uint64)"],
    config.image_registry_abi_filepath: ["ImageRegistered(string,string,string,address,string)",
                                         "TrustedZoneImageRegistered(string,string,string,address,string)"],
}

# The calls the sources make that the release's PoX does not hold, by name:
# the intake's read of a request's metadata and the mirror's read of an
# order's result. abi-selectors.json lists each among the functions the
# release removed.
NOT_HELD = {"_getDORequestMetadata": "0xd9edc139", "_getResultFromOrder": "0x008a81a6"}

# The calls of the contracts of ethernity-cas, which abi-selectors.json does
# not cover, by the ABI the sources write for each.
OTHER_CONTRACTS = {
    "VALIDATOR_REGISTRY_ABI": ["validatorCount", "validatorSet", "isValidator", "validators", "keyStore", "setEpoch"],
    "CAS_KEY_STORE_ABI": ["multiaddrsOf", "ensNamesOf"],
    "IPFS_ENDPOINTS_ABI": ["ipfsMultiaddrsOf"],
    "the SessionRegistry's ABI of etny-node.py": ["latest", "record"],
}

# A call or an event in a source: of a contract's caller(), functions or
# events, through matching_node.ChainAdapter.function or pox_function, and
# of an image registry's caller.
CALLED = re.compile(r"\.(?:caller\(\)|functions|events)\.(\w+)\(|\b(?:pox_)?function\('(\w+)'|"
                    r"\bregistry\.(?!caller\()(\w+)\(")


def load(path):
    return json.loads(Path(path).read_text())


def signature(entry):
    return f"{entry['name']}({','.join(collapse_if_tuple(i) for i in entry.get('inputs', []))})"


def selectors(abi, kind):
    """{four-byte selector (events: the 32-byte topic): signature} of the
    entries of `kind` in `abi` (a list, or the path of an ABI file), each from
    keccak over its signature."""
    abi = load(abi) if isinstance(abi, Path) else abi
    width = 32 if kind == "event" else 4
    return {keccak(text=signature(e))[:width]: signature(e) for e in abi if e.get("type") == kind}


def spec_values(kind):
    """{signature: selector (events: topic0)} of abi-selectors.json's
    entries of `kind`."""
    key = "topic0" if kind == "event" else "selector"
    return {e["signature"]: e[key] for e in spec_json("abi-selectors.json")["entries"] if e["kind"] == kind}


def cases(table, kind):
    return [pytest.param(path, sig, kind, id=f"{Path(path).name}:{sig}")
            for path, sigs in table.items() for sig in sigs]


@pytest.mark.parametrize("path, source", list(COPIED_ABIS.items()), ids=list(COPIED_ABIS.values()))
def test_each_abi_file_is_its_abi_file_at_the_spec_commit_byte_for_byte(path, source):
    """The bundled copy as git stores it (git hash-object, which takes off
    the CR a checkout with core.autocrlf writes before each LF) is the
    commit's blob."""
    checkout = litvm_checkout()
    if checkout is None:
        pytest.skip(not_held())
    shown = subprocess.run(["git", "-C", str(checkout), "rev-parse", f"{SPEC_COMMIT}:abi/{source}"],
                           capture_output=True, text=True)
    if shown.returncode != 0:
        pytest.skip(not_held())
    stored = subprocess.run(["git", "-C", str(Path(path).parent), "hash-object", str(path)], capture_output=True,
                            text=True, check=True)
    assert stored.stdout.strip() == shown.stdout.strip()


def test_every_abi_file_under_node_is_a_copy():
    found = {path.resolve() for path in NODE.rglob("*.abi") if "tests" not in path.parts}
    assert found == {Path(path).resolve() for path in COPIED_ABIS}


@pytest.mark.parametrize("path,sig,kind", cases(CALLS, "function") + cases(EVENTS, "event"))
def test_each_call_and_event_is_in_its_file_and_carries_its_spec_selector(path, sig, kind):
    width = 32 if kind == "event" else 4
    value = keccak(text=sig)[:width]
    assert value in selectors(Path(path), kind), f"{Path(path).name} lacks {sig}"
    assert spec_values(kind).get(sig) == "0x" + value.hex(), f"abi-selectors.json lacks {sig}"


def test_each_call_and_event_of_the_agents_objects_is_named_under_the_pox_file():
    """Every entry of agent-objects.json calls but the customer's input
    (object "input") names, by its call or its event, a signature of CALLS
    or of EVENTS under the PoX's file."""
    named = [entry for entry in spec_json("agent-objects.json")["calls"] if entry["object"] != "input"]
    assert named
    for entry in named:
        if "call" in entry:
            assert entry["call"]["signature"] in CALLS[config.abi_filepath], entry["call"]["signature"]
        else:
            assert entry["event"]["signature"] in EVENTS[config.abi_filepath], entry["event"]["signature"]


@pytest.mark.parametrize("path,sig", [(path, sig) for path, sigs in UNCOVERED_CALLS.items() for sig in sigs],
                         ids=[f"{Path(path).name}:{sig}" for path, sigs in UNCOVERED_CALLS.items() for sig in sigs])
def test_each_call_of_a_file_the_specification_does_not_cover_is_in_its_file(path, sig):
    spec = spec_json("abi-selectors.json")
    assert COPIED_ABIS[path] not in spec["abis"]
    assert keccak(text=sig)[:4] in selectors(Path(path), "function"), f"{Path(path).name} lacks {sig}"


def test_every_view_of_the_client_is_a_call_of_its_contracts_file():
    files = {"pox": config.abi_filepath, "matching": config.matching_abi_filepath,
             "broker": config.broker_abi_filepath, "reader": config.reader_abi_filepath,
             "pricing": config.pricing_abi_filepath, "token": config.erc20_abi_filepath}
    calls = {**CALLS, **UNCOVERED_CALLS}
    for name, contract in {**pox_client.VIEWS, **pox_client.SIMULATED}.items():
        assert any(sig.partition("(")[0] == name for sig in calls[files[contract]]), name
    logged = re.findall(r"_logs\('(\w+)', '(\w+)'", (NODE / "pox_client.py").read_text(encoding="utf-8"))
    assert logged
    for contract, event in logged:
        assert any(sig.partition("(")[0] == event for sig in EVENTS[files[contract]]), event


def test_a_scan_of_the_sources_finds_no_call_the_tables_do_not_name():
    named = {sig.partition("(")[0] for table in (CALLS, EVENTS, UNCOVERED_CALLS) for sigs in table.values()
             for sig in sigs}
    named |= {function for _, function, _ in pox20.NAMED}
    named |= set(NOT_HELD) | {name for names in OTHER_CONTRACTS.values() for name in names}
    found = set()
    for source in NODE.glob("*.py"):
        for match in CALLED.finditer(source.read_text(encoding="utf-8")):
            found.add(next(group for group in match.groups() if group))
    assert found - named == set()


def test_the_calls_the_release_does_not_hold_are_its_removed_functions():
    removed = {e["signature"].partition("(")[0]: e["selector"] for e in spec_json("abi-selectors.json")["removed"]}
    pox = {sig.partition("(")[0] for sig in selectors(Path(config.abi_filepath), "function").values()}
    for name, selector in NOT_HELD.items():
        assert removed[name] == selector and name not in pox


@pytest.mark.parametrize("name", list(OTHER_CONTRACTS))
def test_the_calls_of_the_ethernity_cas_contracts_are_in_their_abis(name):
    if name in ("VALIDATOR_REGISTRY_ABI", "CAS_KEY_STORE_ABI", "IPFS_ENDPOINTS_ABI"):
        functions = {e["name"] for e in getattr(cas_resolver, name)}
    else:
        text = (NODE / "etny-node.py").read_text(encoding="utf-8")
        functions = set(re.findall(r'"type":"function","name":"(\w+)"', text))
    assert set(OTHER_CONTRACTS[name]) <= functions


@pytest.mark.parametrize("path, source", [(p, s) for p, s in COPIED_ABIS.items()],
                         ids=list(COPIED_ABIS.values()))
def test_every_entry_of_a_covered_file_carries_its_spec_selector(path, source):
    """The functions, events and errors of the bundled copy are exactly
    abi-selectors.json's entries of the abi/ file it copies, each with its
    selector (events: topic0), for each file the specification covers."""
    spec = spec_json("abi-selectors.json")
    if source not in spec["abis"]:
        assert source in ("PoxReader.json", "IEthernityCloudERC20.json")
        return
    for kind, value in (("function", "selector"), ("event", "topic0"), ("error", "selector")):
        found = {(sig, "0x" + sel.hex()) for sel, sig in selectors(Path(path), kind).items()}
        listed = {(e["signature"], e[value]) for e in spec["entries"] if e["abi"] == source and e["kind"] == kind}
        assert found == listed, kind


def test_the_signals_and_the_changed_and_added_entries_the_agent_calls_carry_their_values():
    """VERSION() answers "2.0" on the PoX of this line and matchingAddress()
    names its PoxMatching; every entry of abi-selectors.json's changed and
    added lists that the agent calls holds the value the bundled file gives
    it."""
    spec = spec_json("abi-selectors.json")
    functions = {"0x" + sel.hex(): sig for sel, sig in selectors(Path(config.abi_filepath), "function").items()}
    assert functions[spec["signals"]["version"]["selector"]] == "VERSION()"
    assert spec["signals"]["version"]["answers"][0]["value"] == pox20.RELEASE_VERSION
    assert functions[spec["signals"]["matching"]["selector"]] == "matchingAddress()"
    called = {sig for sigs in CALLS.values() for sig in sigs}
    for entry in spec["changed"]:
        if entry["kind"] == "function" and entry["signature"] in called:
            assert "0x" + keccak(text=entry["signature"])[:4].hex() == entry["now"]
    for entry in spec["added"]:
        if entry["kind"] == "function" and entry["signature"] in called:
            assert "0x" + keccak(text=entry["signature"])[:4].hex() == entry["value"]


@pytest.fixture(scope="module")
def agent():
    import importlib.util
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_image_registry_records_etny_node_binds_in_code_are_the_registry_files(agent):
    """Each event and function of IMAGE_REGISTRY_V2_ABI is the registry
    file's entry of its name, its inputs and outputs alike."""
    registry = {e["name"]: e for e in load(config.image_registry_abi_filepath) if e.get("type") in ("event", "function")}

    def form(entry):
        return ([(i["name"], i["type"], i.get("indexed")) for i in entry.get("inputs", [])],
                [(o["name"], o["type"]) for o in entry.get("outputs", [])])
    bound = json.loads(agent.IMAGE_REGISTRY_V2_ABI)
    assert {e["name"] for e in bound} == {"ImageRegistered", "TrustedZoneImageRegistered", "imageDetails",
                                         "trustedZoneImageDetails"}
    for entry in bound:
        assert form(entry) == form(registry[entry["name"]]), entry["name"]


def test_the_resolver_selectors_make_the_fixtures_interface_id():
    fixture = spec_json("broker-interface-id.json")
    found = {sig.partition("(")[0]: sel for sel, sig in selectors(Path(config.resolver_abi_filepath),
                                                                  "function").items()}
    assert {name: "0x" + sel.hex() for name, sel in found.items()} == fixture["resolver"]["selectors"]
    xor = 0
    for sel in found.values():
        xor ^= int.from_bytes(sel, "big")
    assert f"0x{xor:08x}" == fixture["resolver"]["interfaceId"]


def test_the_validator_registry_abi_reads_the_set_epoch():
    entry = next(e for e in cas_resolver.VALIDATOR_REGISTRY_ABI if e["name"] == "setEpoch")
    assert entry["stateMutability"] == "view" and entry["inputs"] == []
    assert [o["type"] for o in entry["outputs"]] == ["uint64"]
    contract = Web3().eth.contract(abi=cas_resolver.VALIDATOR_REGISTRY_ABI)
    assert contract.encode_abi("setEpoch", args=[]) == "0x" + keccak(text="setEpoch()")[:4].hex()


POX = "0x549A6E06BB2084100148D50F51CF77a3436C3Ae7"


def signed_result_transaction(order_id, result):
    """The hex text, with 0x, of the legacy transaction of
    _addResultToOrder(order_id, result) to POX on chain 8995 (its selector
    and its two arguments ABI-encoded), signed by a test key, as a
    trustedzone writes transaction.txt."""
    account = Account.from_key("0x" + "ab" * 32)
    data = "0x" + (ADD_RESULT_SELECTOR + encode(["uint256", "string"], [order_id, result])).hex()
    signed = account.sign_transaction({
        "nonce": 7, "gasPrice": 10**9, "gas": 400000, "value": 0, "chainId": 8995, "to": POX, "data": data,
    })
    return Web3.to_hex(signed.raw_transaction)


def test_the_result_selector_is_add_result_to_order_of_an_order_id_and_a_string():
    assert ADD_RESULT_SELECTOR == keccak(text="_addResultToOrder(uint256,string)")[:4]


@pytest.mark.parametrize("example", ["plain", "session", "esr", "probed", "transferred", "forced", "replayed"])
def test_result_transaction_yields_the_result_fields_by_position(example):
    fixture = spec_json("result-v5.json")
    case = fixture["examples"][example]
    order_id = fixture["constants"]["orderId"]
    text = signed_result_transaction(order_id, case["result"])
    transaction, rule = result_transaction(text.encode(), order_id, POX, 8995)
    assert rule is None and transaction.text == text
    assert transaction.result == case["result"]
    fields = transaction.result.split(fixture["separator"])
    assert len(fields) == fixture["fieldCount"]
    expected = {f["index"]: f["value"] for f in case["fields"]}
    for index in (1, 4, 6, 12, 14):
        assert fields[index] == expected[index]
    assert fields[12].startswith("etny-esr-commits=")
    assert fields[14].startswith("etny-esr-gas=")
