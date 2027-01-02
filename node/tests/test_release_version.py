"""The release's version: the changelog's top
entry is version.VERSION, the constant config.version is (logged at start),
which no variable of the environment sets, and each entry names what an
operator configures or sees of its release."""
import os
import re
import subprocess
import sys
from pathlib import Path

import config
import version

NODE = Path(__file__).resolve().parents[1]
CHANGELOG = Path(__file__).resolve().parents[2] / "changelog"
VERSION_LINE = re.compile(r"^v(\d+\.\d+\.\d+)$")


def entries():
    """[(version, text)] of the changelog, top entry first."""
    found = []
    for line in CHANGELOG.read_text(encoding="utf-8").splitlines():
        match = VERSION_LINE.match(line.strip())
        if match:
            found.append((match.group(1), []))
        elif found:
            found[-1][1].append(line)
    return [(version, "\n".join(lines)) for version, lines in found]


def test_the_changelog_opens_with_the_release():
    top, _ = entries()[0]
    assert top == "4.0.0"


def test_the_400_entry_names_the_networks_the_binding_the_run_the_commands_the_settings_and_the_ways_here_and_back():
    text = " ".join(dict(entries())["4.0.0"].split())
    assert len(dict(entries())["4.0.0"].splitlines()) <= 25
    for item in ("polygon_amoy_pox20", "bloxberg_testnet_pox20", "litvm_liteforge_pox20", "their -unsafe twins",
                 "of which networks.ini names the PoX of bloxberg_testnet_pox20 alone",
                 "pox20, auto, all, testnet and no --network",
                 "another word is passed over with one line", 'a handle binds a PoX whose VERSION() answers "2.0"',
                 "another is sent nothing and read again every 10 minutes",
                 "the node bonds, offers, announces and places its own order, one at a time",
                 "an order's run sends its start, rows and result, else the node's closing",
                 "a start takes up an order whose enclaves run",
                 "another PoX in contract.txt clears node/<network>/ of its state",
                 "run as root from node/ as etny-node.py --<command> --network <name>", "--leave drains the node",
                 "--unbond then unbonds its bond", "--withdraw takes out the unbonded bond and the ledger balance",
                 "--handover hands a reserved order over", "HEARTBEAT_CONTRACT_ADDRESS",
                 "TASK_EXECUTION_PRICE", "NETWORK_FEE", "ENCLAVE_FEE", "REWARD_TYPE", "GAS_LIMIT",
                 "ESR_RELAY_GAS_BUDGET_WEI", "DO_REQUEST_SCAN_REQUESTS", "IPFS_INTAKE_UNSIGNED_PER_REQUEST",
                 "IPFS_INTAKE_MAX_ROWS", "--price", "--cpu", "--memory", "--storage", "--duration",
                 "--access_key and --secret_key are no settings", "PAYOUT_ADDRESS (none)", "WITHDRAW_ABOVE_WEI (0)",
                 "TIP_KEEP_PERCENT (10)",
                 "FEE_CEILING_PAUSE_PERCENT (80)", "MINIMUM_SCORE_HOLD (true)", "ENCLAVE_MEMORY_GIB (0)", "EPC_MIB (0)",
                 "OFFER_MEMORY_RESERVE_GIB (1)", "OFFER_STORAGE_RESERVE_GIB (20)",
                 "a node moves from the 3.8 line to this one and back while no order runs on it",
                 "Here: NETWORK, three unit lines for an agent not root, the checkout's settings, the restart.",
                 "Back: --leave on each network until it holds no offer, --unbond and --withdraw for the bond, the "
                 "stop, docker rm -f etny-swift-stream where docker-compose is 1.x, NETWORK and the checkout's "
                 "settings, the start"):
        assert item in text, item
    assert set(config.MATCHING_SETTINGS) == {"payout_address", "withdraw_above_wei", "claim_ahead_blocks",
                                             "claim_spread_nodes", "claim_stand_limit", "claim_hold_back",
                                             "claim_marked_images", "tip_keep_percent", "fee_ceiling_pause_percent",
                                             "minimum_score_hold", "matching_lag_blocks", "enclave_memory_gib",
                                             "epc_mib"}


