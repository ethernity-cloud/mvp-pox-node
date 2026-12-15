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

## Ugrading

To upgrade to the latest version, please use the automated installer by running the following commands:
```
$ cd && cd mvp-pox-node
$ git pull 
$ ./etny-node-installer.sh
```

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
- the network's defaults of the operator's settings below that the table
  gives.

A line holds no `;`, `#`, quote or backslash but in a comment. A file the
agent cannot read, a line it cannot read, and a network or a release fact
the file lacks stop the start with `Environment configuration error: <file>
...`, naming the line, the section or the network.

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

The mirror's settings (`REPLICATION_ONLY`, `IPFS_INTAKE_BIND`) and the
replication's (`ESR_REPLICATION_INTERVAL_SECONDS`, `ESR_MIN_FREE_STORAGE_GB`,
`IMAGE_REGISTRY_SCAN_BLOCKS`, `REGISTERED_*`) are variables of the
environment alone, named in their sections below. The agent's own arguments
are `-k`/`--privatekey`, `-n`/`--network`, `-c`/`--cpu`, `-m`/`--memory`,
`-s`/`--storage`, `-b`/`--bandwidth`, `-t`/`--duration`, `-e`/`--endpoint`,
`-u`/`--access_key`, `-p`/`--secret_key`, `-v`/`--price`, and `--handover`
and `--appoint` (section "The 1.2 PoX").

The agent's version is `VERSION` in `node/version.py`. The agent reads no
`.env` file.

## Networks and platforms

`-n`/`--network` names the networks the agent runs (`node/config.py`): the mainnets `bloxberg_mainnet` and `polygon_mainnet`, the testnet copies of their PoX 1.0 `bloxberg_testnet_pox10` and `polygon_amoy_pox10`, the PoX 2.0 testnets `bloxberg_testnet`, `polygon_amoy`, `ethereum_sepolia` and `litvm_liteforge`, `iotex_testnet`, and the `-unsafe` networks `bloxberg_testnet_pox10_unsafe`, `polygon_amoy_pox10_unsafe`, `bloxberg_testnet_unsafe`, `polygon_amoy_unsafe`, `litvm_liteforge_unsafe` and `ethereum_sepolia_unsafe`. The 3.x line of the agent runs PoX 1.0; PoX 2.0 is the 4.x line's. Without `-n`, or with `all` or `auto` (the installer's AUTO), the agent loads the mainnets and the testnet copies of PoX 1.0 (`config.DEFAULT_NETWORKS`), each copy joined with its `-unsafe` twin (`config.with_unsafe_twins`); a twin whose chain, protocol contract or heartbeat contract is not its network's is left out with a warning naming the field (`<twin> does not run with <network>: ...`), and the network runs alone. The legacy name `testnet` loads `bloxberg_testnet_pox10` joined with `bloxberg_testnet_pox10_unsafe`; `openbeta`, `bloxberg` and `polygon` load mainnets, which have no `-unsafe` network. The PoX 2.0 testnets, their `-unsafe` twins and `iotex_testnet` run only when named: a list of network names loads exactly the networks it names, an `-unsafe` network only when it is named.

A testnet comes in two kinds. The testnet copies of PoX 1.0 run trustedzones signed `--production` and provisioned by Scontain's CAS, as the mainnets do; `bloxberg_testnet`, `litvm_liteforge` and `ethereum_sepolia` run trustedzones provisioned by that chain's ethernity-cas validator set, which admits an enclave on a DCAP quote, and the set validates their orders in full, as on mainnet. Both need a platform that produces a DCAP quote (requirement `dcap`, the default for a name in `<NETWORK>_TRUSTEDZONE_IMAGES`). `bloxberg_testnet_pox10_unsafe`, `polygon_amoy_pox10_unsafe`, `bloxberg_testnet_unsafe`, `polygon_amoy_unsafe`, `litvm_liteforge_unsafe` and `ethereum_sepolia_unsafe` have the chain and contracts of the network they are named after and run only that network's `-unsafe` trustedzones (`etny-pynithy-testnet-pox10-unsafe`, `etny-nodenithy-testnet-pox10-unsafe`; `ecld-pynithy-amoy-pox10-unsafe`, `ecld-nodenithy-amoy-pox10-unsafe`; `etny-pynithy-testnet-unsafe`, `etny-nodenithy-testnet-unsafe`; `ecld-pynithy-amoy-unsafe`, `ecld-nodenithy-amoy-unsafe`; `ecld-pynithy-litvm-testnet-unsafe`, `ecld-nodenithy-litvm-testnet-unsafe`; `ecld-pynithy-ethereum-sepolia-unsafe`, `ecld-nodenithy-ethereum-sepolia-unsafe`), which are debug-signed, self-sign their certificate from their measurement and contact no CAS: any platform with hardware SGX runs them (requirement `sgx`, written `name:sgx`), EPID-only and SGX1 with or without FLC included. On the PoX 2.0 testnets the validators judge their orders with the derived-signer check waived. Loaded together with the network it is named after, an `-unsafe` network joins it as one handle on their shared contract, from the same wallet, on the same chain and RPC, waiting at start for that network's `MINIMUM_GAS_AT_START` and sending its heartbeat to that network's heartbeat contract; when a list of network names names both, a twin whose chain, protocol contract or heartbeat contract is not its network's stops the start with an error. The installer's AUTO runs each testnet copy of PoX 1.0 with its `-unsafe` twin on the copy's RPC, wallet and gas, and checks the wallet's gas on the mainnets' and the copies' chains: bloxberg for `bloxberg_mainnet` and `bloxberg_testnet_pox10`, Polygon for `polygon_mainnet`, Amoy for `polygon_amoy_pox10`.

