"""ipfs_intake: a runner in a web page uploads under the browser's CORS rules
(reported 2026-11-16 on the bloxberg testnet intake: the browser blocked the
payload upload because the intake answered the OPTIONS preflight with 501 and
no reply carried Access-Control-Allow-Origin). The intake answers the
preflight with 204 and CORS_HEADERS and puts Access-Control-Allow-Origin on
every reply, refusals included, so the page reads the status and the body.
The handler is driven over a connection held in memory (intake_requests):
no socket connects to the intake's port."""
import json
import logging

import pytest

from intake_requests import request
from ipfs_intake import CORS_HEADERS, OWNER_SIGNATURE_HEADER, PayloadIntake

PATH = "/payload/bloxberg_testnet/7/Qm" + "a" * 44


@pytest.fixture
def intake(tmp_path):
    """A started intake on an ephemeral loopback port, serving no network."""
    served = PayloadIntake(str(tmp_path / "ledger.json"), "127.0.0.1:0", logging.getLogger("test-intake"))
    served.start()
    yield served
    served._server.shutdown()
    served._server.server_close()


def test_the_preflight_is_answered_with_the_cors_headers(intake):
    status, headers, data, _ = request(intake, "OPTIONS", PATH, {
        "Origin": "https://dapp.example",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-etny-owner-signature",
    })
    assert status == 204
    assert data == b""
    for name, value in CORS_HEADERS:
        assert headers[name.lower()] == value
    allowed = [h.strip().lower() for h in headers["access-control-allow-headers"].split(",")]
    assert "content-type" in allowed
    assert OWNER_SIGNATURE_HEADER.lower() in allowed
    assert "POST" in headers["access-control-allow-methods"].split(", ")


def test_a_refusal_carries_the_allow_origin_header(intake):
    status, headers, data, _ = request(intake, "POST", PATH, {
        "Origin": "https://dapp.example",
        "Content-Type": "application/octet-stream",
        "Content-Length": "1",
    }, body=b"x")
    assert status == 404
    assert json.loads(data) == {"error": "unknown network bloxberg_testnet"}
    assert headers["access-control-allow-origin"] == "*"


def test_a_get_carries_the_allow_origin_header(intake):
    status, headers, _, _ = request(intake, "GET", PATH, {"Origin": "https://dapp.example"})
    assert status == 405
    assert headers["access-control-allow-origin"] == "*"


def test_the_allow_origin_header_is_the_first_cors_header():
    assert CORS_HEADERS[0] == ("Access-Control-Allow-Origin", "*")
