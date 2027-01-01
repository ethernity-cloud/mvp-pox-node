"""Payload intake for the bootnode (ipfs.ethernity.cloud).

A runner that runs no IPFS node delivers each task artefact here after it has
placed its DO request:

    POST /payload/<network>/<doRequestId>/<cid>   body = the raw bytes

The intake takes the URL's CID only as a CID in canonical text
(utils.canonical_cid), before the body is read and before any chain read or
log line of its own; it computes the CID of the body from its bytes, as
Kubo's add with the runners' parameters names them (utils.unixfs_cid), and
refuses a body whose CID is not the URL's before anything of it is added or
pinned. It accepts the bytes only when the DO request on chain names that
CID (in any of its four metadata strings, which the request's DORequestData
log in the block of its getDORequestStamp holds: pox_client.PoxClient.
request_strings; a network whose requests are not read takes no upload
without a signature). It then adds and pins them into
this host's Kubo, where validators and nodes fetch them over bitswap.
Nothing a runner sends reaches a validator directly.
A payload the request does not name yet is taken too when the upload carries
the request owner's signature (OWNER_SIGNATURE_HEADER: an EIP-191 signature
of owner_signature_message(network, doRequestId), the same for every payload
of the request): a session's runner lodges each input's bytes before it
commits the row that names them, so a runner that stops between the two
leaves no row without bytes. A request takes up to
OWNER_SIGNED_PAYLOADS_PER_REQUEST payloads, signed or not. The owner is
the request's task caller (pox-smart-contract-litvm spec/session-rows.json
suite2Inputs.reserved.windows.owner): on a request whose doTerms does not
hold the reserved flag its downer, whatever code that address holds, and
nothing is asked of it; on a request that holds the flag the holder its
downer names through holderOf(doRequestId), the downer a contract that
answers ERC-165 for IReservationResolver (the reservation broker that
posted it). A reserved request whose downer finds no holder for it, or
answers no resolver, lodges nothing.

The road of one upload (PayloadIntake.upload, which the handler calls):

1. The line and the headers. A read of the connection that waits longer
   than `read_seconds` (30) ends the request with no answer, and the line
   and the headers together end `header_seconds` (30) after the connection
   was taken: a timer shuts the connection down then. The timer is stopped
   once the headers are read, before do_POST begins.
2. The checks that need neither the chain nor a body, each answered before
   the body is read: the path (the network, the request id as 1 to 78 ASCII
   digits, a uint256's most, read with that bound before int(); another
   path 404), the URL's CID in canonical text (400), the Content-Length as 1
   to as many ASCII digits as `max_bytes` has (411 where none, 400 for
   another text) and at most `max_bytes` (100 MiB; 413), a network the
   intake serves (a network among the names the intake was made with
   whose handle has not registered yet, 503 `network <name> is not served
   yet; try again`; any other, 404 `unknown network <name>`), an upload
   the ledger holds (200, `already`, the body
   not read), a signature header that is not 65 bytes of hex, with or
   without 0x (403, as a signature that is not the owner's), and the count
   lodged for the request below OWNER_SIGNED_PAYLOADS_PER_REQUEST, with a
   signature or without (429).
3. The chain reads before the body, a stated few: with a signature the
   request's owner (_request_owner: the request, its terms (doTerms), and,
   on a request that holds the reserved flag, the code at its downer's
   address and its answer to ERC-165, and, where that is a resolver, its
   holderOf: four reads, five calls at most), without one the request's
   metadata strings alone (one read: the newest header, the request's stamp
   and the log of the block it names, three calls). On a network whose
   requests are not read (NetworkBackend.client None) an upload without a
   signature is answered 503 `the network's requests are not read; lodge
   with the request owner's signature` and nothing is read. Each read is
   tried every CHAIN_RETRY_SECONDS
   (5) while it raises, a doTerms that answers the terms not recorded as
   one that raised, for at most `chain_wait_seconds` (60) from the
   request's first chain read. A read holds one permit of
   `max_chain_reads` (32) for itself alone, given back before any wait.
   The permits are handed over in the order of the wait: a permit given
   back goes to the request that has waited longest, and a request that
   asks while others wait joins the end of the line. A read thus waits at
   most for the requests ahead of it over the permits, times one read's
   time. A permit is waited for at most what is left of the chain wait,
   and no read of the request's own is begun once the chain wait has
   passed: where that read made no try, 503 `the intake reads the chain
   for as many requests as it holds; try again`. Where its last try
   raised, the intake makes one more read, the PoX's count of DO requests
   (_getDORequestsCount), under a permit waited for at most
   CHAIN_RETRY_SECONDS and tried once (_not_on_chain): where the count
   answers and the request's id is at or above it, 404 `DO request <id>
   not found on chain`; where it answers and the id is below it, where it
   raises and where no permit comes, 503 `the chain did not answer; try
   again`; the log line says which. The runners end a delivery at a 404
   and deliver it again after a 503. A request makes that read once at
   most, so it adds one permit wait of CHAIN_RETRY_SECONDS and one read to
   the request's time at most. The owner's signature is checked then
   (403); without a signature, a CID the metadata does not name is
   answered 403 `the DO request does not name this cid`, and so is any CID
   of a request one of whose strings is no UTF-8 text, at the first read.
4. The body, read in pieces of at most BODY_PIECE_BYTES, each with one read
   of the connection. The intake keeps one count of the body bytes it holds,
   at most `max_bodies` x `max_bytes`; each piece enters it as it arrives,
   and a request's bytes leave it when the request ends. A piece that finds
   no room ends its own request with 503.
5. The body's time: at every piece, the body is ended (408) where the
   bytes delivered since its first read are fewer than
   `body_bytes_per_second` (65,536) times the seconds since that read less
   `read_seconds`, or where the bytes delivered since either of two marks
   of its pace are fewer than that rate times the seconds since that mark
   less `read_seconds`. A mark is a moment and the bytes delivered by
   then; at a piece that comes `read_seconds` or more after the newer
   mark, the newer becomes the older and the piece's moment the newer. A
   read that waits longer than `read_seconds` ends the body with no
   answer. A body shorter than its Content-Length is answered 400.
6. After the body: its CID is computed from its bytes with no call, a body
   of another CID answered 400; then the mark of an upload in flight is
   taken for (network, request, CID), for every upload: where another
   holds it, 409, and where the ledger holds the upload by then, 200
   `already`. With the mark, under the same lock, the upload is counted
   against the request's bound: the payloads lodged for the request and
   its uploads in flight counted already are held below it (429, `lodged
   or in flight`).
7. The add into the network's Kubo (Storage.add_bytes_raw), the body's
   bytes held in the count until it ends: each socket operation of it is
   bounded by the Storage's time-out (IPFS_TIMEOUT). A Storage marked not
   connected is connected again, once and with no restart, before the
   upload is answered 503. Then 200, `pinned`.

One accepted upload per (network, request, cid); an accepted block stays
pinned for `retention_seconds` (25 h) after acceptance. Kubo keeps one pin
of a CID for every network and every road of the process: the release of an
upload past its time unpins its block only where nothing else holds it
(utils.pin_reasons: an upload of the same CID within its time, a pin cache,
a current state, a registered image), and the ledger names its blocks to
the process's other roads the same way (utils.hold_pins).

The server is http.server's ThreadingHTTPServer on the address
IPFS_INTAKE_BIND names, its socket listening with a queue of
INTAKE_LISTEN_QUEUE (128) connections not yet taken (Linux holds the queue
to net.core.somaxconn where that is lower). The names of the process's
networks are given to the intake when it is made (`networks`); each
network's handle registers its PoX and Kubo as it comes up
(register_network).
Each line http.server writes for a request
(Handler.log_message: its replies and its errors, at DEBUG) carries the
request's method and its path only where the path is one the intake takes
with a CID in canonical text, at most LOGGED_PATH_CHARACTERS characters;
another path is logged by its length alone (logged_request).

A runner in a web page uploads under the browser's cross-origin rules
(CORS): the browser sends an OPTIONS preflight before a POST that carries a
Content-Type other than a form's or a custom header (OWNER_SIGNATURE_HEADER),
and lets the page read an answer only when it carries
Access-Control-Allow-Origin. The intake answers the preflight with 204 and
CORS_HEADERS, and every reply, refusals included, with
Access-Control-Allow-Origin: *, so the page reads the status and the body.
"""

