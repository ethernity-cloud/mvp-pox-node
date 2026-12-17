"""The upgrade in place from the agent 3.8.23 (sessions.md U1, U2, U4), held
to config_3823_operator.json: what 3.8.23's own config (7e46eaa), run in
node/ with its node/.env, made of an operator's config holding every key the
installer writes and the README names, release facts among them, given as
the command line an installed start script builds from it (-k for
PRIVATE_KEY, -n for NETWORK, --<key in lower case> <value> for every other
line) and given as the service's environment (a drop-in) with -k and -n
alone; and the paths of its state files.

U1: every operator's choice, setting of no network and argument is read as
3.8.23 read it; a release fact keeps the value networks.ini gives it and is
named, by name alone, in one warning, beside the options 3.8.23 passed over
too. U2: a checkout reset hard from a tree that tracks node/.env to this
release's holds no node/.env, and the agent started in it loads every
network as 3.8.23 did with nothing set (config_3823.json), with the fields of
PoX 2.0 matching at their defaults; a node/.env written there afterwards, an
ignored file, is not read. U4: the state files keep 3.8.23's paths, the bench
record of the memory probe is a file of its own beside them, and the image
record, the tested LAS file and the pin cache as 3.8.25 writes them are read
by this release."""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePath

import pytest

import config
import utils
from cache_config import CacheConfig
from test_config_loader import EXPECTED
from test_order_run import agent

NODE = Path(__file__).resolve().parents[1]
REPOSITORY = NODE.parent
RECORD = json.loads((Path(__file__).resolve().parent / "config_3823.json").read_text(encoding="utf-8"))
OPERATOR = json.loads((Path(__file__).resolve().parent / "config_3823_operator.json").read_text(encoding="utf-8"))
LINES = [tuple(line) for line in OPERATOR["lines"]]
START = ["-k", dict(LINES)["PRIVATE_KEY"], "-n", dict(LINES)["NETWORK"]]
CONFIG_LINES = [(key, value) for key, value in LINES if key not in ("PRIVATE_KEY", "NETWORK")]
AS_ARGUMENTS = START + [item for key, value in CONFIG_LINES for item in (f"--{key.lower()}", value)]
SETTING_ATTRIBUTES = ("ipfs_swarm_default", "ipfs_connect_url_default", "ipfs_timeout_default",
                      "ipfs_gateway_url_default", "kubo_url_default", "kubo_version_default", "skip_integration_test",
                      "do_request_max_age_seconds_default", "esr_relay_gas_budget_wei_default",
                      "esr_replication_interval_seconds", "esr_min_free_storage_gb", "image_registry_scan_blocks",
                      "registered_image_max_bytes", "registered_compose_max_bytes", "registered_image_scan_max_bytes",
                      "registered_image_inflate_max_bytes", "registered_image_pin_timeout_seconds",
                      "registered_image_pin_stall_seconds", "registered_image_verify_timeout_seconds",
                      "replication_only", "ipfs_intake_bind", "enclave_image_trees_kept")
# The settings of SETTING_ATTRIBUTES no release before this one reads, which
# config_3823_operator.json does not hold, with the value each takes where
# the operator's config does not set it.
NEW_SETTINGS = {"enclave_image_trees_kept": 5}
# The state files of CacheConfig no release before this one writes, which
# config_3823_operator.json does not hold.
NEW_STATE_FILES = {"bench_filepath": "<base>/bench.json"}
# The settings the README names for the operator: those of a network, as
# <NETWORK>_<SETTING>, and those of no network.
README_NETWORK_SETTINGS = ("RPC_URL", "RPC_DELAY", "MINIMUM_GAS_AT_START", "TASK_EXECUTION_PRICE", "GAS_PRICE",
                           "GAS_LIMIT", "MAX_FEE_PER_GAS", "MAX_PRIORITY_FEE_PER_GAS", "ESR_RELAY_GAS_BUDGET_WEI",
                           "LOGS_CHUNK_BLOCKS", "DO_REQUEST_MAX_AGE_SECONDS", "TIP_PER_CU_HOUR_WEI",
                           "ACCEPT_RESERVED", "FARM_INVITE", "FARM_ACCEPT")
