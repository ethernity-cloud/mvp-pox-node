"""The compose's reader and form (compose_form.compose_values), what an
order's file is written from (compose_form.order_values) and the file the
agent writes (compose_form.compose_file_text).

compose_form_cases.json is the table of cases of the compose's form: each
case's bytes and its answer, the values the agent takes or the first rule
that refuses it with its line. The tests run the function over every case:
every rule of compose_form.RULES is the first rule to refuse a case; each
pair of `neighbours`, a case refused at a line and a case the function
takes, differs in that line alone and in its answer, and each rule that
refuses a case at a line (14 of the 38) has such a pair; the other 24
(size, lines and the form's rules) refuse at line 0, and for them the tests
hold that the rule refuses a case first, and compare no neighbour. Its
value_cases hold, for each environment name, the command, the version, the
restart policies and the first character of a plain value, values the
function takes and values it refuses, at each bound of a pattern and one
past it and of characters outside a pattern's classes; the table also holds
the three writers' styles (the trustedzone templates, the JS SDK, the
Python SDK's sorted keys with CR LF line ends) and the pynithy indentation.
What these tests show is the same on Windows and on POSIX: the function
reads bytes."""
import base64
import json
from pathlib import Path

import pytest

import compose_form
import store_access

TABLE = json.loads((Path(__file__).resolve().parent / "compose_form_cases.json").read_text(encoding="utf-8"))


def case_bytes(case):
    """The bytes of the case `case`: its `base64`, or its `parts` ([text,
    times], each text UTF-8 encoded and repeated `times` times, in order),
    or its `text` UTF-8 encoded."""
    if "base64" in case:
        return base64.b64decode(case["base64"])
    if "parts" in case:
        return b"".join(text.encode("utf-8") * times for text, times in case["parts"])
    return case["text"].encode("utf-8")


def as_table(values):
    """The values `values` (ComposeValues) as the table writes them."""
    return {name: {"devices": service.devices, "ports": service.ports, "healthcheck": service.healthcheck,
                   "entrypoint": service.entrypoint,
                   "command": list(service.command) if service.command is not None else None,
                   "environment": [list(entry) for entry in service.environment],
                   "depends_on": service.depends_on}
            for name, service in values.services.items()}


def test_the_tables_rules_are_the_codes_rules():
    assert TABLE["rules"] == dict(compose_form.RULES)


@pytest.mark.parametrize("case", TABLE["cases"], ids=[case["id"] for case in TABLE["cases"]])
def test_each_case_gets_its_answer(case):
    values, refusal = compose_form.compose_values(case_bytes(case))
    if "rule" in case:
        assert values is None
        assert (refusal.rule, refusal.line) == (case["rule"], case["line"])
    else:
        assert refusal is None
        assert as_table(values) == case["values"]


def test_every_rule_is_the_first_rule_to_refuse_a_case_of_the_table():
    """The function run over every case. For the 24 rules that refuse at
    line 0 (size, lines and the form's) this is what the tests hold of them:
    each refuses a case first; no taken neighbour is compared."""
    refused = set()
    for case in TABLE["cases"]:
        values, refusal = compose_form.compose_values(case_bytes(case))
        if refusal is not None:
            refused.add(refusal.rule)
    assert refused == set(compose_form.RULES)


NEIGHBOURS = sorted(TABLE["neighbours"].items())


@pytest.mark.parametrize("refused_id, taken_id", NEIGHBOURS, ids=[refused_id for refused_id, _ in NEIGHBOURS])
def test_a_case_refused_at_a_line_and_its_neighbour_differ_in_that_line_alone_and_in_their_answers(refused_id,
                                                                                                    taken_id):
    """The function run over both: the first refused at line N (1 or more)
    by its rule, the second taken; their bytes, split at each line feed, are
    as many lines and differ in line N alone."""
    refused, taken = case_bytes(table_case(refused_id)), case_bytes(table_case(taken_id))
    no_values, refusal = compose_form.compose_values(refused)
    values, no_refusal = compose_form.compose_values(taken)
    assert no_values is None and refusal.line >= 1
    assert values is not None and no_refusal is None
    refused_lines, taken_lines = refused.split(b"\n"), taken.split(b"\n")
    assert len(refused_lines) == len(taken_lines)
    assert [at for at, line in enumerate(refused_lines) if line != taken_lines[at]] == [refusal.line - 1]