import collections
import json
import os
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from eth_abi.exceptions import DecodingError
from eth_account import Account
from eth_account.messages import encode_defunct
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

import config
from pox_client import NotText
from utils import canonical_cid, hold_pins, pin_reasons, unixfs_cid

# The path of an upload: the network (lower-case letters, digits and '_'),
# the DO request id as 1 to 78 ASCII digits, the digits of 2**256 - 1, read
# with that bound before int(), and the CID's characters. Any other path is
# answered 404, as a path that is none.
_PATH = re.compile(r'/payload/([a-z0-9_]{1,64})/([0-9]{1,78})/([A-Za-z0-9]+)')
# The most characters of a request's path the intake's log line of it
# carries (logged_request).
LOGGED_PATH_CHARACTERS = 200
# The queue of connections not yet taken that the intake's socket listens
# with (socket.listen's backlog): 128, a chosen value.
INTAKE_LISTEN_QUEUE = 128


def logged_request(command, path):
    """The part of a request that the intake's log line of it carries
    (Handler.log_message): its method where it is one the intake answers
    (GET, POST, OPTIONS) and '-' otherwise; and its path where _PATH takes
    it and its CID is in canonical text, else the words "a path the intake
    does not take" and its length. Nothing of a CID that is not canonical,
    and no character outside the path's grammar, is logged; the line is at
    most LOGGED_PATH_CHARACTERS characters of path."""
    method = command if command in ('GET', 'POST', 'OPTIONS') else '-'
    match = _PATH.fullmatch(path) if isinstance(path, str) else None
    if match and canonical_cid(match.group(3)):
        return f"{method} {path[:LOGGED_PATH_CHARACTERS]}"
    return f"{method} a path the intake does not take ({len(path) if isinstance(path, str) else 0} characters)"


