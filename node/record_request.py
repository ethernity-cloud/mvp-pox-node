"""The members' signatures of the node's record (pox-smart-contract-litvm
spec/record-request.json): the members (Members: the seats of the
approvals contract the PoX names, its registry's set epoch, each seat's
REST address as cas_resolver finds a CAS's) and the request POST
/validator/record to one of them (exchange: no redirect followed, an answer
of at most ANSWER_MAX_BYTES read within EXCHANGE_SECONDS)."""
import time
import urllib.error
import urllib.request
from collections import namedtuple

import cas_resolver
import json_bound

# The member's route of a record request, on its REST port
# (record-request.json request.path).
RECORD_PATH = '/validator/record'
# The longest exchange with one address of a member (record-request.json
# node.steps: "20 s each"), and the most bytes of its answer, a chosen
# value: an answer is one flat object of six keys or a refusal of at most
# six, a few hundred bytes.
EXCHANGE_SECONDS = 20
ANSWER_MAX_BYTES = 4096

# What Members.read answers at a block: the seats of the approvals
# contract (lower-case), the registry's set epoch and each seat's record
# request URLs in the order they are tried.
Set = namedtuple('Set', 'seats epoch urls')


class NoAnswer(Exception):
    """An exchange that gave no answer: no connection, a redirect, a time
    or a bound passed, a body that is no JSON. str() says why."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Follows no redirect: urllib answers the redirect's status as an
    HTTPError."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# The opener of the record requests.
OPENER = urllib.request.build_opener(NoRedirect)


def exchange(url, text, opener=OPENER, most=ANSWER_MAX_BYTES, seconds=EXCHANGE_SECONDS):
    """(status, answer) of POST `text` (UTF-8, application/json) to `url`
    with `opener`: the HTTP status and the JSON the body holds, read in
    pieces within `seconds` from the request's start and `most` bytes
    (json_bound.read_bounded) and parsed by json_bound.loads, an integer
    literal of more than json_bound.WHOLE_DIGITS_MAX digits and a number
    with a fraction or an exponent read as null and not converted
    (json_bound.whole_number, json_bound.no_number), a refusal's status and
    body as an answer's. NoAnswer for a redirect, which is not followed, for
    an answer not read within its time or its bytes, for a body that is no
    JSON and for every failure of the connection."""
    request = urllib.request.Request(url, data=text.encode('utf-8'), method='POST',
                                     headers={'Content-Type': 'application/json'})
    begun = time.monotonic()
    try:
        try:
            answer = opener.open(request, timeout=seconds)
        except urllib.error.HTTPError as refused:
            if 300 <= refused.code < 400:
                refused.close()
                raise NoAnswer(f"{url}: answered a redirect ({refused.code}), which is not followed") from None
            answer = refused
        with answer:
            status = answer.getcode()
            body = json_bound.read_bounded(answer, url, most, seconds, begun)
        return status, json_bound.loads(body, parse_int=json_bound.whole_number, parse_float=json_bound.no_number)
    except NoAnswer:
        raise
    except Exception as e:
        raise NoAnswer(f"{url}: {type(e).__name__}: {e}") from None


def record_urls(multiaddrs):
    """The record request URLs of a member's published `multiaddrs`, in the
    order cas_resolver dials them (order_endpoints): each enclave port's
    REST port (rest_port_for), an /onion3 address and an address whose
    port pairs with no REST port passed over."""
    urls = []
    for kind, host, port in cas_resolver.order_endpoints(multiaddrs):
        rest = cas_resolver.rest_port_for(port)
        if kind == 'onion3' or rest is None:
            continue
        urls.append(f"http://{host}:{rest}{RECORD_PATH}")
    return urls


class Members:
    """The members of the approvals contract `approvals` (a web3 contract
    under node/approvals.abi) on `w3`."""

    def __init__(self, w3, approvals):
        self.w3 = w3
        self.approvals = approvals

    def read(self, block):
        """The Set at `block`: seats() of the approvals contract, setEpoch()
        of its registry(), and the URLs of each seat's multiaddrsOf in the
        registry's keyStore() (record_urls). Raises what a read raises."""
        seats = [str(seat).lower() for seat in self.approvals.functions.seats().call(block_identifier=block)]
        registry = self.w3.eth.contract(
            address=self.w3.to_checksum_address(self.approvals.functions.registry().call(block_identifier=block)),
            abi=cas_resolver.VALIDATOR_REGISTRY_ABI)
        epoch = int(registry.functions.setEpoch().call(block_identifier=block))
        store = self.w3.eth.contract(
            address=self.w3.to_checksum_address(registry.functions.keyStore().call(block_identifier=block)),
            abi=cas_resolver.CAS_KEY_STORE_ABI)
        urls = {seat: record_urls(store.functions.multiaddrsOf(self.w3.to_checksum_address(seat))
                                  .call(block_identifier=block))
                for seat in seats}
        return Set(seats, epoch, urls)