def test_each_rule_that_refuses_a_case_at_a_line_has_a_case_with_a_neighbour():
    """The rules that refuse some case of the table at a line, 14 of the 38,
    are the rules of the refused cases `neighbours` names."""
    at_a_line = set()
    for case in TABLE["cases"]:
        values, refusal = compose_form.compose_values(case_bytes(case))
        if refusal is not None and refusal.line >= 1:
            at_a_line.add(refusal.rule)
    paired = {compose_form.compose_values(case_bytes(table_case(refused_id)))[1].rule
              for refused_id in TABLE["neighbours"]}
    assert paired == at_a_line
    assert len(at_a_line) == 14


def value_case_bytes(template, name, value):
    """The bytes of a value case: the template's text with the group's name,
    its service's image name and the value (a text, or [text, times] parts
    joined in order)."""
    text = value if isinstance(value, str) else "".join(part * times for part, times in value)
    image = {"las": "etny-las", "etny-securelock": "etny-securelock"}.get(name, "")
    return TABLE["value_cases"]["templates"][template].format(name=name, image=image, value=text).encode("utf-8")


VALUE_CASES = [(group["template"], group["name"], value, None) for group in TABLE["value_cases"]["groups"]
               for value in group["taken"]] + [
    (group["template"], group["name"], value, (rule, line)) for group in TABLE["value_cases"]["groups"]
    for value, rule, line in group["refused"]]


@pytest.mark.parametrize("template, name, value, answer", VALUE_CASES,
                         ids=[f"{name}-{i}" for i, (_, name, _, _) in enumerate(VALUE_CASES)])
def test_each_value_case_gets_its_answer(template, name, value, answer):
    values, refusal = compose_form.compose_values(value_case_bytes(template, name, value))
    assert (None if refusal is None else (refusal.rule, refusal.line)) == answer


def test_every_environment_name_the_command_the_version_the_restarts_and_a_plain_value_have_value_cases():
    groups = {group["name"] for group in TABLE["value_cases"]["groups"]}
    assert set(compose_form.ENVIRONMENT_VALUES) | {"command", "version", "etny-securelock", "las", "plain"} <= groups
    assert compose_form.ENVIRONMENT_VALUES["SCONE_HEAP"] is compose_form.SIZE
    assert compose_form.ENVIRONMENT_VALUES["SCONE_STACK"] is compose_form.SIZE


def test_every_service_is_written_with_the_restart_policy():
    text = ("services:\n  las:\n    image: localhost:5000/etny-las\n    restart: unless-stopped\n"
            "  etny-securelock:\n    image: localhost:5000/etny-securelock\n"
            "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n    restart: on-failure\n"
            "networks:\n  ethernity:\n    external: true\n")
    values, refusal = compose_form.compose_values(text.encode())
    assert refusal is None
    written = compose_form.compose_file_text(values, 16, HOST)
    assert written.count("    restart: on-failure:20\n") == 3
    assert "unless-stopped" not in written


def test_the_longest_session_name_the_sdks_form_is_taken_and_one_character_more_is_refused():
    """The securelock's session as both SDKs form it: a project name of 121
    characters of the SDKs' rule ('-' and '.' among them), the pox-1.0
    lines' longest network tag and a version of 21 digits, every '-' and
    '/' written '_'."""
    project = "a-b." * 30 + "c"
    session = f"{project}-SECURELOCK-V3-bloxberg_testnet_pox10_unsafe-{10 ** 21 - 1}".replace("/", "_").replace("-", "_")
    assert len(project) == 121 and len(session) == compose_form.SESSION_NAME_MAX == 187
    for name, taken in ((session, True), (session + "0", False)):
        text = (f"services:\n  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n    environment:\n"
                f"      - SCONE_CONFIG_ID={name}/application\nnetworks:\n  ethernity:\n    external: true\n")
        values, refusal = compose_form.compose_values(text.encode())
        assert (refusal is None) == taken
        if not taken:
            assert refusal.rule == "environment-value"


