"""The bounds of a get and what a fetch leaves in Kubo (utils.FetchLimit,
unpack_archive, Storage.stated_size, _hold_stated_size,
_download_through_kubo, download_many, fetch_of, _release_pin).

A get that does not end with its content gives back the bytes it counted.
The answer of a directory may hold its content's bound and the framing of
each member up to the members an unpack takes; an answer past its allowance
is refused by a text that names the archive. A bound marked `stated` holds
the size a root states (Kubo's files/stat of the root: CumulativeSize of a
directory, Size of a file). The swarm
pin made for a bounded get is ended once the bytes of the object's own DAG
Kubo holds pass the pin's allowance. A get ended at its bound in bytes
releases its pin and is not named in the pin cache. Driven on the Storage
of tar_answers over stand-ins of Kubo's API; the same on Windows and on
POSIX. The holds of trees and the watch over a streamed pin are
test_tree_holds'."""
import io

import pytest

import utils
from tar_answers import CID, LOGGER, answering_storage, archive, place


def tree_limit(bound, stated=False):
    return utils.FetchLimit(bound, f"its image tree (metadata1 field 1) holds more than {bound} bytes", stated)


def unpack(answer, destination, kind, limit):
    return utils.unpack_archive(iter(lambda: answer.read(1 << 16), b""), CID, str(destination), kind, LOGGER,
                                limit)


# ------------------------------------------------------------ the counts

def test_a_get_that_does_not_end_with_its_content_gives_back_what_it_counted(tmp_path):
    destination, _, _ = place(tmp_path)
    limit = tree_limit(1000)
    whole = archive((CID, "dir", None), (f"{CID}/f", "file", b"x" * 600)).getvalue()
    cut = whole[:512 * 4]
    with pytest.raises(utils.BrokenAnswer):
        unpack(io.BytesIO(cut), destination, utils.DIRECTORY_KIND, limit)
    assert limit.content == 0
    unpack(io.BytesIO(whole), destination, utils.DIRECTORY_KIND, limit)
    assert limit.content == 600


def test_a_bound_reached_keeps_its_count():
    limit = tree_limit(10)
    with pytest.raises(utils.BoundReached):
        with limit.attempt():
            limit.take(CID, 6)
            limit.take(CID, 6)
    assert limit.content == 6


def test_a_directorys_answer_may_hold_the_framing_of_each_member(tmp_path):
    destination, _, _ = place(tmp_path)
    members = [(CID, "dir", None)] + [(f"{CID}/f{i:02}", "file", b"y" * 100) for i in range(40)]
    answer = archive(*members)
    assert len(answer.getvalue()) > 4000 + utils.ARCHIVE_FRAMING_BYTES
    limit = tree_limit(4000)
    unpack(answer, destination, utils.DIRECTORY_KIND, limit)
    assert limit.content == 4000
    assert tree_limit(4000).answer_allowance(utils.DIRECTORY_KIND) == (
        4000 + utils.ARCHIVE_FRAMING_BYTES + utils.ARCHIVE_MAX_MEMBERS * utils.ARCHIVE_MEMBER_FRAMING_BYTES)


def test_an_answer_past_its_allowance_is_refused_by_a_text_that_names_the_archive(tmp_path):
    destination, _, _ = place(tmp_path)
    limit = utils.FetchLimit(10, "its code (metadata2 field 1) and input (metadata3 field 1) hold more than 10 "
                                 "bytes together")
    answer = io.BytesIO(b"\0" * (10 + utils.ARCHIVE_FRAMING_BYTES + 1))
    with pytest.raises(utils.BoundReached) as reached:
        utils.unpack_archive(iter([answer.read()]), CID, str(destination), utils.FILE_KIND, LOGGER, limit)
    assert str(reached.value) == (
        f"its code (metadata2 field 1) and input (metadata3 field 1) was sent as an archive longer than "
        f"{10 + utils.ARCHIVE_FRAMING_BYTES} bytes, what is left of its bound with the archive's framing")


# ------------------------------------------------------- the stated size

@pytest.mark.parametrize("stat, size", [({"Type": "directory", "CumulativeSize": 70, "Size": 0}, 70),
                                        ({"Type": "file", "CumulativeSize": 90, "Size": 50}, 50)])
def test_the_stated_size_is_the_cumulative_size_of_a_directory_and_the_size_of_a_file(tmp_path, stat, size):
    storage, _ = answering_storage(tmp_path)
    asked = []
    storage._api_call = lambda command, params=None, **kw: asked.append((command, params)) or stat
    assert storage.stated_size(CID) == size
    assert asked[0][0] == "files/stat" and asked[0][1]["arg"] == f"/ipfs/{CID}"