README_SETTINGS = ("IPFS_SWARM", "IPFS_CONNECT_URL", "IPFS_TIMEOUT", "IPFS_GATEWAY_URL", "KUBO_URL", "KUBO_VERSION",
                   "LOG_LEVEL", "SKIP_INTEGRATION_TEST", "DO_REQUEST_MAX_AGE_SECONDS",
                   "ESR_REPLICATION_INTERVAL_SECONDS", "ESR_MIN_FREE_STORAGE_GB", "IMAGE_REGISTRY_SCAN_BLOCKS",
                   "REGISTERED_IMAGE_MAX_BYTES", "REGISTERED_COMPOSE_MAX_BYTES", "REGISTERED_IMAGE_SCAN_MAX_BYTES",
                   "REGISTERED_IMAGE_INFLATE_MAX_BYTES", "REGISTERED_IMAGE_PIN_TIMEOUT_SECONDS",
                   "REGISTERED_IMAGE_PIN_STALL_SECONDS", "REGISTERED_IMAGE_VERIFY_TIMEOUT_SECONDS",
                   "REPLICATION_ONLY", "IPFS_INTAKE_BIND")
# The settings of no network the README names that config_3823_operator.json
# does not hold.
README_NEW_SETTINGS = ("ENCLAVE_IMAGE_TREES_KEPT", "COMPOSE_API_VERSION", "IPFS_INTAKE_MAX_BYTES",
                       "IPFS_INTAKE_RETENTION_SECONDS", "IPFS_INTAKE_MAX_BODIES", "IPFS_INTAKE_MAX_CHAIN_READS",
                       "IPFS_INTAKE_MAX_ROWS", "IPFS_INTAKE_HEADER_SECONDS", "IPFS_INTAKE_READ_SECONDS",
                       "IPFS_INTAKE_BODY_BYTES_PER_SECOND", "IPFS_INTAKE_UNSIGNED_PER_REQUEST")
# The agent's start in a process: argv[1] the folders put first on sys.path
# (JSON), argv[2] the command line (JSON), or "each" for each network named
# alone. It prints the networks loaded, the IPFS and Kubo arguments and the
# others of config.arguments but the hardware's, the settings of no network,
# the logger's level, the address tables, the version and the warnings.
PROGRAM = """
import sys, types, json, logging, dataclasses
sys.modules["dependency_manager"] = types.SimpleNamespace(check_dependencies=lambda: None)
sys.path[0:0] = json.loads(sys.argv[1])
import config
warnings = []
class Recorded(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.WARNING:
            warnings.append(record.getMessage())
config.logger.addHandler(Recorded())
families = list(config.NETWORKS.keys())
parser = config.parse_arguments(families)
if sys.argv[2] == "each":
    networks = [network for name in config.available_networks() for network in config.parse_networks(
        config.parse_command_line(parser, ["-k", "none", "-n", name]), parser, families)]
    arguments = config.parse_command_line(parser, ["-k", "none"])
else:
    arguments = config.parse_command_line(parser, json.loads(sys.argv[2]))
    networks = config.parse_networks(arguments, parser, families)
print(json.dumps({
    "networks": {network.name: dataclasses.asdict(network) for network in networks},
    "arguments": {name: kind(getattr(arguments, name)) for kind, names in config.arguments.items() for name in names
                  if name not in ("cpu", "memory", "storage")},
    "settings": {name: getattr(config, name) for name in json.loads(sys.argv[3])},
    "logger_level": logging.getLevelName(config.logger.level),
    "address_tables": {name: getattr(config, name) for name in (
        "esr_contract_addresses", "cas_session_registry_addresses", "validator_registry_addresses",
        "ipfs_endpoints_addresses")},
    "version": config.version,
    "warnings": warnings}))
"""


