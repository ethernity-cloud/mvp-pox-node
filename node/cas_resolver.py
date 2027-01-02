#!/usr/bin/env python3
"""CAS resolution from the ValidatorRegistry.

A node whose network names a ValidatorRegistry
(config.validator_registry_addresses) discovers its CAS from chain before a
task runs:

  1. enumerate the ACTIVE validators in the ValidatorRegistry, starting the
     sweep at a rotating offset so the set shares the provisioning load;
  2. gather each validator's endpoints: its ENS names are read and not
     dialled (no ENS multiaddr record is defined), then its literal
     multiaddrs, each taken only in the strict form parse_multiaddr reads
     (/ip4/<IPv4 literal>/tcp/<port> or /dns4/<DNS name>/tcp/<port>), in
     their published order; any other is an endpoint the node does not
     have;
  3. hold each endpoint to the addresses it is asked at
     (endpoint_addresses): a name resolved, and every address outside the
     blocks of NOT_PUBLIC unless the agent's setting
     MEMBERS_PRIVATE_ADDRESSES admits them;
  4. ATTEST whichever endpoint answers BEFORE any task launches: fetch
     /validator/identity from the CAS REST port at an address held and
     check the served quote against the CHAIN -- the report_data must bind
     the validator address, the quote MRENCLAVE must equal the validator's
     registered measurement, and the served certificate hash must equal the
     registered certHash;
  5. collapse the winning multiaddr to host[:port] for SCONE_CAS_ADDR.

The record request of record_request.py asks the members at the
addresses of their endpoints the same way.

A registry entry pointing at a wrong host FAILS attestation and is skipped --
it can slow resolution down, never redirect it. The quote's ECDSA/PCK chain
is NOT verified here (the enclave attests the CAS itself); what the node
establishes is that the answering endpoint speaks for the on-chain validator
identity it claims.

Multiaddrs advertise the ENCLAVE port. The REST/identity port follows the
PAIRING CONVENTION `rest = 9081 + (enclave - 19765)`, the enclave port's offset
from the in-container pair 18765/8081: co-hosted CAS instances stack as
19765/9081, 19766/9082, 19767/9083, ... and a host running one CAS publishes
18765/8081 as they are, so one advert names both listeners. An offset that
leaves the port range pairs with no REST port. The CAS and the trustedzone
apply the same mapping.

Both ranges are chosen to be forwardable as a block (9081-9091 and
19765-19775): a published port outside what the CAS host's router forwards
resolves to an endpoint no node can dial.
"""

import ipaddress
import random
import re
import socket

import json_bound
from utils import shown, utf8_text

# DCAP quote layout (fixed offsets, version 3 ECDSA quote):
#   [0:48]    quote header
#   [48:432]  report body: ATTRIBUTES at +48 (16B), MRENCLAVE at +64 (32B),
#             report_data at +320 (64B)
_BODY = 48
_MRENCLAVE = (_BODY + 64, _BODY + 96)
_REPORT_DATA = (_BODY + 320, _BODY + 384)

CAS_REST_PORT = 9081
CAS_ENCLAVE_PORT = 19765

VALIDATOR_REGISTRY_ABI = [
    {"name": "validatorCount", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"type": "uint256"}]},
    {"name": "validatorSet", "type": "function", "stateMutability": "view",
     "inputs": [{"type": "uint256"}], "outputs": [{"type": "address"}]},
    {"name": "isValidator", "type": "function", "stateMutability": "view",
     "inputs": [{"type": "address"}], "outputs": [{"type": "bool"}]},
    # The registry's Validator struct: the measurement is `bytes` at its
    # platform width (32 for SGX MRENCLAVE, 48 for SEV-SNP), not bytes32.
    {"name": "validators", "type": "function", "stateMutability": "view",
     "inputs": [{"type": "address"}],
     "outputs": [{"name": "measurement", "type": "bytes"},
                 {"name": "certHash", "type": "bytes32"},
                 {"name": "active", "type": "bool"},
                 {"name": "admittedBlock", "type": "uint64"},
                 {"name": "lastVoteBlock", "type": "uint64"},
                 {"name": "teeType", "type": "uint16"},
                 {"name": "operator", "type": "address"}]},
    # Endpoints live in CasKeyStore, whose address the registry publishes; the
    # store is read directly.
    {"name": "keyStore", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"type": "address"}]},
    # The registry's set epoch, which a member's signature of a record's
    # admission binds (pox-smart-contract-litvm spec/approvals.json
    # typedDigest setEpoch, uint64; spec/record-request.json).
    {"name": "setEpoch", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"type": "uint64"}]},
]

