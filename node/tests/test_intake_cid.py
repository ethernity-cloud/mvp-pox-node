"""ipfs_intake: the URL's CID is taken only as utils.canonical_cid takes one,
before the body is read and before any chain read or log line of the
intake; the body's CID is computed from its bytes (utils.unixfs_cid) and
compared with the URL's after the chain reads that come before the body and
before the request's rows are read and anything is added or pinned, on the
request's road and on the owner's signature alike; a body of another CID is
refused and nothing of it is stored. The request id is 1 to 78 ASCII digits
and the Content-Length ASCII digits within the bound, each read before
int(); the log line of a request carries its path only where the intake
takes it; a Storage marked not connected is connected once, with no
restart, before a 503. Driven through PayloadIntake.upload, the function
the handler calls, and through the handler over a connection held in
memory (intake_requests); the same on Windows and on POSIX."""
import json
import logging

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct

import utils
from intake_requests import post, request
from ipfs_intake import PayloadIntake, owner_signature_message

NETWORK = "bloxberg_testnet"
REQUEST = 7
BODY = b"the sealed code of a task"
CID = utils.unixfs_cid(BODY)
# URL CIDs canonical_cid does not take; each passes the path's pattern.
NOT_CANONICAL = ["Qm" + "1" * 44, CID.upper(), CID + "a", "b" + "a" * 65_000]
NOT_CANONICAL_IDS = ["46 characters beginning Qm", "upper-case base32", "one character more", "65,001 characters"]
LOGGER_NAME = "intake-cid"


class Contract:
    """The PoX's stand-in: DO request REQUEST names CID in its metadata2,
    and the count of DO requests is REQUEST + 1 (the PoX holds the requests
    0 to REQUEST); every read is recorded, and the request id of each
    metadata read in `requests`."""

    def __init__(self, owner="0x" + "ee" * 20):
        self.reads = []
        self.requests = []
        self.owner = owner

    def caller(self):
        contract = self

        class Caller:
            def _getDORequestMetadata(self, do_req):
                contract.reads.append("_getDORequestMetadata")
                contract.requests.append(do_req)
                return ("0x", "v3:tree:etny-pynithy-testnet:compose:challenge:cert", f"v3:{CID}", "v3:", "")

            def _getMetadataCountForRequest(self, do_req):
                contract.reads.append("_getMetadataCountForRequest")
                return 0

            def _getDORequest(self, do_req):
                contract.reads.append("_getDORequest")
                return (contract.owner, 1, 1, 1, 1, 1, 1, 0)

            def _getDORequestsCount(self):
                contract.reads.append("_getDORequestsCount")
                return REQUEST + 1
        return Caller()


class Storage:
    """Kubo's stand-in: add_bytes_raw answers the CID of the bytes it is
    given; each add, provide and unpin is recorded."""
    connected = True

    def __init__(self):
        self.calls = []

    def add_bytes_raw(self, body, name):
        self.calls.append(("add", body))
        return utils.unixfs_cid(body)

    def provide(self, cid):
        self.calls.append(("provide", cid))


def intake_on(tmp_path, contract):
    """(intake, storage) serving NETWORK over `contract` and a Storage
    stand-in, its chain wait 5 s (no read of the stand-ins raises)."""
    one = PayloadIntake(str(tmp_path / "ledger.json"), "127.0.0.1:0", logging.getLogger(LOGGER_NAME),
                        chain_wait_seconds=5)
    storage = Storage()
    one.register_network(NETWORK, contract, storage, logging.getLogger(LOGGER_NAME))
    return one, storage


@pytest.fixture
def served(tmp_path):
    """(intake, contract, storage) of a started intake on an ephemeral
    loopback port, its server shut down after the test."""
    contract = Contract()
    one, storage = intake_on(tmp_path, contract)
    one.start()
    yield one, contract, storage
    one._server.shutdown()
    one._server.server_close()


@pytest.mark.parametrize("cid", NOT_CANONICAL, ids=NOT_CANONICAL_IDS)
def test_a_url_cid_that_is_no_canonical_cid_is_refused_before_any_chain_read_or_log_line(tmp_path, caplog, cid):
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    contract = Contract()
    one, storage = intake_on(tmp_path, contract)
    caplog.clear()
    assert post(one, NETWORK, REQUEST, cid, BODY) == (400, {"error": "not a CID in canonical text"})
    assert contract.reads == [] and storage.calls == [] and one.ledger.items() == []
    assert caplog.records == []


@pytest.mark.parametrize("cid", NOT_CANONICAL, ids=NOT_CANONICAL_IDS)
def test_the_handler_refuses_such_a_url_before_it_reads_the_body(served, cid):
    one, contract, storage = served
    status, headers, data, unread = request(one, "POST", f"/payload/{NETWORK}/{REQUEST}/{cid}",
                                            {"Content-Length": str(len(BODY))}, BODY)
    assert (status, json.loads(data)) == (400, {"error": "not a CID in canonical text"})
    assert unread == BODY and contract.reads == [] and storage.calls == []


