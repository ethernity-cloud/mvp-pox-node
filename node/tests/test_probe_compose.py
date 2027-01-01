"""The memory probe's own compose file. The probe's published compose, the
compose the image registry holds for ecld-probe-<g>g (etny-nodenithy
v3/run/docker-compose-probe-final.yml at PROBE_COMPOSE_COMMIT, read with
`git show` from a checkout of that repository: ETNY_NODENITHY, else the
first etny-nodenithy beside this repository or beside a directory above it;
skipped without one), rendered as its render_probe_compose.sh renders it,
holds the services las and etny-trustedzone alone and is in the agent's
compose form (compose_form.compose_values), and so is PROBE_TEXT, a compose
of its form; neither holds a setting for EDMM or a memory limit, which the
form refuses. The file the agent writes from it for the probe of a size
(compose_form.compose_file_text) gives etny-trustedzone alone
SCONE_EDMM_MODE=disable after its environment and the memory limit of the
size and 2 GiB under deploy.resources.limits.memory; an order's and an
integration test's file hold neither. Compose v1 runs the probe's file with
--compatibility, Compose v2 as it stands, and neither runs any other file
so (etny-node.py __enclave_compose); docker-compose's commands go to
stand-ins."""
import importlib.util
import logging
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import compose_form
import utils
from store_standin import ORDER_STORE, PROBE_STORE

NODE = Path(__file__).resolve().parents[1]
REPOSITORY = NODE.parent
NODENITHY_ENV = "ETNY_NODENITHY"
# The commit of etny-nodenithy whose published probe compose the test reads.
PROBE_COMPOSE_COMMIT = "5c735f1"
PUBLISHED = "v3/run/docker-compose-probe-final.yml"
# What render_probe_compose.sh fills: the size's session, the heap its image
# is signed with (the size and one GiB) and the network's CAS.
SESSION = "etny-nodenithy-testnet-pox20-probe-{size}g-v3-0.0.0"
CAS = "cas.invalid:18765"
COMMAND = ["/usr/local/bin/node", "--jitless", "--disable-sigusr1",
           "--openssl-config=/etny-probe/fixed-start/openssl.cnf", "/etny-probe/probe.js"]
# A probe's compose of the published form, filled for the size {size}.
PROBE_TEXT = """version: '3.2'
services:
  las:
    container_name: las
    privileged: true
    image: localhost:5000/etny-las
    entrypoint: "/las_entrypoint.sh"
    command: "/usr/local/bin/las -a 0.0.0.0"
    networks:
      - ethernity
    devices:
      - "/dev/sgx_enclave:/dev/sgx_enclave"
    restart: on-failure
    ports:
      - target: 18766
        published: 18766
        protocol: tcp
        mode: host
  etny-trustedzone:
    container_name: etny-trustedzone
    privileged: true
    image: localhost:5000/etny-trustedzone
    entrypoint: ""
    command: [ "/usr/local/bin/node", "--jitless", "--disable-sigusr1", "--openssl-config=/etny-probe/fixed-start/openssl.cnf", "/etny-probe/probe.js" ]
    environment:
      - SCONE_CAS_ADDR=__CAS_ADDR__
      - SCONE_LAS_ADDR=las
      - SCONE_CONFIG_ID=__PROBE_SESSION__/application
      - SCONE_HEAP=__PROBE_HEAP__
      - SCONE_QUEUES=${ETNY_SCONE_QUEUES:-4}
      - SCONE_LOG=DEBUG
      - SCONE_ALLOW_DLOPEN=1
      - SCONE_EXTENSIONS_PATH=/lib/libbinary-fs.so
    restart: on-failure
    networks:
      - ethernity
    devices:
      - "/dev/sgx_enclave:/dev/sgx_enclave"
    depends_on:
      - las
networks:
  ethernity:
    external: true
"""
SIZES = (1, 2, 4, 8)
# The SGX device nodes of the host the files are written for.
HOST = [compose_form.SGX_ENCLAVE, compose_form.SGX_PROVISION]