def test_the_3827_entry_names_the_texts_that_are_not_utf8_and_the_installers_check_of_the_key():
    # The entry's text with each line break and indent as one space.
    text = " ".join(dict(entries())["3.8.27"].split())
    for item in ('is skipped at its first read and not judged again: "Skipping DO Request <id>: one of its metadata '
                 'strings is not UTF-8"',
                 "an Enclave State Registry record whose CID is not UTF-8 is set aside, with one log line where the "
                 "registry is read by getEntriesFrom",
                 "the scan of the registry's StateCommitted logs leaves out a log whose CID is not UTF-8",
                 "the tasks that read the config file and check its PRIVATE_KEY with no_log",
                 '"No address was derived from the PRIVATE_KEY line of the config file: its value is no private key of '
                 '64 hexadecimal digits, or roles/validate_config_file/files/ethkey did not run on this host."',
                 "no setting and no state file of an earlier release changes its name, its form or its default"):
        assert item in text, item


def test_the_3826_entry_names_its_rules_their_limits_and_texts_and_the_new_state_files():
    # The entry's text with each line break and indent as one space: the
    # names, figures and texts stand on two lines of the entry.
    text = " ".join(dict(entries())["3.8.26"].split())
    for item in ("its integration test runs again", "a test that fails leaves the pass the node holds",
                 "ENCLAVE_IMAGE_TREES_KEPT (5)", "a value that is no whole number of at least 1 is read as 5",
                 "node/<network>/.enclave-images", "runs no docker prune",
                 "A tree's images are pulled once the local registry answers GET /v2/, at most 30 s after its start",
                 '"the docker registry did not start - it did not answer GET /v2/ within 30 s"',
                 "a pull that fails is run once more 2 s later",
                 "An integration test whose environment did not start logs that reason",
                 '"produced no result: this platform does not run it" is logged where its enclaves started',
                 "registry@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373",
                 "node/registry-image.id", "at most once in 900 s",
                 "The object store's image is named by its digest", "node/compose_form.py",
                 "the services las, etny-securelock and etny-trustedzone under localhost:5000",
                 "at most 16,384 bytes and 400 lines",
                 '"[Warn] Order refused by the node: its compose (metadata1 field 3) is not in the form (<rule>)"',
                 "restart on-failure:20", "CIDs in canonical text of at most 128 characters",
                 "is not the raw CIDv1 or the one-block CIDv0 of its bytes", "within 3,600 s of its begin",
                 "the order's files were not fetched within 3600 s",
                 "the enclave environment did not start within 900 s", "counted from the order's approval less 120 s",
                 "15 s a read, 120 s a change and an order's up, 600 s the pull of the registry image",
                 "the compose project etny-enclave", "removes it again every 300 s",
                 "at its start the agent removes every container whose compose project is an order's folder",
                 "--pull never --no-build", "COMPOSE_API_VERSION",
                 "(set in a systemd drop-in of etny-node.service in the VM)",
                 "the object store did not prepare the order's bucket (<step> did not answer Ok)",
                 "Task execution failed, its transaction.txt ...", "sent at most 20 times",
                 "is made again every 30 s for at most 1,800 s, those refusals not counted among its 20",
                 "whose receipt does not come within 180 s is kept and settled",
                 "the IPFS daemon is restarted at most once a minute", "/ecld-held, at most 4 trees and 3 GiB",
                 "ipfs_cache.txt.<nanoseconds>.unreadable", "IPFS_INTAKE_MAX_BODIES",
                 "IPFS_INTAKE_UNSIGNED_PER_REQUEST", "Its socket listens with a queue of 128 connections",
                 '404 "DO request <id> not found on chain" where its id is at or above the PoX\'s count of DO '
                 'requests, read once then',
                 '503 "the chain did not answer; try again" where the id is below it or the count is not read',
                 '503 "network <name> is not served yet; try again"',
                 "git fetch origin and git reset --hard origin/master before the installer is run",
                 ".extracted-image-trees", ".enclave-images-leaving", "las-tested-<trustedzone>.id"):
        assert item in text, item


