"""utils.Storage hands Kubo's API a CID as its argument only in canonical
text, and pin_add and pin_rm say whether Kubo took the call: every call that
hands Kubo a CID (pin_add, pin_rm, is_pinned, pin_add_watched, unpin,
provide, reachable_provider, ipfs_cumulative_size)
raises ValueError before it asks Kubo for a text that is no CID in canonical
text; pin_add is True only where Kubo answered without an error, whatever an
error's text, pin_rm True where Kubo removed the pin or answered that the
CID is not pinned, and both False where no call was made (no IPFS
connection). The callers read the answer: the replication's bookkept pin
records no pin and counts no attempt for a call not made, and the payload
intake keeps a ledger entry whose unpin was not made."""
import importlib.util
import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from ipfs_intake import NetworkBackend, PayloadIntake
from utils import Cache, ListCacheWithTimestamp, Storage

NODE = Path(__file__).resolve().parents[1]
CID = utils.unixfs_cid(b"an object a request names")
TREE = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
# 46 characters that begin Qm and are no CID in canonical text.
TOKEN = "Qm" + "0" * 44
NOT_CANONICAL = ["orders", "", f"{TREE} ", TREE.upper(), TOKEN]
NOT_CANONICAL_IDS = ["orders", "empty", "trailing space", "upper-case base32", "token of 46 characters"]


def storage(connected=True, answer=None):
    """(Storage, calls): a Storage whose Kubo API calls are appended to
    calls as (command, params); `answer` is raised when it is an exception
    and returned otherwise."""
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("pin-answers")
    s.api_up = connected
    s.client_connect_url = "/ip4/10.0.0.1/tcp/5001/http"
    s._ensure_provider_path = lambda suspect=False: None
    calls = []

    def api_call(command, params=None, **kwargs):
        calls.append((command, params))
        if isinstance(answer, Exception):
            raise answer
        return answer if answer is not None else {}

    s._api_call = api_call
    return s, calls


CALLS = {
    "pin_add": lambda s, cid: s.pin_add(cid),
    "pin_rm": lambda s, cid: s.pin_rm(cid),
    "is_pinned": lambda s, cid: s.is_pinned(cid),
    "pin_add_watched": lambda s, cid: s.pin_add_watched(cid, 60, lambda: None),
    "unpin": lambda s, cid: s.unpin(cid),
    "provide": lambda s, cid: s.provide(cid),
    "reachable_provider": lambda s, cid: s.reachable_provider(cid),
    "ipfs_cumulative_size": lambda s, cid: s.ipfs_cumulative_size(cid),
}


@pytest.mark.parametrize("call", sorted(CALLS))
@pytest.mark.parametrize("value", NOT_CANONICAL, ids=NOT_CANONICAL_IDS)
def test_each_call_that_hands_kubo_a_cid_refuses_a_text_that_is_no_canonical_cid_before_it_asks(call, value):
    s, calls = storage(answer=Exception(f"IPFS API error: 500 - invalid path {value!r}: not pinned"))
    with pytest.raises(ValueError, match="is not a CID in canonical text; Kubo is not asked"):
        CALLS[call](s, value)
    assert calls == []


def test_pin_add_is_true_only_where_kubo_answered_without_an_error():
    s, calls = storage(connected=False)
    assert s.pin_add(CID) is False and calls == []
    s, calls = storage()
    assert s.pin_add(CID) is True and calls == [("pin/add", {"arg": CID})]
    for text in ("not pinned", "pinned indirectly", "context deadline exceeded"):
        s, calls = storage(answer=Exception(f"IPFS API error: 500 - {CID} {text}"))
        with pytest.raises(Exception, match=text):
            s.pin_add(CID)
        assert calls == [("pin/add", {"arg": CID})]


def test_pin_rm_is_true_where_kubo_removed_the_pin_or_answered_that_it_holds_none():
    s, calls = storage(connected=False)
    assert s.pin_rm(CID) is False and calls == []
    s, calls = storage()
    assert s.pin_rm(CID) is True and calls == [("pin/rm", {"arg": CID})]
    for text in ("not pinned or pinned indirectly", "is pinned indirectly under QmRoot"):
        s, _ = storage(answer=Exception(f"IPFS API error: 500 - {text}"))
        assert s.pin_rm(CID) is True
    s, _ = storage(answer=Exception("IPFS API error: 500 - context deadline exceeded"))
    with pytest.raises(Exception, match="context deadline exceeded"):
        s.pin_rm(CID)


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def replicating_node(agent, tmp_path, s):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("pin-answers")
    node.storage = s
    node.esr_progress = Cache(1000, str(tmp_path / "esr_progress.json"))
    node.ipfs_cache = ListCacheWithTimestamp(1000, tmp_path / "ipfs_cache.txt", logging.getLogger("pin-answers"))
    return node


def test_a_replicated_pin_not_asked_of_kubo_is_not_pinned_and_counts_no_attempt(agent, monkeypatch, tmp_path):
    s, calls = storage(connected=False)
    node = replicating_node(agent, tmp_path, s)
    monkeypatch.setattr(agent.HardwareInfoProvider, "get_free_storage", staticmethod(lambda: 1000))

    def pinned(cid):
        return node._EtnyPoXNode__repl_pin(cid, "protocol result", node._EtnyPoXNode__mirror_pin())
    node.esr_progress.add("repl_pin_attempts", {CID: 2})
    assert pinned(CID) is False
    assert calls == [] and node.esr_progress.get("repl_pin_attempts") == {CID: 2}
    other = utils.unixfs_cid(b"another object")
    assert pinned(other) is False
    assert node.esr_progress.get("repl_pin_attempts") == {CID: 2}
    s.api_up = True

    def kubo(command, params=None, **kwargs):
        calls.append((command, params))
        if command == "pin/ls":
            raise Exception(f"IPFS API error: 500 - path '{params['arg']}' is not pinned")
        if command == "files/stat":
            return {"Type": "file", "Size": 10}
        return SimpleNamespace(iter_lines=lambda: [json.dumps({"Pins": [CID]}).encode()], close=lambda: None)

    s._api_call = kubo
    assert pinned(CID) is True
    assert [(command, params["arg"]) for command, params in calls] == [
        ("pin/ls", CID), ("files/stat", f"/ipfs/{CID}"), ("pin/add", CID)]
    assert node.esr_progress.get("repl_pin_attempts") == {}
    assert node.ipfs_cache.get_values == [CID]


def test_an_intake_entry_whose_unpin_was_not_made_stays_in_the_ledger_until_kubo_answers(tmp_path):
    intake = PayloadIntake(str(tmp_path / "ledger.json"), "127.0.0.1:0", logging.getLogger("pin-answers"),
                           retention_seconds=0)
    answers = []
    contract = SimpleNamespace(caller=lambda: (_ for _ in ()).throw(Exception("no chain")))
    backend = NetworkBackend(contract, SimpleNamespace(pin_rm=lambda cid: answers.pop(0)),
                             logging.getLogger("pin-answers"))
    intake.backends["bloxberg_testnet"] = backend
    intake.ledger.add("bloxberg_testnet", 3, CID)
    time.sleep(0.01)
    answers.append(False)
    intake._release_expired()
    assert [entry["cid"] for _, entry in intake.ledger.items()] == [CID]
    answers.append(True)
    intake._release_expired()
    assert intake.ledger.items() == []