def test_the_refusal_text_names_the_field_and_the_rule_and_holds_no_colon():
    for rule, text in compose_form.RULES.items():
        written = compose_form.refusal_text(compose_form.ComposeRefusal(rule, 3))
        assert written == f"its compose (metadata1 field 3) is not in the form ({text})"
        assert ":" not in written


def table_case(case_id):
    return next(case for case in TABLE["cases"] if case["id"] == case_id)


# A host whose kernel's driver holds both of its nodes.
HOST = [compose_form.SGX_ENCLAVE, compose_form.SGX_PROVISION]


def blocks(text):
    """{service: the lines of its block} of a file compose_file_text wrote."""
    found = {}
    for line in text.split("services:\n", 1)[1].split("networks:\n  ethernity:\n", 1)[0].splitlines():
        if not line.startswith("   "):
            found[line.strip(" :")] = block = []
        else:
            block.append(line)
    return found


def devices(block):
    """The items under `devices` of a service's block; None where it has no
    such key."""
    if "    devices:" not in block:
        return None
    items = []
    for line in block[block.index("    devices:") + 1:]:
        if not line.startswith("      - "):
            break
        items.append(line)
    return items


def node_line(node):
    return f'      - "{node}:{node}"'


def test_the_agents_file_of_the_trustedzone_templates_style_holds_its_values_and_the_agents_own():
    values, _ = compose_form.compose_values(case_bytes(table_case("style-nodenithy")))
    text = compose_form.compose_file_text(values, 16, HOST, "cas.example:19765")
    assert text == (
        "version: '3.2'\n"
        "services:\n"
        "  las:\n"
        "    container_name: las\n"
        "    image: localhost:5000/etny-las:latest\n"
        '    entrypoint: "/las_entrypoint.sh"\n'
        '    command: "/usr/local/bin/las -a 0.0.0.0"\n'
        "    restart: on-failure:20\n"
        "    networks:\n"
        "      - ethernity\n"
        "    devices:\n"
        '      - "/dev/sgx_enclave:/dev/sgx_enclave"\n'
        '      - "/dev/sgx_provision:/dev/sgx_provision"\n'
        "    ports:\n"
        "      - target: 18766\n"
        "        published: 18766\n"
        "        protocol: tcp\n"
        "        mode: host\n"
        "  etny-trustedzone:\n"
        "    container_name: etny-trustedzone\n"
        "    image: localhost:5000/etny-trustedzone:latest\n"
        '    entrypoint: ""\n'
        '    command: [ "/usr/local/bin/node", "--jitless", "/etny-trustedzone/trustedzone.js" ]\n'
        "    environment:\n"
        '      - "SCONE_CAS_ADDR=cas.example:19765"\n'
        '      - "SCONE_LAS_ADDR=las"\n'
        '      - "SCONE_CONFIG_ID=ecld-nodenithy-trustedzone-v3-0.0.0/application"\n'
        '      - "SCONE_HEAP=256M"\n'
        '      - "SCONE_LOG=DEBUG"\n'
        '      - "SCONE_ALLOW_DLOPEN=1"\n'
        '      - "SCONE_EXTENSIONS_PATH=/lib/libbinary-fs.so"\n'
        "    restart: on-failure:20\n"
        "    networks:\n"
        "      - ethernity\n"
        "    devices:\n"
        '      - "/dev/sgx_enclave:/dev/sgx_enclave"\n'
        "    depends_on:\n"
        "      - las\n"
        "networks:\n"
        "  ethernity:\n"
        "    external: true\n")