def test_a_body_whose_cid_is_not_the_urls_is_refused_after_the_checks_that_need_no_body_and_nothing_is_added(
        tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    contract = Contract()
    one, storage = intake_on(tmp_path, contract)
    caplog.clear()
    other = b"other bytes than the request names"
    assert post(one, NETWORK, REQUEST, CID, other) == (
        400, {"error": "the bytes do not hash to the cid", "computed": utils.unixfs_cid(other)})
    assert contract.reads == ["_getDORequestMetadata"]
    assert storage.calls == [] and one.ledger.items() == []
    assert [record.getMessage() for record in caplog.records] == [
        f"[intake] {NETWORK} request {REQUEST}: bytes hash to {utils.unixfs_cid(other)}, not {CID}; refused"]


def test_a_body_of_the_urls_cid_that_the_request_names_is_added_pinned_and_recorded(served):
    one, contract, storage = served
    status, headers, data, unread = request(one, "POST", f"/payload/{NETWORK}/{REQUEST}/{CID}",
                                            {"Content-Length": str(len(BODY))}, BODY)
    assert (status, json.loads(data)) == (200, {"status": "pinned", "cid": CID})
    assert unread == b"" and storage.calls == [("add", BODY), ("provide", CID)]
    assert contract.reads[0] == "_getDORequestMetadata" and one.ledger.has(NETWORK, REQUEST, CID)


@pytest.mark.parametrize("request_id", ["1" * 79, "1" * 4301, "%D9%A7", "-7", "+7", ""],
                         ids=["79 digits", "4,301 digits", "a digit outside ASCII, percent-encoded", "a sign", "a plus",
                              "none"])
def test_a_request_id_that_is_no_1_to_78_ascii_digits_is_answered_as_a_path_that_is_none(served, request_id):
    one, contract, storage = served
    status, headers, data, unread = request(one, "POST", f"/payload/{NETWORK}/{request_id}/{CID}",
                                            {"Content-Length": str(len(BODY))}, BODY)
    assert status == 404 and unread == BODY and contract.reads == [] and storage.calls == []


def test_a_request_id_of_78_digits_is_read_as_a_number(served):
    one, contract, storage = served
    status, headers, data, unread = request(one, "POST", f"/payload/{NETWORK}/{'9' * 78}/{CID}",
                                            {"Content-Length": str(len(BODY))}, BODY)
    assert (status, json.loads(data)) == (200, {"status": "pinned", "cid": CID})
    assert contract.requests == [int("9" * 78)] and one.ledger.has(NETWORK, int("9" * 78), CID)


@pytest.mark.parametrize("length, status", [("-1", 400), ("-5", 400), ("+10", 400), ("1_0", 400), ("1 0", 400),
                                            ("0x10", 400), ("1e3", 400), ("1" * 10, 400), ("104857601", 413)],
                         ids=["-1", "-5", "+10", "1_0", "a space inside", "0x10", "1e3", "ten digits",
                              "above the bound"])
def test_a_content_length_that_is_no_ascii_digits_within_the_bound_is_refused_before_the_body_is_read(
        served, length, status):
    one, contract, storage = served
    head, _, data, unread = request(one, "POST", f"/payload/{NETWORK}/{REQUEST}/{CID}", {"Content-Length": length},
                                    BODY)
    assert head == status and unread == BODY and storage.calls == []


@pytest.mark.parametrize("path, taken", [(f"/payload/{NETWORK}/{REQUEST}/{CID}", True),
                                         (f"/payload/{NETWORK}/{REQUEST}/{CID.upper()}", False),
                                         ("/payload/" + "x" * 300, False)],
                         ids=["a path the intake takes", "a CID that is not canonical", "another path"])
def test_the_log_line_of_a_request_carries_its_path_only_where_the_intake_takes_it(served, caplog, path, taken):
    logged = f"POST {path}" if taken else f"POST a path the intake does not take ({len(path)} characters)"
    one, contract, storage = served
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    request(one, "POST", path, {"Content-Length": str(len(BODY))}, BODY)
    lines = [record.getMessage() for record in caplog.records if record.funcName == "log_message"]
    assert lines == [f"[intake] {logged}"]


def test_a_storage_marked_not_connected_is_connected_once_with_no_restart_before_the_503(tmp_path):
    contract = Contract()
    one, storage = intake_on(tmp_path, contract)
    asked = []
    storage.connected = False
    storage.connect = lambda attempts=3, restart=True: asked.append((attempts, restart)) or False
    assert post(one, NETWORK, REQUEST, CID, BODY) == (503, {"error": "IPFS unavailable"})
    assert asked == [(1, False)] and storage.calls == []
    storage.connect = lambda attempts=3, restart=True: asked.append((attempts, restart)) or True
    assert post(one, NETWORK, REQUEST, CID, BODY) == (200, {"status": "pinned", "cid": CID})
    assert asked == [(1, False), (1, False)] and storage.connected is True
