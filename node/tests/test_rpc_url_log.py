"""What the agent's log shows of the RPC URL of a network (config.RpcUrls, the
filter of the agent's logger; config.shown_rpc_url): its scheme and its
host. A handle's construction logs them alone; and of every record, whatever
logs it, each URL config.parse_networks was given, by the variable
<NETWORK>_RPC_URL or its argument, and the URL's path and query, as the text
of a failed request names them apart from its host, stand as its scheme and
host, in the record's text and in that of an exception logged with it. The
exceptions are those of requests and urllib3, made with no connection."""
import logging
import os

import pytest
import requests
from urllib3.exceptions import MaxRetryError, NewConnectionError

import config
from test_config_loader import FAMILIES
from test_pin_cache_of_handles import agent, network_of_handles

NETWORK = "polygon_amoy_pox20"
VARIABLE = "POLYGON_AMOY_POX20_RPC_URL"
KEY = "0123456789abcdefKEY"
URL = f"https://rpc.example.org:8545/v3/{KEY}?token=t0ken"
SHOWN = "https://rpc.example.org"


@pytest.fixture(autouse=True)
def urls(monkeypatch):
    """The filter with no URL yet: those a test adds leave it at its end."""
    monkeypatch.setattr(config.rpc_urls, "texts", {})
    monkeypatch.setattr(config.rpc_urls, "pattern", None)


def loaded(monkeypatch, url, by_argument=False):
    """The network NETWORK as the agent's start loads it with its RPC_URL set
    to `url`."""
    monkeypatch.setattr(os, "environ", {} if by_argument else {VARIABLE: url})
    words = [f"--{NETWORK}_rpc_url={url}"] if by_argument else []
    arguments = config.parse_command_line(config.parse_arguments(FAMILIES), ["-k", "none", "-n", NETWORK, *words])
    (network,) = config.parse_networks(arguments, FAMILIES)
    assert network.rpc_url == url
    return network


def failed_request(url):
    """What requests raises for a request to `url` that found no connection:
    its text names the host, the port, and the path and query apart."""
    target = "/" + url.split("://", 1)[1].partition("/")[2]
    reason = NewConnectionError(None, "Failed to establish a new connection: [Errno 111] Connection refused")
    return requests.ConnectionError(MaxRetryError("HTTPSConnectionPool(host='rpc.example.org', port=8545)", target,
                                                  reason))


@pytest.mark.parametrize("url, shown", [
    (URL, SHOWN), ("http://192.0.2.1:8545", "http://192.0.2.1"), ("https://user:word@RPC.example.org/x", SHOWN),
    ("wss://rpc.example.org/ws", "wss://rpc.example.org"), ("rpc.example.org/x", "(not a URL)"), ("", "(not a URL)"),
    ("http://[x/", "(not a URL)")])
def test_a_url_is_shown_as_its_scheme_and_its_host(url, shown):
    assert config.shown_rpc_url(url) == shown


@pytest.mark.parametrize("by_argument", [False, True], ids=["the variable", "the argument"])
def test_a_record_that_names_the_url_or_its_path_holds_its_scheme_and_host(monkeypatch, caplog, by_argument):
    caplog.set_level(logging.INFO)
    loaded(monkeypatch, URL, by_argument)
    caplog.clear()
    error = failed_request(URL)
    assert KEY in str(error)
    config.logger.warning(f"The head was not read ({error})")
    config.logger.info("asked of %s: %s", URL, requests.HTTPError(f"401 Client Error: Unauthorized for url: {URL}"))
    config.logger.error(f"answered {{'path': '/v3/{KEY}', 'query': 'token=t0ken'}}")
    config.logger.info("an order's file /ipfs/x, 5 of %d", 7)
    assert caplog.messages == [
        f"The head was not read (HTTPSConnectionPool(host='rpc.example.org', port=8545): Max retries exceeded with url: "
        f"{SHOWN} (Caused by NewConnectionError('None: Failed to establish a new connection: [Errno 111] Connection "
        f"refused')))",
        f"asked of {SHOWN}: 401 Client Error: Unauthorized for url: {SHOWN}",
        f"answered {{'path': '{SHOWN}', 'query': '{SHOWN}'}}", "an order's file /ipfs/x, 5 of 7"]
    assert KEY not in caplog.text and "t0ken" not in caplog.text


def test_a_users_url_is_taken_out_as_it_is_set_and_as_the_client_names_it(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    url = "https://user:word@rpc.example.org/v3/a key"
    loaded(monkeypatch, url)
    caplog.clear()
    for named in (url, "https://rpc.example.org/v3/a%20key", "rpc.example.org/v3/a%20key", "/v3/a%20key", "/v3/a key"):
        config.logger.info(f"asked {named}")
    assert caplog.messages == [f"asked {SHOWN}"] * 5


def test_an_exceptions_traceback_holds_the_scheme_and_host(monkeypatch, caplog):
    loaded(monkeypatch, URL)
    try:
        raise failed_request(URL)
    except requests.ConnectionError as error:
        config.logger.exception(f"An unexpected error occurred: {error}")
    record = caplog.records[-1]
    text = config.formatter.format(record)
    assert "Traceback" in text and SHOWN in text and KEY not in text and "t0ken" not in text


def test_a_record_whose_arguments_do_not_fit_its_text_is_left_to_the_handler(monkeypatch):
    loaded(monkeypatch, URL)
    record = logging.LogRecord("n", logging.INFO, "p", 1, "%d of %d", ("one",), None)
    assert config.rpc_urls.filter(record) is True and record.args == ("one",)


def test_a_url_with_no_path_and_no_query_changes_no_other_text(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    loaded(monkeypatch, "http://192.0.2.1:8545/")
    caplog.clear()
    config.logger.info("asked http://192.0.2.1:8545/ and http://192.0.2.1:8545, a/b/c, https://ipfs.example.org/x?y")
    assert caplog.messages == ["asked http://192.0.2.1 and http://192.0.2.1, a/b/c, https://ipfs.example.org/x?y"]


def test_a_handles_construction_logs_the_scheme_and_host_of_its_rpc_url(agent, monkeypatch, tmp_path, caplog):
    """The filter holds no URL here: the line itself names the scheme and
    host alone."""
    caplog.set_level(logging.INFO)
    agent.EtnyPoXNode(network_of_handles(agent, monkeypatch, tmp_path, rpc_url=URL), replication_only=True)
    assert [message for message in caplog.messages if "RPC URL" in message] == [f"[bloxberg_testnet] RPC URL: {SHOWN}"]
    assert KEY not in caplog.text
