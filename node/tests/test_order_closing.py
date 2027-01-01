"""The node's own closing of an order before its start (order_run.close_order,
Run.close, close_text, cover_of; etny-node.py __close_order): one function
for every end before the enclaves are up. Its result is v3: and the run's
line, which the stored grammar reads as no transaction, within the PoX's
stored bound (result-fields.json storedGrammar); it goes through
_addResultToOrderV2 with the cover sessionOf answers, zeros with no start,
asked of the wallet's queue under close:<order>, its gas limit the gas
table's gResult; nothing is sent on an order the chain holds otherwise than
PROCESSING; the closing is followed, asked again where it ended, the
heartbeat ticking meanwhile, until the chain holds the order CLOSED or
CANCELED. Driven on test_order_run's order, its queue a stand-in."""
import logging
import re
from types import SimpleNamespace

import pytest

import order_run
import pox_client
import sends
import utils
from litvm_spec import spec_json
from test_order_run import (CHALLENGE_TEXT, CLIENT, CODE, COMPOSE, INPUT, ORDER, TREE, TRUSTEDZONE, ZERO_COVER, Chain,
                            agent, order_node, run)

STORED = re.compile(r"v3:0x(?:[0-9a-f]{2})+(?::.*)?", re.S)


def closings(node):
    return node._EtnyPoXNode__sender.wanted


def fail_start(node, base, agent):
    def start(tree, compose, deadline, trustedzones=(), prepare=None):
        raise agent.EnclaveFailed("the docker registry did not start - it did not answer GET /v2/ within 30 s")
    node._EtnyPoXNode__start_enclave_environment = start


def no_tree(node, base, agent=None):
    utils.remove_tree(str(base / TREE))


def refuse_code(node, base, agent):
    fetch_file = node.storage.fetch_file

    def refusing(cid, deadline, limit, dial=None):
        if cid == CODE:
            raise utils.OtherBytes(CODE, "Kubo's copy gives another CID")
        fetch_file(cid, deadline, limit, dial)
    node.storage.fetch_file = refusing


def end_the_fetch(node, base, agent):
    def ending(cid, deadline, limit, dial=None):
        raise utils.DeadlinePassed(f"the fetch of {cid}: the deadline passed")
    node.storage.fetch_file = ending


def other_strings(monkeypatch):
    monkeypatch.setattr(Chain, "metadata", lambda self, request: (
        CLIENT, f"v3:{TREE.upper()}:{TRUSTEDZONE}:{COMPOSE}:{TREE}:cert", f"v3:{CODE}", f"v3:{INPUT}", "0x" + "00" * 20))


def another_trustedzone(monkeypatch):
    monkeypatch.setattr(Chain, "metadata", lambda self, request: (
        CLIENT, f"v3:{TREE}:etny-other:{COMPOSE}:{utils.unixfs_cid(CHALLENGE_TEXT.encode())}:cert", f"v3:{CODE}",
        f"v3:{INPUT}", "0x" + "00" * 20))


CASES = [
    ("its strings", lambda monkeypatch: other_strings(monkeypatch), None,
     f"Refusing order {ORDER}: its image tree (metadata1 field 1) is not a CID in canonical text"),
    ("its trustedzone", lambda monkeypatch: another_trustedzone(monkeypatch), None,
     f"Refusing order {ORDER}: its trustedzone (metadata1 field 2) 'etny-other' is not a trustedzone of this network"),
    ("its image", None, no_tree, f"Order {ORDER}: Task execution failed, the enclave environment did not start "
                                 f"within the order's start time-out of 900 s from its approval"),
    ("its code's bytes", None, refuse_code, f"Refusing order {ORDER}: no bytes of its code (metadata2 field 1) give "
                                            f"its CID"),
    ("the deadline", None, end_the_fetch, f"Order {ORDER}: Task execution failed, the enclave environment did not "
                                          f"start within the order's start time-out of 900 s from its approval"),
    ("the environment's start", None, fail_start,
     f"Order {ORDER}: Task execution failed, the docker registry did not start - it did not answer GET /v2/ within "
     f"30 s"),
]


@pytest.mark.parametrize("before, after, text", [case[1:] for case in CASES], ids=[case[0] for case in CASES])
def test_each_closing_before_the_start_sends_the_nodes_own_text_with_a_cover_of_zeros(agent, monkeypatch, tmp_path,
                                                                                     before, after, text):
    if before is not None:
        before(monkeypatch)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    if after is not None:
        after(node, base, agent)
    run(node)
    assert results[-1] == (ORDER, text)
    assert closings(node) == [(f"close:{ORDER}", "v3:" + text, ZERO_COVER, "result", 400_000)]
    assert STORED.fullmatch("v3:" + text) is None


def test_a_bucket_the_store_did_not_prepare_closes_the_order(agent, monkeypatch, tmp_path):
    from test_order_bucket import BUCKET, Client, bucket_node
    client = Client()
    client.failing[("make_bucket", BUCKET)] = "InternalError"
    node, events, results = bucket_node(agent, monkeypatch, tmp_path, client)
    run(node)
    (key, text, cover, kind, gas), = closings(node)
    assert text == "v3:" + results[-1][1] and "the object store did not prepare the order's bucket" in text
    assert (key, cover) == (f"close:{ORDER}", ZERO_COVER)


def test_nothing_is_sent_on_an_order_the_chain_holds_closed(agent, monkeypatch, tmp_path):
    monkeypatch.setattr(Chain, "status", order_run.CLOSED)
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    no_tree(node, base)
    run(node)
    assert results == [(ORDER, f"Order {ORDER}: Task execution failed, the enclave environment did not start within "
                               f"the order's start time-out of 900 s from its approval")]
    assert closings(node) == []