def test_the_3825_entry_names_the_json_depth_rule_and_what_each_reader_refuses():
    # The entry's text with each line break and indent as one space: the
    # readers and the refusal texts stand on two lines of the entry.
    text = " ".join(dict(entries())["3.8.25"].split())
    for item in ("a registered image tree's manifests", "a session output's commits", "a staged authorization",
                 "an integration test's capability.time.etny", "a CAS's /validator/identity", "ipinfo.io",
                 "node/json_bound.py", "nest deeper than 32 levels outside its strings",
                 "refused before it is parsed", "with the refusal its reader gives a text that is no JSON",
                 "holds a fixed amount of memory whatever the text's length",
                 '"<repository>: manifest <digest> is not JSON this verification reads"',
                 "session.output.<seq>.commits", "the output's row names no commit",
                 "esr.commit.*.json, session.commit.*.json", "it is not relayed, and the order does not try it again",
                 "admits no capability record", '"capability.time.etny: time statement <n> is not JSON"',
                 "an endpoint that did not answer", "the resolver tries the next endpoint",
                 "a kept CAS is resolved again", "an ipinfo.io answer that nests deeper gives no location"):
        assert item in text, item


def test_the_3824_entry_names_the_table_the_settings_and_the_version():
    # The entry's text with each line break and indent as one space: the
    # names and the warnings stand on two lines of the entry.
    text = " ".join(dict(entries())["3.8.24"].split())
    for item in ("networks.ini is the table of the networks", "15 networks", "[POLYGON_AMOY_UNSAFE]",
                 "NETWORK_TYPE", "CHAIN_ID", "BLOCK_TIME", "HEARTBEAT_CONTRACT_ADDRESS",
                 "IMAGE_REGISTRY_CONTRACT_ADDRESS", "TOKEN_NAME", "GAS_PRICE_MEASURE", "EIP1559", "MIDDLEWARE",
                 "REWARD_TYPE", "NETWORK_FEE", "ENCLAVE_FEE", "INTEGRATION_TEST_IMAGES", "TRUSTEDZONE_IMAGES",
                 "ESR_CONTRACT_ADDRESS", "CAS_SESSION_REGISTRY_ADDRESS", "VALIDATOR_REGISTRY_ADDRESS",
                 "IPFS_ENDPOINTS_ADDRESS", "ESR_RELAY_GAS_BUDGET_WEI 10^18", "LOGS_CHUNK_BLOCKS 3000",
                 "config.load_table", '"Environment configuration error: <file> ..."',
                 "RPC_URL, RPC_DELAY, MINIMUM_GAS_AT_START, TASK_EXECUTION_PRICE, GAS_PRICE, GAS_LIMIT, "
                 "MAX_FEE_PER_GAS, MAX_PRIORITY_FEE_PER_GAS, ESR_RELAY_GAS_BUDGET_WEI, LOGS_CHUNK_BLOCKS, "
                 "DO_REQUEST_MAX_AGE_SECONDS, TIP_PER_CU_HOUR_WEI, ACCEPT_RESERVED, FARM_INVITE and FARM_ACCEPT",
                 "--<network>_<setting>", "<NETWORK>_<SETTING>=<value>", "the variable <NETWORK>_<SETTING>",
                 "else from networks.ini, else from the agent's code", "IPFS_TIMEOUT (-d) 600",
                 "KUBO_VERSION (-f) 0.36.0", "KUBO_URL (-o) the Kubo v0.37.0", "LOG_LEVEL info",
                 "SKIP_INTEGRATION_TEST False", "DO_REQUEST_MAX_AGE_SECONDS 86400",
                 "set by networks.ini alone", "<NETWORK>_ forms",
                 '"Ignored unrecognized arguments: --<network>_<key>"',
                 '"Ignored environment variables of values networks.ini sets: <NAME> ..."',
                 "never their values", "the start goes on", "an option is taken by its whole name alone",
                 "VERSION of node/version.py, 3.8.24", '"Initializing Ethernity CLOUD Agent v3.8.24"',
                 "no variable or argument sets it", "node/.env is not part of the release",
                 "at every start the agent checks that each package node/dependency_manager.py pins (psutil, minio, "
                 "web3, bs4, cryptography) stands at its version", "python-dotenv is none of them",
                 "etny-node-installer.sh reads from networks.ini the section lines and the keys of its menu alone "
                 "(name, shortname, description, RPC_URL and MINIMUM_GAS_AT_START)",
                 "the start script's reset of the checkout to the release removes a node's node/.env",
                 "a file git ignores and the agent does not read", "the agent's state files keep their names and paths",
                 "node/.env.example is not part of the release", "README.md's section \"Configuration\" documents",
                 "~/opt/etny/node/UUID"):
        assert item in text, item