The agent runs a trustedzone only after an integration test has passed on this platform: the trustedzone's own (`<NETWORK>_INTEGRATION_TEST_IMAGES`), or one that covers its requirement. A DCAP platform therefore runs both kinds; a platform whose CAS-provisioned test fails and whose `-unsafe` test passes runs the `-unsafe` trustedzones alone, and a joined testnet handle sends its network's heartbeat once any of its trustedzones runs. The platform is unsafe-only (`utils.unsafe_only_platform`) once an `-unsafe` test passed and every other integration test of the counted handles failed at least once, holds no pass and is not due to run again. A handle counts once it is past its start-up gas wait; one waiting for gas, one whose RPC does not answer and one whose construction raised do not. On an unsafe-only platform a handle without an `-unsafe` trustedzone (the mainnets, a testnet loaded without its twin, `iotex_testnet`) stops: no heartbeat, no DP request, no integration test, logged once (`The platform runs the -unsafe trustedzones alone and this network has none: ...`). Under the default selection the mainnets stop and the joined copies of PoX 1.0 run their `-unsafe` trustedzones alone and send their heartbeat to the copies' heartbeat contracts (bloxberg `0x4426C87484038F9B720a6012A1191DA73bDa0ad3`, Amoy `0x937F74419E31c1200e86B6D2439D9f12b3Fa12c9`). The decision holds until the agent's next start or the daily scheduler restart, which make it again: a platform that has passed a CAS-provisioned test by then (the joined testnet handles keep retrying theirs) runs its mainnets again. The names it runs are logged at start (`Platform meets dcap and sgx: runs ...`), advertised in its DP request's `metadata4` (`trustedzones=<names>;ipfs=<peer id>`), and a DO request whose image metadata names another trustedzone (field 2) is not taken, with the reason logged. Mainnet has no `-unsafe` network. An order's enclaves run with the LAS of a trustedzone tree that passed the integration test, not the LAS bundled in the dApp's own tree: the pass keeps the tree's las service block in `node/<network>/las-tested-<trustedzone>.yml` and its image under the docker tag `localhost:5000/etny-las:tested-<trustedzone>`; the order's compose takes that block's entrypoint and command and its LAS image name is pointed at the tested image (logged as `The LAS of <trustedzone>'s tested tree runs this order's enclaves`). A trustedzone without a test of its own takes the tested LAS of one with the same platform requirement; a recorded pass loaded at start without a kept LAS runs its test again; until a tested LAS is held the order runs its tree's own. The LAS is in no enclave's measurement.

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

## The 1.2 PoX (release 3.8.0)

At start the agent probes each network's protocol contract for
`pricingVersion()`. A contract that answers is a 1.2 PoX
(pox-smart-contract-litvm): the agent binds the reader, the pricing, the
reservation broker and the ECLD token the contract names and logs
`pox=1.2 reader=... pricing=...`; one that reverts is a legacy contract and
runs as before (`pox=legacy`). `bloxberg_testnet` and
`bloxberg_testnet_unsafe` bind the 1.2 implementation
`0x830c781F0352050343211B6BFA83600B3e77647C`, `polygon_amoy` and
`polygon_amoy_unsafe` the 1.2 implementation
`0xd1182deA61CDa785C320cdBE5888EaC4178cAAF2`.

On a 1.2 PoX the node's offer is `addDPRequestV2`, carrying the GFLOPS of its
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
from the installed one, so the unit travels with `git pull`. The handover's
gas deposit is pulled in ECLD, so the node wallet needs an ECLD balance for
it beside its gas.

The agent's Python dependencies gain `cryptography` 3.4.8, which
`dependency_manager` installs at start as it does the others.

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
run to its bounds. `IPFS_INTAKE_BIND=host:port` adds the
payload intake (`ipfs_intake.py`). A private key is still required for the
chain reads' account context; the mirror sends no transaction.

Of the 1.2 PoX the mirror loads the configuration only: it probes each
contract's generation and binds the broker the contract names (reading no fee
percents, running no integration test and sending nothing), and on a network
with a broker it pins the artefacts every reservation's template names
(`templateOf`: the enclave images and compose, the payload, the challenge and
the session request) for the reservation's term, walking the reservations
from a cursor kept in `esr_progress.json`. The intake takes a payload lodged
on the signature of the request's owner, and when that owner is a contract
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
the container. An upgrade is `git pull --ff-only origin master` in the
checkout and a recreation of the container with the same arguments.

## Troubleshooting

### Failed installation
Backup the `~/mvp-pox-node/config` file

```
$ cd && cd mvp-pox-node
$ git pull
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
$ git pull
$ vagrant upload ubuntu/etny-node-provision-dns.sh /tmp/etny-node-provision-dns.sh
$ vagrant ssh -c 'sudo bash /tmp/etny-node-provision-dns.sh && resolvectl status | grep "DNS Servers"'
$ sudo systemctl restart etny-vagrant
```

