"""The addresses the node asks a member at: a member's published multiaddr
taken by its strict form alone (cas_resolver.parse_multiaddr: an IPv4
literal of four decimal parts, or a DNS name of letters, digits, - and . in
labels of 1 to 63 characters, 253 in all; a port of 1 to 65535), its name
resolved and each of its addresses held outside the blocks of
cas_resolver.NOT_PUBLIC unless the agent's setting MEMBERS_PRIVATE_ADDRESSES
admits them (endpoint_addresses), a name of such an address beside others
refused whole, and the request made to the address held, the URL naming
it: the record request (record_request.Members) and the read of a CAS's
identity (resolve_cas, recheck_cas). No name is resolved here: each test's
resolver answers its names."""
import logging
import os
import socket
import subprocess
import sys
import urllib.parse
from pathlib import Path

import pytest

import cas_resolver
import record_request
from test_cas_resolver_recheck import ADDRESS, CERT, MRENCLAVE, SELECTION
from test_json_bound import IDENTITY, IDENTITY_MOST, SECONDS, Registry, Served, padded, serving

NODE = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("test-member-addresses")


def resolver(names):
    """socket.getaddrinfo as the test's DNS answers it: the IPv4 addresses
    names[name] in their order, socket.gaierror for a name it does not
    hold; each name asked is recorded in its `asked`."""
    asked = []

    def resolve(host, port, family=0, kind=0, *rest):
        asked.append((host, family, kind))
        if host not in names:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)) for address in names[host]]
    resolve.asked = asked
    return resolve


# ---------------------------------------------------------------- the form

@pytest.mark.parametrize("multiaddr", [
    "/ip4/10.0.0.5:8080?x=/tcp/19765", "/ip4/10.0.0.5:8080#/tcp/19765", "/dns4/m.example#x/tcp/19765",
    "/dns4/member@m.example/tcp/19765", "/dns4/user@198.51.100.7/tcp/19765", "/dns4/a b.example/tcp/19765",
    "/dns4/m.example\n2026-12-24 10:00:00,000 [INFO]/tcp/19765", "/dns4/m.example\r/tcp/19765", "/ip4//tcp/19765",
    "/dns4//tcp/19765", "/dns4/" + "a" * 64 + ".example/tcp/19765", "/dns4/" + ".".join(["a" * 63] * 4) + "/tcp/19765",
    "/dns4/a..example/tcp/19765", "/dns4/m.example./tcp/19765", "/dns4/m_1.example/tcp/19765",
    "/dns4/m\u00e9.example/tcp/19765", "/ip4/198.51.100.256/tcp/19765", "/ip4/198.051.100.7/tcp/19765",
    "/ip4/198.51.100/tcp/19765", "/ip4/198.51.100.7.1/tcp/19765", "/ip4/198.51.100.\u0667/tcp/19765",
    "/ip4/198.51.100.7/tcp/0", "/ip4/198.51.100.7/tcp/65536", "/ip4/198.51.100.7/tcp/019765",
    "/ip4/198.51.100.7/tcp/+19765", "/ip4/198.51.100.7/tcp/19765 ", "/ip4/198.51.100.7/udp/19765",
    "/ip4/198.51.100.7/tcp/19765/", "/ip4/198.51.100.7/tcp/19765/p2p/x", "ip4/198.51.100.7/tcp/19765",
    "/ip6/::1/tcp/19765", "/dns6/m.example/tcp/19765", "/dns/m.example/tcp/19765",
    "/onion3/" + "a" * 56 + "/tcp/19765", "", 19765, None,
], ids=lambda value: repr(value)[:40])
def test_a_host_or_port_outside_the_strict_form_is_an_endpoint_the_node_does_not_have(multiaddr):
    assert cas_resolver.parse_multiaddr(multiaddr) is None
    assert cas_resolver.order_endpoints([multiaddr]) == []
    assert record_request.record_endpoints([multiaddr]) == []


@pytest.mark.parametrize("multiaddr, endpoint", [
    ("/ip4/198.51.100.7/tcp/19765", ("ip4", "198.51.100.7", 19765)),
    ("/ip4/0.0.0.0/tcp/1", ("ip4", "0.0.0.0", 1)),
    ("/ip4/255.255.255.255/tcp/65535", ("ip4", "255.255.255.255", 65535)),
    ("/dns4/m-2.Example.ORG/tcp/19766", ("dns4", "m-2.Example.ORG", 19766)),
    ("/dns4/" + "a" * 63 + ".example/tcp/19765", ("dns4", "a" * 63 + ".example", 19765)),
    ("/dns4/" + ".".join(["a" * 63] * 3 + ["a" * 61]) + "/tcp/19765",
     ("dns4", ".".join(["a" * 63] * 3 + ["a" * 61]), 19765)),
], ids=lambda value: repr(value)[:40])
def test_a_host_and_port_of_the_strict_form_are_taken(multiaddr, endpoint):
    assert cas_resolver.parse_multiaddr(multiaddr) == endpoint
    assert len(endpoint[1]) <= cas_resolver.DNS_NAME_MAX


