"""A text from outside the agent in a log line (utils.shown): the repr() of
at most SHOWN_MAX_CHARACTERS of its characters, the whole at most that and
five characters, so that no line break, carriage return or other control
character of it reaches the line. Each text below holds a line break
followed by a line in the agent's own log form, a carriage return, an
escape character and 4,096 characters: the refused and the error texts of
a member's answer and the text of an exchange that gave no answer
(record_step); the body of a state.want object of the order's bucket
(order_rows.Wants, which reads a body within 128 bytes); a validator's
published IPFS multiaddr (cas_resolver.validator_ipfs_multiaddrs), held to
the form of verdict-word.json memberRecords.sessionFiles.rule as it is
published; a CAS's ENS name, its identity and a failed read of it
(cas_resolver.resolve_cas)."""
import logging
from types import SimpleNamespace

import pytest

import cas_resolver
import order_rows
import record_request
import utils
from litvm_spec import spec_json
from rows_net import Net
from test_json_bound import IDENTITY, Registry
from test_record_step import LOG as STEP_LOG
from test_record_step import MEMBERS, Stand, stored_main
from test_session_states import WANT, ticks

LINE = "\n2026-12-24 10:00:00,000 [INFO] [bloxberg_testnet_pox20] Record version 7: setRecord mined"
OUTSIDE = "x" + LINE + "\r\x1b[2J" + "y" * 4096
RAW = ("\n", "\r", "\x1b")
SHOWN_MOST = utils.SHOWN_MAX_CHARACTERS + 5
PEER = "12D3KooW" + "A" * 44


@pytest.fixture(autouse=True)
def own_process(monkeypatch):
    """A process that has passed over no published multiaddr."""
    monkeypatch.setattr(cas_resolver, "_passed_over_said", set())


def holds_none_raw(message):
    return not any(mark in message for mark in RAW) and "y" * (utils.SHOWN_MAX_CHARACTERS + 1) not in message


def test_a_text_is_shown_as_the_repr_of_its_first_characters_within_the_bound():
    form = utils.shown(OUTSIDE)
    assert len(form) <= SHOWN_MOST and holds_none_raw(form)
    assert form.startswith("'x\\n2026-12-24 10:00:00,000 [INFO]") and form.endswith("...")
    assert utils.shown("etny-other") == "'etny-other'" and utils.shown("") == "''"
    for text in ("\x1b" * 4096, "\u2028" * 4096, "\U0001f600\x00" * 4096, "'" * 4096):
        assert len(utils.shown(text)) <= SHOWN_MOST and "\u2028" not in utils.shown(text)
    exact = "z" * utils.SHOWN_MAX_CHARACTERS
    assert utils.shown(exact) == repr(exact) and utils.shown(exact + "z") == repr(exact) + "..."


def test_a_members_refused_and_error_texts_and_a_text_of_no_answer_are_shown(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=STEP_LOG.name)
    stand = Stand(tmp_path)
    stored_main(stand)
    stand.members.answers[MEMBERS[0]] = lambda body: (400, {"refused": OUTSIDE, "error": OUTSIDE})
    stand.members.answers[MEMBERS[1]] = lambda body: (400, {"refused": "form", "error": OUTSIDE})
    stand.members.answers[MEMBERS[2]] = lambda body: record_request.NoAnswer(OUTSIDE)
    stand.tick()
    lines = [r.getMessage() for r in caplog.records if r.name == STEP_LOG.name]
    assert all(holds_none_raw(line) for line in lines)
    (round_line,) = [line for line in lines if line.startswith("Record version 1 at set epoch 3: ")
                     and "gave no answer" in line]
    # Four seats, each its address, a few words and at most one text shown.
    assert len(round_line) <= len("Record version 1 at set epoch 3: ") + 4 * (42 + 30 + SHOWN_MOST)
    assert f"{MEMBERS[0]} refused {utils.shown(OUTSIDE)} (400)" in round_line
    assert f"{MEMBERS[2]} gave no answer ({utils.shown(OUTSIDE)})" in round_line
    (said_once,) = [line for line in lines if "refused the request as `form`" in line]
    assert said_once == (f"Record version 1: {MEMBERS[1]} refused the request as `form` ({utils.shown(OUTSIDE)}); it "
                         f"is not asked again for this request")