# The endpoint directory, read straight from the store. Each string[] is read
# as bytes[], whose encoding is the same: its entries are taken as text one by
# one (published_texts, utils.utf8_text).
CAS_KEY_STORE_ABI = [
    {"name": "multiaddrsOf", "type": "function", "stateMutability": "view",
     "inputs": [{"type": "address"}], "outputs": [{"type": "bytes[]"}]},
    {"name": "ensNamesOf", "type": "function", "stateMutability": "view",
     "inputs": [{"type": "address"}], "outputs": [{"type": "bytes[]"}]},
]

# ValidatorIpfsEndpoints: where each validator's IPFS node is reached, as
# multiaddrs carrying the peer id (`/ip4/.../tcp/4001/p2p/<id>`), its string[]
# read as bytes[] as the store's.
IPFS_ENDPOINTS_ABI = [
    {"name": "ipfsMultiaddrsOf", "type": "function", "stateMutability": "view",
     "inputs": [{"type": "address"}], "outputs": [{"type": "bytes[]"}]},
]
# A validator's published IPFS multiaddr as validator_ipfs_multiaddrs takes
# it, as it is published (pox-smart-contract-litvm spec/verdict-word.json
# memberRecords.sessionFiles.rule): 1 to 256 characters of printable ASCII
# (0x21 to 0x7e), the first a slash (IPFS_MULTIADDR_TEXT), ending in
# /p2p/<peer id> after a transport: a text before its last /p2p/, and a peer
# id after it of one character or more and no slash (IPFS_MULTIADDR_PEER);
# and of one validator's entry at most the first IPFS_MULTIADDRS_TAKEN of that
# form, in the order published.
IPFS_MULTIADDR_TEXT = re.compile(r'/[!-~]{0,255}')
IPFS_MULTIADDR_PEER = re.compile(r'.+/p2p/[^/]+')
IPFS_MULTIADDRS_TAKEN = 8
# The (validator, text as entry_shown shows it) of each published IPFS
# multiaddr passed over and said in the process.
_passed_over_said = set()


def published_texts(entries):
    """The texts of the published `entries` (bytes) in their order, None in
    the place of one that is no UTF-8 text."""
    return [utf8_text(entry) for entry in entries]


def entry_shown(entry):
    """utils.shown of the published `entry` (bytes), each byte of it that is
    no UTF-8 as its escape."""
    return shown(bytes(entry).decode('utf-8', 'backslashreplace'))


def validator_ipfs_multiaddrs(w3, registry_address, endpoints_address, logger):
    """The IPFS multiaddrs of every ACTIVE validator, in registry order, each
    held as it is published, nothing taken off its ends: one that is no UTF-8
    text or outside IPFS_MULTIADDR_TEXT, or that does not end in
    /p2p/<peer id> after a transport (IPFS_MULTIADDR_PEER), is passed over,
    said with its text as entry_shown shows it, once in the process for each
    validator and text; of each validator the first IPFS_MULTIADDRS_TAKEN
    of the form are taken, in the order published, and nothing after them is
    looked at. Several validators sharing one Kubo publish the same
    multiaddr; the list keeps one copy. Raises on a chain read that fails
    after retries, so the caller keeps its previous peer set."""
    reg = w3.eth.contract(address=w3.to_checksum_address(registry_address),
                          abi=VALIDATOR_REGISTRY_ABI)
    endpoints = w3.eth.contract(address=w3.to_checksum_address(endpoints_address),
                                abi=IPFS_ENDPOINTS_ABI)
    total = _chain(lambda: reg.caller().validatorCount())
    out = []
    for i in range(total):
        v = _chain(lambda: reg.caller().validatorSet(i))
        if not _chain(lambda: reg.caller().isValidator(v)):
            continue
        taken = 0
        for entry in _chain(lambda: endpoints.caller().ipfsMultiaddrsOf(v)):
            if taken == IPFS_MULTIADDRS_TAKEN:
                break
            ma, why = utf8_text(entry), None
            if ma is None or not IPFS_MULTIADDR_TEXT.fullmatch(ma):
                why = "is no multiaddr of at most 256 printable characters"
            elif not IPFS_MULTIADDR_PEER.fullmatch(ma):
                why = "does not end in /p2p/<peer id> after a transport"
            if why is not None:
                text = entry_shown(entry)
                if (v, text) not in _passed_over_said:
                    _passed_over_said.add((v, text))
                    logger.warning(f"IPFS peers: validator {v} publishes {text}, which {why}; skipped")
                continue
            taken += 1
            if ma not in out:
                out.append(ma)
    return out