def test_a_tree_whose_root_states_more_than_its_bound_is_refused_before_its_get(tmp_path):
    storage, calls = answering_storage(tmp_path)
    asked = []
    storage._api_call = lambda command, params=None, **kw: asked.append(command) or {
        "Type": "directory", "CumulativeSize": 2 ** 31 + 1}
    with pytest.raises(utils.BoundReached) as reached:
        storage.download(CID, utils.DIRECTORY_KIND, limit=tree_limit(2 ** 31, stated=True))
    assert "states 2147483649 bytes at its root, more than 2147483648" in str(reached.value)
    assert asked == ["files/stat"]


def test_a_stated_bound_asks_no_gateway_where_no_kubo_is_connected(tmp_path):
    storage, calls = answering_storage(tmp_path)
    storage.connected = False
    storage.connect = lambda: False
    with pytest.raises(Exception, match="no IPFS connection to read the size its root states"):
        storage.download(CID, utils.DIRECTORY_KIND, limit=tree_limit(100, stated=True))
    assert not [call for call in calls if call.startswith("gateway")]


# ------------------------------------------------------------- the pins

def unpinned_storage(tmp_path, held):
    """A Storage whose Kubo holds nothing pinned, holds `held` bytes of the
    object's own DAG (local_size), and whose watched pin reports a block and
    then asks its watch once and ends where it answers a reason."""
    storage, calls = answering_storage(tmp_path)
    storage.pin_state = lambda cid: False
    storage._ensure_provider_path = lambda suspect=False: None
    storage.local_size = lambda cid, ends, most, known=None: calls.append("local_size") or held

    def pin_add_watched(cid, timeout, watch, interval=10, stall=None, reported=None):
        reported.set()
        why = watch()
        if why:
            raise utils.PinAborted(why)
        calls.append("pinned")

    storage.pin_add_watched = pin_add_watched
    return storage, calls


def test_a_swarm_pin_whose_own_bytes_pass_its_allowance_is_ended_at_the_bound(tmp_path):
    limit = tree_limit(1000)
    storage, calls = unpinned_storage(tmp_path, limit.pin_allowance() + 1)
    with pytest.raises(utils.BoundReached) as reached:
        storage._download_through_kubo(CID, str(tmp_path / CID), utils.DIRECTORY_KIND, set(), set(), None, limit)
    assert str(reached.value) == limit.refusal and "pinned" not in calls and "local_size" in calls
    assert limit.pin_allowance() == 1000 + 1000 // 64 + 1024 * 1024


def test_a_swarm_pin_within_its_allowance_lands(tmp_path):
    limit = tree_limit(1000)
    storage, calls = unpinned_storage(tmp_path, limit.pin_allowance())
    made = set()
    with pytest.raises(utils.BrokenAnswer):
        storage._download_through_kubo(CID, str(tmp_path / CID), utils.DIRECTORY_KIND, made, set(), None, limit)
    assert "pinned" in calls and made == {CID}


def fetching_storage(tmp_path, ending):
    """A Storage whose download pins the CID for its fetch and then raises
    `ending`; its removals of pins are appended to the calls."""
    storage, calls = answering_storage(tmp_path)

    def download(data, kind, made, timed_out, deadline, limit):
        made.add(data)
        raise ending

    storage.download = download
    storage.pin_rm = lambda cid: calls.append(f"pin_rm {cid}") or True
    return storage, calls


def test_a_get_ended_at_its_bound_releases_its_pin_and_is_not_named_in_the_pin_cache(tmp_path):
    storage, calls = fetching_storage(tmp_path, utils.BoundReached(CID, "its image tree holds more than 1 bytes"))
    with pytest.raises(utils.BoundReached):
        storage.download_many([CID], utils.DIRECTORY_KIND, limit=tree_limit(1))
    assert "cache.add" not in calls and f"pin_rm {CID}" in calls


def test_a_tree_fetch_its_deadline_ended_is_held_before_the_pin_it_made_is_released(tmp_path):
    storage, calls = fetching_storage(tmp_path, utils.DeadlinePassed("the fetch: the deadline passed"))
    storage.hold_tree = lambda cid: calls.append(f"hold_tree {cid}")
    with pytest.raises(utils.DeadlinePassed):
        storage.download_many([CID], utils.DIRECTORY_KIND)
    assert "cache.add" not in calls and calls[-2:] == [f"hold_tree {CID}", f"pin_rm {CID}"]