def test_the_endpoints_keep_their_published_order_and_pair_each_with_its_rest_port():
    published = ["/dns4/m.example/tcp/19766", "/ip4/10.0.0.5:1/tcp/19765", "/ip4/198.51.100.7/tcp/18765",
                 "/ip4/198.51.100.8/tcp/1000"]
    assert record_request.record_endpoints(published) == [("m.example", 9082), ("198.51.100.7", 8081)]


# ------------------------------------------------------------- the address

NOT_PUBLIC = [("0.0.0.0", "0.0.0.0/8"), ("0.1.2.3", "0.0.0.0/8"), ("10.0.0.5", "10.0.0.0/8"),
              ("10.255.255.254", "10.0.0.0/8"), ("100.64.0.1", "100.64.0.0/10"),
              ("100.127.255.254", "100.64.0.0/10"), ("127.0.0.1", "127.0.0.0/8"), ("127.53.0.1", "127.0.0.0/8"),
              ("169.254.169.254", "169.254.0.0/16"), ("172.16.0.1", "172.16.0.0/12"),
              ("172.31.255.254", "172.16.0.0/12"), ("192.168.1.1", "192.168.0.0/16"), ("224.0.0.1", "224.0.0.0/4"),
              ("239.255.255.250", "224.0.0.0/4"), ("255.255.255.255", "255.255.255.255/32")]


@pytest.mark.parametrize("address, block", NOT_PUBLIC)
def test_an_address_of_each_block_that_is_not_public_is_refused_and_the_setting_admits_it(address, block):
    resolve = resolver({"m.example": [address]})
    for host in (address, "m.example"):
        assert cas_resolver.endpoint_addresses(host, False, resolve) == (
            [], f"{host} is at {address}, in {block}, which is not public")
        assert cas_resolver.endpoint_addresses(host, True, resolve) == ([address], None)
    # An IPv4 literal is not resolved.
    assert [host for host, _, _ in resolve.asked] == ["m.example", "m.example"]
    assert all((family, kind) == (socket.AF_INET, socket.SOCK_STREAM) for _, family, kind in resolve.asked)


@pytest.mark.parametrize("address", ["198.51.100.7", "172.15.255.255", "172.32.0.1", "100.63.255.255",
                                     "100.128.0.1", "192.167.255.255", "192.169.0.1", "169.253.255.255",
                                     "223.255.255.255", "1.0.0.0", "8.8.8.8"])
def test_a_public_address_is_taken(address):
    assert cas_resolver.endpoint_addresses(address, False, resolver({})) == ([address], None)
    assert cas_resolver.endpoint_addresses("m.example", False, resolver({"m.example": [address]})) == ([address], None)


def test_a_name_of_a_public_and_a_private_address_is_refused_whole():
    resolve = resolver({"m.example": ["198.51.100.7", "10.0.0.5"], "n.example": ["198.51.100.8", "198.51.100.9",
                                                                                 "198.51.100.8"]})
    assert cas_resolver.endpoint_addresses("m.example", False, resolve) == (
        [], "m.example is at 10.0.0.5, in 10.0.0.0/8, which is not public")
    assert cas_resolver.endpoint_addresses("m.example", True, resolve) == (["198.51.100.7", "10.0.0.5"], None)
    assert cas_resolver.endpoint_addresses("n.example", False, resolve) == (["198.51.100.8", "198.51.100.9"], None)


def test_a_name_that_resolves_to_no_address_is_refused():
    addresses, why = cas_resolver.endpoint_addresses("gone.example", True, resolver({}))
    assert addresses == [] and why.startswith("gone.example does not resolve (")
    assert cas_resolver.endpoint_addresses("none.example", True, resolver({"none.example": []})) == (
        [], "none.example resolves to no IPv4 address")


# ------------------------------------------------------------ the requests