def test_the_nodes_own_closing_makes_the_open_windows_upkeep_and_the_look_at_the_validators_nodes(agent, monkeypatch,
                                                                                                  tmp_path):
    """Three ticks of a closing whose chain does not answer the first two,
    PEERS_SECONDS at 0: the upkeep and the look at each. The chain answers
    after 20 reads without them."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    upkept, looks, unanswered, header = [], [], [], Chain.header

    def closing_header(chain, block="latest"):
        if results and len(upkept) < 2 and len(unanswered) < 20:
            unanswered.append(block)
            raise pox_client.NoAnswer("the RPC: Connection refused")
        return header(chain, block)
    no_tree(node, base)
    monkeypatch.setattr(Chain, "header", closing_header)
    monkeypatch.setattr(order_run, "PEERS_SECONDS", 0)
    monkeypatch.setattr(agent.config, "ipfs_peer_sync_seconds", 300)
    node.storage.reprovide_recent = lambda: None
    node._EtnyPoXNode__placement = node._EtnyPoXNode__validators_read = None
    node._EtnyPoXNode__file_windows = [SimpleNamespace()]
    node._EtnyPoXNode__file_windows_upkeep = lambda addrs: upkept.append(len(closings(node)))
    node._EtnyPoXNode__start_peers_look = looks.append
    run(node)
    assert [key for key, *_ in closings(node)] == [f"close:{ORDER}"]
    assert upkept == [0, 0, 1] and looks == [True] * len(upkept)


class Refusing:
    """The wallet's queue as a closing asks it: the first want refused at
    its estimate, the second mined, the chain `chain` then holding the order
    CLOSED; each want in `wanted`."""

    def __init__(self, chain):
        self.chain = chain
        self.wanted = []
        self.statuses = {}

    def want(self, key, call, kind, test, fees=None, gas=None, urgent=False, percent=0, after=None):
        self.wanted.append(key)
        if len(self.wanted) == 1:
            self.statuses[key] = sends.Status(sends.REFUSED, None, None, None, None, "result does not cover the outputs")
        else:
            self.statuses[key] = sends.Status(sends.MINED, 3, "0x01", 1003, None, None)
            self.chain.status = order_run.CLOSED
        return self.statuses[key]

    def status(self, key):
        return self.statuses.get(key)


def test_the_closing_is_followed_until_the_chain_holds_the_order_closed_the_heartbeat_ticking_meanwhile():
    """The reads not answered for three ticks, the closing refused at its
    estimate once and asked again, then mined: close_order returns once the
    chain holds the order CLOSED, its heartbeat ticked every 60 s."""
    answers = iter([pox_client.NoAnswer("the RPC: Connection refused")] * 3)

    class Away(Chain):
        def header(self, block="latest"):
            answer = next(answers, None)
            if answer is not None:
                raise answer
            return super().header(block)

    from test_order_run import PRICING
    reads = Away()
    chain = order_run.OrderChain(reads, Chain(), PRICING, SimpleNamespace(), ORDER)
    sender, clock, beats = Refusing(reads), [0.0], []

    def sleep(seconds):
        clock[0] += 30
    end = order_run.close_order(ORDER, f"Order {ORDER}: Task execution failed, x", chain, sender, lambda t: None,
                                logging.getLogger("closing"), heartbeat=lambda run: beats.append(clock[0]), sleep=sleep,
                                clock=lambda: clock[0])
    assert end.kind == order_run.CLOSED_OWN and sender.wanted == [f"close:{ORDER}", f"close:{ORDER}"]
    assert end.text.startswith(f"Order {ORDER}: the node's closing is posted in block 1003")
    assert beats == [60.0]


def test_a_closing_asked_where_the_chain_holds_the_order_otherwise_sends_nothing_and_returns():
    from test_order_run import PRICING
    reads = Chain()
    reads.status = order_run.CANCELED
    sender = Refusing(reads)
    end = order_run.close_order(ORDER, "x", order_run.OrderChain(reads, Chain(), PRICING, SimpleNamespace(), ORDER),
                                sender, lambda t: None, logging.getLogger("closing"), sleep=lambda s: None)
    assert end.kind == order_run.CLOSED_BY_CHAIN and sender.wanted == []


def test_the_cover_is_the_sessions_once_a_start_is_recorded_and_zeros_without_one():
    started = SimpleNamespace(taskWallet="0x" + "56" * 20, startedAt=99, outputs=2, inputs=1,
                              outputHead=b"\x8b" * 32, inputHead=b"\x01" * 32)
    assert order_run.cover_of(started) == (2, 1, b"\x8b" * 32, b"\x01" * 32)
    assert order_run.cover_of(SimpleNamespace(taskWallet="0x" + "00" * 20, startedAt=0)) == ZERO_COVER


def test_the_nodes_text_is_held_to_the_stored_bound_and_read_as_no_transaction():
    grammar = spec_json("result-fields.json")["storedGrammar"]
    assert grammar["pox"]["maxStoredBytes"] == order_run.STORED_MAX_BYTES
    text = order_run.close_text("Refusing order 7: " + "x" * 5000 + "\n\x00é")
    assert len(text.encode()) == order_run.STORED_MAX_BYTES and text.startswith("v3:Refusing order 7: ")
    assert order_run.close_text("Order 7: a\nb\x01") == "v3:Order 7: ab"
    assert STORED.fullmatch(text) is None