def nodenithy_checkout():
    """ETNY_NODENITHY, else the first etny-nodenithy beside this repository
    or beside a directory above it; None where none holds a .git."""
    candidates = [Path(os.environ[NODENITHY_ENV]).resolve()] if os.environ.get(NODENITHY_ENV) else []
    candidates += [base.parent / "etny-nodenithy" for base in [REPOSITORY] + list(REPOSITORY.parents)]
    return next((c for c in candidates if (c / ".git").exists()), None)


def published():
    """The published probe compose's text at PROBE_COMPOSE_COMMIT; the test
    skips where no checkout holds it."""
    checkout = nodenithy_checkout()
    shown = None if checkout is None else subprocess.run(
        ["git", "-C", str(checkout), "show", f"{PROBE_COMPOSE_COMMIT}:{PUBLISHED}"], capture_output=True)
    if shown is None or shown.returncode != 0:
        pytest.skip(f"no checkout of etny-nodenithy holds {PROBE_COMPOSE_COMMIT} ({NODENITHY_ENV})")
    return shown.stdout.decode("utf-8")


def rendered(template, size):
    """`template` with the tokens render_probe_compose.sh fills, for the
    probe of `size` GiB."""
    return (template.replace("__PROBE_SESSION__", SESSION.format(size=size))
            .replace("__PROBE_HEAP__", f"{size + 1}G").replace("__CAS_ADDR__", CAS))


def sections(text):
    """{service: the lines of its block} of a file compose_file_text wrote."""
    found, service = {}, None
    for line in text.splitlines():
        if line.startswith("  ") and not line.startswith("   ") and line.endswith(":") and service != "networks":
            service = line.strip()[:-1]
            found[service] = []
        elif not line.startswith(" "):
            service = "networks" if line == "networks:" else None
        elif service in found:
            found[service].append(line)
    return found


@pytest.mark.parametrize("source", ["published", "PROBE_TEXT"])
def test_the_probes_compose_is_in_the_form_and_holds_no_edmm_setting_and_no_memory_limit(source):
    template = published() if source == "published" else PROBE_TEXT
    values, refusal = compose_form.compose_values(rendered(template, 2).encode())
    assert refusal is None
    assert list(values.services) == [compose_form.LAS, compose_form.TRUSTEDZONE]
    trustedzone = values.services[compose_form.TRUSTEDZONE]
    assert list(trustedzone.command) == COMMAND
    assert dict(trustedzone.environment)["SCONE_HEAP"] == "3G"
    assert dict(trustedzone.environment)["SCONE_CONFIG_ID"] == f"{SESSION.format(size=2)}/application"
    assert "SCONE_EDMM_MODE" not in dict(trustedzone.environment)
    # The form has no place for either: a memory limit and an EDMM setting
    # are refused.
    limited = rendered(template, 2).replace("    restart: on-failure\n    networks:\n      - ethernity\n    devices:\n"
                                            '      - "/dev/sgx_enclave:/dev/sgx_enclave"\n    depends_on:',
                                            "    mem_limit: 4g\n    restart: on-failure\n    networks:\n"
                                            "      - ethernity\n    devices:\n"
                                            '      - "/dev/sgx_enclave:/dev/sgx_enclave"\n    depends_on:')
    assert limited != rendered(template, 2)
    assert compose_form.compose_values(limited.encode())[1].rule == "service-key"
    edmm = rendered(template, 2).replace("      - SCONE_LOG=DEBUG\n", "      - SCONE_LOG=DEBUG\n"
                                                                 "      - SCONE_EDMM_MODE=disable\n")
    assert compose_form.compose_values(edmm.encode())[1].rule == "environment"


@pytest.mark.parametrize("size", SIZES)
def test_the_file_of_the_probe_of_a_size_holds_edmm_off_and_its_memory_limit_for_the_trustedzone_alone(size):
    values, _ = compose_form.compose_values(rendered(PROBE_TEXT, size).encode())
    text = compose_form.compose_file_text(values, 8, HOST, CAS, size)
    blocks = sections(text)
    trustedzone, las = blocks[compose_form.TRUSTEDZONE], blocks[compose_form.LAS]
    environment = trustedzone[trustedzone.index("    environment:") + 1:trustedzone.index("    restart: on-failure:20")]
    assert environment[-1] == '      - "SCONE_EDMM_MODE=disable"'
    assert f'      - "SCONE_HEAP={size + 1}G"' in environment
    assert trustedzone[-4:] == ["    deploy:", "      resources:", "        limits:",
                                f"          memory: {size + 2}G"]
    assert compose_form.probe_memory_limit(size) == f"{size + 2}G"
    assert not any("EDMM" in line or "deploy" in line or "memory" in line for line in las)
    assert text.count("SCONE_EDMM_MODE") == 1 and text.count("deploy:") == 1