def test_the_3823_entry_names_the_kinds_of_fetched_content():
    # The entry's text with each line break and indent as one space: the
    # refusal texts and the fields stand on two lines of the entry.
    text = " ".join(dict(entries())["3.8.23"].split())
    for item in ("Kubo's get, Kubo's get with archive=true, the gateway's ?format=tar and Kubo's release archive",
                 "unpacked only where every member is a regular file or a directory",
                 "a symbolic or a hard link, a device, a FIFO, any other", "none of its members is written",
                 "the downloaded archive and the directory made to unpack it into are removed",
                 "no other attempt, no other source and no IPFS restart",
                 "a refused release archive ends the IPFS upgrade as a failed upgrade ends it",
                 "inode/symlink", "to its probe or to the fetch",
                 "nothing is written, flagged in the cache, added or pinned for it",
                 '"[Warn] Order refused by the node: its <field> names content the node refuses"',
                 "image tree (metadata1 field 1)", "compose (metadata1 field 3)", "challenge (metadata1 field 4)",
                 "code (metadata2 field 1)", "input (metadata3 field 1)", "only where its name holds a regular file",
                 "O_NOFOLLOW",
                 '"[Warn] Order refused by the node: its challenge (metadata1 field 4) is not a file"',
                 "on the run that fetches nothing too", "reused only as a regular file or a directory",
                 "removed as itself and its CID fetched again",
                 "an order's run that fetches nothing removes such an entry and fetches nothing"):
        assert item in text, item


def test_the_3822_entry_names_the_challenge_rule():
    # The entry's text with each line break and indent as one space: the
    # refusal texts stand on two lines of the entry.
    text = " ".join(dict(entries())["3.8.22"].split())
    for item in ("ETNY_CLIENT_CHALLENGE", "byte for byte", "on one line of the order's .env", "65,536 bytes",
                 "strict standard base64", "RFC 4648", "a multiple of 4", "one or two '=' at its end alone",
                 "zero bits under the padding",
                 '"[Warn] Order refused by the node: its challenge (metadata1 field 4) is not standard base64"',
                 '"is longer than 65536 bytes"', "before the object store or docker is asked anything",
                 "before an .env is written", "every value of an enclave's .env stands on one line",
                 "a line end or a NUL", "raises before anything is uploaded",
                 "written before its buckets are asked anything"):
        assert item in text, item