@pytest.mark.parametrize("endpoint, url", [
    (("m.example", 9082), "http://198.51.100.20:9082/validator/record"),
    (("198.51.100.7", 9081), "http://198.51.100.7:9081/validator/record"),
])
def test_the_url_of_a_taken_endpoint_is_its_address_its_port_and_the_route_and_nothing_else(endpoint, url):
    members = record_request.Members(None, None, resolve=resolver({"m.example": ["198.51.100.20"]}))
    assert members.urls(endpoint) == [url]
    parts = urllib.parse.urlsplit(url)
    assert (parts.scheme, parts.hostname, parts.port, parts.path) == ("http", url[7:].split(":")[0], endpoint[1],
                                                                      record_request.RECORD_PATH)
    assert (parts.username, parts.password, parts.query, parts.fragment) == (None, None, "", "")


def test_an_endpoint_at_an_address_that_is_not_public_gives_no_url_unless_the_setting_admits_it():
    resolve = resolver({"m.example": ["198.51.100.7", "127.0.0.1"]})
    with pytest.raises(record_request.NoAnswer, match="m.example is at 127.0.0.1, in 127.0.0.0/8, which is not public"):
        record_request.Members(None, None, resolve=resolve).urls(("m.example", 9081))
    assert record_request.Members(None, None, True, resolve).urls(("m.example", 9081)) == [
        "http://198.51.100.7:9081/validator/record", "http://127.0.0.1:9081/validator/record"]


def test_the_cas_resolver_reads_no_identity_at_an_address_that_is_not_public(monkeypatch):
    monkeypatch.setattr(cas_resolver, "CAS_IDENTITY_MAX_BYTES", IDENTITY_MOST)
    published = ["/ip4/10.0.0.4/tcp/19765", "/dns4/inner.example/tcp/19765", "/dns4/cas.example/tcp/19765"]
    resolve = resolver({"inner.example": ["198.51.100.3", "192.168.0.3"], "cas.example": ["198.51.100.4"]})
    answers = {"10.0.0.4": Served(padded(IDENTITY, IDENTITY_MOST)), "198.51.100.4": Served(padded(IDENTITY, IDENTITY_MOST))}
    opened = serving(monkeypatch, answers)
    selection = cas_resolver.resolve_cas(Registry(published), "0xregistry", LOG, probe_timeout=SECONDS, start_at=0,
                                         resolve=resolve)
    assert opened == [("http://198.51.100.4:9081/validator/identity", SECONDS)]
    assert (selection["host"], selection["port"], selection["scone_cas_addr"]) == ("cas.example", 19765,
                                                                                  "cas.example:19765")
    # The setting admits the private address: it is read first.
    opened.clear()
    answers["10.0.0.4"].given = 0
    selection = cas_resolver.resolve_cas(Registry(published), "0xregistry", LOG, probe_timeout=SECONDS, start_at=0,
                                         admit_private=True, resolve=resolve)
    assert opened == [("http://10.0.0.4:9081/validator/identity", SECONDS)] and selection["host"] == "10.0.0.4"


def test_a_kept_cas_is_read_again_at_the_address_its_name_resolves_to_and_dropped_at_one_not_public(monkeypatch):
    seen = []

    def fetch(host, timeout, rest_port):
        seen.append((host, timeout, rest_port))
        return IDENTITY
    monkeypatch.setattr(cas_resolver, "_fetch_identity", fetch)
    kept = dict(SELECTION, mrenclave=MRENCLAVE, cert_hash=CERT)
    assert kept["host"] == "cas.example" and kept["address"] == ADDRESS
    assert cas_resolver.recheck_cas(kept, 7, LOG, resolve=resolver({"cas.example": ["198.51.100.50"]})) is True
    assert seen == [("198.51.100.50", 7, cas_resolver.rest_port_for(19775))]
    seen.clear()
    assert cas_resolver.recheck_cas(kept, 7, LOG, resolve=resolver({"cas.example": ["127.0.0.1"]})) is False
    assert seen == []
    assert cas_resolver.recheck_cas(kept, 7, LOG, True, resolver({"cas.example": ["127.0.0.1"]})) is True
    assert seen == [("127.0.0.1", 7, cas_resolver.rest_port_for(19775))]


# ------------------------------------------------------------- the setting

def setting(environment):
    """config.members_private_addresses in a process started in node/ with
    `environment` over this one's, without the variable otherwise."""
    env = {k: v for k, v in os.environ.items() if k != "MEMBERS_PRIVATE_ADDRESSES"}
    env.update(environment)
    program = ("import sys, types; sys.modules['dependency_manager'] = types.SimpleNamespace("
               "check_dependencies=lambda: None); import config; print(config.members_private_addresses)")
    done = subprocess.run([sys.executable, "-c", program], cwd=NODE, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_the_setting_is_off_unless_set():
    assert setting({}) == "False"
    assert setting({"MEMBERS_PRIVATE_ADDRESSES": "True"}) == "True"
    assert setting({"MEMBERS_PRIVATE_ADDRESSES": "False"}) == "False"
