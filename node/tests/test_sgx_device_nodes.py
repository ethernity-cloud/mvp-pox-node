"""The SGX device nodes of the host and the files the agent writes:
utils.held_device_nodes reads which of the nodes the host holds,
EtnyPoXNode.__init__ logs them, and __write_order_compose reads them at each
write, of an order's file, an integration test's and a memory probe's. The
host's nodes are stand-ins: no device of the machine is read. The same on
Windows and on POSIX."""
import importlib.util
import logging
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

import compose_form
import utils
from store_standin import ORDER_STORE, PROBE_STORE, TEST_STORE
from test_pin_cache_of_handles import network_of_handles

NODE = Path(__file__).resolve().parents[1]
COMPOSE = ("services:\n  las:\n    image: localhost:5000/etny-las\n"
           "  etny-trustedzone:\n    privileged: true\n    image: localhost:5000/etny-trustedzone\n"
           "networks:\n  ethernity:\n    external: true\n")
ENCLAVE = f'      - "{compose_form.SGX_ENCLAVE}:{compose_form.SGX_ENCLAVE}"\n'
PROVISION = f'      - "{compose_form.SGX_PROVISION}:{compose_form.SGX_PROVISION}"\n'


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def host(monkeypatch):
    """{path of compose_form.DEVICE_NODES: the st_mode os.stat answers for
    it}; a path it does not hold is absent. Every other path is the
    machine's own."""
    modes, real = {}, os.stat

    def answered(path, *args, **kwargs):
        if path in compose_form.DEVICE_NODES:
            if path not in modes:
                raise FileNotFoundError(2, "No such file or directory", path)
            return SimpleNamespace(st_mode=modes[path])
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", answered)
    return modes


def test_a_path_counts_where_its_stat_gives_a_character_device(host):
    assert utils.held_device_nodes(compose_form.DEVICE_NODES) == []
    host[compose_form.SGX_PROVISION] = stat.S_IFCHR | 0o660
    host[compose_form.SGX_ENCLAVE] = stat.S_IFCHR | 0o666
    assert utils.held_device_nodes(compose_form.DEVICE_NODES) == [compose_form.SGX_ENCLAVE, compose_form.SGX_PROVISION]
    for mode in (stat.S_IFREG | 0o644, stat.S_IFDIR | 0o755, stat.S_IFBLK | 0o660):
        host[compose_form.SGX_ENCLAVE] = mode
        assert utils.held_device_nodes(compose_form.DEVICE_NODES) == [compose_form.SGX_PROVISION]


@pytest.mark.parametrize("held, said", [
    ([compose_form.SGX_ENCLAVE, compose_form.SGX_PROVISION], "/dev/sgx_enclave, /dev/sgx_provision"),
    ([compose_form.ISGX], "/dev/isgx"),
    ([], "none of /dev/sgx_enclave, /dev/sgx_provision, /dev/isgx")])
def test_a_handles_start_names_the_nodes_the_host_holds(agent, monkeypatch, tmp_path, caplog, host, held, said):
    host.update({path: stat.S_IFCHR for path in held})
    caplog.set_level(logging.INFO)
    agent.EtnyPoXNode(network_of_handles(agent, monkeypatch, tmp_path), replication_only=True)
    assert [message for message in caplog.messages if "SGX device nodes" in message] == [
        f"[bloxberg_testnet] SGX device nodes of this host: {said}"]


@pytest.mark.parametrize("order_id, run, probe_size", [
    (7, ORDER_STORE, None), ("integration_test", TEST_STORE, None), ("probe_2", PROBE_STORE, 2)],
                         ids=["an order's file", "a test's file", "a probe's file"])
def test_each_write_reads_the_nodes_and_no_file_is_privileged(agent, tmp_path, host, order_id, run, probe_size):
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("nodes")
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    node._EtnyPoXNode__number_of_cpus = 8
    values, _ = compose_form.compose_values(COMPOSE.encode())

    def written():
        node._EtnyPoXNode__write_order_compose(order_id, values, run, resolve=lambda: None, probe_size=probe_size)
        text = Path(node.order_docker_compose_file).read_text()
        assert "privileged" not in text and ("SCONE_EDMM_MODE" in text) is bool(probe_size)
        return text

    assert "devices:" not in written()
    host[compose_form.SGX_ENCLAVE] = stat.S_IFCHR
    text = written()
    assert text.count(f"    devices:\n{ENCLAVE}") == 2 and PROVISION not in text
    host[compose_form.SGX_PROVISION] = stat.S_IFCHR
    text = written()
    las, trustedzone = text.split("  etny-trustedzone:\n")
    assert f"    devices:\n{ENCLAVE}{PROVISION}" in las and PROVISION not in trustedzone and ENCLAVE in trustedzone
    del host[compose_form.SGX_ENCLAVE], host[compose_form.SGX_PROVISION]
    host[compose_form.ISGX] = stat.S_IFCHR
    text = written()
    assert text.count('    devices:\n      - "/dev/isgx:/dev/isgx"\n') == 2 and "sgx_" not in text
