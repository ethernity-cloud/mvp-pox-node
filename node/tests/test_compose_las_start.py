"""The LAS an order runs: every las service the agent writes starts as its
template starts it (compose_form.compose_file_text, LAS_ENTRYPOINT and
LAS_COMMAND), whatever the customer's las service sets; the tested LAS file
gives the LAS reference of a tested tree (utils.las_of_tested_tree); and
utils.candidate_las_names, the names whose tested LAS an order may run
(etny-node.py __run_integration_test, __start_enclave_environment)."""
import pytest

import compose_form
from utils import candidate_las_names, las_of_tested_tree

NETWORKS = "networks:\n  ethernity:\n    external: true\n"
TRUSTEDZONE = "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n"

# The las services the writers' composes hold: no start keys; the trustedzone
# templates' start; the Python SDK's plain start without the IPv4 bind; the
# pynithy templates' quoted bash start.
LAS_SERVICES = [
    "  las:\n    image: localhost:5000/etny-las\n",
    '  las:\n    image: localhost:5000/etny-las\n    entrypoint: "/las_entrypoint.sh"\n'
    '    command: "/usr/local/bin/las -a 0.0.0.0"\n',
    "  las:\n    image: localhost:5000/etny-las\n    entrypoint: /las_entrypoint.sh\n"
    "    command: bash -c '/las_entrypoint.sh && /usr/local/bin/las | tee /var/log/las.log'\n",
    '  las:\n    image: localhost:5000/etny-las\n    entrypoint: "/las_entrypoint.sh"\n'
    "    command: \"bash -c '/las_entrypoint.sh && /usr/local/bin/las | tee /var/log/las.log'\"\n",
    '  las:\n    image: localhost:5000/etny-las\n    entrypoint: ""\n    command: "/usr/local/bin/las"\n',
]


@pytest.mark.parametrize("las", LAS_SERVICES)
def test_every_las_service_starts_as_the_agents_template_starts_it(las):
    values, refusal = compose_form.compose_values(f"services:\n{las}{TRUSTEDZONE}{NETWORKS}".encode())
    assert refusal is None
    text = compose_form.compose_file_text(values, 8, [compose_form.SGX_ENCLAVE, compose_form.SGX_PROVISION])
    block = text.split("  las:\n", 1)[1].split("  etny-trustedzone:\n", 1)[0]
    assert '    entrypoint: "/las_entrypoint.sh"\n    command: "/usr/local/bin/las -a 0.0.0.0"\n' in block
    assert block.count("entrypoint:") == 1 and block.count("command:") == 1
    assert "tee" not in text


@pytest.mark.parametrize("content, reference", [
    (b"localhost:5000/etny-las:latest\n", "localhost:5000/etny-las:latest"),
    (b"  las:\n    container_name: las\n    image: localhost:5000/etny-las\n", "localhost:5000/etny-las:latest"),
    (b"", None), (b"\n  \n", None)],
    ids=["the agent's reference", "an earlier agent's las block", "empty", "white space"])
def test_the_tested_las_file_gives_the_las_reference_or_none(tmp_path, content, reference):
    path = tmp_path / "las-tested-etny-pynithy.yml"
    path.write_bytes(content)
    assert las_of_tested_tree(str(path)) == reference


def test_a_tested_las_file_that_is_not_read_raises(tmp_path):
    with pytest.raises(OSError):
        las_of_tested_tree(str(tmp_path / "absent.yml"))


def test_the_candidates_are_the_own_name_then_the_passed_of_its_requirement():
    requirements = {"etny-pynithy": "dcap", "etny-nodenithy": "dcap", "etny-pynithy-unsafe": "sgx"}
    passed = {"etny-pynithy": "QmA", "etny-pynithy-unsafe": "QmB"}
    assert candidate_las_names("etny-nodenithy", requirements, passed) == ["etny-nodenithy", "etny-pynithy"]
    assert candidate_las_names("etny-pynithy", requirements, passed) == ["etny-pynithy"]
    assert candidate_las_names("etny-pynithy-unsafe", requirements, passed) == ["etny-pynithy-unsafe"]