# The device nodes of a host, and those the las and the enclaves are given
# on it: the kernel's driver with both nodes and with the enclave's alone,
# the out-of-tree driver's, a host with that one beside the kernel's, and a
# host with none.
HOSTS = {
    "the kernel's driver": (HOST, HOST, [compose_form.SGX_ENCLAVE]),
    "no provision node": ([compose_form.SGX_ENCLAVE], [compose_form.SGX_ENCLAVE], [compose_form.SGX_ENCLAVE]),
    "the out-of-tree driver": ([compose_form.ISGX], [compose_form.ISGX], [compose_form.ISGX]),
    "every node": (list(compose_form.DEVICE_NODES), HOST, [compose_form.SGX_ENCLAVE]),
    "none": ([], None, None),
}
# Composes of the form whose services hold devices, and composes whose
# services hold none.
STYLES = ["style-js-sdk", "style-nodenithy", "style-python-sdk-sorted-crlf", "style-pynithy-indentation",
          "style-unsafe"]


@pytest.mark.parametrize("probe_size", [None, 2], ids=["an order's or a test's file", "the probe's"])
@pytest.mark.parametrize("host", list(HOSTS))
@pytest.mark.parametrize("style", STYLES)
def test_each_service_is_given_the_nodes_its_host_holds_whatever_its_compose_has(style, host, probe_size):
    held, of_las, of_enclaves = HOSTS[host]
    values, _ = compose_form.compose_values(case_bytes(table_case(style)))
    written = blocks(compose_form.compose_file_text(values, 8, held, probe_size=probe_size))
    assert list(written) == list(values.services)
    for name, block in written.items():
        nodes = of_las if name == compose_form.LAS else of_enclaves
        assert devices(block) == (None if nodes is None else [node_line(node) for node in nodes]), name


def test_the_styles_hold_services_with_devices_and_services_without():
    has = {style: {service.devices for service in compose_form.compose_values(
        case_bytes(table_case(style)))[0].services.values()} for style in STYLES}
    assert has["style-js-sdk"] == has["style-nodenithy"] == {True}
    assert has["style-python-sdk-sorted-crlf"] == has["style-pynithy-indentation"] == has["style-unsafe"] == {False}


def test_no_file_the_agent_writes_is_privileged():
    """Every case of the table the form takes, an order's file and a
    probe's, on each host."""
    written = 0
    for case in TABLE["cases"]:
        values, refusal = compose_form.compose_values(case_bytes(case))
        if refusal is not None:
            continue
        for held, _, _ in HOSTS.values():
            for probe_size in (None, 2):
                text = compose_form.compose_file_text(values, 8, held, "cas.example:18765", probe_size)
                assert "privileged" not in text, case["id"]
                written += 1
    assert written >= 2 * len(HOSTS) * len(STYLES)


def keys(block):
    """The keys of a service's block, in their order."""
    return [line.split(":", 1)[0].strip() for line in block if not line.startswith("     ")]


def test_every_securelock_the_agent_writes_holds_no_capability_and_gains_none_and_no_other_service_has_such_a_line():
    """Every case of the table the form takes, an order's file and a
    probe's: the securelock's service has the one network, no capability and
    no key that gives its container more of the host."""
    securelocks = 0
    for case in TABLE["cases"]:
        values, refusal = compose_form.compose_values(case_bytes(case))
        if refusal is not None:
            continue
        for probe_size in (None, 2):
            written = blocks(compose_form.compose_file_text(values, 8, HOST, "cas.example:18765", probe_size))
            for name, block in written.items():
                if name != compose_form.SECURELOCK:
                    assert not {"cap_add", "cap_drop", "security_opt"} & set(keys(block)), case["id"]
                    continue
                securelocks += 1
                assert block.count('    cap_drop: [ "ALL" ]') == 1
                assert block.count('    security_opt: [ "no-new-privileges:true" ]') == 1
                assert block[block.index("    networks:") + 1:][:2] == ["      - ethernity", "    devices:"]
                assert set(keys(block)) <= {"container_name", "image", "entrypoint", "command", "environment", "restart",
                                            "networks", "devices", "cap_drop", "security_opt", "depends_on"}
    assert securelocks >= 2


@pytest.mark.parametrize("line", ['cap_add: [ "NET_RAW" ]', 'cap_drop: [ "CHOWN" ]',
                                  'security_opt: [ "seccomp:unconfined" ]', "network_mode: host", "pid: host",
                                  "ipc: host", "userns_mode: host"])