def test_the_body_of_a_want_is_shown_and_one_past_its_bound_is_not_read(tmp_path, caplog):
    net = Net(tmp_path)
    body = ("x" + LINE + "\r\x1b").encode()
    assert len(body) <= order_rows.WANT_BOUND < len(OUTSIDE)
    net.store.objects[WANT + "x"] = body
    net.store.objects[WANT + "y"] = OUTSIDE.encode()
    ticks(net, 3)
    lines = [r.getMessage() for r in caplog.records]
    assert all(holds_none_raw(line) for line in lines)
    assert [line for line in lines if "it asks for is left" in line] == [
        f"Order 7: the state {utils.shown(body.decode())} it asks for is left: no canonical CID"]


class Endpoints:
    """web3 as validator_ipfs_multiaddrs reads a ValidatorRegistry and its
    ValidatorIpfsEndpoints: one active validator publishing `multiaddrs`."""

    def __init__(self, multiaddrs):
        self.multiaddrs = multiaddrs
        self.eth = SimpleNamespace(contract=self.contract)

    @staticmethod
    def to_checksum_address(address):
        return address

    def contract(self, address, abi):
        calls = {"validatorCount": lambda: 1, "validatorSet": lambda index: "0x" + "0a" * 20,
                 "isValidator": lambda validator: True,
                 "ipfsMultiaddrsOf": lambda validator: [multiaddr.encode() for multiaddr in self.multiaddrs]}
        return SimpleNamespace(caller=lambda: SimpleNamespace(**calls))


def test_a_published_ipfs_multiaddr_outside_printable_ascii_is_passed_over_and_shown(caplog):
    caplog.set_level(logging.INFO)
    good = f"/ip4/198.51.100.7/tcp/4001/p2p/{PEER}"
    published = [f"/ip4/198.51.100.7/tcp/4001{OUTSIDE}/p2p/{PEER}", f"/dns4/m\u00e9.example/tcp/4001/p2p/{PEER}",
                 "/ip4/198.51.100.7/tcp/4001/p2p/" + "Q" * 300, good]
    found = cas_resolver.validator_ipfs_multiaddrs(Endpoints(published), "0xregistry", "0xendpoints",
                                                   logging.getLogger("outside"))
    assert found == [good]
    lines = [r.getMessage() for r in caplog.records if r.name == "outside"]
    assert len(lines) == 3 and all(holds_none_raw(line) and len(line) <= 160 + SHOWN_MOST for line in lines)


def published(multiaddrs, caplog):
    """(the multiaddrs validator_ipfs_multiaddrs takes of one validator
    publishing `multiaddrs`, the lines it says)."""
    caplog.clear()
    found = cas_resolver.validator_ipfs_multiaddrs(Endpoints(multiaddrs), "0xregistry", "0xendpoints",
                                                   logging.getLogger("outside"))
    return found, [r.getMessage() for r in caplog.records if r.name == "outside"]


def test_a_published_ipfs_multiaddr_that_is_passed_over_is_said_once_for_each_validator_and_text(caplog):
    caplog.set_level(logging.INFO)
    good, other = (f"/ip4/198.51.100.{at}/tcp/4001/p2p/{PEER}" for at in (7, 8))
    for look in range(3):
        found, lines = published([good + " ", good, "no multiaddr"], caplog)
        assert found == [good] and [line.split(" publishes ")[1] for line in lines] == [
            f"{text}, which is no multiaddr of at most 256 printable characters; skipped"
            for text in (utils.shown(good + " "), "'no multiaddr'") if look == 0]
    found, lines = published([good + " ", f"/p2p/{PEER}", other], caplog)
    assert found == [other] and len(lines) == 1 and lines[0].endswith(
        f"publishes '/p2p/{PEER}', which does not end in /p2p/<peer id> after a transport; skipped")
    of_another = Endpoints([good + " "])
    contract = of_another.contract

    def second(address, abi):
        held = contract(address, abi).caller()
        held.validatorSet = lambda index: "0x" + "0b" * 20
        return SimpleNamespace(caller=lambda: held)
    of_another.eth = SimpleNamespace(contract=second)
    caplog.clear()
    assert cas_resolver.validator_ipfs_multiaddrs(of_another, "0xregistry", "0xendpoints",
                                                  logging.getLogger("outside")) == []
    assert len([r for r in caplog.records if r.name == "outside"]) == 1