def content_length(text, bound):
    """The body's length a Content-Length header `text` states, read only as
    1 to len(str(bound)) ASCII digits before int(); None for any other text
    (a sign, white space, an underscore, a letter, more digits). The caller
    refuses a length above `bound`."""
    if not re.fullmatch(f'[0-9]{{1,{len(str(bound))}}}', text):
        return None
    return int(text)

# IReservationResolver's ERC-165 id (pox-smart-contract-litvm
# spec/broker-interface-id.json): the
# XOR of the holderOf(uint256) and handoverOf(uint256) selectors. The intake
# asks it of the downer of a request that holds the reserved flag alone,
# before it reads holderOf.
RESOLVER_INTERFACE_ID = bytes.fromhex('3bec051b')
# What the intake calls on the downer of a request that holds the reserved
# flag: ERC-165's supportsInterface and the resolver's holderOf, both declared
# by the broker's ABI (node/broker.abi, IReservationBroker, which extends
# IReservationResolver in pox-smart-contract-litvm
# interfaces/IReservationBroker.sol); node/resolver.abi declares no
# supportsInterface.
RESOLVER_ABI = json.loads(config.broker_abi_filepath.read_text(encoding='utf-8'))
# The names of doTerms' outputs, in their order, as the PoX's ABI
# (node/docker/pox.abi) gives them: a request's flag `reserved` and whether
# its terms are `recorded` are taken by these names (reserved_flag).
DO_TERMS_OUTPUTS = tuple(output['name'] for output in next(
    entry for entry in json.loads(config.abi_filepath.read_text(encoding='utf-8'))
    if entry.get('type') == 'function' and entry.get('name') == 'doTerms')['outputs'])
# _request_owner's answers for a request that holds the reserved flag and
# names no task caller: its downer is a resolver that finds no holder for
# it, or it answers no resolver (no code at its address, or ERC-165 not
# answered true).
NO_HOLDER = 'no holder'
NO_RESOLVER = 'no resolver'

# The header of an upload lodged before the request names its CID: the request
# owner's EIP-191 signature of owner_signature_message(network, doRequestId).
OWNER_SIGNATURE_HEADER = 'X-Etny-Owner-Signature'
# The form of that header the intake reads the chain for: 65 bytes of hex
# (r, s and v), with or without 0x.
_SIGNATURE = re.compile(r'(0x)?[0-9a-fA-F]{130}')
# How many payloads of one request are taken, on its owner's signature or
# named by its metadata: a session's inputs (256 at most) and a task's
# artefacts, with room.
OWNER_SIGNED_PAYLOADS_PER_REQUEST = 300

# The intake's answer to a browser's CORS preflight (OPTIONS): any origin, the
# POST a runner sends and the preflight itself, the headers that POST carries
# (the runner sends Content-Type: application/octet-stream and
# OWNER_SIGNATURE_HEADER; http.client adds Content-Length), cached by the
# browser for a day. Every reply carries the first header, which is what lets
# the page read the reply.
CORS_HEADERS = (
    ('Access-Control-Allow-Origin', '*'),
    ('Access-Control-Allow-Methods', 'POST, OPTIONS'),
    ('Access-Control-Allow-Headers', f'Content-Type, Content-Length, {OWNER_SIGNATURE_HEADER}'),
    ('Access-Control-Max-Age', '86400'),
)


def owner_signature_message(network, do_req):
    """The text the owner of DO request `do_req` on `network` signs to lodge
    payloads with the intake before the request names them."""
    return f"etny-intake|{network}|{int(do_req)}"


def signed_by(message, signature, address):
    """Whether `signature` (hex, with or without 0x) is `address`'s EIP-191
    signature of the text `message`; False for a malformed signature."""
    try:
        raw = bytes.fromhex(signature[2:] if signature.startswith('0x') else signature)
        signer = Account.recover_message(encode_defunct(text=message), signature=raw)
    except Exception:
        return False
    return signer.lower() == str(address).lower()


def names_cid(text, cid):
    """Whether the request's text `text` (a metadata field) names `cid`, a
    CID in canonical text, as one of its ':'-separated fields."""
    return cid in str(text).split(':')


class _ChainBusy(Exception):
    """No permit of the intake's chain reads came within what was left of a
    request's chain wait (PayloadIntake._chain_read)."""


class _ChainNotRead(Exception):
    """A chain read that still raised at the end of a request's chain wait
    (PayloadIntake._chain_read)."""


class _NotRecorded(Exception):
    """A request's doTerms whose terms are not recorded: no answer, read
    again within the chain wait (reserved_flag)."""


def reserved_flag(contract, do_req):
    """Whether DO request `do_req` holds the reserved flag: the output
    `reserved` of the PoX's doTerms(do_req) at `contract`, its outputs taken
    by the names DO_TERMS_OUTPUTS gives them. An answer whose output
    `recorded` is false raises _NotRecorded."""
    terms = dict(zip(DO_TERMS_OUTPUTS, contract.caller().doTerms(int(do_req))))
    if not terms['recorded']:
        raise _NotRecorded(f"doTerms of request {int(do_req)} answers its terms not recorded")
    return bool(terms['reserved'])