def test_no_compose_of_the_form_gives_the_securelock_a_right_of_its_own(line):
    text = ("services:\n  etny-securelock:\n    image: localhost:5000/etny-securelock\n"
            f"    {line}\n  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n"
            "networks:\n  ethernity:\n    external: true\n")
    values, refusal = compose_form.compose_values(text.encode())
    assert values is None and refusal.rule == "service-key"


def values_of(case_id):
    return compose_form.compose_values(case_bytes(table_case(case_id)))[0]


@pytest.mark.parametrize("request_style", ["style-js-sdk", "style-python-sdk-sorted-crlf", "style-unsafe"])
@pytest.mark.parametrize("build_style", ["style-nodenithy", "style-pynithy-indentation", "style-js-sdk",
                                         "style-python-sdk-sorted-crlf"])
def test_an_orders_values_are_the_requests_securelock_and_the_trustedzone_and_las_of_its_certified_build(
        request_style, build_style):
    """Whichever of the two composes holds a las or another securelock: the
    request's las and trustedzone and the build's securelock are in no
    file."""
    asked, build = values_of(request_style), values_of(build_style)
    values = compose_form.order_values(asked, build)
    assert list(values.services) == ["las", "etny-securelock", "etny-trustedzone"]
    assert values.services["las"] == build.services["las"]
    assert values.services["etny-trustedzone"] == build.services["etny-trustedzone"]._replace(depends_on=True)
    assert values.services["etny-securelock"] == asked.services["etny-securelock"]._replace(depends_on=True)
    written = blocks(compose_form.compose_file_text(values, 8, HOST))
    assert written["etny-trustedzone"] == blocks(compose_form.compose_file_text(build, 8, HOST))["etny-trustedzone"]
    assert written["las"] == blocks(compose_form.compose_file_text(build, 8, HOST))["las"]
    assert written["etny-securelock"][-2:] == ["    depends_on:", "      - las"]


@pytest.mark.parametrize("request_style", ["style-js-sdk", "style-python-sdk-sorted-crlf", "style-unsafe"])
def test_an_orders_file_has_no_las_where_its_certified_builds_compose_has_none(request_style):
    asked, build = values_of(request_style), values_of("style-unsafe")
    values = compose_form.order_values(asked, build)
    assert list(values.services) == ["etny-securelock", "etny-trustedzone"]
    assert not any(service.depends_on for service in values.services.values())
    written = blocks(compose_form.compose_file_text(values, 8, HOST))
    assert list(written) == ["etny-securelock", "etny-trustedzone"]
    assert not any("depends_on" in line for block in written.values() for line in block)


@pytest.mark.parametrize("build_style", ["style-js-sdk", "style-unsafe"])
def test_an_orders_file_has_no_securelock_where_the_requests_compose_has_none_whatever_its_builds_has(build_style):
    values = compose_form.order_values(values_of("style-nodenithy"), values_of(build_style))
    assert "etny-securelock" not in values.services
    assert values.services["etny-trustedzone"] == values_of(build_style).services["etny-trustedzone"]


def test_an_orders_file_holds_the_ports_and_the_healthcheck_of_its_builds_las():
    for request_style, build_style, healthcheck in (("style-js-sdk", "style-nodenithy", False),
                                                    ("style-nodenithy", "style-js-sdk", True)):
        written = blocks(compose_form.compose_file_text(
            compose_form.order_values(values_of(request_style), values_of(build_style)), 8, HOST))
        assert "    ports:" in written["las"]
        assert ("    healthcheck:" in written["las"]) == healthcheck
    without = compose_form.compose_values(
        b"services:\n  las:\n    image: localhost:5000/etny-las\n"
        b"  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n"
        b"networks:\n  ethernity:\n    external: true\n")[0]
    written = blocks(compose_form.compose_file_text(
        compose_form.order_values(values_of("style-js-sdk"), without), 8, HOST))
    assert "    ports:" not in written["las"] and "    healthcheck:" not in written["las"]


