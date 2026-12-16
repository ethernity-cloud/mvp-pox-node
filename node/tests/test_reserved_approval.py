"""A reserved order is approved only after the check of its request's
strings (etny-node.py __approve_and_run; utils.request_cids, the check an
order's run makes before it fetches anything): an order whose request fails
it is not approved, at any tick, and is logged once; one whose request
passes it is approved. Driven on an EtnyPoXNode built without __init__ (the
harness of test_order_run); the same on Windows and on POSIX."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_order_run import CHALLENGE_TEXT, METADATA, ORDER, Chain, order_node

NODE = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Approved(BaseException):
    """Raised by the stand-in of the approval's send: the order was
    approved (a BaseException, which the approval's own except clause does
    not take)."""


def approving_node(agent, monkeypatch, tmp_path, image_metadata):
    """(node, approvals): test_order_run's order_node whose request's image
    metadata (metadata1) is `image_metadata`; docker holds the registry
    image, the store holds nothing back, and the approval's send records
    the call and raises Approved."""
    node, base, events, results = order_node(agent, monkeypatch, tmp_path, CHALLENGE_TEXT.encode())
    monkeypatch.setattr(agent, "held_registry_image", lambda pull_seconds=None: "sha256:" + "a" * 64)
    monkeypatch.setattr(agent, "_buckets_unprepared", {})
    monkeypatch.setattr(agent, "_reserved_refused", set())
    monkeypatch.setattr(Chain, "_getDORequestMetadata",
                        lambda self, request: (METADATA[0], image_metadata, *METADATA[2:]))
    approvals = []

    def send(what, call):
        approvals.append(what)
        raise Approved

    node._EtnyPoXNode__broker_tx = send
    node._EtnyPoXNode__etny.functions = SimpleNamespace(_approveOrder=lambda order_id: order_id)
    return node, approvals


@pytest.mark.parametrize("image_metadata", [
    METADATA[1].rsplit(":", 1)[0],
    METADATA[1] + ":x",
    METADATA[1].replace("v3:", "v3: ", 1),
    METADATA[1].replace("v3:bafy", "v3:BAFY", 1)],
    ids=["five fields", "seven fields", "a space before the tree", "the tree in upper case"])
def test_a_reserved_order_whose_requests_strings_fail_their_check_is_not_approved_and_logged_once(
        agent, monkeypatch, tmp_path, caplog, image_metadata):
    caplog.set_level(logging.INFO)
    node, approvals = approving_node(agent, monkeypatch, tmp_path, image_metadata)
    order = SimpleNamespace(do_req=3, dp_req=7)
    assert node._EtnyPoXNode__approve_and_run(ORDER, order, True) is False
    assert node._EtnyPoXNode__approve_and_run(ORDER, order, True) is False
    assert approvals == []
    lines = [r.getMessage() for r in caplog.records if "is not approved" in r.getMessage()]
    assert len(lines) == 1 and lines[0].startswith(f"Order {ORDER} (reserved, DO request 3) is not approved: its ")


def test_a_reserved_order_whose_trustedzone_is_refused_is_not_approved_and_quoted_at_most_64_characters(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    fields = METADATA[1].split(":")
    fields[2] = "z" * 100
    node, approvals = approving_node(agent, monkeypatch, tmp_path, ":".join(fields))
    order = SimpleNamespace(do_req=3, dp_req=7)
    assert node._EtnyPoXNode__approve_and_run(ORDER, order, True) is False
    assert node._EtnyPoXNode__approve_and_run(ORDER, order, True) is False
    assert approvals == []
    lines = [r.getMessage() for r in caplog.records if "is not approved" in r.getMessage()]
    assert lines == [f"Order {ORDER} (reserved, DO request 3) is not approved: its trustedzone (metadata1 field 2) "
                     f"'{'z' * agent.REQUEST_TEXT_QUOTED_MAX}' is not a trustedzone of this network"]
    assert agent.REQUEST_TEXT_QUOTED_MAX == 64


def test_a_reserved_order_whose_requests_strings_pass_their_check_is_approved(agent, monkeypatch, tmp_path):
    node, approvals = approving_node(agent, monkeypatch, tmp_path, METADATA[1])
    with pytest.raises(Approved):
        node._EtnyPoXNode__approve_and_run(ORDER, SimpleNamespace(do_req=3, dp_req=7), True)
    assert approvals == [f"_approveOrder({ORDER})"]