# A published endpoint's host and port as parse_multiaddr takes them: an
# IPv4 literal of four decimal parts of 0 to 255, none with a leading zero;
# a DNS name of labels of 1 to 63 letters, digits and hyphens joined by
# dots, at most DNS_NAME_MAX characters in all; a port of 1 to PORT_MAX with
# no leading zero.
IPV4_TEXT = re.compile(r'(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])'
                       r'(?:\.(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}')
DNS_LABEL = re.compile(r'[A-Za-z0-9-]{1,63}')
DNS_NAME_MAX = 253
PORT_TEXT = re.compile(r'[1-9][0-9]{0,4}')
PORT_MAX = 65535
# The IPv4 blocks an endpoint is not asked at unless the agent's setting
# MEMBERS_PRIVATE_ADDRESSES admits them (endpoint_addresses): unspecified
# (0/8), private (10/8, 172.16/12, 192.168/16), carrier-grade NAT
# (100.64/10), loopback (127/8), link-local (169.254/16), multicast (224/4)
# and broadcast.
NOT_PUBLIC = tuple(ipaddress.IPv4Network(block) for block in (
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16', '172.16.0.0/12', '192.168.0.0/16',
    '224.0.0.0/4', '255.255.255.255/32'))


def parse_multiaddr(ma):
    """(kind, host, port) of the published multiaddr `ma` where it is
    /ip4/<host>/tcp/<port> (kind 'ip4', the host an IPV4_TEXT literal) or
    /dns4/<host>/tcp/<port> (kind 'dns4', the host a name of DNS_LABEL
    labels, at most DNS_NAME_MAX characters), the port PORT_TEXT of 1 to
    PORT_MAX; None for any other value: an endpoint the node does not
    have."""
    parts = ma.split('/') if isinstance(ma, str) else []
    if len(parts) != 5 or parts[0] != '' or parts[3] != 'tcp':
        return None
    kind, host, port = parts[1], parts[2], parts[4]
    if kind == 'ip4':
        taken = IPV4_TEXT.fullmatch(host) is not None
    elif kind == 'dns4':
        taken = len(host) <= DNS_NAME_MAX and all(DNS_LABEL.fullmatch(label) for label in host.split('.'))
    else:
        return None
    if not taken or PORT_TEXT.fullmatch(port) is None or int(port) > PORT_MAX:
        return None
    return kind, host, int(port)


def order_endpoints(multiaddrs):
    """The endpoints (kind, host, port) of `multiaddrs` (published_texts) that
    parse_multiaddr takes, in their published order."""
    return [p for p in (parse_multiaddr(m) for m in multiaddrs) if p]


def endpoint_addresses(host, admit_private=False, resolve=socket.getaddrinfo):
    """(addresses, None) an endpoint's `host` (as parse_multiaddr takes it)
    is asked at, each request connecting to the address itself: an IPv4
    literal itself; a name the IPv4 addresses `resolve` (socket.getaddrinfo)
    gives for it, in their order, each once. ([], why) for a name that does
    not resolve or resolves to no address, and, unless `admit_private`, for
    a host of an address in a block of NOT_PUBLIC: a name that resolves to
    one beside others is refused whole."""
    if IPV4_TEXT.fullmatch(host):
        found = [host]
    else:
        try:
            answers = resolve(host, None, socket.AF_INET, socket.SOCK_STREAM)
        except (OSError, UnicodeError) as e:
            return [], f"{host} does not resolve ({e})"
        found = list(dict.fromkeys(str(answer[4][0]) for answer in answers))
        if not found:
            return [], f"{host} resolves to no IPv4 address"
    if not admit_private:
        for address in found:
            block = next((b for b in NOT_PUBLIC if ipaddress.IPv4Address(address) in b), None)
            if block is not None:
                return [], f"{host} is at {address}, in {block}, which is not public"
    return found, None