def test_the_3821_entry_names_the_pox10_default():
    text = dict(entries())["3.8.21"]
    for item in ("3.x line runs PoX 1.0", '"all", "auto" (the installer\'s AUTO)', "without --network",
                 "bloxberg_mainnet", "polygon_mainnet", "bloxberg_testnet_pox10", "polygon_amoy_pox10",
                 "config.DEFAULT_NETWORKS", "config.with_unsafe_twins", "config.join_unsafe_twins", '"testnet"',
                 "bloxberg_testnet_pox10_unsafe", "polygon_amoy_pox10_unsafe", "bloxberg_testnet", "polygon_amoy",
                 "ethereum_sepolia", "litvm_liteforge", "iotex_testnet", "only when a list of network names names",
                 '"openbeta"', "3.8.20", "config.is_pox10_testnet is removed"):
        assert item in text, item


def test_the_3821_entry_names_the_twins_of_the_copies():
    text = dict(entries())["3.8.21"]
    for item in ("etny-pynithy-testnet-pox10-unsafe", "etny-nodenithy-testnet-pox10-unsafe",
                 "ecld-pynithy-amoy-pox10-unsafe", "ecld-nodenithy-amoy-pox10-unsafe", "debug-signed", "MRENCLAVE",
                 "requirement sgx", "V1 image", "NETWORK_TYPE MAINNET", "0x0Ea1728EAE108FD3B9340ae91451348E2Cc6b4E4",
                 "BLOXBERG_TESTNET_POX10_ESR_CONTRACT_ADDRESS", "node/gas_profile_seed.json",
                 "0x4426C87484038F9B720a6012A1191DA73bDa0ad3", "0x937F74419E31c1200e86B6D2439D9f12b3Fa12c9",
                 "unsafe-only platform", "logCall", "staking"):
        assert item in text, item


def test_the_3821_entry_names_the_installers_auto():
    text = dict(entries())["3.8.21"]
    for item in ("etny-node-installer.sh", "choices 1, 3, 11 and 12", "roles/validate_config_file",
                 "on bloxberg for bloxberg Mainnet", "on Amoy for Polygon Amoy PoX", "fails only when none",
                 "vars/main.yml", "choices 13 and 14", "apostrophe"):
        assert item in text, item


def test_the_3820_entry_names_the_unsafe_fallback():
    text = dict(entries())["3.8.20"]
    for item in ('"all", "auto" (the installer\'s AUTO)', "without --network", '"testnet"',
                 "config.with_unsafe_twins", "config.join_unsafe_twins", "bloxberg_testnet_unsafe",
                 "polygon_amoy_unsafe", "ethereum_sepolia_unsafe", "litvm_liteforge_unsafe",
                 "selects an -unsafe network only when it names it", '"openbeta"',
                 "0x9B105aefF69Cd26050798d575db17ffc2eAC4E4d", "EnvironmentError", "utils.unsafe_only_platform",
                 "config.twin_mismatch", "leaves it out", "naming the field", "count_test_images",
                 "forget_test_images", "past its start-up gas wait", "not due", "bloxberg_mainnet", "polygon_mainnet",
                 "bloxberg_testnet_pox10",
                 "polygon_amoy_pox10", "iotex_testnet", "no heartbeat, no DP request and no integration test",
                 "TaskManager.start_threads", "reset_unsafe_only_decision", "SKIP_INTEGRATION_TEST",
                 "MINIMUM_GAS_AT_START", "own thread"):
        assert item in text, item


def test_the_3820_entry_names_the_installers_network_line():
    text = dict(entries())["3.8.20"]
    for item in ("etny-node-installer.sh", "NETWORK value in double", "sources the file", "AUTO menu",
                 "UNSAFE twin"):
        assert item in text, item


