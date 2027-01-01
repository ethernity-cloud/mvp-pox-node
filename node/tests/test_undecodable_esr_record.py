"""An Enclave State Registry record whose CID is not UTF-8 is set aside alone:
the other records of its page and of the pages after it are read, whichever
way the registry is read (its enumeration, or its StateCommitted logs where
it has none), and the fence's state of every other enclave is staged. An RPC
that fails is no such record: the enumeration ends with the records read
before it, and the log scan answers none and keeps its block.

The node is test_rows_and_records' (an EtnyPoXNode built without __init__);
its registry is a web3 contract on the agent's own esr.abi, over
test_undecodable_request's provider, which opens no socket: web3 decodes the
ABI encoding of each answer and log."""
import logging
from types import SimpleNamespace

import pytest
from eth_abi import encode
from web3 import Web3

import config
import utils
from test_rows_and_records import GOOD, NAMED, ORDER, agent, node_on  # noqa: F401
from test_undecodable_request import LATIN_1_PAGE, RPC_ERROR, Body, Provider, contract_on, returned

REGISTRY = Web3.to_checksum_address("0x" + "99" * 20)
TOPIC = Web3.keccak(text="StateCommitted(address,bytes32,string,uint256,uint256,uint256)")
KEY = b"\x07" * 32
NOT_UTF8 = b"b\xff" + GOOD.encode()[2:]
HEAD = 120


def enclave(number):
    return Web3.to_checksum_address(f"0x{number:040x}")


class Registry:
    """The registry behind a web3 contract (`contract`), at block HEAD: its
    entries are `records` (each a CID's bytes, entry n the key KEY of
    enclave(n + 1), version 1), its StateCommitted logs `commits` (enclave,
    CID, block, version). Without `enumerated` entryCount() reverts. `bodies`
    ({method: Body}) are answered for a method in place of its answer,
    `pages` holds the start of each page read."""

    def __init__(self, records=(), commits=(), enumerated=True):
        self.records = list(records)
        self.commits = list(commits)
        self.enumerated = enumerated
        self.bodies = {}
        self.pages = []
        self.w3 = Web3(Provider(self.answer))
        self.contract = contract_on(self.w3, REGISTRY, config.esr_abi_filepath, (
            "entryCount", "getEntriesFrom", "getState", "StateCommitted"))

    def answer(self, method, params):
        if method in self.bodies:
            return self.bodies[method]
        if method == "eth_blockNumber":
            return hex(HEAD)
        if method == "eth_getLogs":
            (query,) = params
            assert query["address"] == [REGISTRY] and query["topics"] == [Web3.to_hex(TOPIC)]
            first, last = int(query["fromBlock"], 16), int(query["toBlock"], 16)
            return [self.log(index, *commit) for index, commit in enumerate(self.commits) if first <= commit[2] <= last]
        function, arguments = self.contract.decode_function_input(params[0]["data"])
        if function.fn_name == "entryCount":
            return returned(function, [len(self.records)]) if self.enumerated else Body(RPC_ERROR)
        if function.fn_name == "getState":
            return returned(function, [self.records[int(arguments["enclave"], 16) - 1], 1, 0])
        start = arguments["startIndex"]
        self.pages.append(start)
        page = self.records[start:start + arguments["limit"]]
        return returned(function, [[enclave(start + n + 1) for n in range(len(page))], [KEY] * len(page), page,
                                   [1] * len(page), [0] * len(page), len(self.records)])

    @staticmethod
    def log(index, committer, cid, block, version):
        return {"address": REGISTRY, "blockHash": "0x" + "bb" * 32, "blockNumber": hex(block), "logIndex": hex(index),
                "transactionHash": "0x" + "cc" * 32, "transactionIndex": "0x0", "removed": False,
                "topics": [Web3.to_hex(TOPIC), "0x" + committer[2:].lower().rjust(64, "0"), Web3.to_hex(KEY)],
                "data": Web3.to_hex(encode(["bytes", "uint256", "uint256", "uint256"], [cid, version, 1, 0]))}


def node_of(agent, monkeypatch, tmp_path, registry):
    """(node, store) of test_rows_and_records.node_on on `registry`."""
    node, _, store = node_on(agent, monkeypatch, tmp_path)
    node._EtnyPoXNode__esr = registry.contract
    node._EtnyPoXNode__w3 = registry.w3
    node._EtnyPoXNode__esr_last_block = 0
    node.esr_progress = utils.Cache(1000, str(tmp_path / "esr_progress.json"))
    return node, store


def state_cid(number):
    return utils.unixfs_cid(b"state %d" % number).encode()


def set_aside(caplog):
    return [message for message in caplog.messages if "set aside" in message]


@pytest.mark.parametrize("count, bad, pages", [(3, 1, [0]), (400, 250, [0, 200])],
                         ids=["the middle of one page", "the second page of two"])