class _Permits:
    """The permits of the intake's chain reads, handed over in the order of
    the wait: `count` are free at the start; a request that asks while
    others wait joins the end of the line; a permit given back goes to the
    first of the line, and is free only where no one waits; a request that
    leaves the line at the end of its wait while a permit is handed to it
    gives that permit on, so that none is lost."""

    def __init__(self, count):
        self._lock = threading.Lock()
        self._free = count
        self._line = collections.deque()

    def take(self, seconds):
        """Whether a permit came within `seconds`: at once where one is free
        and no one waits, otherwise at the end of the line."""
        with self._lock:
            if self._free and not self._line:
                self._free -= 1
                return True
            handed = threading.Event()
            self._line.append(handed)
        if handed.wait(max(0.0, seconds)):
            return True
        with self._lock:
            if handed.is_set():
                self._hand_on()
            else:
                self._line.remove(handed)
        return False

    def give(self):
        """Gives a permit back."""
        with self._lock:
            self._hand_on()

    def _hand_on(self):
        """A permit to the first of the line, or free where no one waits;
        under _lock."""
        if self._line:
            self._line.popleft().set()
        else:
            self._free += 1


class _Server(ThreadingHTTPServer):
    """http.server's ThreadingHTTPServer, its socket listening with a queue
    of INTAKE_LISTEN_QUEUE connections (socketserver.TCPServer.
    server_activate gives listen request_queue_size)."""
    request_queue_size = INTAKE_LISTEN_QUEUE


