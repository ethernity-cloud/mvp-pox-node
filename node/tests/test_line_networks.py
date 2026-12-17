"""The networks this agent runs and the PoX it binds on each. A handle binds
its network's PoX first (EtnyPoXNode.__bind_pox): on a PoX that is not the
release's (pox20.NotRelease) it raises before any other read and before any
send, and process_network says so in one line that names the network and
the answer, sends nothing and reads the PoX again every UNBOUND_READ_SECONDS
while the other networks go on; the same answer is said once, another one
again. A network without a CONTRACT_ADDRESS asks the chain nothing. A
--network word that names no network of the table is passed over with one
line that names it and says which networks this line runs and that the 3.8
line runs the PoX 1.0 ones; the other networks go on, and with none left the
process ends with code 0."""
import importlib.util
import logging
import os
import runpy
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
import pox20

NODE = Path(__file__).resolve().parents[1]
ADDRESS = "0x" + "11" * 20
POX = "0x" + "ee" * 20


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node_line", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Function:
    def __init__(self, name, answer, calls):
        self.name, self.answer, self.calls = name, answer, calls

    def __call__(self, *args):
        return self

    def call(self, *args, **kwargs):
        self.calls.append(self.name)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


class Chain:
    """A chain whose PoX answers VERSION() `version`; every call is
    recorded, and every other read or any send raises."""

    def __init__(self, version):
        self.calls = []
        chain = self

        class Functions:
            def __getattr__(self, name):
                if name == "VERSION":
                    return Function(name, version, chain.calls)
                return Function(name, AssertionError(f"{name} read"), chain.calls)

        class Contract:
            def __init__(self, address, abi=None):
                self.address = address
                self.functions = Functions()

        def refused(name):
            def call(*args, **kwargs):
                chain.calls.append(name)
                raise AssertionError(f"{name} asked")
            return call

        def code(address):
            chain.calls.append("get_code")
            return b"\x60\x80"

        self.eth = SimpleNamespace(contract=Contract, get_code=code, get_balance=refused("get_balance"),
                                   get_transaction_count=refused("get_transaction_count"),
                                   send_raw_transaction=refused("send_raw_transaction"))
        self.middleware_onion = SimpleNamespace(inject=lambda *args, **kwargs: None)

    def __call__(self, provider):
        return self

    @staticmethod
    def HTTPProvider(url, **kwargs):
        return url

    @staticmethod
    def to_checksum_address(address):
        return address


def network(contract_address=POX, name="bloxberg_testnet"):
    return SimpleNamespace(name=name, task_execution_price=1, rpc_url="http://rpc.invalid", middleware=None,
                           contract_address=contract_address, minimum_gas_at_start=0,
                           image_registry_contract_address=ADDRESS, heartbeat_contract_address=ADDRESS,
                           chain_id=8995, token_name="tETNY", trustedzone_images="t", integration_test_images="t")


def built(agent, monkeypatch, chain, net):
    """EtnyPoXNode(net) through __init__ on `chain`, with stand-ins for the
    arguments and the key alone."""
    monkeypatch.setattr(agent.EtnyPoXNode, "parse_arguments", lambda node, arguments, parser: None)
    monkeypatch.setattr(agent, "Web3", chain)
    monkeypatch.setattr(agent, "retry", lambda fn, *args, **kwargs: (True, fn(*args)))
    monkeypatch.setattr(agent.Account, "from_key", staticmethod(lambda key: SimpleNamespace(address=ADDRESS)))
    return agent.EtnyPoXNode(net)


@pytest.mark.parametrize("version", ["1.2", "1.0", "2.1"])
def test_a_handle_on_another_pox_raises_before_any_other_read_and_sends_nothing(agent, monkeypatch, version):
    chain = Chain(version)
    with pytest.raises(pox20.NotRelease) as refused:
        built(agent, monkeypatch, chain, network())
    assert f"answers VERSION() {version!r}" in str(refused.value)
    assert chain.calls == ["get_code", "VERSION"]


def test_a_network_without_a_contract_address_asks_the_chain_nothing(agent, monkeypatch):
    chain = Chain("2.0")
    with pytest.raises(pox20.NotRelease) as refused:
        built(agent, monkeypatch, chain, network(contract_address=""))
    assert "networks.ini holds no CONTRACT_ADDRESS" in str(refused.value)
    assert chain.calls == []