def test_the_agents_file_writes_its_queue_count_and_its_healthcheck_and_holds_no_dollar():
    values, _ = compose_form.compose_values(case_bytes(table_case("style-js-sdk")))
    text = compose_form.compose_file_text(values, 8, HOST)
    assert "$" not in text
    assert text.count('      - "SCONE_QUEUES=8"\n') == 2
    assert '      - "SCONE_CAS_ADDR=cas.ethernity.cloud"\n' in text
    assert ('    healthcheck:\n      test: [ "CMD", "bash", "-c", "echo > /dev/tcp/127.0.0.1/18766" ]\n'
            '      interval: 5s\n      timeout: 3s\n      retries: 5\n') in text
    assert "entrypoint: \"\"" not in text and "command: [" not in text
    assert [line for line in text.splitlines() if line.startswith("  ") and not line.startswith("   ")] == [
        "  las:", "  etny-securelock:", "  etny-trustedzone:", "  ethernity:"]


def test_the_agents_file_of_a_compose_without_las_or_cas_names_neither():
    values, _ = compose_form.compose_values(case_bytes(table_case("style-unsafe")))
    text = compose_form.compose_file_text(values, 8, HOST, "cas.example")
    assert "las" not in text.replace("/las_entrypoint.sh", "")
    assert "SCONE_CAS_ADDR" not in text


@pytest.mark.parametrize("kind, mounted, probe_size", [
    (store_access.ORDER_RUN, ["etny-securelock", "etny-trustedzone"], None),
    (store_access.INTEGRATION_TEST_RUN, ["etny-trustedzone"], None),
    (store_access.PROBE_RUN, ["etny-trustedzone"], 2)])
def test_each_enclave_a_kind_of_run_gives_a_user_has_the_mount_of_its_own_directory_and_no_other_service_one(
        kind, mounted, probe_size):
    """Of a compose that holds the las and both enclaves: the one item of
    `volumes` stands after the devices, read-only, and the rest of the file
    is the one without mounts."""
    values = values_of("style-js-sdk")
    text = compose_form.compose_file_text(values, 8, HOST, None, probe_size, store_access.KIND_MOUNTS[kind])
    written = blocks(text)
    assert list(written) == ["las", "etny-securelock", "etny-trustedzone"]
    assert [name for name, block in written.items() if "    volumes:" in block] == mounted
    lines = []
    for name in mounted:
        block, mount = written[name], ["    volumes:", f'      - "/run/ecld-store/{name}:/run/ecld:ro"']
        at = block.index("    volumes:")
        assert block[at:at + 2] == mount and block[at - 1] == node_line(compose_form.SGX_ENCLAVE)
        assert not block[at + 2].startswith("      ") and sum("/run/ecld" in line for line in block) == 1
        lines += mount
    assert text.count("volumes:") == len(mounted) and "$" not in text
    left = text
    for line in lines:
        left = left.replace(f"{line}\n", "", 1)
    assert left == compose_form.compose_file_text(values, 8, HOST, None, probe_size)


def test_a_compose_that_names_volumes_is_outside_the_form():
    for service in ("etny-securelock", "etny-trustedzone"):
        line = f"    image: localhost:5000/{service}\n"
        text = ("services:\n  etny-securelock:\n    image: localhost:5000/etny-securelock\n"
                "  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n"
                "networks:\n  ethernity:\n    external: true\n").replace(
                    line, f"{line}    volumes:\n      - /run/ecld-store:/run/ecld\n")
        values, refusal = compose_form.compose_values(text.encode())
        assert values is None and refusal.rule == "service-key"


@pytest.mark.parametrize("queues, cas", [("${ETNY_SCONE_QUEUES:-4}", None), ("0", None), ("1000", None),
                                         ("8", "cas.example\nx"), ("8", "a_b"), ("8", "x" * 254)])
def test_the_writer_refuses_a_count_or_a_cas_address_outside_their_patterns(queues, cas):
    values, _ = compose_form.compose_values(case_bytes(table_case("style-js-sdk")))
    with pytest.raises(ValueError):
        compose_form.compose_file_text(values, queues, HOST, cas)