def rest_port_for(enclave_port):
    """The REST port paired with a published enclave port (see module
    docstring), or None when the offset leaves the port range."""
    rest = CAS_REST_PORT + (enclave_port - CAS_ENCLAVE_PORT)
    return rest if 1 <= rest <= 65535 else None


# The most bytes of a CAS's answer to /validator/identity the resolver reads:
# 65,536, a chosen value, about six times an identity document (one flat
# object of six to ten fields, the largest the hex of a DCAP quote, about
# 10 KB).
CAS_IDENTITY_MAX_BYTES = 65536


def _fetch_identity(host, timeout, rest_port=CAS_REST_PORT):
    """The identity document the CAS at `host` serves on its REST port, read
    within `timeout` seconds and CAS_IDENTITY_MAX_BYTES
    (json_bound.load_answer), an integer literal of more than
    json_bound.WHOLE_DIGITS_MAX digits and a number with a fraction or an
    exponent read as null and not converted: ValueError for an answer longer
    than that or no JSON the reader takes, TimeoutError for one not read by
    then."""
    url = f'http://{host}:{rest_port}/validator/identity'
    return json_bound.load_answer(url, CAS_IDENTITY_MAX_BYTES, timeout, parse_int=json_bound.whole_number,
                                  parse_float=json_bound.no_number)


def _chain(call, attempts=3, delay=2):
    """Retry a chain read with a growing delay: the public RPC returns
    transient 503s."""
    import time
    last = None
    for i in range(attempts):
        try:
            return call()
        except Exception as e:
            last = e
            if i + 1 < attempts:
                time.sleep(delay * (i + 1))
    raise last


def _attest(identity, expected_address, expected_mrenclave, expected_cert):
    """The chain binding: served quote vs registered validator record.

    Returns None when everything matches, else the failure reason.
    """
    addr = str(identity.get('address', '')).lower()
    if addr != expected_address.lower():
        return f"endpoint speaks for {addr}, registry says {expected_address}"
    try:
        quote = bytes.fromhex(identity.get('quote', ''))
    except ValueError:
        return "quote is not hex"
    if len(quote) < _REPORT_DATA[1]:
        return f"quote too short ({len(quote)} bytes)"
    bound = '0x' + quote[_REPORT_DATA[0]:_REPORT_DATA[0] + 20].hex()
    if bound.lower() != expected_address.lower():
        return f"quote report_data binds {bound}, not {expected_address}"
    mr = quote[_MRENCLAVE[0]:_MRENCLAVE[1]].hex()
    if mr.lower() != expected_mrenclave.lower():
        return f"quote MRENCLAVE {mr} != registered {expected_mrenclave}"
    served_cert = str(identity.get('cert_hash', '')).lower()
    if expected_cert.lower() not in ('', '00' * 32) and \
            served_cert != expected_cert.lower():
        return f"served cert_hash {served_cert} != registered {expected_cert}"
    return None


def recheck_cas(selection, probe_timeout, logger, admit_private=False, resolve=socket.getaddrinfo):
    """Whether the CAS `selection` (a resolve_cas result) still answers and
    attests as the validator it was selected for: its host held to the
    addresses it is asked at again (endpoint_addresses, `admit_private` and
    `resolve` as there), its identity fetched again at the first of them and
    checked against the measurement and certificate hash recorded at
    selection. False, with the reason logged, when no address is held, it
    does not answer or the check fails."""
    rp = rest_port_for(selection['port'])
    addresses, why = endpoint_addresses(selection['host'], admit_private, resolve)
    if why is not None:
        logger.info(f"CAS resolver: {why}; resolving again")
        return False
    try:
        identity = _fetch_identity(addresses[0], probe_timeout, rp)
    except Exception as e:
        logger.info(f"CAS resolver: {selection['host']} at {addresses[0]}:{rp} did not answer ({shown(str(e))}); "
                    f"resolving again")
        return False
    reason = _attest(identity, selection['address'], selection['mrenclave'], selection['cert_hash'])
    if reason is not None:
        logger.warning(f"CAS resolver: {selection['host']} FAILED attestation: {shown(reason)}; resolving again")
        return False
    return True