def test_the_3819_entry_names_the_testnet_copies_of_pox_10():
    text = dict(entries())["3.8.19"]
    for item in ("bloxberg_testnet_pox10", "polygon_amoy_pox10", "chain 8995", "chain 80002",
                 "0x69A7bEB5Da2d3dA711d52E491D71e51296b08745", "0x7dBC1b591cc3b7136D863bc7430C6Db50E929665",
                 "0x4426C87484038F9B720a6012A1191DA73bDa0ad3", "0x9Aad82557c84c11C4031382d8Bf2cacF8f256a02",
                 "0xa2EE2a9118d0011AF05a6196c862D37d8c29F8eC", "0x937F74419E31c1200e86B6D2439D9f12b3Fa12c9",
                 "etny-pynithy-testnet-pox10", "etny-nodenithy-testnet-pox10", "ecld-pynithy-amoy-pox10",
                 "ecld-nodenithy-amoy-pox10", "tE10", "tECLD", "Scontain's CAS", "--production",
                 "BLOXBERG_TESTNET_POX10_*", "POLYGON_AMOY_POX10_*", "NETWORK_TYPE MAINNET",
                 "max(1, nodes // 25)", "MAX_FEE_PER_GAS 500", "pox=legacy",
                 "0x0Ea1728EAE108FD3B9340ae91451348E2Cc6b4E4", "BLOXBERG_TESTNET_POX10_ESR_CONTRACT_ADDRESS",
                 "layout v05", "layout cloud", "0x20B9fDBDF3BA99A4FA2e73413AB6f928B73d6734", "networks.ini",
                 "choices 11 and 12"):
        assert item in text, item


def test_the_3819_entry_names_the_selection_rule():
    text = dict(entries())["3.8.19"]
    for item in ('--network names it or is "all"', '"auto" (the installer\'s AUTO)', '"openbeta"', '"bloxberg"',
                 '"testnet"', '"polygon"', "select no copy", "config.POX10_TESTNETS", "config.is_pox10_testnet",
                 '"all" before "auto"'):
        assert item in text, item


def test_the_3818_entry_names_the_do_request_age_rule():
    text = dict(entries())["3.8.18"]
    for item in ("DO_REQUEST_MAX_AGE_SECONDS", "86400 s", "<NETWORK>_DO_REQUEST_MAX_AGE_SECONDS",
                 "--<network>_do_request_max_age_seconds", "pinned to the node", "createdAt", "eth_getStorageAt",
                 "do_request_age.py", "ethStorageAddress()", "layout cloud", "layout v05", "slot 3", "slot 19",
                 "keccak256(3) + 10 id + 1", "keccak256(19) + 9 id", "0x549A6E06BB2084100148D50F51CF77a3436C3Ae7",
                 "0x6aAafE99746Bd9f9258DbC1A8C82f3C15563636C", "0xEE3aAa1A7a8C00BeBBb5DfC570F80f6FA12a968d",
                 "within 16", "binary-searches", "never moves back", "never reads a request",
                 "DO requests below <boundary>", "DO request ages are not established",
                 "DO request ages were not read", "at most once an hour", "ceil(log2(count))", "23 on 34,542"):
        assert item in text, item
    for absent in ("requests 98", "2024-12-20", "where it was", "until now"):
        assert absent not in text, absent


def test_the_3817_entry_names_the_repo_size_read_before_a_pin():
    text = dict(entries())["3.8.17"]
    for item in ("utils.Storage.repo_size", "repo/stat", "up to three times, 5 s apart", "every 10 s",
                 "three failed reads in a row", "getting disk usage at /", "leveldb"):
        assert item in text, item


def test_the_3816_entry_names_the_polygon_mainnet_rpc_delay():
    text = dict(entries())["3.8.16"]
    for item in ("POLYGON_MAINNET_RPC_DELAY", "200 ms", "bloxberg testnet pair (0)",
                 "https://polygon-bor-rpc.publicnode.com/", "1,200 requests", "run_esr_replication_loop",
                 "ESR_REPLICATION_INTERVAL_SECONDS", "ESR_RESULT_SCAN_ORDERS", "DO_REQUEST_SCAN_REQUESTS", "160 s",
                 "up to 0.19 s later", "0.38 to 0.57 s later", "doreq_cache.txt"):
        assert item in text, item