def test_a_published_ipfs_multiaddr_is_held_to_the_form_as_it_is_published(caplog):
    """White space at an entry's ends is not taken off: such an entry is
    passed over and shown, as /p2p/<peer id> with no transport before it
    is."""
    caplog.set_level(logging.INFO)
    good = f"/ip4/198.51.100.7/tcp/4001/p2p/{PEER}"
    for entry in (good + " ", " " + good, good + "\n", "\n" + good, f"/p2p/{PEER}"):
        found, lines = published([entry, good], caplog)
        assert found == [good], repr(entry)
        assert len(lines) == 1 and utils.shown(entry) in lines[0] and holds_none_raw(lines[0])


def test_of_one_validators_entry_the_first_eight_of_the_form_are_taken_in_the_order_published(caplog):
    rule = spec_json("verdict-word.json")["memberRecords"]["sessionFiles"]["rule"]
    assert "of one member's entry at most the first 8 of that form, in the order published" in rule
    twelve = [f"/ip4/198.51.100.{n}/tcp/4001/p2p/{PEER}" for n in range(1, 13)]
    found, lines = published(twelve, caplog)
    assert found == twelve[:8] and len(found) == cas_resolver.IPFS_MULTIADDRS_TAKEN and lines == []
    found, lines = published(twelve[:3] + [f"/p2p/{PEER}"] + twelve[3:] + [" "], caplog)
    assert found == twelve[:8] and len(lines) == 1


def test_a_published_ipfs_multiaddr_ends_in_a_peer_id_after_its_last_p2p_and_holds_at_most_256_characters(caplog):
    caplog.set_level(logging.INFO)
    base = "/ip4/198.51.100.7/tcp/4001/p2p/"
    found, lines = published([base, f"{base}{PEER}/"], caplog)
    assert found == [] and len(lines) == 2
    longest = base + "Q" * (256 - len(base))
    found, lines = published([longest, longest + "Q"], caplog)
    assert len(longest) == 256 and found == [longest] and len(lines) == 1
    relayed = f"/ip4/198.51.100.7/tcp/4001/p2p/{PEER}/p2p-circuit/p2p/{PEER[::-1]}"
    assert published([relayed], caplog)[0] == [relayed]


def test_the_specifications_sentence_of_a_published_ipfs_multiaddr():
    rule = spec_json("verdict-word.json")["memberRecords"]["sessionFiles"]["rule"]
    assert "A member takes a published IPFS multiaddr where it is 1 to 256 characters of printable ASCII " \
           "(0x21 to 0x7e), the first a slash, ending in /p2p/<peer id> after a transport" in rule


class Named(Registry):
    """Registry whose validator names the ENS name `name` and publishes
    `multiaddrs`."""

    def __init__(self, multiaddrs, name):
        super().__init__(multiaddrs)
        self.name = name

    def contract(self, address, abi):
        calls = dict(vars(super().contract(address, abi).caller()), ensNamesOf=lambda validator: [self.name.encode()])
        return SimpleNamespace(caller=lambda: SimpleNamespace(**calls))


def test_a_cas_ens_name_identity_and_failed_read_are_shown(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger="outside-cas")

    def fetch(host, timeout, rest_port):
        if host == "198.51.100.1":
            raise ValueError(OUTSIDE)
        return dict(IDENTITY, address=OUTSIDE)
    monkeypatch.setattr(cas_resolver, "_fetch_identity", fetch)
    selection = cas_resolver.resolve_cas(Named(["/ip4/198.51.100.1/tcp/19765", "/ip4/198.51.100.2/tcp/19765"], OUTSIDE),
                                         "0xregistry", logging.getLogger("outside-cas"), start_at=0)
    assert selection is None
    lines = [r.getMessage() for r in caplog.records if r.name == "outside-cas"]
    assert all(holds_none_raw(line) and len(line) <= 160 + 2 * SHOWN_MOST for line in lines)
    assert any(utils.shown(OUTSIDE) in line and "ENS" in line for line in lines)
    assert any(f"did not answer ({utils.shown(OUTSIDE)})" in line for line in lines)
    assert any("FAILED attestation: 'endpoint speaks for x\\n2026-12-24 10:00:00,000 [info]" in line for line in lines)
