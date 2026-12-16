"""A refusal ends the fetch, is said once, and leaves no pin of its own:
Storage.download_many makes no further attempt for a CID whose content the
node refuses, whatever `attempts` is, fetches nothing after it and raises
the refusal (ArchiveRefused, which carries the CID), which the fetch logged
once with the CID and its reason; where the fetch pinned the CID after Kubo
answered pin/ls that it was not pinned, the pin is removed (pin_rm), and a
pin that stood before the call is left. The Storage is
tar_answers.answering_storage; the same on Windows and on POSIX."""
import logging

import pytest

import utils
from tar_answers import CID, answering_storage, linked, place
from utils import ArchiveRefused

OTHER = utils.unixfs_cid(b"a file fetched after the refused tree")


def asking_storage(base, plain):
    s, calls = answering_storage(base, plain=plain, gateway=plain)
    asked, api_call = [], s._api_call

    def asking(command, params=None, **kwargs):
        asked.append(params["arg"])
        return api_call(command, params, **kwargs)

    s._api_call = asking
    return s, calls, asked


def test_a_refused_tree_with_five_attempts_is_asked_once_said_once_and_nothing_after_it_is_fetched(
        tmp_path, caplog):
    destination, sentinel, outside = place(tmp_path)
    s, calls, asked = asking_storage(destination.parent, linked(outside))
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ArchiveRefused) as refused:
        s.download_many([CID, OTHER], utils.DIRECTORY_KIND, attempts=5, delay=0)
    assert refused.value.cid == CID
    assert asked == [CID] and calls == []
    reason = str(refused.value)
    assert "is no regular file or directory" in reason
    lines = [record.getMessage() for record in caplog.records if CID in record.getMessage()
             and reason in record.getMessage()]
    assert lines == [f"{CID}: the node refuses this content: {reason}"]


def test_a_refusal_on_the_gateways_one_try_after_a_timed_out_get_is_said_once(tmp_path, caplog):
    destination, sentinel, outside = place(tmp_path)
    s, calls = answering_storage(destination.parent, plain=b"", gateway=linked(outside))

    def timed_out_get(data, out_path, kind, made, timed_out, deadline, limit):
        timed_out.add(data)
        raise TimeoutError("Kubo's get timed out")

    s._download_through_kubo = timed_out_get
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ArchiveRefused) as refused:
        s.download(CID, utils.DIRECTORY_KIND, timed_out=set())
    assert calls == [f"gateway {CID}?format=tar"]
    lines = [r.getMessage() for r in caplog.records if "the node refuses this content" in r.getMessage()]
    assert lines == [f"{CID}: the node refuses this content: {refused.value}"]


def test_a_fetch_that_fails_is_tried_again_and_ends_false(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    s, calls, asked = asking_storage(destination.parent, b"")
    s.gateway = None
    assert s.download_many([CID], utils.DIRECTORY_KIND, attempts=3, delay=0) is False
    # An empty body is a broken answer: no restart, no drain, no collection.
    assert asked == [CID] * 3 and calls == []


def test_a_refusal_on_the_gateways_road_after_kubo_pinned_the_cid_removes_that_pin(tmp_path):
    destination, sentinel, outside = place(tmp_path)
    # Kubo's answer is broken (an empty body); the gateway's archive holds a
    # link.
    s, calls = answering_storage(destination.parent, plain=b"", gateway=linked(outside))
    pins = []
    s.pin_state = lambda cid: False
    s._ensure_provider_path = lambda suspect=False: None
    s.pin_add_watched = lambda cid, timeout, watch, interval=10, stall=None, reported=None: pins.append(("add", cid))
    s.pin_rm = lambda cid: pins.append(("rm", cid)) or True
    with pytest.raises(ArchiveRefused):
        s.download(CID, utils.DIRECTORY_KIND)
    assert calls == [f"gateway {CID}?format=tar"]
    assert pins == [("add", CID), ("rm", CID)]


@pytest.mark.parametrize("pinned_before", [False, True], ids=["pinned by this call", "pinned before the call"])
def test_a_pin_this_call_made_is_removed_when_the_content_is_refused_and_one_that_stood_is_not(
        tmp_path, pinned_before):
    destination, sentinel, outside = place(tmp_path)
    s, calls, asked = asking_storage(destination.parent, linked(outside))
    pins = []
    s.pin_state = lambda cid: pinned_before
    s._ensure_provider_path = lambda suspect=False: None
    s.pin_add_watched = lambda cid, timeout, watch, interval=10, stall=None, reported=None: pins.append(("add", cid))
    s.pin_rm = lambda cid: pins.append(("rm", cid)) or True
    with pytest.raises(ArchiveRefused):
        s.download(CID, utils.DIRECTORY_KIND)
    assert pins == ([] if pinned_before else [("add", CID), ("rm", CID)])


def test_a_pin_whose_removal_is_not_done_is_logged(tmp_path, caplog):
    destination, sentinel, outside = place(tmp_path)
    s, calls, asked = asking_storage(destination.parent, linked(outside))
    s.pin_state = lambda cid: False
    s._ensure_provider_path = lambda suspect=False: None
    s.pin_add_watched = lambda cid, timeout, watch, interval=10, stall=None, reported=None: None
    s.pin_rm = lambda cid: False
    with pytest.raises(ArchiveRefused):
        s.download(CID, utils.DIRECTORY_KIND)
    assert f"{CID}: the pin this fetch made stays: no IPFS connection to remove it" in caplog.text