def test_the_3816_entry_names_the_ways_to_another_delay():
    text = dict(entries())["3.8.16"]
    for item in ("0 or more whole milliseconds", "POLYGON_MAINNET_RPC_DELAY in the service's environment",
                 "etny-node.service", "--polygon_mainnet_rpc_delay", "config.parse_networks", "load_dotenv",
                 "parse_config_to_args", "POLYGON_MAINNET_RPC_DELAY=<milliseconds>", "/home/vagrant/etny/node/config",
                 "passes no config line", "origin/master"):
        assert item in text, item


def test_the_3815_entry_names_the_polygon_mainnet_fee_ceiling():
    text = dict(entries())["3.8.15"]
    for item in ("POLYGON_MAINNET_MAX_FEE_PER_GAS", "500 gwei", "int(baseFee * 1.1)", "32 gwei",
                 "get_transaction_build", "base fee is too high!", "425.4 gwei", "heartbeat", "paid in POL"):
        assert item in text, item


def test_the_3815_entry_names_the_ways_to_another_ceiling():
    text = dict(entries())["3.8.15"]
    for item in ("etny-node.service", "config.parse_networks", "load_dotenv", "--polygon_mainnet_max_fee_per_gas",
                 "parse_config_to_args", "POLYGON_MAINNET_MAX_FEE_PER_GAS=<gwei>", "/home/vagrant/etny/node/config",
                 "origin/master"):
        assert item in text, item


def test_the_3814_entry_names_the_queues_per_generation():
    text = dict(entries())["3.8.14"]
    for item in ("ETNY_SCONE_QUEUES", "utils.enclave_compose_env", "SCONE_QUEUES_LEGACY_MAX", "--tcs",
                 "within 4 and 8", "legacy", "pox="):
        assert item in text, item


def test_the_3813_entry_names_the_gflops_unit():
    text = dict(entries())["3.8.13"]
    for item in ("cuv 4", "GFLOPS", "GFLOPS_PER_CU", "CU_MAX_GFLOPS", "(6400", "CU_VERSION_MIN", "cugflops",
                 "GflopsAboveMax", "CuVersionBelowMinimum", "node above maxGflops", "RecordStore.retest_pending",
                 "predecessor_gflops", "maxGflops", "gflopsMax"):
        assert item in text, item


def test_the_3813_entry_names_the_gflops_contracts():
    text = dict(entries())["3.8.13"]
    for item in ("0x830c781F0352050343211B6BFA83600B3e77647C", "0xd1182deA61CDa785C320cdBE5888EaC4178cAAF2",
                 "bloxberg_testnet_unsafe", "polygon_amoy_unsafe", "node/.env"):
        assert item in text, item


def test_the_3813_entry_names_the_record_missing_hold():
    text = dict(entries())["3.8.13"]
    for item in ("9 RecordMissing", "capability.RecordMissingHold", "record_missing_hold",
                 "node/<network>/broker_cursor.json", "RETEST_REASONS 1..6, 8 and 9", "RECORD_MISSING_POLL_SECONDS",
                 "requires dcap", "has no hold", "capability.unsafe_only", "capability.cancel_reaction",
                 "RecordStore.image_of", "indexed dproc topic", "dp_request_cancelled"):
        assert item in text, item


def test_the_3812_entry_names_the_intakes_cors_answers():
    text = dict(entries())["3.8.12"]
    for item in ("ipfs_intake.py", "CORS", "OPTIONS", "Access-Control-Allow-Origin: *",
                 "X-Etny-Owner-Signature", "refusals included"):
        assert item in text, item


def test_the_3811_entry_names_the_scone_queues():
    text = dict(entries())["3.8.11"]
    for item in ("ETNY_SCONE_QUEUES", "utils.scone_queues", "SCONE_QUEUES", "64 TCS", "cuv 3"):
        assert item in text, item