class IntakeLedger:
    """Accepted uploads, persisted as JSON so retention survives a restart.

    Keys are "<network>:<doRequestId>:<cid>"; values carry the acceptance time
    and the pieces needed to release the pin."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._entries = {}
        try:
            with open(path) as f:
                self._entries = json.load(f)
        except FileNotFoundError:
            pass
        except Exception:
            self._entries = {}

    @staticmethod
    def key(network, do_req, cid):
        return f"{network}:{do_req}:{cid}"

    def has(self, network, do_req, cid):
        with self._lock:
            return self.key(network, do_req, cid) in self._entries

    def add(self, network, do_req, cid):
        with self._lock:
            self._entries[self.key(network, do_req, cid)] = {
                'network': network, 'do_req': int(do_req), 'cid': cid,
                'accepted': time.time()}
            self._write()

    def count(self, network, do_req):
        """How many uploads of DO request `do_req` on `network` are recorded."""
        prefix = f"{network}:{int(do_req)}:"
        with self._lock:
            return sum(1 for key in self._entries if key.startswith(prefix))

    def remove(self, key):
        with self._lock:
            self._entries.pop(key, None)
            self._write()

    def items(self):
        with self._lock:
            return list(self._entries.items())

    def _write(self):
        tmp = f"{self.path}.tmp"
        with open(tmp, 'w') as f:
            json.dump(self._entries, f)
        os.replace(tmp, self.path)


class NetworkBackend:
    """What the intake needs from one network: its PoX contract (web3
    contract object), its Kubo (a utils.Storage), a logger and the reads of
    the PoX's requests (pox_client.PoxClient; None where the network's are
    not read)."""

    def __init__(self, contract, storage, logger, client=None):
        self.contract = contract
        self.storage = storage
        self.logger = logger
        self.client = client

    def resolver(self, address):
        """The IReservationResolver at `address`: the contract there, under
        RESOLVER_ABI, when the address has code and answers true to ERC-165
        for RESOLVER_INTERFACE_ID; None for an address without code and for
        a contract that answers false, reverts or answers nothing decodable.
        An RPC failure propagates."""
        w3 = self.contract.w3
        checksummed = w3.to_checksum_address(address)
        if not w3.eth.get_code(checksummed):
            return None
        candidate = w3.eth.contract(address=checksummed, abi=RESOLVER_ABI)
        try:
            answers = bool(candidate.caller().supportsInterface(RESOLVER_INTERFACE_ID))
        except (ContractLogicError, BadFunctionCallOutput, DecodingError):
            return None
        return candidate if answers else None


class PayloadIntake:
    # The wait between two tries of a chain read that raised (_chain_read),
    # in seconds.
    CHAIN_RETRY_SECONDS = 5
    # The most bytes of a body one read of the connection asks for (upload).
    BODY_PIECE_BYTES = 64 * 1024

    def __init__(self, ledger_path, bind, logger, max_bytes=100 * 1024 * 1024,
                 retention_seconds=25 * 3600, chain_wait_seconds=60,
                 retention_interval=600, max_bodies=4, read_seconds=30,
                 max_chain_reads=32, header_seconds=30, body_bytes_per_second=64 * 1024, networks=(),
                 unpinned=lambda: None):
        self.logger = logger
        self.max_bytes = max_bytes
        # Called after a pass of the releases that unpinned a block: the
        # process's ask for a collection of Kubo's.
        self.unpinned = unpinned
        # The names of the process's networks, in lower case: one of them
        # whose handle has not registered yet is answered 503, another name
        # without a backend 404 (_upload).
        self.networks = frozenset(name.lower() for name in networks)
        # The bounds of config.py's IPFS_INTAKE_MAX_BODIES,
        # IPFS_INTAKE_MAX_CHAIN_READS, IPFS_INTAKE_READ_SECONDS,
        # IPFS_INTAKE_HEADER_SECONDS and IPFS_INTAKE_BODY_BYTES_PER_SECOND
        # (the module text, the road of an upload).
        self.body_bytes_max = max_bodies * max_bytes
        self._body_bytes = 0
        self._chain_reads = _Permits(max_chain_reads)
        self.header_seconds = header_seconds
        self.body_bytes_per_second = body_bytes_per_second
        self.read_seconds = read_seconds
        self.retention_seconds = retention_seconds
        self.chain_wait_seconds = chain_wait_seconds
        self.retention_interval = retention_interval
        self.ledger = IntakeLedger(ledger_path)
        self.backends = {}
        # The uploads in flight (their marks), by IntakeLedger.key; those of
        # them counted against their request's bound; and the count of the
        # body bytes the requests hold (_body_bytes); under _lock.
        self._in_flight = set()
        self._counted = set()
        self._lock = threading.Lock()
        host, port = bind.rsplit(':', 1)
        self._bind = (host, int(port))
        self._server = None

    def register_network(self, network, contract, storage, logger, client=None):
        """Serve `/payload/<network>/...` from this network's contract, its
        Kubo and the reads of its requests (NetworkBackend). Called once per
        network as its handle comes up."""
        with self._lock:
            self.backends[network.lower()] = NetworkBackend(contract, storage, logger, client)
        self.logger.info(f"[intake] serving network {network.lower()}")

    def start(self):
        intake = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "etny-intake"
            # socketserver.StreamRequestHandler sets it as the connection's
            # time-out: a read that waits longer ends the request.
            timeout = intake.read_seconds

            def setup(self):
                # The request's line and its headers end header_seconds
                # after the connection was taken: a timer shuts the
                # connection down then, which ends a read under way.
                # parse_request stops it once the headers are read, before
                # do_POST begins.
                super().setup()
                self._reading = threading.Timer(intake.header_seconds, self._end_reading)
                self._reading.daemon = True
                self._reading.start()

            def _end_reading(self):
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            def parse_request(self):
                parsed = super().parse_request()
                self._reading.cancel()
                return parsed

            def finish(self):
                self._reading.cancel()
                super().finish()

            def log_message(self, fmt, *args):
                # Every line http.server writes for a request (its replies'
                # and its errors') carries the request's method and path as
                # logged_request gives them, and nothing of the request line
                # as received.
                intake.logger.debug("[intake] " + logged_request(getattr(self, 'command', None),
                                                                 getattr(self, 'path', None)))

            def _reply(self, code, body):
                data = json.dumps(body).encode('utf-8')
                try:
                    self.send_response(code)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header(*CORS_HEADERS[0])
                    self.end_headers()
                    self.wfile.write(data)
                except (ConnectionResetError, BrokenPipeError):
                    # haproxy's health check closes as soon as it has the
                    # status line; nothing to report.
                    pass

            def do_OPTIONS(self):
                # A browser's CORS preflight; the request path is not checked,
                # the POST that follows answers for it.
                try:
                    self.send_response(204)
                    for name, value in CORS_HEADERS:
                        self.send_header(name, value)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                except (ConnectionResetError, BrokenPipeError):
                    pass

            def do_GET(self):
                self._reply(405, {'error': 'POST the artefact bytes to /payload/<network>/<doRequestId>/<cid>'})

            def do_POST(self):
                # The road of the upload (PayloadIntake.upload); no answer
                # where the body ended on its connection.
                code, reply = intake.upload(self.path, self.headers, self.rfile)
                if code is not None:
                    self._reply(code, reply)

        hold_pins('the payload intake', self._holds)
        self._server = _Server(self._bind, Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, name="ipfs-intake-http",
                         daemon=True).start()
        threading.Thread(target=self._retention_loop, name="ipfs-intake-retention",
                         daemon=True).start()
        self.logger.info(f"[intake] listening on {self._bind[0]}:{self._bind[1]}, "
                         f"cap {self.max_bytes} bytes, retention {self.retention_seconds}s")

    # ------------------------------------------------------------ accepting

    def upload(self, path, headers, body):
        """(http status, json body) of one POST to `path` with `headers`
        (anything whose get(name) gives a header's value), its body read from
        `body` (the handler's rfile: read1 makes at most one read of the
        connection): the road the module text states, steps 2 to 7. (None,
        None) where the body ended on its connection (a read that waited
        longer than read_seconds, a connection shut down or reset): no one is
        answered. The body bytes the request held in the count, its mark of
        an upload in flight and its count against the request's bound are
        given back when it ends, whatever its end. Never raises: an
        exception of a step is logged and answered 500."""
        held = [0]
        marked = []
        try:
            return self._upload(path, headers, body, held, marked)
        except Exception as e:
            self.logger.warning(f"[intake] {logged_request('POST', path)}: {e}")
            return 500, {'error': 'intake failure'}
        finally:
            with self._lock:
                self._body_bytes -= held[0]
                for key in marked:
                    self._in_flight.discard(key)
                    self._counted.discard(key)

    def _upload(self, path, headers, body, held, marked):
        """upload's road; the bytes it holds in the count are added to
        held[0], and the key of its mark appended to `marked`."""
        match = _PATH.fullmatch(path) if isinstance(path, str) else None
        if not match:
            return 404, {'error': 'path is /payload/<network>/<doRequestId>/<cid>'}
        network, do_req, cid = match.group(1), int(match.group(2)), match.group(3)
        # The URL's CID is taken only in canonical text, before the body is
        # read, any chain read or a log line.
        if not canonical_cid(cid):
            return 400, {'error': 'not a CID in canonical text'}
        length = headers.get('Content-Length')
        if length is None:
            return 411, {'error': 'Content-Length required'}
        length = content_length(length, self.max_bytes)
        if length is None:
            return 400, {'error': 'Content-Length is not a number'}
        if length > self.max_bytes:
            return 413, {'error': f'body above {self.max_bytes} bytes'}
        with self._lock:
            backend = self.backends.get(network)
        if backend is None:
            if network in self.networks:
                return 503, {'error': f'network {network} is not served yet; try again'}
            return 404, {'error': f'unknown network {network}'}
        if self.ledger.has(network, do_req, cid):
            return 200, {'status': 'already', 'cid': cid}
        log = backend.logger
        signature = headers.get(OWNER_SIGNATURE_HEADER)
        if signature and not _SIGNATURE.fullmatch(signature):
            log.info(f"[intake] {network} request {do_req}: the signature lodging {cid} is no 65 bytes of hex; "
                     f"refusing")
            return 403, {'error': "the signature is not the request owner's"}
        bound = OWNER_SIGNED_PAYLOADS_PER_REQUEST
        lodged = self.ledger.count(network, do_req)
        if lodged >= bound:
            log.info(f"[intake] {network} request {do_req}: {lodged} payloads lodged already; refusing {cid}")
            return 429, {'error': f'the request has {lodged} payloads lodged already'}

        # The chain reads before the body: the owner's with a signature, the
        # request's strings alone without one (pox_client.PoxClient.
        # request_strings, its DORequestData log); on a network whose
        # requests are not read, none.
        if not signature and backend.client is None:
            log.info(f"[intake] {network} request {do_req}: the strings of the network's requests are not read; {cid}, "
                     f"lodged with no signature, answered 503")
            return 503, {'error': "the network's requests are not read; lodge with the request owner's signature"}
        try:
            ends = time.monotonic() + self.chain_wait_seconds
            if signature:
                owner = self._request_owner(backend, do_req, ends)
            else:
                metadata = self._chain_read(backend, lambda: backend.client.request_strings(
                    do_req, backend.client.header().number), ends)
        except _ChainBusy:
            return self._chain_busy(log, network, do_req, cid)
        except _ChainNotRead:
            return self._not_on_chain(backend, network, do_req, cid)
        except NotText as e:
            log.info(f"[intake] {network} request {do_req} names no CID ({e.refusal}); refusing {cid}")
            return 403, {'error': 'the DO request does not name this cid'}
        if not signature and not any(names_cid(text, cid) for text in metadata[1:5]):
            log.info(f"[intake] {network} request {do_req} does not name {cid}; refusing")
            return 403, {'error': 'the DO request does not name this cid'}
        if signature:
            if owner in (NO_HOLDER, NO_RESOLVER):
                why = ("is a resolver that finds no holder for it" if owner == NO_HOLDER
                       else "answers no IReservationResolver (no code, or ERC-165 not answered true)")
                log.info(f"[intake] {network} request {do_req}: the request holds the reserved flag and its data "
                         f"owner {why}; refusing {cid}")
                return 403, {'error': "the request's owner resolves no holder"}
            if not signed_by(owner_signature_message(network, do_req), signature, owner):
                log.info(f"[intake] {network} request {do_req}: the signature lodging {cid} "
                         f"is not the owner's; refusing")
                return 403, {'error': "the signature is not the request owner's"}

        # The body, its bytes held in the count as each piece arrives, at
        # the least rate from its first read and from each of two marks of
        # its pace, (time.monotonic(), bytes delivered by then): at a piece
        # that comes read_seconds or more after the newer mark, the newer
        # becomes the older and the piece's moment the newer.
        data = bytearray()
        begun = time.monotonic()
        marks = [(begun, 0), (begun, 0)]
        while len(data) < length:
            try:
                piece = body.read1(min(self.BODY_PIECE_BYTES, length - len(data)))
            except (OSError, ValueError) as e:
                log.info(f"[intake] {network} request {do_req}: the body of {cid} ended on its connection after "
                         f"{len(data)} bytes ({type(e).__name__})")
                return None, None
            if not piece:
                break
            with self._lock:
                room = self._body_bytes + len(piece) <= self.body_bytes_max
                if room:
                    self._body_bytes += len(piece)
                    held[0] += len(piece)
            if not room:
                log.info(f"[intake] {network} request {do_req}: the body bytes held are at their bound "
                         f"{self.body_bytes_max}; {cid} answered 503")
                return 503, {'error': 'the intake holds as many body bytes as it takes; try again'}
            data += piece
            now = time.monotonic()
            if any(len(data) - count < self.body_bytes_per_second * (now - at - self.read_seconds)
                   for at, count in [(begun, 0)] + marks):
                log.info(f"[intake] {network} request {do_req}: the body of {cid} arrived slower than "
                         f"{self.body_bytes_per_second} bytes a second; ended after {len(data)} bytes")
                return 408, {'error': f'the body arrived slower than {self.body_bytes_per_second} bytes a second'}
            if now - marks[1][0] >= self.read_seconds:
                marks = [marks[1], (now, len(data))]
        if len(data) != length:
            return 400, {'error': 'the body ended before its Content-Length'}

        # The body's CID, computed from its bytes with no call, is compared
        # with the URL's before anything of the body is added or pinned: a
        # body of another CID is not stored.
        computed = unixfs_cid(data)
        if computed != cid:
            log.warning(f"[intake] {network} request {do_req}: bytes hash to {computed}, not {cid}; refused")
            return 400, {'error': 'the bytes do not hash to the cid', 'computed': computed}
        # The mark of an upload in flight and the count against the
        # request's bound.
        key = self.ledger.key(network, do_req, cid)
        with self._lock:
            if key in self._in_flight:
                return 409, {'error': 'this upload is already being processed'}
            if self.ledger.has(network, do_req, cid):
                return 200, {'status': 'already', 'cid': cid}
            refused = self._count_against_bound(log, network, do_req, cid, key, bound)
            if refused is not None:
                return refused
            self._in_flight.add(key)
            marked.append(key)

        # A Storage marked not connected makes no call: it is connected again
        # first, with one try and no restart (Storage.connect).
        if not backend.storage.api_up:
            backend.storage.api_up = backend.storage.connect(attempts=1, restart=False)
        if not backend.storage.api_up:
            return 503, {'error': 'IPFS unavailable'}
        stored = backend.storage.add_bytes_raw(data, name=f"payload-{do_req}-{cid[:16]}")
        if not stored or stored.lower() != cid.lower():
            log.warning(f"[intake] {network} request {do_req}: bytes hash to {stored}, "
                        f"not {cid}; refused")
            # The stray block is unpinned off the request thread; the
            # garbage collector reclaims it.
            backend.storage.executor.submit(self._discard, backend, stored)
            return 400, {'error': 'the bytes do not hash to the cid', 'stored': stored}
        self.ledger.add(network, do_req, cid)
        backend.storage.provide(cid)
        log.info(f"[intake] {network} request {do_req}: pinned {cid} ({len(data)} bytes)")
        return 200, {'status': 'pinned', 'cid': cid}

    def _count_against_bound(self, log, network, do_req, cid, key, bound):
        """Counts the upload `key` against its request's bound, under _lock,
        which the caller holds: None, and `key` counted (_counted), where
        the payloads lodged for the request and its uploads in flight
        counted already are fewer than `bound`; the 429 answer otherwise."""
        prefix = f"{network}:{do_req}:"
        lodged = self.ledger.count(network, do_req) + sum(1 for other in self._counted if other.startswith(prefix))
        if lodged >= bound:
            log.info(f"[intake] {network} request {do_req}: {lodged} payloads lodged or in flight already; "
                     f"refusing {cid}")
            return 429, {'error': f'the request has {lodged} payloads lodged or in flight already'}
        self._counted.add(key)
        return None

    def _chain_busy(self, log, network, do_req, cid):
        """The answer of a request that got no permit of the chain reads
        within its chain wait (_ChainBusy)."""
        log.info(f"[intake] {network} request {do_req}: no chain read of the intake's free within the chain wait; "
                 f"{cid} answered 503")
        return 503, {'error': 'the intake reads the chain for as many requests as it holds; try again'}

    def _not_on_chain(self, backend, network, do_req, cid):
        """The answer of a request whose chain read still raised at the end
        of its chain wait (_ChainNotRead), decided by one read of the PoX's
        count of DO requests (_getDORequestsCount), made under a permit of
        _chain_reads waited for at most CHAIN_RETRY_SECONDS, tried once and
        the permit given back after it: 404 where the count answered and
        `do_req` is at or above it; 503 where it answered and `do_req` is
        below it, where it raised and where no permit came. The log line
        names which."""
        log = backend.logger
        count = None
        if self._chain_reads.take(self.CHAIN_RETRY_SECONDS):
            try:
                count = int(backend.contract.caller()._getDORequestsCount())
                reason = f"the PoX holds {count} DO requests"
            except Exception as e:
                reason = f"its count of DO requests did not answer ({type(e).__name__})"
            finally:
                self._chain_reads.give()
        else:
            reason = "no chain read of the intake's came free for its count of DO requests"
        if count is not None and do_req >= count:
            log.info(f"[intake] {network} request {do_req}: not on chain ({reason}); refusing {cid}")
            return 404, {'error': f'DO request {do_req} not found on chain'}
        log.info(f"[intake] {network} request {do_req}: a chain read did not answer within "
                 f"{self.chain_wait_seconds}s and {reason}; {cid} answered 503")
        return 503, {'error': 'the chain did not answer; try again'}

    def _chain_read(self, backend, call, ends):
        """What `call()`, one chain read, answers: made under a permit of
        _chain_reads (_Permits, handed over in the order of the wait) held
        for that read alone, and tried again every CHAIN_RETRY_SECONDS while
        it raises. The clock is read before every try: no try is begun once
        `ends` (time.monotonic()) has passed, and the permit is waited for at
        most what is left of it and given back before any wait. Past `ends`,
        or where no permit came by it, raises _ChainNotRead where this
        read's last try raised and _ChainBusy where none was made.
        pox_client.NotText, which every try answers, is raised at the
        first."""
        error = None
        while True:
            left = ends - time.monotonic()
            if left <= 0 or not self._chain_reads.take(left):
                if error is None:
                    raise _ChainBusy()
                backend.logger.debug(f"[intake] a chain read did not answer: {error}")
                raise _ChainNotRead(str(error))
            try:
                return call()
            except NotText:
                raise
            except Exception as e:
                error = e
            finally:
                self._chain_reads.give()
            time.sleep(min(self.CHAIN_RETRY_SECONDS, max(0.0, ends - time.monotonic())))

    def _request_owner(self, backend, do_req, ends):
        """The address whose signature lodges payloads of DO request `do_req`,
        its task caller (session-rows.json
        suite2Inputs.reserved.windows.owner): where its doTerms does not hold
        the reserved flag (reserved_flag) its downer, of which nothing is
        asked; where it holds it the holder its downer, a contract answering
        ERC-165 for IReservationResolver (backend.resolver), names by
        holderOf(do_req), NO_HOLDER where that resolver finds none and
        NO_RESOLVER where the downer answers no resolver. Four chain reads
        at most, each made by _chain_read up to `ends`: the request, its
        terms (a doTerms whose terms are not recorded read again as one
        that raised), and on a reserved request the resolver (the code at
        the downer's address and, where it has code, supportsInterface) and
        holderOf."""
        downer = str(self._chain_read(backend, lambda: backend.contract.caller()._getDORequest(do_req)[0], ends))
        if not self._chain_read(backend, lambda: reserved_flag(backend.contract, do_req), ends):
            return downer
        resolver = self._chain_read(backend, lambda: backend.resolver(downer), ends)
        if resolver is None:
            return NO_RESOLVER
        found, holder = self._chain_read(backend, lambda: resolver.caller().holderOf(int(do_req)), ends)
        return str(holder) if found else NO_HOLDER

    @staticmethod
    def _discard(backend, cid):
        """Unpin a block that was added but is not the one requested; the
        garbage collector reclaims it (`block/rm` walks the whole pin set). A
        pin_rm that made no call (no IPFS connection) is logged."""
        if not cid:
            return
        try:
            if not backend.storage.pin_rm(cid):
                backend.logger.debug(f"[intake] pin/rm {cid}: not asked, no IPFS connection")
        except Exception as e:
            backend.logger.debug(f"[intake] pin/rm {cid}: {e}")

    # ------------------------------------------------------------ retention

    def _retention_loop(self):
        while True:
            time.sleep(self.retention_interval)
            try:
                self._release_expired()
            except Exception as e:
                self.logger.warning(f"[intake] retention pass failed: {e}")

    def _within_time(self, entry, now):
        return now - float(entry.get('accepted', 0)) <= self.retention_seconds

    def _holds(self, cid, but):
        """The uploads of `cid` within their time, of any network and
        request, the ledger's entry `but` (its key) left out
        (utils.hold_pins)."""
        now = time.time()
        return [f"the upload {key}" for key, entry in self.ledger.items()
                if entry['cid'] == cid and key != but and self._within_time(entry, now)]

    def _release_expired(self):
        """Unpin what is older than retention_seconds and held by nothing
        else of the process (utils.pin_reasons). An entry leaves the
        ledger once its pin_rm answered True, or with no call where another
        record holds its CID; one whose pin_rm made no call
        (no IPFS connection) or raised, or whose CID's other records were not
        read, stays for the next pass. A pass that unpinned a block asks for
        a collection (`unpinned`)."""
        now = time.time()
        collect = False
        for key, entry in self.ledger.items():
            network, do_req, cid = entry['network'], entry['do_req'], entry['cid']
            backend = self.backends.get(network)
            if backend is None:
                continue
            if self._within_time(entry, now):
                continue
            reason = f'older than {self.retention_seconds}s'
            try:
                held = pin_reasons(cid, key)
                unpinned = bool(held) or backend.storage.pin_rm(cid)
            except Exception as e:
                backend.logger.warning(f"[intake] unpin {cid}: {e}")
                continue
            if not unpinned:
                backend.logger.info(f"[intake] {network} request {do_req}: {cid} kept for the next pass "
                                    f"({reason}): no IPFS connection to unpin it")
                continue
            self.ledger.remove(key)
            collect = collect or not held
            backend.logger.info(f"[intake] {network} request {do_req}: released {cid} ({reason})"
                                f"{f', which stays pinned for {held[0]}' if held else ''}")
        if collect:
            self.unpinned()