def test_the_records_beside_one_that_is_not_utf8_are_read_from_the_enumeration(
        agent, monkeypatch, tmp_path, caplog, count, bad, pages):
    cids = [NOT_UTF8 if number == bad else state_cid(number) for number in range(count)]
    registry = Registry(cids)
    node, _ = node_of(agent, monkeypatch, tmp_path, registry)
    for _ in range(2):
        records = node._EtnyPoXNode__esr_current_state_cids()
        assert [(record["enclave"], record["key"], record["cid"], record["version"]) for record in records] == [
            (enclave(number + 1), KEY.hex(), cids[number].decode(), 1) for number in range(count) if number != bad]
    assert registry.pages == pages * 2
    # One line for the record, quoted as its bytes, at the first read alone.
    assert set_aside(caplog) == [f"ESR record {enclave(bad + 1)}/{KEY.hex()[:10]} names {str(NOT_UTF8)[:80]!r}, not a "
                                 f"CID in canonical text; set aside"]


def test_the_state_of_an_order_is_staged_beside_a_record_that_is_not_utf8(agent, monkeypatch, tmp_path):
    node, store = node_of(agent, monkeypatch, tmp_path, Registry([NOT_UTF8, GOOD.encode()]))
    assert node.stage_esr_state_for_read("bucket") == 1
    assert ("put_file_content", f"state.{GOOD}.enc") in store.calls


@pytest.mark.parametrize("body", [RPC_ERROR, LATIN_1_PAGE], ids=["an RPC error", "an HTTP page that is not UTF-8"])
def test_a_page_the_rpc_does_not_answer_ends_the_enumeration_with_the_records_before_it(
        agent, monkeypatch, tmp_path, caplog, body):
    registry = Registry([state_cid(number) for number in range(400)])
    node, _ = node_of(agent, monkeypatch, tmp_path, registry)
    answer = registry.answer
    registry.w3.provider.answer = lambda method, params: (
        Body(body) if registry.pages == [0] else answer(method, params))
    assert len(node._EtnyPoXNode__esr_current_state_cids()) == 200
    assert set_aside(caplog) == [] and "ESR getEntriesFrom(200) failed" in caplog.text


def test_the_logs_beside_one_that_is_not_utf8_are_read_where_there_is_no_enumeration(
        agent, monkeypatch, tmp_path, caplog):
    cids = [state_cid(0), NOT_UTF8, state_cid(2)]
    registry = Registry(cids, [(enclave(number + 1), cid, 50 + number, 1) for number, cid in enumerate(cids)],
                        enumerated=False)
    node, _ = node_of(agent, monkeypatch, tmp_path, registry)
    records = node._EtnyPoXNode__esr_current_state_cids()
    assert sorted((record["enclave"], record["cid"]) for record in records) == [
        (enclave(1), cids[0].decode()), (enclave(3), cids[2].decode())]
    assert node._EtnyPoXNode__esr_last_block == HEAD and "ESR state scan failed" not in caplog.text


@pytest.mark.parametrize("body", [RPC_ERROR, LATIN_1_PAGE], ids=["an RPC error", "an HTTP page that is not UTF-8"])
def test_a_log_scan_the_rpc_does_not_answer_reads_no_record_and_keeps_its_block(
        agent, monkeypatch, tmp_path, caplog, body):
    registry = Registry([state_cid(0)], [(enclave(1), state_cid(0), 50, 1)], enumerated=False)
    registry.bodies["eth_getLogs"] = Body(body)
    node, _ = node_of(agent, monkeypatch, tmp_path, registry)
    node._EtnyPoXNode__esr_last_block = 40
    assert node._EtnyPoXNode__esr_current_state_cids() == []
    assert node._EtnyPoXNode__esr_last_block == 40 and "ESR state scan failed" in caplog.text


@pytest.mark.parametrize("commits, block, pairs", [
    ([(NOT_UTF8, 90, 1), (NAMED.encode(), 111, 2)], 90, {1: None, 2: GOOD}),
    ([(GOOD.encode(), 80, 1), (NOT_UTF8, 90, 2), (NAMED.encode(), 111, 3)], 90, {1: GOOD, 2: GOOD}),
    ([(NOT_UTF8, 110, 1), (NAMED.encode(), 111, 2)], 110, {1: None, 2: GOOD}),
    ([(GOOD.encode(), 80, 1), (NOT_UTF8, 110, 2)], 110, {2: GOOD}),
], ids=["before the bound", "before the bound, after an older commit", "after the bound",
        "after the bound, its key's last commit"])
def test_the_fences_state_of_an_enclave_is_staged_beside_a_commit_that_is_not_utf8(
        agent, monkeypatch, tmp_path, caplog, commits, block, pairs):
    caplog.set_level(logging.DEBUG)
    bound = 100
    registry = Registry(commits=[*((enclave(1), *commit) for commit in commits),
                                 (enclave(2), GOOD.encode(), 95, 1), (enclave(2), NAMED.encode(), 112, 2)])
    node, store = node_of(agent, monkeypatch, tmp_path, registry)
    st = node._EtnyPoXNode__order_handover = {"fence_ticks": 0, "fence_scanned_to": None, "head": HEAD,
                                              "fence_pairs": {}, "fence_staged": set(), "fence_done": False}
    node._EtnyPoXNode__stage_fence_blobs("bucket", ORDER, bound)
    assert st["fence_staged"] == {GOOD} and ("put_file_content", f"state.{GOOD}.enc") in store.calls
    assert st["fence_pairs"] == {(enclave(number).lower(), KEY.hex()): cid for number, cid in pairs.items()}
    assert f"ESR commit in block {block}: its CID is not UTF-8; left out" in caplog.messages
