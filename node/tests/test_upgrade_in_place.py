"""The agent on a checkout an operator's node updates in place: a checkout
reset hard from a tree that tracks node/.env to this release's holds no
node/.env, the agent started in it loads every network of networks.ini with
nothing set, and a node/.env written there afterwards, an ignored file, is
not read; a setting of the kept trees that is no whole number of at least 1
is read as its default; and the image record, the tested LAS file and the
pin cache as 3.8.25 writes them are read by this release."""
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import config
import utils
from cache_config import CacheConfig
from line_table import ADDRESS_TABLES, SETTINGS
from test_config_loader import EXPECTED
from test_order_run import agent

NODE = Path(__file__).resolve().parents[1]
REPOSITORY = NODE.parent
START = ["-k", "none", "-n", "polygon_amoy_pox20"]
SETTING_ATTRIBUTES = ("ipfs_timeout_default", "enclave_image_trees_kept")
# The agent's start in a process: argv[1] the folders put first on sys.path
# (JSON), argv[2] the command line (JSON), or "each" for each network named
# alone, argv[3] the settings of no network to print (JSON). It prints the
# networks loaded, those settings, the logger's level, the address tables,
# the version and the warnings.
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
        config.parse_command_line(parser, ["-k", "none", "-n", name]), families)]
else:
    networks = config.parse_networks(config.parse_command_line(parser, json.loads(sys.argv[2])), families)
print(json.dumps({
    "networks": {network.name: dataclasses.asdict(network) for network in networks},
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
    environment without the variables of the networks and of
    RELEASE_VARIABLES, and with `variables`."""
    prefixes = tuple(f"{family}_" for family in config.NETWORKS)
    environment = {name: value for name, value in os.environ.items()
                   if name not in config.RELEASE_VARIABLES and not name.startswith(prefixes)}
    environment.update(variables)
    done = subprocess.run([sys.executable, "-c", PROGRAM, json.dumps([str(path), str(NODE)]),
                           argv if isinstance(argv, str) else json.dumps(argv), json.dumps(SETTING_ATTRIBUTES)],
                          cwd=path, env=environment, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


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
    (checkout / "node" / ".env").write_text("VERSION=3.8.23\nIPFS_TIMEOUT=600\nPOLYGON_AMOY_POX20_RPC_DELAY=200\n",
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
    (checkout / "node" / ".env").write_text("VERSION=3.8.23\nIPFS_TIMEOUT=5\nPOLYGON_AMOY_POX20_RPC_DELAY=7\n",
                                            encoding="utf-8")
    run_git(git, checkout, "reset", "-q", "--hard", release)
    assert not (checkout / "node" / ".env").exists()
    loaded = started("each", {}, checkout / "node")
    assert loaded["networks"] == EXPECTED
    assert loaded["settings"]["ipfs_timeout_default"] == SETTINGS["IPFS_TIMEOUT"]
    assert (loaded["version"], loaded["warnings"]) == ("4.0.0", [])
    # A node/.env the operator writes afterwards is an ignored file, which a
    # reset leaves, and the agent reads none of it.
    (checkout / "node" / ".env").write_text(
        "VERSION=1.0.0\nIPFS_TIMEOUT=5\nLOG_LEVEL=debug\nPOLYGON_AMOY_POX20_RPC_DELAY=7\n"
        f"POLYGON_AMOY_POX20_CONTRACT_ADDRESS=0x{'ab' * 20}\nESR_CONTRACT_ADDRESS=0x{'ab' * 20}\n", encoding="utf-8")
    assert "!! node/.env" in run_git(git, checkout, "status", "--porcelain", "--ignored").splitlines()
    run_git(git, checkout, "reset", "-q", "--hard", release)
    assert (checkout / "node" / ".env").exists()
    again = started("each", {}, checkout / "node")
    assert again["networks"] == EXPECTED
    assert again["address_tables"] == ADDRESS_TABLES
    assert (again["settings"]["ipfs_timeout_default"], again["logger_level"]) == (600, "INFO")
    assert (again["version"], again["warnings"]) == ("4.0.0", [])


def committed(git, work, branch, name):
    """A commit of the file `name` on `branch` of the clone `work`, pushed
    to its origin; its hash."""
    if run_git(git, work, "symbolic-ref", "--short", "HEAD").strip() != branch:
        run_git(git, work, "checkout", "-q", branch)
    (work / name).write_text(name, encoding="utf-8")
    run_git(git, work, "add", name)
    run_git(git, work, "commit", "-q", "-m", name)
    run_git(git, work, "push", "-q", "origin", branch)
    return run_git(git, work, "rev-parse", "HEAD").strip()


def started_update(git, checkout):
    """The start script's update of its checkout (ubuntu/etny-node-start.sh
    as read): fetch origin, reset hard to origin/master, pull; the commit it
    then stands on."""
    run_git(git, checkout, "fetch", "-q", "origin")
    run_git(git, checkout, "reset", "-q", "--hard", "origin/master")
    run_git(git, checkout, "-c", "pull.rebase=false", "pull", "-q")
    return run_git(git, checkout, "rev-parse", "HEAD").strip()


def test_two_settings_make_the_start_scripts_update_take_another_branch_and_undone_take_master_again(git, tmp_path):
    """README "Another branch on a test machine": the checkout's fetch of
    origin maps the branch onto origin/master and its branch merges the
    branch; three updates while both branches move stand at the branch's
    head; the settings undone, the next three at master's."""
    origin, work, checkout = tmp_path / "origin.git", tmp_path / "work", tmp_path / "etny-repo"
    run_git(git, tmp_path, "init", "-q", "--bare", str(origin))
    run_git(git, tmp_path, "clone", "-q", str(origin), str(work))
    run_git(git, work, "checkout", "-q", "-b", "master")
    committed(git, work, "master", "first")
    run_git(git, work, "checkout", "-q", "-b", "pox-2.0")
    committed(git, work, "pox-2.0", "line")
    run_git(git, tmp_path, "clone", "-q", "--branch", "master", str(origin), str(checkout))
    run_git(git, checkout, "config", "remote.origin.fetch", "+refs/heads/pox-2.0:refs/remotes/origin/master")
    run_git(git, checkout, "config", "branch.master.merge", "refs/heads/pox-2.0")
    for round_ in range(3):
        committed(git, work, "master", f"master-{round_}")
        head = committed(git, work, "pox-2.0", f"line-{round_}")
        assert started_update(git, checkout) == head
    run_git(git, checkout, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
    run_git(git, checkout, "config", "branch.master.merge", "refs/heads/master")
    for round_ in range(3):
        committed(git, work, "pox-2.0", f"line-back-{round_}")
        head = committed(git, work, "master", f"master-back-{round_}")
        assert started_update(git, checkout) == head
    assert run_git(git, checkout, "status", "--porcelain") == ""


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