def resolve_cas(w3, registry_address, logger, probe_timeout=10, start_at=None, admit_private=False,
                resolve=socket.getaddrinfo):
    """Pick a CAS for task provisioning. Returns
    {'address', 'host', 'port', 'scone_cas_addr', 'mrenclave', 'cert_hash',
    'index'} for the first endpoint that answers AND attests at an address
    it is asked at (endpoint_addresses, `admit_private` the agent's setting
    MEMBERS_PRIVATE_ADDRESSES, `resolve` socket.getaddrinfo), each address
    in turn, `index` its validator's place in the registry (validatorSet),
    or None.

    The sweep starts at a random offset, so the validator set shares the
    provisioning load, and continues in registry order, so a validator that
    does not answer falls through to the next.

    `start_at` fixes the offset (tests, and pinning a node to one CAS);
    None picks one per call."""
    reg = w3.eth.contract(address=w3.to_checksum_address(registry_address),
                          abi=VALIDATOR_REGISTRY_ABI)
    try:
        total = _chain(lambda: reg.caller().validatorCount())
    except Exception as e:
        logger.warning(f"CAS resolver: validatorCount failed: {e}")
        return None

    # The store address is the same for every validator, so it is read once
    # for the whole sweep; without it there are no endpoints to dial.
    try:
        store = w3.eth.contract(
            address=w3.to_checksum_address(_chain(lambda: reg.caller().keyStore())),
            abi=CAS_KEY_STORE_ABI)
    except Exception as e:
        logger.warning(f"CAS resolver: keyStore() failed: {e}")
        return None

    if total == 0:
        logger.warning("CAS resolver: the registry has no validators")
        return None
    offset = random.randrange(total) if start_at is None else start_at % total

    for step in range(total):
        i = (offset + step) % total
        try:
            v = _chain(lambda: reg.caller().validatorSet(i))
            if not _chain(lambda: reg.caller().isValidator(v)):
                continue
            rec = _chain(lambda: reg.caller().validators(v))
            mrenclave, cert_hash = rec[0].hex(), rec[1].hex()
            # ENS names first. Resolution needs an ENS registry on the chain;
            # bloxberg has none, so the names are recorded but cannot be
            # dialed.
            for entry in _chain(lambda: store.caller().ensNamesOf(v)):
                try:
                    w3.ens.address(bytes(entry).decode('utf-8'))
                    logger.info(f"CAS resolver: ENS {entry_shown(entry)} resolvable but ENS "
                                f"multiaddr records are not defined yet; skipping")
                except Exception:
                    logger.debug(f"CAS resolver: no ENS resolution for {entry_shown(entry)}")
            for _kind, host, port in order_endpoints(published_texts(
                    _chain(lambda: store.caller().multiaddrsOf(v)))):
                rp = rest_port_for(port)
                if rp is None:
                    logger.info(f"CAS resolver: {host}:{port} pairs with no "
                                f"REST port; trying next")
                    continue
                addresses, why = endpoint_addresses(host, admit_private, resolve)
                if why is not None:
                    logger.info(f"CAS resolver: {why}; trying next")
                    continue
                for address in addresses:
                    try:
                        identity = _fetch_identity(address, probe_timeout, rp)
                    except Exception as e:
                        logger.info(f"CAS resolver: {host} at {address}:{rp} did not "
                                    f"answer ({shown(str(e))}); trying next")
                        continue
                    reason = _attest(identity, v, mrenclave, cert_hash)
                    if reason is not None:
                        logger.warning(f"CAS resolver: {host} at {address} FAILED attestation: "
                                       f"{shown(reason)}; trying next")
                        continue
                    # The port is always carried: SCONE defaults SCONE_CAS_ADDR
                    # to port 18765 when none is given, and the endpoints are
                    # published on 19765 and up.
                    scone_addr = f'{host}:{port}'
                    logger.info(f"CAS resolver: selected {host} at {address} (validator {v}, "
                                f"MRENCLAVE {mrenclave[:16]}…)")
                    return {'address': v, 'host': host, 'port': port,
                            'scone_cas_addr': scone_addr,
                            'mrenclave': mrenclave, 'cert_hash': cert_hash, 'index': i}
        except Exception as e:
            logger.warning(f"CAS resolver: validator #{i}: {e}")
    logger.warning("CAS resolver: no registered CAS endpoint answered and "
                   "attested; falling back to the compose default")
    return None
