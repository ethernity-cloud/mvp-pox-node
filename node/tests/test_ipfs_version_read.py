"""Storage._check_and_upgrade_ipfs_version: a daemon that does not answer
its version, or answers one that is no version of digits and dots
(utils.KUBO_VERSION_TEXT), has no version: no upgrade of the IPFS program is
started from it and nothing of the daemon's repository is removed; the node
goes on with the handle not connected, as for any daemon that does not
answer. A version
read below the required one is upgraded. utils.download_within: the
download of Kubo's release archive for an upgrade ends at its time limit
and leaves no file. Driven on a Storage built without __init__, with
stand-ins for Kubo's API, systemctl and the network; what these tests show
is the same on Windows and on POSIX."""
import io
import logging
from types import SimpleNamespace

import pytest

import utils
from utils import Storage

LOGGER = logging.getLogger("version-read")


def checking_storage(monkeypatch, versions):
    """(Storage, ran): a Storage whose version answers are `versions` in
    order (None for one not read), whose systemctl commands are recorded in
    `ran`, and whose upgrade, removals and download fail the test."""
    ran = []
    s = Storage.__new__(Storage)
    s.logger = LOGGER
    s.kubo_version = "0.43.1"
    s.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    s.connected = True
    s.get_version = lambda: versions.pop(0) if versions else None
    s.run_systemctl = lambda *command: ran.append(list(command))
    s._perform_ipfs_upgrade = lambda: ran.append(["upgrade"])
    monkeypatch.setattr(utils.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(utils, "shutil", SimpleNamespace(rmtree=lambda *args, **kwargs: pytest.fail("no removal")))
    monkeypatch.setattr(utils, "download_within", lambda *args: pytest.fail("no download"))
    return s, ran


def test_a_daemon_that_never_answers_its_version_is_started_and_not_upgraded_and_nothing_is_removed(monkeypatch):
    s, ran = checking_storage(monkeypatch, [])
    s._check_and_upgrade_ipfs_version()
    assert ran == [["start", "ipfs"]]
    assert s.connected is False
    assert utils.upgrade_lock.acquire(blocking=False)
    utils.upgrade_lock.release()


def test_a_version_that_is_not_read_after_the_start_starts_no_upgrade(monkeypatch):
    s, ran = checking_storage(monkeypatch, ["0.20.0"])
    s._check_and_upgrade_ipfs_version()
    assert ran == [["start", "ipfs"]] and s.connected is False


@pytest.mark.parametrize("answer", ["0.43.1-rc1", "v0.43.1", "0.43.1\n", " 0.43.1", "", "0.43.x", "0..43",
                                    "\N{ARABIC-INDIC DIGIT ZERO}.43.1", 43, 0.43, ["0.43.1"], {"Version": "0.43.1"}],
                         ids=["a suffix", "a v", "a line feed", "a space", "empty", "a letter", "an empty number",
                              "a digit outside ASCII", "an integer", "a float", "a list", "an object"])
def test_a_version_answer_that_is_no_version_of_digits_and_dots_is_a_version_not_read(monkeypatch, answer):
    """Every answer is the same: the daemon is started and nothing is
    upgraded, as for a daemon that does not answer."""
    s, ran = checking_storage(monkeypatch, [answer] * 20)
    s._check_and_upgrade_ipfs_version()
    assert ran == [["start", "ipfs"]] and s.connected is False


def test_the_first_answer_that_is_a_version_of_digits_and_dots_is_taken(monkeypatch):
    s, ran = checking_storage(monkeypatch, ["0.43.1-dev", None, "0.43.1"])
    assert s._get_ipfs_version_with_retries() == "0.43.1"
    assert ran == []


def test_a_version_read_below_the_required_one_is_upgraded(monkeypatch):
    s, ran = checking_storage(monkeypatch, ["0.20.0", "0.20.0", "0.43.1"])
    s.ipfs_version_cache = SimpleNamespace(add=lambda key, value: None)
    s._check_and_upgrade_ipfs_version()
    assert ran == [["start", "ipfs"], ["upgrade"]]


class Body(io.BytesIO):
    """A response body that gives at most 4 bytes to each read1, as one read
    of a socket gives what has arrived; each read1 moves `clock` by `step`.
    Its read, which waits for as many bytes as it is asked, fails the
    test."""

    def __init__(self, data, clock, step):
        super().__init__(data)
        self.clock, self.step = clock, step

    def read1(self, size=-1):
        self.clock[0] += self.step
        return super().read(min(size, 4))

    def read(self, size=-1):
        pytest.fail("download_within read the body with a read that waits for a whole block")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_download_within_its_bounds_writes_the_body(monkeypatch, tmp_path):
    clock, opened = [0.0], []

    def urlopen(url, timeout):
        opened.append((url, timeout))
        return Body(b"the release archive", clock, 1.0)

    monkeypatch.setattr(utils.urllib.request, "urlopen", urlopen)
    utils.download_within("https://dist.example/kubo.tar.gz", str(tmp_path / "kubo.tar.gz"), 60, 900,
                          now=lambda: clock[0])
    assert (tmp_path / "kubo.tar.gz").read_bytes() == b"the release archive"
    assert opened == [("https://dist.example/kubo.tar.gz", 60)]


def test_a_download_past_its_whole_bound_ends_and_leaves_no_file(monkeypatch, tmp_path):
    clock = [0.0]
    monkeypatch.setattr(utils.urllib.request, "urlopen",
                        lambda url, timeout: Body(b"x" * 400, clock, 100.0))
    with pytest.raises(TimeoutError):
        utils.download_within("https://dist.example/kubo.tar.gz", str(tmp_path / "kubo.tar.gz"), 60, 900,
                              now=lambda: clock[0])
    assert not (tmp_path / "kubo.tar.gz").exists()


def test_a_body_that_gives_a_few_bytes_a_read_is_ended_at_the_first_read_past_the_whole_bound(monkeypatch, tmp_path):
    """Each read of the socket gives 4 bytes of a 1 MiB body and takes 59 s,
    under the read's own 60 s: the whole bound of 900 s is read before each
    read, so the download ends before its 17th read, at 944 s, not at the
    end of a 1 MiB block."""
    clock, reads = [0.0], []

    class Trickle(Body):
        def read1(self, size=-1):
            reads.append(size)
            return super().read1(size)

    monkeypatch.setattr(utils.urllib.request, "urlopen", lambda url, timeout: Trickle(b"x" * (1 << 20), clock, 59.0))
    with pytest.raises(TimeoutError):
        utils.download_within("https://dist.example/kubo.tar.gz", str(tmp_path / "kubo.tar.gz"), 60, 900,
                              now=lambda: clock[0])
    assert len(reads) == 16 and clock[0] == 16 * 59.0
    assert not (tmp_path / "kubo.tar.gz").exists()


def test_a_download_whose_read_raises_leaves_no_file(monkeypatch, tmp_path):
    class Stalled(Body):
        def read1(self, size=-1):
            raise TimeoutError("the read timed out")

    monkeypatch.setattr(utils.urllib.request, "urlopen", lambda url, timeout: Stalled(b"", [0.0], 0))
    with pytest.raises(TimeoutError):
        utils.download_within("https://dist.example/kubo.tar.gz", str(tmp_path / "kubo.tar.gz"), 60, 900)
    assert not (tmp_path / "kubo.tar.gz").exists()