def test_the_file_of_the_published_probe_holds_edmm_off_and_its_memory_limit():
    values, _ = compose_form.compose_values(rendered(published(), 8).encode())
    trustedzone = sections(compose_form.compose_file_text(values, 8, HOST, CAS, 8))[compose_form.TRUSTEDZONE]
    assert '      - "SCONE_EDMM_MODE=disable"' in trustedzone and "          memory: 10G" in trustedzone


def test_an_orders_and_a_tests_file_hold_neither():
    values, _ = compose_form.compose_values(rendered(PROBE_TEXT, 2).encode())
    for text in (compose_form.compose_file_text(values, 8, HOST, CAS),
                 compose_form.compose_file_text(values, 8, HOST)):
        assert "EDMM" not in text and "deploy" not in text and "memory" not in text


@pytest.mark.parametrize("size", [0, -1, True, "2", 2.0])
def test_the_writer_refuses_a_probe_size_that_is_no_whole_number_of_at_least_one(size):
    values, _ = compose_form.compose_values(rendered(PROBE_TEXT, 2).encode())
    with pytest.raises(ValueError, match="is no probe size in GiB"):
        compose_form.compose_file_text(values, 8, HOST, CAS, size)


@pytest.mark.parametrize("version, v1", [("1.25.5", True), ("1.29.2", True), ("v2.24.5", False), ("2.0.0", False),
                                         ("5.6.1", False), ("10.1.0", False), (None, False), ("", False)])
def test_compose_v1_is_a_version_whose_first_number_is_1(version, v1):
    assert utils.compose_v1(version) is v1


@pytest.fixture(scope="module")
def agent():
    spec = importlib.util.spec_from_file_location("etny_node_probe_compose", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


V1 = utils.ComposeUp("1.25.5", ("--no-build",), False)
V2 = utils.ComposeUp("v2.24.5", ("--pull", "never", "--no-build"), True)


@pytest.mark.parametrize("compose_up, probe_size, compatibility", [
    (V1, 2, True), (V2, 2, False), (V1, None, False), (V2, None, False)],
    ids=["v1 probe", "v2 probe", "v1 order", "v2 order"])
def test_compose_v1_runs_the_probes_file_with_compatibility_and_v2_as_it_stands(agent, monkeypatch, tmp_path,
                                                                                 compose_up, probe_size,
                                                                                 compatibility):
    ran = []
    monkeypatch.setattr(agent, "_compose_up", compose_up)
    monkeypatch.setattr(agent, "run_subprocess_bounded", lambda args, timeout: (ran.append(args) or 0, ""))
    monkeypatch.setattr(agent, "run_subprocess_status",
                        lambda args, timeout, logger, env=None: (ran.append(args) or 0, ""))
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("probe-compose")
    node.cache_config = SimpleNamespace(base_path=tmp_path)
    node._EtnyPoXNode__number_of_cpus = 8
    node._EtnyPoXNode__enclave_compose_env = lambda: {}
    values, _ = compose_form.compose_values(rendered(PROBE_TEXT, 2).encode())
    order = "probe_2" if probe_size else 7
    node._EtnyPoXNode__write_order_compose(order, values, PROBE_STORE if probe_size else ORDER_STORE,
                                           resolve=lambda: None, probe_size=probe_size)
    written = Path(node.order_docker_compose_file).read_text()
    assert ("memory: 4G" in written) is bool(probe_size)
    services = [compose_form.LAS, compose_form.TRUSTEDZONE]
    node._EtnyPoXNode__enclave_up_run(services, time.monotonic() + 60, "the enclave containers did not start")
    command = ["docker-compose", *(["--compatibility"] if compatibility else []), "-p", "etny-enclave",
               "-f", node.order_docker_compose_file, "up", "-d", *compose_up.options, *services]
    assert ran[-1] == command
