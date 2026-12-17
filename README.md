# Ethernity NODE

This repository provides requirements and setup instructions to enable Ethernity NODE capabilities on a computing system.

## Hardware requirements:

### CPU

Lists with SGX feature enabled are maintained by Intel at: 

[SGX with Intel® ME](https://ark.intel.com/content/www/us/en/ark/search/featurefilter.html?productType=873&2_SoftwareGuardExtensions=Yes%20with%20Intel%C2%AE%20ME)
[SGX with Intel® SPS and Intel® ME](https://ark.intel.com/content/www/us/en/ark/search/featurefilter.html?productType=873&2_SoftwareGuardExtensions=Yes%20with%20both%20)

### BIOS

SGX must be set to ENABLED by the system owner via BIOS.

### Compatible Systems

List of compatible systems:

A list of SGX compatible systems that support Intel SGX is maintained here:
<https://github.com/ayeks/SGX-hardware>

### Tested systems

We have tested successfully the following hardware:
DELL Optiplex 5040

## Software requirements:

Currently the following operating systems are suported:

```
Ubuntu 20.04
Ubuntu 22.04
Ubuntu 24.04
Slackware 15-current
Debian 12.0
```

We are planning support for the following operating systems:

```
Fedora
Rocky
AlmaLinux
```

## Automated Installation

This installer provides an easy way to automate the installation process of an Ethernity Node as much as possible.

Features:
-	Automates the system update, kernel update (5.0.0-050000-generic for ubuntu 18.04 and 5.13.0-41-generic for ubuntu 20.04) and runs the ansible-playbook installation process
-	Asks the user to generate (using the “ethkey” tool) or to input wallet details from console (node and result)
-	Checks wallet balance for Bergs (continues only if Bergs > 0)
-	Validates wallet for wrong input 
-	Prevents the user to continue if the node wallet  is the same as the result wallet
-	Restarts the system automatically after the system and kernel is updated

### 1. Clone the repository to the home folder and run it
```
$ cd && git clone https://github.com/ethernity-cloud/mvp-pox-node.git
$ cd mvp-pox-node
$ ./etny-node-installer.sh
```

### 2. Run the script again after system restart
```
$ cd mvp-pox-node
$ ./etny-node-installer.sh
```

## Maual Installation

### 1. Install ansible

```bash
$ sudo apt update
$ sudo apt -y install software-properties-common
$ sudo apt-add-repository --yes --update ppa:ansible/ansible
$ sudo apt -y install ansible
```


### 2. Clone the repository

```
$ git clone https://github.com/ethernity-cloud/mvp-pox-node.git
```


### 3. Install the kernel with SGX support

```bash
$ cd mvp-pox-node
$ sudo ansible-playbook -i localhost, playbook.yml \
  -e "ansible_python_interpreter=/usr/bin/python3"
```

After the first run of the script, the new kernel(with SGX support) is installed and the following message will be displayed:

```
ok: [localhost] => {
    "msg": "The kernel has been updated, a reboot is required"
}
```

Reboot the system as requested.


### 4. Create config file (please use your own wallets):

```bash
$ cd mvp-pox-node
$ cat << EOF > config
ADDRESS=0xf17f52151EbEF6C7334FAD080c5704D77216b732
PRIVATE_KEY=AE6AE8E5CCBFB04590405997EE2D52D2B330726137B875053C36D94E974D162F
RESULT_ADDRESS=0xC5fdf4076b8F3A5357c5E395ab970B5B54098Fef
RESULT_PRIVATE_KEY=0DBBE8E4AE425A6D2687F1A7E3BA17BC98C673636790F1B8AD91193C05875EF1
EOF
$
```


### 5. Start the node

```bash
$ cd mvp-pox-node
$ sudo ansible-playbook -i localhost, playbook.yml \
  -e "ansible_python_interpreter=/usr/bin/python3"
```

After the second run of the script the node should be successfully installed and the following message will be seen on the screen:

```
ok: [localhost] => {
    "msg": "Ethernity NODE installation successful"
}
```

### 6. Check if the service is running correctly.

Service status can be seen by running the below command.

```
systemctl status etny-vagrant.service
```

## Upgrading

To upgrade to the latest version, please use the automated installer by running the following commands:
```
$ cd && cd mvp-pox-node
$ git fetch origin
$ git reset --hard origin/master
$ ./etny-node-installer.sh
```

`git reset --hard` puts the files of the release in place; `config` and `Vagrantfile`, which hold the node's own settings, are no files of the release and stay as they are. A file of the release that was changed on the host is put back. The agent in the VM takes the release when its service next starts: `sudo systemctl restart etny-vagrant`.

## Configuration

The agent takes its settings from four places, in this order: its
command-line arguments, the environment of its service, the table
`networks.ini`, and its code. The operator's `config` file reaches it as
arguments: the start script passes every line `KEY=value` of it but
`PRIVATE_KEY` (the argument `-k`) and `NETWORK` (`-n`) as the argument
`--<key in lower case> <value>`. A systemd drop-in of `etny-node.service`
sets variables of the service's environment. The agent takes an option by
its whole name alone, never by a prefix of it, and passes over an option it
does not define, naming it in the warning `Ignored unrecognized arguments:
...`.

### `networks.ini`, the table of the networks

`networks.ini`, at the repository's root, holds one section for each network
the agent serves. The installer's menu is its numbered sections, which hold
`name`, `shortname`, `description`, `RPC_URL` and `MINIMUM_GAS_AT_START`;
`polygon_amoy_unsafe`, no choice of the menu, has the section
`[POLYGON_AMOY_UNSAFE]`. The agent reads every section (`node/config.py`
`load_table`) as the network its `shortname` names; any other key is the
value of the setting `<NETWORK>_<KEY>` of that network. A section holds:

- the network's release facts, which the table alone sets: `NETWORK_TYPE`
  (`MAINNET` or `TESTNET`), `CHAIN_ID`, `BLOCK_TIME` (seconds),
  `CONTRACT_ADDRESS` (the PoX), `HEARTBEAT_CONTRACT_ADDRESS`,
  `IMAGE_REGISTRY_CONTRACT_ADDRESS`, `TOKEN_NAME`, `GAS_PRICE_MEASURE` (the
  unit of the gas settings), `EIP1559`, `MIDDLEWARE`, `REWARD_TYPE`,
  `NETWORK_FEE`, `ENCLAVE_FEE`, `INTEGRATION_TEST_IMAGES` (the trustedzones
  the node tests) and `TRUSTEDZONE_IMAGES` (the network's trustedzones, a
  name followed by `:sgx` for one that runs without a CAS), and where the
  network has them `ESR_CONTRACT_ADDRESS` (the Enclave State Registry),
  `CAS_SESSION_REGISTRY_ADDRESS`, `VALIDATOR_REGISTRY_ADDRESS` and
  `IPFS_ENDPOINTS_ADDRESS` (the ethernity-cas contracts);
- the release facts of PoX 2.0 matching where the network's value is not
  the agent's (`node/config.py` `NetworkConfig`): `BEAT_GAS_ALLOWANCE`, the
  gas a heartbeat is given above its estimate while late claims are pending
  (690000 on the bloxberg testnet pair; the code's 1200000 elsewhere),
  `MATCHING_PAGE_ENTRIES`, the roll entries one page of the copy's rebuild
  reads (650 on the bloxberg testnet pair, 1450 on the LiteForge pair; the
  code's 800 elsewhere), and `PROBE_IMAGE`, the registry name of the memory
  probe of each enclave size with `{size}` for the size in GiB (none on any
  network: the code's empty name, under which no probe runs);
- the network's defaults of the operator's settings below that the table
  gives.

A line holds no `;`, `#`, quote or backslash but in a comment. A file the
agent cannot read, a line it cannot read, and a network or a release fact
without a default in the agent's code the file lacks stop the start with
`Environment configuration error: <file> ...`, naming the line, the section
or the network.

A release fact set by the operator changes nothing, and the start goes on:
a `config` line of one reaches the agent as an option it does not define,
named in the warning `Ignored unrecognized arguments: ...`; a variable of
one in the service's environment (`<NETWORK>_<FIELD>` of a release fact,
`ESR_CONTRACT_ADDRESS`, `CAS_SESSION_REGISTRY_ADDRESS`,
`VALIDATOR_REGISTRY_ADDRESS`, `IPFS_ENDPOINTS_ADDRESS` and their
`<NETWORK>_` forms) is named in the one warning `Ignored environment
variables of values networks.ini sets: ...`. The warnings name options and
variables alone, never their values.

### The operator's settings of a network

Each is read from the argument `--<network>_<setting>`, else from the
variable `<NETWORK>_<SETTING>` of the service's environment, else from the
network's section of `networks.ini`, else from the agent's code
(`<network>` is the network's name in lower case, as `-n` takes it,
`<NETWORK>` the same in capitals):

| Setting | Default |
|---|---|
| `RPC_URL`: the network's RPC | the table |
| `RPC_DELAY`: milliseconds slept before most chain calls | the table |
| `MINIMUM_GAS_AT_START`: the gas the wallet holds before the network starts | the table |
| `TASK_EXECUTION_PRICE`: the offer's price | the table |
| `GAS_PRICE`, `GAS_LIMIT`, `MAX_FEE_PER_GAS`, `MAX_PRIORITY_FEE_PER_GAS`: in `GAS_PRICE_MEASURE` | the table |
| `ESR_RELAY_GAS_BUDGET_WEI`: the relay gas of one order | the table where it sets one, else `ESR_RELAY_GAS_BUDGET_WEI` (10^17 wei) |
| `LOGS_CHUNK_BLOCKS`: the blocks one `eth_getLogs` call reads | the table where it sets one, else 9000 |
| `DO_REQUEST_MAX_AGE_SECONDS`: the age past which a DO request takes no order | `DO_REQUEST_MAX_AGE_SECONDS` (86400) |
| `TIP_PER_CU_HOUR_WEI`, `ACCEPT_RESERVED`, `FARM_INVITE`, `FARM_ACCEPT` | the code: 0, true, empty, true |
| `PAYOUT_ADDRESS`: the rewards wallet named on a network with PoX 2.0 matching | the code: empty |
| `CLAIM_AHEAD_BLOCKS`: the blocks before its step a mandated node claims | the table where it sets one (2 on the bloxberg testnet pair), else 0 |
| `CLAIM_SPREAD_NODES`, `CLAIM_STAND_LIMIT`: the spread and the stand limit of a node that is not mandated | the code: 8, 2 |
| `CLAIM_HOLD_BACK`, `CLAIM_MARKED_IMAGES` | the code: false, false |
| `TIP_KEEP_PERCENT`, `FEE_CEILING_PAUSE_PERCENT`, `MINIMUM_SCORE_HOLD` | the code: 10, 80, true |
| `MATCHING_LAG_BLOCKS`: the blocks below the head the copy of the roll reads | the code: 1 |
| `ENCLAVE_MEMORY_GIB`, `EPC_MIB`: the enclave memory and the EPC the offer states at most; 0 for the bench record's | the code: 0, 0 |

The settings of PoX 2.0 matching, from `PAYOUT_ADDRESS` on, take any text as
their argument: a value that is not of the setting's type (a whole number,
or a boolean as `true` or `false`), or a number below 0, is read as the
setting's default with one warning that names its variable, and the start
goes on.

### The settings of no network

Each is read from its argument where it has one, else from its variable of
the service's environment, else from the agent's code. A setting without an
argument is read from the environment alone: a `config` line of it reaches
the agent as an option it does not define.

| Variable | Argument | Default |
|---|---|---|
| `IPFS_SWARM`: the swarm peers, newline-separated multiaddrs | `--ipfs_swarm` | the bootnode `ipfs.ethernity.cloud` |
| `IPFS_CONNECT_URL` | `-l`, `--ipfs_connect_url` | `/ip4/127.0.0.1/tcp/5001/http` |
| `IPFS_TIMEOUT` (seconds) | `-d`, `--ipfs_timeout` | 600 |
| `IPFS_GATEWAY_URL` | `--ipfs_gateway_url` | `https://ipfs.ethernity.cloud` |
| `KUBO_URL`: the Kubo release archive installed below `KUBO_VERSION` | `-o`, `--kubo_url` | Kubo v0.37.0, linux-amd64 |
| `KUBO_VERSION` | `-f`, `--kubo_version` | 0.36.0 |
| `LOG_LEVEL`: `debug` logs at DEBUG | none | info |
| `SKIP_INTEGRATION_TEST` | none | False |
| `DO_REQUEST_MAX_AGE_SECONDS` | none | 86400 |
| `ESR_RELAY_GAS_BUDGET_WEI` | none | 10^17 |
| `ENCLAVE_IMAGE_TREES_KEPT`: the image trees whose images docker keeps; a value that is no whole number of at least 1 is read as 5, with one warning | none | 5 |
| `COMPOSE_API_VERSION`: handed to docker-compose where it is `auto` or a version number | none | unset |
| `OFFER_MEMORY_RESERVE_GIB`, `OFFER_STORAGE_RESERVE_GIB`: the memory and the storage an offer on a network with PoX 2.0 matching keeps back, in GiB; a value that is no whole number of at least 0 is read as the default, with one warning | none | 1, 20 |

The mirror's settings (`REPLICATION_ONLY`, `IPFS_INTAKE_BIND`) and the
replication's (`ESR_REPLICATION_INTERVAL_SECONDS`, `ESR_MIN_FREE_STORAGE_GB`,
`IMAGE_REGISTRY_SCAN_BLOCKS`, `REGISTERED_*`) are variables of the
environment alone, named in their sections below. The payload intake's
settings, in the environment: `IPFS_INTAKE_MAX_BYTES` (104857600) the
largest body; `IPFS_INTAKE_RETENTION_SECONDS` (86400) how long an accepted
block stays pinned at most; `IPFS_INTAKE_MAX_BODIES` (4) the body bytes it
holds at once, in bodies of the largest size (503 past it);
`IPFS_INTAKE_MAX_CHAIN_READS` (32) its chain reads at once (503 past it);
`IPFS_INTAKE_MAX_ROWS` (1024) the rows of a request it reads for one
upload; `IPFS_INTAKE_HEADER_SECONDS` (30) and `IPFS_INTAKE_READ_SECONDS`
(30) the time of a request's line and headers and of one read of its
connection; `IPFS_INTAKE_BODY_BYTES_PER_SECOND` (65536) the least rate of a
body (408 below it); `IPFS_INTAKE_UNSIGNED_PER_REQUEST` (300) the payloads
of one request without its owner's signature (429 past it). The agent's own arguments
are `-k`/`--privatekey`, `-n`/`--network`, `-c`/`--cpu`, `-m`/`--memory`,
`-s`/`--storage`, `-b`/`--bandwidth`, `-t`/`--duration`, `-e`/`--endpoint`,
`-u`/`--access_key`, `-p`/`--secret_key`, `-v`/`--price`, and `--handover`
and `--appoint` (section "The 2.0 PoX").

The agent's version is `VERSION` in `node/version.py`. The agent reads no
`.env` file.

## Networks and platforms

`-n`/`--network` names the networks the agent runs (`node/config.py`): the mainnets `bloxberg_mainnet` and `polygon_mainnet`, the testnet copies of their PoX 1.0 `bloxberg_testnet_pox10` and `polygon_amoy_pox10`, the PoX 2.0 testnets `bloxberg_testnet`, `polygon_amoy`, `ethereum_sepolia` and `litvm_liteforge`, `iotex_testnet`, and the `-unsafe` networks `bloxberg_testnet_pox10_unsafe`, `polygon_amoy_pox10_unsafe`, `bloxberg_testnet_unsafe`, `polygon_amoy_unsafe`, `litvm_liteforge_unsafe` and `ethereum_sepolia_unsafe`. The 3.x line of the agent runs PoX 1.0; this 4.x line runs PoX 1.0 and PoX 2.0. Without `-n`, or with `all` or `auto` (the installer's AUTO), the agent loads the mainnets and the testnet copies of PoX 1.0 (`config.DEFAULT_NETWORKS`), each copy joined with its `-unsafe` twin (`config.with_unsafe_twins`); a twin whose chain, protocol contract or heartbeat contract is not its network's is left out with a warning naming the field (`<twin> does not run with <network>: ...`), and the network runs alone. The legacy name `testnet` loads `bloxberg_testnet_pox10` joined with `bloxberg_testnet_pox10_unsafe`; `openbeta`, `bloxberg` and `polygon` load mainnets, which have no `-unsafe` network. The PoX 2.0 testnets, their `-unsafe` twins and `iotex_testnet` run only when named: a list of network names loads exactly the networks it names, an `-unsafe` network only when it is named.

A network whose PoX is 1.0 or 2.0 is also named by a word that ends in that generation, `_pox10` or `_pox20` (`config.GENERATION_WORDS`). The word selects the network its name selects, in any letter case; beside `all` or `auto` it changes nothing of their selection. In a list of network names a word adds nothing when the list also gives its network's name or an earlier word for it, so a network named by both is run once; a name is run at each place it is given:

| Network | Name | Generation word |
|---|---|---|
| bloxberg mainnet, PoX 1.0 | `bloxberg_mainnet` | `bloxberg_pox10` |
| Polygon mainnet, PoX 1.0 | `polygon_mainnet` | `polygon_pox10` |
| bloxberg testnet, PoX 2.0 | `bloxberg_testnet` | `bloxberg_testnet_pox20` |
| bloxberg testnet, PoX 2.0, `-unsafe` | `bloxberg_testnet_unsafe` | `bloxberg_testnet_unsafe_pox20` |
| Polygon Amoy, PoX 2.0 | `polygon_amoy` | `polygon_amoy_pox20` |
| Polygon Amoy, PoX 2.0, `-unsafe` | `polygon_amoy_unsafe` | `polygon_amoy_unsafe_pox20` |
| bloxberg testnet's copy of PoX 1.0 | `bloxberg_testnet_pox10`, `bloxberg_testnet_pox10_unsafe` | the name of the copy |
| Polygon Amoy's copy of PoX 1.0 | `polygon_amoy_pox10`, `polygon_amoy_pox10_unsafe` | the name of the copy |
| IoTeX testnet | `iotex_testnet` | none |
| Ethereum Sepolia | `ethereum_sepolia`, `ethereum_sepolia_unsafe` | none |
| LitVM LiteForge | `litvm_liteforge`, `litvm_liteforge_unsafe` | none |

A network's settings and files are kept under its name, whichever word selects it: `<NAME>_<SETTING>` in the operator's `config` and the service's environment, the argument `--<name>_<setting>`, its section of `networks.ini`, the directory `node/<name>/`, the intake route `/payload/<name>/` and the network of `--handover --network`, which takes either word. A variable or an argument under a generation word that is not a name sets nothing. The installer's list (`networks.ini`) ends the line of each network the table above gives a word with that word, and writes the names into the `NETWORK` line of the node's `config`.

A testnet comes in two kinds. The testnet copies of PoX 1.0 run trustedzones signed `--production` and provisioned by Scontain's CAS, as the mainnets do; `bloxberg_testnet`, `litvm_liteforge` and `ethereum_sepolia` run trustedzones provisioned by that chain's ethernity-cas validator set, which admits an enclave on a DCAP quote, and the set validates their orders in full, as on mainnet. Both need a platform that produces a DCAP quote (requirement `dcap`, the default for a name in `<NETWORK>_TRUSTEDZONE_IMAGES`). `bloxberg_testnet_pox10_unsafe`, `polygon_amoy_pox10_unsafe`, `bloxberg_testnet_unsafe`, `polygon_amoy_unsafe`, `litvm_liteforge_unsafe` and `ethereum_sepolia_unsafe` have the chain and contracts of the network they are named after and run only that network's `-unsafe` trustedzones (`etny-pynithy-testnet-pox10-unsafe`, `etny-nodenithy-testnet-pox10-unsafe`; `ecld-pynithy-amoy-pox10-unsafe`, `ecld-nodenithy-amoy-pox10-unsafe`; `etny-pynithy-testnet-unsafe`, `etny-nodenithy-testnet-unsafe`; `ecld-pynithy-amoy-unsafe`, `ecld-nodenithy-amoy-unsafe`; `ecld-pynithy-litvm-testnet-unsafe`, `ecld-nodenithy-litvm-testnet-unsafe`; `ecld-pynithy-ethereum-sepolia-unsafe`, `ecld-nodenithy-ethereum-sepolia-unsafe`), which are debug-signed, self-sign their certificate from their measurement and contact no CAS: any platform with hardware SGX runs them (requirement `sgx`, written `name:sgx`), EPID-only and SGX1 with or without FLC included. On the PoX 2.0 testnets the validators judge their orders with the derived-signer check waived. Loaded together with the network it is named after, an `-unsafe` network joins it as one handle on their shared contract, from the same wallet, on the same chain and RPC, waiting at start for that network's `MINIMUM_GAS_AT_START` and sending its heartbeat to that network's heartbeat contract; when a list of network names names both, a twin whose chain, protocol contract or heartbeat contract is not its network's stops the start with an error. The installer's AUTO runs each testnet copy of PoX 1.0 with its `-unsafe` twin on the copy's RPC, wallet and gas, and checks the wallet's gas on the mainnets' and the copies' chains: bloxberg for `bloxberg_mainnet` and `bloxberg_testnet_pox10`, Polygon for `polygon_mainnet`, Amoy for `polygon_amoy_pox10`.

The agent runs a trustedzone only after an integration test has passed on this platform: the trustedzone's own (`<NETWORK>_INTEGRATION_TEST_IMAGES`), or one that covers its requirement. A DCAP platform therefore runs both kinds; a platform whose CAS-provisioned test fails and whose `-unsafe` test passes runs the `-unsafe` trustedzones alone, and a joined testnet handle sends its network's heartbeat once any of its trustedzones runs. The platform is unsafe-only (`utils.unsafe_only_platform`) once an `-unsafe` test passed and every other integration test of the counted handles failed at least once, holds no pass and is not due to run again. A handle counts once it is past its start-up gas wait; one waiting for gas, one whose RPC does not answer and one whose construction raised do not. On an unsafe-only platform a handle without an `-unsafe` trustedzone (the mainnets, a testnet loaded without its twin, `iotex_testnet`) stops: no heartbeat, no DP request, no integration test, logged once (`The platform runs the -unsafe trustedzones alone and this network has none: ...`). Under the default selection the mainnets stop and the joined copies of PoX 1.0 run their `-unsafe` trustedzones alone and send their heartbeat to the copies' heartbeat contracts (bloxberg `0x4426C87484038F9B720a6012A1191DA73bDa0ad3`, Amoy `0x937F74419E31c1200e86B6D2439D9f12b3Fa12c9`). The decision holds until the agent's next start or the daily scheduler restart, which make it again: a platform that has passed a CAS-provisioned test by then (the joined testnet handles keep retrying theirs) runs its mainnets again. The names it runs are logged at start (`Platform meets dcap and sgx: runs ...`), advertised in its DP request's `metadata4` (`trustedzones=<names>;ipfs=<peer id>`), and a DO request whose image metadata names another trustedzone (field 2) is not taken, with the reason logged. Mainnet has no `-unsafe` network. An order's enclaves run with the LAS of a trustedzone tree that passed the integration test, not the LAS bundled in the dApp's own tree: the pass keeps the LAS reference it ran (`localhost:5000/etny-las:latest`) in `node/<network>/las-tested-<trustedzone>.yml` and, in `node/<network>/las-tested-<trustedzone>.id`, the tested tree with the image ID of its LAS, the one the agent read when it pulled the tree (`{"tree": <tree>, "id": <image ID>}`), and tags that image `localhost:5000/etny-las:tested-<trustedzone>`; the order's LAS image name is tagged from that ID, asked of docker by ID (logged as `The LAS of <trustedzone>'s tested tree runs this order's enclaves`). Every las service starts as the agent's template starts it: `/las_entrypoint.sh` with `/usr/local/bin/las -a 0.0.0.0`. A pass replaces what an earlier pass kept: a tree whose compose has no las service leaves an empty LAS file and no ID file, and a pass whose LAS ID was not read keeps neither file. A trustedzone without a test of its own takes the tested LAS of one with the same platform requirement; a recorded pass loaded at start without a kept LAS of its tested tree runs its test again, and so does one whose tested LAS an order finds docker does not hold (logged as `The tested LAS of <trustedzone> (<image ID>) is not held by docker; its integration test runs again`); until a tested LAS is held the order runs its tree's own. The agent runs no `docker image prune`. At every environment's start the agent reads the records and tested LAS files of every network folder under `node/` and names every image they keep and its own registry image again by their IDs; for each tree that left its record (one it cannot read keeps what it names: nothing is removed then) it removes the tree's holder names, each of the form's references under `localhost:5000` that still names the tree's image, and an image only where no name holds it and the reads of the registry image's and the object store's IDs answered: nothing another network keeps, never the registry image or the object store's image. A tree whose images a drop could not remove stays in `node/<network>/.enclave-images-leaving` (the newest 15) and is tried again at the next start. The LAS is in no enclave's measurement.

## An order's run

The registry an order's images are pulled from runs from the image ID of `registry@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373`, which the agent also names `etny-agent-registry:<that digest>`. The agent keeps the image's ID in `node/registry-image.id` and asks docker by that ID first at a process start. Where an order's images are pulled, the agent runs the registry container from that ID on `localhost:5000` and pulls once the registry answers `GET /v2/` there with status 200, asked every 0.1 s (each request at most 2 s, through no proxy) for at most 30 s after `docker run` and within the start's deadline; the log line `Pulling the enclave images of <tree> from the registry, which answered <seconds> s after its start` gives the wait, and no answer by then ends the start with `the docker registry did not start - it did not answer GET /v2/ within 30 s`. A `docker pull` that exits other than 0 is logged and run once more 2 s later; the second failure ends the start with its error, and a pull ended at its time limit is not run again. The agent makes sure docker holds the registry image at its start and before it places an order, approves a reserved order or starts an integration test; while docker does not, it pulls it from Docker Hub at most once every 900 s and for at most 600 s, outside the lock of its state, places and approves no order, keeps no request it refuses for a test that has not passed as refused, holds each due test back for 60 s at a time, and logs each change of that state once with the last line the pull printed. A reserved order is approved only after every check of its request that needs no fetch: its strings below and its trustedzone (metadata1 field 2: one of the network's whose integration test passed on this platform; one not passed yet is judged again at the next tick). No text of a request is quoted into a result or a log line beyond 64 characters.

A DO request is taken, and an order of it run, only where the strings it names for the image tree, the compose and the challenge (its image metadata, exactly six fields beginning `v3`), the code and the input, where it names one, are CIDs in canonical text of at most 128 characters; another request is skipped with the field named in the log, an order of one is closed with a refusal before anything is fetched, and a reserved order of one is not approved (logged once). Nothing of these fields is trimmed, and the code and the input metadata each need a field 1.

An order's challenge is fetched before its other files and read as bytes: it is the value of `ETNY_CLIENT_CHALLENGE`, byte for byte, on one line of the order's `.env` only where it is at most 65,536 bytes of strict standard base64 (RFC 4648: a length that is a multiple of 4, the 64 characters of the alphabet, one or two `=` at its end alone, zero bits under the padding), clause 1 of the validators' form of a stored challenge, and only where the request names it by its raw CIDv1 (`b` and the lowercase base32 of `0x01 0x55 0x12 0x20` and the sha2-256 digest of its bytes), the one the runners' add gives a challenge since 2026-10-01, or, on a network that is not PoX 2.0, by the CIDv0 Kubo's default add gives its bytes as one chunk, the CID runner releases before 2026-10-01 name it by; the cases of each network are the `cid_cases` of `node/tests/challenge_form_clause1.json`; any other challenge (white space or a line end anywhere, a NUL, `#`, a quote, a byte outside ASCII) closes the order with `[Warn] Order refused by the node: its challenge (metadata1 field 4) is not standard base64` (or `is longer than 65536 bytes`), and a challenge named by any other CID (on a PoX 2.0 network any CIDv0; on another a CIDv0 other than the one-chunk CIDv0 of its bytes; on both a CIDv1 of a dag-pb node, of another codec or hash function, or of other bytes) with `... is not the raw CIDv1 of its bytes` on a PoX 2.0 network and `... is not the raw CIDv1 or the one-block CIDv0 of its bytes` on another, before anything else of it is fetched and before the object store or docker is asked anything for it. The challenge is read only where `lstat` reads a regular file at its name, opened with `O_NOFOLLOW`: any other entry, or none, closes the order with `... is not a file`, and a read that raises with `... is not read`. The run that fetches nothing (the eleventh) removes an entry of the order's files that is no regular file or directory as itself before the challenge is read, and holds the stored challenge, compose, code and input to their CIDs (a regular file whose bytes give the CID); where one is not, the order closes as one whose files IPFS did not give.

An order's compose is fetched after its challenge and before its image tree, read as bytes by the agent's reader and held to the form (`node/compose_form.py`, its cases in `node/tests/compose_form_cases.json`): at most 16,384 bytes, 400 lines and 512 bytes a line of printable ASCII and line feeds (a carriage return only before a line feed); block mappings and lists, plain, quoted and flow-list values, no anchor, alias, tag, block scalar, flow mapping or document marker, a `$` only in `${ETNY_SCONE_QUEUES:-4}`; the services `las`, `etny-securelock` and `etny-trustedzone` alone (`etny-trustedzone` always), each with the keys and values of its kind. A compose outside the form closes the order with `[Warn] Order refused by the node: its compose (metadata1 field 3) is not in the form (<rule>)` before its tree, its code or its input is fetched, a bucket is prepared or docker is asked anything for it. An order's `docker-compose.yml` (`node/<network>/orders/<order id>/`) holds the services the compose has, with `SCONE_QUEUES` the agent's count where the compose names it, `SCONE_CAS_ADDR` the CAS resolved from the chain where the network names a ValidatorRegistry, a validator answers and its address is of the form's pattern, `restart: on-failure:20` for every service, and every las started with `/las_entrypoint.sh` and `/usr/local/bin/las -a 0.0.0.0` (a pynithy tree's LAS then writes no `/var/log/las.log` and runs without its image's watchdog). A heap or stack size is 1 to 13 digits with no unit or one of K, M, G in either case, the SDKs' own rule with a bound of digits.

The `up` of an enclave environment runs with `--pull never --no-build` where the node's docker-compose takes `--pull never`. The agent reads docker-compose's version and the options of its `up` (`docker-compose version --short`, `docker-compose up --help`) once at its start and logs them. Each option of the help is read whole, its lines joined up to the next option's, so that no wrapping of the help changes the reading: `up` takes `--pull never` where it lists `--pull` with a value and names no list of values without `never` (v5.6.1's lines, and the line Compose v2 documents, whole or wrapped; 1.25.5's help lists no `--pull`). A node provisioned since 2026-10-01 holds the Compose v2 plugin as `docker-compose` (measured: v5.6.1 takes `--pull never`); a node provisioned before it holds docker-compose 1.25.5 (Compose v1), whose `up` takes no `--pull`: there `up` runs with `--no-build` alone, and only once `docker image inspect` of every image the compose's services name exits 0, so that it pulls nothing; a service whose image docker does not hold starts no environment. On an engine whose least API is above 1.25, Compose v1 1.25.5's `up -d --no-build` exits 1 (`client version 1.25 is too old. Minimum supported API version is 1.40` on docker 29.9.2) and exits 0 with `COMPOSE_API_VERSION=auto` (set in a systemd drop-in of `etny-node.service` in the VM): docker-compose is given `COMPOSE_API_VERSION` where the agent's process sets it to `auto` or to a version number (1 to 3 digits, a dot, 1 to 3 digits), and not where it sets another value, which the agent's start says in one line. An integration test holds its registered compose to the same form.

Every docker and docker-compose command has a time limit at which its process group is ended (SIGTERM, then SIGKILL 10 s later): 15 s a read (5 s the `docker inspect` and `docker logs` of the enclave waits), 120 s a change, 120 s an `up`, 600 s the registry image's pull and the object store's `up`.

On a PoX 2.0 network (one whose PoX answers `pricingVersion()`; a network is taken as another only where that call reverts, and an answer that does not decode, like a read that does not answer, is read again up to ten times, three seconds apart, after which the network's handle is not built and serves no order) an order has one deadline up to its enclaves' start: 900 s, the start time-out of an order placed while no parameter set is in force, counted from the order's approval on chain (`orderApprovedAt`), set on the node's clock, less 120 s for the started row (the receipt wait before the row is sent again), for the run that sends the order's started row: one of an order whose row the node has not recorded (`orders/<id>/started_row`), a row sent whose receipt the node did not record among them. A run of an order whose started row is recorded (one that takes the order up again after a restart of the process, or after a send of its result that did not confirm) counts the 900 s from its own begin, with no margin. Where the approval's time is not read within 30 s, or reads 0, the deadline counts from the run's begin. Each fetch attempt (the swarm pin, the get and the gateway's tries and the waits between them), each call of the object store and each request of its client, the chain reads after the preparation, the registry image's pull and the docker commands of the start take what is left of it, and the order closes when it passes, as one whose environment did not start. On every other network an order's fetches end 3,600 s from its begin (`the order's files were not fetched within 3600 s`), and the 900 s count from the end of the fetches. An integration test's fetches take those two deadlines on every network, and its compose and image tree the bounds in bytes of an order's: a test whose fetch is ended at its deadline or its bound fails. The CAS resolution of an order's compose, the reads that open its gas ledger and its handover state (a read the deadline ends is taken as one that failed, and the start that follows closes the order), and the backstop's re-run of an integration test before the order's fetches (its registry read, registry image pull, fetches, start, enclave wait and reads, the test ended there counting as failed) take what is left of the order's deadline as well; the removal of the test's environment and bucket takes its own bounds. A get's body is read until the deadline alone: a timer shuts its socket down then. Past the deadline inside the start the order's containers and networks are removed by the project's label, the registry with them.

The gets of an order and their bounds in bytes, each counted on what the get writes: the challenge 65,537 bytes and the compose 16,385; on a PoX 2.0 network the image tree 2,147,483,648 bytes (`ORDER_TREE_MAX_BYTES`), which also bounds the size its root states (Kubo's `files/stat` of the root: `CumulativeSize` of a directory, `Size` of a file), read through Kubo before the tree is fetched, and the code and the input together 104,857,600 bytes (`ORDER_DATA_MAX_BYTES`). An integration test's registered compose is held to 16,385 bytes and its registered image tree to 2,147,483,648 bytes (`ORDER_TREE_MAX_BYTES`). These bounds are constants of the agent, which no setting changes. Each answer holds at most what is left of its bound and its archive's framing: 4,096 bytes, and for a directory 2,048 bytes for each member up to the 65,536 members an unpack takes. A get that reaches its bound is ended, what it staged removed, its pin released, and the order refused with `its <object> holds more than <bound> bytes` (`... states <n> bytes at its root, more than <bound>` for the stated size, `... was sent as an archive longer than <n> bytes, ...` for an answer); a get that ends without its content gives back the bytes it counted.

The swarm pin made for a get with a bound in bytes is watched every 10 s once it has reported its first block: the bytes of the object's own DAG Kubo holds are held to what is left of the bound, a 64th of the bound and 1 MiB, and where they pass it the pin is ended and the order refused as at its bound. The count is the agent's own walk of the DAG's blocks (`Storage.local_size`): from the root, each block is asked once however many links reach it, a raw block by `block/stat` (its `Size`) and a dag-pb block by `block/get` (its bytes, at most 2 MiB, and its links, read by one strict rule of the dag-pb messages; no UnixFS message is read), every call with `offline=true`, so that each is the read of one block Kubo holds and asks no peer, at most 8 at once; a block Kubo does not hold counts nothing and its links are not followed, and the raw blocks an earlier count of the same pin counted are counted with no call. A count not given ends the pin at that ask: a DAG the walk does not read (a block of a codec other than raw and dag-pb; a dag-pb block the rule refuses or of more than 2 MiB; more than 262,144 blocks; an error Kubo answers), or a walk not done within the ask's own bound of 20 s (each call is given what is left of it as Kubo's time-out and the request 30 s more, a chosen margin: an ask ends within 20 s where Kubo ends its calls at their time-out, and at most 30 s later, 50 s, where Kubo gives no answer then and requests ends the call). Such an end is neither a refusal of the content nor a failure of the providers, which are not redialled, and the fetch makes no further swarm pin of that CID: it asks the gateway where one is configured, whose answer is counted as it is written, and ends where none is. The 20 s are three times the 5.4 s the walk took, 8 calls at once, on a 3 GiB tree held whole with its blocks out of the page cache (Kubo 0.43.1 on a non-rotational disk; 5.1 s on Kubo 0.37.0 on the same disk), rounded up to a multiple of 10 s.

The gets after an order's start (a session's input, a predecessor's input, an ESR state object staged for the enclave) each end within 900 s, each attempt given what is left of it, and on a PoX 2.0 network at most `ORDER_DATA_MAX_BYTES`; one that reaches a bound sets its row or object aside for the order.

What Kubo holds of a tree whose fetch its deadline ended (the blocks of a pin that landed, or of one ended before it landed) is held by an MFS reference of the tree's root, `/ecld-held/<seconds>-<cid>`, made before the fetch releases its pin, so that a later fetch of the tree fetches only the blocks the hold did not keep; Kubo keeps a referenced tree's blocks through every garbage collection while it collects everything else (measured on Kubo 0.43.1). The holds stand in Kubo across restarts of the agent and are bounded by one pass, made before every garbage collection the agent asks and before a hold is made, which lists them in Kubo and measures their trees (the agent's walk of each tree's blocks, as the pin's count above, ended once a tree's count passes 3 GiB), 60 s in all for its listing and its measurements where Kubo ends its calls at their time-out (each call is given what is left of the 60 s as Kubo's time-out and the request 30 s more, so that the listing and the measurements end within 90 s where Kubo gives no answer at its time-out, and each removal after them within 90 s): it ends a hold that is 24 h old (so a hold past its age ends at the first pass after it, the next collection or the next hold), a hold whose name is no hold's or states a time ahead of the clock, a hold whose tree's bytes it did not read (the walk did not read the tree, or its 60 s ended first), a hold whose own tree passes 3 GiB, and then, oldest first, the holds while more than 4 stand or the bytes Kubo holds of their trees pass 3 GiB together; a new hold is made only after that pass, where its own tree's bytes were read and do not pass 3 GiB and every removal of the pass was answered (a hold whose removal Kubo did not answer stands to the next pass and counts as standing). After every pass at most 4 holds stand, and their trees hold, as that pass measured them, at most 3 GiB of Kubo's blocks together. The end of every other fetch of a held tree, of a file or a directory and whatever that end (its content, a stall, a refusal, a get that timed out, its deadline for a file), ends the tree's holds, so that a tree whose later fetch ends otherwise than by its deadline is fetched again from the blocks Kubo's collection leaves; only the end by its deadline of a directory's fetch makes the tree's hold anew. A taker of the holds waits for another at most 60 s and goes on without them: a collection is then asked without its pass, no hold is made, or a fetch's end leaves the holds to the next pass. No hold holds a garbage collection of the agent off.

An environment is ended by the removal of the containers and networks that carry the project's label, with their anonymous volumes, read back: it stays marked up, and what stands is logged, until a read-back answers that nothing stands. Every removal of the agent names containers by its fixed names (`etny-securelock`, `etny-trustedzone`, `las` and `registry` at an order's start; `etny-securelock`, `etny-trustedzone`, `etny-validator` and `las` at the process's start) and by the project's label alone. At its start the agent also removes every container whose compose project is an order's folder. Within an order, that removal is made and read back before the order's bucket is cleaned and made; where anything of it stands, or a listing does not answer, the order closes as one whose environment did not start (`the containers of an earlier environment were not removed (...)`). While the last read-back of any removal of an environment did not answer that nothing stands, the node places and approves no order; the state is logged once, and the removal of the order's start is made again with no order, under the task slot, at the next placement or approval once 300 s have passed since the last one. The start reads the registry container's removal back before any container of the compose starts, and an integration test that raises removes its environment and its bucket. The containers of a node are `etny-securelock`, `etny-trustedzone`, `las` and `registry` while an order or a test runs, `etny-swift-stream`, and the shared LAS whose name begins with `las_`.

The six refusal texts of the challenge are `is not standard base64`, `is longer than 65536 bytes`, `is not the raw CIDv1 of its bytes` (on a PoX 2.0 network), `is not the raw CIDv1 or the one-block CIDv0 of its bytes` (on another), `is not a file` and `is not read`.

An order's files are kept under `node/<network>/orders/<order id>/` whatever the agent's working directory; the agent removes no order's folder. An order runs only on a bucket the object store prepared for it: the clean-up of its bucket (`<trustedzone>-v3`) and of `etny-bucket-integration` (every object, each version and delete marker of it included, each removed by the version ID the store's listing of versions gives, `null` among them, and by its name where the listing gives none, then the bucket, and the store read back to hold no bucket of the name), the creation of its bucket (a bucket that call made) and the uploads of `payload.etny`, `input.txt` and `.env` each answer Ok, or the order closes with `Task execution failed, the object store did not prepare the order's bucket (<step> did not answer Ok)` before any enclave starts, nothing after that call asked of the store and nothing of the bucket read, relayed or posted; an exception of the store's client counts as no Ok. The deadline of a preparation is the thread's that prepares: the store's calls other threads make meanwhile hold none, and an upload sends its parts one at a time from the preparing thread. Within a preparation a request the store did not take (a connection refused or reset before an answer, a status 500, 502, 503 or 504 with no body) is sent again 1 s later for as long as the deadline lets it, and a step it ends is logged as one whose requests the store did not take, not as one the store answered; a step the deadline ends holds its bucket back as one that did not answer Ok, and the order closes as one whose environment did not start. While the last preparation of a trustedzone's bucket, or of the integration bucket, did not answer Ok, the node places and approves no order of that trustedzone (of any trustedzone for the integration bucket); the state is logged once, and the step that did not answer Ok is made again with no order's files, under the task slot, at the next placement or approval of the trustedzone once 300 s have passed since the last try, each try within 120 s: the clean-up alone; for a creation the clean-up, the creation and the clean-up; for an upload the clean-up, the creation, the upload of an empty object `etny-store-probe` and the clean-up; a try whose calls each answer Ok ends the hold, and each try past the third that does not is logged as an error. An integration test's bucket is prepared as an order's (the earlier environment removed and read back, the clean-up, the creation and the `.env` upload, every answer read); a test whose bucket is not prepared fails and starts no enclave. An upload makes no bucket. One call of the store restarts it at most three times, the calls it makes and its retries of itself included.

An order whose `transaction.txt` or `result.txt` the agent does not take closes with `Task execution failed, its transaction.txt ...` or `... its result.txt ...`, the text naming the rule and nothing of the file (`utils.RESULT_TRANSACTION_REFUSALS`; the cases are `node/tests/result_transaction_cases.json`). `result.txt` is copied into the order's folder in pieces, at most `ORDER_DATA_MAX_BYTES` on a PoX 2.0 network, and pinned from that file. Every other object the agent reads from an order's or an integration test's bucket is read the same way, its size first and its body in pieces, up to a bound of its own on every network, each at least the widest the released trustedzones and securelocks write: an ESR authorization (`esr.commit.*.json`, `session.commit.*.json`) 1,024 bytes, `esr.authorizations.json` 262,401, `state.<key>.cid` 128, `session.wallet.proof` and `session.output.<seq>.proof` 512, `session.output.<seq>.commits` 32,768, `context_test.etny` 128, `capability.etny` 4,096 and `capability.time.etny` 1,024; one past its bound, or not read, is taken as one not staged or not written. `state.<key>.enc` and `session.output.<seq>.bin` are bounded at a chosen figure, `ORDER_DATA_MAX_BYTES`, on a PoX 2.0 network; each is read into a new file of the spool of pending pins (`node/<network>/pending_pins/bucket-object.<random>.read`), filed there under its CID and pinned from it, the one copy of its bytes on disk until its pin is recorded, nothing of it written to the order's folder; a read that a stopped process left in the spool is removed at the spool's next drain. One call of the order's wait reads at most 256 of each kind. An object pinned for the order is recorded with the CID published for it (a state object's `state.<key>.cid`, an output's proof), and is neither read, counted nor queued again while that CID stands; one whose bytes do not give that CID, or which the order's bound refuses, is not read again in the order while that CID is published for it, and is read again once another is. On a PoX 2.0 network the bytes pinned of one order's state objects and outputs are at most ten times `ORDER_DATA_MAX_BYTES`.

A result transaction mined with a status other than 1 is a failed send: at most 20 failed sends of one result, 5 s apart, beside the sends that wait for the wallet's funds, which are not counted, and the sends the RPC refuses because a transaction of the wallet holds the result's nonce (an earlier send of the result among them), which are not counted either for at most 1,800 s (`RESULT_NONCE_HELD_SECONDS`) and not past 3,600 s (`RESULT_SEND_GRACE_SECONDS`) after the order's deadline: the agent then waits 30 s, settles the order's kept row and commit transactions once and its started row (its receipt, read by its hash, records the row), and builds the result again, said at WARNING once and then at most once a minute; the order is read before each one after a failure, and an order read CLOSED or CANCELLED ends them, while OPEN, which an RPC replica behind the chain answers, and a status not read let them go on. A DO request is recorded as done only once the result of its order was sent and confirmed; a send that ended otherwise leaves it unrecorded. A backstop's re-run of an integration test that the order's deadline ends, or does not let begin, leaves the test's failure count and its retry time as they stood.

## Fetches from IPFS

Each fetch says whether it expects a file or a directory: the image tree is a directory; the compose, the challenge, the code, the input, a session's input rows, a predecessor's input rows and the ESR state objects are files. Kubo is asked first (for the challenge, the code and the input the gateway first), with its plain `get` (a tar with no compression; measured on Kubo 0.43.1 for directories, a pinned tree of 1.1 GB in about 5 s), and with no other call of `get`; the gateway is asked for the tar archive (`?format=tar`) of a file as of a directory, with no content coding (`Accept-Encoding: identity`), its raw bytes written, and no page of it is read; an answer of the media type `inode/symlink` (a Kubo gateway's answer to the plain URL of a UnixFS symbolic link) is content the node refuses before any byte of its body is read, and the `?format=tar` answer the agent asks for such a link (`application/x-tar` with one symbolic link member, measured on Kubo 0.43.1) is refused by the unpacking. A cached CID is fetched again where its entry is not the file or the directory asked; the CIDv0 of a file longer than 262,144 bytes is fetched again at each order.

The agent unpacks a tar itself, reading it as a plain tar archive and no other format: the first end-of-archive block ends the reading, and the answer is whole only where one follows the last member and the bytes between each file's data and its 512-byte boundary are all zero. It takes members only of the regular-file type (no contiguous or sparse file) and directories, below the CID by plain segments, each below the CID's directory or a directory an earlier member named, so that it makes no directory no member names: at most 139 segments and 579 bytes a path below the CID (the deepest path of a docker registry's layout), 255 bytes a segment (the longest name ext4 takes) and 65,536 members an archive, each name once, a directory excepted, which may be named again; a member whose creation fails for its own name or kind (a name too long, an entry that exists, a path component that is no directory or is a directory, too many levels of symbolic links) refuses the archive. Where a file is asked, the archive is one regular member named by the CID; where a directory is asked, its first member is named by the CID. Content of the other kind than the one asked, and an archive that holds a link, a device or any other member, is refused whole at the member that shows it, on Kubo's road and the gateway's alike: the refusal is logged once with the CID and its reason, the fetch makes no further attempt and fetches nothing after it, the pin the fetch made is released as below, and an order whose tree or file is refused is closed with `[Warn] Order refused by the node: its <field> names content the node refuses`, the field whose fetch was refused.

A `get` of Kubo that ends in a connection error or a time-out (no connection within `IPFS_TIMEOUT`, no response within it, a read of the body that waits longer once the response began, or the text of an error status not read) closes its connection and then probes the daemon with `version`, with a time-out of 10 s for the connection and for each read. Where the daemon answers, the `get` gave a broken answer. A `get` that timed out after it was sent (a time-out of the connection is taken as a connection error) is not asked of Kubo again in that order: the gateway is asked for the CID once, with one try, and where it does not serve it the fetch ends with no further attempt; a later fetch of the CID in the order (a session's row at the next tick, the next staging of an ESR state object) asks neither Kubo nor the gateway, and an ESR state object so ended is left out of the next orders' stagings for a growing wait. So is an ESR state object whose staging any other cause in its content ended (its get past its bound in time or in bytes, content the node refuses, fetched bytes that do not give its CID): it is not asked again in the order, and the wait (600 s, doubling at each further such end up to 6 h) is forgotten once a staging writes it; one whose staging the node's own object store, IPFS daemon or disk ended (no connection, an answer not stored, an upload not answered Ok) is asked again at the next staging and not deferred. A local daemon that does not answer is restarted, at most once a minute by a monotonic clock, with the drain of the pending pins and a garbage collection once it answers again (a reconnect within the minute drains and collects nothing), and the gateway is asked; the `systemctl restart ipfs` process is ended after 180 s, which ends systemctl and not the unit's job in systemd, and after such an end the next restart reads the unit's `ActiveState` first and issues no command while it is `activating`, `deactivating` or `reloading` or is not read; a thread waits at most 190 s for another's restart, and no call to Kubo's API is made while a restart is decided. The construction's `systemctl start` and `stop` of ipfs are ended after 180 s too, and a handle waits at most 190 s for another's version check. A garbage collection of the agent (the cleanup's, the one after a restart) is skipped while a registered-image attempt runs or a gateway fetch's add has not yet asked its pin, and a timer closes its request 600 s after it began; the close waits for a read under way, which ends at its own time-out (`IPFS_TIMEOUT`). The replication-only agent's hourly collection, made under the registered-image lock, is the same call (held off while such an add has not asked its pin, and closed by the same timer); its hour counts from a collection that answered to its end, and one held off, ended or failed is asked again at the next registered-image attempt.

An answer that is no whole archive of the kind asked (an error status of Kubo's `get`, a body that is empty, cut, followed by other bytes, holding other bytes than zero between a file's data and its block boundary, whose first member is not named by the CID, or that is not read as a plain tar archive, and a gateway's answer that states a content coding) is a failed attempt: the gateway may still be asked, and an order whose fetch fails after its last attempt is closed with `Error: cannot download files from IPFS`. A pin is the fetch's own where Kubo answered pin/ls that the CID was not pinned before the pin was made (by the fetch, or by the read of a session's or a predecessor's input row or an ESR state object just before it). It is released when the fetch ends without the content, whatever the reason, by the last holder of the CID in the process to end (a fetch, a replication road, the node's own pin of a result or a state object), and stays where the pin cache of any network of the process names the CID; a pin that stood stays; a fetch of the CID that begins while its release runs waits for the release's end. The process has one IPFS connect URL (`IPFS_CONNECT_URL`) for every network, so one Kubo; another agent process on the same Kubo keeps its own holders and pin caches. An empty `IPFS_GATEWAY_URL` is no gateway. An answer the node's disk does not take (no space, no inode, an I/O error) ends the fetch at once: no restart, no gateway, no further attempt.

Everything a fetch writes, the answer and what is made of it, stands in one staging directory beside the destination (`<cid>.<random>.unpacking`), the whole answer written before it is read, each file and, on Linux, each directory synced before the result is renamed in. An image tree stays named in the agent's file of extracted trees through a replacement of its directory, which is moved aside to `<cid>.<random>.removing`, renamed back where the replacement fails, and removed; the image tree pass forgets a named tree whose directory is absent. The leftover pass of the cleanup removes, once they are an hour old and whatever `IPFS_PIN_RETENTION_DAYS` and `IMAGE_TREE_RETENTION_DAYS` say, the `<cid>.<random>.removing` and `<cid>.<random>.unpacking` entries, the released agent's answer files `<cid>.tar.gz` and `temp_<cid>.tar`, and the `.writing` files a stopped write leaves. What the agent adds to Kubo after a gateway fetch is read from disk while it is sent, one file at a time, and added unpinned (`pin=false`); the fetched CID is recorded first and pinned once the add answered, the one CID the agent pins and records.

A session's input row, a predecessor's input row and an ESR state object are checked against their digest or their CID in blocks and uploaded to the object store from one copy of the file the fetch wrote, made with one open of it (a predecessor's row from its spool file, which holds checked copies alone), so what is uploaded is what was checked. A successor's spool thread and its replay staging thread spool a predecessor's inputs one at a time, the second answering the spool the first wrote, so neither removes the other's staging; the lock of the spools is held over the steps that touch the spool's directory alone, and each thread may fetch the input.

The pin cache, `node/<network>/ipfs_cache.txt`, names the CIDs the agent pinned or fetched, each in canonical text: one object for every thread of a network, whose lock no thread holds while the file is written. The file is written whole, beside itself and moved over it: a change outside a batch asks for a write at once, and the changes of one cleanup pass, or of one replication round, ask for one at its end, an earlier write another thread asks for carrying them sooner; a change inside a batch asks for no write, and adds none to the writing of another thread. It is synced at most once every 60 s (`PIN_CACHE_SYNC_SECONDS`, a chosen value), whatever the number of writes; a write moved without a sync rests on ext4's rule for a rename over a file under its default `data=ordered` and `auto_da_alloc` (the earlier whole write or the new one after a loss of power), and a stop of the process leaves the file as its last write. A load drops every key that is no CID in canonical text and reads a timestamp that is no finite number, 0 or less, or later than the load as the load's time; a file that does not parse (no JSON, no UTF-8, arrays and objects nested deeper than 32 levels) is kept as `ipfs_cache.txt.<nanoseconds>.unreadable` and the cache starts empty, and where it cannot be renamed, or its read raises an error of the disk, nothing is written over it. An image tree's manifests, a session output's commits and a staged authorization of an order's bucket, an integration test's capability time statements, the pin cache's file, a CAS's REST answer and ipinfo.io's answer are read through `node/json_bound.py`, which refuses a text whose arrays and objects nest deeper than 32 levels, found by a scan of the text before it is parsed, with the refusal each reader gives a text that is no JSON. The scan reads one character of the text a step and holds a fixed amount of memory whatever the text. Each of those texts but the pin cache's file reaches the reader bounded in bytes: a manifest at most 1 MiB, the commits 32,768 bytes, an authorization and the time statements 1,024 bytes each, a CAS's answer 65,536 bytes read within the resolver's probe time-out (`CAS_RESOLVER_PROBE_TIMEOUT`, 10 s) and ipinfo.io's 16,384 bytes within 10 s, each answer read in pieces and ended once it passes its bytes or its time, and handed to the reader as the bytes that came, by no charset a header names. The replication of DO request inputs, protocol results, session rows, reservation templates, ESR state and the latest CAS session bodies pins and records a CID only in canonical text, so a body that is not the latest ages out after the retention; the agent reads a session's input rows, a predecessor's input rows and a fence's state CIDs the same way: a row or record whose CID is none, or a session's input row whose seq is no decimal number below 256 (the trustedzones' 256 inputs a session), is set aside with one log line, and the rows after it are read; a predecessor's input row of such a seq is passed over as a row of another format, with no line. Every row's order id the agent reads (an input, an output and a wallet row, a staged wallet attestation; the agent writes the started row and reads none) is read only as 1 to 78 ASCII digits, an output row's seq and ack as a session's seq (a decimal number below 256 with no leading zero) and its code as an optional `-` and 1 to 10 ASCII digits, each before `int()`; a row with any other such field is a row of another format (an output row of an unread ack acknowledges no input). A pin asked with no IPFS connection is not recorded as made; a replication round whose IPFS connection is missing connects again first, asking no restart, and one that stays without a connection asks Kubo nothing and says so in one line. The node's own results and ESR state objects are recorded once Kubo stored and pinned them, and their spool is removed only once a write of the file that holds the record has ended; an add that answers another CID than the bytes give has that CID's pin removed, unless a pin cache or a holder of the process names it. The replication and these pins hold their CID among the agent's fetches while they pin and record it, so a fetch of the same CID that ends without the content leaves them the pin; a holder that begins while a release of its CID runs waits for the release's end. A cleanup pass connects a Storage marked not connected once, asking no restart, and a hash to keep whose pin raises is logged and the pass goes on. The cleanup (at most once per `IPFS_CLEANUP_INTERVAL_MINUTES`) unpins an entry older than `IPFS_PIN_RETENTION_DAYS` and, once Kubo answered the unpin, removes the entry and the file or directory its CID names directly under `node/<network>/` and directly under `node/`, whatever its name begins with, an image tree excepted, which its own pass removes; an entry whose unpin was not asked stays for the next pass. The cleanup also removes, unpinning nothing, a file or directory directly under `node/<network>/` named by a CID that the cache does not name, that is no image tree and not kept, once its own modification time is older than `IPFS_PIN_RETENTION_DAYS`. The image tree pass and the leftover pass read `node/` as they read `node/<network>/` and remove there exactly the same names: an image tree is a directory named by a CID in canonical text that holds a docker registry's layout (one of another name is left, and said once, but for the leftover pass's own `<cid>.<random>.removing` and `.unpacking`), the keep set under `node/` is the network's own, and the leftover pass also removes `ipfs_cache.txt.<nanoseconds>.unreadable` once it is more than 30 days old and a newer one exists, counting only a name whose 19 digits are a time not later than the pass.

## The testnet copies of PoX 1.0 (release 3.8.19)

`bloxberg_testnet_pox10` and `polygon_amoy_pox10` are testnet copies of the
mainnets' PoX 1.0. `bloxberg_testnet_pox10` is bloxberg mainnet's 1.0
contract code on chain 8995: the PoX
`0x69A7bEB5Da2d3dA711d52E491D71e51296b08745`, a proxy and its own token
(symbol tE10), the V1 image registry
`0x7dBC1b591cc3b7136D863bc7430C6Db50E929665` and the heartbeat
`0x4426C87484038F9B720a6012A1191DA73bDa0ad3`. `polygon_amoy_pox10` is Polygon
mainnet's on Amoy, chain 80002: the PoX
`0x9Aad82557c84c11C4031382d8Bf2cacF8f256a02`, whose token is Amoy's test ECLD
(symbol tECLD), the V1 image registry
`0xa2EE2a9118d0011AF05a6196c862D37d8c29F8eC` and the heartbeat
`0x937F74419E31c1200e86B6D2439D9f12b3Fa12c9`. Their trustedzones
(`etny-pynithy-testnet-pox10`, `etny-nodenithy-testnet-pox10`;
`ecld-pynithy-amoy-pox10`, `ecld-nodenithy-amoy-pox10`) are signed
`--production` and provisioned by Scontain's CAS, as the mainnets' 1.0
trustedzones are: requirement `dcap`, no validator set, no CAS resolved from
the chain.

The agent runs a copy as it runs the copy's mainnet. The contract answers no
`pricingVersion()` (`pox=legacy`). `NETWORK_TYPE` is `MAINNET`: a DO
request's placement waits for the node's turn in a cycle of
`max(1, nodes // 25)` blocks, the nodes being those the copy's heartbeat
counts, and the payout line is logged after an order. Every value of the
copy's section of `networks.ini` but the addresses, the token name, the
trustedzones and, on Amoy, the RPC and the chain id is the mainnet's: on
`polygon_amoy_pox10` the fee ceiling is 500 gwei over a priority fee of 32.
`bloxberg_testnet_pox10` names bloxberg testnet's Enclave State Registry,
which its trustedzones bake; `polygon_amoy_pox10` names none.

Since 3.8.21 a copy is run without `-n`, under `all` and `auto`, each
joined with its `-unsafe` twin, and when `-n` names it; `testnet` runs
`bloxberg_testnet_pox10` with its twin; `openbeta` and the legacy mainnet
names leave the copies out, and a selection that holds `all`, `auto` or
`openbeta` beside network names takes the word's networks alone. A twin
(`bloxberg_testnet_pox10_unsafe`, `polygon_amoy_pox10_unsafe`) holds every
value of its copy in `networks.ini`, the heartbeat contract included, but the
trustedzones: the copy's `-unsafe` ones, registered on the copy's V1 image
registry. A copy runs from the node's wallet, on the gas the wallet holds on
the copy's chain, in its own directory `node/<network>/`. The installer
lists the copies as choices 11 and 12 and their twins as 13 and 14
(`networks.ini`); its AUTO selects the mainnets (1 and 3) and the copies.

## DO request age (release 3.8.18)

The agent places no order on a DO request created more than
`DO_REQUEST_MAX_AGE_SECONDS` (86400) before the timestamp of
the chain's latest block, on every network and whether the request is pinned
to the node or not; `<NETWORK>_DO_REQUEST_MAX_AGE_SECONDS` or the argument
`--<network>_do_request_max_age_seconds` sets one network's. A request's
`createdAt` is read from the PoX's storage with `eth_getStorageAt`
(`node/do_request_age.py`): from the storage `ethStorageAddress()` names
(layout `cloud`, every network but `bloxberg_mainnet` and
`bloxberg_testnet_pox10`) or from the PoX itself (layout `v05`, those two),
logged at the first pass as `DO request
ages: createdAt is read from <address> (layout <name>)`. Each pass with a
request to judge establishes the age boundary, the lowest id created within
the limit, by a binary search from the boundary before; the pass never reads
a request below it (`DO requests below <boundary> ... none of them is judged
or placed`, logged when it moves). A pass whose boundary is not established
places no order: an implausible storage is logged at ERROR (`DO request ages
are not established`), an RPC failure at WARNING (`DO request ages were not
read`), each at most once an hour.

## The 2.0 PoX (release 3.8.0)

At start the agent probes each network's protocol contract for
`pricingVersion()`. A contract that answers is a 2.0 PoX
(pox-smart-contract-litvm): the agent binds the reader, the pricing, the
reservation broker and the ECLD token the contract names and logs
`pox=2.0 version=... reader=... pricing=...`, `version` its `VERSION()`; one that reverts is a legacy contract and
runs as before (`pox=legacy`). The 3.8 releases log `pox=1.2` for a contract
that answers. `bloxberg_testnet` and `bloxberg_testnet_unsafe` bind the 2.0
implementation
`0x830c781F0352050343211B6BFA83600B3e77647C`, `polygon_amoy` and
`polygon_amoy_unsafe` the 2.0 implementation
`0xd1182deA61CDa785C320cdBE5888EaC4178cAAF2`.

On a 2.0 PoX the node's offer is `addDPRequestV2`, carrying the GFLOPS of its
capability record (`gflops`, cuv 4; one CU is 100 GFLOPS) and a tip per
CU-hour, and is refreshed an hour before its expiry (`refreshDPRequest`; the
pricing's `dpRequestTtl` sets the expiry). The record comes from the
trustedzone's integration test, which waits `INTEGRATION_TEST_SECONDS`
(900 s): the test writes `capability.time.etny` and `capability.etny`, the
agent admits the record (`record admitted` in the log) at cuv 4
(`CU_VERSION_MIN`) and above with `gflops` at most `CU_MAX_GFLOPS` (6,400),
and keeps it in `node/<network>/capability.json` for seven days, re-measuring
a day before; a stored record below cuv 4 or without `gflops` is dropped when
the store loads, and its integration test runs again. A V2 DO request is
judged on its recorded terms against the reader's quote plus the tip; an
order's relays are paid from the order's own chain fee at its gas price cap,
and the agent waits while the chain's gas price is above the cap (`gas wait`
in the log). The result of a recorded order is posted with
`_addResultToOrderV2`.

A transaction of an order's DP-request rows (the task wallet's row, a
session's output rows) or of its ESR commits whose receipt does not come
within 180 s (`RELAY_RECEIPT_SECONDS`) of a send the RPC took or answered
that it holds already, or whose send fails in a way that does not tell
whether the RPC took it (an answer that its nonce is below the wallet's
count among them, which an RPC gives for bytes it has mined), is kept (one
`kept` line at WARNING, one a minute while it waits, one when it is settled)
and settled at the next ticks before anything it holds back is sent: no row
of the session, and no commit of its (enclave, key), while the other keys'
commits go on. Its receipt, read by its hash, decides first. Without a
receipt it is judged at one block, the head the RPC gives: the wallet's
count at that block, and the DP request's rows at that block (for a commit,
the registry's `getState` of its enclave and key). While the count there is
not above its nonce its same bytes are handed to the RPC again, at most
every 30 s. Where the count there is above its nonce, it landed where what
it carries stands there: its rows among the DP request's rows, its commit
as the state's version and CID. Rows that do not stand there are lost, and
so is a commit whose version there is not above its `expectedVersion`. A
commit whose version there is above it while the state shows another commit
is looked for in the registry's `StateCommitted` logs, and is lost where
none of it is read once the head stands 8 blocks (`RPC_REPLICA_LAG_BLOCKS`)
above the block at which the count was first read above its nonce. A read
that fails, an RPC's error for a block it does not hold among them, decides
nothing at that tick; an RPC that refuses every read of state at its head
leaves the transaction kept, and what it holds back unsent, until its
receipt is read or the order ends. It is charged once. What it carries is
sent again, with a new nonce, only where it is lost, or where its receipt
shows a revert: reverted rows are sent again (a batch's one row at a time),
a reverted batch of commits is sent again one commit at a time, and a
single commit whose receipt shows a revert is skipped with its key's later
commits and not sent again. A new row or commit takes the nonce after the
highest one a kept transaction holds. The rows a DP request holds when the
agent takes its order up are not sent again, and no row of the order is
sent until they are read; a read of them that fails is said at WARNING, at
most once a minute.
An RPC's refusal that shows the transaction was not taken (the wallet's
balance, a gas price below the node's floor or below that of the
transaction it holds at the nonce) is no such outcome: rows refused for the
wallet's balance wait until it pays, and other refused rows (said at ERROR
once a minute for each) and refused commits are tried again at the next
tick.

Where a network's validators vote on offers, they cancel an offer whose
record fails a check or whose node's probes deliver below its attested
GFLOPS, with the reason in `DPRequestCancelled` (1 to 8,
pox-smart-contract-litvm `spec/metadata-keys.md`; the agent logs it by name). The agent
reads these cancels for every request of its own, before each add and at
every idle tick, from a cursor kept in `node/<network>/broker_cursor.json`,
so a cancel that landed while it was stopped is seen at its start. A reason
that faults the record drops the record the cancelled request carried, and
the integration test runs again before the next request. An offer without a
record is cancelled with reason 9 (`RecordMissing`) unless its
`trustedzones=` list names at least one trustedzone, every one ending in
`-unsafe`, and the network admits them: an `-unsafe` trustedzone contacts no
CAS, so its node never carries a record. After a reason-9 cancel the agent
posts no DP request without a record on that network, unless the request
names only `-unsafe` trustedzones, until an integration test produces one.
The hold is logged, kept in `node/<network>/broker_cursor.json` across
restarts, and the tests able to produce a record (requirement `dcap`) run
again at once, then on the failure backoff while they pass without one;
meanwhile the heartbeat, the IPFS upkeep, an order approved late and the
broker's tick go on; the first advertised record clears it. On a network
that has not cancelled its offer with reason 9, an agent holding no record
posts its offer without one.

Settings of a network for the broker items (every one optional, read as the
section "Configuration" says):

- `<NETWORK>_TIP_PER_CU_HOUR_WEI` (0): the operator's tip in token wei per
  CU-hour, added to the gas the node prices into its offer.
- `<NETWORK>_ACCEPT_RESERVED` (true): whether the offer accepts the reserved
  orders the reservation broker places; `0` keeps the node on spot orders.
- `<NETWORK>_FARM_INVITE` (empty): a farm owner's invitation
  `<farm>:<expiresAt>:<signature>`, joined at start with `joinFarm`; a refused
  invitation is logged once and the node stays farmless until a fresh one.
- `<NETWORK>_FARM_ACCEPT` (true): whether the node accepts the handovers its
  farm's members announce.
- `<NETWORK>_LOGS_CHUNK_BLOCKS` (9000; 3000 on `litvm_liteforge` and
  `litvm_liteforge_unsafe`): the blocks one `eth_getLogs` call reads, at most
  what the network's RPC serves in one call.

The broker items run only on a network whose contract names a broker (none is
deployed yet). There, `etny-node.py --handover --network <name>
[--appoint <node>]` asks the running agent to announce the handover of the
reserved order it runs and prints its answer; the agent serves the order to
the announced window, posts the result and adds no next DP request. The
systemd unit sends SIGHUP on a stop (`KillSignal=SIGHUP`): while a reserved
order runs the agent does the same, otherwise it stops as before;
`TimeoutStopSec=21600` lets a stop wait for the window, and
`ubuntu/etny-node-start.sh` installs the repository's unit whenever it differs
from the installed one. The handover's
gas deposit is pulled in ECLD, so the node wallet needs an ECLD balance for
it beside its gas.

The agent's Python dependencies gain `cryptography` 3.4.8, which
`dependency_manager` installs at start as it does the others.

## PoX 2.0 matching

On a 2.0 PoX whose pricing answers a matching contract (`matching()`) whose
`reader()` names its PoxMatchReader, the agent serves the network as
MATCHING-DESIGN.md section 7 states (`matching=... match_reader=...` in the
log). A pricing with no `matching()`, the zero address, and a matching
contract whose `reader()` is the zero address (not written by its owner yet)
leave the network as before, a PoX 1.0 network keeping its rotation.

- It keeps a copy of the roll in memory only (`matching.py`), rebuilt at
  every start by one paged scan and fed from PoxMatching's `Beat`,
  `Announced`, `Left` and `Skipped` logs, and ranks itself on it with the rule
  of pox-smart-contract-litvm `spec/matching.md`.
- It sends one heartbeat per slot of PoxMatching's `slotSeconds` (one an hour
  on a testnet, two a day on a mainnet) at an offset its address gives, to
  PoxMatching alone; the offer's refresh comes first when it has expired, an
  announce is the slot's heartbeat when the node has no open period, and none
  is sent between an order's placement and its `etny-sw` row or while the node
  is banned. The heartbeat runs through an order's enclave wait too.
- It announces its offer after an add and whenever it has no open period, and
  again after a refresh that changed its tip; the refresh keeps the period's
  tip while a claim can be approved or a mandate is unanswered. It pauses
  while its task slot is taken on another network, its acceptance of a
  hand-over stands, the fee it would offer reaches the ceiling's
  `<NETWORK>_FEE_CEILING_PAUSE_PERCENT`, or the runners' default minimum is on
  and its score is below 0.50.
- On a request served by claims it sends `claim` with the round's stamp and
  its step in every round, on a settled read the copy has read the logs to,
  never placing the order itself; a mandated node sends its claim
  `<NETWORK>_CLAIM_AHEAD_BLOCKS` plus one blocks before its step, one that is
  not mandated after the mandates, a step per `<NETWORK>_CLAIM_SPREAD_NODES`
  nodes ahead and while fewer than `<NETWORK>_CLAIM_STAND_LIMIT` approvable
  claims ahead stand. A request takes the parameter set `requestInfo`'s
  `parameterSet` names, and none is claimed while that is 256 (no set in force
  for it). A request not served by claims (`claims` off in its
  parameter set) is placed as before. An approved claim's order is run when
  it appears on the offer; no integration test starts while a claim can be
  approved, and an approval ends a running one.
- An order's files are fetched as on every other network (section "An
  order's run": the challenge, the compose, the tree, the code and the input,
  each with its kind, its bound in bytes and the order's one deadline); a
  fetch whose content was not found is made again 5 s later, the validators'
  IPFS nodes read and dialled again first, until `fetchTrySeconds` (600) after
  the order's approval (`orderApprovedAt`) by the latest block's time or the
  order's deadline, whichever comes first, and the order is then closed as one
  whose files IPFS did not give. Content the node refuses, a bound reached and
  the deadline end the fetch at once, and so does a fetch that ended for
  another cause (an answer the node's disk did not take, a get that timed out
  while the daemon answered, a swarm pin that gave no count with no gateway).
- The memory probe (`probe_run.py`) runs where the pricing names a
  PoxMatching, the network a ValidatorRegistry, `PROBE_IMAGE` a probe and the
  node advertises a capability record, while its bench record
  (`node/<network>/bench.json`) is due: in the same task slot after the due
  integration tests, never while a claim can be approved, and as an
  integration test runs: its registered compose fetched within 16,385 bytes
  and held to the compose form (`its registered compose`), its image tree
  within `ORDER_TREE_MAX_BYTES`, both within 3,600 s; the integration bucket
  prepared with the probe's `.env` (`ETNY_NODE_ADDRESS`,
  `ETNY_STORAGE_FREE_BYTES`, `ETNY_EPC_MIB`), the compose the agent writes
  from the form's values started within 900 s and removed by the project's
  label; `probe.<g>.etny` and `probe.time.<g>.etny` read within 4,096 and
  1,024 bytes. A run that admits no bench record is tried again after the
  integration test's backoff; its end changes no integration test's pass.
- After each heartbeat it reads the late claims the heartbeat charged and its
  failed orders, tests their windows' block headers, and asks for the
  correction of full ones at most once an hour (`askCorrection`).
- It keeps a local list of the images whose orders ended in 59 or 63, or in
  20, 62 or a 33 that PoxMatching's `early33` judges a timeout before its time
  on the paid classes (`node/<network>/image_failures.json`), and skips an
  image for 7 days after 3 such ends (`skipImage`); it proves three nodes for
  an end in 20, 33, 59, 62 or 63 (`proveWide`).
- `<NETWORK>_PAYOUT_ADDRESS` names the rewards wallet once, before the next
  offer, while none is named; a wallet named otherwise is left to its own
  `changePayoutAddress`. The farm step names no payout: the join sets it, and
  a node with a named wallet joins once that wallet's `approveFarm` names the
  farm.
- The offer's memory is the host's total less the larger of
  `OFFER_MEMORY_RESERVE_GIB` (1) and the memory in use, MemAvailable; its
  storage the total of the node's working filesystem less the larger of
  `OFFER_STORAGE_RESERVE_GIB` (20) and the space in use; each at most the
  reading of the signed bench record the DP request carries in its metadata4
  (`encmem=`, the memory the bench allocated, and `custorage=`, the storage it
  read). Below 1 GB of either no DP request is posted.
- The offer states the node's enclave memory above its GFLOPS: the largest
  listed size at or below its memory figure whose bench record passed, the
  record's `encmem=`, at most `<NETWORK>_ENCLAVE_MEMORY_GIB` when set. A cancel
  with reason 10 (`EnclaveMemoryAboveRecord`) or 11 (`StorageAboveRecord`) is
  never followed by an offer stating the same figure on that record; the next
  states the record's reading below it, or the bench record is dropped and the
  memory probe runs again.

## Mirror mode (REPLICATION_ONLY)

`REPLICATION_ONLY=True` runs the agent as a mirror: no SGX, no DP requests, no
task execution. For every configured network it pins recent results, ESR
state and CAS session bodies from chain into the Kubo at `IPFS_CONNECT_URL`,
keeps that Kubo peered with the validators' IPFS nodes published on chain and
with the peers in `IPFS_SWARM`, and pins every image the network's image
registry records as registered (`ImageRegistered` and
`TrustedZoneImageRegistered`; ECImageRegistryV2 and later): while the fetch
runs it connects to and peers with the registrant's `ipfsPeer`, a multiaddr
or the bare `/p2p/<id>` a publisher behind NAT registers, checks that the
tree is an enclave image the SDK builds (`scone_image`), then pins the tree
and its compose and announces both. The registrant is dialled up to six
times, ten seconds apart (a publisher behind NAT is reached only over the
connection its node keeps to this one, which comes and goes in the minutes
after a registration); one that cannot be reached is replaced by a provider
the routing system names and that takes a connection;
without one the attempt is counted and the image tried later, nothing
fetched, so a registration whose node is gone costs a lookup, not a fetch
run to its bounds. `IPFS_INTAKE_BIND=host:port` adds the payload intake
(`ipfs_intake.py`). Its settings, in the environment:
`IPFS_INTAKE_MAX_BYTES` (104857600) the largest body;
`IPFS_INTAKE_RETENTION_SECONDS` (86400) how long an accepted block stays
pinned at most; `IPFS_INTAKE_MAX_BODIES` (4) the body bytes it holds at
once, in bodies of the largest size (503 past it);
`IPFS_INTAKE_MAX_CHAIN_READS` (32) its chain reads at once (503 past it);
`IPFS_INTAKE_MAX_ROWS` (1024) the rows of a request it reads for one
upload; `IPFS_INTAKE_HEADER_SECONDS` (30) and `IPFS_INTAKE_READ_SECONDS`
(30) the time of a request's line and headers and of one read of its
connection; `IPFS_INTAKE_BODY_BYTES_PER_SECOND` (65536) the least rate of a
body (408 below it); `IPFS_INTAKE_UNSIGNED_PER_REQUEST` (300) the payloads
of one request without its owner's signature (429 past it).
The intake's socket listens with a queue of 128 connections. A chain read
of a request is tried every 5 s for at most 60 s; where it still raises
then, one read of the PoX's count of DO requests decides the answer:
404 `DO request <id> not found on chain` where the request's id is at or
above the count, and 503 `the chain did not answer; try again` where the
id is below it, where the count's read raises and where no chain read of
the intake's comes free for it within 5 s. A network the agent was started
with whose handle has not come up yet is answered 503 `network <name> is
not served yet; try again`, any other network 404 `unknown network
<name>`.
A private key is still required for the
chain reads' account context; the mirror sends no transaction.

Of the 2.0 PoX the mirror loads the configuration only: it probes each
contract's generation and binds the broker the contract names (reading no fee
percents, running no integration test and sending nothing), and on a network
with a broker it pins the artefacts every reservation's template names
(`templateOf`: the enclave images and compose, the payload, the challenge and
the session request) for the reservation's term, walking the reservations
from a cursor kept in `esr_progress.json`. The intake takes a
payload lodged on the signature of the request's owner, and when that owner is a contract
answering ERC-165 for `IReservationResolver` (the broker), on the signature
of the holder its `holderOf` names; a request for which the resolver finds no
holder is refused.

Settings, in the environment: `ESR_REPLICATION_INTERVAL_SECONDS` (300) is
the cadence of the replication round, which scans the registry for new
registrations and handles one image per round, the most recently registered
of those with the fewest attempts first; `ESR_MIN_FREE_STORAGE_GB`
(10) stops pinning below that free disk; `IMAGE_REGISTRY_SCAN_BLOCKS`
(200000) is how far back the first scan looks;
`REGISTERED_IMAGE_MAX_BYTES` (3 GiB), `REGISTERED_COMPOSE_MAX_BYTES` (1 MiB),
`REGISTERED_IMAGE_SCAN_MAX_BYTES` (1 GiB),
`REGISTERED_IMAGE_INFLATE_MAX_BYTES` (2 GiB),
`REGISTERED_IMAGE_PIN_TIMEOUT_SECONDS` (3600),
`REGISTERED_IMAGE_PIN_STALL_SECONDS` (300: a pin that fetches no block for
that long is ended and the image tried later) and
`REGISTERED_IMAGE_VERIFY_TIMEOUT_SECONDS` (900) bound one image's pin.

The bootnode (ipfs.ethernity.cloud) runs it as the docker container
`etny-mirror`: image `etny-mirror:latest` (python:3.10-slim with psutil,
python-dotenv, minio, web3 7.6.1, bs4 and requests), this repository
bind-mounted at `/app`, working directory `/app/node`, command
`python etny-node.py -k <key> -n bloxberg_testnet litvm_liteforge ethereum_sepolia`
(one handle per network it mirrors and serves the intake for; each `-unsafe`
twin follows its network), environment
`REPLICATION_ONLY=True`, `IPFS_CONNECT_URL=/ip4/<kubo>/tcp/5001/http`,
`IPFS_SWARM=<the validators' multiaddrs>`, `IPFS_INTAKE_BIND=0.0.0.0:8765`,
`ESR_REPLICATION_INTERVAL_SECONDS=60` and `LOG_LEVEL=info`, on the docker
network haproxy routes `/payload` to. It logs to `/var/log/etny-node.log` in
the container. An upgrade is `git fetch origin` and `git reset --hard
origin/master` in the checkout and a recreation of the container with the
same arguments.

## Troubleshooting

### Failed installation
Backup the `~/mvp-pox-node/config` file

```
$ cd && cd mvp-pox-node
$ git fetch origin
$ git reset --hard origin/master
$ rm -rf config
$ ./etny-node-installer.sh
```

Follow through the prompts and use the same keys and addresses from your backup

### Node VM DNS
`ubuntu/etny-node-provision-dns.sh` installs the root zone's KSK-2017 and
KSK-2024 as DNSSEC trust anchors and sets the VM's resolvers to 1.1.1.1,
8.8.8.8, 1.0.0.1 and 8.8.4.4. VMs get it at provisioning. On a VM that logs
`DNSSEC validation failed: missing-key`, `NameResolutionError` or
`SSLV3_ALERT_HANDSHAKE_FAILURE`, run it from the host:

```
$ cd && cd mvp-pox-node
$ git fetch origin
$ git reset --hard origin/master
$ vagrant upload ubuntu/etny-node-provision-dns.sh /tmp/etny-node-provision-dns.sh
$ vagrant ssh -c 'sudo bash /tmp/etny-node-provision-dns.sh && resolvectl status | grep "DNS Servers"'
$ sudo systemctl restart etny-vagrant
```