def test_process_network_says_the_answer_once_sends_nothing_and_reads_again_every_ten_minutes(
        agent, monkeypatch, caplog):
    answers = iter(["answers VERSION() '1.2', not \"2.0\""] * 3 + ["holds no code"])
    waits = []

    def handle(net):
        raise pox20.NotRelease(next(answers))

    def wait(seconds):
        waits.append(seconds)
        return len(waits) == 4

    monkeypatch.setattr(agent, "EtnyPoXNode", handle)
    monkeypatch.setattr(agent.stop_event, "wait", wait)
    caplog.set_level(logging.WARNING)
    net = network(name="polygon_amoy")
    agent.process_network(net)
    assert waits == [agent.UNBOUND_READ_SECONDS] * 4 == [600] * 4
    lines = [m for m in caplog.messages if m.startswith("[polygon_amoy] The PoX")]
    assert lines == [f"[polygon_amoy] The PoX at {POX} answers VERSION() '1.2', not \"2.0\"; nothing is sent on this "
                     f"network, and its PoX is read again every 10 minutes",
                     f"[polygon_amoy] The PoX at {POX} holds no code; nothing is sent on this network, and its PoX "
                     f"is read again every 10 minutes"]


def test_a_network_without_its_pox_leaves_the_other_networks_going(agent, monkeypatch):
    other_ran = threading.Event()
    released = threading.Event()

    class Handle:
        def __init__(self, net):
            if net.name == "unbound":
                raise pox20.NotRelease("holds no code")
            self.net = net

        def cache_dp_requests(self):
            pass

        resume_pending_dp_requests = resume_available_dp_requests = cache_dp_requests

        def resume_processing(self):
            other_ran.set()

        def close(self):
            pass

    monkeypatch.setattr(agent, "EtnyPoXNode", Handle)
    monkeypatch.setattr(agent.stop_event, "wait", lambda seconds: released.wait(5))
    unbound = threading.Thread(target=agent.process_network, args=(network(name="unbound"),), daemon=True)
    unbound.start()
    agent.process_network(network(name="bound"))
    assert other_ran.is_set() and unbound.is_alive()
    released.set()
    unbound.join(5)


def selected(monkeypatch, words, caplog):
    monkeypatch.setattr(os, "environ", {})
    families = list(config.NETWORKS.keys())
    parser = config.parse_arguments(families)
    arguments, _ = parser.parse_known_args(["-k", "none", "-n", *words])
    caplog.set_level(logging.WARNING)
    return [n.name for n in config.parse_networks(arguments, parser, families)]


def test_a_word_that_names_no_network_is_passed_over_with_one_line_and_the_others_go_on(monkeypatch, caplog):
    names = selected(monkeypatch, ["bloxberg_testnet", "bloxberg_pox30"], caplog)
    assert names == ["bloxberg_testnet"]
    lines = [m for m in caplog.messages if "bloxberg_pox30" in m]
    assert lines == [config.not_held_line("bloxberg_pox30")]
    assert lines[0].startswith("bloxberg_pox30 is no network of this agent, which runs the PoX 2.0 networks (")
    assert "the 3.8 line of the agent runs the PoX 1.0 networks. bloxberg_pox30 is passed over" in lines[0]
    for name in config.available_networks():
        assert name in lines[0]


def test_with_no_network_left_the_process_ends_with_code_0(monkeypatch, caplog):
    monkeypatch.setattr(sys, "argv", ["etny-node.py", "-k", "none", "-n", "bloxberg_pox30", "polygon_pox30"])
    monkeypatch.setattr(os, "environ", {})
    caplog.set_level(logging.WARNING)
    with pytest.raises(SystemExit) as ended:
        runpy.run_path(str(NODE / "etny-node.py"), run_name="__main__")
    assert ended.value.code == 0
    assert [m for m in caplog.messages if "is passed over" in m] == [
        config.not_held_line("bloxberg_pox30"), config.not_held_line("polygon_pox30")]
    assert "No network of this agent is named; the agent ends" in caplog.messages