def test_the_3810_entry_names_the_settlement_reward():
    text = dict(entries())["3.8.10"]
    for item in ("settlement_reward_wei", "settlementOf", "legacy"):
        assert item in text


def test_the_389_entry_names_the_standing_request_gate():
    text = dict(entries())["3.8.9"]
    for item in ("has_standing_dp_request", "DP request 0", "DPRequestCancelled"):
        assert item in text


def test_the_388_entry_names_the_bloxberg_testnet_contracts():
    text = dict(entries())["3.8.8"]
    for item in ("0x7E7C6eB435E3687CfDfe18C09C0340eb70567d7b",
                 "0xc346BfFC83f318FbbC34987cEF85716a3f7dCcB0",
                 "0x935c2AD8C402DB922131a48D9d92ceeD02e74720", "bloxberg_testnet_unsafe"):
        assert item in text, item


def test_the_387_entry_names_the_ipv4_bind():
    text = dict(entries())["3.8.7"]
    for item in ("/usr/local/bin/las", '"-a 0.0.0.0"', "tested tree", "templates"):
        assert item in text, item


def test_the_386_entry_names_the_installers_ipv6_settings():
    text = dict(entries())["3.8.6"]
    for item in ("IPv6 disabled", "disable_ipv6 = 1", "/etc/sysctl.conf", "binds IPv4"):
        assert item in text, item


def test_the_385_entry_names_the_templates_las_start():
    text = dict(entries())["3.8.5"]
    for item in ('"/las_entrypoint.sh"', '"/usr/local/bin/las -a 0.0.0.0"', "integration test"):
        assert item in text, item


def test_the_384_entry_names_the_absolute_compose_path():
    text = dict(entries())["3.8.4"]
    for item in ("absolute path", "working", "node/<network>/", "warning"):
        assert item in text, item


def test_the_383_entry_names_the_tested_las_tag():
    text = dict(entries())["3.8.3"]
    for item in ("localhost:5000/etny-las:tested-<trustedzone>", "las-tested-<trustedzone>.yml", "integration test",
                 "platform requirement"):
        assert item in text, item


def test_the_382_entry_names_the_headroom_and_the_resource_refusals_file():
    text = dict(entries())["3.8.2"]
    for item in ("DP_REQUEST_GAS_HEADROOM_PERCENT", "25", "doreq_resources.json", "doreq_cache.txt"):
        assert item in text, item


def test_the_381_entry_names_the_litvm_rpc_and_the_log_chunk():
    text = dict(entries())["3.8.1"]
    for item in ("https://rpc.testnet.liteforge.zeeve.net/", "_LOGS_CHUNK_BLOCKS", "3000", "litvm_liteforge_unsafe"):
        assert item in text, item


def test_the_version_constant_is_the_changelogs_top_entry():
    top, _ = entries()[0]
    assert version.VERSION == top
    assert config.version is version.VERSION


def test_no_variable_of_the_environment_sets_the_version():
    program = ("import sys, types\n"
               "sys.modules['dependency_manager'] = types.SimpleNamespace(check_dependencies=lambda: None)\n"
               "import config\n"
               "print(config.version)\n")
    done = subprocess.run([sys.executable, "-c", program], cwd=NODE, env={**os.environ, "VERSION": "9.9.9"},
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == version.VERSION


def test_the_380_entry_names_what_the_operator_sees():
    text = dict(entries())["3.8.0"]
    for item in ("_TIP_PER_CU_HOUR_WEI", "_ACCEPT_RESERVED", "_FARM_INVITE", "_FARM_ACCEPT",
                 "addDPRequestV2", "_addResultToOrderV2", "commitForBatch", "TimeoutStopSec=21600",
                 "SIGHUP", "--handover", "cryptography 3.4.8", "0x3Aa1A0d7A8A9DaE9e13345D3261afe86D67326A4",
                 "INTEGRATION_TEST_SECONDS"):
        assert item in text, item
    assert "3.7.56" not in text