def started(argv, variables, path=NODE):
    """PROGRAM's answer for the command line `argv` (or "each") in a process
    started in `path`, its modules first, then node/'s, in this process's
    environment without the variables of the operator's config, of the
    networks and of RELEASE_VARIABLES, and with `variables`."""
    names = {key for key, _ in LINES} | config.RELEASE_VARIABLES
    prefixes = tuple(f"{family}_" for family in config.NETWORKS)
    environment = {name: value for name, value in os.environ.items()
                   if name not in names and not name.startswith(prefixes)}
    environment.update(variables)
    done = subprocess.run([sys.executable, "-c", PROGRAM, json.dumps([str(path), str(NODE)]),
                           argv if isinstance(argv, str) else json.dumps(argv), json.dumps(SETTING_ATTRIBUTES)],
                          cwd=path, env=environment, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def given_release_facts():
    return [key for key, _ in CONFIG_LINES if key in config.RELEASE_VARIABLES]


def assert_read_as_3823(loaded, recorded, baseline):
    """Every operator's choice of every network `loaded` holds 3.8.23's
    (`recorded`), every release fact the release's (`baseline`, the start
    with nothing set), and so does every field 3.8.23 had not (the settings
    of PoX 2.0 matching), and so do the arguments, the settings and the
    logger's level; the address tables are the release's."""
    assert list(loaded["networks"]) == list(recorded["networks"])
    for name, network in loaded["networks"].items():
        for field, value in network.items():
            expected = (baseline if field in config.RELEASE_FIELDS or field not in recorded["networks"][name]
                        else recorded)
            assert value == expected["networks"][name][field], (name, field)
    for key in ("arguments", "logger_level"):
        assert loaded[key] == recorded[key], key
    assert loaded["settings"] == {**recorded["settings"], **NEW_SETTINGS}
    assert loaded["address_tables"] == RECORD["address_tables"]
    assert loaded["version"] == "4.0.0"


def test_the_config_holds_every_key_the_installer_writes_and_the_readme_names():
    keys = {key for key, _ in LINES}
    installer = (REPOSITORY / "etny-node-installer.sh").read_text(encoding="utf-8")
    written = set(re.findall(r'echo "(?:\$\{shortnames\[\$choice\]\}_)?([A-Z_]+)=', installer))
    assert written == {"RPC_URL", "MINIMUM_GAS_AT_START", "TASK_EXECUTION_PRICE", "IPFS_HOST", "IPFS_PORT", "IPFS_ID",
                       "IPFS_CONNECT_URL", "IPFS_TIMEOUT", "NETWORK", "PRIVATE_KEY"}
    readme = (REPOSITORY / "README.md").read_text(encoding="utf-8")
    for name in written | set(README_NETWORK_SETTINGS) | set(README_SETTINGS):
        assert name in keys or any(key.endswith(f"_{name}") for key in keys), name
    for name in README_NETWORK_SETTINGS + README_SETTINGS + README_NEW_SETTINGS:
        assert name in readme, name
    for name in ("ADDRESS", "RESULT_ADDRESS", "RESULT_PRIVATE_KEY"):
        assert f"{name}=" in readme and name in keys, name
    assert set(given_release_facts()) == {
        "POLYGON_MAINNET_CONTRACT_ADDRESS", "BLOXBERG_MAINNET_CHAIN_ID", "POLYGON_AMOY_POX10_TOKEN_NAME",
        "BLOXBERG_TESTNET_POX10_INTEGRATION_TEST_IMAGES", "ESR_CONTRACT_ADDRESS",
        "BLOXBERG_TESTNET_POX10_ESR_CONTRACT_ADDRESS"}


def test_the_config_as_the_start_scripts_arguments_is_read_as_3823_read_it_but_the_release_facts():
    recorded = OPERATOR["arguments"]
    baseline = started(START, {})
    loaded = started(AS_ARGUMENTS, {})
    assert_read_as_3823(loaded, recorded, baseline)
    # 3.8.23 applied the release facts given as options it defined.
    assert recorded["networks"]["polygon_mainnet"]["contract_address"] == "0x" + "ab" * 20
    assert recorded["networks"]["bloxberg_mainnet"]["chain_id"] == 1
    assert baseline["networks"]["bloxberg_mainnet"]["chain_id"] == 8995
    # One warning names the options passed over: 3.8.23's and the release
    # facts', in the command line's order, without their values.
    release = {f"--{key.lower()}" for key in given_release_facts()}
    options = [item for item in AS_ARGUMENTS if item.startswith("--")]
    ignored = [option for option in options if option in recorded["unknown"] or option in release]
    assert loaded["warnings"] == ["Ignored unrecognized arguments: " + " ".join(ignored)]
    assert set(ignored) - set(recorded["unknown"]) == {
        "--polygon_mainnet_contract_address", "--bloxberg_mainnet_chain_id", "--polygon_amoy_pox10_token_name",
        "--bloxberg_testnet_pox10_integration_test_images"}
    assert baseline["warnings"] == []


def test_the_config_as_the_services_environment_is_read_as_3823_read_it_but_the_release_facts():
    recorded = OPERATOR["environment"]
    baseline = started(START, {})
    loaded = started(START, dict(CONFIG_LINES))
    assert_read_as_3823(loaded, recorded, baseline)
    # 3.8.23 applied the release facts and the address variables.
    assert recorded["networks"]["polygon_amoy_pox10"]["token_name"] == "XYZ"
    assert recorded["address_tables"] != RECORD["address_tables"]
    assert loaded["warnings"] == ["Ignored environment variables of values networks.ini sets: "
                                  + " ".join(sorted(given_release_facts()))]


@pytest.mark.parametrize("value", ["0", "-3", "two"])
def test_a_kept_trees_setting_that_is_no_whole_number_of_at_least_1_is_read_as_5(value):
    assert started(START, {"ENCLAVE_IMAGE_TREES_KEPT": value})["settings"]["enclave_image_trees_kept"] == 5


@pytest.fixture(scope="module")
def git():
    path = shutil.which("git")
    if path is None:
        pytest.skip("no git on this platform")
    return path


def run_git(git, checkout, *arguments):
    done = subprocess.run([git, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                           "-c", "core.autocrlf=false", *arguments], cwd=checkout, capture_output=True, text=True,
                          timeout=120)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_a_hard_reset_to_the_release_leaves_no_node_env_and_a_node_env_written_after_it_is_not_read(git, tmp_path):
    checkout = tmp_path / "etny-repo"
    (checkout / "node").mkdir(parents=True)
    run_git(git, checkout, "init", "-q")
    # A tree that tracks node/.env beside a .gitignore holding .env.
    (checkout / ".gitignore").write_text(".env\n", encoding="utf-8")
    (checkout / "node" / ".env").write_text("VERSION=3.8.23\nIPFS_TIMEOUT=600\nPOLYGON_MAINNET_RPC_DELAY=200\n",
                                            encoding="utf-8")
    run_git(git, checkout, "add", "-f", ".gitignore", "node/.env")
    run_git(git, checkout, "commit", "-q", "-m", "a tree with node/.env")
    # The release's tree: this checkout's networks.ini, config.py and
    # version.py, and no node/.env.
    run_git(git, checkout, "rm", "-q", "node/.env")
    (checkout / "node").mkdir(exist_ok=True)
    shutil.copyfile(REPOSITORY / "networks.ini", checkout / "networks.ini")
    for name in ("config.py", "version.py"):
        shutil.copyfile(NODE / name, checkout / "node" / name)
    run_git(git, checkout, "add", "networks.ini", "node/config.py", "node/version.py")
    run_git(git, checkout, "commit", "-q", "-m", "the release")
    release = run_git(git, checkout, "rev-parse", "HEAD").strip()
    # A node on the earlier tree whose node/.env was edited, and the start
    # script's update of its checkout.
    run_git(git, checkout, "checkout", "-q", "HEAD~1")
    (checkout / "node" / ".env").write_text("VERSION=3.8.23\nIPFS_TIMEOUT=5\nPOLYGON_MAINNET_RPC_DELAY=7\n",
                                            encoding="utf-8")
    run_git(git, checkout, "reset", "-q", "--hard", release)
    assert not (checkout / "node" / ".env").exists()
    loaded = started("each", {}, checkout / "node")
    assert loaded["networks"] == EXPECTED
    assert loaded["settings"]["ipfs_timeout_default"] == RECORD["settings"]["IPFS_TIMEOUT"]
    assert (loaded["version"], loaded["warnings"]) == ("4.0.0", [])
    # A node/.env the operator writes afterwards is an ignored file, which a
    # reset leaves, and the agent reads none of it.
    (checkout / "node" / ".env").write_text(
        "VERSION=1.0.0\nIPFS_TIMEOUT=5\nLOG_LEVEL=debug\nPOLYGON_MAINNET_RPC_DELAY=7\n"
        f"POLYGON_MAINNET_CONTRACT_ADDRESS=0x{'ab' * 20}\nESR_CONTRACT_ADDRESS=0x{'ab' * 20}\n", encoding="utf-8")
    assert "!! node/.env" in run_git(git, checkout, "status", "--porcelain", "--ignored").splitlines()
    run_git(git, checkout, "reset", "-q", "--hard", release)
    assert (checkout / "node" / ".env").exists()
    again = started("each", {}, checkout / "node")
    assert again["networks"] == EXPECTED
    assert again["address_tables"] == RECORD["address_tables"]
    assert (again["settings"]["ipfs_timeout_default"], again["logger_level"]) == (600, "INFO")
    assert (again["version"], again["warnings"]) == ("4.0.0", [])


def where(path, base):
    """`path` as config_3823_operator.json writes it: under `base`, node/ or
    the home folder."""
    path = Path(path)
    for name, root in (("<base>", base), ("<node>", NODE), ("<home>", Path(os.path.expanduser("~")))):
        try:
            return f"{name}/{path.resolve().relative_to(root.resolve()).as_posix()}"
        except ValueError:
            continue
    return str(path)


def test_the_state_files_keep_the_paths_of_3823(tmp_path):
    cache = CacheConfig(str(tmp_path))
    paths = {name: where(value, tmp_path) for name, value in vars(cache).items() if isinstance(value, Path)}
    paths["contract_caches"] = [where(path, tmp_path) for path in cache.contract_caches]
    paths["tested_las_filepath(tz)"] = where(cache.tested_las_filepath("tz"), tmp_path)
    assert paths == {**OPERATOR["state_paths"]["cache_config"], **NEW_STATE_FILES}
    configured = {name: where(getattr(config, name), tmp_path) for name in (
        "base_path", "abi_filepath", "image_registry_abi_filepath", "heart_beat_abi_filepath", "reader_abi_filepath",
        "pricing_abi_filepath", "broker_abi_filepath", "resolver_abi_filepath", "erc20_abi_filepath",
        "gas_profile_seed_filepath", "uuid_filepath", "esr_abi_filepath")}
    log = PurePath(config.handler.baseFilename)
    configured["log_file"] = log.relative_to(log.anchor).as_posix()
    assert configured == OPERATOR["state_paths"]["config"]


def test_the_state_files_3825_writes_are_read_by_this_release(agent, tmp_path):
    """3.8.25's .enclave-images (a JSON list of tree hashes), its
    las-tested-<trustedzone>.yml (the las service block of the tested
    compose) and its ipfs_cache.txt (an object of {"timestamp": <seconds>}
    by CID), each as 3.8.25 writes them: the record gives its trees with no
    image IDs, so the trustedzone's tested LAS is not kept and its
    integration test runs again, and every CID in canonical text stays in
    the pin cache."""
    cache = CacheConfig(str(tmp_path))
    trees = ["QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN", "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"]
    with open(tmp_path / utils.ENCLAVE_IMAGES_MARKER, "w") as marker:
        json.dump(trees, marker)
    assert utils.enclave_image_record(str(tmp_path)) == [(tree, {}) for tree in trees]
    cache.tested_las_filepath("etny-pynithy").write_text(
        "  las:\n    container_name: las\n    image: localhost:5000/etny-las\n", encoding="utf-8")
    node = object.__new__(agent.EtnyPoXNode)
    node.cache_config, node.logger = cache, logging.getLogger("test")
    assert node._EtnyPoXNode__tested_las_kept("etny-pynithy", trees[0]) is False
    pins = {cid: {"timestamp": 1765000000.5 + index}
            for index, cid in enumerate([*trees, utils.unixfs_cid(b"a result")])}
    assert all(utils.canonical_cid(cid) for cid in pins)
    cache.ipfs_cache_filepath.write_text(json.dumps(pins), encoding="utf-8")
    loaded = utils.ListCacheWithTimestamp(100, cache.ipfs_cache_filepath, logging.getLogger("test"))
    assert sorted(loaded.get_values) == sorted(pins)
